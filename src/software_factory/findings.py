"""Private projections of existing evidence. No new task or acceptance states."""

import json
import re
import subprocess
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
from tempfile import gettempdir
from typing import Literal

from .artifacts import Run, connect, now
from .replay import compatible, recorded_manifest
from .verification.final_image import fingerprint
from .workspace import revision as resolve_commit

Observation = Literal[
    "permission-denied",
    "startup-exit",
    "readiness-timeout",
    "unexpected-response",
    "check-failure",
]
FAILED = {"failed", "timeout", "blocked", "rejected"}


def storage(out, source):
    temporary = any(
        out.resolve().is_relative_to(path.resolve())
        for path in (Path(gettempdir()), Path("/tmp"), Path("/var/tmp"))
    )
    result = dict(source=source, mode="temporary" if temporary else "persistent")
    if temporary:
        result["warning"] = (
            "Temporary state may disappear. Use a durable FACTORY_HOME for regular work."
        )
    return result


@contextmanager
def database(out, repo):
    if out.resolve().is_relative_to(repo.resolve()):
        raise ValueError("Keep private state outside the repository")
    with closing(connect(out)) as db:
        schema(db)
        yield db


def schema(db):
    # Only operator annotations need additional storage. Never copy task reports.
    db.execute(
        "CREATE TABLE IF NOT EXISTS finding_notes_v1 (id TEXT PRIMARY KEY, repository TEXT, revision TEXT, created TEXT, observation TEXT, evidence TEXT)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS finding_links_v1 (id TEXT PRIMARY KEY, revision TEXT, regression TEXT, confirmation TEXT)"
    )


def note(db, repo, revision, observation, evidence):
    if not re.fullmatch("[a-f0-9]{64}", evidence):
        raise ValueError("Use an opaque evidence SHA-256")
    repository = fingerprint(str(repo))
    key = "note-" + fingerprint(repository + revision + observation + evidence)
    with db:
        db.execute(
            "INSERT OR IGNORE INTO finding_notes_v1 VALUES(?,?,?,?,?,?)",
            (key, repository, revision, now(), observation, evidence),
        )
    return key


def outcomes(db, repo):
    repository = fingerprint(str(repo))
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='image_checks_v1'"
    ).fetchone():
        for key, raw in db.execute(
            "SELECT id,report FROM image_checks_v1 WHERE json_extract(report,'$.repository')=?",
            (repository,),
        ):
            r = json.loads(raw)
            yield dict(
                id=key,
                origin="image",
                evidence=key,
                check_sha256=fingerprint("final-image"),
                **{
                    field: r[field]
                    for field in (
                        "run_id",
                        "repository",
                        "revision",
                        "check",
                        "profile_sha256",
                        "verifier_sha256",
                        "candidate_eligible",
                        "status",
                        "category",
                        "finished",
                        "image_id",
                        "deployment_digest",
                        "platform",
                        "exit_code",
                        "observation",
                        "uid",
                    )
                    if field in r
                },
            )
    for key, raw in db.execute(
        "SELECT id,report FROM tasks WHERE json_extract(report,'$.repo')=?",
        (str(repo),),
    ):
        report = json.loads(raw)
        if not re.fullmatch("[a-f0-9]{32}", key):
            continue
        # Legacy reports can contain arbitrary text. Never index names, logs or feedback.
        revision = report.get("base_commit", "")
        profile = report.get("verification_sha256", "")
        base = dict(
            run_id=key,
            origin="run",
            repository=repository,
            revision=revision
            if re.fullmatch("[a-f0-9]{40,64}", revision or "")
            else None,
            profile_sha256=profile
            if re.fullmatch("[a-f0-9]{64}", profile or "")
            else None,
            finished=datetime.fromisoformat(
                report.get("finished") or report["submitted"]
            ).isoformat(),
        )
        for n, attempt in enumerate(report.get("attempts", []), 1):
            checks = attempt.get("project_checks", [])
            for i, check in enumerate(checks, 1):
                status = check.get("status")
                if (
                    status in FAILED
                    or status == "passed"
                    and report["status"] == "passed"
                    and n == len(report["attempts"])
                ):
                    yield dict(
                        base,
                        id=f"{key}-{n}-{i}",
                        evidence=f"{key}/attempts/{n:03d}",
                        check="project",
                        check_sha256=fingerprint(check["name"]),
                        category="project_check",
                        status=status,
                    )
            if attempt.get("status") in FAILED and not any(
                c.get("status") in FAILED for c in checks
            ):
                yield dict(
                    base,
                    id=f"{key}-{n}",
                    evidence=f"{key}/attempts/{n:03d}",
                    check="verification",
                    check_sha256=fingerprint("verification"),
                    category="verification",
                    status=attempt["status"],
                )
        if (
            report["status"] in FAILED
            and not any(a.get("status") in FAILED for a in report.get("attempts", []))
            or report["status"] == "passed"
        ):
            yield dict(
                base,
                id=key,
                evidence=key,
                check="run",
                check_sha256=fingerprint("run"),
                category=report.get("failure_class")
                if report.get("failure_class")
                in {"terminal", "operator_required", "recoverable"}
                else "run",
                status=report["status"],
            )
    for key, revision, created, observation, evidence in db.execute(
        "SELECT id,revision,created,observation,evidence FROM finding_notes_v1 WHERE repository=?",
        (repository,),
    ):
        yield dict(
            id=key,
            repository=repository,
            origin="external",
            revision=revision,
            finished=created,
            category=observation,
            evidence=evidence,
            status="observed",
            run_id=None,
        )


