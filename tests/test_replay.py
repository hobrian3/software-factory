import json
from contextlib import closing

import pytest

from software_factory import replay, verification
from software_factory.agents import Codex, ScriptedAgent
from software_factory.artifacts import Run, connect
from software_factory.execution import runner
from software_factory.workspace import git


@pytest.mark.docker
@pytest.mark.parametrize("retries", [0, 1])
def test_replay(factory, tmp_path, repo, example, monkeypatch, retries):
    profile = tmp_path / "verification.toml"
    profile.write_text(
        (example / "verification.toml")
        .read_text()
        .replace('tests = "acceptance/test_events.py"', 'tests = "suite.py"')
        + """
[[checks]]
name = "project"
command = ["python", "-c", "import processor"]
"""
    )
    suite = tmp_path / "suite.py"
    suite.write_bytes((example / "acceptance/test_events.py").read_bytes())
    code = int(not retries)
    key = factory(
        "run",
        "--demo",
        "--repo",
        repo,
        "--task",
        example / "task.toml",
        "--verification",
        profile,
        "--max-retries",
        retries,
        code=code,
    ).split()[1]
    out = tmp_path / "state"
    original = factory("inspect", key)

    def snapshot():
        return {
            p: p.read_bytes()
            for p in out.rglob("*")
            if p.is_file() and p.parent != out / "replays"
        }

    before = snapshot()
    suite.unlink()
    profile.unlink()
    (repo / "processor.py").write_text("changed branch")
    git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-am",
        "later",
    )
    head = git(repo, "rev-parse", "HEAD")
    (repo / "processor.py").write_text("dirty")

    def forbidden(*args):
        pytest.fail("Replay invoked an agent")

    for agent in ScriptedAgent, Codex:
        monkeypatch.setattr(agent, "propose", forbidden)
    result = json.loads(factory("replay", key, code=code))
    assert result["matches"] and result["original"] == result["replayed"]
    assert result["attempt"] == retries + 1
    if retries:
        assert result["replayed"]["project_checks"] == [
            {"name": "project", "status": "passed", "exit_code": 0}
        ]
    else:
        assert result["replayed"]["status"] == "failed"
    assert snapshot() == before
    assert factory("inspect", key) == original
    assert git(repo, "rev-parse", "HEAD") == head
    assert (repo / "processor.py").read_text() == "dirty"


@pytest.fixture
def recorded(factory, tmp_path, repo, example, monkeypatch):
    monkeypatch.setattr(runner, "image_id", lambda _: "fixed")
    monkeypatch.setattr(replay, "image_id", lambda _: "fixed")

    def fake(*args):
        ok = len(args) == 4
        return dict(
            status="passed" if ok else "failed",
            exit_code=int(not ok),
            checks={"passed": 1} if ok else {"failed": 1},
            duration_seconds=1,
            output="",
        )

    monkeypatch.setattr(verification, "verify", fake)
    monkeypatch.setattr(verification, "verify_candidate", fake)
    key = factory(
        "run", "--demo", "--repo", repo, "--task", example / "task.toml"
    ).split()[1]
    return tmp_path / "state" / key


@pytest.mark.parametrize(
    "name",
    [
        "change.patch",
        "attempts/001/change.patch",
        "verification.toml",
        "task.toml",
        "acceptance.py",
        "manifest.json",
        "attempts/001/verification.json",
    ],
)
def test_artifact_integrity(factory, recorded, name, monkeypatch):
    monkeypatch.setattr(verification, "verify_candidate", lambda *_: pytest.fail())
    path = recorded / name
    path.write_bytes(path.read_bytes() + b"changed")
    assert "integrity mismatch" in factory("replay", recorded.name, code=2)
    path.unlink()
    assert "Missing replay artifact" in factory("replay", recorded.name, code=2)


def test_environment(factory, recorded, monkeypatch):
    monkeypatch.setattr(replay, "image_id", lambda _: "other")
    assert "image ID" in factory("replay", recorded.name, code=2)
    monkeypatch.setattr(replay.platform, "python_version", lambda: "other")
    assert "python" in factory("replay", recorded.name, code=2)


def test_missing_repo(factory, recorded, repo):
    repo.rename(repo.with_name("moved"))
    assert "repository unavailable" in factory("replay", recorded.name, code=2)


