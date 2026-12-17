import hashlib
import json
import os
import sqlite3
import subprocess
import tomllib
from contextlib import closing
from pathlib import Path
from typing import Annotated, Literal

import typer

from .artifacts import Run, connect
from .discovery import discover
from .metrics import summarize
from .models import Task, Verification
from .skills import skills
from .worker import drain
from .workspace import git, safe_file

app = typer.Typer(pretty_exceptions_enable=False)
app.add_typer(skills, name="skills")
DEFAULT = (
    Path(os.getenv("XDG_STATE_HOME", Path.home() / ".local/state")) / "software-factory"
)
Output = Annotated[
    Path,
    typer.Option(
        "--out",
        envvar="FACTORY_HOME",
        resolve_path=True,
        help="Private SQLite and artifact directory",
    ),
]


@app.callback()
def factory():
    """Generate and independently verify a local Git patch."""


def outcome(run: Run):
    state = run.report["status"]
    typer.echo(
        f"{state} after {len(run.report['attempts'])} attempt(s). Artifacts in {run.path}"
    )
    if "error" in run.report:
        typer.echo(run.report["error"], err=True)
    if state == "blocked":
        raise typer.Exit(3)
    if state == "failed":
        raise typer.Exit(1)


def revision(repo: Path) -> str:
    if (
        Path(git(repo, "rev-parse", "--show-toplevel").decode().strip()).resolve()
        != repo
    ):
        raise ValueError("Expected Git repository root")
    return git(repo, "rev-parse", "HEAD").decode().strip()


@app.command()
def run(
    repo: Path = typer.Option(..., exists=True, resolve_path=True, file_okay=False),
    task: Path = typer.Option(..., exists=True, dir_okay=False),
    verification: Path | None = None,
    agent: Literal["mock", "codex"] = "mock",
    fixtures: Path | None = None,
    max_retries: int = typer.Option(2, min=0, max=10),
    timeout: int = typer.Option(900, min=1, max=86400),
    agent_timeout: int = typer.Option(300, min=1, max=3600),
    include_project_checks: bool = typer.Option(
        False,
        "--project-checks",
        help="Append reviewed check presets from .factory/config.toml",
    ),
    queue_only: bool = False,
    out: Output = DEFAULT,
):
    """Submit committed HEAD and drain the queue unless --queue-only."""
    try:
        verification = verification or task.parent / "verification.toml"
        definition = Task.load(task)
        policy = verification.read_bytes()
        if include_project_checks:
            names = project_checks(repo)
            if not names:
                raise ValueError("No project checks configured")
            for name in names:
                policy += f'\n[[checks]]\nname = "{name}"\ncommand = {json.dumps(PRESETS[name])}\n'.encode()
        spec = Verification.model_validate(tomllib.loads(policy.decode()))
        tests = (verification.parent / spec.tests).resolve(strict=True)
        if any(
            path.resolve().is_relative_to(repo) for path in (out, tests, verification)
        ):
            raise ValueError(
                "Keep verification and artifacts outside the target repository"
            )
        if not tests.is_file() or tests.suffix != ".py":
            raise ValueError("Expected a trusted pytest file")
        base = revision(repo)
        with closing(connect(out)) as db:
            record = Run(out, db)
            for name, file, dest in [
                ("task", task, "task.toml"),
                ("verification", verification, "verification.toml"),
                ("tests", tests, "acceptance.py"),
            ]:
                data = policy if name == "verification" else file.read_bytes()
                (record.path / dest).write_bytes(data)
                record.report[name + "_sha256"] = hashlib.sha256(data).hexdigest()
            record.transition(
                "queued",
                repo=str(repo),
                task_id=definition.id,
                base_commit=base,
                agent=agent,
                fixtures=str((fixtures or task.parent / "fixtures").resolve()),
                max_retries=max_retries,
                run_timeout_seconds=timeout,
                agent_timeout_seconds=agent_timeout,
            )
            typer.echo(f"Queued {record.path.name} at committed HEAD {base}")
            if not queue_only:
                drain(out, db)
            outcome(Run.load(out, db, record.path.name))
    except (ValueError, OSError, sqlite3.Error, subprocess.SubprocessError) as exc:
        raise typer.BadParameter(str(exc)) from exc


@app.command()
def status(
    out: Output = DEFAULT,
    as_json: Annotated[
        bool, typer.Option("--json", help="Print run summaries as JSON.")
    ] = False,
):
    """List local runs, newest first."""
    with closing(connect(out)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("""SELECT id AS run_id, status,
            json_extract(report, '$.task_id') AS task_id,
            coalesce(json_array_length(report, '$.attempts'), 0) AS attempt_count
            FROM tasks ORDER BY rowid DESC""")
        if as_json:
            typer.echo(json.dumps([dict(row) for row in rows]))
            return
        typer.echo("RUN ID                            STATUS    TASK")
        for key, state, task, _ in rows:
            typer.echo(f"{key}  {state:9} {task}")


@app.command()
def metrics(out: Output = DEFAULT):
    """Aggregate observed runs in this queue as JSON."""
    with closing(connect(out)) as db:
        reports = (json.loads(row[0]) for row in db.execute("SELECT report FROM tasks"))
        typer.echo(json.dumps(summarize(reports), indent=2))


@app.command()
def inspect(run_id: str, out: Output = DEFAULT):
    """Print a run report as JSON."""
    with closing(connect(out)) as db:
        try:
            typer.echo(json.dumps(Run.load(out, db, run_id).report, indent=2))
        except ValueError as exc:
            raise typer.BadParameter(str(exc)) from exc


@app.command()
def resume(
    run_id: str,
    out: Output = DEFAULT,
    timeout: int | None = typer.Option(None, min=1, max=86400),
):
    """Resume a blocked run from its last completed attempt."""
    with closing(connect(out)) as db:
        try:
            drain(out, db, run_id, timeout)
            outcome(Run.load(out, db, run_id))
        except ValueError as exc:
            raise typer.BadParameter(str(exc)) from exc


@app.command()
def worker(out: Output = DEFAULT):
    """Drain queued tasks in order and exit."""
    with closing(connect(out)) as db:
        drain(out, db)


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
    data = tomllib.loads(config.read_text())
    checks = data.get("checks")
    if (
        set(data) != {"checks"}
        or not isinstance(checks, list)
        or any(not isinstance(name, str) or name not in PRESETS for name in checks)
        or len(set(checks)) != len(checks)
    ):
        raise ValueError("Expected a unique list of built-in check names")
    return checks


@app.command()
def onboard(
    repo: Path = typer.Option(..., exists=True, resolve_path=True, file_okay=False),
    write: bool = False,
):
    """Inspect local metadata. With --write create a reviewable project config."""
    try:
        head = revision(repo)
        info = discover(repo)
        config = safe_file(repo, ".factory/config.toml")
        if write:
            config.parent.mkdir(exist_ok=True)
            with config.open("x") as f:
                print("checks = " + json.dumps(info["suggested_checks"]), file=f)
        checks = project_checks(repo) if config.exists() else info["suggested_checks"]
        info.update(
            head=head,
            configured=config.exists(),
            commands={name: PRESETS[name] for name in checks},
        )
        typer.echo(json.dumps(info, indent=2))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise typer.BadParameter(str(exc)) from exc
