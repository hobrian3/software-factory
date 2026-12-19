"""Private projections of existing evidence. No new task or acceptance states."""

import json
import re
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
from tempfile import gettempdir
from typing import Literal

from .artifacts import connect, now
from .verification.final_image import fingerprint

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


def query(db, repo, key=None):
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
            confirmations[item["run_id"], item["check_sha256"]] = item
        elif key is None or item["id"] == key:
            results.append(item)
    for item in results:
        if correction := links.get(item["id"]):
            item["correction"] = correction
            check = confirmations.get(
                (correction["confirming_run"], correction["regression_sha256"])
            )
            if check:
                correction.update(regression=check["check"], check_id=check["id"])
    if key is not None:
        if not results:
            raise ValueError("Unknown finding for this repository")
        return results[0]
    return sorted(results, key=lambda r: r["finished"], reverse=True)


def link(db, repo, key, fix, regression, confirm):
    original = query(db, repo, key)
    digest = fingerprint(regression)
    for item in outcomes(db, repo):
        if (
            item["run_id"] == confirm
            and item["status"] == "passed"
            and item["revision"] == fix
            and item["check_sha256"] == digest
            and item["finished"] > original["finished"]
            and (
                original["origin"] != "image"
                or item["origin"] == "image"
                and original["profile_sha256"] == item["profile_sha256"]
            )
        ):
            break
    else:
        raise ValueError(
            "Select a later passing run for this repository, revision and check with matching image policy"
        )
    with db:
        row = (key, fix, digest, confirm)
        db.execute("INSERT OR IGNORE INTO finding_links_v1 VALUES(?,?,?,?)", row)
        if (
            db.execute("SELECT * FROM finding_links_v1 WHERE id=?", (key,)).fetchone()
            != row
        ):
            raise ValueError("Finding already linked to a different correction")
    return query(db, repo, key)
