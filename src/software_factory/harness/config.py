"""Versioned project settings and frozen verification inputs."""

import ast
import hashlib
import json
import re
import subprocess
import tomllib
from importlib.metadata import version
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, ValidationError, field_validator, model_validator

from ..models import Command, Model, Text, Verification
from ..verification.engine import image_id
from ..workspace import safe_file

PRESETS = {
    "unittest": ["python", "-m", "unittest"],
    "pytest": ["python", "-m", "pytest", "-p", "no:cacheprovider", "-q"],
    "ruff-check": ["ruff", "check", "."],
    "ruff-format": ["ruff", "format", "--check", "."],
}


def project_checks(repo: Path) -> list[str]:
    config = safe_file(repo, ".factory/config.toml")
    if config.stat().st_size > 4096:
        raise ValueError("Project configuration exceeds 4 KiB")
    return preset_names(tomllib.loads(config.read_text()))


def preset_names(data):
    checks = data.get("checks")
    if (
        set(data) != {"checks"}
        or not isinstance(checks, list)
        or any(not isinstance(name, str) or name not in PRESETS for name in checks)
        or len(set(checks)) != len(checks)
    ):
        raise ValueError("Expected a unique list of built-in check names")
    return checks


Retention = Literal["never", "on-failure", "always"]


class Runtime(Model, hide_input_in_errors=True):
    image: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._/@:-]{0,254}$")
    cwd: str = "."
    cpus: float = Field(default=1, gt=0, le=4)
    memory_mb: int = Field(default=512, ge=64, le=4096)
    env: dict[str, str] = Field(default_factory=dict, max_length=32)
    timeout_seconds: int = Field(default=30, ge=1, le=300)

    @field_validator("cwd")
    @classmethod
    def relative(cls, v):
        if v != "." and (
            not re.fullmatch("[a-zA-Z0-9_./-]+", v)
            or set(v.split("/")) & {"", "..", ".", ".git"}
        ):
            raise ValueError("Expected a relative working directory")
        return v

    @field_validator("env")
    @classmethod
    def public_only(cls, values):
        for k, v in values.items():
            if (
                not re.fullmatch("[A-Z_][A-Z_0-9]*", k)
                or re.search("KEY|AUTH|TOKEN|SECRET|PASS|CREDENTIAL|COOKIE|HEADER", k)
                or not re.fullmatch(r"[a-zA-Z0-9 ./_:+-]{0,256}", v)
            ):
                raise ValueError(
                    "Only non-sensitive literal environment values allowed"
                )
        return values


class Job(Runtime, Command):
    name: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$")
    required: bool = True
    service: bool = False
    dependencies: Literal["python", "npm"] | None = None

    @model_validator(mode="after")
    def prepared(self):
        if self.dependencies and (self.env or self.service):
            raise ValueError("Prepared checks cannot override environment or network")
        if self.dependencies == "npm" and self.command not in (
            ["npm", "run", n] for n in ("test", "lint", "build")
        ):
            raise ValueError("Choose npm run test, lint or build explicitly")
        if self.image.startswith("factory-deps:") and not self.dependencies:
            raise ValueError("Declare dependencies for a prepared image")
        return self


class Application(Runtime):
    start: list[Text] = Field(min_length=1, max_length=128)
    ready_url: Text

    @model_validator(mode="after")
    def local(self):
        url = urlsplit(self.ready_url)
        if (
            not re.fullmatch(
                r"http://(127\.0\.0\.1|localhost):[0-9]{1,5}(/[a-zA-Z0-9_./-]*)?",
                self.ready_url,
            )
            or not url.port
        ):
            raise ValueError(
                "Readiness requires an HTTP loopback URL with an explicit port"
            )
        if self.start[0].startswith("-"):
            raise ValueError("Invalid application command")
        return self


class Browser(Runtime):
    image: str = Field(
        default="software-factory-browser:1.56",
        pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._/@:-]{0,254}$",
    )
    engine: Literal["chromium"] = "chromium"
    scenario: Text
    baseline: Text | None = None
    width: int = Field(default=1024, ge=320, le=2560)
    height: int = Field(default=720, ge=240, le=1600)
    headless: bool = True
    screenshots: Retention = "on-failure"
    tracing: Retention = "never"
    memory_mb: int = Field(default=1024, ge=64, le=4096)


class Data(Runtime, Command):
    cases: Text


class Integrity(Model):
    mode: Literal["report", "enforce"]
    check: Text


