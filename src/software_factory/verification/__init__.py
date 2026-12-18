"""Trusted pytest controller. Only the candidate command executes inside Docker."""

import json
import os
import re
import selectors
import signal
import subprocess
import sys
import tempfile
import time
from collections import Counter
from contextlib import contextmanager, suppress
from pathlib import Path
from threading import current_thread, main_thread
from uuid import uuid4

import pytest

from .models import Check, Verification


@contextmanager
def terminate_cleanly():
    def interrupted(*_):
        raise KeyboardInterrupt

    if current_thread() is not main_thread():
        yield
        return
    previous = signal.signal(signal.SIGTERM, interrupted)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def remove_container(name, label):
    # The client can exit before the service. A name alone may be reused.
    identity = subprocess.check_output(
        [
            "docker",
            "container",
            "ls",
            "-aq",
            "--no-trunc",
            "--filter",
            f"name=^/{name}$",
            "--filter",
            f"label={label}",
        ],
        timeout=5,
        stderr=subprocess.DEVNULL,
        text=True,
    ).strip()
    if not identity:
        return
    if not re.fullmatch("[0-9a-f]{64}", identity):
        raise RuntimeError("Unexpected Docker container identity")
    result = subprocess.run(
        ["docker", "rm", "-f", identity], capture_output=True, timeout=10
    )
    if result.returncode and b"already in progress" in result.stderr:
        subprocess.run(["docker", "wait", identity], capture_output=True, timeout=10)
        return
    if result.returncode and b"No such container" not in result.stderr:
        raise RuntimeError("Failed to remove verification container " + identity)


@contextmanager
def owned_container(command, name):
    label = "software-factory.owner=" + uuid4().hex
    command.insert(2, "--label=" + label)
    with terminate_cleanly():
        try:
            yield label
        finally:
            remove_container(name, label)


def docker_failed(code, output, *, required=True):
    # A negative return code identifies a signal to the host client, not an application exit.
    if code < 0:
        return True
    if not required:
        return False
    # Programs may also exit 125–127. Require a Docker diagnostic as well.
    return code in (125, 126, 127) and output.startswith(
        (
            b"docker: ",
            b"Error response from daemon:",
            b"permission denied while trying to connect to the docker API",
            b"Cannot connect to the Docker daemon",
        )
    )


def image_id(image: str) -> str:
    return subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}}", image],
        stdin=subprocess.DEVNULL,
        text=True,
        timeout=10,
    ).strip()


def pytest_runtest_logreport(report):
    if report.when == "call" or report.outcome != "passed":
        with open(json.loads(os.environ["FACTORY_CASE"])["results"], "a") as log:
            print(report.outcome, file=log)


@pytest.fixture
def execute():
    """Run one black-box case with bounded JSON input and output."""
    config = json.loads(os.environ["FACTORY_CASE"])

    def invoke(data):
        with tempfile.TemporaryFile() as stdin:
            stdin.write(json.dumps(data).encode())
            stdin.seek(0)
            with subprocess.Popen(
                config["command"],
                stdin=stdin,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            ) as proc:
                output = proc.stdout.read(65537)
                if len(output) > 65536:
                    proc.kill()
                    remove_container(config["name"], config["label"])
                    Path(config["executed"]).touch()
                    raise AssertionError("Candidate exceeded 64 KiB output limit")
                code = proc.wait()
        if docker_failed(code, output):
            Path(config["error"]).write_text("Docker run failed")
        Path(config["executed"]).touch()
        assert code == 0, output[-2000:]
        return json.loads(output)

    return invoke


def container_command(root: Path, image: str, name: str, argv: list[str]):
    return [
        "docker",
        "run",
        "--rm",
        "-i",
        "--name",
        name,
        "--pull=never",
        "--network=none",
        "--read-only",
        "--user=65534:65534",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--cpus=1",
        "--memory=512m",
        "--memory-swap=512m",
        "--pids-limit=64",
        "--log-driver=none",
        "--tmpfs=/tmp:rw,noexec,nosuid,size=32m",
        "--tmpfs=/app/.git:ro,size=1m",
        "--mount",
        f"type=bind,src={root},dst=/app,readonly",
        "--workdir=/app",
        "--entrypoint",
        argv[0],
        image,
        *argv[1:],
    ]


