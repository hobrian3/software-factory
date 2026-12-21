import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from software_factory import observations as obs
from software_factory.artifacts import Preparation, Run, connect


def test_migration_and_concurrency(tmp_path, repo):
    out = tmp_path / "private"
    with closing(connect(out)) as db:
        run = Run(out, db)
        run.finish("blocked", error="Worker interrupted", repo=str(repo))
        original = run.report.copy()
        assert Run.load(out, db, run.path.name).report == original

    def store(i):
        Preparation("wheel_download").save(
            out, repo, str(i % 3), "pip", "blocked", "artifact_path_not_approved"
        )

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(store, range(12)))
    with closing(connect(out)) as db, db:
        obs.analyze(db, out)
        obs.analyze(db, out)
        assert db.execute(
            "select count(*),count(distinct project),count(distinct improvement) from observations_v1 where component='prepare.pip'"
        ).fetchone() == (12, 3, 1)
        assert db.execute("select count(*) from observations_v1").fetchone() == (13,)
        assert db.execute(
            "select reason from improvements_v1 where component='verification'"
        ).fetchone() == ("worker_interrupted",)


def test_application_is_not_factory_defect(tmp_path, repo):
    with closing(connect(tmp_path)) as db, db:
        obs.schema(db)
        obs.report(
            db,
            dict(
                run_id="x",
                repo=str(repo),
                error="PRIVATE://secret",
                status="failed",
                max_retries=0,
            ),
        )
        value = db.execute("select * from observations_v1").fetchone()
        assert value[6] == "failed" and value[6] not in obs.RULES
        assert "PRIVATE" not in json.dumps(value) and str(repo) not in json.dumps(value)


def test_rank_and_state(factory, tmp_path, monkeypatch):
    out = tmp_path / "state"
    cmd = ("improvements", "--json")
    for i in range(3):
        obs.event(
            "prepare.pip", "artifact_path_not_approved", tmp_path / str(i), out=out
        )
    (item,) = json.loads(factory(*cmd, "list", "--priority", "P1"))
    assert item["repositories"] == item["occurrences"] == 3
    key = item["id"]
    factory(*cmd, "dismiss", key)
    factory(*cmd, "dismiss", key, code=2)
    factory(*cmd, "reopen", key)
    assert json.loads(factory(*cmd, "inspect", key))["status"] == "reopened"
    assert json.loads(factory(*cmd, "confirm", "integrity"))["priority"] == "P0"
    assert (
        json.loads(
            factory("improvements", "--out", tmp_path / "other", "--json", "list")
        )
        == []
    )


def test_environment_stops_at_triage(factory, tmp_path):
    out = tmp_path / "state"
    obs.event("verification", "docker_unavailable", out=out)
    (item,) = json.loads(factory("improvements", "--json", "list"))
    assert item["category"] == "ENVIRONMENT_PREREQUISITE"
    factory("improvements", "propose", item["id"], code=2)


def approved(factory, tmp_path, repo, example):
    cmd = ("improvements", "--json")
    out = tmp_path / "state"
    obs.event("onboarding", "unsupported", repo, out=out)
    key = json.loads(factory(*cmd, "list"))[0]["id"]
    factory(*cmd, "propose", key)
    config = out / "improvements.toml"
    config.write_text(f'checkout = "{repo}"\n')
    config.chmod(0o600)
    factory(
        *cmd,
        "approve",
        key,
        "--task",
        example / "task.toml",
        "--verification",
        example / "verification.toml",
    )
    return key


@pytest.mark.docker
def test_frozen_reproduction(factory, tmp_path, repo, example):
    key = approved(factory, tmp_path, repo, example)
    data = json.loads(factory("improvements", "--json", "reproduce", key))
    assert data["status"] == "reproduced"
    assert data["history"][-1]["detail"]["baseline"]["checks"]["failed"]


