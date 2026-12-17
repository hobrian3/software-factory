import json
import shutil
import subprocess
import time

import pytest
from typer.testing import CliRunner

from software_factory import runner
from software_factory.agents import Mock
from software_factory.cli import app
from software_factory.workspace import git


@pytest.fixture
def factory(tmp_path, monkeypatch):
    monkeypatch.setenv("FACTORY_HOME", str(tmp_path / "state"))

    def invoke(*args, code=0):
        result = CliRunner().invoke(app, list(map(str, args)))
        assert result.exit_code == code, (result.output, result.exception)
        return result.output

    return invoke


@pytest.mark.docker
def test_queue_block_resume(factory, tmp_path, example, repo):
    fixtures = tmp_path / "partial"
    fixtures.mkdir()
    shutil.copy(example / "fixtures/1.json", fixtures)
    common = ["run", "--queue-only", "--repo", repo, "--task"]
    first = factory(*common, example / "task.toml", "--fixtures", fixtures).split()[1]
    second = factory(*common, example / "count/task.toml").split()[1]
    assert factory("status").count("queued") == 2
    path = tmp_path / "state" / first
    assert (tmp_path / "state/tasks.sqlite3").is_file()
    factory("worker")
    blocked = json.loads(factory("inspect", first))
    assert blocked["status"] == "blocked" and len(blocked["attempts"]) == 1
    assert json.loads(factory("inspect", second))["status"] == "passed"
    factory("resume", second, code=2)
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
        "run", "--repo", repo, "--task", example / "task.toml", "--queue-only"
    ).split()[1]
    (tmp_path / "state" / key / "acceptance.py").write_text("raise AssertionError")
    factory("worker")
    report = json.loads(factory("inspect", key))
    assert report["status"] == "blocked" and "Input changed" in report["error"]


def test_transient_timeout(factory, repo, example, monkeypatch):
    monkeypatch.setattr(runner, "image_id", lambda _: "local")
    monkeypatch.setattr(
        runner, "verify", lambda *args: {"status": "passed", "output": "ok"}
    )
    original = Mock.propose

    def simulate(self, request, timeout):
        assert timeout == 5
        if request.attempt == 1:
            raise subprocess.TimeoutExpired(["agent"], timeout)
        assert request.feedback == "Agent timed out"
        return original(self, request, timeout)

    monkeypatch.setattr(Mock, "propose", simulate)
    key = factory(
        "run", "--repo", repo, "--task", example / "task.toml", "--agent-timeout", 5
    ).split()[1]
    report = json.loads(factory("inspect", key))
    assert [a["status"] for a in report["attempts"]] == ["timeout", "passed"]


def test_worker_deadline(factory, repo, example, monkeypatch):
    monkeypatch.setattr(runner, "image_id", lambda _: time.sleep(10))
    key = factory(
        "run", "--repo", repo, "--task", example / "task.toml", "--timeout", 1, code=3
    ).split()[1]
    assert json.loads(factory("inspect", key))["error"] == "Run deadline exceeded"


@pytest.mark.docker
def test_self_delivery(factory, repo, tmp_path, example):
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
        "--repo",
        repo,
        "--task",
        example.parent / "self/task.toml",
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
        "run", "--repo", repo, "--task", example / "task.toml", "--queue-only"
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
