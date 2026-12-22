"""One private network namespace per service. Only the app sees candidate files."""

import base64
import hashlib
import json
import os
import re
import selectors
import subprocess
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from threading import Thread
from uuid import uuid4

from .. import base_images, dependencies, verification
from ..models import Verification
from ..verification import container_command, owned_container
from ..verification import remove_container as remove_container
from ..verification import terminate_cleanly as terminate_cleanly
from . import integrity
from .config import scenario_tests
from .requirements import unique_object

DRIVER = Path(__file__).with_name("browser_worker.py")


def fingerprint():
    return hashlib.sha256(
        b"".join(
            p.read_bytes()
            for p in (
                DRIVER,
                integrity.WORKER,
                Path(integrity.__file__),
                Path(__file__),
                DRIVER.with_name("config.py"),
                DRIVER.with_name("local.py"),
                DRIVER.with_name("requirements.py"),
                Path(dependencies.__file__),
                Path(base_images.__file__),
            )
        )
    ).hexdigest()


@contextmanager
def process(root, runtime, argv, service=None, data=b"", *, browser=False):
    name = "factory-" + uuid4().hex
    args = container_command(root, runtime.image, name, argv)
    options = {
        "--cpus": runtime.cpus,
        "--memory": f"{runtime.memory_mb}m",
        "--memory-swap": f"{runtime.memory_mb}m",
        "--workdir": "/app/" + runtime.cwd,
    }
    if browser:
        options["--pids-limit"] = 256
        args.insert(2, "--init")
    if service:
        options["--network"] = "container:" + service
    for i, part in enumerate(args[: args.index("--entrypoint")]):
        key = part.split("=")[0]
        if key in options:
            args[i] = f"{key}={options[key]}"
        elif browser and part.startswith("--tmpfs=/tmp:"):
            args[i] = part.replace("32m", "192m")
    args[2:2] = [f"--env={key}={value}" for key, value in runtime.env.items()]
    if getattr(runtime, "dependencies", None):
        args[2:2] = ["--env=HOME=/tmp", "--env=NPM_CONFIG_USERCONFIG=/dev/null"]
        # Suppress automatic proxy injection from the Docker client's config.
        args[2:2] = [
            f"--env={key}="
            for name in (
                "http_proxy",
                "https_proxy",
                "ftp_proxy",
                "all_proxy",
                "no_proxy",
            )
            for key in (name, name.upper())
        ]
    with owned_container(args, name), TemporaryFile() as stream:
        stream.write(data)
        stream.seek(0)
        proc = subprocess.Popen(
            args, stdin=stream, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
        )
        try:
            yield name, proc
        finally:
            with proc.stdout:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)


def execute(
    root, runtime, argv, service=None, data=b"", *, browser=False, reporter=False
):
    end = time.monotonic() + runtime.timeout_seconds
    output = bytearray()
    with (
        process(root, runtime, argv, service, data, browser=browser) as (_, proc),
        selectors.DefaultSelector() as sel,
    ):
        sel.register(proc.stdout, selectors.EVENT_READ)
        while time.monotonic() < end and sel.select(max(0, end - time.monotonic())):
            chunk = os.read(proc.stdout.fileno(), 65536)
            if not chunk:
                return proc.wait(timeout=5), bytes(output)
            output.extend(chunk)
            if len(output) > (
                12_000_000 if browser else 256_000 + (512_000 if reporter else 0)
            ):
                return 125, b""
        return 124, b""


class ApplicationFailure(RuntimeError):
    """The service started but did not stay ready."""


def decode(raw):
    try:
        obj = json.loads(raw)
        if "error" in obj and obj["error"] in (
            "Application readiness timeout",
            "Expected 1–16 test_ functions",
        ):
            if obj["error"] == "Application readiness timeout":
                raise ApplicationFailure(obj["error"])
            raise RuntimeError(obj["error"])
        files = {}
        for name, value in obj.pop("files").items():
            if not re.fullmatch(r"[0-9]{1,2}(-diff)?\.(png|aria|zip)", name):
                raise ValueError
            content = base64.b64decode(value, validate=True)
            if not content.startswith(
                {".png": b"\x89PNG\r\n\x1a\n", ".zip": b"PK\x03\x04", ".aria": b""}[
                    Path(name).suffix
                ]
            ):
                raise ValueError
            files[name] = content
        if (
            set(obj) != {"identity", "outcomes", "signals"}
            or not obj["outcomes"]
            or not all(
                re.fullmatch("(test_\\w+|visual)", name)
                and re.fullmatch(r"\w{1,80}", status)
                for name, status in obj["outcomes"].items()
            )
        ):
            raise ValueError
        if (
            not any(n.startswith("test_") for n in obj["outcomes"])
            or not isinstance(obj["signals"], list)
            or len(obj["signals"]) > 100
        ):
            raise ValueError
        if set(obj["identity"]) != {"chromium", "playwright", "viewport"} or not all(
            kind in ("console", "network", "http", "exception")
            and isinstance(status, int)
            for kind, status in obj["signals"]
        ):
            raise ValueError
        return obj, files
    except (AttributeError, ValueError, KeyError, TypeError) as exc:
        raise ValueError("Malformed browser evidence") from exc


