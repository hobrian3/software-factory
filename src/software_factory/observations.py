"""Private operational facts. Never use these projections for delivery decisions."""

import hashlib
import json
import os
import re
import sqlite3
import subprocess
from contextlib import closing
from functools import cache
from importlib.metadata import version
from pathlib import Path
from uuid import uuid4

from .artifacts import connect, now

# A reason describes a symptom, never a diagnosis from arbitrary application output.
RULES = {
    "artifact_path_not_approved": (
        "FACTORY_FEATURE_GAP",
        "possible",
        "Check the approved artifact prefix and repository boundary first.",
    ),
    "lock_rejected": (
        "APPLICATION_CONFIGURATION",
        "high",
        "Validate lock syntax and required hashes.",
    ),
    "hash_mismatch": (
        "OPERATOR_ACTION_REQUIRED",
        "high",
        "Verify trusted hashes and registry contents.",
    ),
    "docker_unavailable": (
        "ENVIRONMENT_PREREQUISITE",
        "high",
        "Check Docker access and the pinned local image.",
    ),
    "offline": (
        "ENVIRONMENT_PREREQUISITE",
        "high",
        "Load approved offline dependencies.",
    ),
    "verification_infrastructure": (
        "VERIFICATION_GAP",
        "medium",
        "Check the trusted verifier and runtime.",
    ),
    "worker_interrupted": (
        "OPERATOR_ACTION_REQUIRED",
        "high",
        "Inspect dispatch evidence before resuming.",
    ),
    "provider_unavailable": (
        "PROVIDER_FAILURE",
        "high",
        "Check provider access and configuration.",
    ),
    "budget_exhausted": (
        "OPERATOR_ACTION_REQUIRED",
        "high",
        "Review failed attempts before authorizing further work.",
    ),
    "publication_failed": (
        "OPERATOR_ACTION_REQUIRED",
        "high",
        "Inspect the existing remote and draft state before retrying.",
    ),
    "provider_timeout": (
        "PROVIDER_FAILURE",
        "medium",
        "Check provider availability and dispatch state.",
    ),
    "review_finding": (
        "OPERATOR_ACTION_REQUIRED",
        "high",
        "Inspect independent review findings.",
    ),
    "replay_mismatch": (
        "VERIFICATION_GAP",
        "high",
        "Compare immutable inputs and recorded results.",
    ),
    "unsupported": (
        "FACTORY_FEATURE_GAP",
        "possible",
        "Confirm supported project conventions.",
    ),
    "regression": (
        "FACTORY_PERFORMANCE",
        "medium",
        "Repeat equivalent warm measurements.",
    ),
    "integrity": (
        "FACTORY_DEFECT",
        "confirmed",
        "Investigate the operator-confirmed integrity failure.",
    ),
    "misclassification": (
        "FACTORY_DEFECT",
        "confirmed",
        "Reproduce the operator-confirmed classification error.",
    ),
}
DEFAULT = ("UNKNOWN", "unknown", "Inspect local evidence before attributing a cause.")


@cache
def release():
    return version("software-factory")


def digest(value):
    return hashlib.sha256(str(value).encode()).hexdigest()


def repository_id(repo):
    """Bind live evidence to this checkout family, never to a later path occupant."""
    if not repo:
        return None
    from .workspace import git

    try:
        common = Path(
            os.fsdecode(
                git(
                    Path(repo),
                    "rev-parse",
                    "--path-format=absolute",
                    "--git-common-dir",
                ).removesuffix(b"\n")
            )
        ).resolve(strict=True)
        info = common.stat()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        return None
    return digest((common, info.st_dev, info.st_ino))


def home():
    return Path(
        os.getenv(
            "FACTORY_HOME",
            Path(os.getenv("XDG_STATE_HOME", Path.home() / ".local/state"))
            / "software-factory",
        )
    )


def schema(db):
    # Keep the original observations table writable by older installations.
    db.execute(
        "CREATE TABLE IF NOT EXISTS observation_repositories_v1(source TEXT PRIMARY KEY, repository TEXT NOT NULL)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS improvement_benchmarks_v1(source TEXT PRIMARY KEY,component TEXT,before_s REAL,after_s REAL,passed INTEGER)"
    )
    db.execute("""CREATE TABLE IF NOT EXISTS improvements_v1(
      id TEXT PRIMARY KEY, component TEXT, reason TEXT, variant TEXT, status TEXT,
      UNIQUE(component, reason, variant))""")
    db.execute("""CREATE TABLE IF NOT EXISTS observations_v1(
      source TEXT PRIMARY KEY, observed TEXT, version TEXT, project TEXT,
      component TEXT, outcome TEXT, reason TEXT, elapsed_ms INTEGER,
      improvement TEXT REFERENCES improvements_v1(id), parent TEXT, reference TEXT)""")
    db.execute(
        "CREATE INDEX IF NOT EXISTS observed_by_candidate ON observations_v1(improvement,observed)"
    )
    db.execute("""CREATE TABLE IF NOT EXISTS improvement_history_v1(
      seq INTEGER PRIMARY KEY, id TEXT, at TEXT, status TEXT, detail TEXT)""")


