import hashlib
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import harness, replay, verification, workspace
from ..agents import Agent
from ..artifacts import Run, write
from ..harness.config import Harness
from ..models import Request, Task, Verification
from ..test_quality import flags, test_path
from ..verification import image_id
from .review import gate


def checked(path: Path, digest: str):
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError(f"Input changed: {path.name}")
    return path


def is_documentation(name: str) -> bool:
    path = Path(name.lower())
    return (
        path.suffix in {".md", ".mdx", ".markdown", ".rst", ".adoc", ".asciidoc"}
        or (
            path.stem in {"readme", "changelog", "contributing", "authors"}
            and path.suffix in {"", ".txt"}
        )
        or (path.suffix == ".txt" and path.parts[0] in {"doc", "docs"})
    )


def propose(run, agent, request, repair_of):
    report = run.report
    run.event(
        "generating",
        attempt=request.attempt,
        feedback_bytes=len(request.feedback.encode()),
    )
    called = time.monotonic()
    try:
        return agent.propose(request, report.get("agent_timeout_seconds", 300))
    finally:
        report.setdefault("agent_calls", []).append(
            dict(
                attempt=request.attempt,
                review_repair_of=repair_of,
                duration_seconds=round(time.monotonic() - called, 3),
                usage=getattr(agent, "usage", None),
            )
        )