def browser_check(spec, inputs, service=None):
    b = spec.browser
    app = spec.application
    probe = not service
    runtime = b or spec.runtimes()["readiness"]
    with TemporaryDirectory() as tmp:
        root = Path(tmp) / "driver"
        root.mkdir()
        root.chmod(0o755)
        (root / ".git").mkdir()
        (root / "driver.py").write_bytes(DRIVER.read_bytes())
        if b and not probe:
            source = (inputs / "acceptance.py").read_bytes()
            (root / "scenario.py").write_bytes(source)
            if b.baseline:
                (root / "approved.png").write_bytes(
                    (inputs / "approved.png").read_bytes()
                )
        settings = dict(
            url=None if probe else app.ready_url,
            wait=app.timeout_seconds,
            probe="http" if not b else probe,
        )
        if b:
            settings.update(
                tests=[] if probe else scenario_tests(source),
                viewport=dict(width=b.width, height=b.height),
                headless=b.headless,
                screenshots=b.screenshots,
                tracing=b.tracing,
                timeout=min(5000, b.timeout_seconds * 1000),
            )
        (root / "settings.json").write_text(json.dumps(settings))
        for file in root.glob("*.*"):
            if file.is_file():
                file.chmod(0o444)
        argv = ["python", "-I", "-B", "/app/driver.py"]
        if b and not b.headless:
            argv = ["xvfb-run", "-a", *argv]
        limit = runtime.model_copy(
            update={
                "timeout_seconds": runtime.timeout_seconds
                + (0 if probe else app.timeout_seconds)
            }
        )
        code, raw = execute(root, limit, argv, service, browser=True)
        if service and code == 125:
            raise RuntimeError(
                "Application unavailable or Docker could not join its private network"
            )
        if code:
            raise RuntimeError(
                "Browser or readiness worker timed out"
                if code == 124
                else f"Browser worker failed ({code}). Check Python, Playwright and Chromium binaries with factory doctor"
            )
        if probe or not b:
            result = json.loads(raw)
            if "error" in result:
                raise ApplicationFailure("Application readiness timeout")
            return result
        result, files = decode(raw)
        identity = result["identity"]
        if (
            identity["viewport"] != settings["viewport"]
            or not all(
                isinstance(identity[k], str)
                and re.fullmatch(r"[0-9.]{1,48}", identity[k])
                for k in ("chromium", "playwright")
            )
            or ("visual" in result["outcomes"]) != bool(b.baseline)
        ):
            raise ValueError("Unexpected browser evidence")
        return result, files


def verify_candidate(root, spec, tests, folder, image, *, hints=None, replay=False):
    """Use the same candidate checks for delivery, local verification and replay."""
    if isinstance(spec, Verification):
        suite = root.parent / "test_acceptance.py"
        suite.write_bytes(tests.read_bytes())
        return verification.verify_candidate(root, spec, suite, image)
    start = time.monotonic()
    try:
        return verify(root, spec, tests.parent, folder, hints=hints, replay=replay)
    except ApplicationFailure as exc:
        return dict(
            status="failed",
            exit_code=1,
            duration_seconds=round(time.monotonic() - start, 3),
            output=str(exc),
            project_checks=[
                dict(name="application", status="failed", required=True, exit_code=1)
            ],
        )


