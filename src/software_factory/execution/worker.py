import fcntl
import json
import signal
import sqlite3
import subprocess
import time
from pathlib import Path

from .. import notifications
from ..agents import LIVE_AGENTS, ScriptedAgent
from ..artifacts import Run, now, publish, write
from ..harness.config import error_message, parse, pin
from ..models import Task
from .repair import authorize
from .review_policy import link_evidence
from .runner import checked, deliver


def expired(*_):
    raise TimeoutError("Run deadline exceeded")


def execute(run: Run):
    r = run.report
    run.active_since = time.monotonic() - r.get("execution_seconds", 0)
    run.transition("running", started=now())

    def checkpoint(*_):
        # Reserve at most one second across a hard kill, even in a blocking call.
        # Never re-enter SQLite or serialize a half-updated report from a signal.
        elapsed = time.monotonic() - run.active_since
        left = r["run_timeout_seconds"] - elapsed
        if left <= 0:
            expired()
        interval = min(left, 1)
        signal.setitimer(signal.ITIMER_REAL, interval)
        write(run.path / "active.json", elapsed + interval)

    previous = signal.signal(signal.SIGALRM, expired)
    try:
        if r.get("repair_policy"):
            if r["execution_seconds"] >= r["run_timeout_seconds"]:
                raise TimeoutError("Execution budget exhausted")
            signal.signal(signal.SIGALRM, checkpoint)
            checkpoint()
        else:
            signal.setitimer(signal.ITIMER_REAL, r["run_timeout_seconds"])
        task = Task.load(checked(run.path / "task.toml", r["task_sha256"]))
        spec = parse(
            checked(
                run.path / "verification.toml", r["verification_sha256"]
            ).read_bytes()
        )
        if r.get("resumes") and "requirements" in r:
            digests = {
                **r["extra_inputs"],
                "verification.toml": r["verification_sha256"],
            }
            for name, path in r["approval_sources"].items():
                checked(Path(path), digests[name])
        pin(run, spec)
        tests = checked(run.path / "acceptance.py", r["tests_sha256"])
        if r["agent"] in LIVE_AGENTS:
            provider = LIVE_AGENTS[r["agent"]]
            agent = (
                provider(model=r["agent_model"]) if r.get("agent_model") else provider()
            )
        elif r["agent"] in ("mock", "scripted"):
            agent = ScriptedAgent(Path(r["fixtures"]))
        else:
            raise ValueError("Unknown coding agent")
        deliver(run, Path(r["repo"]), task, spec, tests, agent, r["max_retries"])
    except Exception as exc:
        if isinstance(exc, subprocess.SubprocessError):
            reason = f"{exc.cmd[0]} failed ({type(exc).__name__})"
        elif isinstance(exc, FileNotFoundError):
            reason = f"Missing executable or input file: {exc.filename}"
        elif isinstance(exc, (RuntimeError, TimeoutError, ValueError)):
            reason = error_message(exc)[:1000]
        else:
            reason = type(exc).__name__
        run.finish("blocked", failure_class="operator_required", error=reason)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
        run.save()
        run.active_since = None


def drain(
    out: Path,
    db: sqlite3.Connection,
    resume_id: str | None = None,
    timeout: int | None = None,
    review_evidence=(),
    review_repair=(),
    max_review_repairs=None,
):
    with (out / "worker.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if resume_id:
                raise ValueError("Worker busy, retry resume after it exits") from None
            return
        if review_evidence:
            run = Run.load(out, db, resume_id)
            if run.report["status"] != "blocked":
                raise ValueError("Only blocked reviews can receive evidence")
            link_evidence(run, review_evidence)
            run.save()
            return
        for (key,) in db.execute("SELECT id FROM pending_reports").fetchall():
            publish(out, db, key)
        for (key,) in db.execute(
            "SELECT id FROM tasks WHERE status='verifying'"
        ).fetchall():
            with (out / key / "verify.lock").open("a") as session:
                try:
                    fcntl.flock(session, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue
                run = Run.load(out, db, key)
                if run.report["status"] == "verifying":
                    run.finish("failed", error="Local verification interrupted")
        for (key,) in db.execute(
            "SELECT id FROM tasks WHERE status='running'"
        ).fetchall():
            interrupted = Run.load(out, db, key)
            report = interrupted.report
            clock = interrupted.path / "active.json"
            if report.get("repair_policy") and clock.exists():
                report["execution_seconds"] = max(
                    report.get("execution_seconds", 0), json.loads(clock.read_bytes())
                )
            interrupted.finish(
                "blocked", failure_class="operator_required", error="Worker interrupted"
            )
        notifications.collect(out, db)
        if resume_id:
            run = Run.load(out, db, resume_id)
            if run.report["status"] != "blocked":
                raise ValueError("Only blocked runs can resume")
            r = run.report
            if review_repair:
                link_evidence(run, review_repair)
                r["repair_policy"] = authorize(
                    out,
                    db,
                    r["base_commit"],
                    review_repair,
                    max_review_repairs,
                    r.get("repair_policy"),
                )
            if (
                r.get("repair_policy")
                and timeout is not None
                and timeout > r["run_timeout_seconds"]
            ):
                raise ValueError("Cannot increase the repair execution budget")
            for field in ("error", "failure_class", "finished"):
                run.report.pop(field, None)
            if timeout is not None:
                run.report["run_timeout_seconds"] = timeout
            run.transition("queued", resumes=run.report.get("resumes", 0) + 1)
        while row := db.execute(
            "SELECT id FROM tasks WHERE status='queued' ORDER BY rowid LIMIT 1"
        ).fetchone():
            run = Run.load(out, db, row[0])
            execute(run)
            notifications.collect(out, db)
            print(run.path.name, run.report["status"], flush=True)
