"""Process barriers at the real scripted provider, without sleeping for overlap."""

import errno
import json
import os
import subprocess
import sys
import time
from contextlib import closing

import pytest

from software_factory import distribution
from software_factory.artifacts import Run, connect
from software_factory.execution.worker import repository
from software_factory.workspace import git


def submit(factory, repo, example, folder, *, task=None):
    folder.mkdir()
    os.mkfifo(folder / "1.json")
    return factory(
        "run",
        "--queue-only",
        "--demo",
        "--repo",
        repo,
        "--task",
        task or example / "task.toml",
        "--verification",
        example / "verification.toml",
        "--max-retries",
        0,
        "--timeout",
        60,
        "--fixtures",
        folder,
    ).split()[1]


def worker(*options, prefix=None):
    code = "from software_factory.cli import app; "
    if prefix:
        code += f"import sys; sys.prefix={str(prefix)!r}; "
    return subprocess.Popen([sys.executable, "-c", code + "app()", "worker", *options])


def wait_for(predicate, limit=20):
    end = time.monotonic() + limit
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(0.02)
    pytest.fail("Timed out at process barrier")


def proposal(folder):
    def reader_ready():
        nonlocal fd
        try:
            fd = os.open(folder / "1.json", os.O_WRONLY | os.O_NONBLOCK)
        except OSError as exc:
            if exc.errno != errno.ENXIO:
                raise
        return fd is not None

    fd = None
    wait_for(reader_ready)
    return os.fdopen(fd, "wb", buffering=0)


@pytest.fixture
def queue(tmp_path, repo, example, factory, monkeypatch):
    # Documentation with an invalid proposal needs no verification container.
    docker = tmp_path / "docker"
    docker.write_text(
        '#!/bin/sh\ncase "$1" in info) echo "linux 2";; image) echo fixed;; *) exit 1;; esac\n'
    )
    docker.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("FACTORY_OFFLINE", "1")
    task = tmp_path / "task.toml"
    task.write_text('kind="documentation"\n' + (example / "task.toml").read_text())
    repos = [repo]
    for name in ["b", "c"]:
        git(tmp_path, "clone", "--no-local", str(repo), name)
        repos.append(tmp_path / name)
    return [
        submit(factory, path, example, tmp_path / str(i), task=task)
        for i, path in enumerate(repos)
    ]


def events(tmp_path, key):
    return [
        json.loads(line)["status"]
        for line in (tmp_path / "state" / key / "events.jsonl").read_text().splitlines()
    ]


@pytest.mark.parametrize("jobs", ["0", "-1", "3", "bad"])
def test_invalid_jobs_before_dispatch(factory, queue, tmp_path, jobs):
    factory("worker", "--jobs", jobs, code=2)
    assert all(events(tmp_path, k) == ["queued"] for k in queue)


@pytest.mark.parametrize("options", [(), ("--jobs", "1")])
def test_serial_worker(queue, tmp_path, options):
    with worker(*options) as process:
        for i in range(3):
            with proposal(tmp_path / str(i)):
                for key in queue[i + 1 :]:
                    assert events(tmp_path, key) == ["queued"]
        assert process.wait(10) == 0
    assert all(events(tmp_path, key).count("generating") == 1 for key in queue)


def test_competing_workers(queue, tmp_path):
    with worker("--jobs", "2") as first, worker("--jobs", "2") as second:
        with proposal(tmp_path / "0"), proposal(tmp_path / "1"):
            wait_for(lambda: first.poll() is not None or second.poll() is not None)
            assert events(tmp_path, queue[2]) == ["queued"]
        with proposal(tmp_path / "2"):
            assert any("failed" in events(tmp_path, key) for key in queue[:2])
        assert first.wait(10) == second.wait(10) == 0
    for key in queue:
        log = events(tmp_path, key)
        assert log.count("running") == log.count("generating") == 1


@pytest.mark.parametrize("hard", [False, True])
def test_coordinator_exit_and_locks(queue, tmp_path, hard):
    prefix = tmp_path / "tools" / "factory"
    prefix.mkdir(parents=True)
    (prefix / "uv-receipt.toml").touch()
    with worker("--jobs", "2", prefix=prefix) as process:
        with proposal(tmp_path / "0"), proposal(tmp_path / "1"):
            if hard:
                process.kill()
                process.wait(5)
            else:
                process.terminate()
            with worker("--jobs", "2") as contender:
                assert contender.wait(5) == 0
            with (
                pytest.raises(ValueError, match="busy"),
                distribution.tool_lock(prefix.parent, exclusive=True),
            ):
                pytest.fail("installer entered while tasks active")
            assert events(tmp_path, queue[2]) == ["queued"]
        assert process.wait(10) != 0

    def released():
        try:
            with distribution.tool_lock(prefix.parent, exclusive=True):
                return True
        except ValueError:
            return False

    wait_for(released)
    assert events(tmp_path, queue[2]) == ["queued"]
    with worker("--jobs", "2") as restarted, proposal(tmp_path / "2") as gate:
        gate.close()
        assert restarted.wait(10) == 0
    assert all(events(tmp_path, k).count("generating") == 1 for k in queue)


