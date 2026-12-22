import json
import shutil
import subprocess
import time

import pytest

from software_factory.agents import ScriptedAgent
from software_factory.execution import runner
from software_factory.workspace import git


@pytest.mark.docker
def test_queue_block_resume(factory, tmp_path, example, repo):
    fixtures = tmp_path / "partial"
    fixtures.mkdir()
    shutil.copy(example / "fixtures/1.json", fixtures)
    common = ["run", "--demo", "--queue-only", "--repo", repo, "--task"]
    first = factory(*common, example / "task.toml", "--fixtures", fixtures).split()[1]
    second = factory(*common, example / "count/task.toml").split()[1]
    assert factory("status").count("queued") == 2
    path = tmp_path / "state" / first
    assert (tmp_path / "state/tasks.sqlite3").is_file()
    factory("worker")
    blocked = json.loads(factory("inspect", first))
    assert blocked["status"] == "blocked" and len(blocked["attempts"]) == 1
    assert json.loads(factory("inspect", second))["status"] == "passed"
    assert "Only blocked runs" in factory("resume", second, code=2)
    # The branch can advance while the run is blocked.
    git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "--allow-empty",
        "-m",
        "later",
    )
    shutil.copy(example / "fixtures/2.json", fixtures)
    factory("resume", first)
    done = json.loads(factory("inspect", first))
    assert done == json.loads((path / "report.json").read_text())
    assert done["status"] == "passed" and done["resumes"] == 1
    assert done["base_commit"] == blocked["base_commit"]
    assert done["attempts"][0] == blocked["attempts"][0]
    assert done["attempts"][1]["checks"] == {"passed": 6}
    events = [
        json.loads(line) for line in (path / "events.jsonl").read_text().splitlines()
    ]
    assert any(e.get("feedback_bytes", 0) > 0 and e["attempt"] == 2 for e in events)


def test_pinned_checks(factory, repo, example, tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "image_id", lambda _: "local")
    key = factory(
        "run", "--demo", "--repo", repo, "--task", example / "task.toml", "--queue-only"
    ).split()[1]
    (tmp_path / "state" / key / "acceptance.py").write_text("raise AssertionError")
    factory("worker")
    report = json.loads(factory("inspect", key))
    assert report["status"] == "blocked" and "Input changed" in report["error"]


def test_transient_timeout(factory, repo, example, monkeypatch):
    monkeypatch.setattr(runner, "image_id", lambda _: "local")
    outcomes = iter(["failed", "passed"])
    monkeypatch.setattr(
        runner.verification,
        "verify",
        lambda *args: {"status": next(outcomes), "output": "ok"},
    )
    original = ScriptedAgent.propose

    def simulate(self, request, timeout):
        assert timeout == 5
        if request.attempt == 1:
            raise subprocess.TimeoutExpired(["agent"], timeout)
        assert request.feedback == "Agent timed out"
        return original(self, request, timeout)

    monkeypatch.setattr(ScriptedAgent, "propose", simulate)
    key = factory(
        "run",
        "--demo",
        "--repo",
        repo,
        "--task",
        example / "task.toml",
        "--agent-timeout",
        5,
    ).split()[1]
    report = json.loads(factory("inspect", key))
    assert [a["status"] for a in report["attempts"]] == ["timeout", "passed"]


def test_worker_deadline(factory, repo, example, monkeypatch):
    monkeypatch.setattr(runner, "image_id", lambda _: time.sleep(10))
    key = factory(
        "run",
        "--demo",
        "--repo",
        repo,
        "--task",
        example / "task.toml",
        "--timeout",
        1,
        code=3,
    ).split()[1]
    assert json.loads(factory("inspect", key))["error"] == "Run deadline exceeded"


