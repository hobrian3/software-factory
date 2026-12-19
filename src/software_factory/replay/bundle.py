"""Bounded, uncompressed USTAR bundles. Never extract paths with tarfile."""

import hashlib
import io
import json
import os
import re
import subprocess
import tarfile
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import Field

from .. import workspace
from ..metrics import generation_type
from ..models import Model, Task, Verification
from . import (
    check_environment,
    comparison,
    environment,
    read_checked,
    recorded_manifest,
    require_compatible,
    tree_hash,
)
from . import compatible as compatible

MIB = 1024**2
MAX_SOURCE = 64 * MIB
MAX_IMAGE = 512 * MIB
MAX_FILES = 4096
INPUTS = {"task.toml", "verification.toml", "acceptance.py", "change.patch"}
HEX = r"^[a-f0-9]{64}$"


class ReviewReference(Model):
    review_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    patch_sha256: str = Field(pattern=HEX)
    artifact_sha256: str = Field(pattern=HEX)
    status: str
    verdict: str | None
    execution_type: str
    provider: str
    model: str | None
    mode: str
    iteration: int


def references(run):
    for record in run.report.get("reviews", []):
        if record["patch_sha256"] == run.report["patch_sha256"]:
            ref = ReviewReference(
                **{key: record[key] for key in ReviewReference.model_fields}
            )
            read_checked(
                run.path / "reviews" / (ref.review_id + ".json"), ref.artifact_sha256
            )
            yield ref


class Bundle(Model):
    reviews: list[ReviewReference] = Field(default_factory=list)
    version: int
    run_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    generation: str = Field(pattern=r"^(live|scripted|unknown)$")
    attempt: int = Field(ge=1, le=11)
    base_commit: str
    object_format: str
    candidate_sha256: str = Field(pattern=HEX)
    image_id: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    environment: dict
    controller: dict
    original: dict
    baseline: dict | None
    mode: str
    artifacts: dict[str, str]
    executables: list[str]
    file_mode: int = Field(ge=0, le=0o666)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def controller():
    return {
        "sha256": sha(Path(__file__).parents[1] / "verification" / "controller.py"),
        "broker_sha256": sha(Path(__file__).parents[1] / "verification" / "sandbox.py"),
        "packages": {
            name: version(name)
            for name in ("pytest", "pluggy", "packaging", "iniconfig", "pygments")
        },
    }


def safe_name(name):
    parts = name.lower().split("/")
    blocked = {
        ".git",
        ".ssh",
        ".aws",
        ".docker",
        ".venv",
        ".git-credentials",
        ".kube",
        ".gnupg",
        ".pypirc",
        ".config",
        ".direnv",
        ".envrc",
        "__pycache__",
        "venv",
        ".netrc",
        ".npmrc",
        "id_rsa",
        "id_ed25519",
        "credentials",
        "credentials.json",
        "secrets.toml",
        "secrets.json",
    }
    if (
        len(parts) > 32
        or any(ord(c) < 32 for c in name)
        or "\\" in name
        or any(
            p in ("", ".", "..")
            or p in blocked
            or p.startswith(".env")
            or p.endswith((".pem", ".key", ".pfx", ".p12", ".kubeconfig"))
            for p in parts
        )
    ):
        raise ValueError("Unsafe or sensitive bundle path")


def scan(data):
    if re.search(
        rb"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:AKIA|ASIA)[A-Z0-9]{16}|gh[pousr]_[A-Za-z0-9]{30,}|sk-(?:proj-)?[A-Za-z0-9_-]{32,}|(?i:(?:password|api_key|secret|access_token)\s*[:=]\s*['\"]?[^\s'\"]{8,})",
        data,
    ):
        raise ValueError("Potential secret in bundle input")


def validate(m):
    if m.version != 1 or m.mode not in ("lightweight", "portable"):
        raise ValueError("Unsupported bundle version or mode")
    if m.object_format not in ("sha1", "sha256") or not re.fullmatch(
        "[0-9a-f]{%d}" % (40 if m.object_format == "sha1" else 64), m.base_commit
    ):
        raise ValueError("Invalid Git revision")
    if m.file_mode not in (0o600, 0o640, 0o644, 0o660, 0o664, 0o666):
        raise ValueError("Invalid snapshot mode")
    if not INPUTS <= m.artifacts.keys() or len(m.artifacts) > MAX_FILES:
        raise ValueError("Missing or excessive bundle inputs")
    if any(r.patch_sha256 != m.artifacts["change.patch"] for r in m.reviews):
        raise ValueError("Review reference is for a different patch")
    for name, digest in m.artifacts.items():
        safe_name(name)
        if not re.fullmatch(HEX, digest) or (
            name not in INPUTS
            and (
                m.mode != "portable"
                or not (name.startswith("source/") or name == "image.tar")
            )
        ):
            raise ValueError("Unsupported artifact or digest")
    if any(x not in m.artifacts or not x.startswith("source/") for x in m.executables):
        raise ValueError("Invalid executable list")
    if set(m.environment) != set(environment()) or m.original.get("status") not in (
        "passed",
        "failed",
        "timeout",
    ):
        raise ValueError("Incomplete environment or verification result")


