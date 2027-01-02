"""Exercise the release-only workflow pin without a live tag or network."""

import json
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from software_factory import release_pin

ROOT = Path(__file__).resolve().parents[1]
SHA = "a" * 40


@pytest.fixture
def release(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import release

    return release


def test_default_pin_requires_packaged_metadata(tmp_path, monkeypatch):
    monkeypatch.setattr(release_pin, "__file__", str(tmp_path / "release_pin.py"))
    monkeypatch.setattr(release_pin, "version", lambda name: "1.2.3")
    monkeypatch.setenv("GITHUB_SHA", SHA)
    path = tmp_path / "release-pin.txt"
    for data in (
        None,
        b"\xff",
        f"v1.2.4 {SHA}\n".encode(),
        f"v1.2.3 {SHA.upper()}\n".encode(),
        f"v1.2.3 {'0' * 40}\n".encode(),
        f"v1.2.3 {SHA[:7]}\n".encode(),
        f"v1.2.3 {SHA}\nextra\n".encode(),
    ):
        if data is not None:
            path.write_bytes(data)
        with pytest.raises(ValueError, match="--factorylight-sha"):
            release_pin.default_pin()
    path.write_bytes(f"v1.2.3 {SHA}\n".encode())
    assert release_pin.default_pin() == SHA


def test_tagged_pin_checks_push_and_checkout(release, monkeypatch):
    monkeypatch.setenv("GITHUB_SHA", SHA)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    monkeypatch.setenv("GITHUB_REPOSITORY", "hobrian3/factorylight")
    monkeypatch.setenv("GITHUB_REF", "refs/tags/v1.2.3")
    refs = {"HEAD": SHA, "refs/tags/v1.2.3^{commit}": SHA}
    dirty = b""

    def git(args, **kwargs):
        return dirty if args[1] == "status" else refs[args[2]]

    monkeypatch.setattr(subprocess, "check_output", git)
    assert release.tagged_pin("v1.2.3") == SHA
    with pytest.raises(SystemExit, match="tag push"):
        release.tagged_pin("v1.2.4")
    dirty = b" M src/software_factory/release_pin.py"
    with pytest.raises(SystemExit, match="clean"):
        release.tagged_pin("v1.2.3")
    dirty = b""
    for ref in refs:
        refs[ref] = "b" * 40
        with pytest.raises(SystemExit, match="GITHUB_SHA"):
            release.tagged_pin("v1.2.3")
        refs[ref] = SHA
    monkeypatch.setenv("GITHUB_REPOSITORY", "other/factorylight")
    with pytest.raises(SystemExit, match="tag push"):
        release.tagged_pin("v1.2.3")


@pytest.mark.skipif(not shutil.which("uv"), reason="release builds require uv")
def test_reproducible_tagged_distributions(release, tmp_path, monkeypatch):
    monkeypatch.chdir(ROOT)
    version = tomllib.loads(Path("pyproject.toml").read_text())["project"]["version"]
    first, second = tmp_path / "first", tmp_path / "second"
    for dist in (first, second):
        release.build_release(dist, version, SHA)
        release.check_dist(dist, version, pin=SHA)
    assert (first / "SHA256SUMS").read_bytes() == (second / "SHA256SUMS").read_bytes()
    with pytest.raises(SystemExit, match="pin mismatch"):
        release.check_dist(first, version, pin="b" * 40)
    with pytest.raises(SystemExit, match="Unexpected or missing"):
        release.check_dist(first, version)
    assert not Path("src", release.PIN_FILE).exists()
    # uv build creates the wheel from the sdist. Probe the installed copy alone.
    target = tmp_path / "installed"
    subprocess.run(
        [
            "uv",
            "pip",
            "install",
            "--offline",
            "--no-deps",
            "--target",
            target,
            next(first.glob("*.whl")),
        ],
        check=True,
    )
    repo = tmp_path / "offline"
    subprocess.run(["git", "init", "-q", repo], check=True)
    monkeypatch.chdir(repo)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            "base",
            "--allow-empty",
        ],
        check=True,
    )
    subprocess.run(
        ["git", "config", "credential.helper", "!touch attempted; exit 1"], check=True
    )
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "git").symlink_to(shutil.which("git"))
    probe = (
        f"import sys; sys.path.insert(0, {str(target)!r}); "
        "from software_factory.cli import app; app()"
    )

    def onboard(*args, code=0):
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-c",
                probe,
                "onboard",
                "--repo",
                ".",
                "--github-ci",
                "--automerge",
                *args,
            ],
            env={"HOME": str(repo), "PATH": str(tools), "GIT_CONFIG_NOSYSTEM": "1"},
            text=True,
            capture_output=True,
        )
        assert result.returncode == code, result.stderr
        assert not Path("attempted").exists()
        data = json.loads(result.stdout)
        assert data["factorylight_sha"] == SHA
        return set(data["files"].values())

    assert onboard() == {"missing"} and not Path(".factory/merge.toml").exists()
    assert onboard("--write") == {"created"}
    assert onboard("--write") == {"matches"}
    caller = Path(".github/workflows/factorylight-pr.yml")
    caller.write_text("name: custom\n")
    assert "conflict" in onboard("--check", code=2)
    assert caller.read_text() == "name: custom\n"
