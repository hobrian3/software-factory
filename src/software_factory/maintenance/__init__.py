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
    db.execute(
        "CREATE TABLE IF NOT EXISTS maintenance_poll(owner TEXT PRIMARY KEY, observed INTEGER, policy TEXT)"
    )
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
    return observations.digest((kind, data))


def integrity_failure(db, report, result):
    evidence = result["test_integrity"]
    if evidence["decision"] != "failed":
        return
    owner, policy = report["maintenance_selection"]
    with db:
        schema(db)
        store(
            db,
            dict(
                repository=owner,
                policy=policy,
                status="reported",
                reason=["lost_passing_tests"],
                head=evidence["candidate_sha256"],
                base=evidence["base_commit"],
                run=evidence["run_id"],
                attempt=evidence["attempt"],
                findings=[
                    dict(
                        rule="TEST_LOST",
                        source="runtime",
                        severity="critical",
                        path="verification.json",
                        run=evidence["run_id"],
                        attempt=evidence["attempt"],
                        line=1,
                        symbol=evidence["check"],
                        change="introduced",
                        reason="lost_passing_tests",
                        after=cleanup.digest(evidence["lost"]),
                        affected=evidence["affected"],
                        action="Inspect missing identities and restore passing coverage before delivery.",
                    )
                ],
            ),
            "integrity",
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
                f"Findings {result['total']} from offset {result['offset']}. Pending merges {result['pending']}, last scan {result['last_scan']}, revision {result['revision']}, next eligible {result['next_eligible']}"
            )
        if result.get("latest_automatic"):
            typer.echo(
                "Latest automatic assessment "
                + json.dumps(result["latest_automatic"], sort_keys=True)
            )
        for item in result["findings"]:
            typer.echo(
                f"{item['change']} {item['rule']} {item['path']}:{item['line']} {item['symbol']} {item.get('before', '')} {item.get('after', '')} {item['action']}"
            )
    if result["status"] == "failed":
        raise typer.Exit(1)
    if result["status"] == "unverified" and result.get("required", True):
        raise typer.Exit(2)


def reviewed(db, repo, root, path, result, trigger, valid=None):
    from ..issue_delivery import Hold
    from .judgment import review

    try:
        receipt = review(db, repo, root, path, result, trigger, valid)
        result["findings"].extend(receipt["findings"])
        result["review"] = {k: v for k, v in receipt.items() if k != "findings"}
        if receipt["verdict"] != "insufficient_evidence":
            return
    except (*ERRORS, Hold, KeyError, TypeError):
        pass
    result["reason"].append(
        "review_unverified_check_permission_budget_and_prior_attempt"
    )
    result["review_status"] = "unverified"


def run(repo, head, base, as_json, release=None, review_policy=None):
    result = inspect_revision(repo.resolve(), head, base)
    if result.get("policy"):
        with closing(connect(observations.home())) as db, db:
            schema(db)
            if release:
                result["release"] = release
                result["tree"] = (
                    workspace.git(repo, "rev-parse", result["head"] + "^{tree}")
                    .decode()
                    .strip()
                )
                if review_policy and result["status"] != "unverified":
                    reviewed(db, repo, repo, review_policy, result, "release")
            result["scan_id"] = store(
                db, result, "release" if release else "check" if base else "manual"
            )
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
def release(
    version: str,
    revision: str = typer.Option(...),
    repo: Path = Path("."),
    review_policy: Path | None = None,
    as_json: bool = typer.Option(False, "--json"),
):
    """Dry-run a pinned pre-release assessment. Only --review-policy permits a reviewer call."""
    run(repo.resolve(), revision, None, as_json, version, review_policy)


@app.command()
def status(
    repo: Path = Path("."),
    scan: str | None = typer.Option(
        None, help="Page through one immutable report by scan ID."
    ),
    offset: int = typer.Option(0, min=0),
    limit: int = typer.Option(20, min=1, max=100),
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
        if scan:
            row = db.execute(
                "SELECT result FROM maintenance_reports WHERE owner=? AND id=?",
                (owner, scan),
            ).fetchone()
            if not row or retry:
                raise typer.BadParameter(
                    "Select a saved scan in this checkout without --retry"
                )
            data = json.loads(row[0])
            data.setdefault("status", "reported")
            data.setdefault("reason", ["saved_evidence"])
            items = data["findings"]
            data.update(
                scan_id=scan,
                total=len(items),
                offset=offset,
                findings=items[offset : offset + limit],
                required=False,
            )
            return show(data, as_json)
        if retry:
            with db:
                db.execute(
                    "UPDATE maintenance_schedule SET attempts=0,reason='retry_requested' WHERE owner=? AND reason='retry_limit'",
                    (owner,),
                )
        result = summary(db, owner, offset, limit)
        try:
            result["checkout_policy"] = rules.policy(repo, "HEAD")[1]
        except ERRORS:
            result["checkout_policy"] = None
        show(result, as_json)


def approved(root, base, expected):
    config, digest = rules.policy(root, base)
    if digest != expected:
        raise ValueError("Renew maintenance policy approval")
    return config


def candidate(root, base, selection, result, *, version=rules.VERSION):
    if version not in (1, rules.VERSION):
        raise ValueError("Unsupported maintenance evidence version")
    owner, digest = selection
    config = approved(root, base, digest)
    head = workspace.git(root, "write-tree").decode().strip()
    try:
        evidence = rules.compare(root, owner, base, head, config, digest, version)
    except ERRORS:
        evidence = dict(
            repository=owner,
            base=base,
            head=head,
            policy=digest,
            version=version,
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
from . import comparison as comparison  # noqa: E402
