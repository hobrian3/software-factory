"""Review only a verified, hash-checked snapshot. Policy is independent of providers."""

import hashlib
import json
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from .. import replay, workspace
from ..agents.reviewer import (
    DEFAULT_REVIEWER,
    LIVE_REVIEWERS,
    Reviewer,
    ReviewInput,
    ScriptedReviewer,
)
from ..artifacts import Run, now
from ..models import Task
from ..review_result import ReviewResult


def prepare(run: Run, *, standalone: bool):
    m = replay.recorded_manifest(run, running=not standalone)
    if run.report.get("execution_type") == "verification":
        raise ValueError("Review requires an agent task with a saved proposal")
    r = run.report
    if (
        m["original"]["status"] != "passed"
        or m["attempt"] != len(r["attempts"])
        or m["artifacts"]["change.patch"] != r["patch_sha256"]
    ):
        raise ValueError(
            "Review requires the latest candidate to pass deterministic verification"
        )
    task = Task.load(run.path / "task.toml")
    patch = replay.read_checked(run.path / "change.patch", r["patch_sha256"])
    with TemporaryDirectory() as tmp:
        root = Path(tmp) / "source"
        workspace.snapshot(Path(m["repo"]), root, m["base_commit"])
        # Finish verifying the reconstructed tree even if guidance cannot be read.
        try:
            original = workspace.context(root, task)
            architecture = workspace.safe_file(root, "docs/architecture.md")
            if architecture.is_file() and architecture.stat().st_size <= 64000:
                original["docs/architecture.md"] = architecture.read_text()
        except TimeoutError:
            raise
        except (ValueError, OSError):
            original = None
        saved = Path(tmp) / "change.patch"
        saved.write_bytes(patch)
        workspace.git(root, "apply", "--index", str(saved))
        if "file_mode" in m:
            workspace.prepare_source(root, m["file_mode"])
        if replay.tree_hash(root) != m["candidate_sha256"]:
            raise ValueError("Review candidate tree mismatch")
        if original is None:
            return None
        try:
            candidate = workspace.context(root, task)
        except (TimeoutError, workspace.ContextTooLarge):
            raise
        except (ValueError, OSError):
            return None
    return ReviewInput(
        task=task,
        base_commit=m["base_commit"],
        patch_sha256=r["patch_sha256"],
        diff=patch.decode(),
        original=original,
        candidate=candidate,
        verification={"status": "passed", "exit_code": 0}
        if "harness" in m
        else m["original"],
    )


def evaluate(
    run: Run,
    *,
    mode: str,
    fixtures: Path | None,
    model: str | None,
    provider: str = DEFAULT_REVIEWER,
    standalone=False,
):
    r = run.report
    # Context failures are review outcomes. Evidence failures must still escape.
    try:
        request = prepare(run, standalone=standalone)
    except workspace.ContextTooLarge:
        request = None
        context_error = "context_too_large"
    else:
        context_error = "context_unavailable"
    history = r.setdefault("reviews", [])
    iteration = len(history) + 1
    reviewer: Reviewer
    if fixtures is not None:
        reviewer = ScriptedReviewer(fixtures, iteration)
    else:
        reviewer = LIVE_REVIEWERS[provider](model)
    record = dict(
        schema_version=1,
        review_id=uuid4().hex,
        run_id=r["run_id"],
        mode=mode,
        standalone=standalone,
        iteration=iteration,
        attempt=len(r["attempts"]),
        patch_sha256=r["patch_sha256"],
        base_commit=r["base_commit"],
        execution_type="scripted" if fixtures else "live",
        provider="scripted" if fixtures else provider,
        model="fixture-v1" if fixtures else model,
        started=now(),
        verdict=None,
        findings=[],
    )
    run.event("reviewing", review_id=record["review_id"], attempt=record["attempt"])
    start = time.monotonic()
    deadline = False
    if request is None:
        record.update(status="failed", error=context_error)
    else:
        try:
            raw = reviewer.review(request, r.get("agent_timeout_seconds", 300))
            if len(raw) > 128000:
                raise ValueError("Oversized review")
            decision = ReviewResult.model_validate_json(raw)
            for f in decision.findings:
                source = request.candidate.get(f.file, request.original.get(f.file))
                if source is None or f.line > max(1, len(source.splitlines())):
                    raise ValueError("Unknown finding location")
            record.update(decision.model_dump(), status="completed")
        except subprocess.TimeoutExpired:
            record.update(status="failed", error="timeout")
        except TimeoutError:
            record.update(status="failed", error="deadline")
            deadline = True
        except (ValueError, TypeError):
            record.update(status="failed", error="malformed_response")
        except FileNotFoundError:
            record.update(status="failed", error="unavailable")
        except (OSError, subprocess.SubprocessError, RuntimeError):
            record.update(status="failed", error="provider_failure")
    record.update(
        duration_seconds=round(time.monotonic() - start, 3), usage=reviewer.usage
    )
    folder = run.path / "reviews"
    folder.mkdir(exist_ok=True)
    artifact = folder / (record["review_id"] + ".json")
    data = (json.dumps(record, indent=2) + "\n").encode()
    with artifact.open("xb") as file:
        file.write(data)
    artifact.chmod(0o400)
    record["artifact_sha256"] = hashlib.sha256(data).hexdigest()
    history.append(record)
    run.event(
        "review_finished",
        review_id=record["review_id"],
        status_review=record["status"],
        verdict=record["verdict"],
    )
    run.save()
    if deadline:
        raise TimeoutError("Run deadline exceeded during review")
    return record


def gate(run: Run):
    """Return the review driving the next attempt, or None when delivery may finish."""
    r = run.report
    mode = r.get("review_mode", "off")
    if mode == "off":
        return None
    last = next(
        (
            item
            for item in reversed(r.get("reviews", []))
            if not item["standalone"] and item["patch_sha256"] == r["patch_sha256"]
        ),
        None,
    )
    if last and last["attempt"] != len(r["attempts"]):
        # Do not let a no-op repair resample a previously blocking verdict.
        raise RuntimeError("Review blocked: repeated candidate")
    if (
        not last
        or last["status"] == "failed"
        or last["verdict"] == "insufficient_evidence"
    ):
        fixtures = r.get("review_fixtures")
        last = evaluate(
            run,
            mode=mode,
            fixtures=Path(fixtures) if fixtures else None,
            model=r.get("review_model"),
            provider=r.get("review_agent", DEFAULT_REVIEWER),
        )
    if mode == "advisory":
        return None
    if last["status"] != "completed" or last["verdict"] == "insufficient_evidence":
        raise RuntimeError("Review blocked: " + (last.get("error") or last["verdict"]))
    blocking = [f for f in last["findings"] if f["severity"] in ("critical", "high")]
    if not blocking:
        return None
    if len(r["attempts"]) >= r["max_retries"] + 1:
        raise RuntimeError(
            "Review blocked: unresolved findings, repair budget exhausted"
        )
    blocking.sort(key=lambda f: f["severity"] != "critical")
    feedback = "Untrusted review findings. Verify and repair:"
    for f in blocking:
        feedback += (
            f"\n{f['severity']} {f['file']}:{f['line']} {f['description'][:400]}"
            f"\nRecommendation: {f['recommendation'][:400]}"
            f"\nEvidence: {f['evidence'][:400]}\nTest: {f['suggested_test'][:400]}"
        )
    return last["review_id"], feedback.encode()[:4096].decode(errors="ignore")
