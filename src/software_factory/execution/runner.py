import hashlib
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import replay, verification, workspace
from ..agents import Agent
from ..artifacts import Run, write
from ..models import Request, Task, Verification
from ..verification import image_id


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


def deliver(
    run: Run,
    repo: Path,
    task: Task,
    spec: Verification,
    tests: Path,
    agent: Agent,
    retries: int,
):
    report = run.report
    image = image_id(report.get("image_id", spec.image))
    with TemporaryDirectory() as tmp:
        root = Path(tmp) / "source"
        base = workspace.snapshot(repo, root, report.get("base_commit"))
        suite = Path(tmp) / "test_acceptance.py"
        suite.write_bytes(tests.read_bytes())
        report.update(
            task_kind=task.kind,
            base_commit=base,
            agent_version=agent.version,
            image_id=image,
            verification_timeout_seconds=spec.timeout_seconds,
        )
        run.save()
        if task.kind == "functional" and "baseline" not in report:
            run.event("checking_baseline")
            baseline = verification.verify(
                root, spec, suite, image, spec.timeout_seconds
            )
            write(run.path / "baseline.json", baseline)
            if baseline["status"] == "timeout":
                raise RuntimeError("Baseline verification timed out")
            report["baseline"] = {k: v for k, v in baseline.items() if k != "output"}
            if baseline["status"] != "failed":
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
        if attempts:
            last = attempts[-1]
            feedback = last.get("feedback", "")
            if "patch_sha256" in report:
                patch = checked(
                    run.path
                    / "attempts"
                    / f"{report['patch_attempt']:03d}"
                    / "change.patch",
                    report["patch_sha256"],
                )
                workspace.git(root, "apply", "--index", str(patch.resolve()))
            if last["status"] == "passed":
                run.finish("passed")
                return
            if last["status"] == "repeated":
                run.finish("failed", failure_class="terminal")
                return
        for number in range(len(attempts) + 1, retries + 2):
            start = time.monotonic()
            folder = run.path / "attempts" / f"{number:03d}"
            folder.mkdir(parents=True, exist_ok=True)
            run.event(
                "generating", attempt=number, feedback_bytes=len(feedback.encode())
            )
            request = Request(
                task=task,
                sources=workspace.context(root, task),
                attempt=number,
                feedback=feedback,
            )
            try:
                called = time.monotonic()
                try:
                    proposal = agent.propose(
                        request, report.get("agent_timeout_seconds", 300)
                    )
                finally:
                    report.setdefault("agent_calls", []).append(
                        dict(
                            attempt=number,
                            duration_seconds=round(time.monotonic() - called, 3),
                            usage=getattr(agent, "usage", None),
                        )
                    )
                patch = workspace.apply(
                    root, task, proposal, protect_checks=bool(spec.checks)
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
                (folder / "change.patch").write_bytes(patch)
                digest = hashlib.sha256(patch).hexdigest()
                changed_files = (
                    workspace.git(root, "diff", "--cached", "--name-only", "-z")
                    .decode()
                    .split("\0")[:-1]
                )
                docs_only = all(map(is_documentation, changed_files))
                if task.kind == "functional" and docs_only:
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
                    run.event("verifying", attempt=number)
                    result = verification.verify_candidate(root, spec, suite, image)
                    if result["status"] == "failed":
                        failed.add(digest)
                result["patch_sha256"] = digest
                if digest != report.get("patch_sha256") and "exit_code" not in result:
                    report.pop("manifest_sha256", None)
                    (run.path / "manifest.json").unlink(missing_ok=True)
                report.update(
                    patch="change.patch",
                    patch_sha256=digest,
                    patch_attempt=number,
                    changed_files=changed_files,
                )
                (run.path / "change.patch").write_bytes(patch)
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
            if result["status"] == "passed":
                run.finish("passed")
                return
            if result["status"] == "repeated":
                break
        run.finish("failed", failure_class="terminal")
