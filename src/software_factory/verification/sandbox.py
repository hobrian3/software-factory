"""Broker bounded JSON only. The imported suite never receives the Docker socket."""

import json
import shutil
import signal
import subprocess
import time
from importlib.util import find_spec
from pathlib import Path
from uuid import uuid4

from ..workspace import prepare_source
from . import container_command, project_check


def invoke(command, data):
    with subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
    ) as proc:
        try:
            proc.stdin.write(json.dumps(data).encode())
            proc.stdin.close()
            raw = proc.stdout.read(65537)
            if len(raw) > 65536:
                raise ValueError("Candidate exceeded output limit")
            code = proc.wait()
            if code in (125, 126, 127):
                raise RuntimeError("Docker candidate failed to start")
            try:
                return {"ok": code == 0, "value": json.loads(raw)}
            except (ValueError, UnicodeError):
                return {"ok": False, "value": None}
        finally:
            if proc.poll() is None:
                proc.kill()


def expire(*_):
    raise TimeoutError("Bundle verification timeout")


def acceptance(root, spec, suite, image):
    folder = root.parent / "controller"
    folder.mkdir()
    (folder / ".git").mkdir()
    shutil.copyfile(suite, folder / "test_acceptance.py")
    shutil.copyfile(find_spec("py").origin, folder / "py.py")
    shutil.copyfile(Path(__file__).with_name("controller.py"), folder / "controller.py")
    for name in ("pytest", "_pytest", "pluggy", "iniconfig", "packaging", "pygments"):
        shutil.copytree(
            Path(find_spec(name).origin).parent,
            folder / name,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    # Only the disposable bind mount needs to be readable by the container UID.
    prepare_source(folder, mode=0o444)
    name = "factory-" + uuid4().hex
    command = container_command(
        folder, image, name, ["python", "-I", "-B", "-S", "/app/controller.py"]
    )
    candidate = container_command(root, image, name + "-case", spec.command)
    calls = 0
    finished = False
    with subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as proc:
        previous = signal.signal(signal.SIGALRM, expire)
        signal.alarm(spec.timeout_seconds)
        try:
            while True:
                line = proc.stdout.readline(65537)
                if not line or len(line) > 65536:
                    raise ValueError(
                        "Invalid sandbox response or incompatible Python image"
                    )
                message = json.loads(line)
                if "checks" in message:
                    counts = message["checks"]
                    break
                calls += 1
                if calls > 256:
                    raise ValueError("Acceptance invocation limit exceeded")
                reply = invoke(candidate, message["input"])
                proc.stdin.write(json.dumps(reply).encode() + b"\n")
                proc.stdin.flush()
            code = proc.wait()
            if (
                code not in (0, 1)
                or not calls
                or not isinstance(counts, dict)
                or set(counts) - {"passed", "failed"}
                or any(type(v) is not int or v <= 0 for v in counts.values())
                or not counts.get("failed" if code else "passed")
                or (not code and "failed" in counts)
            ):
                raise ValueError("Invalid isolated acceptance outcome")
            finished = True
            return dict(
                status="passed" if code == 0 else "failed",
                exit_code=code,
                checks=counts,
            )
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, previous)
            if proc.poll() is None:
                proc.kill()
            if not finished:
                subprocess.run(
                    ["docker", "rm", "-f", name, name + "-case"],
                    capture_output=True,
                    timeout=10,
                )


def verify_import(root, spec, suite, image):
    start = time.monotonic()
    result = acceptance(root, spec, suite, image)
    if result["status"] == "passed" and spec.checks:
        checks = [project_check(root, image, c) for c in spec.checks]
        result.update(acceptance=result.copy(), project_checks=checks)
        for check in checks:
            if check["status"] != "passed":
                result.update(status=check["status"], exit_code=check["exit_code"])
                break
    result["duration_seconds"] = round(time.monotonic() - start, 3)
    return result
