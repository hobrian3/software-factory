"""Repository-local maintenance. These reports never create improvement issues."""

import json
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

import typer

from .. import observations, workspace
from ..artifacts import connect
from . import rules

app = typer.Typer(help="Inspect immutable Git inputs without running project code.")
ERRORS = (
    OSError,
    ValueError,
    RuntimeError,
    subprocess.SubprocessError,
    sqlite3.Error,
    RecursionError,
)


def schema(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS cleanup_findings(owner TEXT,id TEXT,cause TEXT,body TEXT,status TEXT,PRIMARY KEY(owner,id))"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS cleanup_requests(owner TEXT,id TEXT,cause TEXT,body TEXT,status TEXT,run TEXT,approval TEXT,integration TEXT,PRIMARY KEY(owner,id))"
    )
    db.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS cleanup_active ON cleanup_requests(owner,cause) WHERE status NOT IN ('revoked','resolved','dismissed')"
    )
    db.execute("""CREATE TABLE IF NOT EXISTS maintenance_reports(
    owner TEXT,id TEXT,kind TEXT,result TEXT,PRIMARY KEY(owner,id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS maintenance_schedule(
    owner TEXT PRIMARY KEY,host TEXT,repository INTEGER,branch TEXT,last_scan INTEGER,revision TEXT,reason TEXT,attempts INTEGER DEFAULT 0,initialized INTEGER DEFAULT 0)""")
    db.execute("""CREATE TABLE IF NOT EXISTS maintenance_merges(
    owner TEXT,pr TEXT,covered INTEGER,PRIMARY KEY(owner,pr))""")


def store(db, result, kind):
    cleanup.capture(db, result)
    data = json.dumps(result, sort_keys=True)
    db.execute(
        "INSERT OR IGNORE INTO maintenance_reports VALUES(?,?,?,?)",
        (result["repository"], observations.digest((kind, data)), kind, data),
    )


def inspect_revision(repo, head, base=None):
    owner = observations.repository_id(repo)
    try:
        if not owner:
            raise ValueError
        head = workspace.revision(repo, head)
        target = workspace.revision(repo, base) if base else head
        config, digest = rules.policy(repo, target)
        if base:
            bases = workspace.git(
                repo, "merge-base", "--all", target, head
            ).splitlines()
            if len(bases) != 1:
                raise ValueError
            base = bases[0].decode()
        return dict(
            rules.compare(repo, owner, base, head, config, digest), target=target
        )
    except ERRORS:
        return dict(
            repository=owner,
            status="unverified",
            documentation="unverified",
            reason=["missing_history_policy_or_analysis"],
            findings=[],
        )


def show(result, as_json):
    if as_json:
        typer.echo(json.dumps(result, sort_keys=True))
    else:
        typer.echo(f"{result['status']} · {', '.join(result['reason'])}")
        if "pending" in result:
            typer.echo(
                f"Pending merges {result['pending']}, last scan {result['last_scan']}, revision {result['revision']}, next eligible {result['next_eligible']}"
            )
        for item in result["findings"]:
            typer.echo(
                f"{item['change']} {item['rule']} {item['path']}:{item['line']} {item['symbol']} {item.get('before', '')} {item.get('after', '')} {item['action']}"
            )
    if result["status"] == "failed":
        raise typer.Exit(1)
    if result["status"] == "unverified" and result.get("required", True):
        raise typer.Exit(2)


def run(repo, head, base, as_json):
    result = inspect_revision(repo.resolve(), head, base)
    if result.get("policy"):
        with closing(connect(observations.home())) as db, db:
            schema(db)
            store(db, result, "check" if base else "manual")
    show(result, as_json)


@app.command()
def check(
    base: str = typer.Option(...),
    head: str = typer.Option(...),
    repo: Path = Path("."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Compare HEAD to its unique merge base with BASE using BASE policy."""
    run(repo, head, base, as_json)


@app.command()
def assess(
    revision: str = typer.Option(...),
    repo: Path = Path("."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Assess one immutable revision without changing the automatic checkpoint."""
    run(repo, revision, None, as_json)


@app.command()
def status(
    repo: Path = Path("."),
    retry: bool = typer.Option(
        False,
        "--retry",
        help="Reset exhausted automatic scan retries without advancing the checkpoint.",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Inspect the private scan checkpoint and recent repository findings."""
    from .schedule import summary

    owner = observations.repository_id(repo.resolve())
    if not owner:
        raise typer.BadParameter("Select a Git checkout")
    with closing(connect(observations.home())) as db:
        schema(db)
        if retry:
            with db:
                db.execute(
                    "UPDATE maintenance_schedule SET attempts=0,reason='retry_requested' WHERE owner=? AND reason='retry_limit'",
                    (owner,),
                )
        show(summary(db, owner), as_json)


def approved(root, base, expected):
    config, digest = rules.policy(root, base)
    if digest != expected:
        raise ValueError("Renew maintenance policy approval")
    return config


def candidate(root, base, selection, result):
    owner, digest = selection
    config = approved(root, base, digest)
    head = workspace.git(root, "write-tree").decode().strip()
    try:
        evidence = rules.compare(root, owner, base, head, config, digest)
    except ERRORS:
        evidence = dict(
            repository=owner,
            base=base,
            head=head,
            policy=digest,
            version=rules.VERSION,
            status="unverified",
            documentation="unverified",
            reason=["analysis_unavailable"],
            findings=[],
            required=config.enforce,
            guides=[],
        )
    result["maintenance"] = evidence
    if result["status"] == "passed":
        if evidence["status"] == "unverified" and config.enforce:
            raise RuntimeError(
                "Required maintenance analysis unavailable. Inspect limits and inputs."
            )
        if evidence["status"] == "failed":
            actions = [
                f"{x['rule']} {x['path']}:{x['line']} {x['action']}"
                for x in evidence["findings"]
                if x["rule"] in config.enforce
                and x["change"] in ("introduced", "worsened")
            ]
            result.update(status="failed", output="\n".join(actions[:10]))
    return evidence


from . import cleanup as cleanup  # noqa: E402
