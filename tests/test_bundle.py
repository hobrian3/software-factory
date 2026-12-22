import json
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from software_factory import verification
from software_factory.agents import Codex, ScriptedAgent
from software_factory.execution import runner
from software_factory.replay import bundle
from software_factory.workspace import git


def submit(factory, repo, example, *args):
    return factory(
        "run", "--demo", "--repo", repo, "--task", example / "task.toml", *args
    ).split()[1]


@pytest.fixture
def verifier_stubs(monkeypatch):
    monkeypatch.setattr(runner, "image_id", lambda _: "sha256:" + "a" * 64)
    monkeypatch.setattr(
        verification,
        "verify",
        lambda *_: dict(status="failed", exit_code=1, checks={"failed": 1}, output=""),
    )
    monkeypatch.setattr(
        verification,
        "verify_candidate",
        lambda *_: dict(status="passed", exit_code=0, checks={"passed": 1}, output=""),
    )
    monkeypatch.setattr(bundle, "available", lambda _: False)


@pytest.fixture
def run_id(factory, repo, example, verifier_stubs):
    return submit(factory, repo, example)


@pytest.fixture
def archive(factory, run_id, tmp_path):
    path = tmp_path / "bundle.tar"
    factory("bundle", "create", run_id, "--output", path, "--portable")
    return path


def test_lightweight(factory, run_id, tmp_path, repo):
    path = tmp_path / "light.tar"
    factory("bundle", "create", run_id, "--output", path)
    result = json.loads(factory("bundle", "verify", path, code=1))
    assert len(result["missing"]) == 2
    assert (
        len(
            json.loads(factory("bundle", "verify", path, "--repo", repo, code=1))[
                "missing"
            ]
        )
        == 1
    )
    assert "--repo" in factory("replay", "--bundle", path, code=2)
    assert "--portable" in factory(
        "bundle", "create", run_id, "--include-image", code=2
    )


def test_inspection(factory, archive, repo, run_id, tmp_path):
    before = archive.read_bytes()
    meta = json.loads(factory("bundle", "inspect", archive))["manifest"]
    assert meta["base_commit"] == git(repo, "rev-parse", "HEAD").decode().strip()
    assert (
        meta["object_format"]
        == git(repo, "rev-parse", "--show-object-format").decode().strip()
    )
    assert meta["mode"] == "portable" and "repo" not in meta
    assert not archive.stat().st_mode & 0o222
    assert str(tmp_path).encode() not in before
    assert "File exists" in factory(
        "bundle", "create", run_id, "--output", archive, code=2
    )
    assert "checksum mismatch" in factory(
        "bundle", "verify", archive, "--sha256", "0" * 64, code=2
    )
    assert archive.read_bytes() == before


@pytest.mark.parametrize(
    "name",
    [
        "bundle.json",
        "acceptance.py",
        "change.patch",
        "source/processor.py",
        "verification.toml",
    ],
)
def test_corrupt(factory, archive, name, tmp_path):
    bad = tmp_path / "bad.tar"
    with tarfile.open(archive) as f:
        offset = f.getmember(name).offset_data
    data = bytearray(archive.read_bytes())
    data[offset] ^= 1
    bad.write_bytes(data)
    assert "integrity mismatch" in factory("replay", "--bundle", bad, code=2)


@pytest.mark.parametrize(
    "path",
    [
        "../x",
        "/absolute",
        "foo//bar",
        "source/.git/config",
        "source/.env.local",
        "source/.venv/python",
        "source/id_rsa",
        "source/x.pem",
    ],
)
def test_unsafe(path):
    with pytest.raises(ValueError):
        bundle.safe_name(path)


@pytest.mark.parametrize(
    "kind",
    [
        tarfile.SYMTYPE,
        tarfile.LNKTYPE,
        tarfile.DIRTYPE,
        tarfile.XHDTYPE,
        tarfile.FIFOTYPE,
        tarfile.REGTYPE,
    ],
)
def test_unsafe_headers(factory, tmp_path, kind):
    header = tarfile.TarInfo("bundle.json")
    header.type = kind
    if kind == tarfile.REGTYPE:
        header.size = 3 * bundle.MIB
    bad = tmp_path / "bad.tar"
    bad.write_bytes(header.tobuf())
    assert "Invalid archive member" in factory("bundle", "inspect", bad, code=2)


def test_sensitive_snapshot(factory, repo, example, tmp_path, monkeypatch):
    (repo / ".env").write_text("SECRET=value")
    git(repo, "add", "-f", ".env")
    git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        "sensitive",
    )
    monkeypatch.setattr(runner, "image_id", lambda _: "sha256:" + "b" * 64)
    monkeypatch.setattr(
        verification, "verify", lambda *_: dict(status="failed", exit_code=1, output="")
    )
    monkeypatch.setattr(
        verification,
        "verify_candidate",
        lambda *_: dict(status="passed", exit_code=0, output=""),
    )
    key = submit(factory, repo, example)
    path = tmp_path / "blocked.tar"
    assert "sensitive" in factory(
        "bundle", "create", key, "--portable", "--output", path, code=2
    )
    assert not path.exists()
    with pytest.raises(ValueError):
        bundle.scan(b"-----BEGIN OPENSSH PRIVATE KEY-----")