def create(run, destination, portable=False, include_image=False):
    if (
        "runtime_images" in run.report
        or run.report.get("execution_type") == "verification"
    ):
        raise ValueError(
            "Local verification and harness inputs are private. Use local replay."
        )
    if include_image and not portable:
        raise ValueError("--include-image requires --portable")
    if run.report.get("review_probes"):
        raise ValueError("Linked private review checks require local replay")
    original = recorded_manifest(run)
    base = original["base_commit"]
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        files = {}
        executables = []
        for name in INPUTS:
            path = folder / name
            path.write_bytes(read_checked(run.path / name, original["artifacts"][name]))
            files[name] = path
        task = Task.load(files["task.toml"])
        for name in task.allowed_paths:
            safe_name(name)
        if portable:
            root = folder / "source"
            workspace.snapshot(Path(original["repo"]), root, base)
            for raw in workspace.git(root, "ls-files", "-z").split(b"\0")[:-1]:
                name = raw.decode()
                safe_name(name)
                path = workspace.safe_file(root, name)
                if not path.is_file():
                    raise ValueError("Unsupported source entry")
                files["source/" + name] = path
                if path.stat().st_mode & 0o111:
                    executables.append("source/" + name)
        if (
            len(files) > MAX_FILES
            or sum(p.stat().st_size for p in files.values()) > MAX_SOURCE
        ):
            raise ValueError("Bundle source limit exceeded")
        for path in files.values():
            scan(path.read_bytes())
        if include_image:
            config = json.loads(
                subprocess.check_output(
                    [
                        "docker",
                        "image",
                        "inspect",
                        "--format",
                        "{{json .Config}}",
                        original["image_id"],
                    ],
                    timeout=10,
                )
            )
            if "software-factory.dependencies" in (config.get("Labels") or {}):
                raise ValueError("Prepared dependency images are private")
            for entry in config.get("Env") or []:
                if re.search(
                    r"(?i)(secret|token|password|private_key|api_key|credential)",
                    entry.partition("=")[0],
                ):
                    raise ValueError("Potential credential in image configuration")
            image = folder / "image.tar"
            with image.open("wb") as target:
                subprocess.run(
                    ["docker", "image", "save", original["image_id"]],
                    stdout=target,
                    stdin=subprocess.DEVNULL,
                    check=True,
                    timeout=180,
                    preexec_fn=limit_image,
                )
            if image.stat().st_size >= MAX_IMAGE:
                raise ValueError("Image too large")
            files["image.tar"] = image
        manifest = Bundle(
            **{
                k: v
                for k, v in original.items()
                if k not in ("artifacts", "repo", "file_mode")
            },
            generation=generation_type(run.report),
            reviews=list(references(run)),
            controller=controller(),
            mode="portable" if portable else "lightweight",
            object_format="sha1" if len(base) == 40 else "sha256",
            artifacts={n: sha(p) for n, p in sorted(files.items())},
            executables=executables,
            file_mode=original.get(
                "file_mode", (run.path / "task.toml").stat().st_mode & 0o666
            ),
        )
        validate(manifest)
        data = manifest.model_dump_json().encode()
        if len(data) > 2 * MIB:
            raise ValueError("Manifest too large")
        # Publish only a complete archive, without overwriting an existing file.
        with TemporaryDirectory(dir=destination.parent) as staging:
            path = Path(staging) / "bundle.tar"
            with tarfile.open(path, "w", format=tarfile.USTAR_FORMAT) as archive:
                for name, content in [
                    ("bundle.json", data),
                    ("bundle.sha256", hashlib.sha256(data).hexdigest().encode()),
                ]:
                    header = tarfile.TarInfo(name)
                    header.size = len(content)
                    archive.addfile(header, io.BytesIO(content))
                for name in manifest.artifacts:
                    header = tarfile.TarInfo(name)
                    header.size = files[name].stat().st_size
                    with files[name].open("rb") as file:
                        archive.addfile(header, file)
            path.chmod(0o400)
            digest = sha(path)
            os.link(path, destination)
    return {"bundle": str(destination), "sha256": digest, "mode": manifest.mode}


def limit_image():
    import resource

    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_IMAGE, MAX_IMAGE))