@pytest.mark.docker
@pytest.mark.usefixtures("private_umask")
def test_improvement_lifecycle(factory, tmp_path, repo, example):
    from software_factory.workspace import git

    key = approved(factory, tmp_path, repo, example)
    cmd = ("improvements", "--json")
    review = tmp_path / "review"
    review.mkdir()
    (review / "1.json").write_text(
        json.dumps(
            dict(
                schema_version=1,
                verdict="passed",
                summary="Scripted control",
                findings=[],
            )
        )
    )
    args = (
        *cmd,
        "implement",
        key,
        "--fixtures",
        example / "fixtures",
        "--review-fixtures",
        review,
        "--retries",
        "1",
    )
    factory(*args, code=2)
    factory(*cmd, "reproduce", key)
    factory(*args, "--publish-draft", code=2)
    run = json.loads(factory(*args))["run_id"]
    factory(*args, code=2)
    factory("worker", "--jobs", "2")
    item = json.loads(factory(*cmd, "inspect", key))
    assert item["status"] == "verified", factory("inspect", run)
    assert json.loads(factory("inspect", run))["improvement_id"] == key
    out = tmp_path / "state"
    config = out / "improvements.toml"
    config.write_text(config.read_text() + 'integration_ref="refs/heads/integrated"\n')
    git(repo, "branch", "integrated")
    factory(*cmd, "resolve", key, code=2)
    git(repo, "apply", "--index", str(out / run / "change.patch"))
    git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=a@test.invalid",
        "commit",
        "-m",
        "test",
    )
    git(repo, "branch", "-f", "integrated", "HEAD")
    assert json.loads(factory(*cmd, "resolve", key))["status"] == "resolved"
    obs.event("onboarding", "unsupported", repo, out=out)
    assert json.loads(factory(*cmd, "inspect", key))["status"] == "reopened"
    factory(*args, code=2)


def test_benchmark_delay(factory, tmp_path):
    import sqlite3

    out = tmp_path / "state/benchmarks"
    out.mkdir(parents=True)
    with closing(sqlite3.connect(out / "history.sqlite3")) as db, db:
        db.execute("CREATE TABLE sessions(id,started,metadata)")
        db.execute("CREATE TABLE samples(session,scenario,mode,iteration,result)")
        for i, (machine, delay) in enumerate([(1, 1), (2, 4), (1, 1.3)]):
            meta = dict(
                candidate=dict(version="0.11.0"),
                compatibility=dict(
                    schema=1,
                    machine=machine,
                    workload="fixture",
                    baseline="pinned",
                    self_ref="fixed",
                ),
            )
            db.execute(
                "INSERT INTO sessions VALUES(?,?,?)",
                (i, f"2026-01-0{i + 1}", json.dumps(meta)),
            )
            for j in range(6):
                db.execute(
                    "INSERT INTO samples VALUES(?,?,?,?,?)",
                    (
                        i,
                        "A",
                        "default",
                        j,
                        json.dumps(
                            dict(
                                errors=[],
                                seconds=delay if j else 99,
                                submitted=1,
                                completed=1,
                                passed=1,
                                blocked=0,
                            )
                        ),
                    ),
                )
    cmd = ("improvements", "--json")
    for _ in range(2):
        factory(*cmd, "analyze")
    (item,) = json.loads(factory(*cmd, "list"))
    assert item["category"] == "FACTORY_PERFORMANCE"
    factory(*cmd, "propose", item["id"])
    metrics = json.loads(factory(*cmd, "metrics"))
    assert metrics["observations"] == 1
    assert metrics["benchmarks"][0]["change_pct"] == pytest.approx(30)
    assert metrics["implementation_success"] is None


def test_export_private_control(factory, tmp_path, repo, monkeypatch):
    out = tmp_path / "state"
    monkeypatch.setenv("FACTORY_OFFLINE", "1")
    obs.event("onboarding", "unsupported", repo, out=out)
    cmd = ("improvements", "--json")
    key = json.loads(factory(*cmd, "list"))[0]["id"]
    factory(*cmd, "export", key, code=2)
    safe = factory(*cmd, "export", key, "--authorized")
    assert str(repo) not in safe and obs.digest(repo) not in safe
    assert "target" not in json.loads(safe)


def test_unavailable_engine(factory, repo, example, monkeypatch):
    import subprocess

    from software_factory.execution import runner

    def unavailable(_):
        raise subprocess.CalledProcessError(1, ["docker", "info"])

    monkeypatch.setattr(runner, "image_id", unavailable)
    factory("run", "--repo", repo, "--task", example / "task.toml", "--demo", code=3)
    (finding,) = json.loads(factory("improvements", "--json", "list"))
    assert finding["category"] == "ENVIRONMENT_PREREQUISITE"
    factory("improvements", "implement", finding["id"], code=2)


