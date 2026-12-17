import os
import sys
from importlib.metadata import version
from pathlib import Path

import typer

skills = typer.Typer(help="Manage shared Codex skills in ~/.agents/skills.")
NAMES = (
    "factory-create-task",
    "factory-onboard-repo",
    "factory-review",
    "factory-run",
    "factory-self-improve",
    "factory-triage",
)


def _manage(action: str):
    module = Path(__file__).resolve()
    source = (
        module.parents[2] / ".agents/skills"
        if module.parents[1].name == "src"
        else Path(sys.prefix) / "skills"
    )
    destination = Path.home() / ".agents/skills"
    typer.echo("Packaged skills " + version("software-factory"))
    failed = False
    for name in NAMES:
        target = source / name
        link = destination / name
        try:
            if action != "uninstall" and not (target / "SKILL.md").is_file():
                typer.echo(f"{name} missing from package", err=True)
                failed = True
                continue
            if link.is_symlink() and os.readlink(link) == str(target):
                status = "installed"
                if action == "uninstall":
                    link.unlink()
                    status = "uninstalled"
            elif os.path.lexists(link):
                status = "conflict"
            elif action in ("install", "sync"):
                destination.mkdir(parents=True, exist_ok=True)
                link.symlink_to(target, target_is_directory=True)
                status = "installed"
            else:
                status = "available"
        except FileExistsError:
            status = "conflict"
        except OSError as exc:
            typer.echo(f"{name} error: {exc}", err=True)
            failed = True
            continue
        typer.echo(f"{name} {status}")
        if action == "install" and status == "conflict":
            failed = True
    if failed:
        raise typer.Exit(1)


@skills.command()
def install():
    """Link packaged skills without replacing existing entries."""
    _manage("install")


@skills.command("list")
def list_skills():
    """Show the installation status of each packaged skill."""
    _manage("list")


@skills.command()
def uninstall():
    """Remove only links pointing directly to this factory's skills."""
    _manage("uninstall")


@skills.command()
def sync():
    """Restore missing links and leave custom entries untouched."""
    _manage("sync")