def project_check(root: Path, image: str, check: Check) -> dict:
    name = "factory-" + uuid4().hex
    start = time.monotonic()
    deadline = start + check.timeout_seconds
    output = bytearray()
    args = container_command(root, image, name, check.command)
    with (
        owned_container(args, name),
        subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        ) as proc,
    ):
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ)
                while True:
                    left = deadline - time.monotonic()
                    if left <= 0 or not selector.select(left):
                        raise subprocess.TimeoutExpired(args, check.timeout_seconds)
                    chunk = os.read(proc.stdout.fileno(), 8192)
                    if not chunk:
                        break
                    output.extend(chunk)
                    del output[:-4096]
            code = proc.wait(timeout=max(0, deadline - time.monotonic()))
            if docker_failed(code, output):
                raise RuntimeError("Docker failed during project check " + check.name)
            status = "passed" if code == 0 else "failed"
        except BaseException as exc:
            proc.kill()
            if not isinstance(exc, subprocess.TimeoutExpired):
                raise
            status, code = "timeout", 124
    return dict(
        name=check.name,
        status=status,
        exit_code=code,
        duration_seconds=round(time.monotonic() - start, 3),
        output=output.decode(errors="replace"),
    )


def verify_candidate(root: Path, spec: Verification, tests: Path, image: str) -> dict:
    result = verify(root, spec, tests, image, spec.timeout_seconds)
    if result["status"] != "passed" or not spec.checks:
        return result
    result["acceptance"] = {k: v for k, v in result.items() if k != "output"}
    checks = [project_check(root, image, c) for c in spec.checks]
    result["project_checks"] = checks
    result["duration_seconds"] = round(
        result["duration_seconds"] + sum(c["duration_seconds"] for c in checks), 3
    )
    for c in checks:
        if c["status"] != "passed":
            result.update(
                status=c["status"],
                exit_code=c["exit_code"],
                output=f"{c['name']} {c['status']} (exit {c['exit_code']})\n{c['output'][-3900:]}",
            )
            break
    return result


def verify(
    root: Path, spec: Verification, tests: Path, image: str, timeout: float
) -> dict:
    name = "factory-" + uuid4().hex
    command = container_command(root, image, name, spec.command)
    start = time.monotonic()
    with (
        owned_container(command, name) as label,
        tempfile.TemporaryDirectory() as tmp,
        tempfile.TemporaryFile() as log,
    ):
        error = Path(tmp) / "error"
        results = Path(tmp) / "results"
        executed = Path(tmp) / "executed"
        env = {
            "PATH": os.environ["PATH"],
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
            "FACTORY_CASE": json.dumps(
                {
                    "command": command,
                    "error": str(error),
                    "name": name,
                    "label": label,
                    "results": str(results),
                    "executed": str(executed),
                }
            ),
        }
        args = [
            sys.executable,
            "-I",
            "-B",
            "-m",
            "pytest",
            "-p",
            __name__,
            "-p",
            "no:cacheprovider",
            "-c",
            os.devnull,
            "--noconftest",
            "--tb=short",
            "-q",
            str(tests),
        ]
        with subprocess.Popen(
            args,
            cwd=tmp,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        ) as proc:
            try:
                code = proc.wait(timeout=timeout)
            except BaseException as exc:
                with suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
                if not isinstance(exc, subprocess.TimeoutExpired):
                    raise
                code = 124
        log.seek(max(0, log.tell() - 4096))
        output = (
            log.read()
            .decode(errors="replace")
            .replace(str(tests), "test_acceptance.py")
        )
        counts = Counter(results.read_text().splitlines() if results.exists() else [])
        if code in (0, 1) and (
            not executed.exists()
            or counts["skipped"]
            or not counts["passed" if code == 0 else "failed"]
        ):
            raise RuntimeError(
                "Acceptance suite must execute the candidate and pass without skips"
            )
        if error.exists() or code not in (0, 1, 124):
            raise RuntimeError("Verification infrastructure failed: " + output[-1000:])
        return {
            "status": {0: "passed", 1: "failed", 124: "timeout"}[code],
            "exit_code": code,
            "checks": dict(counts),
            "duration_seconds": round(time.monotonic() - start, 3),
            "output": output if code != 124 else "Verification timed out",
        }