def transition(db, key, status, **detail):
    db.execute("UPDATE improvements_v1 SET status=? WHERE id=?", (status, key))
    db.execute(
        "INSERT INTO improvement_history_v1(id,at,status,detail) VALUES(?,?,?,?)",
        (key, now(), status, json.dumps(detail)),
    )


def record(
    db,
    source,
    component,
    outcome,
    reason,
    *,
    project_id=None,
    repository=None,
    at=None,
    build=None,
    elapsed=None,
    variant="",
    parent=None,
):
    at = at or now()
    build = build or release()
    if not isinstance(build, str) or not re.fullmatch(r"\d+\.\d+\.\d+", build):
        build = "unknown"
    reference = (
        source
        if re.fullmatch(
            r"(?:(?:run|prep|review|attempt|replay|draft|installation):|img-)[0-9a-f]{32}(?::[0-9]+(?::(?:passed|failed|blocked))?)?",
            source,
        )
        else None
    )
    source = digest(source)
    # Analyze can win the race to index a committed preparation or image.
    # A live binding may fill the gap, never replace an existing identity.
    if re.fullmatch("[0-9a-f]{64}", str(repository)):
        db.execute(
            "INSERT OR IGNORE INTO observation_repositories_v1 VALUES(?,?)",
            (source, repository),
        )
    if db.execute("SELECT 1 FROM observations_v1 WHERE source=?", (source,)).fetchone():
        return
    key = None
    if outcome not in {"passed", "success"}:
        key = digest((component, reason, variant))[:20]
        if db.execute(
            "INSERT OR IGNORE INTO improvements_v1 VALUES(?,?,?,?,?)",
            (key, component, reason, variant, "observed"),
        ).rowcount:
            transition(
                db, key, "classified" if reason in RULES else "observed", reason=reason
            )
    added = db.execute(
        "INSERT OR IGNORE INTO observations_v1 VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (
            source,
            at,
            build,
            project_id if re.fullmatch("[0-9a-f]{64}", str(project_id)) else None,
            component,
            outcome,
            reason,
            elapsed,
            key,
            parent,
            reference,
        ),
    ).rowcount
    if added and key:
        row = db.execute(
            "SELECT status,at FROM improvement_history_v1 WHERE id=? ORDER BY seq DESC LIMIT 1",
            (key,),
        ).fetchone()
        if row and row[0] == "resolved" and at > row[1]:
            transition(db, key, "reopened", reason="recurrence")


def capture(out, fn, *args, **kwargs):
    try:
        if not out.is_absolute():
            return
        with closing(connect(out)) as db, db:
            schema(db)
            fn(db, *args, **kwargs)
    except Exception:
        # Operational history cannot invalidate the primary result.
        import sys

        print("Improvement history unavailable. Check private state.", file=sys.stderr)


def event(component, reason, repo=None, *, success=False, out=None, source=None):
    out = out or home()
    try:
        if repo and out.resolve().is_relative_to(Path(repo).resolve()):
            return
    except (RuntimeError, OSError):
        return
    capture(
        out,
        record,
        source or uuid4().hex,
        component,
        "passed" if success else "blocked",
        reason,
        project_id=digest(repo) if repo else None,
        repository=repository_id(repo),
    )


def preparation(db, row, *, repo=None):
    key, at, build, project, tool, stage, outcome, reason, ms = row
    if tool not in {"pip", "uv", "npm"} or outcome not in {
        "blocked",
        "failed",
        "success",
    }:
        return
    if stage not in {
        "operator",
        "project",
        "base_image",
        "lock",
        "wheel_download",
        "tarball_download",
        "installer",
        "build",
        "receipt",
        "startup",
    }:
        stage = "unknown"
    if reason not in {
        "offline",
        "artifact_path_not_approved",
        "hash_mismatch",
        "coordination_unavailable",
        "prepared",
        "interrupted",
    }:
        reason = stage + "_rejected"
    record(
        db,
        "prep:" + key,
        "prepare." + tool,
        outcome,
        reason,
        project_id=project,
        repository=repository_id(repo),
        at=at,
        build=build,
        elapsed=ms,
        variant=stage,
    )


