import fcntl
import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
import unicodedata
from contextlib import closing
from pathlib import Path

from .. import verification, workspace
from ..agents import LIVE_AGENTS, ScriptedAgent
from ..artifacts import Run, connect, now, publish, write
from ..harness.config import error_message, parse, pin
from ..models import Task
from .drafts import automatic
from .repair import authorize
from .review_policy import link_evidence
from .runner import checked, deliver


def expired(*_):
    raise TimeoutError("Run deadline exceeded")


def execute(run: Run):
    r = run.report
    run.active_since = time.monotonic() - r.get("execution_seconds", 0)
    if r["status"] == "queued":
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
            if r.get("execution_seconds", 0) >= r["run_timeout_seconds"]:
                raise TimeoutError("Execution budget exhausted")
            signal.signal(signal.SIGALRM, checkpoint)
            checkpoint()
        else:
            signal.setitimer(signal.ITIMER_REAL, r["run_timeout_seconds"])
        task = Task.load(checked(run.path / "task.toml", r["task_sha256"]))
        from ..maintenance.architecture import scope

        r["architecture_impact"] = scope(task.allowed_paths)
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
        if r.get("cleanup"):
            from ..maintenance.delivery import execute as execute_cleanup

            execute_cleanup(run, spec, tests)
            return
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
    automatic(run)


def drain(
    out: Path,
    db: sqlite3.Connection,
    resume_id: str | None = None,
    timeout: int | None = None,
    review_evidence=(),
    review_repair=(),
    max_review_repairs=None,
    *,
    jobs=1,
    per_repo=1,
    installation_lock=None,
    intake=None,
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
            if run.report.get("intake"):
                raise ValueError("Reconcile through the issue watcher")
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
            recover(Run.load(out, db, key))
        if resume_id:
            run = Run.load(out, db, resume_id)
            if run.report.get("intake"):
                raise ValueError("Reconcile through the issue watcher")
            if run.report["status"] != "blocked":
                raise ValueError("Only blocked runs can resume")
            r = run.report
            if r.get("cleanup_started"):
                raise ValueError(
                    "Preserve the recorded cleanup attempt. Reconcile before a new proposal."
                )
            if r.get("cleanup") and (
                review_repair or review_evidence or timeout is not None
            ):
                raise ValueError("Cleanup cannot expand review or execution budgets")
            if r.get("improvement_id"):
                from ..improvements import active

                active(run)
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
        if jobs > 1:
            locks = (lock.fileno(),)
            if installation_lock is not None:
                locks += (installation_lock,)
            return parallel(out, db, jobs, per_repo, locks, intake)
        while True:
            for (key,) in db.execute(
                "SELECT id FROM tasks WHERE status='queued' ORDER BY rowid"
            ):
                run = Run.load(out, db, key)
                if bool(run.report.get("intake")) != bool(intake):
                    continue
                if intake and not intake(run):
                    continue
                if not waiting(db, run.report.get("after", ())):
                    break
            else:
                return
            execute(run)
            print(key, run.report["status"], flush=True)


def waiting(db, after):
    pending = {}
    for key in after:
        row = db.execute("SELECT status FROM tasks WHERE id=?", (key,)).fetchone()
        if not row or row[0] != "passed":
            pending[key] = row[0] if row else "missing"
    return pending


def scope(run):
    try:
        task = Task.load(checked(run.path / "task.toml", run.report["task_sha256"]))
    except (KeyError, OSError, ValueError):
        return None
    reads = workspace.source_names(task.allowed_paths, task.context)
    if any(set(name) & set("*?[]") for name in reads):
        return None
    if run.report.get("review_mode", "off") != "off":
        reads["docs/architecture.md"] = None

    def normalized(paths):
        return {unicodedata.normalize("NFC", p).casefold() for p in paths}

    return normalized(task.allowed_paths), normalized(reads)


def conflicts(left, right):
    if not left or not right:
        return True
    for writes, reads in ((left[0], right[1]), (right[0], left[1])):
        for a in writes:
            if any(
                a == b or a.startswith(b + "/") or b.startswith(a + "/") for b in reads
            ):
                return True
    return False


def recover(interrupted):
    report = interrupted.report
    clock = interrupted.path / "active.json"
    if report.get("repair_policy") and clock.exists():
        report["execution_seconds"] = max(
            report.get("execution_seconds", 0), json.loads(clock.read_bytes())
        )
    interrupted.finish(
        "blocked", failure_class="operator_required", error="Worker interrupted"
    )


def repository(repo):
    # Linked worktrees share the same Git common directory, even via aliases.
    common = workspace.git(
        Path(repo), "rev-parse", "--path-format=absolute", "--git-common-dir"
    )
    info = os.stat(common.removesuffix(b"\n"))
    return info.st_dev, info.st_ino


def child(out, key):
    out = Path(out)
    with closing(connect(out)) as db, verification.terminate_cleanly():
        run = Run.load(out, db, key)
        if run.report["status"] != "running":
            raise RuntimeError("Task is no longer claimed")
        try:
            execute(run)
        except KeyboardInterrupt:
            # Unwind the task's cleanup handlers. The coordinator recovers the claim.
            raise SystemExit(130) from None


def launch(out, key, locks):
    # Inherit both flock descriptors so a killed coordinator cannot admit
    # another worker or an installer while children still run.
    return subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-c",
            "import sys; from software_factory.execution.worker import child; child(*sys.argv[1:])",
            str(out),
            key,
        ],
        pass_fds=locks,
        start_new_session=True,
    )


