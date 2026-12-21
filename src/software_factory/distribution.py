"""Shared offline installer. Also shipped standalone, so use only the standard library."""

import argparse
import fcntl
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
from contextlib import ExitStack, contextmanager
from pathlib import Path

TARGETS = {("Darwin", "arm64"): "macos-arm64", ("Linux", "x86_64"): "linux-amd64"}
NAME = "software-factory"


def stable(version):
    if not re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", version):
        raise ValueError("Expected a stable major.minor.patch version")
    return tuple(map(int, version.split(".")))


def target():
    system = TARGETS.get((platform.system(), platform.machine()))
    if (
        not system
        or sys.implementation.name != "cpython"
        or sys.version_info[:2] != (3, 12)
    ):
        raise ValueError(
            "Requires native CPython 3.12 on Apple Silicon or Linux x86_64"
        )
    if system == "linux-amd64":
        libc, version = platform.libc_ver()
        if libc != "glibc" or tuple(map(int, version.split(".")[:2])) < (2, 17):
            raise ValueError("Linux requires glibc 2.17 or later")
    return system


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def checksums(root):
    files = sorted(root.rglob("*"))
    if any(p.is_symlink() for p in files):
        raise ValueError("Unexpected symlink in offline bundle")
    return "".join(
        f"{digest(p)}  {p.relative_to(root)}\n"
        for p in files
        if p.is_file() and p != root / "SHA256SUMS"
    )


def verify(root):
    if (root / "SHA256SUMS").read_text() != checksums(root):
        raise ValueError("Offline bundle checksum mismatch. Extract a fresh archive.")
    data = json.loads((root / "manifest.json").read_text())
    if (
        data["schema"] != 1
        or data["name"] != NAME
        or data["platform"] != target()
        or data["python"] != "CPython 3.12"
    ):
        raise ValueError("Incompatible offline archive")
    stable(data["version"])
    if not all(re.fullmatch("factory-[a-z-]+", name) for name in data["skills"]):
        raise ValueError("Invalid skill name")
    wheels = {p.name: digest(p) for p in (root / "wheels").iterdir()}
    if (
        wheels != {p["wheel"]: p["sha256"] for p in data["packages"]}
        or len(wheels) != len(data["packages"])
        or f"software_factory-{data['version']}-py3-none-any.whl" not in wheels
    ):
        raise ValueError("Incomplete or unexpected wheel set")
    return data


@contextmanager
def tool_lock(tools, *, exclusive):
    with ExitStack() as stack:
        try:
            # v0.9.1 writers lock this file. Its parent survives tool replacement.
            path = tools / ".software-factory.lock"
            flags = (
                os.O_NOFOLLOW
                | os.O_NONBLOCK
                | (os.O_RDWR if exclusive else os.O_RDONLY)
            )
            try:
                fd = os.open(path, flags)
            except FileNotFoundError:
                # Join a concurrent creator on the same inode before starting work.
                fd = os.open(path, flags | os.O_CREAT, 0o600)
            stack.callback(os.close, fd)
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise OSError
            mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
            fcntl.flock(fd, mode | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError(
                "Factory is busy. Retry when all commands have finished."
            ) from exc
        except OSError as exc:
            raise ValueError(
                "Cannot coordinate Factory commands. Have the installer provision "
                "a readable .software-factory.lock in the uv tools directory before "
                "making it read-only. Updates require write access."
            ) from exc
        yield fd


def uv(*args):
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("UV_")
        or k in {"UV_TOOL_DIR", "UV_TOOL_BIN_DIR", "UV_PYTHON_INSTALL_DIR"}
    }
    return subprocess.check_output(
        [
            "uv",
            "--offline",
            "--no-config",
            "--no-cache",
            "--no-python-downloads",
            *args,
        ],
        env=env,
        text=True,
    ).strip()


def installed(tool):
    if not (tool / "uv-receipt.toml").is_file() or tool.is_symlink():
        raise ValueError("Expected a uv-managed Software Factory installation")
    return subprocess.check_output(
        [
            tool / "bin/python",
            "-IB",
            "-c",
            "from importlib.metadata import version; print(version('software-factory'))",
        ],
        text=True,
    ).strip()


def validate_tool(tool, expected, *, sync):
    python = tool / "bin/python"
    if installed(tool) != expected:
        raise ValueError("Installed version does not match the requested version")
    uv("pip", "check", "--python", python)
    subprocess.run(
        [tool / "bin/factory", "--help"], check=True, stdout=subprocess.DEVNULL
    )
    if sync:
        subprocess.run(
            [python, "-IB", "-c", "from software_factory.skills import sync; sync()"],
            check=True,
        )


def manage(mode, root=None, *, from_cli=False):
    tools = Path(uv("tool", "dir"))
    tool = tools / NAME
    command = Path(uv("tool", "dir", "--bin")) / "factory"
    if from_cli and Path(sys.prefix).resolve() != tool.resolve():
        raise ValueError("Use the offline installer to manage a uv tool installation")
    tools.mkdir(parents=True, exist_ok=True)
    with tool_lock(tools, exclusive=True), ExitStack() as stack:
        # Older CLIs only hold state-local worker and verification locks.
        state = Path(os.getenv("XDG_STATE_HOME", Path.home() / ".local/state")) / NAME
        state = Path(os.getenv("FACTORY_HOME", state))
        for path in (state / "worker.lock", *state.glob("*/verify.lock")):
            if path.is_file():
                lock = stack.enter_context(path.open("rb"))
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as exc:
                    raise ValueError("Active Factory execution. Retry later.") from exc
        change(mode, root, tool, command)


