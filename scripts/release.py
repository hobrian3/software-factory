"""Validate a proposed release tag and optionally audit the built distributions."""

import argparse
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import tomllib
import zipfile
from email.parser import BytesParser
from pathlib import Path

from packaging.markers import Marker
from packaging.tags import sys_tags
from packaging.utils import canonicalize_name, parse_wheel_filename

from software_factory.distribution import digest, target
from software_factory.replay.bundle import scan
from software_factory.skills import NAMES
from software_factory.updates import unpack


def validate(tag):
    project = tomllib.loads(Path("pyproject.toml").read_text())["project"]
    version = project["version"]
    if tag != f"v{version}" or not re.fullmatch(
        r"v(0|[1-9]\d*)(\.(0|[1-9]\d*)){2}", tag
    ):
        raise SystemExit(f"Expected a stable tag matching project.version ({version})")
    notes = Path(f".github/releases/{tag}.md").read_text()
    title = notes.splitlines()[0].removeprefix("# ")
    if (
        not title.startswith(f"{tag} — ")
        or f"## {title}" not in Path("CHANGELOG.md").read_text().splitlines()
    ):
        raise SystemExit(
            "Release notes and changelog must name the same tag and milestone"
        )
    return version


PIN_FILE = "software_factory/release-pin.txt"


def tagged_pin(tag):
    """Only the reviewed repository's tag push can stamp release artifacts."""
    sha = os.environ.get("GITHUB_SHA", "")
    if (
        os.environ.get("GITHUB_REPOSITORY") != "hobrian3/factorylight"
        or os.environ.get("GITHUB_EVENT_NAME") != "push"
        or os.environ.get("GITHUB_REF") != f"refs/tags/{tag}"
        or not re.fullmatch("[0-9a-f]{40}", sha)
        or sha == "0" * 40
    ):
        raise SystemExit("Expected a FactoryLight tag push with a full commit SHA")
    for ref in ("HEAD", f"refs/tags/{tag}^{{commit}}"):
        if subprocess.check_output(["git", "rev-parse", ref], text=True).strip() != sha:
            raise SystemExit("Release tag and checkout must match GITHUB_SHA")
    if subprocess.check_output(
        [
            "git",
            "status",
            "--porcelain",
            "--",
            "src",
            ".agents",
            "pyproject.toml",
            "LICENSE",
        ]
    ):
        raise SystemExit("Expected a clean release checkout")
    return sha