def parallel(out, db, jobs, per_repo, locks, intake=None):
    active = {}
    stopped = None

    def stop(signum, frame):
        nonlocal stopped
        stopped = signum

    previous = {
        sig: signal.signal(sig, stop) for sig in (signal.SIGINT, signal.SIGTERM)
    }
    try:
        # Only skip rows while their repository owner remains active.
        cursor = 0
        deferred = {}
        while True:
            for key, (proc, _, _) in list(active.items()):
                if proc.poll() is None:
                    continue
                del active[key]
                cursor = 0
                deferred.clear()
                publish(out, db, key)
                run = Run.load(out, db, key)
                if run.report["status"] == "running":
                    recover(run)
                print(key, run.report["status"], flush=True)

            if not stopped and len(active) < jobs:
                rows = db.execute(
                    "SELECT rowid,id FROM tasks WHERE status='queued' AND rowid>? ORDER BY rowid",
                    (cursor,),
                ).fetchall()
                for rowid, key in rows:
                    cursor = rowid
                    if stopped or len(active) == jobs:
                        break
                    run = Run.load(out, db, key)
                    if bool(run.report.get("intake")) != bool(intake):
                        continue
                    after = run.report.get("after", ())
                    if any(k in active for k in after) or waiting(db, after):
                        continue
                    try:
                        repo = repository(run.report["repo"])
                    except (OSError, subprocess.SubprocessError):
                        run.finish(
                            "blocked",
                            failure_class="operator_required",
                            error="Cannot identify Git repository",
                        )
                        print(key, "blocked", flush=True)
                        continue
                    occupied = [
                        s for _, identity, s in active.values() if identity == repo
                    ]
                    if len(occupied) >= per_repo:
                        continue
                    access = scope(run) if per_repo > 1 else None
                    # Earlier eligible waiters reserve their conflicting paths.
                    if any(
                        conflicts(access, other)
                        for other in occupied + deferred.get(repo, [])
                    ):
                        deferred.setdefault(repo, []).append(access)
                        continue
                    if stopped:
                        continue
                    if intake and not intake(run):
                        continue
                    # Run.save compares the original SQLite report in a short transaction.
                    run.transition("running", started=now())
                    try:
                        proc = launch(out, key, locks)
                    except OSError:
                        run.finish(
                            "blocked",
                            failure_class="operator_required",
                            error="Cannot start task process",
                        )
                        print(key, "blocked", flush=True)
                        continue
                    active[key] = proc, repo, access
            if not active:
                break
            time.sleep(0.05)
    finally:
        for proc, _, _ in active.values():
            proc.wait()
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    if stopped:
        raise SystemExit(128 + stopped)