def change(mode, root, tool, command):
    state = tool.parent.with_name(f".{tool.parent.name}-software-factory-offline")
    pending = state / "pending"
    previous = state / "previous"
    skills = Path.home() / ".agents/skills"
    entry = tool / "bin/factory"

    def owned(link, dest):
        return link.is_symlink() and link.readlink() == dest

    def restore():
        plan = json.loads((pending / "plan.json").read_text())
        for name in plan["missing"]:
            link = skills / name
            if owned(link, tool / "skills" / name):
                link.unlink()
        if not plan["old"] or (pending / "tool").exists():
            if tool.exists():
                shutil.rmtree(tool)
            if plan["old"]:
                (pending / "tool").rename(tool)
        if plan["old"] and not command.is_symlink():
            command.symlink_to(entry)
        if not plan["old"] and owned(command, entry):
            command.unlink()
        shutil.rmtree(pending)

    if os.path.lexists(command) and not owned(command, entry):
        raise ValueError(f"Refusing to replace unrelated command: {command}")
    if pending.exists():
        restore()
        print("Recovered interrupted installation.")
        if mode == "rollback":
            return
    current = installed(tool) if tool.exists() else None
    print(f"Installed: {current or 'none'}")
    if current and not owned(command, entry):
        raise ValueError("Expected the existing uv executable link")
    if mode == "rollback":
        if not (previous / "plan.json").exists():
            raise ValueError("No previous installation available")
        plan = json.loads((previous / "plan.json").read_text())
        if (
            not current
            or not plan["old"]
            or plan["mode"] != "upgrade"
            or plan["new"] != current
        ):
            raise ValueError("No previous upgrade to roll back")
        wanted = plan["old"]
    else:
        data = verify(root)
        wanted = data["version"]
        print(f"Verified archive: {wanted} ({data['platform']})")
        if mode == "verify" or current == wanted:
            if current:
                validate_tool(tool, current, sync=mode != "verify")
            return
        if current and mode != "upgrade":
            raise ValueError("Use --upgrade to replace the existing version")
        if current and stable(current) > stable(wanted):
            raise ValueError("Use --rollback instead of installing an older archive")
    python = sys._base_executable
    if current and mode == "upgrade":
        # Replays compare the exact Python patch version, not just the wheel ABI.
        python = (
            subprocess.check_output(
                [
                    tool / "bin/python",
                    "-IB",
                    "-c",
                    "import sys; print(sys._base_executable if sys.version_info[:2] == (3, 12) "
                    "and sys.implementation.name == 'cpython' else '')",
                ],
                text=True,
            ).strip()
            or python
        )
    state.mkdir(mode=0o700, exist_ok=True)
    # Publish the recovery plan before changing the live environment. Renaming it
    # to previous is the commit point, including after an interrupted rollback.
    draft = state / "draft"
    draft.mkdir(exist_ok=True)
    names = plan["skills"] if mode == "rollback" else data["skills"]
    missing = [n for n in names if not os.path.lexists(skills / n)]
    (draft / "plan.json").write_text(
        json.dumps(
            dict(old=current, new=wanted, mode=mode, missing=missing, skills=names)
        )
    )
    draft.rename(pending)
    try:
        if current:
            tool.rename(pending / "tool")
            command.unlink()
        if mode == "rollback":
            shutil.copytree(previous / "tool", tool, symlinks=True)
            command.symlink_to(entry)
        else:
            uv(
                "tool",
                "install",
                "--no-index",
                "--no-build",
                "--find-links",
                root / "wheels",
                "--python",
                python,
                f"{NAME}=={wanted}",
            )
        validate_tool(tool, wanted, sync=True)
        if previous.exists():
            shutil.rmtree(previous)
        pending.rename(previous)
    except BaseException:
        if pending.exists():
            restore()
        raise
    print(f"Installed {wanted}: {command}")


def receipt(mode, success):
    """Standalone installers cannot migrate a previous installation's database."""
    from datetime import UTC, datetime
    from uuid import uuid4

    try:
        default = Path(os.getenv("XDG_STATE_HOME", Path.home() / ".local/state")) / NAME
        folder = Path(os.getenv("FACTORY_HOME", default)) / "installations"
        if not folder.is_absolute() or folder.is_symlink():
            return
        folder.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        folder.mkdir(mode=0o700, exist_ok=True)
        entry = folder / (uuid4().hex + ".json")
        temp = entry.with_suffix(".tmp")
        temp.write_text(
            json.dumps(
                dict(at=datetime.now(UTC).isoformat(), mode=mode, success=success)
            )
        )
        temp.replace(entry)
    except OSError:
        print("Installation observation unavailable", file=sys.stderr)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    for action in ("upgrade", "rollback", "verify"):
        group.add_argument(
            "--" + action, dest="mode", action="store_const", const=action
        )
    mode = parser.parse_args().mode or "install"
    try:
        manage(mode, Path(__file__).resolve().parent)
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        subprocess.CalledProcessError,
    ) as error:
        receipt(mode, False)
        sys.exit(str(error))
    receipt(mode, True)