class Harness(Model, hide_input_in_errors=True):
    test_integrity: Integrity | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    capabilities: list[Literal["commands", "browser", "data"]] = Field(min_length=1)
    application: Application | None = None
    browser: Browser | None = None
    data: Data | None = None
    commands: list[Job] = Field(default_factory=list, max_length=16)
    retention: Retention = "on-failure"

    @model_validator(mode="after")
    def validate_settings(self):
        if policy := self.test_integrity:
            selected_jobs = [job for job in self.commands if job.name == policy.check]
            if len(selected_jobs) != 1:
                raise ValueError("Select exactly one pytest command")
            job = selected_jobs[0]
            prefix = PRESETS["pytest"]
            if (
                not job.required
                or job.service
                or job.command[: len(prefix)] != prefix
                or any(
                    not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_./]*", arg) or ".." in arg
                    for arg in job.command[len(prefix) :]
                )
                or any(key.startswith(("PYTEST", "PYTHON")) for key in job.env)
            ):
                raise ValueError(
                    "Test integrity requires a required single-process python -m pytest -p no:cacheprovider -q command"
                )
        selected = set(self.capabilities)
        if len(selected) != len(self.capabilities) or selected != {
            n for n in ("data", "browser", "commands") if getattr(self, n)
        }:
            raise ValueError("Capabilities must match their settings")
        if bool(self.browser or any(j.service for j in self.commands)) != bool(
            self.application
        ):
            raise ValueError("A browser or service check requires one application")
        if (
            self.browser
            and any(j.service for j in self.commands)
            and self.capabilities.index("commands") < self.capabilities.index("browser")
        ):
            raise ValueError("Run browser readiness before service commands")
        names = [j.name for j in self.commands]
        if len(set(names)) != len(names) or set(names) & {
            "browser",
            "data",
            "application",
            "readiness",
        }:
            raise ValueError("Duplicate or reserved command name")
        if (
            not self.browser
            and not self.data
            and not any(j.required for j in self.commands)
        ):
            raise ValueError("At least one required check is needed")
        return self

    _probe: Runtime = Runtime(image="python:3.12-slim")

    def runtimes(self):
        probe = (
            {"readiness": self._probe} if self.application and not self.browser else {}
        )

        return {
            **probe,
            **{
                k: v
                for k in ("application", "browser", "data")
                if (v := getattr(self, k))
            },
            **{j.name: j for j in self.commands},
        }

    @property
    def timeout_seconds(self):
        return sum(r.timeout_seconds for r in self.runtimes().values())

    @property
    def image(self):
        return next(iter(self.runtimes().values())).image


class Project(Model):
    name: Text


class Profile(Model, hide_input_in_errors=True):
    version: int = Field(ge=1, le=1)
    project: Project | None = None
    harness: Harness


def error_message(exc):
    # Legacy task and verification models also cross CLI and worker boundaries.
    if isinstance(exc, ValidationError):
        return "\n".join(
            f"{'.'.join(map(str, error['loc']))}: {error['msg']}"
            for error in exc.errors(include_input=False, include_context=False)
        )
    return str(exc)


def parse(raw: bytes):
    data = tomllib.loads(raw.decode())
    try:
        if "harness" in data or "version" in data:
            return Profile.model_validate(data).harness
        return Verification.model_validate(data)
    except ValidationError as exc:
        # Pydantic's structured errors retain raw inputs even with hidden text.
        raise ValueError(error_message(exc)) from None


def scenario_tests(source):
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        raise ValueError("Invalid browser scenario") from exc
    tests = [
        n
        for n in tree.body
        if isinstance(n, ast.FunctionDef) and n.name.startswith("test_")
    ]
    if len({test.name for test in tests}) != len(tests):
        raise ValueError("Duplicate browser test name")
    if any(
        isinstance(n, ast.AsyncFunctionDef) and n.name.startswith("test_")
        for n in tree.body
    ):
        raise ValueError("Browser tests must be synchronous")
    if not 1 <= len(tests) <= 16 or not any(
        isinstance(n, ast.Assert)
        and not isinstance(n.test, ast.Constant)
        or isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr.startswith(("to_", "not_to_"))
        for test in tests
        for n in ast.walk(test)
    ):
        raise ValueError(
            "Browser acceptance requires a synchronous test_ function with a behavioral assertion"
        )
    return [test.name for test in tests]


def inputs(profile, spec, repo, *, development=False, named=False):
    paths = {"acceptance.py": spec.tests} if isinstance(spec, Verification) else {}
    if isinstance(spec, Harness):
        if spec.browser:
            paths["acceptance.py"] = spec.browser.scenario
            if spec.browser.baseline:
                paths["approved.png"] = spec.browser.baseline
        if spec.data:
            paths["cases.json"] = spec.data.cases
    files = {"acceptance.py": b""}
    for dest, name in paths.items():
        path = (profile.parent / name).resolve(strict=True)
        if development and (
            not path.is_relative_to(repo) or ".git" in path.relative_to(repo).parts
        ):
            raise ValueError("Development inputs must be inside the snapshot")
        if not development and path.is_relative_to(repo):
            raise ValueError("Keep verification inputs outside the target repository")
        if (
            not path.is_file()
            or path.stat().st_size > 4_000_000
            or (dest == "acceptance.py" and path.suffix != ".py")
        ):
            raise ValueError(f"Invalid verification input: {dest}")
        files[dest] = path.read_bytes()
    if isinstance(spec, Harness) and spec.browser:
        scenario_tests(files["acceptance.py"])
    if "cases.json" in files:
        cases = json.loads(files["cases.json"])
        fields = {"input", "expected", "check_id"} if named else {"input", "expected"}
        if (
            not isinstance(cases, list)
            or not 1 <= len(cases) <= 32
            or not all(isinstance(case, dict) and set(case) == fields for case in cases)
        ):
            raise ValueError(
                "Expected 1–32 golden cases with fields: " + ", ".join(sorted(fields))
            )
    return files


def pin(run, spec):
    if not isinstance(spec, Harness):
        return
    for name, digest in run.report.get("extra_inputs", {}).items():
        if hashlib.sha256(safe_file(run.path, name).read_bytes()).hexdigest() != digest:
            raise ValueError("Verification input changed: " + name)
    resolve(spec, run.report.setdefault("runtime_images", {}))
    run.report["harness_version"] = version("software-factory")


def resolve(spec, ids):
    resolved = {}
    for name, runtime in spec.runtimes().items():
        try:
            reference = ids.get(name, runtime.image)
            if reference not in resolved:
                resolved[reference] = image_id(reference)
            identity = resolved[reference]
        except (subprocess.SubprocessError, FileNotFoundError) as exc:
            raise RuntimeError(
                f"Missing Docker image for {name}: {runtime.image}"
            ) from exc
        if identity != ids.setdefault(name, identity):
            raise ValueError("Runtime image mismatch")
        runtime.image = identity