def test_installation_preserves_state(factory, tmp_path, monkeypatch):
    from software_factory.distribution import receipt

    state = tmp_path / "state"
    monkeypatch.setenv("FACTORY_HOME", str(state))
    factory("improvements", "list")
    file = state / "tasks.sqlite3"
    original = file.read_bytes()
    receipt("upgrade", False)
    receipt("rollback", True)
    assert file.read_bytes() == original
    for _ in range(2):
        assert (
            json.loads(factory("improvements", "--json", "metrics"))["observations"]
            == 2
        )
    (only,) = json.loads(factory("improvements", "--json", "list"))
    assert only["reason"] == "upgrade_failed"


def test_blocked_parent_can_be_retired(factory, tmp_path, repo, example, monkeypatch):
    from software_factory import improvements

    monkeypatch.setattr(improvements, "image_id", lambda _: "fixed")
    monkeypatch.setattr(
        improvements,
        "exercise",
        lambda *_: dict(status="failed", checks=dict(failed=1)),
    )
    key = approved(factory, tmp_path, repo, example)
    cmd = ("improvements", "--json")
    factory(*cmd, "reproduce", key)
    run = json.loads(
        factory(
            *cmd,
            "implement",
            key,
            "--fixtures",
            tmp_path,
            "--review-fixtures",
            tmp_path,
        )
    )["run_id"]
    factory(*cmd, "dismiss", key, code=2)
    out = tmp_path / "state"
    with closing(connect(out)) as db:
        r = Run.load(out, db, run)
        r.transition("running")
        from software_factory.execution.worker import recover

        recover(r)
    assert json.loads(factory(*cmd, "inspect", key))["run_status"] == "blocked"
    factory(*cmd, "dismiss", key)
    factory(*cmd, "reopen", key)
    factory("resume", run, code=2)
    assert json.loads(factory("inspect", run))["status"] == "blocked"


@pytest.fixture
def private_umask():
    import os

    previous = os.umask(0o077)
    try:
        yield
    finally:
        os.umask(previous)


def test_attempt_denominators(factory, tmp_path):
    out = tmp_path / "state"
    with closing(connect(out)) as db, db:
        obs.schema(db)
        for i in range(10):
            attempts = [dict(status="passed")]
            if i == 0:
                attempts.insert(0, dict(status="rejected"))
            obs.report(
                db,
                dict(
                    run_id=str(i),
                    status="passed",
                    attempts=attempts,
                    reviews=[dict(status="completed", verdict="passed")],
                ),
            )
        obs.report(
            db,
            dict(
                run_id="11",
                status="blocked",
                attempts=[dict(status="passed")],
                reviews=[dict(status="failed", verdict=None, error="timeout")],
            ),
        )
    rates = {
        x["component"]: x
        for x in json.loads(factory("improvements", "--json", "metrics"))[
            "by_component"
        ]
    }
    assert rates["candidate"]["affected_fraction"] == pytest.approx(1 / 11)
    assert rates["repair"]["observations"] == 1
    assert rates["review"]["affected_fraction"] == pytest.approx(1 / 11)


def test_separate_incidents(factory):
    args = ("improvements", "--json", "confirm", "integrity")
    first = json.loads(factory(*args))
    factory("improvements", "dismiss", first["id"])
    assert json.loads(factory(*args))["id"] != first["id"]
    grouped = (*args, "--signature", "synthetic-case")
    assert json.loads(factory(*grouped))["occurrences"] == 1
    assert json.loads(factory(*grouped))["occurrences"] == 2


def test_private_first_install(tmp_path, monkeypatch):
    import os

    from software_factory.distribution import receipt

    state = tmp_path / "first"
    monkeypatch.setenv("FACTORY_HOME", str(state))
    previous = os.umask(0o022)
    try:
        receipt("install", True)
        assert state.stat().st_mode & 0o777 == 0o700
        with closing(connect(state)) as db:
            obs.schema(db)
            obs.installations(db, state)
            assert db.execute("SELECT count(*) FROM observations_v1").fetchone() == (1,)
    finally:
        os.umask(previous)


def test_replay_comparison_evidence(factory, tmp_path):
    folder = tmp_path / "state/replays"
    folder.mkdir(parents=True)
    for n, comparison in enumerate(["matched", "different", "insufficient_evidence"]):
        (folder / f"{n:032x}.json").write_text(
            json.dumps(
                dict(
                    execution_type="replay",
                    matches=comparison == "matched",
                    comparison=comparison,
                )
            )
        )
    for _ in range(2):
        rows = json.loads(factory("improvements", "--json", "list"))
        assert {x["reason"]: x["occurrences"] for x in rows} == {
            "replay_mismatch": 1,
            "unavailable": 1,
        }
