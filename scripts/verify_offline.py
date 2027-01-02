"""Exercise the extracted release outside the checkout under OS network isolation."""

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path


def run(*args, fail=False):
    result = subprocess.run(args, text=True, capture_output=True)
    if bool(result.returncode) != fail:
        raise SystemExit(f"{args}: {result.stdout}{result.stderr}")
    return result.stdout


def exercise(dist, old, base, pin=None):
    os.environ["PATH"] = (
        str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"]
    )
    (archive,) = dist.glob("*-offline-*.tar.gz")
    with tarfile.open(archive) as tar:
        tar.extractall(base, filter="data")
    root = base / "software-factory-offline"
    installer = root / "install.sh"
    manifest = json.loads((root / "manifest.json").read_text())
    version = manifest["version"]
    for case in ("clean", "upgrade"):
        home = base / case
        home.mkdir()
        os.chdir(home)
        os.environ.update(
            HOME=str(home),
            UV_TOOL_DIR=str(home / "tools"),
            UV_TOOL_BIN_DIR=str(home / "bin"),
            UV_CACHE_DIR=str(home / "cache"),
            FACTORY_HOME=str(home / "state"),
            FACTORY_OFFLINE="1",
        )
        cli = home / "bin/factory"
        skills = home / ".agents/skills"
        skills.mkdir(parents=True)
        custom = skills / "my-skill"
        custom.write_text("preserve")
        config = home / ".factory/config.toml"
        config.parent.mkdir()
        config.write_text("# preserve\n")
        state = home / "state"
        state.mkdir()
        history = state / "tasks.sqlite3"
        with sqlite3.connect(history) as db:
            db.execute(
                "CREATE TABLE tasks (id TEXT PRIMARY KEY, status TEXT, report TEXT)"
            )
            db.execute("INSERT INTO tasks VALUES ('old','passed','{}')")
        evidence = state / "report.json"
        evidence.write_text('{"status":"passed"}')
        before = {p: p.read_bytes() for p in (custom, config, history, evidence)}
        links = {}
        if case == "upgrade":
            (wheel,) = old.glob("*.whl")
            prior = wheel.name.split("-")[1]
            run(
                "uv",
                "tool",
                "install",
                "--offline",
                "--no-cache",
                "--no-index",
                "--find-links",
                root / "wheels",
                "--python",
                sys.executable,
                wheel,
            )
            assert prior in run(cli, "skills", "install")
            (skills / "factory-run").unlink()
            links = {p: p.readlink() for p in skills.iterdir() if p.is_symlink()}
            assert links
            run(installer, fail=True)
            # A valid-looking but incomplete wheelhouse must restore the old CLI.
            removed = next((root / "wheels").glob("pydantic_core-*.whl"))
            original = {
                p: p.read_bytes()
                for p in (removed, root / "manifest.json", root / "SHA256SUMS")
            }
            removed.unlink()
            run(installer, "--verify", fail=True)
            data = dict(
                manifest,
                packages=[
                    p for p in manifest["packages"] if p["wheel"] != removed.name
                ],
            )
            (root / "manifest.json").write_text(json.dumps(data))
            (root / "SHA256SUMS").write_text(
                "".join(
                    f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(root)}\n"
                    for p in sorted(root.rglob("*"))
                    if p.is_file() and p.name != "SHA256SUMS"
                )
            )
            run(installer, "--upgrade", fail=True)
            assert prior in run(cli, "skills", "list")
            for path, contents in original.items():
                path.write_bytes(contents)
            run(installer, "--upgrade")
        else:
            assert not (home / "cache").exists()
            run(installer)
        run(installer, "--verify")
        run(installer)
        assert f"software-factory v{version}" in run("uv", "tool", "list", "--offline")
        run(cli, "update", "--offline", archive)
        assert version in run(cli, "skills", "list")
        if pin is not None:
            python = home / "tools/software-factory/bin/python"
            probe = "from software_factory.release_pin import default_pin; print(default_pin())"
            assert run(python, "-I", "-c", probe).strip() == pin
        assert set(skills.iterdir()) == {custom, *links}
        assert all(p.readlink() == dest and p.is_dir() for p, dest in links.items())
        run(cli, "skills", "sync")
        for name in manifest["skills"]:
            assert (skills / name).is_symlink()
            assert (skills / name / "SKILL.md").stat().st_size
            assert (skills / name / "agents/openai.yaml").stat().st_size
        root.rename(base / "hidden")
        run(cli, "--help")
        run(cli, "skills", "install")
        (base / "hidden").rename(root)
        run(cli, "skills", "uninstall")
        assert list(skills.iterdir()) == [custom]
        if case == "upgrade":
            run(cli, "update", "--rollback")
            assert prior in run(cli, "skills", "list")
            run(installer, "--upgrade")
            run(installer, "--rollback")
            assert prior in run(cli, "skills", "list")
        assert list(skills.iterdir()) == [custom]
        assert all(p.read_bytes() == contents for p, contents in before.items())
        print(f"{case} verified for {version} on {manifest['platform']}")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="offline test ") as tmp:
        exercise(
            Path(sys.argv[1]).resolve(),
            Path(sys.argv[2]).resolve(),
            Path(tmp),
            *sys.argv[3:],
        )
