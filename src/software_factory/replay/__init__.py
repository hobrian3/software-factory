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
    if r.get("cleanup"):
        manifest["cleanup"] = r["cleanup_record"]
    if "requirements" in r:
        manifest["requirements"] = r["requirements"]
    if "requirements" in r or "test_integrity" in result:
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


def matching_harness(manifest):
    recorded = manifest["harness"]["sha256"]
    current = harness.fingerprint()
    # Only the resolver changed. Bind both audited fingerprints to this transition.
    return recorded == current or (
        manifest["environment"]["packages"]["software-factory"]
        in {"0.14.0", "0.15.0", "0.15.1"}
        and recorded
        == "c22281e97bec7d32cb0926e650a782afc520306e949114f7a6135a5cccee0149"
        and current
        == "91d258fedacad6fe3cfabd77a212ef2abfac51273557721b8bd6b2e67a474a47"
    )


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
    if report.get("cleanup") or "cleanup" in manifest:
        cleanup = manifest.get("cleanup")
        if (
            not cleanup
            or cleanup != report.get("cleanup_record")
            or cleanup["approval"]["digest"] != report.get("cleanup")
            or report.get("execution_type") != "maintenance"
        ):
            raise ValueError("Invalid cleanup record")
    if "harness" in manifest and "verification.toml" in manifest["artifacts"]:
        spec = parse(
            read_checked(
                run.path / "verification.toml",
                manifest["artifacts"]["verification.toml"],
            )
        )
        if (
            isinstance(spec, Harness)
            and spec.test_integrity
            and report.get("execution_type") != "verification"
        ):
            validate_integrity(run, manifest, spec)
    evidence = manifest["original"].get("maintenance")
    if evidence or report.get("maintenance_selection"):
        if (
            not evidence
            or report.get("maintenance_selection")
            != [evidence["repository"], evidence["policy"]]
            or evidence["base"] != manifest["base_commit"]
            or evidence != report["attempts"][-1].get("maintenance")
            or (
                manifest["original"]["status"] == "passed"
                and evidence["required"]
                and evidence["status"] != "reported"
            )
        ):
            raise ValueError("Maintenance evidence mismatch")
    return manifest


def integrity_record(spec, m, result):
    a = m["artifacts"]
    before = m["baseline"]
    if cleanup := m.get("cleanup"):
        from ..maintenance.delivery import digest, projected

        if (
            digest(before["pytest"]) != cleanup["before"]
            or digest(result["pytest"]) != cleanup["after"]
        ):
            raise ValueError("Cleanup manifest mismatch")
        before = projected(before, result, cleanup["proof"])
    return harness.integrity.decision(
        spec.test_integrity,
        before,
        result,
        run_id=m["run_id"],
        base_commit=m["base_commit"],
        candidate_sha256=m["candidate_sha256"],
        patch_sha256=a["change.patch"],
        attempt=m["attempt"],
        verification_sha256=a["verification.toml"],
        baseline_sha256=a["baseline.json"],
    )


