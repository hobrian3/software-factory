import fcntl
import io
import json
import os
import subprocess
import sys
import tarfile

import pytest
from typer.testing import CliRunner

from software_factory import distribution as dist
from software_factory import updates
from software_factory.cli import app


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for key in (
        "FACTORY_UPDATE_CHECK",
        "FACTORY_OFFLINE",
        "UV_OFFLINE",
        "FACTORY_UPDATE_SOURCE",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    monkeypatch.setattr(updates, "version", lambda _: "1.9.0")
    monkeypatch.setattr(
        updates.urllib.request, "build_opener", lambda *a: pytest.fail("Network access")
    )


def test_discovery_needs_opt_in_is_daily_and_respects_offline(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(
        updates.subprocess, "Popen", lambda *args, **kwargs: calls.append(args)
    )
    updates.notify()
    assert not calls
    monkeypatch.setenv("FACTORY_UPDATE_CHECK", "1")
    updates.notify()
    updates.notify()
    assert len(calls) == 1
    monkeypatch.setattr(updates, "latest", lambda: ("1.10.0", []))
    updates.refresh()
    updates.notify()
    assert "1.10.0" in capsys.readouterr().err
    os.utime(updates.cache_path(), (1, 1))
    updates.notify()
    assert len(calls) == 2
    monkeypatch.setenv(
        "FACTORY_UPDATE_SOURCE", "https://internal.example/releases/latest"
    )
    monkeypatch.setenv("FACTORY_OFFLINE", "1")
    updates.notify()
    assert len(calls) == 2 and not updates.cache_path().exists()


def test_background_failure_is_nonfatal(monkeypatch):
    monkeypatch.setenv("FACTORY_UPDATE_CHECK", "true")

    def fail(*args, **kwargs):
        raise OSError("unavailable")

    monkeypatch.setattr(updates.subprocess, "Popen", fail)
    result = CliRunner().invoke(app, ["skills", "list"])
    assert result.exit_code == 0 and "factory-run" in result.output


@pytest.mark.parametrize("variable", ["UV_OFFLINE", "FACTORY_OFFLINE"])
def test_disconnected_check(variable, monkeypatch):
    monkeypatch.setenv(variable, "true")
    result = CliRunner().invoke(app, ["update", "--check"])
    assert result.exit_code == 1 and "Offline mode" in result.output


@pytest.mark.parametrize("tag", ["v1.10.0rc1", "v1.2", "nightly", "v01.2.3"])
def test_stable_only(tag, monkeypatch):
    monkeypatch.setattr(updates, "fetch", lambda *args: json.dumps({"tag_name": tag}))
    with pytest.raises(ValueError):
        updates.latest()


def test_update_checks_metadata_then_requires_approval(monkeypatch):
    url = "https://internal.example/latest"
    monkeypatch.setenv("FACTORY_UPDATE_SOURCE", url)
    monkeypatch.setattr(dist, "target", lambda: "macos-arm64")
    names = ["SHA256SUMS", "software-factory-1.10.0-offline-macos-arm64.tar.gz"]
    calls = []

    def fetch(address, *args, **kwargs):
        calls.append(address)
        if address == url:
            return json.dumps(
                {
                    "tag_name": "v1.10.0",
                    "assets": [
                        {"name": n, "browser_download_url": url + "/" + n}
                        for n in names
                    ],
                }
            )
        return b"bad hash"

    monkeypatch.setattr(updates, "fetch", fetch)
    runner = CliRunner()
    assert runner.invoke(app, ["update", "--check"]).exit_code == 0
    assert runner.invoke(app, ["update"], input="n\n").exit_code == 0
    assert calls == [url, url]
    result = runner.invoke(app, ["update"], input="y\n")
    assert result.exit_code == 1 and "checksum" in result.output
    assert calls[2:] == [url, *(url + "/" + n for n in names)]


@pytest.mark.parametrize(
    "url", ["http://example.org", "file:///tmp/latest", "https://user@example.org"]
)
def test_source_transport(url):
    with pytest.raises(ValueError):
        updates.https(url)


@pytest.mark.parametrize(
    "name", ["../escape", "software-factory-offline/../escape", "link"]
)
def test_unsafe_archive(tmp_path, name):
    archive = tmp_path / "bundle.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        item = tarfile.TarInfo(
            "software-factory-offline/link" if name == "link" else name
        )
        if name == "link":
            item.type = tarfile.SYMTYPE
            item.linkname = "../escape"
        tar.addfile(item, io.BytesIO())
    with pytest.raises(ValueError, match="Invalid offline"):
        updates.unpack(archive, f"{dist.digest(archive)}  {archive.name}", tmp_path)
    assert not (tmp_path / "escape").exists()


def test_lock_rejects_concurrent_update(tmp_path):
    with dist.tool_lock(tmp_path, exclusive=False):
        with dist.tool_lock(tmp_path, exclusive=False):
            with (
                pytest.raises(ValueError, match="busy"),
                dist.tool_lock(tmp_path, exclusive=True),
            ):
                pytest.fail("update should not acquire exclusive access")


def test_interrupted_upgrade_restores_previous_tool(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    tool = tmp_path / "tools" / dist.NAME
    backup = tmp_path / ".tools-software-factory-offline/pending"
    (backup / "tool/bin").mkdir(parents=True)
    (backup / "tool/bin/factory").write_text("original")
    (backup / "plan.json").write_text(json.dumps({"old": "1.0.0", "missing": []}))
    tool.mkdir(parents=True)
    (tool / "partial").touch()
    monkeypatch.setattr(dist, "installed", lambda t: "1.0.0")
    dist.change("rollback", None, tool, tmp_path / "factory")
    assert (tmp_path / "factory").read_text() == "original"
    assert not backup.exists() and not (tool / "partial").exists()


@pytest.mark.parametrize("value", ["arch", "python"])
def test_unsupported_platform(monkeypatch, value):
    if value == "arch":
        monkeypatch.setattr(dist.platform, "machine", lambda: "unsupported")
    else:
        monkeypatch.setattr(dist.sys, "version_info", (3, 11))
    with pytest.raises(ValueError, match="CPython 3.12"):
        dist.target()


def test_online_and_local_updates_use_same_checked_bundle(tmp_path, monkeypatch):
    monkeypatch.setattr(dist, "target", lambda: "linux-amd64")
    root = tmp_path / "software-factory-offline"
    wheels = root / "wheels"
    wheels.mkdir(parents=True)
    wheel = wheels / "software_factory-1.10.0-py3-none-any.whl"
    wheel.write_bytes(b"test fixture")
    manifest = dict(
        schema=1,
        name=dist.NAME,
        platform=dist.target(),
        version="1.10.0",
        python="CPython 3.12",
        skills=["factory-review"],
        packages=[dict(wheel=wheel.name, sha256=dist.digest(wheel))],
    )
    (root / "manifest.json").write_text(json.dumps(manifest))
    (root / "SHA256SUMS").write_text(dist.checksums(root))
    archive = tmp_path / "software-factory-1.10.0-offline-linux-amd64.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(root, arcname=root.name)
    sums = tmp_path / "SHA256SUMS"
    sums.write_text(f"{dist.digest(archive)}  {archive.name}\n")
    url = updates.DEFAULT_SOURCE
    assets = {url + "/" + p.name: p.read_bytes() for p in [sums, archive]}
    assets[url] = json.dumps(
        dict(
            tag_name="v1.10.0",
            assets=[
                dict(name=address.split("/")[-1], browser_download_url=address)
                for address in assets
            ],
        )
    ).encode()
    monkeypatch.setattr(updates, "fetch", lambda address, *a, **kw: assets[address])
    installed = []

    def manage(mode, root, from_cli):
        assert mode == "upgrade" and from_cli
        installed.append(dist.verify(root))

    monkeypatch.setattr(dist, "manage", manage)
    runner = CliRunner()
    assert runner.invoke(app, ["update", "--yes"]).exit_code == 0
    monkeypatch.setenv("FACTORY_OFFLINE", "1")
    monkeypatch.setattr(
        updates,
        "fetch",
        lambda *a, **kw: pytest.fail("Disconnected update attempted network"),
    )
    for path in [archive, root]:
        assert runner.invoke(app, ["update", "--offline", str(path)]).exit_code == 0
    assert installed == [manifest] * 3
    wheel.write_bytes(b"corrupt")
    assert runner.invoke(app, ["update", "--offline", str(root)]).exit_code == 1
    assert len(installed) == 3
    receipts = [
        json.loads(path.read_text())
        for path in (tmp_path / "state/installations").glob("*.json")
    ]
    assert sorted((r["mode"], r["success"]) for r in receipts) == [
        ("upgrade", False),
        ("upgrade", True),
        ("upgrade", True),
        ("upgrade", True),
    ]


def test_update_receipts_stay_private(tmp_path):
    parent = tmp_path / "operator"
    parent.mkdir()
    marker = parent / "tasks.sqlite3"
    marker.write_bytes(b"existing state")
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            __file__ + "::test_online_and_local_updates_use_same_checked_bundle",
        ],
        env={**os.environ, "FACTORY_HOME": str(parent), "XDG_STATE_HOME": str(parent)},
        check=True,
        timeout=60,
    )
    assert list(parent.iterdir()) == [marker]
    assert marker.read_bytes() == b"existing state"


