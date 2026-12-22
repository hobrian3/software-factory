"""Reverify recorded candidates without entering the worker or agent path."""

import hashlib
import json
import os
import platform
import re
import subprocess
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import harness, models, verification, workspace
from ..artifacts import Run, now, outcome_fields, write
from ..harness.config import Harness, parse, resolve
from ..verification.engine import image_id


def environment():
    return {
        "platform": platform.system() + "-" + platform.machine(),
        "python": platform.python_version(),
        "git": workspace.git(Path("/"), "--version").decode().strip(),
        "packages": {
            name: version(name)
            for name in ("software-factory", "pytest", "pydantic", "pluggy")
        },
        "verifier_sha256": hashlib.sha256(
            Path(verification.__file__).read_bytes()
            + Path(models.__file__).read_bytes()
        ).hexdigest(),
    }


def tree_hash(root):
    # Hash actual checkout bytes, including Git attribute transformations.
    digest = hashlib.sha256()
    for name in workspace.git(root, "ls-files", "-z").split(b"\0")[:-1]:
        path = root / os.fsdecode(name)
        digest.update(name + b"\0" + str(path.lstat().st_mode).encode() + b"\0")
        if path.is_symlink():
            digest.update(os.readlink(os.fsencode(path)) + b"\0")
        elif path.is_file():
            with path.open("rb") as file:
                digest.update(hashlib.file_digest(file, "sha256").digest())
    return digest.hexdigest()


def record(run: Run, root: Path, result: dict):
    r = run.report
    attempt = f"attempts/{result['number']:03d}"
    manifest = {
        "version": 1,
        "run_id": r["run_id"],
        "repo": r["repo"],
        "base_commit": r["base_commit"],
        "candidate_sha256": tree_hash(root),
        "file_mode": 0o644,
        "image_id": r["image_id"],
        "environment": environment(),
        "artifacts": {
            **r.get("extra_inputs", {}),
            "task.toml": r["task_sha256"],
            "verification.toml": r["verification_sha256"],
            "acceptance.py": r["tests_sha256"],
            "change.patch": result["patch_sha256"],
            f"{attempt}/change.patch": result["patch_sha256"],
            f"{attempt}/verification.json": hashlib.sha256(
                (run.path / attempt / "verification.json").read_bytes()
            ).hexdigest(),
        },
        "baseline": r.get("baseline"),
        "original": outcome_fields(result),
        "attempt": result["number"],
    }
    if "requirements" in r:
        manifest["requirements"] = r["requirements"]
        manifest["artifacts"]["baseline.json"] = r["baseline_sha256"]
    if "runtime_images" in r:
        manifest["harness"] = dict(
            capability=r.get("capability"),
            images=r["runtime_images"],
            browser=result.get("browser"),
            sha256=harness.fingerprint(),
        )
    path = run.path / "manifest.json"
    write(path, manifest)
    r["manifest_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()


def read_checked(path, expected):
    try:
        data = path.read_bytes()
    except FileNotFoundError as exc:
        raise ValueError(f"Missing replay artifact: {path.name}") from exc
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"Replay artifact integrity mismatch: {path.name}")
    return data


def recorded_manifest(run: Run, *, running=False):
    report = run.report
    if not running and report["status"] not in ("passed", "failed"):
        raise ValueError("Replay requires a completed run")
    if "manifest_sha256" not in report:
        if report.get("schema_version", 1) < 3:
            raise ValueError(
                "Legacy run lacks a replay manifest and environment identifiers"
            )
        raise ValueError("No verified candidate available for replay")
    manifest = json.loads(
        read_checked(run.path / "manifest.json", report["manifest_sha256"])
    )
    if manifest["version"] != 1 or manifest["run_id"] != report["run_id"]:
        raise ValueError("Unsupported or unrelated replay manifest")
    for name, digest in manifest["artifacts"].items():
        read_checked(run.path / name, digest)
    return manifest


def compatible(previous, current):
    if previous == current:
        return True
    packages = previous.get("packages", {})
    target = current.get("packages", {}).get("software-factory")
    if (packages.get("software-factory"), target) not in {
        ("0.4.0.dev0", "0.5.0.dev0"),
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
        ("0.6.1", "0.7.0"),
        ("0.6.1", "0.8.0"),
        ("0.7.0", "0.8.0"),
        ("0.5.0.dev0", "0.6.0.dev0"),
        ("0.4.0.dev0", "0.6.0.dev0"),
        ("0.4.0.dev0", "0.5.0"),
        ("0.5.0.dev0", "0.5.0"),
    }:
        return False
    return {**previous, "packages": {**packages, "software-factory": target}} == current