def validate_integrity(run, m, spec):
    r = run.report
    a = m["artifacts"]
    error = "Test integrity evidence changed or unavailable"
    images = m["harness"]["images"]
    if images != r.get("runtime_images") or set(images) != set(spec.runtimes()):
        raise ValueError(error)
    job = spec.runtimes()[spec.test_integrity.check]
    job.image = images[job.name]
    if not r.get("attempts") or not m.get("baseline"):
        raise ValueError(error)
    n = m["attempt"]
    if not 1 <= n <= len(r["attempts"]) or (
        n != len(r["attempts"]) and r["status"] != "failed"
    ):
        raise ValueError(error)
    result = r["attempts"][n - 1]
    for sample in (m["baseline"], result):
        record = sample.get("pytest")
        if record and (
            record["check"] != job.name
            or record["runtime_sha256"]
            != harness.integrity.fingerprint(
                job, sample.get("dependencies", {}).get(job.name)
            )
        ):
            raise ValueError(error)
    if (
        "baseline.json" not in a
        or r.get("baseline_sha256") != a["baseline.json"]
        or not matching_harness(m)
        or any(m[k] != r.get(k) for k in ("base_commit", "candidate_sha256"))
        or a["verification.toml"] != r["verification_sha256"]
        or a["change.patch"] != r["patch_sha256"]
    ):
        raise ValueError(error)
    baseline = json.loads(read_checked(run.path / "baseline.json", a["baseline.json"]))
    baseline.pop("output", None)
    name = f"attempts/{m['attempt']:03d}/verification.json"
    saved = json.loads(read_checked(run.path / name, a.get(name)))
    saved.pop("output", None)
    expected = integrity_record(spec, m, result)
    if (
        baseline != r["baseline"]
        or baseline != m["baseline"]
        or result.get("test_integrity") != expected
        or outcome_fields(result) != m["original"]
        or saved != result
        or (
            spec.test_integrity.mode == "enforce"
            and result["status"] == "passed"
            and expected["decision"] != "passed"
        )
    ):
        raise ValueError(error)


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
        ("0.9.2", "0.14.0"),
        ("0.10.0", "0.14.0"),
        ("0.11.0", "0.14.0"),
        ("0.11.1", "0.14.0"),
        ("0.11.2", "0.14.0"),
        ("0.12.0", "0.14.0"),
        ("0.13.0", "0.14.0"),
        ("0.9.2", "0.15.0"),
        ("0.10.0", "0.15.0"),
        ("0.11.0", "0.15.0"),
        ("0.11.1", "0.15.0"),
        ("0.11.2", "0.15.0"),
        ("0.12.0", "0.15.0"),
        ("0.13.0", "0.15.0"),
        ("0.14.0", "0.15.0"),
        ("0.9.2", "0.15.1"),
        ("0.10.0", "0.15.1"),
        ("0.11.0", "0.15.1"),
        ("0.11.1", "0.15.1"),
        ("0.11.2", "0.15.1"),
        ("0.12.0", "0.15.1"),
        ("0.13.0", "0.15.1"),
        ("0.14.0", "0.15.1"),
        ("0.15.0", "0.15.1"),
        ("0.9.2", "0.16.0"),
        ("0.10.0", "0.16.0"),
        ("0.11.0", "0.16.0"),
        ("0.11.1", "0.16.0"),
        ("0.11.2", "0.16.0"),
        ("0.12.0", "0.16.0"),
        ("0.13.0", "0.16.0"),
        ("0.14.0", "0.16.0"),
        ("0.15.0", "0.16.0"),
        ("0.15.1", "0.16.0"),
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
            legacy = (
                not spec.test_integrity
                and manifest["environment"]["packages"]["software-factory"]
                in {"0.9.2", "0.10.0", "0.11.0", "0.11.1", "0.11.2", "0.12.0", "0.13.0"}
                and meta["sha256"]
                == "6471c3b41b87c599a6612906c072ef423ff91d83e2b3f8ee04bb8729be4aebc2"
            )
            if (not legacy and not matching_harness(manifest)) or set(
                meta["images"]
            ) != set(spec.runtimes()):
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
        if evidence := manifest["original"].get("maintenance"):
            from .. import maintenance

            if snapshot != manifest:
                raise ValueError("Maintenance requires the pinned snapshot")
            maintenance.candidate(
                root,
                manifest["base_commit"],
                [evidence["repository"], evidence["policy"]],
                result,
                version=evidence["version"],
            )
        if isinstance(spec, Harness) and result.get("browser") != meta["browser"]:
            raise ValueError("Browser environment mismatch")

        if (
            isinstance(spec, Harness)
            and spec.test_integrity
            and "test_integrity" in manifest["original"]
        ):
            if snapshot != manifest:
                raise ValueError("Test integrity requires the original pinned baseline")
            result["test_integrity"] = integrity_record(spec, manifest, result)
            harness.integrity.enforce(result)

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
        "matches": original == replayed
        and replayed.get("pytest", {}).get("status") != "unverified"
        and replayed.get("test_integrity", {}).get("decision") != "unverified",
        "duration_seconds": result["duration_seconds"],
    }