def test_busy_legacy_worker_is_never_replaced(tmp_path, monkeypatch):
    import fcntl

    monkeypatch.setenv("FACTORY_HOME", str(tmp_path))
    monkeypatch.setattr(dist, "uv", lambda *_: str(tmp_path))
    with (tmp_path / "worker.lock").open("w") as worker:
        fcntl.flock(worker, fcntl.LOCK_EX)
        with pytest.raises(ValueError, match="Active Factory"):
            dist.manage("upgrade", tmp_path)


def test_help_needs_no_coordination(tmp_path, monkeypatch, factory):
    (tmp_path / "uv-receipt.toml").touch()
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    monkeypatch.setattr(dist, "tool_lock", lambda *_a, **_k: pytest.fail("lock"))
    monkeypatch.setattr(updates, "notify", lambda: pytest.fail("update"))
    for args in ((), ("prepare",), ("doctor",), ("verify",)):
        assert "Usage" in factory(*args, "--help")
    assert not (tmp_path / "state").exists()


def test_command_excludes_writer_and_releases_on_interrupt(tmp_path, monkeypatch):
    tools = tmp_path / "tools"
    prefix = tools / dist.NAME
    prefix.mkdir(parents=True)
    (prefix / "uv-receipt.toml").touch()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("FACTORY_HOME", str(tmp_path / "reader"))
    monkeypatch.setattr(sys, "prefix", str(prefix))

    def interrupt():
        monkeypatch.setenv("FACTORY_HOME", str(tmp_path / "writer"))
        with (
            pytest.raises(ValueError, match="busy"),
            dist.tool_lock(tools, exclusive=True),
        ):
            pytest.fail("writer acquired lock")
        raise KeyboardInterrupt

    legacy = tools / ".software-factory.lock"
    assert not legacy.exists()
    monkeypatch.setattr(updates, "notify", interrupt)
    assert CliRunner().invoke(app, ["verify"]).exit_code == 130
    assert legacy.is_file()
    with dist.tool_lock(tools, exclusive=True):
        pass
    with legacy.open("rb") as old:
        fcntl.flock(old, fcntl.LOCK_EX)
        with (
            pytest.raises(ValueError, match="busy"),
            dist.tool_lock(tools, exclusive=False),
        ):
            pytest.fail("ignored legacy writer")
    legacy.unlink()
    legacy.mkdir()
    result = CliRunner().invoke(app, ["verify"])
    assert result.exit_code == 2 and "Cannot coordinate" in result.output