def require_compatible(expected):
    actual = environment()
    if compatible(expected, actual):
        return
    drift = sorted(key for key in actual if expected.get(key) != actual.get(key))
    message = "Environment mismatch: " + (
        ", ".join(drift) or "unrecognized environment fields"
    )
    if "python" in drift:
        old, new = expected.get("python"), actual["python"]
        if all(
            isinstance(v, str)
            and re.fullmatch(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}", v)
            for v in (old, new)
        ):
            message += f". Python expected {old}, detected {new}. Use the original interpreter."
    raise ValueError(message)


def check_environment(manifest):
    require_compatible(manifest["environment"])
    image = manifest["image_id"]
    try:
        if image_id(image) != image:
            raise ValueError("Environment mismatch: Docker image ID")
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(f"Required Docker image unavailable: {image}") from exc


def apply_checked(root, patch, expected, mode):
    if patch.stat().st_size:
        workspace.git(root, "apply", "--index", str(patch.resolve()))
    if mode is not None:
        workspace.prepare_source(root, mode)
    if tree_hash(root) != expected:
        raise ValueError(
            "Reconstructed candidate tree mismatch. Check Git attributes and checkout normalization."
        )


def reconstruct(folder: Path, manifest):
    root = folder / "source"
    repo = Path(manifest["repo"])
    base = manifest["base_commit"]
    try:
        if not repo.is_dir():
            raise ValueError(f"Original repository unavailable: {repo}")
        workspace.snapshot(repo, root, base)
        apply_checked(
            root,
            folder / "change.patch",
            manifest["candidate_sha256"],
            manifest.get("file_mode"),
        )
    except subprocess.SubprocessError as exc:
        raise ValueError(f"Cannot reconstruct patch at base commit {base}") from exc
    return root


def reverify(run: Run):
    manifest = recorded_manifest(run)
    result = verify_snapshot(run, manifest, run, manifest, replay=True)
    report = comparison(manifest, run.report["manifest_sha256"], result)
    if mapping := manifest.get("requirements"):
        from ..harness.requirements import coverage

        report["coverage"] = coverage(
            mapping,
            manifest["baseline"],
            {**result, "patch_sha256": manifest["artifacts"]["change.patch"]},
            "#/replayed",
        )
    for probe in run.report.get("review_probes", []):
        if probe["attempt"] != manifest["attempt"]:
            continue
        check = Run.load(run.path.parent, run.db, probe["run_id"])
        profile = recorded_manifest(check)
        if check.report["manifest_sha256"] != probe["manifest_sha256"]:
            raise ValueError("Review check manifest changed")
        actual = verify_snapshot(run, manifest, check, profile, replay=True)
        matches = outcome_fields(actual) == probe["outcome"]
        report.setdefault("review_checks", []).append(
            dict(
                finding_id=probe["finding_id"], status=actual["status"], matches=matches
            )
        )
        report["matches"] &= matches
    return report


def verify_snapshot(candidate, snapshot, run, manifest, *, replay=False):
    """Execute pinned verification inputs against an independently pinned tree."""
    check_environment(manifest)
    image = manifest["image_id"]
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / "change.patch").write_bytes(
            read_checked(
                candidate.path / "change.patch", snapshot["artifacts"]["change.patch"]
            )
        )
        for name in ("acceptance.py", "verification.toml"):
            data = read_checked(run.path / name, manifest["artifacts"][name])
            (folder / name).write_bytes(data)
        spec = parse((folder / "verification.toml").read_bytes())
        root = reconstruct(folder, snapshot)
        if isinstance(spec, Harness):
            meta = manifest["harness"]
            from ..harness.local import select

            spec = select(spec, meta["capability"])
            if meta["sha256"] != harness.fingerprint() or set(meta["images"]) != set(
                spec.runtimes()
            ):
                raise ValueError(
                    "Harness environment mismatch. Use the original Factory build and profile."
                )
            for name in ("cases.json", "approved.png"):
                if name in manifest["artifacts"]:
                    (folder / name).write_bytes(
                        read_checked(run.path / name, manifest["artifacts"][name])
                    )
            resolve(spec, meta["images"])
        result = harness.verify_candidate(
            root,
            spec,
            folder / "acceptance.py",
            folder,
            image,
            **({"replay": True} if replay and isinstance(spec, Harness) else {}),
        )
        if isinstance(spec, Harness) and result.get("browser") != meta["browser"]:
            raise ValueError("Browser environment mismatch")

    return result


def comparison(manifest, digest, result):
    original = manifest["original"]
    replayed = outcome_fields(result)
    return {
        "run_id": manifest["run_id"],
        "execution_type": "replay",
        "attempt": manifest["attempt"],
        "manifest_sha256": digest,
        "finished": now(),
        "original": original,
        "replayed": replayed,
        "matches": original == replayed,
        "duration_seconds": result["duration_seconds"],
    }