@pytest.mark.docker
def test_scripted_delivery(factory, repo, tmp_path, example):
    project = example.parents[1]
    relative = "src/software_factory/artifacts.py"
    shutil.copytree(
        project / "src", repo / "src", ignore=shutil.ignore_patterns("__pycache__")
    )
    git(repo, "add", "src")
    git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        "factory",
    )
    original = (repo / relative).read_text()
    change = original.replace(
        '"time": now()', '"run_id": self.path.name, "time": now()'
    )
    proposal = {
        "summary": "Include run ID",
        "files": [{"path": relative, "content": change}],
    }
    (tmp_path / "1.json").write_text(json.dumps(proposal))
    key = factory(
        "run",
        "--demo",
        "--repo",
        repo,
        "--task",
        project / "benchmarks/self/task.toml",
        "--fixtures",
        tmp_path,
    ).split()[1]
    report = json.loads(factory("inspect", key))
    assert report["status"] == "passed" and report["changed_files"] == [relative]
    assert (repo / relative).read_text() == (project / relative).read_text() == original
    git(repo, "apply", "--check", str(tmp_path / "state" / key / "change.patch"))
    assert not git(repo, "status", "--porcelain")


def test_single_worker_and_recovery(factory, repo, example, tmp_path):
    import fcntl
    import sqlite3
    from contextlib import closing

    state = tmp_path / "state"
    key = factory(
        "run", "--demo", "--repo", repo, "--task", example / "task.toml", "--queue-only"
    ).split()[1]
    with (state / "worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        factory("worker")
        assert json.loads(factory("inspect", key))["status"] == "queued"
    with closing(sqlite3.connect(state / "tasks.sqlite3")) as db, db:
        db.execute(
            "UPDATE tasks SET status='running',report=json_set(report,'$.status','running')"
        )
    factory("worker")
    report = json.loads(factory("inspect", key))
    assert report["status"] == "blocked" and report["error"] == "Worker interrupted"


@pytest.mark.docker
@pytest.mark.parametrize(
    ("kind", "file", "expected"),
    [
        ("functional", "README.md", "rejected"),
        ("documentation", "README.md", "passed"),
        ("documentation", "processor.py", "rejected"),
        ("functional", "processor.py", "baseline_passed"),
    ],
)
def test_task_evidence(factory, repo, tmp_path, kind, file, expected):
    task = tmp_path / "task.toml"
    task.write_text(f"""
kind = "{kind}"
id = "example"
title = "Explain the input"
description = "Document the event input format"
allowed_paths = ["README.md", "processor.py"]
acceptance_criteria = ["The README mentions an event array"]
""")
    (tmp_path / "verification.toml").write_text("""image = "python:3.12-slim"
tests = "acceptance.py"
command = ["python","-c","import json; print(json.dumps(open('README.md').read()))"]
""")
    target = "JSON" if expected == "baseline_passed" else "event array"
    (tmp_path / "acceptance.py").write_text(
        f"def test_input(execute):\n    assert {target!r} in execute(None)\n"
    )
    edits = [{"path": file, "content": "# Send an event array"}]
    if file == "README.md" and kind == "functional":
        edits.append(
            {"path": "processor.py", "content": (repo / "processor.py").read_text()}
        )
    (tmp_path / "1.json").write_text(
        json.dumps({"summary": "Update input guide", "files": edits})
    )
    key = factory(
        "run",
        "--demo",
        "--repo",
        repo,
        "--task",
        task,
        "--fixtures",
        tmp_path,
        "--max-retries",
        0,
        code=int(expected != "passed"),
    ).split()[1]
    report = json.loads(factory("inspect", key))
    if expected == "baseline_passed":
        assert report["baseline"]["status"] == "passed"
        assert report["attempts"] == []
    else:
        assert report["attempts"][0]["status"] == expected
    assert (report["status"] == "passed") == (expected == "passed")


def test_status_json(factory, tmp_path):
    from contextlib import closing

    from software_factory.artifacts import Run, connect

    out = tmp_path / "other"
    assert json.loads(factory("status", "--json")) == []
    with closing(connect(out)) as db:
        old = Run(out, db)
        old.report["attempts"] = [{"feedback": "private"}, {}]
        old.transition("blocked", task_id="a spaced task", error="private")
        new = Run(out, db)
        new.transition("queued", task_id="next", after=[old.path.name, "missing"])
    assert json.loads(factory("status", "--json", "--out", out)) == [
        dict(
            run_id=new.path.name,
            status="queued",
            task_id="next",
            attempt_count=0,
            after=[old.path.name, "missing"],
            waiting_for={old.path.name: "blocked", "missing": "missing"},
        ),
        dict(
            run_id=old.path.name,
            status="blocked",
            task_id="a spaced task",
            attempt_count=2,
        ),
    ]
    assert factory("status", "--out", out).splitlines()[0].split() == [
        "RUN",
        "ID",
        "STATUS",
        "TASK",
    ]


def test_resume_rechecks_saved_candidate_without_regeneration(
    factory, repo, example, monkeypatch
):
    monkeypatch.setattr(runner, "image_id", lambda _: "fixed")
    monkeypatch.setattr(
        runner.verification,
        "verify",
        lambda *_: dict(status="failed", output="baseline"),
    )
    seen = []

    def check(root, *args):
        seen.append((root / "processor.py").read_bytes())
        if len(seen) == 1:
            raise RuntimeError("Verifier unavailable")
        return dict(status="passed", exit_code=0, duration_seconds=0, output="")

    monkeypatch.setattr(runner.verification, "verify_candidate", check)
    key = factory(
        "run",
        "--repo",
        repo,
        "--task",
        example / "task.toml",
        "--demo",
        "--max-retries",
        "0",
        code=3,
    ).split()[1]
    before = json.loads(factory("inspect", key))
    assert before["patch_attempt"] == 1 and not before["attempts"]
    factory("resume", key)
    after = json.loads(factory("inspect", key))
    assert (
        after["status"] == "passed" and after["patch_sha256"] == before["patch_sha256"]
    )
    assert len(after["agent_calls"]) == len(after["attempts"]) == 1
    assert len(seen) == 2 and seen[0] == seen[1]


def test_report_publication_order(tmp_path, monkeypatch):
    from software_factory import artifacts
    from software_factory.artifacts import Run, connect

    db = connect(tmp_path)
    other = connect(tmp_path)
    run = Run(tmp_path, db)
    key = run.path.name
    write = artifacts.write
    other.execute("PRAGMA busy_timeout=0")

    def pause(path, data):
        if data["status"] == "queued":
            import sqlite3

            # A concurrent worker can see the row, but cannot overtake publication.
            pending = Run.load(tmp_path, other, key)
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                pending.save()
        write(path, data)

    monkeypatch.setattr(artifacts, "write", pause)
    run.transition("queued")
    Run.load(tmp_path, other, key).finish("passed")
    assert json.loads((run.path / "report.json").read_text())["status"] == "passed"
    with pytest.raises(RuntimeError, match="Stale"):
        run.save()
    assert Run.load(tmp_path, db, key).report["status"] == "passed"


def test_failed_report_publication(tmp_path, monkeypatch):
    from software_factory import artifacts
    from software_factory.artifacts import Run, connect
    from software_factory.execution.worker import drain

    db = connect(tmp_path)
    run = Run(tmp_path, db)
    run.transition("running")

    def unavailable(*_):
        raise OSError("publication failed")

    with monkeypatch.context() as m:
        m.setattr(artifacts, "write", unavailable)
        with pytest.raises(OSError):
            run.finish("passed")
    drain(tmp_path, db)
    assert (
        json.loads((run.path / "report.json").read_text())
        == Run.load(tmp_path, db, run.path.name).report
        == run.report
    )


def test_local_recovery_preserves_active_sessions(tmp_path):
    import fcntl

    from software_factory.artifacts import Run, connect
    from software_factory.execution.worker import drain

    db = connect(tmp_path)
    active, abandoned = Run(tmp_path, db), Run(tmp_path, db)
    with (active.path / "verify.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for run in (active, abandoned):
            run.transition("verifying", execution_type="verification")
        drain(tmp_path, db)
        assert Run.load(tmp_path, db, active.path.name).report["status"] == "verifying"
        assert Run.load(tmp_path, db, abandoned.path.name).report["status"] == "failed"
        active.finish("passed")
    drain(tmp_path, db)
    assert Run.load(tmp_path, db, active.path.name).report["status"] == "passed"
