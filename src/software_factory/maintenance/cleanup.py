"""Local operator approval and queue bridge. Findings never grant write access."""

import json
import tomllib
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import typer

from .. import github, observations, workspace
from ..artifacts import Run, connect, now
from ..harness.config import Harness, inputs, parse, resolve
from ..models import Task
from . import ERRORS, app, rules, schema
from .operations import Plan, apply, derive, protect_decisions, require, sha


def digest(data):
    return sha(json.dumps(data, sort_keys=True).encode())


def capture(db, result):
    for finding in result["findings"]:
        if finding["change"] in ("resolved", "pre_existing"):
            continue
        cause = digest([finding[k] for k in ("rule", "path", "symbol")])
        identity = digest(
            [cause, result["policy"], finding.get("after"), finding.get("retained")]
        )
        db.execute(
            "UPDATE cleanup_findings SET status='superseded' WHERE owner=? AND cause=? AND id!=? AND status='observed'",
            (result["repository"], cause, identity),
        )
        db.execute(
            """INSERT INTO cleanup_findings VALUES(?,?,?,?,?)
            ON CONFLICT(owner,id) DO UPDATE SET body=excluded.body,status='observed'
            WHERE cleanup_findings.status IN ('resolved','superseded','observed')""",
            (
                result["repository"],
                identity,
                cause,
                json.dumps(
                    dict(finding, revision=result["head"], policy=result["policy"])
                ),
                "observed",
            ),
        )


def private(repo, path):
    from ..issue_delivery import external

    external(repo, path.absolute())
    raw = github.read_private(path)
    require(raw, "Missing private operator input")
    return raw


def profile(repo, path):
    raw = private(repo, path).encode()
    spec = parse(raw)
    require(
        isinstance(spec, Harness)
        and spec.data
        and not spec.browser
        and spec.test_integrity
        and spec.test_integrity.mode == "enforce"
        and len(spec.commands) == 1
        and spec.commands[0].command
        == ["python", "-m", "pytest", "-p", "no:cacheprovider", "-q"],
        "Use independent data acceptance and one enforced pytest command",
    )
    private(repo, path.parent / spec.data.cases)
    files = inputs(path, spec, repo)
    images = {}
    resolve(spec, images)
    return (
        raw,
        files,
        dict(
            profile=sha(raw),
            cases=sha(files["cases.json"]),
            images=images,
            command=spec.commands[0].command,
            mode="enforce",
        ),
    )


def check_branch(repo, branch):
    workspace.git(repo, "check-ref-format", "--branch", branch)
    return workspace.revision(repo, "refs/heads/" + branch)


def propose(repo, plan_path, verification, fixtures, reviewer, finding, repair=False):
    from .links import plan_for

    raw = private(repo, plan_path)
    settings = tomllib.loads(raw)
    plan = (
        plan_for(repo, raw, observations.repository_id(repo), finding)
        if repair
        else Plan.model_validate(settings)
    )
    base = check_branch(repo, plan.branch)
    require(workspace.revision(repo) == base, "Select the integrated branch at HEAD")
    require(
        reviewer in ("codex", "copilot", "scripted"), "Select a reviewer explicitly"
    )
    require(
        bool(fixtures) == (reviewer == "scripted"),
        "Only scripted review uses a private fixture directory",
    )
    review_hash = sha(private(repo, fixtures / "1.json").encode()) if fixtures else None
    target, proof = derive(repo, base, plan)
    with TemporaryDirectory() as tmp:
        root = Path(tmp) / "source"
        workspace.snapshot(repo, root, base)
        patch = apply(root, plan, target)
        tree = workspace.git(root, "write-tree").decode().strip()
        assessment = rules.compare(
            root,
            observations.repository_id(repo),
            base,
            tree,
            rules.policy(repo, base)[0],
            proof["policy"],
        )
        require(
            assessment["status"] == "reported"
            and not any(
                f["rule"].startswith("DOC_")
                and f["change"] in ("introduced", "worsened")
                for f in assessment["findings"]
            ),
            "Fix new documentation or code findings first",
        )
        if finding:
            require(
                finding["policy"] == proof["policy"] and finding["path"] == plan.path,
                "Finding policy or scope mismatch",
            )
            require(
                any(
                    f["change"] == "resolved"
                    and all(
                        f.get(k) == finding.get(k)
                        for k in ("rule", "path", "symbol", "after", "retained")
                    )
                    for f in assessment["findings"]
                ),
                "Targeted finding still present",
            )
    _, _, checks = profile(repo, verification)
    return dict(
        **(
            {
                "move_policy": str(plan_path.absolute()),
                "move_digest": digest(raw),
                "destination": {
                    k: settings.get("draft_" + k)
                    for k in ("repository_id", "host", "target")
                },
            }
            if repair
            else {}
        ),
        version=1,
        owner=observations.repository_id(repo),
        base=base,
        base_tree=workspace.git(repo, "rev-parse", base + "^{tree}").decode().strip(),
        tree=tree,
        plan=plan.model_dump(),
        checks=checks,
        proof=proof,
        patch=patch.decode(),
        patch_sha256=sha(patch),
        finding=finding,
        reviewer=reviewer,
        review_hash=review_hash,
        verification=str(verification.absolute()),
        fixtures=str(fixtures.absolute()) if fixtures else None,
    )