def header(read, expected, limit):
    # Parse a single fixed-size header. Never follow links, PAX or GNU extensions.
    item = tarfile.TarInfo.frombuf(read(512), "utf-8", "strict")
    if (
        item.type != tarfile.REGTYPE
        or item.name != expected
        or not 0 <= item.size <= limit
        or item.linkname
    ):
        raise ValueError("Invalid archive member or storage limit exceeded")
    return item.size


def unpack(path, folder, expected=None):
    if not path.is_file() or path.stat().st_size > MAX_SOURCE + MAX_IMAGE + 6 * MIB:
        raise ValueError("Missing or oversized bundle")
    with path.open("rb") as file:
        checksum = hashlib.sha256()

        def read(size):
            block = file.read(size)
            checksum.update(block)
            return block

        size = header(read, "bundle.json", 2 * MIB)
        data = read(size)
        read(-size % 512)
        if (
            header(read, "bundle.sha256", 64) != 64
            or read(64) != hashlib.sha256(data).hexdigest().encode()
        ):
            raise ValueError("Manifest integrity mismatch")
        read(448)
        (folder / "bundle.json").write_bytes(data)
        m = Bundle.model_validate_json(data)
        validate(m)
        remaining = MAX_SOURCE
        for name, wanted in m.artifacts.items():
            size = header(read, name, MAX_IMAGE if name == "image.tar" else remaining)
            if name != "image.tar":
                remaining -= size
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as target:
                left = size
                while left:
                    chunk = read(min(MIB, left))
                    if not chunk:
                        raise ValueError("Truncated bundle")
                    target.write(chunk)
                    left -= len(chunk)
            read(-size % 512)
            if sha(path) != wanted:
                raise ValueError("Artifact integrity mismatch: " + name)
            path.chmod(m.file_mode | (0o111 if name in m.executables else 0))
        padding = 1024 + (-(file.tell() + 1024) % tarfile.RECORDSIZE)
        tail = read(padding + 1)
        if len(tail) != padding or any(tail):
            raise ValueError("Unexpected archive contents")
    digest = checksum.hexdigest()
    if expected and digest != expected:
        raise ValueError("Bundle checksum mismatch")
    Task.load(folder / "task.toml")
    Verification.load(folder / "verification.toml")
    return m, digest


def reconstruct(m, folder, repo):
    root = folder / "source"
    if m.mode == "portable":
        root.mkdir(exist_ok=True)
        workspace.git(root, "init", "--object-format=" + m.object_format)
        workspace.git(root, "add", "--force", ".")
    else:
        if not repo or not repo.is_dir():
            raise ValueError("Supply --repo containing commit " + m.base_commit)
        workspace.snapshot(repo.resolve(), root, m.base_commit)
    patch = folder / "change.patch"
    if re.search(
        rb"(?m)^(GIT binary patch|(?:old|new|new file|deleted file) mode (?:120000|160000))$",
        patch.read_bytes(),
    ):
        raise ValueError("Unsupported patch type")
    workspace.git(root, "apply", "--index", str(patch))
    for line in workspace.git(root, "ls-files", "--stage", "-z").split(b"\0")[:-1]:
        info, raw = line.split(b"\t", 1)
        safe_name(raw.decode())
        if not info.startswith((b"100644 ", b"100755 ")):
            raise ValueError("Unsupported Git entry")
        workspace.safe_file(root, raw.decode())
    workspace.prepare_source(root, m.file_mode)
    if tree_hash(root) != m.candidate_sha256:
        raise ValueError("Reconstructed candidate tree mismatch")
    return root


def available(image):
    try:
        probe = subprocess.run(
            ["docker", "image", "inspect", "--format", "{{.Id}}", image],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=10,
        )
        return probe.returncode == 0 and probe.stdout.strip() == image
    except (OSError, subprocess.SubprocessError):
        return False


def replay_bundle(path, repo, expected):
    from ..verification.sandbox import verify_import

    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        m, digest = unpack(path, folder, expected)
        require_compatible(m.environment)
        if m.controller != controller():
            raise ValueError("Environment mismatch: factory, verifier or dependencies")
        root = reconstruct(m, folder, repo)
        if not available(m.image_id) and "image.tar" in m.artifacts:
            if not expected:
                raise ValueError(
                    "Importing an image requires --sha256 from a trusted source"
                )
            subprocess.run(
                ["docker", "image", "load", "--input", str(folder / "image.tar")],
                stdout=subprocess.DEVNULL,
                check=True,
                timeout=180,
            )
        check_environment(m.model_dump())
        spec = Verification.load(folder / "verification.toml")
        result = verify_import(root, spec, folder / "acceptance.py", m.image_id)
        report = comparison(m.model_dump(), sha(folder / "bundle.json"), result)
        return dict(report, bundle_sha256=digest, generation=m.generation)