def verify(root, spec, inputs, folder, *, hints=None, replay=False):
    started = time.monotonic()
    checks = []
    files = {}
    details = {}
    if prepared := dependencies.validate(root, spec, replay=replay):
        details["dependencies"] = prepared

    def add(name, code, start, required=True, **extra):
        checks.append(
            dict(
                name=name,
                status="timeout" if code == 124 else "failed" if code else "passed",
                exit_code=code,
                required=required,
                duration_seconds=round(time.monotonic() - start, 3),
                **extra,
            )
        )

    with ExitStack() as stack:
        service = None
        if app := spec.application:
            service, proc = stack.enter_context(process(root, app, app.start))

            service_started = False
            logs = bytearray()

            def drain():
                while chunk := proc.stdout.read1(8192):
                    logs.extend(chunk)
                    del logs[:-65536]

            def check_service():
                code = proc.poll()
                if code is None:
                    return
                if code < 0:
                    raise RuntimeError("Docker application client interrupted")
                if not service_started:
                    # A short-lived app can exit between polls. Drain Docker's
                    # diagnostics before interpreting its ambiguous exit code.
                    reader.join(timeout=1)
                    if reader.is_alive() or verification.docker_failed(code, logs):
                        raise RuntimeError(
                            "Cannot start application container. Check the image and command"
                        )
                raise ApplicationFailure(
                    "Application exited before verification finished"
                )

            reader = Thread(target=drain, daemon=True)
            reader.start()
            end = time.monotonic() + app.timeout_seconds
            while time.monotonic() < end:
                check_service()
                if (
                    subprocess.run(
                        ["docker", "inspect", "-f", "{{.State.Running}}", service],
                        capture_output=True,
                        timeout=5,
                    ).stdout.strip()
                    == b"true"
                ):
                    service_started = True
                    break
                time.sleep(0.1)
            else:
                raise RuntimeError("Application startup timeout")

            def check_browser():
                try:
                    return browser_check(spec, inputs, service)
                except RuntimeError:
                    check_service()
                    raise

            if not spec.browser:
                check_browser()
        for capability in spec.capabilities:
            start = time.monotonic()
            if capability == "browser":
                result, media = check_browser()
                files.update(media)
                details["browser"] = result["identity"]
                details["signals"] = result["signals"]
                add(
                    "browser",
                    int(any(v != "passed" for v in result["outcomes"].values())),
                    start,
                    checks=result["outcomes"],
                )
            if capability == "commands":
                for job in spec.commands:
                    start = time.monotonic()
                    argv = dependencies.command(job)
                    selected = (
                        spec.test_integrity and job.name == spec.test_integrity.check
                    )
                    if selected:
                        argv = ["python", "-c", integrity.WORKER.read_text(), *argv[3:]]
                    code, raw = execute(
                        root,
                        job,
                        argv,
                        service if job.service else None,
                        **({"reporter": True} if selected else {}),
                    )
                    if selected:
                        details["pytest"], raw = integrity.observe(
                            job, prepared.get(job.name), code, raw
                        )
                        if len(raw) > 256_000:
                            code, raw = 125, b""
                    if verification.docker_failed(code, raw, required=job.required):
                        raise RuntimeError("Docker failed during command " + job.name)
                    add(job.name, code, start, job.required)
                    if (
                        hints is not None
                        and code
                        and (
                            job.command[:3] == ["python", "-m", "pytest"]
                            or job.command[0] == "pytest"
                        )
                        and job.cwd == "."
                    ):
                        hints[job.name] = pytest_hint(root, raw)
                    files[job.name + ".log"] = diagnostics(raw, job.command[0])
            if capability == "data":
                data = spec.data
                cases = json.loads((inputs / "cases.json").read_bytes())
                passed = 0
                named = "check_id" in cases[0]
                outcomes = {c["check_id"]: "unverified" for c in cases} if named else {}
                for case in cases:
                    remaining = data.timeout_seconds - (time.monotonic() - start)
                    if remaining <= 0:
                        code = 124
                        break
                    code, raw = execute(
                        root,
                        data.model_copy(update={"timeout_seconds": remaining}),
                        data.command,
                        data=json.dumps(case["input"]).encode(),
                    )
                    if verification.docker_failed(code, raw):
                        raise RuntimeError("Docker failed during data check")
                    try:
                        matches = not code and json.dumps(
                            json.loads(
                                raw, object_pairs_hook=unique_object if named else None
                            ),
                            sort_keys=True,
                            allow_nan=not named,
                        ) == json.dumps(case["expected"], sort_keys=True)
                    except ValueError:
                        if not named:
                            break
                        continue
                    if named and not code:
                        outcomes[case["check_id"]] = "passed" if matches else "failed"
                    if matches:
                        passed += 1
                    elif not named or code == 124:
                        break
                add(
                    "data",
                    code or int(passed != len(cases)),
                    start,
                    checks={
                        "passed": passed,
                        "total": len(cases),
                        **({"cases": outcomes} if named else {}),
                    },
                )
        if service:
            check_service()
    if service:
        reader.join(timeout=1)
        files["application.log"] = diagnostics(bytes(logs), "application")
    failures = [c for c in checks if c["required"] and c["exit_code"]]
    evidence = {}
    if spec.retention == "always" or failures and spec.retention == "on-failure":
        dest = folder / "evidence"
        dest.mkdir(mode=0o700, parents=True, exist_ok=True)
        for name, data in files.items():
            (dest / name).write_bytes(data)
            evidence[name] = hashlib.sha256(data).hexdigest()
    return dict(
        status="failed" if failures else "passed",
        exit_code=int(bool(failures)),
        project_checks=checks,
        evidence=evidence,
        duration_seconds=round(time.monotonic() - started, 3),
        output=", ".join(diagnosis(c) for c in failures),
        **details,
    )