def test_abandoned_claim_and_ambiguous_repair(queue, tmp_path, factory):
    state = tmp_path / "state"
    with closing(connect(state)) as db:
        run = Run.load(state, db, queue[0])
        run.report.update(
            repair_dispatch=2,
            repair_policy={"limit": 2, "checks": {}},
            agent_calls=[{"attempt": 2}],
        )
        run.transition("running")
        for key in queue[1:]:
            Run.load(state, db, key).transition("running")
    factory("worker", "--jobs", 2)
    assert "interrupted before candidate checkpoint" in factory(
        "resume", queue[0], code=3
    )
    report = json.loads(factory("inspect", queue[0]))
    assert report["repair_budget"]["used"] == 0
    assert report["agent_calls"] == [{"attempt": 2}]
    assert all("generating" not in events(tmp_path, k) for k in queue)


def test_canonical_repository(repo, tmp_path):
    git(repo, "worktree", "add", "--detach", str(tmp_path / "linked"), "HEAD")
    alias = tmp_path / "alias"
    alias.symlink_to(repo, target_is_directory=True)
    assert repository(repo) == repository(alias) == repository(tmp_path / "linked")


@pytest.mark.docker
def test_linked_worktree_waits_and_independent_task_overlaps(
    tmp_path, repo, example, factory
):
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "--detach", str(linked), "HEAD")
    git(tmp_path, "clone", "--no-local", str(repo), "other")
    a1, a2, b1 = [
        submit(factory, p, example, tmp_path / name)
        for p, name in [(repo, "a1"), (linked, "a2"), (tmp_path / "other", "b1")]
    ]
    good = (example / "fixtures/2.json").read_bytes()
    with worker("--jobs", "2") as process:
        with proposal(tmp_path / "a1") as first, proposal(tmp_path / "b1") as other:
            assert events(tmp_path, a2) == ["queued"]
            first.write(good)
            other.write((example / "fixtures/1.json").read_bytes())
        with proposal(tmp_path / "a2") as second:
            assert "passed" in events(tmp_path, a1)
            second.write(good)
        assert process.wait(60) == 0
    reports = [json.loads(factory("inspect", key)) for key in [a1, a2, b1]]
    assert [r["status"] for r in reports] == ["passed", "passed", "failed"]
    assert reports[0]["candidate_sha256"] != reports[2]["candidate_sha256"]
    for report in reports:
        assert len(report["agent_calls"]) == 1
        assert report["attempts"][0]["candidate_sha256"] == report["candidate_sha256"]


def test_each_verified_attempt_keeps_its_candidate(
    factory, repo, example, monkeypatch, tmp_path
):
    from software_factory import replay
    from software_factory.execution import runner

    monkeypatch.setattr(runner, "image_id", lambda _: "fixed")
    monkeypatch.setattr(
        runner.verification,
        "verify",
        lambda *_: dict(status="failed", output="baseline"),
    )
    identities = []

    def verify(root, *args):
        identities.append(replay.tree_hash(root))
        failed = len(identities) == 1
        return dict(
            status="failed" if failed else "passed",
            exit_code=int(failed),
            output="",
            duration_seconds=0,
        )

    monkeypatch.setattr(runner.verification, "verify_candidate", verify)
    key = factory(
        "run", "--demo", "--repo", repo, "--task", example / "task.toml"
    ).split()[1]
    r = json.loads(factory("inspect", key))
    assert len(set(identities)) == 2
    assert [a.get("candidate_sha256") for a in r["attempts"]] == identities
    for i, digest in enumerate(identities, 1):
        saved = tmp_path / "state" / key / f"attempts/{i:03d}/verification.json"
        assert json.loads(saved.read_text())["candidate_sha256"] == digest


def test_parallel_first_claim_with_repair_budget(factory, queue, tmp_path):
    state = tmp_path / "state"
    with closing(connect(state)) as db:
        run = Run.load(state, db, queue[0])
        assert "execution_seconds" not in run.report
        run.report["repair_policy"] = {"limit": 1, "checks": {}}
        run.save()
    for i in range(3):
        (tmp_path / str(i) / "1.json").unlink()
    factory("worker", "--jobs", "2")
    reports = [json.loads(factory("inspect", key)) for key in queue]
    assert all(events(tmp_path, key).count("generating") == 1 for key in queue)
    assert reports[0]["repair_budget"]["used"] == 0
    assert "repair_budget" not in reports[1]
    assert all(r["status"] == "blocked" and r["execution_seconds"] > 0 for r in reports)