def retirements(data):
    return [item["id"] + "=" + item["sha256"] for item in data["proof"]["removed"]]


def recheck(db, repo, data):
    if "move_policy" in data:
        from .links import plan_for

        raw = private(repo, Path(data["move_policy"]))
        require(
            digest(raw) == data["move_digest"]
            and plan_for(repo, raw, data["owner"], data["finding"]).model_dump()
            == data["plan"],
            "Link authority changed",
        )
    if data["finding_id"]:
        require(
            db.execute(
                "SELECT 1 FROM cleanup_findings WHERE owner=? AND id=? AND status='observed'",
                (data["owner"], data["finding_id"]),
            ).fetchone(),
            "Finding no longer active",
        )
    plan = Plan.model_validate(data["plan"])
    require(
        observations.repository_id(repo) == data["owner"]
        and check_branch(repo, plan.branch) == workspace.revision(repo) == data["base"],
        "Stale cleanup base or repository",
    )
    protect_decisions(rules.policy(repo, data["base"])[0], plan.path)
    raw, files, checks = profile(repo, Path(data["verification"]))
    require(checks == data["checks"], "Verification changed")
    if data["fixtures"]:
        require(
            sha(private(repo, Path(data["fixtures"]) / "1.json").encode())
            == data["review_hash"],
            "Review fixture changed",
        )
    return raw, files


def enqueue(db, out, repo, key, data):
    raw, files = recheck(db, repo, data)
    plan = data["plan"]
    task = dict(
        id="cleanup-" + key[:12],
        title="Local maintenance",
        description="Check the exact structural cleanup against the retained behavior. No publication.",
        allowed_paths=[plan["path"]],
        acceptance_criteria=[plan["preserve"]],
    )
    content = "".join(f"{k}={json.dumps(v)}\n" for k, v in task.items()).encode()
    Task.model_validate(tomllib.loads(content.decode()))
    run = Run(out, db)
    with db:
        require(
            db.execute(
                "UPDATE cleanup_requests SET status='queued',run=? WHERE owner=? AND id=? AND status='approved' AND run IS NULL",
                (run.path.name, data["owner"], key),
            ).rowcount,
            "Already queued or no longer approved",
        )
        run.enqueue(
            content,
            raw,
            files["acceptance.py"],
            extra_inputs={"cases.json": files["cases.json"]},
            cleanup=key,
            repo=str(repo),
            base_commit=data["base"],
            task_id=task["id"],
            agent="cleanup",
            execution_type="maintenance",
            max_retries=0,
            run_timeout_seconds=600,
            review_agent=data["reviewer"],
            review_fixtures=data["fixtures"],
            review_mode="enforced",
            runtime_images=data["checks"]["images"],
        )
    return run.path.name