def diagnosis(check):
    text = f"{check['name']} {check['status']} (exit {check['exit_code']})"
    if not check["exit_code"]:
        return text
    if check["name"] == "data":
        return text + " — check the JSON response and exit status"
    if check["name"] == "browser":
        outcomes = check["checks"]
        if any(v != "passed" for k, v in outcomes.items() if k != "visual"):
            text += " — check page interactions and saved state"
        if outcomes.get("visual", "passed") != "passed":
            text += " — initial render differs from approved baseline"
    return text


def diagnostics(raw, command=None):
    # Parse only recognized records. Assertion operands can look like lint codes.
    if command == "application":
        return b"\n".join(re.findall(rb'HTTP/1\.[01]" [0-9]{3}', raw)[:128])
    if command == "ruff":
        return b"\n".join(re.findall(rb"(?m)^[A-Z]{1,4}[0-9]{3,4}(?= )", raw)[:128])

    errors = re.findall(
        rb"(?m)^(?:[^\n:]+\.py:[0-9]+: |E +)"
        rb"(AssertionError|ImportError|ModuleNotFoundError|SyntaxError|TypeError|ValueError|RuntimeError)(?::|$)",
        raw,
    )
    summary = re.search(
        rb"(?m)^(?:=+ )?([0-9][^\n]{0,256}) in [0-9.]+s(?: =+)?\s*\Z", raw
    )
    records = list(dict.fromkeys(errors))
    if summary:
        for field in summary[1].split(b", "):
            if re.fullmatch(rb"[0-9]{1,9} (?:passed|failed|errors?|skipped)", field):
                records.append(field)
    return b"\n".join(records)


def pytest_hint(root, raw):
    """Human-only hints. Never use process text as feedback or verification authority."""
    from ..replay.bundle import scan
    from ..workspace import safe_file

    if re.search(rb"(?m)^E +ModuleNotFoundError:", raw):
        return "Import failure. Check the image dependencies and Python path."
    summary = re.search(
        rb"(?m)^([1-9][0-9]{0,4}) failed(?:, ([1-9][0-9]{0,4}) passed)? in [0-9.]+s\s*\Z",
        raw,
    )
    if not summary:
        return "Test details unavailable. Check collection and the image dependencies."
    counts = f"{int(summary[1])} failed, {int(summary[2] or 0)} passed"
    # Only a single top-level failure. Never display the parameter ID.
    match = re.search(
        rb"(?m)^FAILED ([a-zA-Z0-9_/-]{1,150}\.py)::(test_[a-zA-Z0-9_]{1,80})"
        rb"(\[[^\x00-\x1f\x7f\[\]]{0,200}\])?(?: - |$)",
        raw,
    )
    fallback = f"{counts} · No validated assertion location. Inspect the project tests."
    if not match or summary[1] != b"1" or len(re.findall(rb"(?m)^FAILED ", raw)) != 1:
        return fallback
    if match[3]:
        # Corroborate the parameterized node against pytest's failure heading.
        node = re.escape(match[2] + match[3])
        if not re.search(rb"(?m)^_+ " + node + rb" _+$", raw):
            return fallback
    path, test = match[1].decode(), match[2].decode()
    lines = re.findall(
        rb"(?m)^" + re.escape(match[1]) + rb":([1-9][0-9]{0,5}): AssertionError$",
        raw,
    )
    if len(lines) != 1 or not all(path.split("/")):
        return fallback
    number = int(lines[0])
    try:
        scan(match[0])
        source = safe_file(root, path)
        if source.stat().st_size > 256_000:
            return fallback
        code = source.read_bytes().splitlines()[:number]
    except (OSError, ValueError, RuntimeError):
        return fallback
    if len(code) != number or not code[-1].startswith(b"    assert "):
        return fallback
    owner = next(
        (
            line
            for line in reversed(code)
            if line and not line.startswith((b" ", b"\t"))
        ),
        b"",
    )
    if not owner.startswith(b"def " + match[2] + b"("):
        return fallback
    return f"{path}::{test} at {path}:{number} — assertion failed (values hidden) · {counts}"