def report(db, r, build=None):
    status = r["status"]
    if status not in {"failed", "blocked", "passed"}:
        return
    key = r["run_id"]
    error = str(r.get("error", ""))
    attempts = r.get("attempts", [])
    reason = status
    if status == "passed":
        reason = "recovered" if r.get("resumes") or len(attempts) > 1 else "passed"
    elif error in {"Worker interrupted", "Local verification interrupted"}:
        reason = "worker_interrupted"
    elif error.startswith(
        (
            "Missing Docker image",
            "docker failed",
            "Missing executable or input file: docker",
        )
    ):
        reason = "docker_unavailable"
    elif error.startswith("Verification infrastructure failed"):
        reason = "verification_infrastructure"
    elif any(c.get("status") == "unavailable" for c in r.get("agent_calls", [])):
        reason = "provider_unavailable"
    elif "repair provider timed out" in error or any(
        c.get("status") == "timeout" for c in r.get("agent_calls", [])
    ):
        reason = "provider_timeout"
    elif (
        status == "failed"
        and r.get("max_retries", 0) > 0
        and len(attempts) > r["max_retries"]
    ):
        reason = "budget_exhausted"
    component = "delivery" if "max_retries" in r else "verification"
    # Distinguish unrelated application failures by opaque task/check identity.
    scope = (
        digest((r.get("task_id"), r.get("tests_sha256"), r.get("verification_sha256")))
        if reason not in RULES
        or reason in {"budget_exhausted", "verification_infrastructure"}
        else ""
    )
    common = dict(
        project_id=digest(r["repo"]) if r.get("repo") else None,
        repository=r.get("repository_id"),
        at=r.get("finished") or r.get("submitted"),
        build=r.get("harness_version", build),
        parent=r.get("improvement_id")
        if re.fullmatch("[a-f0-9]{20}", str(r.get("improvement_id")))
        else None,
    )
    record(
        db,
        f"run:{key}:{r.get('block_count', 0)}:{status}",
        component,
        status,
        reason,
        elapsed=round(r.get("execution_seconds", 0) * 1000),
        variant=scope,
        **common,
    )
    check_scope = digest(
        (r.get("task_id"), r.get("tests_sha256"), r.get("verification_sha256"))
    )
    for i, a in enumerate(attempts):
        state = a.get("status")
        if state in {"passed", "failed", "repeated", "timeout", "rejected"}:
            code = (
                "provider_timeout"
                if state == "timeout" and "exit_code" not in a
                else state
            )
            record(
                db,
                f"attempt:{key}:{i}",
                "repair" if i else "candidate",
                "passed" if state == "passed" else "failed",
                code,
                elapsed=round(a["attempt_seconds"] * 1000)
                if "attempt_seconds" in a
                else None,
                variant=check_scope,
                **common,
            )
    for i, review in enumerate(r.get("reviews", [])):
        if review.get("status") not in {"failed", "completed"}:
            continue
        if review["status"] == "failed":
            code = {
                "timeout": "provider_timeout",
                "unavailable": "provider_unavailable",
            }.get(review.get("error"), "review_failed")
        elif review.get("findings") or review.get("verdict") == "changes_requested":
            code = "review_finding"
        else:
            code = (
                "passed"
                if review.get("verdict") == "passed"
                else "insufficient_evidence"
            )
        classes = sorted(
            (str(f.get("category")), str(f.get("severity")))
            for f in review.get("findings", [])
        )
        record(
            db,
            f"review:{key}:{i}",
            "review",
            "passed" if code == "passed" else "failed",
            code,
            variant=digest((check_scope, classes)),
            **common,
        )


def replay(db, key, result, build=None):
    matches = (
        None
        if result.get("comparison") == "insufficient_evidence"
        else result.get("matches")
    )
    record(
        db,
        "replay:" + key,
        "replay",
        "passed" if matches else "failed",
        "matched"
        if matches
        else "replay_mismatch"
        if matches is False
        else "unavailable",
        at=result.get("finished"),
        build=build,
    )


def image(db, r, build=None, *, repo=None):
    category = r["category"]
    reason = {
        "engine_unavailable": "docker_unavailable",
        "image_unavailable": "docker_unavailable",
        "probe_unavailable": "docker_unavailable",
        "unsupported_platform": "unsupported",
        "unsupported_volumes": "unsupported",
    }.get(category, r["status"])
    record(
        db,
        r["run_id"],
        "image",
        r["status"],
        reason,
        project_id=r["repository"],
        repository=repository_id(repo),
        variant=digest((category, r["profile_sha256"])),
        at=r["finished"],
        build=build,
    )