def project_manifest(db, out, item):
    run = Run.load(out, db, item["run_id"])
    manifest = recorded_manifest(run)
    attempt, index = map(int, item["id"].split("-")[1:])
    check = manifest["original"]["project_checks"][index - 1]
    if (
        manifest["attempt"] != attempt
        or manifest["repo"] != run.report["repo"]
        or manifest["base_commit"] != item["revision"]
        or manifest["artifacts"]["verification.toml"] != item["profile_sha256"]
        or fingerprint(check["name"]) != item["check_sha256"]
        or check["status"] != item["status"]
        or not manifest["environment"].get("verifier_sha256")
        or (
            "runtime_images" in run.report
            and not manifest.get("harness", {}).get("sha256")
        )
    ):
        raise ValueError("Missing matching project check evidence")
    inputs = manifest["artifacts"]
    return manifest["environment"], (
        manifest.get("harness"),
        manifest["image_id"],
        inputs["acceptance.py"],
        inputs.get("cases.json"),
        inputs.get("approved.png"),
    )


def validate(db, out, repo, original, check, fix):
    if not check or check["finished"] <= original["finished"]:
        raise ValueError("Select a later passing check for this repository")
    if (
        not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", fix)
        or resolve_commit(repo, fix) != fix
    ):
        raise ValueError("Use the full fix commit ID")
    if check["revision"] != fix or resolve_commit(repo, check["revision"]) != fix:
        raise ValueError("Fix must match the confirming run's commit")
    if original.get("check") not in ("project", "final-image"):
        return "unverified"
    if (
        original["origin"] != check["origin"]
        or original["check"] != check["check"]
        or original["check_sha256"] != check["check_sha256"]
        or not original["profile_sha256"]
        or original["profile_sha256"] != check["profile_sha256"]
    ):
        raise ValueError("Require the original check and verification profile")
    if original["origin"] == "image":
        valid = original["verifier_sha256"] == check["verifier_sha256"]
    else:
        before, original_inputs = project_manifest(db, out, original)
        after, confirming_inputs = project_manifest(db, out, check)
        valid = compatible(before, after) and original_inputs == confirming_inputs
    if not valid:
        raise ValueError("Incompatible verification evidence")
    return "verified"


def query(db, out, repo, key=None):
    links = {
        row[0]: dict(
            fix_revision=row[1], regression_sha256=row[2], confirming_run=row[3]
        )
        for row in db.execute(
            "SELECT id,revision,regression,confirmation FROM finding_links_v1"
        )
    }
    results = []
    confirmations = {}
    for item in outcomes(db, repo):
        if item["status"] == "passed":
            confirmations.setdefault((item["run_id"], item["check_sha256"]), item)
        elif key is None or item["id"] == key:
            results.append(item)
    for item in results:
        if correction := links.get(item["id"]):
            item["correction"] = correction
            check = confirmations.get(
                (correction["confirming_run"], correction["regression_sha256"])
            )
            correction["verification"] = "unverified"
            try:
                correction["verification"] = validate(
                    db, out, repo, item, check, correction["fix_revision"]
                )
            except (
                ValueError,
                OSError,
                subprocess.SubprocessError,
                KeyError,
                IndexError,
                TypeError,
            ):
                # Preserve historical associations even if their proof is no longer available.
                continue
            correction.update(regression=check["check"], check_id=check["id"])
    if key is not None:
        if not results:
            raise ValueError("Unknown finding for this repository")
        return results[0]
    return sorted(results, key=lambda r: r["finished"], reverse=True)


def link(db, out, repo, key, fix, regression, confirm):
    original = query(db, out, repo, key)
    digest = fingerprint(regression)
    check = next(
        (
            item
            for item in outcomes(db, repo)
            if item["run_id"] == confirm
            and item["status"] == "passed"
            and item["check_sha256"] == digest
        ),
        None,
    )
    validate(db, out, repo, original, check, fix)
    with db:
        row = (key, fix, digest, confirm)
        db.execute("INSERT OR IGNORE INTO finding_links_v1 VALUES(?,?,?,?)", row)
        if (
            db.execute("SELECT * FROM finding_links_v1 WHERE id=?", (key,)).fetchone()
            != row
        ):
            raise ValueError("Finding already linked to a different correction")
    return query(db, out, repo, key)