@pytest.mark.docker
def test_portable_isolated(factory, repo, example, tmp_path, monkeypatch):
    marker = tmp_path / "host-only"
    marker.touch()
    suite = tmp_path / "acceptance.py"
    suite.write_text(f"""from pathlib import Path
def test_case(execute):
    marker=Path({str(marker)!r})
    if marker.exists():
        marker.unlink()
    assert execute([None]) == []
""")
    profile = tmp_path / "verification.toml"
    profile.write_text("""image="python:3.12-slim"
command=["python","processor.py"]
tests="acceptance.py"
[[checks]]
name="project"
command=["python","-c","import processor"]
""")
    key = submit(factory, repo, example, "--verification", profile)
    marker.touch()
    (repo / ".env").write_text("private")
    (repo / "processor.py").write_text("dirty")
    path = tmp_path / "portable.tar"
    digest = json.loads(
        factory(
            "bundle", "create", key, "--portable", "--output", path, "--include-image"
        )
    )["sha256"]
    assert json.loads(factory("bundle", "verify", path))["image_included"]
    before = bundle.sha(path)
    assert before == digest
    repo.rename(tmp_path / "unavailable")
    (tmp_path / "state").rename(tmp_path / "old-state")
    for agent in (Codex, ScriptedAgent):
        monkeypatch.setattr(agent, "propose", lambda *_: pytest.fail())
    with monkeypatch.context() as m:
        m.setattr(bundle, "available", lambda _: False)
        assert "trusted source" in factory("replay", "--bundle", path, code=2)
    result = json.loads(factory("replay", "--bundle", path, "--sha256", digest))
    assert (
        result["matches"] and result["replayed"]["project_checks"][0]["exit_code"] == 0
    )
    assert bundle.sha(path) == before and marker.exists()
    assert not (tmp_path / "state/tasks.sqlite3").exists()
    metrics = json.loads(factory("metrics"))
    assert metrics["replay"]["matches"] == 1 and metrics["replay"]["unavailable"] == 1
    assert metrics["live"]["success_rate"] is None
    for command in ("analyze", "metrics"):
        summary = json.loads(factory("improvements", "--json", command))
        assert summary["observations"] == 2
    assert (tmp_path / "unavailable/processor.py").read_text() == "dirty"


@pytest.mark.docker
def test_replay_permissions(factory, repo, example, tmp_path):
    (repo / "nested").mkdir()
    (repo / "nested/input").write_text("ok")
    git(repo, "add", "nested/input")
    git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        "nested input",
    )
    profile = tmp_path / "verification.toml"
    profile.write_text("""image="python:3.12-slim"
command=["python","processor.py"]
tests="acceptance.py"
[[checks]]
name="nested"
command=["cat","nested/input"]
""")
    suite = tmp_path / "acceptance.py"
    suite.write_text("def test_case(execute): assert execute([None]) == []\n")
    suite.chmod(0o600)
    key = submit(factory, repo, example, "--verification", profile)
    path = tmp_path / "portable.tar"
    factory("bundle", "create", key, "--portable", "--output", path)
    digest = bundle.sha(path)
    for mask in (0o022, 0o077):
        for args in ([key], ["--bundle", path]):
            result = subprocess.run(
                [str(Path(sys.executable).with_name("factory")), "replay", *args],
                umask=mask,
                capture_output=True,
                text=True,
                timeout=90,
            )
            assert result.returncode == 0, (mask, args, result.stderr)
            assert json.loads(result.stdout)["matches"]
    assert bundle.sha(path) == digest
    assert suite.stat().st_mode & 0o777 == 0o600
    assert (tmp_path / "state" / key).stat().st_mode & 0o077 == 0


def test_bundle_rejects_broker_drift(factory, archive, monkeypatch):
    changed = {**bundle.controller(), "broker_sha256": "0" * 64}
    monkeypatch.setattr(bundle, "controller", lambda: changed)
    assert "matching verifier environment" in factory(
        "bundle", "verify", archive, code=1
    )
    assert "Environment mismatch" in factory("replay", "--bundle", archive, code=2)


@pytest.mark.usefixtures("verifier_stubs")
def test_mode_text_in_patch(factory, repo, example, tmp_path):
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    proposal = json.loads((example / "fixtures/1.json").read_text())
    proposal["files"][0]["content"] += "\n# new file mode 120000 or mode 160000\n"
    (fixtures / "1.json").write_text(json.dumps(proposal))
    key = submit(factory, repo, example, "--fixtures", fixtures)
    path = tmp_path / "mode.tar"
    factory("bundle", "create", key, "--portable", "--output", path)
    assert (
        json.loads(factory("bundle", "verify", path, code=1))["integrity"] == "verified"
    )
