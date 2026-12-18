import fcntl
import signal
import sqlite3
import subprocess
import time
from pathlib import Path

from ..agents import LIVE_AGENTS, ScriptedAgent
from ..artifacts import Run, now, publish
from ..harness.config import error_message, parse, pin
from ..models import Task
from .runner import checked, deliver


def expired(*_):
    raise TimeoutError("Run deadline exceeded")


def execute(run: Run):
    r = run.report
    started = time.monotonic()
    run.transition("running", started=now())
    previous = signal.signal(signal.SIGALRM, expired)
    signal.alarm(r["run_timeout_seconds"])
    try:
        task = Task.load(checked(run.path / "task.toml", r["task_sha256"]))
        spec = parse(
            checked(
                run.path / "verification.toml", r["verification_sha256"]
            ).read_bytes()
        )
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
        r["execution_seconds"] = round(
            r.get("execution_seconds", 0) + time.monotonic() - started, 3
        )
        run.save()


def drain(
    out: Path,
    db: sqlite3.Connection,
    resume_id: str | None = None,
    timeout: int | None = None,
):
    with (out / "worker.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if resume_id:
                raise ValueError("Worker busy, retry resume after it exits") from None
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
            Run.load(out, db, key).finish(
                "blocked", failure_class="operator_required", error="Worker interrupted"
            )
        if resume_id:
            run = Run.load(out, db, resume_id)
            if run.report["status"] != "blocked":
                raise ValueError("Only blocked runs can resume")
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
            print(run.path.name, run.report["status"], flush=True)
