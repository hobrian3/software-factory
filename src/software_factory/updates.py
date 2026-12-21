"""Optional release discovery and explicitly requested bundle updates."""

import fcntl
import hashlib
import http.client
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from importlib.metadata import version
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

import typer

from . import distribution as dist

DEFAULT_SOURCE = (
    "https://api.github.com/repos/hobrian3/software-factory/releases/latest"
)
DAY = 24 * 60 * 60


def enabled(name):
    return os.getenv(name, "").lower() in {"1", "true", "yes", "on"}


def offline():
    return enabled("FACTORY_OFFLINE") or enabled("UV_OFFLINE")


def source():
    return os.getenv("FACTORY_UPDATE_SOURCE", DEFAULT_SOURCE)


def https(url):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None:
        raise ValueError("Expected an HTTPS release URL without embedded credentials")
    return url


class SecureRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, https(newurl))


def fetch(url, limit, timeout=5):
    if offline():
        raise ValueError("Offline mode enabled. Use factory update --offline PATH.")
    with urllib.request.build_opener(SecureRedirect).open(
        https(url), timeout=timeout
    ) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Release response exceeds size limit")
    return data


def latest():
    release = json.loads(fetch(source(), 1024 * 1024))
    tag = release["tag_name"]
    if not tag.startswith("v") or release.get("draft") or release.get("prerelease"):
        raise ValueError("Expected a published stable release")
    dist.stable(tag[1:])
    return tag[1:], release["assets"]


def cache_path():
    base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    key = hashlib.sha256(source().encode()).hexdigest()
    return base / "software-factory" / f"updates-{key}.json"


def refresh():
    path = cache_path()
    available, _ = latest()
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w") as temp:
        json.dump({"version": available}, temp)
    Path(temp.name).replace(path)


def notify():
    if not enabled("FACTORY_UPDATE_CHECK") or offline():
        return
    # Reserve the daily attempt before starting a detached metadata-only request.
    # Failures must never affect normal commands, including JSON output.
    try:
        path = cache_path()
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with path.open("a+") as reservation:
            fcntl.flock(reservation, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if not path.stat().st_size or time.time() - path.stat().st_mtime >= DAY:
                if not path.stat().st_size:
                    reservation.write("{}")
                    reservation.flush()
                os.utime(path)
                start = True
            else:
                start = False
        if start:
            subprocess.Popen(
                [sys.executable, "-I", "-m", "software_factory.updates"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        if path.stat().st_size:
            available = json.loads(path.read_text()).get("version")
            if not available:
                return
            if dist.stable(available) > dist.stable(version(dist.NAME)):
                typer.echo(
                    f"Software Factory {available} available. Run factory update.",
                    err=True,
                )
    except Exception:
        return


def unpack(archive, sums, dest, expected=None):
    hashes = [
        line.split()[0]
        for line in sums.splitlines()
        if len(line.split()) == 2 and line.split()[1] == archive.name
    ]
    if hashes != [dist.digest(archive)]:
        raise ValueError("Missing or incorrect archive checksum")
    with tarfile.open(archive, "r:gz") as tar:
        seen = set()
        size = 0
        for item in tar:
            path = Path(item.name)
            size += item.size
            if (
                not path.is_relative_to("software-factory-offline")
                or ".." in path.parts
                or path in seen
                or not (item.isfile() or item.isdir())
                or size > 512 * 1024 * 1024
                or len(seen) > 10000
            ):
                raise ValueError("Invalid offline archive member")
            seen.add(path)
            tar.extract(item, dest, filter="data")
    root = dest / "software-factory-offline"
    data = dist.verify(root)
    if expected and data["version"] != expected:
        raise ValueError("Downloaded archive version does not match release")
    return root


def update(
    check: Annotated[
        bool, typer.Option(help="Check the latest stable version only.")
    ] = False,
    bundle: Annotated[
        Path | None,
        typer.Option("--offline", help="Local archive or extracted directory."),
    ] = None,
    rollback: Annotated[
        bool, typer.Option(help="Restore the previous installation.")
    ] = False,
    yes: Annotated[
        bool,
        typer.Option("--yes", help="Authorize the online download and installation."),
    ] = False,
):
    """Check for updates, install an offline bundle or restore the previous CLI."""
    if sum((check, bundle is not None, rollback)) > 1 or (
        yes and (check or bundle or rollback)
    ):
        raise typer.BadParameter("Choose one update mode")
    try:
        if rollback:
            dist.manage("rollback", from_cli=True)
            dist.receipt("rollback", True)
            return
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            if bundle:
                path = bundle.resolve()
                root = (
                    path
                    if path.is_dir()
                    else unpack(path, path.with_name("SHA256SUMS").read_text(), dest)
                )
            else:
                wanted, assets = latest()
                current = version(dist.NAME)
                if dist.stable(wanted) <= dist.stable(current):
                    typer.echo(f"Already up to date ({current})")
                    return
                typer.echo(f"Update available: {current} -> {wanted}")
                if check:
                    return
                name = f"software-factory-{wanted}-offline-{dist.target()}.tar.gz"
                urls = {a["name"]: a["browser_download_url"] for a in assets}
                if name not in urls or "SHA256SUMS" not in urls:
                    raise ValueError(f"Release lacks {name} or SHA256SUMS")
                if not yes and not typer.confirm(
                    f"Download and install {name} from {urlsplit(https(source())).hostname}?"
                ):
                    return
                sums = fetch(urls["SHA256SUMS"], 65536).decode()
                path = dest / name
                path.write_bytes(fetch(urls[name], 128 * 1024 * 1024, timeout=60))
                root = unpack(path, sums, dest, wanted)
            dist.manage("upgrade", root, from_cli=True)
            dist.receipt("upgrade", True)
    except (
        OSError,
        ValueError,
        KeyError,
        AttributeError,
        TypeError,
        tarfile.TarError,
        http.client.HTTPException,
        EOFError,
        subprocess.CalledProcessError,
    ) as exc:
        dist.receipt(
            "rollback" if rollback else "verify" if check else "upgrade", False
        )
        typer.echo(f"Update failed: {exc}", err=True)
        raise typer.Exit(1) from exc


if __name__ == "__main__":
    refresh()