def deliver(
    run: Run,
    repo: Path,
    task: Task,
    spec: Verification | Harness,
    tests: Path,
    agent: Agent,
    retries: int,
):
    report = run.report
    image = (
        spec.image
        if isinstance(spec, Harness)
        else image_id(report.get("image_id", spec.image))
    )
    with TemporaryDirectory() as tmp:
        root = Path(tmp) / "source"
        base = workspace.snapshot(repo, root, report.get("base_commit"))
        report.update(
            repo=str(repo),
            task_kind=task.kind,
            base_commit=base,
            agent_version=agent.version,
            image_id=image,
            verification_timeout_seconds=spec.timeout_seconds,
        )
        run.save()
        if task.kind == "functional" and "baseline" not in report:
            workspace.prepare_source(root)
            run.event("checking_baseline")
            if isinstance(spec, Harness):
                baseline = harness.verify(root, spec, run.path, run.path / "baseline")
                acceptance = [
                    c
                    for c in baseline["project_checks"]
                    if c["name"] in ("browser", "data")
                ]
                if any(c["exit_code"] == 124 for c in acceptance):
                    raise RuntimeError(
                        "Check baseline runtime dependencies and timeout limits"
                    )
                already_passes = all(c["status"] == "passed" for c in acceptance)
            else:
                suite = Path(tmp) / "test_acceptance.py"
                suite.write_bytes(tests.read_bytes())
                baseline = verification.verify(
                    root, spec, suite, image, spec.timeout_seconds
                )
                already_passes = baseline["status"] == "passed"
            write(run.path / "baseline.json", baseline)
            if baseline["status"] == "timeout":
                raise RuntimeError("Baseline verification timed out")
            report["baseline"] = {k: v for k, v in baseline.items() if k != "output"}
            if already_passes:
                run.finish(
                    "failed",
                    failure_class="terminal",
                    error="Acceptance checks already pass on the base commit. Submit a task with a check that demonstrates the missing behavior.",
                )
                return
            run.save()
        attempts = report["attempts"]
        feedback = ""
        failed = {
            a["patch_sha256"]
            for a in attempts
            if a.get("patch_sha256") and a["status"] == "failed"
        }
        # A blocked verifier may leave a saved patch without a completed check.
        pending = report.get("patch_attempt", 0) > len(attempts)
        if "patch_sha256" in report:
            saved = checked(
                run.path
                / "attempts"
                / f"{report['patch_attempt']:03d}"
                / "change.patch",
                report["patch_sha256"],
            )
            if "candidate_sha256" in report:
                replay.apply_checked(root, saved, report["candidate_sha256"], 0o644)
            else:
                workspace.git(root, "apply", "--index", str(saved.resolve()))
        if attempts:
            feedback = attempts[-1].get("feedback", "")
            if attempts[-1]["status"] == "repeated":
                run.finish("failed", failure_class="terminal")
                return
        while True:
            repair_of = None
            if not pending and attempts and attempts[-1]["status"] == "passed":
                repair = gate(run)
                if not repair:
                    run.finish("passed")
                    return
                repair_of, feedback = repair
            number = len(attempts) + 1
            if number > retries + 1:
                break
            start = time.monotonic()
            folder = run.path / "attempts" / f"{number:03d}"
            folder.mkdir(parents=True, exist_ok=True)
            try:
                if pending:
                    patch = saved.read_bytes()
                    repair_of = report["agent_calls"][-1]["review_repair_of"]
                    pending = False
                else:
                    request = Request(
                        task=task,
                        sources=workspace.context(root, task),
                        attempt=number,
                        feedback=feedback,
                    )
                    proposal = propose(run, agent, request, repair_of)
                    patch = workspace.apply(
                        root,
                        task,
                        proposal,
                        protect_checks=isinstance(spec, Harness) or bool(spec.checks),
                    )
                    if not patch:
                        raise ValueError("No changes from base commit")
            except subprocess.TimeoutExpired as exc:
                if exc.cmd[0] == "git":
                    raise
                result = {"status": "timeout", "output": "Agent timed out"}
            except ValueError:
                result = {
                    "status": "rejected",
                    "output": "Return a valid, non-empty change to unique allowed text files only.",
                }
            else:
                digest = hashlib.sha256(patch).hexdigest()
                changed_files = (
                    workspace.git(root, "diff", "--cached", "--name-only", "-z")
                    .decode()
                    .split("\0")[:-1]
                )
                if digest != report.get("patch_sha256"):
                    report.pop("manifest_sha256", None)
                    (run.path / "manifest.json").unlink(missing_ok=True)
                report.pop("candidate_sha256", None)
                report.update(
                    patch="change.patch",
                    patch_sha256=digest,
                    patch_attempt=number,
                    changed_files=changed_files,
                )
                (run.path / "change.patch").write_bytes(patch)
                (folder / "change.patch").write_bytes(patch)
                docs_only = all(map(is_documentation, changed_files))
                warnings = {}
                for name in changed_files:
                    if test_path(name) and name.endswith(".py"):
                        issues = flags((root / name).read_text())
                        if workspace.git(root, "ls-tree", "HEAD", "--", name):
                            issues.append("existing_verification_changed")
                        if issues:
                            warnings[name] = issues
                if (
                    task.kind == "functional"
                    and not docs_only
                    and all(test_path(n) or is_documentation(n) for n in changed_files)
                ):
                    result = dict(
                        status="rejected",
                        output="Functional work requires implementation beyond tests and documentation.",
                    )
                elif task.kind == "functional" and docs_only:
                    result = {
                        "status": "rejected",
                        "output": "Functional tasks require a behavioral change beyond documentation.",
                    }
                elif task.kind == "documentation" and not docs_only:
                    result = {
                        "status": "rejected",
                        "output": "Documentation tasks may only change documentation files.",
                    }
                elif digest in failed:
                    result = {
                        "status": "repeated",
                        "output": "Previously failed candidate",
                    }
                else:
                    workspace.prepare_source(root)
                    report["candidate_sha256"] = replay.tree_hash(root)
                    run.save()
                    with TemporaryDirectory() as candidate:
                        checkout = Path(candidate)
                        (checkout / "change.patch").write_bytes(
                            replay.read_checked(run.path / "change.patch", digest)
                        )
                        verified = replay.reconstruct(
                            checkout, {**report, "file_mode": 0o644}
                        )
                        run.event("verifying", attempt=number)
                        result = harness.verify_candidate(
                            verified, spec, tests, folder, image
                        )
                    if result["status"] == "failed":
                        failed.add(digest)
                if warnings:
                    result["test_quality_flags"] = warnings
                result["patch_sha256"] = digest
            if repair_of:
                result["review_repair_of"] = repair_of
            feedback = result.pop("output")
            result.update(
                number=number, attempt_seconds=round(time.monotonic() - start, 3)
            )
            if result["status"] != "passed":
                result.update(
                    failure_class="recoverable"
                    if result["status"] != "repeated"
                    else "terminal",
                    feedback=feedback,
                )
            write(folder / "verification.json", {**result, "output": feedback})
            if "patch_sha256" in result and "exit_code" in result:
                replay.record(run, root, result)
            attempts.append(result)
            run.event("attempt_finished", attempt=number, result=result["status"])
            run.save()
            if result["status"] == "repeated":
                break
        run.finish("failed", failure_class="terminal")
