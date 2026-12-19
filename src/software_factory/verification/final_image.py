"""Standalone checks of immutable, locally provisioned deployment images."""

import hashlib
import json
import re
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from threading import Thread
from uuid import uuid4

from pydantic import Field, field_validator

from ..artifacts import now
from ..models import Model
from . import owned_container
from .engine import check_engine

ID = r"sha256:[a-f0-9]{64}"
PROBE = Path(__file__).with_name("readiness.py")


class Profile(Model, hide_input_in_errors=True):
    platform: str = Field(pattern=r"^linux/[a-z0-9_]+$")
    uid: int = Field(gt=0, le=2147483647)
    writable: list[str] = Field(default_factory=list, max_length=8)
    timeout_seconds: int = Field(ge=1, le=120)
    probe_id: str = Field(pattern=f"^{ID}$")
    port: int = Field(gt=0, le=65535)
    path: str = Field(pattern=r"^/[a-zA-Z0-9_./-]*$", max_length=256)
    status: int = Field(ge=200, le=299)
    field: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    value: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,64}$")

    @field_validator("writable")
    @classmethod
    def paths(cls, paths):
        for path in paths:
            if (
                not re.fullmatch(r"(/[a-zA-Z0-9_.-]+)+", path)
                or set(path.split("/")) & {".", ".."}
                or path.split("/")[1] in {"dev", "proc", "sys"}
            ):
                raise ValueError("Expected absolute temporary directories")
        return paths


def fingerprint(value):
    return hashlib.sha256(value.encode()).hexdigest()


def docker(*args, timeout=10):
    return subprocess.check_output(
        ["docker", *args],
        stdin=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=timeout,
    ).strip()


def inspect(ref):
    if ref.startswith("-"):
        raise ValueError
    info = json.loads(docker("image", "inspect", ref))[0]
    if (
        not re.fullmatch(ID, info["Id"])
        or ref.startswith("sha256:")
        and ref != info["Id"]
    ):
        raise ValueError
    return info


def options(name, spec, network="none"):
    # The existing command runner is fingerprinted for historical replay and
    # always mounts a checkout, replaces the entrypoint and overrides the UID.
    args = [
        "docker",
        "run",
        "--name",
        name,
        "--pull=never",
        f"--network={network}",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--cpus=1",
        "--memory=512m",
        "--memory-swap=512m",
        "--pids-limit=64",
        "--log-driver=none",
    ]
    args.append("--platform=" + spec.platform)
    # Docker otherwise injects proxy settings from its client configuration.
    for key in ("http_proxy", "https_proxy", "all_proxy", "ftp_proxy", "no_proxy"):
        args.extend(["--env=" + key + "=", "--env=" + key.upper() + "="])
    return args


def state(name):
    return json.loads(
        docker("container", "inspect", "--format", "{{json .State}}", name)
    )


def observation(output):
    # Only retain a fixed observation, never application text or a path.
    denied = b"Permission denied" in output
    missing = b"No such file or directory" in output
    if denied != missing:
        return "permission_denied" if denied else "missing_file"
    return None


def start_failure(current):
    error = current.get("Error", "")
    code = current["ExitCode"]
    if current["Status"] == "created" and 'during container init: exec: "' in error:
        if code == 126 and error.endswith(": permission denied"):
            return dict(status="failed", category="entrypoint_denied", exit_code=code)
        if code == 127 and error.endswith(
            (": no such file or directory", "executable file not found in $PATH")
        ):
            return dict(status="failed", category="entrypoint_missing", exit_code=code)
    return dict(status="blocked", category="launch_unavailable")


@contextmanager
def started(container):
    # Attach before startup so even immediate exits are observable with logging disabled.
    tail = bytearray()
    proc = subprocess.Popen(
        ["docker", "start", "--attach", container],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )

    def drain():
        while chunk := proc.stderr.read(8192):
            tail.extend(chunk)
            del tail[:-8192]

    reader = Thread(target=drain, daemon=True)
    reader.start()
    try:
        deadline = time.monotonic() + 10
        while True:
            current = state(container)
            if current["Status"] != "created":
                break
            if proc.poll() is not None:
                current = state(container)
                break
            if time.monotonic() >= deadline:
                raise RuntimeError("Image start timed out")
            time.sleep(0.05)
        yield current, reader, tail
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=5)
        reader.join(timeout=5)
        proc.stderr.close()


def launch(identity, spec):
    name = "factory-" + uuid4().hex
    args = options(name, spec)
    for path in spec.writable:
        args.append(
            f"--tmpfs={path}:rw,noexec,nosuid,nodev,size=32m,mode=0700,uid={spec.uid}"
        )
    args[1] = "create"
    args.append(identity)
    with owned_container(args, name):
        container = docker(*args[1:]).decode()
        if (
            docker("container", "inspect", "--format", "{{.Image}}", container).decode()
            != identity
        ):
            return dict(status="blocked", category="image_mismatch")
        with started(container) as (current, reader, tail):
            if current["Running"]:
                result = probe_service(name, spec)
                current = state(container)
                if current["Running"]:
                    return readiness(name, spec, result)
            if current["Status"] != "exited":
                return start_failure(current)
            reader.join(timeout=2)
            failure = dict(
                status="failed", category="service_exit", exit_code=current["ExitCode"]
            )
            if not reader.is_alive() and (detail := observation(tail)):
                failure["observation"] = detail
            return failure