def test_drift(factory, recorded, monkeypatch):
    monkeypatch.setattr(
        verification,
        "verify_candidate",
        lambda *_: dict(
            status="passed", exit_code=0, checks={"passed": 2}, duration_seconds=0.1
        ),
    )
    assert not json.loads(factory("replay", recorded.name, code=1))["matches"]


def test_legacy(factory, tmp_path):
    out = tmp_path / "state"
    with closing(connect(out)) as db:
        old = Run(out, db)
        old.finish("passed", schema_version=2)
    assert "Legacy run" in factory("replay", old.path.name, code=2)
    assert json.loads(factory("inspect", old.path.name)) == old.report


def test_missing_image(factory, recorded, monkeypatch):
    def missing(_):
        raise FileNotFoundError()

    monkeypatch.setattr(replay, "image_id", missing)
    assert "image unavailable" in factory("replay", recorded.name, code=2)


def test_reconstruction_mismatch(factory, recorded, monkeypatch):
    monkeypatch.setattr(replay, "tree_hash", lambda _: "changed")
    monkeypatch.setattr(verification, "verify_candidate", lambda *_: pytest.fail())
    assert "tree mismatch" in factory("replay", recorded.name, code=2)


def test_repeated_earlier_patch_does_not_reuse_other_manifest(
    factory, repo, tmp_path, example, monkeypatch
):
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    for number, proposal in enumerate([1, 2, 1], 1):
        (fixtures / f"{number}.json").write_bytes(
            (example / f"fixtures/{proposal}.json").read_bytes()
        )
    monkeypatch.setattr(runner, "image_id", lambda _: "fixed")
    monkeypatch.setattr(
        verification, "verify", lambda *_: dict(status="failed", exit_code=1, output="")
    )
    key = factory(
        "run",
        "--demo",
        "--repo",
        repo,
        "--task",
        example / "task.toml",
        "--fixtures",
        fixtures,
        code=1,
    ).split()[1]
    report = json.loads(factory("inspect", key))
    assert report["attempts"][-1]["status"] == "repeated"
    assert "manifest_sha256" not in report
    assert not (tmp_path / "state" / key / "manifest.json").exists()
    assert "No verified candidate" in factory("replay", key, code=2)


@pytest.mark.parametrize(
    "previous,target",
    [
        ("0.4.0.dev0", "0.5.0"),
        ("0.5.0.dev0", "0.5.0"),
        ("0.4.0.dev0", "0.6.0.dev0"),
        ("0.5.0.dev0", "0.6.0.dev0"),
        ("0.5.0", "0.6.0.dev0"),
        ("0.4.0.dev0", "0.6.0"),
        ("0.5.0.dev0", "0.6.0"),
        ("0.5.0", "0.6.0"),
        ("0.6.0.dev0", "0.6.0"),
        ("0.4.0.dev0", "0.6.1"),
        ("0.5.0.dev0", "0.6.1"),
        ("0.5.0", "0.6.1"),
        ("0.6.0.dev0", "0.6.1"),
        ("0.6.0", "0.6.1"),
        ("0.8.0", "0.8.1"),
        ("0.8.1", "0.9.0"),
        ("0.9.0", "0.9.1"),
        ("0.9.1", "0.9.2"),
        ("0.9.2", "0.10.0"),
        ("0.10.0", "0.11.0"),
        ("0.9.2", "0.11.0"),
        ("0.9.2", "0.11.1"),
        ("0.10.0", "0.11.1"),
        ("0.11.0", "0.11.1"),
        ("0.9.2", "0.11.2"),
        ("0.10.0", "0.11.2"),
        ("0.11.0", "0.11.2"),
        ("0.11.1", "0.11.2"),
        ("0.9.2", "0.12.0"),
        ("0.10.0", "0.12.0"),
        ("0.11.0", "0.12.0"),
        ("0.11.1", "0.12.0"),
        ("0.11.2", "0.12.0"),
        ("0.9.2", "0.13.0"),
        ("0.10.0", "0.13.0"),
        ("0.11.0", "0.13.0"),
        ("0.11.1", "0.13.0"),
        ("0.11.2", "0.13.0"),
        ("0.12.0", "0.13.0"),
        ("0.9.2", "0.14.0"),
        ("0.10.0", "0.14.0"),
        ("0.11.0", "0.14.0"),
        ("0.11.1", "0.14.0"),
        ("0.11.2", "0.14.0"),
        ("0.12.0", "0.14.0"),
        ("0.13.0", "0.14.0"),
        ("0.9.2", "0.15.0"),
        ("0.10.0", "0.15.0"),
        ("0.11.0", "0.15.0"),
        ("0.11.1", "0.15.0"),
        ("0.11.2", "0.15.0"),
        ("0.12.0", "0.15.0"),
        ("0.13.0", "0.15.0"),
        ("0.14.0", "0.15.0"),
        ("0.9.2", "0.15.1"),
        ("0.10.0", "0.15.1"),
        ("0.11.0", "0.15.1"),
        ("0.11.1", "0.15.1"),
        ("0.11.2", "0.15.1"),
        ("0.12.0", "0.15.1"),
        ("0.13.0", "0.15.1"),
        ("0.14.0", "0.15.1"),
        ("0.15.0", "0.15.1"),
        ("0.9.2", "0.16.0"),
        ("0.10.0", "0.16.0"),
        ("0.11.0", "0.16.0"),
        ("0.11.1", "0.16.0"),
        ("0.11.2", "0.16.0"),
        ("0.12.0", "0.16.0"),
        ("0.13.0", "0.16.0"),
        ("0.14.0", "0.16.0"),
        ("0.15.0", "0.16.0"),
        ("0.15.1", "0.16.0"),
        ("0.9.2", "0.16.1"),
        ("0.10.0", "0.16.1"),
        ("0.11.0", "0.16.1"),
        ("0.11.1", "0.16.1"),
        ("0.11.2", "0.16.1"),
        ("0.12.0", "0.16.1"),
        ("0.13.0", "0.16.1"),
        ("0.14.0", "0.16.1"),
        ("0.15.0", "0.16.1"),
        ("0.15.1", "0.16.1"),
        ("0.16.0", "0.16.1"),
    ],
)
def test_stable_version_still_checks_environment(previous, target):
    old = {
        "packages": {"software-factory": previous, "pytest": "9"},
        "verifier_sha256": "original",
    }
    new = {**old, "packages": {**old["packages"], "software-factory": target}}
    assert replay.compatible(old, new)
    assert not replay.compatible(old, {**new, "verifier_sha256": "changed"})
    assert not replay.compatible(
        old, {**new, "packages": {**new["packages"], "pytest": "10"}}
    )


