"""Validate a proposed release tag and optionally audit the built distributions."""

import hashlib
import re
import sys
import tarfile
import tomllib
import zipfile
from email.parser import BytesParser
from pathlib import Path

from software_factory.replay.bundle import scan
from software_factory.skills import NAMES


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


def check_dist(directory, version):
    stem = f"software_factory-{version}"
    wheel = directory / f"{stem}-py3-none-any.whl"
    source = directory / f"{stem}.tar.gz"
    sums = directory / "SHA256SUMS"
    if set(directory.iterdir()) - {wheel, source, sums, directory / ".gitignore"}:
        raise SystemExit("Unexpected files in distribution directory")
    modules = {
        str(p.relative_to("src")) for p in Path("src/software_factory").rglob("*.py")
    }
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
    audit(
        files,
        {f"src/{n}" for n in modules}
        | {f".agents/{s}" for s in skills}
        | {"LICENSE", "pyproject.toml", "pyproject.toml.orig", "PKG-INFO"},
        "PKG-INFO",
        version,
    )
    sums.write_text(
        "".join(
            f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n"
            for p in (wheel, source)
        )
    )


if __name__ == "__main__":
    version = validate(sys.argv[1])
    if len(sys.argv) == 3:
        check_dist(Path(sys.argv[2]), version)
