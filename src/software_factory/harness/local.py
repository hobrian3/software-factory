"""Capture local edits in a clone without entering the generation queue."""

import hashlib
import json
import shutil
import time
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import replay, verification
from ..artifacts import Run, now, write
from ..models import Task
from ..replay.bundle import safe_name, scan
from ..workspace import git, prepare_source, safe_file, snapshot
from . import verify_candidate
from .config import PRESETS, Harness, inputs, parse, pin, preset_names


def overlay(repo, root, base):
    names = set(
        git(
            repo,
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--name-only",
            "--no-renames",
            "-z",
            base,
        ).split(b"\0")[:-1]
    )
    names.update(
        git(repo, "ls-files", "--others", "--exclude-standard", "-z").split(b"\0")[:-1]
    )
    for raw in sorted(names):
        name = raw.decode()
        safe_name(name)
        if ".factory" in Path(name).parts:
            raise ValueError("Commit reviewed project configuration before verifying")
        src = safe_file(repo, name)
        dest = safe_file(root, name)
        if src.exists():
            if src.stat().st_size > 4_000_000:
                raise ValueError("Local edit exceeds 4 MB")
            scan(src.read_bytes())
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(src, dest)
        else:
            dest.unlink(missing_ok=True)
    if names:
        git(root, "add", "-A", "-f", "--", *map(bytes.decode, names))
    patch = git(
        root, "diff", "--cached", "--binary", "--no-ext-diff", "--no-textconv", "HEAD"
    )
    scan(patch)
    return patch


def policy(root, external, capability):
    path = external or safe_file(root, ".factory/config.toml")
    if not path.is_file():
        raise ValueError(
            "Missing verification profile. Supply --task or --verification, or review and commit .factory/config.toml after factory onboard --repo ."
        )
    raw = path.read_bytes()
    config = tomllib.loads(raw.decode())
    if not external and set(config) == {"checks"}:
        names = preset_names(config)
        if not names:
            raise ValueError(
                "No checks configured. Select reviewed presets or supply --task or --verification."
            )
        raw = (
            'version=1\n[harness]\ncapabilities=["commands"]\n'
            + "".join(
                f'[[harness.commands]]\nname="{n}"\nimage="software-factory-python:local"\ncommand={json.dumps(PRESETS[n])}\n'
                for n in names
            )
        ).encode()
    spec = parse(raw)
    if capability:
        if external:
            raise ValueError("Capability selection applies only to development checks")
        if not isinstance(spec, Harness) or capability not in spec.capabilities:
            raise ValueError("Capability not configured")
        # Keep the original TOML and bind the selection separately in the manifest.
    if not external and not isinstance(spec, Harness):
        raise ValueError("Legacy acceptance requires an external --verification file")
    return path, raw, select(spec, capability)


def select(spec, capability):
    if not capability:
        return spec
    settings = spec.model_dump(include={"retention", capability})
    if (
        capability == "browser"
        or capability == "commands"
        and any(j.service for j in spec.commands)
    ):
        settings["application"] = spec.application.model_dump()
    return Harness(capabilities=[capability], **settings)


def local(out, db, repo, base, task, external, capability):
    start = time.monotonic()
    definition = Task.load(task) if task else None
    if out.is_relative_to(repo) or external and external.resolve().is_relative_to(repo):
        raise ValueError(
            "Keep independent verification and state outside the target repository"
        )
    with TemporaryDirectory() as tmp:
        root = Path(tmp) / "source"
        snapshot(repo, root, base)
        path, raw, spec = policy(root, external, capability)
        files = inputs(path, spec, repo if external else root, development=not external)
        patch = overlay(repo, root, base)
        prepare_source(root)
        independent = external and (
            not isinstance(spec, Harness) or spec.browser or spec.data
        )
        if task and not independent:
            raise ValueError("Independent tasks require browser or data acceptance")
        run = Run(out, db)
        run.enqueue(
            task.read_bytes() if task else b"",
            raw,
            files.pop("acceptance.py"),
            extra_inputs=files,
            local=True,
            started=now(),
            task_id=definition.id if task else "local",
            repo=str(repo),
            base_commit=base,
            agent="none",
            execution_type="verification",
            capability=capability,
            mode="independent" if independent else "development",
        )
        try:
            folder = run.path / "attempts/001"
            folder.mkdir(parents=True)
            for dest in (folder, run.path):
                (dest / "change.patch").write_bytes(patch)
            digest = hashlib.sha256(patch).hexdigest()
            run.report.update(
                patch_attempt=1, patch_sha256=digest, patch="change.patch"
            )
            pin(run, spec)
            image = (
                spec.image
                if isinstance(spec, Harness)
                else verification.image_id(spec.image)
            )
            run.report.update(image_id=image)
            result = verify_candidate(
                root, spec, run.path / "acceptance.py", folder, image
            )
            result.update(number=1, patch_sha256=digest)
            write(folder / "verification.json", result)
            output = result.pop("output")
            if result["status"] != "passed" and isinstance(spec, Harness):
                result["feedback"] = output
            run.report["attempts"].append(result)
            replay.record(run, root, result)
            run.finish(
                result["status"], execution_seconds=round(time.monotonic() - start, 3)
            )
        except BaseException as exc:
            run.finish("failed", error=type(exc).__name__)
            raise
        return run
