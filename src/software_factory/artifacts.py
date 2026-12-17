import hashlib
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from pydantic import ValidationError


def error_message(exc):
    # Legacy task and verification models also cross CLI and worker boundaries.
    if isinstance(exc, ValidationError):
        return "\n".join(
            f"{'.'.join(map(str, error['loc']))}: {error['msg']}"
            for error in exc.errors(include_input=False, include_context=False)
        )
    return str(exc)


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
    return db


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
            yield dict(
                review_id=origin,
                attempt=attempt["number"],
                outcome=outcome,
                followup_id=review["review_id"] if review else None,
            )


class Run:
    def __init__(self, out: Path, db=None, report=None):
        self.db = db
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
            if key not in ("cases.json", "approved.png"):
                raise ValueError("Unexpected input")
            (self.path / key).write_bytes(data)
            self.report.setdefault("extra_inputs", {})[key] = hashlib.sha256(
                data
            ).hexdigest()
        self.transition("verifying" if local else "queued", **settings)

    @classmethod
    def load(cls, out, db, run_id):
        row = db.execute("SELECT report FROM tasks WHERE id=?", (run_id,)).fetchone()
        if not row:
            raise ValueError("Unknown run ID")
        return cls(out, db, json.loads(row[0]))

    def event(self, status, **details):
        with (self.path / "events.jsonl").open("a") as file:
            print(json.dumps({"time": now(), "status": status, **details}), file=file)

    def save(self):
        if self.report.get("reviews"):
            self.report["review_repairs"] = list(review_repairs(self.report))
        if self.db is not None:
            with self.db:
                self.db.execute(
                    """INSERT INTO tasks VALUES(?,?,?)
                  ON CONFLICT(id) DO UPDATE SET status=excluded.status,report=excluded.report""",
                    (self.path.name, self.report["status"], json.dumps(self.report)),
                )
        write(self.path / "report.json", self.report)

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
        k: result[k] for k in ("status", "exit_code", "checks", "name") if k in result
    }
    if "acceptance" in result:
        fields["acceptance"] = outcome_fields(result["acceptance"])
    if "project_checks" in result:
        fields["project_checks"] = [outcome_fields(c) for c in result["project_checks"]]
    return fields
