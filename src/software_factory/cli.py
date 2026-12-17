import hashlib
import json
import os
import sqlite3
import subprocess
import tarfile
import tomllib
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated
from uuid import uuid4

import typer

from .agents import LIVE_AGENTS
from .artifacts import Run, connect, now, write
from .discovery import discover
from .execution.worker import drain
from .metrics import breakdown
from .models import Task, Verification
from .replay import bundle, reverify
from .skills import skills
from .workspace import git, safe_file

app = typer.Typer(pretty_exceptions_enable=False)
app.add_typer(skills, name="skills")
bundles = typer.Typer(help="Export and validate execution bundles.")
app.add_typer(bundles, name="bundle")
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
    agent: str | None = None,
    demo: bool = typer.Option(
        False, "--demo", help="Testing only. Use numbered fixture proposals."
    ),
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
        if demo and agent:
            raise ValueError("Choose either --demo or a live --agent")
        if not demo:
            agent = agent or os.getenv("FACTORY_AGENT")
            if agent not in LIVE_AGENTS:
                raise ValueError(
                    "Configure --agent codex or FACTORY_AGENT=codex. Use --demo for testing."
                )
            if fixtures:
                raise ValueError("--fixtures requires --demo")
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
                agent="scripted" if demo else agent,
                execution_type="scripted" if demo else "live",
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
        replays = (json.loads(p.read_text()) for p in (out / "replays").glob("*.json"))
        typer.echo(json.dumps(breakdown(reports, replays), indent=2))


@app.command()
def inspect(run_id: str, out: Output = DEFAULT):
    """Print a run report as JSON."""
    with closing(connect(out)) as db:
        try:
            typer.echo(json.dumps(Run.load(out, db, run_id).report, indent=2))
        except ValueError as exc:
            raise typer.BadParameter(str(exc)) from exc


def read_run(out, run_id):
    with closing(
        sqlite3.connect(
            (out / "tasks.sqlite3").resolve().as_uri() + "?mode=ro", uri=True
        )
    ) as db:
        return Run.load(out, db, run_id)


@contextmanager
def operation(name):
    try:
        yield
    except (
        OSError,
        RuntimeError,
        ValueError,
        sqlite3.Error,
        subprocess.SubprocessError,
        tarfile.TarError,
        KeyError,
        TypeError,
    ) as exc:
        typer.echo(f"{name} unavailable: {str(exc)[:500]}", err=True)
        raise typer.Exit(2) from exc


@bundles.command("create")
def create_bundle(
    run_id: str,
    out: Output = DEFAULT,
    output: Path | None = None,
    portable: bool = False,
    include_image: bool = False,
):
    """Create a read-only archive. Never overwrite an existing destination."""
    with operation("Bundle"):
        run = read_run(out, run_id)
        result = bundle.create(
            run, output or Path(run.path.name + ".tar"), portable, include_image
        )
        typer.echo(json.dumps(result))


@bundles.command("inspect")
def inspect_bundle(path: Path):
    """Inspect validated metadata without loading images or executing code."""
    with operation("Bundle"), TemporaryDirectory() as tmp:
        m, digest = bundle.unpack(path, Path(tmp))
        typer.echo(json.dumps(dict(sha256=digest, manifest=m.model_dump()), indent=2))


@bundles.command("verify")
def verify_bundle(path: Path, sha256: str | None = None, repo: Path | None = None):
    """Check integrity and list dependencies without executing imported code."""
    with operation("Bundle"), TemporaryDirectory() as tmp:
        folder = Path(tmp)
        m, digest = bundle.unpack(path, folder, sha256)
        missing = []
        if m.mode == "lightweight" and repo is None:
            missing.append("repository containing " + m.base_commit)
        else:
            bundle.reconstruct(m, folder, repo)
        if m.environment != bundle.environment() or m.controller != bundle.controller():
            missing.append("matching verifier environment")
        if "image.tar" not in m.artifacts and not bundle.available(m.image_id):
            missing.append(m.image_id)
        typer.echo(
            json.dumps(
                dict(
                    sha256=digest,
                    integrity="verified",
                    missing=missing,
                    image_included="image.tar" in m.artifacts,
                    expected_digest_checked=bool(sha256),
                )
            )
        )
    if missing:
        raise typer.Exit(1)


@app.command()
def replay(
    run_id: Annotated[str | None, typer.Argument()] = None,
    out: Output = DEFAULT,
    archive: Annotated[Path | None, typer.Option("--bundle")] = None,
    repo: Path | None = None,
    sha256: str | None = None,
):
    """Reverify a run or a bundle without invoking any coding agent."""
    if bool(run_id) == bool(archive) or (not archive and (repo or sha256)):
        raise typer.BadParameter(
            "Choose RUN_ID or --bundle PATH [--repo PATH] [--sha256 DIGEST]"
        )
    with operation("Replay"):
        result = {
            "execution_type": "replay",
            "finished": now(),
            "status": "unavailable",
        }
        try:
            if archive:
                result = bundle.replay_bundle(archive, repo, sha256)
            else:
                result = reverify(read_run(out, run_id))
        finally:
            directory = out / "replays"
            directory.mkdir(parents=True, mode=0o700, exist_ok=True)
            write(directory / (uuid4().hex + ".json"), result)
    typer.echo(json.dumps(result, indent=2))
    if not result["matches"] or result["replayed"]["status"] != "passed":
        raise typer.Exit(1)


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