def probe_service(name, spec):
    probe = "factory-" + uuid4().hex
    command = [
        *options(probe, spec, "container:" + name),
        "--user=65534:65534",
        "--entrypoint=python",
        spec.probe_id,
        "-I",
        "-c",
        PROBE.read_text(),
        spec.model_dump_json(),
    ]
    with owned_container(command, probe):
        try:
            return docker(*command[1:], timeout=spec.timeout_seconds + 8)
        except subprocess.SubprocessError:
            return b""


def readiness(name, spec, result):
    if result not in (
        b"ready",
        b"startup_timeout",
        b"readiness_mismatch",
        b"unstable",
    ):
        return dict(status="blocked", category="probe_unavailable")
    users = docker("top", name, "-eo", "pid,euid").splitlines()[1:]
    if not users or any(uid.split()[-1] != str(spec.uid).encode() for uid in users):
        return dict(status="blocked", category="unverified_user")
    category = result.decode()
    return dict(
        status="passed" if category == "ready" else "failed",
        category=category,
        uid=spec.uid,
    )


def check(ref, spec):
    result = dict(status="blocked", category="engine_unavailable")
    try:
        check_engine()
        result["category"] = "image_unavailable"
        info = inspect(ref)
        pins = {
            entry.split("@")[-1]
            for entry in info.get("RepoDigests") or []
            if re.fullmatch(ID, entry.split("@")[-1])
        }
        if "@" in ref:
            pin = ref.split("@")[-1]
            if pin not in pins:
                return result
        else:
            pin = next(iter(pins)) if len(pins) == 1 else None
        result.update(
            image_id=info["Id"],
            deployment_digest=pin,
            platform=info["Os"] + "/" + info["Architecture"],
        )
        if result["platform"] != spec.platform:
            return dict(result, category="unsupported_platform")
        config = info["Config"]
        if config.get("Volumes"):
            return dict(result, category="unsupported_volumes")
        user = config.get("User") or "0"
        if not re.fullmatch(r"[0-9]+(?::[0-9]+)?", user):
            return dict(result, category="unverified_user")
        if int(user.split(":")[0]) != spec.uid:
            return dict(result, status="failed", category="user_mismatch")
        result["category"] = "probe_unavailable"
        probe = inspect(spec.probe_id)
        if (
            probe["Config"].get("Volumes")
            or probe["Os"] + "/" + probe["Architecture"] != spec.platform
        ):
            return result
        result["category"] = "launch_unavailable"
        result.update(launch(info["Id"], spec))
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        RuntimeError,
        subprocess.SubprocessError,
    ):
        pass
    return result


def verifier():
    return fingerprint(
        Path(__file__).read_text()
        + PROBE.read_text()
        + Path(__file__).with_name("engine.py").read_text()
        + Path(__file__).with_name("__init__.py").read_text()
    )


def record(db, repo, revision, ref, profile):
    if profile.absolute().is_relative_to(repo) or profile.resolve().is_relative_to(
        repo
    ):
        raise ValueError("Keep the trusted image profile outside the repository")
    try:
        spec = Profile.load(profile)
    except (ValueError, OSError):
        raise ValueError(
            "Invalid external image profile. Check the required fields and numeric non-root UID"
        ) from None
    policy = spec.model_dump_json()
    report = dict(
        run_id="img-" + uuid4().hex,
        repository=fingerprint(str(repo)),
        revision=revision,
        check="final-image",
        profile_sha256=fingerprint(policy),
        verifier_sha256=verifier(),
        candidate_eligible=False,
        **check(ref, spec),
        finished=now(),
    )
    with db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS image_checks_v1 (id TEXT PRIMARY KEY, report TEXT NOT NULL, policy TEXT NOT NULL)"
        )
        db.execute(
            "INSERT INTO image_checks_v1 VALUES(?,?,?)",
            (report["run_id"], json.dumps(report), policy),
        )
    return report


def load(db, key):
    row = db.execute(
        "SELECT report,policy FROM image_checks_v1 WHERE id=?", (key,)
    ).fetchone()
    if not row:
        raise ValueError("Missing local image record")
    return json.loads(row[0]), row[1]


def replay(db, key):
    original, policy = load(db, key)
    if (
        original["status"] == "blocked"
        or fingerprint(policy) != original["profile_sha256"]
        or original["verifier_sha256"] != verifier()
    ):
        raise ValueError("Missing or incompatible image evidence")
    current = check(original["image_id"], Profile.model_validate_json(policy))
    if current["status"] == "blocked":
        raise ValueError("Image replay blocked: " + current["category"])
    matches = all(
        current.get(k) == original.get(k)
        for k in ("image_id", "platform", "status", "category", "exit_code", "uid")
    )
    comparison = "matched" if matches else "different"
    if matches and current["category"] == "service_exit":
        if not original.get("observation") or not current.get("observation"):
            comparison = "insufficient_evidence"
        elif original["observation"] != current["observation"]:
            comparison = "different"
    return dict(
        run_id=key,
        execution_type="replay",
        candidate_eligible=False,
        matches=comparison == "matched",
        comparison=comparison,
        replayed=current,
    )