def build_release(directory, version, sha):
    """Stage the pin outside the checkout so subsequent local builds stay unpinned."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name in ("pyproject.toml", "LICENSE"):
            shutil.copy(name, root)
        for name in ("src/software_factory", ".agents/skills"):
            shutil.copytree(
                name, root / name, ignore=shutil.ignore_patterns("__pycache__")
            )
        with (root / "src" / PIN_FILE).open("xb") as pin:
            pin.write(f"v{version} {sha}\n".encode())
        subprocess.run(
            ["uv", "build", "--offline", "--out-dir", directory.resolve(), root],
            check=True,
        )


def audit(files, expected, metadata, version):
    if set(files) != expected:
        raise SystemExit(
            f"Unexpected or missing package entries: {sorted(set(files) ^ expected)}"
        )
    info = BytesParser().parsebytes(files[metadata])
    if info["Name"] != "software-factory" or info["Version"] != version:
        raise SystemExit(f"Incorrect metadata in {metadata}")
    for name, data in files.items():
        try:
            scan(data)
        except ValueError as exc:
            raise SystemExit(f"Potential secret in {name}") from exc


def audit_offline(archive, wheel, version):
    """Audit the archive on its native runner, before running any bundled script."""
    with tempfile.TemporaryDirectory() as tmp:
        root = unpack(
            archive, (archive.parent / "SHA256SUMS").read_text(), Path(tmp), version
        )
        manifest = json.loads((root / "manifest.json").read_text())
        if manifest["skills"] != list(NAMES) or manifest["lock_sha256"] != digest(
            Path("uv.lock")
        ):
            raise SystemExit("Incorrect skill inventory or lockfile digest")
        expected = {"manifest.json", "SHA256SUMS"}
        for name, source in {
            "installer.py": Path("src/software_factory/distribution.py"),
            "README.md": Path("scripts/offline/README.md"),
            "install.sh": Path("scripts/offline/install.sh"),
        }.items():
            scan(source.read_bytes())
            if digest(root / name) != digest(source):
                raise SystemExit(f"Unexpected offline file: {name}")
            expected.add(name)
        locked = tomllib.loads(
            subprocess.check_output(
                [
                    "uv",
                    "export",
                    "--locked",
                    "--offline",
                    "--no-dev",
                    "--no-emit-project",
                    "--format",
                    "pylock.toml",
                ],
                text=True,
            )
        )
        allowed = {wheel.name: digest(wheel)}
        names = {"software-factory"}
        for package in locked["packages"]:
            if "marker" in package and not Marker(package["marker"]).evaluate():
                continue
            names.add(package["name"])
            for file in package["wheels"]:
                allowed[file["url"].rsplit("/", 1)[-1]] = file["hashes"]["sha256"]
        for package in manifest["packages"]:
            path = root / "wheels" / package["wheel"]
            name, ver, _, tags = parse_wheel_filename(path.name)
            if (
                name not in names
                or package["version"] != str(ver)
                or canonicalize_name(package["name"]) != name
                or not tags.intersection(sys_tags())
                or allowed.get(path.name) != package["sha256"]
            ):
                raise SystemExit(f"Unexpected or incompatible wheel: {path.name}")
            names.remove(name)
            expected.add("wheels/" + path.name)
            with zipfile.ZipFile(path) as z:
                for member in license_files(z):
                    entry = f"LICENSES/{path.stem}/{member}"
                    if (root / entry).read_bytes() != z.read(member):
                        raise SystemExit(f"Incorrect license: {entry}")
                    expected.add(entry)
        files = {str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()}
        if (
            names
            or files != expected
            or not (root / "install.sh").stat().st_mode & 0o100
        ):
            raise SystemExit("Incomplete or unexpected offline archive contents")


def license_files(archive):
    files = [
        n
        for n in archive.namelist()
        if re.search(r"/(licen[cs]e|notice|copying)[^/]*$", n, re.I)
    ]
    if not files or any(Path(n).is_absolute() or ".." in Path(n).parts for n in files):
        raise ValueError("Missing or unsafe license files")
    return files


def check_dist(directory, version, *, offline=False, pin=None):
    stem = f"software_factory-{version}"
    wheel = directory / f"{stem}-py3-none-any.whl"
    source = directory / f"{stem}.tar.gz"
    sums = directory / "SHA256SUMS"
    artifacts = [wheel, source]
    if offline:
        artifacts.append(
            directory / f"software-factory-{version}-offline-{target()}.tar.gz"
        )
    if set(directory.iterdir()) - {*artifacts, sums, directory / ".gitignore"}:
        raise SystemExit("Unexpected files in distribution directory")
    modules = {
        str(p.relative_to("src")) for p in Path("src/software_factory").rglob("*.py")
    }
    if pin is not None:
        modules.add(PIN_FILE)
        expected_pin = f"v{version} {pin}\n".encode()
    skills = {
        f"skills/{name}/{file}"
        for name in NAMES
        for file in ("SKILL.md", "agents/openai.yaml")
    }
    info = f"{stem}.dist-info"
    with zipfile.ZipFile(wheel) as z:
        files = {
            entry.filename: z.read(entry)
            for entry in z.infolist()
            if not entry.is_dir()
        }
        if len(files) != sum(not entry.is_dir() for entry in z.infolist()):
            raise SystemExit("Duplicate wheel entries")
    if pin is not None and files.get(PIN_FILE) != expected_pin:
        raise SystemExit("Wheel release pin mismatch")
    audit(
        files,
        modules
        | {f"{stem}.data/data/{s}" for s in skills}
        | {
            f"{info}/{n}"
            for n in (
                "METADATA",
                "WHEEL",
                "RECORD",
                "entry_points.txt",
                "licenses/LICENSE",
            )
        },
        f"{info}/METADATA",
        version,
    )
    files = {}
    with tarfile.open(source, "r:gz") as archive:
        for entry in archive:
            if entry.isdir():
                continue
            name = entry.name.removeprefix(stem + "/")
            if name == entry.name or not entry.isfile() or name in files:
                raise SystemExit("Invalid source distribution entry")
            files[name] = archive.extractfile(entry).read()
    if pin is not None and files.get(f"src/{PIN_FILE}") != expected_pin:
        raise SystemExit("Source release pin mismatch")
    audit(
        files,
        {f"src/{n}" for n in modules}
        | {f".agents/{s}" for s in skills}
        | {"LICENSE", "pyproject.toml", "pyproject.toml.orig", "PKG-INFO"},
        "PKG-INFO",
        version,
    )
    checksums = "".join(f"{digest(p)}  {p.name}\n" for p in artifacts)
    if offline:
        if sums.read_text() != checksums:
            raise SystemExit("Release checksum mismatch")
        audit_offline(artifacts[-1], wheel, version)
    else:
        sums.write_text(checksums)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("tag")
    parser.add_argument("directory", type=Path, nargs="?")
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Audit the native archive and all three checksums",
    )
    parser.add_argument(
        "--tagged",
        action="store_true",
        help="Build and audit the tag push, or audit it with --offline",
    )
    args = parser.parse_args()
    version = validate(args.tag)
    if args.directory:
        pin = tagged_pin(args.tag) if args.tagged else None
        if args.tagged and not args.offline:
            build_release(args.directory, version, pin)
        check_dist(args.directory, version, offline=args.offline, pin=pin)
    elif args.offline or args.tagged:
        parser.error("--offline and --tagged require a distribution directory")
