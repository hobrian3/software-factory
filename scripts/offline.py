"""Assemble a native CPython 3.12 wheelhouse from the audited release and uv.lock."""

import argparse
import json
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from email.parser import BytesParser
from pathlib import Path

from release import check_dist, license_files, tagged_pin, validate

from software_factory import distribution
from software_factory.skills import NAMES


def describe(wheel, licenses):
    with zipfile.ZipFile(wheel) as archive:
        (meta,) = [n for n in archive.namelist() if n.endswith(".dist-info/METADATA")]
        info = BytesParser().parsebytes(archive.read(meta))
        folder = licenses / wheel.stem
        folder.mkdir(parents=True)
        for name in license_files(archive):
            dest = folder / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(archive.read(name))
    return dict(
        name=info["Name"],
        version=info["Version"],
        wheel=wheel.name,
        sha256=distribution.digest(wheel),
    )


def build(tag, target, dist, *, tagged=False):
    version = validate(tag)
    if distribution.target() != target:
        raise SystemExit(f"Expected native CPython 3.12 on {target}")
    check_dist(dist, version, pin=tagged_pin(tag) if tagged else None)
    archive = dist / f"software-factory-{version}-offline-{target}.tar.gz"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "software-factory-offline"
        wheels = root / "wheels"
        wheels.mkdir(parents=True)
        requirements = Path(tmp) / "requirements.txt"
        subprocess.run(
            [
                "uv",
                "export",
                "--locked",
                "--no-dev",
                "--no-emit-project",
                "-o",
                requirements,
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        subprocess.run(
            [
                "uvx",
                "--python",
                sys.executable,
                "pip==25.3",
                "download",
                "--require-hashes",
                "--only-binary=:all:",
                "--dest",
                wheels,
                "-r",
                requirements,
            ],
            check=True,
        )
        shutil.copyfile(
            next(dist.glob("*.whl")),
            wheels / f"software_factory-{version}-py3-none-any.whl",
        )
        packages = [describe(p, root / "LICENSES") for p in sorted(wheels.iterdir())]
        manifest = dict(
            version=version,
            platform=target,
            name=distribution.NAME,
            schema=1,
            skills=NAMES,
            lock_sha256=distribution.digest(Path("uv.lock")),
            python="CPython 3.12",
            packages=packages,
        )
        (root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        for name in ("install.sh", "README.md"):
            shutil.copy(Path(__file__).with_name("offline") / name, root / name)
        shutil.copyfile(distribution.__file__, root / "installer.py")
        (root / "SHA256SUMS").write_text(distribution.checksums(root))
        distribution.verify(root)
        with tarfile.open(archive, "x:gz") as tar:
            tar.add(root, arcname=root.name)
    with (dist / "SHA256SUMS").open("a") as sums:
        sums.write(f"{distribution.digest(archive)}  {archive.name}\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("tag")
    parser.add_argument("target")
    parser.add_argument("--tagged", action="store_true")
    args = parser.parse_args()
    build(args.tag, args.target, Path("dist"), tagged=args.tagged)
