import hashlib
import json
import os
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path
from typing import Annotated, Literal

import typer

from .artifacts import Run, connect
from .models import Task, Verification
from .worker import drain
from .workspace import git

app = typer.Typer(pretty_exceptions_enable=False)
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
    queue_only: bool = False,
    out: Output = DEFAULT,
):
    """Submit committed HEAD and drain the queue unless --queue-only."""
    try:
        verification = verification or task.parent / "verification.toml"
        definition = Task.load(task)
        spec = Verification.load(verification)
        tests = (verification.parent / spec.tests).resolve(strict=True)
        if any(
            path.resolve().is_relative_to(repo) for path in (out, tests, verification)
        ):
            raise ValueError(
                "Keep verification and artifacts outside the target repository"
            )
        if not tests.is_file() or tests.suffix != ".py":
            raise ValueError("Expected a trusted pytest file")
        if (
            Path(git(repo, "rev-parse", "--show-toplevel").decode().strip()).resolve()
            != repo
        ):
            raise ValueError("Expected Git repository root")
        base = git(repo, "rev-parse", "HEAD").decode().strip()
        with closing(connect(out)) as db:
            record = Run(out, db)
            for name, file, dest in [
                ("task", task, "task.toml"),
                ("verification", verification, "verification.toml"),
                ("tests", tests, "acceptance.py"),
            ]:
                data = file.read_bytes()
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