@pytest.mark.docker
def test_local_timeout_replay(factory, repo, tmp_path):
    profile = tmp_path / "timeout.toml"
    profile.write_text(
        'image="python:3.12-slim"\ncommand=["sleep","5"]\ntests="case.py"\ntimeout_seconds=1\n'
    )
    (tmp_path / "case.py").write_text("def test_case(execute): execute(None)\n")
    result = json.loads(
        factory("verify", "--repo", repo, "--verification", profile, "--json", code=1)
    )
    assert result["attempts"][0]["status"] == "timeout"
    assert result["status"] == "failed"
    assert json.loads(factory("metrics"))["verification"]["completed"] == 1
    replayed = json.loads(factory("replay", result["run_id"], code=1))
    assert replayed["matches"] and replayed["replayed"]["status"] == "timeout"


def test_python_patch_mismatch(factory, recorded, monkeypatch):
    current = replay.platform.python_version()
    other = "3.12.3" if current != "3.12.3" else "3.12.15"
    monkeypatch.setattr(replay.platform, "python_version", lambda: other)
    result = factory("replay", recorded.name, code=2)
    assert f"Python expected {current}, detected {other}" in result
    monkeypatch.setattr(replay.platform, "python_version", lambda: "private-value")
    assert "private-value" not in factory("replay", recorded.name, code=2)


def test_resolution_compatibility_fails_closed(monkeypatch):
    receipt = {
        "harness": {
            "sha256": "c22281e97bec7d32cb0926e650a782afc520306e949114f7a6135a5cccee0149"
        },
        "environment": {"packages": {"software-factory": "0.15.1"}},
    }
    assert replay.matching_harness(receipt)
    monkeypatch.setattr(replay.harness, "fingerprint", lambda: "unknown")
    assert not replay.matching_harness(receipt)


def test_replay_pairs_are_explicit_and_directional():
    def record(version):
        return {"packages": {"software-factory": version}}

    assert not replay.compatible(record("0.16.0"), record("0.15.1"))
    assert not replay.compatible(record("0.15.2"), record("0.16.0"))
    assert not replay.compatible(record("0.9.1"), record("0.16.0"))