def analyze(db, out):
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='image_checks_v1'"
    ).fetchone():
        for (raw,) in db.execute("SELECT report FROM image_checks_v1"):
            image(db, json.loads(raw), "unknown")

    for (raw,) in db.execute(
        "SELECT report FROM tasks WHERE status IN ('failed','blocked','passed')"
    ):
        if (r := json.loads(raw)).get("run_id") and "status" in r:
            report(db, r, "unknown")
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='preparations'").fetchone():
        for row in db.execute("SELECT * FROM preparations"):
            preparation(db, row)


def replay_history(db, out):
    from datetime import UTC, datetime

    folder = out / "replays"
    if folder.is_symlink():
        return
    for path in folder.glob("*.json"):
        if path.is_symlink() or not re.fullmatch("[0-9a-f]{32}", path.stem):
            continue
        if db.execute(
            "SELECT 1 FROM observations_v1 WHERE source=?",
            (digest("replay:" + path.stem),),
        ).fetchone():
            continue
        try:
            result = json.loads(path.read_text())
            if not isinstance(result, dict) or result.get("execution_type") != "replay":
                continue
            result.setdefault(
                "finished",
                datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(),
            )
        except (OSError, ValueError):
            continue
        with db:
            replay(db, path.stem, result, "unknown")


def performance(db, out):
    """Compare consecutive compatible warm sessions, keeping the original samples separate."""
    from statistics import median

    path = out / "benchmarks/history.sqlite3"
    if not path.is_file() or path.is_symlink() or path.parent.is_symlink():
        return
    previous = {}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as bench:
        for session, at, raw in bench.execute(
            "SELECT id,started,metadata FROM sessions ORDER BY started,id"
        ):
            meta = json.loads(raw)
            match = meta.get("compatibility", {})
            if (
                not all(
                    match.get(k)
                    for k in ("machine", "workload", "baseline", "self_ref")
                )
                or match.get("schema") != 1
            ):
                continue
            groups = {}
            for scenario, mode, data in bench.execute(
                "SELECT scenario,mode,result FROM samples WHERE session=? AND iteration>0",
                (session,),
            ):
                if scenario in tuple("ABCDEFGHI") and mode in {
                    "default",
                    "one",
                    "two",
                    "four",
                    "two-shared",
                    "four-shared",
                }:
                    groups.setdefault((scenario, mode), []).append(json.loads(data))
            for (scenario, mode), samples in groups.items():
                if len(samples) < 5 or any(
                    s.get("errors") != [] or s.get("seconds", 0) <= 0 for s in samples
                ):
                    continue
                outcomes = {
                    (s["submitted"], s["completed"], s["passed"], s["blocked"])
                    for s in samples
                }
                if len(outcomes) != 1:
                    continue
                signature = digest(
                    (
                        json.dumps(match, sort_keys=True),
                        scenario,
                        mode,
                        next(iter(outcomes)),
                    )
                )
                seconds = median(s["seconds"] for s in samples)
                old = previous.get(signature)
                previous[signature] = (session, seconds)
                if old is None:
                    continue
                prior, before = old
                change = seconds / before - 1
                component = f"benchmark.{scenario}.{mode}"
                source = f"benchmark:{prior}:{session}:{signature}"
                record(
                    db,
                    source,
                    component,
                    "failed" if change >= 0.1 else "passed",
                    "regression" if change >= 0.1 else "comparison",
                    variant=signature,
                    at=at,
                    build=meta["candidate"]["version"],
                    elapsed=round(max(0, seconds - before) * 1000),
                )
                db.execute(
                    "INSERT OR IGNORE INTO improvement_benchmarks_v1 VALUES(?,?,?,?,?)",
                    (digest(source), component, before, seconds, samples[0]["passed"]),
                )


def installations(db, out):
    from datetime import datetime

    folder = out / "installations"
    if folder.is_symlink():
        return
    for path in folder.glob("*.json"):
        if path.is_symlink() or not re.fullmatch("[a-f0-9]{32}", path.stem):
            continue
        try:
            data = json.loads(path.read_text())
            at = datetime.fromisoformat(data["at"]).isoformat()
            mode = data["mode"]
            success = data["success"]
        except (ValueError, OSError, TypeError, KeyError):
            continue
        if (
            mode in ("install", "verify", "upgrade", "rollback")
            and type(success) is bool
        ):
            with db:
                record(
                    db,
                    "installation:" + path.stem,
                    "installation",
                    "passed" if success else "failed",
                    mode if success else mode + "_failed",
                    at=at,
                    build="unknown",
                )
