"""Review a pinned snapshot. Only verified deliveries can enter the repair gate."""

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
    Reviewer,
    ReviewInput,
    ScriptedReviewer,
)
from ..agents.roles import REVIEWERS
from ..artifacts import Run, now
from ..models import Task
from ..review_result import ReviewResult
from .repair import handoff
from .review_policy import assess, decide, validate_review


def prepare(run: Run, *, standalone: bool):
    m = replay.recorded_manifest(run, running=not standalone)
    if run.report.get("execution_type") == "verification":
        raise ValueError("Review requires an agent task with a saved proposal")
    r = run.report
    if (
        m["original"]["status"] != "passed"
        or m["base_commit"] != r["base_commit"]
        or m["candidate_sha256"] != r.get("candidate_sha256", m["candidate_sha256"])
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
        replay.apply_checked(root, saved, m["candidate_sha256"], m.get("file_mode"))
        if original is None:
            return None
        try:
            candidate = workspace.context(root, task)
        except (TimeoutError, workspace.ContextTooLarge):
            raise
        except (ValueError, OSError):
            return None
    if standalone and len(patch) > 256_000:
        raise workspace.ContextTooLarge("Diff exceeds 256 KB")
    summary = {}
    if cleanup := m.get("cleanup"):
        summary["cleanup"] = dict(
            operation=cleanup["operation"],
            retired=len(cleanup["proof"]["removed"]),
            withdrawn=sum(bool(r["withdrawn"]) for r in cleanup["proof"]["removed"]),
            duplicate=sum(bool(r["retained"]) for r in cleanup["proof"]["removed"]),
            challenge="Verify the exact structural improvement, surviving obligations and behavior. Require human review before integration.",
        )
    if evidence := m["original"].get("test_integrity"):
        result = r["attempts"][-1]
        summary["test_integrity"] = {
            **{
                k: evidence[k]
                for k in (
                    "mode",
                    "decision",
                    "reason",
                    "added",
                    "affected",
                    "unchanged",
                )
                if k in evidence
            },
            "outcomes": result.get("pytest", {}).get("counts", {}),
            "advisories": sorted(
                {
                    flag
                    for flags in result.get("test_quality_flags", {}).values()
                    for flag in flags
                }
            ),
            "requirements": [
                [row["id"], row["check_id"], row["candidate"]]
                for row in result.get("coverage", {}).get("requirements", [])[:32]
            ],
            "challenge": "Map each new or changed assertion in the diff to an approved requirement. Identify plausible wrong implementations that pass and material missing edge cases. Cite concrete evidence. Report ambiguous expectations as insufficient evidence. Flags alone prove no defect.",
        }
    if doc := m["original"].get("maintenance"):
        if "architecture" in doc:
            summary["architecture"] = dict(
                doc["architecture"],
                findings=[
                    {k: f[k] for k in ("rule", "path", "line", "symbol", "change")}
                    for f in doc["findings"]
                    if f["rule"].startswith("ARCH_")
                ][:20],
            )
            if doc["architecture"]["affected"]:
                name = f"attempts/{m['attempt']:03d}/verification.json"
                saved = json.loads(
                    replay.read_checked(run.path / name, m["artifacts"][name])
                )
                summary["untrusted_design_proposal"] = saved["design_proposal"]
        summary["maintenance"] = dict(
            documentation=doc["documentation"],
            guides=doc["guides"],
            reason=doc["reason"],
            challenge="Check changed public behavior, examples and defaults against the mapped guide. Cite concrete discrepancies.",
        )
    return ReviewInput(
        task=task,
        base_commit=m["base_commit"],
        patch_sha256=r["patch_sha256"],
        diff=patch.decode(),
        original=original,
        candidate=candidate,
        verification={"status": "passed", "exit_code": 0, **summary}
        if "harness" in m
        else {**m["original"], **summary},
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
    return review_once(
        run.path,
        request,
        context_error,
        dict(
            scope="saved",
            base_commit=r["base_commit"],
            patch_sha256=r["patch_sha256"],
            candidate_sha256=r.get("candidate_sha256"),
        ),
        mode=mode,
        provider=provider,
        model=model,
        fixtures=fixtures,
        run=run,
        standalone=standalone,
        iteration=len(history) + 1,
    )


def review_once(
    folder,
    request,
    context_error,
    scope,
    *,
    mode,
    provider,
    model,
    fixtures,
    run=None,
    standalone=True,
    iteration=1,
):
    r = run.report if run else {}
    reviewer: Reviewer
    if fixtures is not None:
        reviewer = ScriptedReviewer(fixtures, iteration)
    else:
        options = {}
        if r.get("review_profile") and not standalone:
            options = dict(out=run.path.parent, approved=r["review_runtime"])
        reviewer = REVIEWERS[provider](model, **options)
    record = dict(
        schema_version=1,
        review_id=uuid4().hex,
        run_id=r.get("run_id"),
        mode=mode,
        standalone=standalone,
        iteration=iteration,
        attempt=len(r["attempts"]) if run else None,
        **scope,
        policy="enforced-v2" if mode == "enforced" else "advisory-v1",
        verification_status="passed" if run else "unverified",
        execution_type="scripted" if fixtures else "live",
        provider="scripted" if fixtures else provider,
        model="fixture-v1" if fixtures else model,
        started=now(),
        verdict=None,
        findings=[],
    )
    if run:
        if request is not None and not standalone and r.get("repair_policy"):
            r["repair_budget"]["reviewer_calls"] += 1
            run.save()
        run.event("reviewing", review_id=record["review_id"], attempt=record["attempt"])
    start = time.monotonic()
    deadline = False
    if request is None:
        record.update(status="failed", error=context_error)
    else:
        try:
            raw = reviewer.review(request, r.get("agent_timeout_seconds", 300))
            if not standalone and r.get("issue_grant"):
                from ..issue_delivery import recheck

                recheck(run)
            if len(raw) > 128000:
                raise ValueError("Oversized review")
            decision = ReviewResult.model_validate_json(raw)
            for f in decision.findings:
                source = request.candidate.get(f.file, request.original.get(f.file))
                if source is None or f.line > max(1, len(source.splitlines())):
                    raise ValueError("Unknown finding location")
            record.update(decision.model_dump(exclude_none=True), status="completed")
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
    if r.get("review_profile") and not standalone:
        record.update(
            profile=r["review_profile"],
            **r["review_runtime"],
            observed_model=reviewer.observed_model,
        )
    record["complete"] = record["verdict"] in ("passed", "changes_requested")
    record["recommended_action"] = {
        "passed": "human_review" if run else "verify",
        "changes_requested": "address_findings",
    }.get(record["verdict"], "triage")
    record["decision"] = decide(record)
    if (
        record["decision"]["blocked"]
        or record["decision"]["reason"] == "human_intervention"
    ):
        record["recommended_action"] = {
            "human_intervention": "human_intervention",
            "confirmed_defect": "review_repair_eligibility",
            "investigate": "investigate",
        }.get(record["decision"]["reason"], "triage")
    folder = folder / "reviews"
    folder.mkdir(mode=0o700, exist_ok=True)
    artifact = folder / (record["review_id"] + ".json")
    data = (json.dumps(record, indent=2) + "\n").encode()
    with artifact.open("xb") as file:
        file.write(data)
    artifact.chmod(0o400)
    record["artifact_sha256"] = hashlib.sha256(data).hexdigest()
    if not run:
        return record
    r["reviews"].append(record)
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
    """Only a successful deterministic attempt may reach this gate."""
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
        or (last["verdict"] == "insufficient_evidence" and not last["findings"])
    ):
        if last:
            validate_review(run, last, replay.recorded_manifest(run, running=True))
        fixtures = r.get("review_fixtures")
        last = evaluate(
            run,
            mode=mode,
            fixtures=Path(fixtures) if fixtures else None,
            model=r.get("review_model"),
            provider=r.get("review_agent", DEFAULT_REVIEWER),
        )
    decision = assess(run, last)
    if decision["blocked"]:
        repair = handoff(run, last, decision)
        if repair:
            return repair
        raise RuntimeError(
            "Review blocked: "
            + decision["reason"]
            + (" (" + last["error"] + ")" if last.get("error") else "")
        )
