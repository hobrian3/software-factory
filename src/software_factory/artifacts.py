import hashlib
import json
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from uuid import uuid4


def now():
    return datetime.now(UTC).isoformat()


def write(path: Path, data):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n")
    temporary.replace(path)


def connect(out: Path):
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(out / "tasks.sqlite3")
    db.execute("""CREATE TABLE IF NOT EXISTS tasks (
        id TEXT PRIMARY KEY, status TEXT NOT NULL, report TEXT NOT NULL
    )""")
    db.execute("CREATE TABLE IF NOT EXISTS pending_reports (id TEXT PRIMARY KEY)")
    return db


@dataclass
class Preparation:
    stage: str = "startup"
    started: float = field(default_factory=time.monotonic)

    def save(self, out, repo, project_id, tool, outcome, reason):
        elapsed = int((time.monotonic() - self.started) * 1000)
        if not out.is_absolute() or out.resolve().is_relative_to(repo.resolve()):
            raise ValueError("Keep private state outside the repository")
        with closing(connect(out)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS preparations (
                attempt_id TEXT PRIMARY KEY, timestamp TEXT, version TEXT,
                project_id TEXT, tool TEXT, stage TEXT, outcome TEXT,
                reason TEXT, elapsed_ms INTEGER
            )""")
            row = (
                uuid4().hex,
                now(),
                version("software-factory"),
                project_id,
                tool,
                self.stage,
                outcome,
                reason,
                elapsed,
            )
            db.execute("INSERT INTO preparations VALUES (?,?,?,?,?,?,?,?,?)", row)
        from . import observations

        observations.capture(out, observations.preparation, row, repo=repo)


def publish(out, db, key):
    # Claim the pending publication under SQLite's writer lock. A crash or
    # failed rename rolls back the claim, so the next worker can retry it.
    with db:
        if db.execute("DELETE FROM pending_reports WHERE id=?", (key,)).rowcount:
            run = Run.load(out, db, key)
            write(run.path / "report.json", run.report)


def review_repairs(report):
    decisions = {
        r["attempt"]: r for r in report.get("reviews", []) if not r["standalone"]
    }
    for attempt in report.get("attempts", []):
        if origin := attempt.get("review_repair_of"):
            review = decisions.get(attempt["number"])
            outcome = "failed"
            if attempt["status"] == "passed":
                if not review or review["status"] != "completed":
                    outcome = "unresolved"
                elif review["verdict"] == "passed":
                    outcome = "passed"
            details = {}
            if plan := report.get("repair_origins", {}).get(origin):
                checks = [
                    c
                    for c in report.get("review_probes", [])
                    if c["stage"] == "resolution" and c["attempt"] == attempt["number"]
                ]
                if review and review.get("decision", {}).get("blocked") is False:
                    outcome = "passed"
                if any(c["status"] != "passed" for c in checks):
                    outcome = "failed"
                elif not checks:
                    outcome = (
                        "unresolved" if attempt["status"] == "passed" else "failed"
                    )
                details = dict(
                    original_candidate=plan["candidate_sha256"],
                    candidate=attempt.get("candidate_sha256"),
                    findings=plan["findings"],
                    severity="P1",
                    resolution={
                        c["finding_id"]: (
                            "resolved" if c["status"] == "passed" else "open"
                        )
                        for c in checks
                    },
                )
            yield dict(
                **details,
                review_id=origin,
                attempt=attempt["number"],
                outcome=outcome,
                followup_id=review["review_id"] if review else None,
            )


class Run:
    def __init__(self, out: Path, db=None, report=None):
        self.db = db
        self._saved = None
        self.active_since = None
        self.report = report or {
            "schema_version": 3,
            "run_id": uuid4().hex,
            "submitted": now(),
            "attempts": [],
        }
        self.path = out / self.report["run_id"]
        if not report:
            self.path.mkdir(mode=0o700, parents=True)

    def enqueue(
        self,
        task: bytes,
        profile: bytes,
        tests: bytes,
        *,
        extra_inputs=None,
        local=False,
        **settings,
    ):
        for name, filename, data in (
            ("task", "task.toml", task),
            ("verification", "verification.toml", profile),
            ("tests", "acceptance.py", tests),
        ):
            (self.path / filename).write_bytes(data)
            self.report[name + "_sha256"] = hashlib.sha256(data).hexdigest()
        for key, data in (extra_inputs or {}).items():
            if key not in (
                "cases.json",
                "approved.png",
                "requirements.toml",
                "spec.md",
            ):
                raise ValueError("Unexpected input")
            (self.path / key).write_bytes(data)
            self.report.setdefault("extra_inputs", {})[key] = hashlib.sha256(
                data
            ).hexdigest()
        from . import observations

        if identity := observations.repository_id(settings.get("repo")):
            self.report["repository_id"] = identity
        self.transition("verifying" if local else "queued", **settings)

    @classmethod
    def load(cls, out, db, run_id):
        row = db.execute("SELECT report FROM tasks WHERE id=?", (run_id,)).fetchone()
        if not row:
            raise ValueError("Unknown run ID")
        run = cls(out, db, json.loads(row[0]))
        run._saved = row[0]
        return run

    def event(self, status, **details):
        with (self.path / "events.jsonl").open("a") as file:
            print(json.dumps({"time": now(), "status": status, **details}), file=file)

    def save(self):
        if self.active_since is not None:
            self.report["execution_seconds"] = time.monotonic() - self.active_since
        if mapping := self.report.get("requirements"):
            from .harness.requirements import coverage

            r = self.report
            attempt = r["attempts"][-1] if r["attempts"] else {}
            if r.get("patch_attempt", 0) > len(r["attempts"]):
                attempt = {"patch_sha256": r["patch_sha256"]}
            r["coverage"] = attempt.get("coverage") or coverage(
                mapping,
                r.get("baseline", {}),
                attempt,
                f"attempts/{len(r['attempts']):03d}/verification.json#",
            )
        if self.report.get("reviews"):
            self.report["review_repairs"] = list(review_repairs(self.report))
        if policy := self.report.get("repair_policy"):
            r = self.report
            pending = int("pending_recheck" in r)
            used = len(r.get("review_repairs", [])) - pending
            remaining = max(0, r["max_retries"] + 1 - len(r["attempts"]) + pending)
            r["repair_budget"] = dict(
                used=used,
                remaining=min(remaining, policy["limit"] - used),
                overall_remaining=remaining,
                implementation_calls=len(r.get("agent_calls", [])),
                reviewer_calls=r.get("repair_budget", {}).get(
                    "reviewer_calls",
                    sum(
                        not v["standalone"]
                        and v.get("error")
                        not in ("context_too_large", "context_unavailable")
                        for v in r.get("reviews", [])
                    ),
                ),
            )
        if self.db is None:
            write(self.path / "report.json", self.report)
            return
        key = self.path.name
        data = json.dumps(self.report)
        with self.db:
            changed = self.db.execute(
                """INSERT INTO tasks VALUES(?,?,?)
                   ON CONFLICT(id) DO UPDATE SET status=excluded.status,report=excluded.report
                   WHERE tasks.report=?""",
                (key, self.report["status"], data, self._saved),
            )
            if not changed.rowcount:
                raise RuntimeError("Stale run state")
            self.db.execute("INSERT OR IGNORE INTO pending_reports VALUES(?)", (key,))
        self._saved = data
        publish(self.path.parent, self.db, key)
        if self.report["status"] in {"passed", "blocked", "failed"}:
            from . import observations

            observations.capture(
                self.path.parent,
                observations.report,
                self.report,
            )

    def transition(self, status, **details):
        self.path.mkdir(mode=0o700, exist_ok=True)
        self.report.update(status=status, **details)
        self.event(status, **details)
        self.save()

    def finish(self, status, **details):
        if status == "blocked":
            self.report["block_count"] = (
                self.report.get("block_count", self.report.get("resumes", 0)) + 1
            )
        self.transition(status, finished=now(), **details)


def outcome_fields(result):
    """Compare verifier decisions independently of timing and diagnostic text."""
    fields = {
        k: result[k]
        for k in (
            "status",
            "exit_code",
            "checks",
            "name",
            "pytest",
            "test_integrity",
            "maintenance",
        )
        if k in result
    }
    if "acceptance" in result:
        fields["acceptance"] = outcome_fields(result["acceptance"])
    if "project_checks" in result:
        fields["project_checks"] = [outcome_fields(c) for c in result["project_checks"]]
    return fields