@pytest.mark.parametrize("writer", ["current", "legacy"])
@pytest.mark.parametrize("provisioned", [False, True])
def test_installation_lock_across_processes(tmp_path, writer, provisioned):
    tools = tmp_path / "tools"
    tools.mkdir()
    if provisioned:
        (tools / ".software-factory.lock").touch()
    # The old standalone installer only opens the installation file in append mode.
    script = """
import fcntl, sys
from pathlib import Path
from software_factory.distribution import tool_lock
tools = Path(sys.argv[1])
try:
    if sys.argv[2] == "legacy":
        with (tools / ".software-factory.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    else:
        with tool_lock(tools, exclusive=True):
            pass
except BlockingIOError:
    print("busy")
except ValueError as exc:
    if "busy" not in str(exc):
        raise
    print("busy")
else:
    print("entered")
"""

    def run():
        return subprocess.check_output(
            [sys.executable, "-c", script, tools, writer],
            env={
                **os.environ,
                "HOME": str(tmp_path / "other"),
                "FACTORY_HOME": str(tmp_path / "state"),
                "XDG_STATE_HOME": str(tmp_path / "xdg"),
            },
            text=True,
            timeout=10,
        ).strip()

    with dist.tool_lock(tools, exclusive=False):
        assert run() == "busy"
    assert run() == "entered"
