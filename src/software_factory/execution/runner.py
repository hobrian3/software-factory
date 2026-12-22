import hashlib
import json
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import harness, replay, verification, workspace
from ..agents import Agent
from ..agents.base import ProviderUnavailable
from ..artifacts import Run, write
from ..harness.config import Harness
from ..harness.requirements import coverage, outcomes, reproduced
from ..models import Request, Task, Verification
from ..test_quality import flags, test_path
from ..verification.engine import image_id
from .repair import recheck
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


def recheck_issue(run):
    if run.report.get("issue_grant"):
        from ..issue_delivery import recheck as validate

        validate(run)


def propose(run, agent, request, repair_of):
    recheck_issue(run)
    report = run.report
    run.event(
        "generating",
        attempt=request.attempt,
        feedback_bytes=len(request.feedback.encode()),
    )
    call = dict(attempt=request.attempt, review_repair_of=repair_of)
    report.setdefault("agent_calls", []).append(call)
    if repair_of in report.get("repair_origins", {}):
        # A hard stop before checkpointing the patch leaves dispatch ambiguous.
        report["repair_dispatch"] = request.attempt
        run.save()
    called = time.monotonic()
    try:
        proposal = agent.propose(request, report.get("agent_timeout_seconds", 300))
        recheck_issue(run)
    except (FileNotFoundError, PermissionError, ProviderUnavailable):
        call["status"] = "unavailable"
        report.pop("repair_dispatch", None)
        raise
    except Exception as exc:
        if "repair_dispatch" in report:
            # A provider can finish generating before its process dies or times out.
            call["status"] = "interrupted"
            reason = "repair provider interrupted"
            if isinstance(exc, (TimeoutError, subprocess.TimeoutExpired)):
                reason = "repair provider timed out"
            elif isinstance(exc, subprocess.CalledProcessError) and exc.returncode < 0:
                reason = f"repair provider terminated by signal {-exc.returncode}"
            raise RuntimeError(
                f"Review blocked: {reason}; inspect the run before retrying"
            ) from exc
        call["status"] = "failed"
        raise
    else:
        report.pop("repair_dispatch", None)
        return proposal
    finally:
        call.update(
            duration_seconds=round(time.monotonic() - called, 3),
            usage=getattr(agent, "usage", None),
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
    if "repair_dispatch" in report:
        raise RuntimeError(
            "Review blocked: repair interrupted before candidate checkpoint; inspect the run"
        )
    image = (
        spec.image
        if isinstance(spec, Harness)
        else image_id(report.get("image_id", spec.image))
    )
    with TemporaryDirectory() as tmp:
        root = Path(tmp) / "source"
        base = workspace.snapshot(repo, root, report.get("base_commit"))
        if selection := report.get("maintenance_selection"):
            from .. import maintenance

            config = maintenance.approved(root, base, selection[1])
            for boundary in config.boundaries:
                if boundary.decision in task.allowed_paths:
                    raise RuntimeError(
                        "Preserve approved architecture records. Supersede in a separate decision."
                    )
                if boundary.source in task.allowed_paths and (
                    report.get("review_mode") != "enforced"
                    or boundary.decision not in task.context
                    or checked(
                        workspace.safe_file(root, boundary.decision), boundary.sha256
                    )
                    .stat()
                    .st_size
                    > 64000
                ):
                    raise RuntimeError(
                        f"Require enforced review and approved read-only task context for {boundary.decision}"
                    )
        policy = getattr(spec, "test_integrity", None)
        mapping = report.get("requirements")
        if mapping:
            checked(
                workspace.safe_file(root, mapping["spec"]),
                report["extra_inputs"]["spec.md"],
            )
            if "baseline_sha256" in report:
                checked(run.path / "baseline.json", report["baseline_sha256"])
        report.update(
            repo=str(repo),
            task_kind=task.kind,
            base_commit=base,
            agent_version=agent.version,
            image_id=image,
            verification_timeout_seconds=spec.timeout_seconds,
        )
        run.save()
        if task.kind == "functional" and (
            "baseline" not in report or (mapping and "baseline_sha256" not in report)
        ):
            workspace.prepare_source(root)
            run.event("checking_baseline")
            if isinstance(spec, Harness):
                baseline = harness.verify(root, spec, run.path, run.path / "baseline")
                acceptance = [
                    c
                    for c in baseline["project_checks"]
                    if c["name"] in ("browser", "data")
                ]
                if not mapping and any(c["exit_code"] == 124 for c in acceptance):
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
            if mapping:
                if any(
                    c["exit_code"] == 124 and c["required"]
                    for c in baseline["project_checks"]
                ):
                    raise RuntimeError("Required baseline check timed out")
                already_passes = not reproduced(mapping, baseline)
            if mapping or policy:
                report["baseline_sha256"] = hashlib.sha256(
                    (run.path / "baseline.json").read_bytes()
                ).hexdigest()
            if already_passes:
                run.finish(
                    "failed",
                    failure_class="terminal",
                    error="Baseline must reproduce the mapped failures and pass all controls and mandatory checks."
                    if mapping
                    else "Acceptance checks already pass on the base commit. Submit a task with a check that demonstrates the missing behavior.",
                )
                return
            run.save()
        if policy:
            baseline = json.loads(
                replay.read_checked(
                    run.path / "baseline.json", report["baseline_sha256"]
                )
            )
            baseline.pop("output", None)
            if baseline != report["baseline"]:
                raise ValueError("Test integrity baseline mismatch")
            if policy.mode == "enforce" and baseline["pytest"]["status"] != "complete":
                report["integrity_hold"] = {
                    "decision": "unverified",
                    "reason": "baseline_" + baseline["pytest"]["reason"],
                }
                report.pop("baseline")
                report.pop("baseline_sha256")
                raise RuntimeError(
                    "Test integrity baseline unverified. Inspect pytest collection and execution."
                )
            if (
                report.get("integrity_hold", {})
                .get("reason", "")
                .startswith("baseline_")
            ):
                report.pop("integrity_hold")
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
        if policy and attempts and not pending and attempts[-1]["status"] == "passed":
            replay.recorded_manifest(run, running=True)
        if attempts:
            feedback = attempts[-1].get("feedback", "")
            if attempts[-1]["status"] == "repeated":
                run.finish("failed", failure_class="terminal")
                return
        while True:
            repair_of = None
            if (
                not pending
                and attempts
                and attempts[-1].get("review_repair_of")
                in report.get("repair_origins", {})
            ):
                recheck(run, attempts[-1])
            if not pending and attempts and attempts[-1]["status"] == "passed":
                recheck_issue(run)
                repair = gate(run)
                recheck_issue(run)
                if not repair:
                    run.finish("passed")
                    return
                if len(attempts) >= retries + 1:
                    raise RuntimeError(
                        "Review blocked: unresolved findings, repair budget exhausted"
                    )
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
                    if report.get("maintenance_selection") and config.boundaries:
                        report["design_proposal"] = proposal.summary.strip()[:3000]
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
                if policy:
                    if not set(changed_files) <= set(task.allowed_paths):
                        raise ValueError("Cumulative patch outside approved scope")
                    workspace.protect(root, changed_files)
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
                from ..maintenance.architecture import scope

                report["architecture_impact"] = scope(changed_files, patch)
                docs_only = all(map(is_documentation, changed_files))
                warnings = {}
                for name in changed_files:
                    if test_path(name) and name.endswith(".py"):
                        issues = flags(
                            (root / name).read_text(), integrity=bool(policy)
                        )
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
                        if mapping:
                            checked(
                                workspace.safe_file(verified, mapping["spec"]),
                                report["extra_inputs"]["spec.md"],
                            )
                            for name, expected in report["extra_inputs"].items():
                                checked(run.path / name, expected)
                        result = harness.verify_candidate(
                            verified, spec, tests, folder, image
                        )
                        if selection := report.get("maintenance_selection"):
                            from .. import maintenance

                            evidence = maintenance.candidate(
                                verified, base, selection, result
                            )
                            if evidence.get("architecture", {}).get("affected"):
                                if not report.get("design_proposal"):
                                    raise RuntimeError(
                                        "Missing implementation design rationale"
                                    )
                                result["design_proposal"] = report["design_proposal"]
                            if "architecture" in evidence:
                                report["architecture_impact"].update(
                                    evidence["architecture"]
                                )
                            with run.db:
                                maintenance.schema(run.db)
                                maintenance.store(run.db, evidence, "candidate")
                    if (
                        mapping
                        and result["status"] == "passed"
                        and any(
                            outcomes(result).get(row["check_id"]) != "passed"
                            for row in mapping["requirements"]
                        )
                    ):
                        raise RuntimeError("Missing passing requirement evidence")
                    if policy:
                        result["test_integrity"] = harness.integrity.decision(
                            policy,
                            report["baseline"],
                            result,
                            run_id=report["run_id"],
                            base_commit=base,
                            candidate_sha256=report["candidate_sha256"],
                            patch_sha256=digest,
                            attempt=number,
                            verification_sha256=report["verification_sha256"],
                            baseline_sha256=report["baseline_sha256"],
                        )
                        if report.get("maintenance_selection"):
                            maintenance.integrity_failure(run.db, report, result)
                        report.pop("integrity_hold", None)
                        try:
                            harness.integrity.enforce(result)
                        except RuntimeError:
                            report["integrity_hold"] = result["test_integrity"]
                            write(folder / "unverified.json", result)
                            raise
                    if result["status"] == "failed":
                        failed.add(digest)
                if "candidate_sha256" in report and "exit_code" in result:
                    result["candidate_sha256"] = report["candidate_sha256"]
                if warnings:
                    result["test_quality_flags"] = warnings
                result["patch_sha256"] = digest
            if repair_of:
                result["review_repair_of"] = repair_of
                if (
                    repair_of in report.get("repair_origins", {})
                    and "exit_code" in result
                ):
                    report["pending_recheck"] = number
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
            if mapping:
                result["coverage"] = coverage(
                    mapping,
                    report["baseline"],
                    result,
                    f"attempts/{number:03d}/verification.json#",
                )
            write(folder / "verification.json", {**result, "output": feedback})
            if "patch_sha256" in result and "exit_code" in result:
                replay.record(run, root, result)
            attempts.append(result)
            run.event("attempt_finished", attempt=number, result=result["status"])
            run.save()
            if result["status"] == "repeated" and not repair_of:
                break
        run.finish("failed", failure_class="terminal")