def handle(db, out, repo, action, key, plan, verification, fixtures, reviewer, retire):
    owner = observations.repository_id(repo)
    require(owner, "Use a Git checkout")
    schema(db)
    if action == "list":
        return dict(
            observations=[
                dict(id=i, status=status, **json.loads(body))
                for i, status, body in db.execute(
                    "SELECT id,status,body FROM cleanup_findings WHERE owner=? ORDER BY rowid DESC LIMIT 100",
                    (owner,),
                )
            ],
            proposals=[
                dict(id=i, status=status, run=run)
                for i, status, run in db.execute(
                    "SELECT id,status,run FROM cleanup_requests WHERE owner=? ORDER BY rowid DESC LIMIT 100",
                    (owner,),
                )
            ],
        )
    if action in ("propose", "repair-link"):
        require(plan and verification, "Supply --plan and --verification")
        finding = None
        if key:
            row = db.execute(
                "SELECT body FROM cleanup_findings WHERE owner=? AND id=? AND status='observed'",
                (owner, key),
            ).fetchone()
            require(row, "Missing or dismissed finding")
            finding = json.loads(row[0])
            require(
                finding["rule"] not in ("PACKAGE_REVIEW", "COMPAT_NOTE"),
                "Requires a supported migration and clean-install evidence",
            )
        data = propose(
            repo,
            plan,
            verification,
            fixtures,
            reviewer,
            finding,
            action == "repair-link",
        )
        data["finding_id"] = key
        key = digest(data)
        cause = digest(
            [
                data["base"],
                data["plan"]["path"],
                data["finding_id"] or data["patch_sha256"],
            ]
        )
        with db:
            db.execute(
                "INSERT OR IGNORE INTO cleanup_requests(owner,id,cause,body,status) VALUES(?,?,?,?,'proposed')",
                (owner, key, cause, json.dumps(data)),
            )
        action = "inspect"
    row = db.execute(
        "SELECT body,status,run,approval FROM cleanup_requests WHERE owner=? AND id=?",
        (owner, key),
    ).fetchone()
    if not row and action == "dismiss":
        with db:
            require(
                db.execute(
                    "UPDATE cleanup_findings SET status='dismissed' WHERE owner=? AND id=?",
                    (owner, key),
                ).rowcount,
                "Unknown finding",
            )
        return dict(id=key, status="dismissed")
    require(row, "Unknown proposal or conflicting request for this edit")
    body, status, run, approval = row
    data = json.loads(body)
    require(digest(data) == key, "Corrupt proposal")
    if action == "inspect":
        return dict(
            id=key,
            status=status,
            run=run,
            approval=json.loads(approval) if approval else None,
            integration=db.execute(
                "SELECT integration FROM cleanup_requests WHERE owner=? AND id=?",
                (owner, key),
            ).fetchone()[0],
            proposal=data,
        )
    if action == "draft":
        from ..execution.drafts import cleanup_draft

        require(
            status == "queued" and data.get("move_policy"),
            "Draft requires a verified authorized rename repair",
        )
        return cleanup_draft(Run.load(out, db, run), key)
    if action == "queue":
        return dict(run=enqueue(db, out, repo, key, data))
    if action == "approve":
        require(status == "proposed", "Approve only a fresh proposal")
        recheck(db, repo, data)
        required = retirements(data)
        require(
            sorted(retire or []) == sorted(required),
            "Approve each exact retirement with --retire NODEID=SHA256",
        )
        approval = json.dumps(dict(approved=now(), digest=key, retire=required))
        target = "approved"
    elif action == "dismiss" and status == "proposed":
        target = "dismissed"
    elif action == "revoke" and status in ("approved", "queued"):
        target = "revoked"
    elif action == "resolve" and status == "queued":
        from .delivery import integrated

        head = integrated(Run.load(out, db, run), repo, data)
        target = "resolved"
    else:
        raise ValueError("Invalid cleanup transition")
    with db:
        require(
            db.execute(
                "UPDATE cleanup_requests SET status=?,approval=? WHERE owner=? AND id=? AND status=?",
                (target, approval, owner, key, status),
            ).rowcount,
            "Proposal state changed",
        )
        if target == "resolved":
            db.execute(
                "UPDATE cleanup_requests SET integration=? WHERE owner=? AND id=?",
                (head, owner, key),
            )
            db.execute(
                "UPDATE cleanup_findings SET status='resolved' WHERE owner=? AND id=?",
                (owner, data.get("finding_id")),
            )
    return dict(id=key, status=target)


@app.command()
def cleanup(
    action: str,
    key: str | None = typer.Argument(None),
    repo: Path = Path("."),
    plan: Path | None = None,
    verification: Path | None = None,
    fixtures: Path | None = None,
    reviewer: str | None = None,
    retire: list[str] | None = typer.Option(None, "--retire"),
):
    """List, propose, repair-link, inspect, dismiss, approve, revoke, queue, draft or resolve. Draft publishes an approved link repair only."""
    from ..issue_delivery import Hold, external

    try:
        repo = repo.resolve()
        out = observations.home().resolve()
        external(repo, out)
        with closing(connect(out)) as db:
            result = handle(
                db,
                out,
                repo,
                action,
                key,
                plan,
                verification,
                fixtures,
                reviewer,
                retire,
            )
        typer.echo(json.dumps(result, sort_keys=True))
    except (*ERRORS, Hold, SyntaxError) as exc:
        raise typer.BadParameter(
            str(exc)
            if type(exc) is ValueError
            else "Check private inputs, supported operation, Git base and Docker images"
        ) from None
