"""Local operator workflow. Observations never dispatch work."""

import fcntl
import hashlib
import json
import re
import sqlite3
import subprocess
import tomllib
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import typer

from . import github, updates, verification, workspace
from . import observations as obs
from .artifacts import Run, connect
from .harness.config import error_message, inputs
from .models import Task, Verification
from .verification.engine import image_id

app = typer.Typer(
    help="Inspect private operational history and authorize bounded improvements."
)


@app.callback()
def setup(
    ctx: typer.Context,
    out: Path | None = typer.Option(None, "--out", envvar="FACTORY_HOME"),
    as_json: bool = typer.Option(False, "--json"),
):
    root = out or obs.home()
    if not root.is_absolute():
        raise typer.BadParameter("Use an absolute private state home")
    ctx.with_resource(errors())
    db = ctx.with_resource(closing(connect(root.resolve())))
    obs.schema(db)
    db.execute(
        "CREATE TABLE IF NOT EXISTS improvement_issues_v1(id TEXT PRIMARY KEY,destination TEXT,number INTEGER)"
    )
    ctx.obj = (db, root.resolve(), as_json)
    obs.installations(db, root.resolve())
    if ctx.invoked_subcommand in {"analyze", "list", "metrics"}:
        obs.replay_history(db, root.resolve())
        with db:
            obs.performance(db, root.resolve())
    refresh(db, root.resolve())


@contextmanager
def errors():
    try:
        yield
    except (
        ValueError,
        OSError,
        sqlite3.Error,
        subprocess.SubprocessError,
        RuntimeError,
    ) as exc:
        raise typer.BadParameter(
            "Independent verification unavailable"
            if isinstance(exc, RuntimeError)
            else error_message(exc)
        ) from None


def show(ctx, data):
    if ctx.obj[2]:
        typer.echo(json.dumps(data))
    elif isinstance(data, list):
        for item in data:
            typer.echo(
                f"{item['id']}  {item['priority']}  {item['status']}  {item['component']} / {item['reason']}  ×{item['occurrences']}  {item['action']}"
            )
        if not data:
            typer.echo("No matching improvements.")
    else:
        typer.echo(json.dumps(data, indent=2))


def items(db, key=None):
    for row in db.execute(
        """SELECT i.id,i.component,i.reason,i.status,
        count(*),count(distinct r.repository),count(*)-count(r.repository),min(o.observed),max(o.observed),
        group_concat(distinct o.version),sum(o.elapsed_ms),sum(o.outcome='blocked')
        FROM improvements_v1 i JOIN observations_v1 o ON i.id=o.improvement
        LEFT JOIN observation_repositories_v1 r ON r.source=o.source
        WHERE ? IS NULL OR i.id=? GROUP BY i.id""",
        (key, key),
    ):
        (
            uid,
            component,
            reason,
            status,
            n,
            repos,
            unknown,
            first,
            last,
            versions,
            ms,
            blocks,
        ) = row
        category, confidence, action = obs.RULES.get(reason, obs.DEFAULT)
        if reason == "integrity":
            priority, why = (
                "P0",
                "Operator-confirmed integrity risk, including a single occurrence",
            )
        elif reason == "misclassification" or (
            n >= 2
            and reason
            in {
                "worker_interrupted",
                "verification_infrastructure",
                "replay_mismatch",
                "artifact_path_not_approved",
            }
        ):
            priority, why = (
                "P1",
                "Confirmed classification error or recurring compatibility/recovery risk",
            )
        elif (
            category
            in {"FACTORY_FEATURE_GAP", "FACTORY_PERFORMANCE", "VERIFICATION_GAP"}
            or blocks
            or n >= 3
        ):
            priority, why = (
                "P2",
                "Blocked work, compatibility, performance or repeated failure",
            )
        else:
            priority, why = "P3", "Unconfirmed impact"
        yield dict(
            id=uid,
            component=component,
            reason=reason,
            status=status,
            category=category,
            confidence=confidence,
            action=action,
            priority=priority,
            why=why,
            occurrences=n,
            repositories=repos,
            unattributed_observations=unknown,
            first=first,
            last=last,
            versions=sorted(versions.split(",")),
            affected_ms=ms,
            blocks=blocks,
        )


def get(db, key):
    item = next(items(db, key), None)
    if not item:
        raise ValueError("Unknown improvement ID")
    item["history"] = [
        dict(at=at, status=state, detail=json.loads(raw))
        for at, state, raw in db.execute(
            "SELECT at,status,detail FROM improvement_history_v1 WHERE id=? ORDER BY seq",
            (key,),
        )
    ]
    if state := db.execute(
        "SELECT number FROM improvement_issues_v1 WHERE id=?", (key,)
    ).fetchone():
        item["issue"] = state[0] or "uncertain"
    if item["status"] == "implementing":
        item["run_status"] = db.execute(
            "SELECT status FROM tasks WHERE id=?",
            (latest(item, "implementing")["run_id"],),
        ).fetchone()[0]
    return item


@app.command("list")
def listing(ctx: typer.Context, priority: str | None = None, status: str | None = None):
    """Rank symptoms. A high priority does not authorize implementation."""
    rows = [
        i
        for i in items(ctx.obj[0])
        if (not priority or i["priority"] == priority)
        and (not status or i["status"] == status)
    ]
    show(
        ctx,
        sorted(
            rows,
            key=lambda i: (
                i["priority"],
                -i["repositories"],
                -i["occurrences"],
                -i["blocks"],
                -(i["affected_ms"] or 0),
                i["id"],
            ),
        ),
    )


@app.command()
def inspect(ctx: typer.Context, key: str):
    """Show the lifecycle and local evidence for one signature."""
    db = ctx.obj[0]
    item = get(db, key)
    item["observations"] = [
        dict(
            source=s,
            observed=t,
            version=v,
            outcome=o,
            parent=p,
            reference=ref,
            project_id=project,
            repository_id=repository,
        )
        for s, t, v, o, p, ref, project, repository in db.execute(
            """SELECT source,observed,version,outcome,parent,reference,project,repository
            FROM observations_v1 LEFT JOIN observation_repositories_v1 USING(source)
            WHERE improvement=? ORDER BY observed""",
            (key,),
        )
    ]
    show(ctx, item)


@app.command()
def analyze(ctx: typer.Context):
    """Index existing private records without retrying or dispatching work."""
    db, out, _ = ctx.obj
    with db:
        obs.analyze(db, out)
    show(
        ctx,
        dict(
            observations=db.execute("SELECT count(*) FROM observations_v1").fetchone()[
                0
            ]
        ),
    )


def require(item, *states):
    if item["status"] not in states:
        raise ValueError("Expected " + ", ".join(states))


def change(ctx, key, status, allowed, *, expected=None, **detail):
    db = ctx.obj[0]
    with db:
        db.execute("BEGIN IMMEDIATE")
        item = get(db, key)
        require(item, *allowed)
        if expected and item["history"] != expected["history"]:
            raise ValueError("Improvement changed. Inspect again")
        if item["status"] == "implementing" and item["run_status"] != "blocked":
            raise ValueError("Cannot dismiss an active delivery")
        obs.transition(db, key, status, **detail)
    show(ctx, get(db, key))


@app.command()
def dismiss(ctx: typer.Context, key: str):
    """Close triage. Superseded blocked runs cannot resume or publish."""
    db, out, _ = ctx.obj
    current = get(db, key)
    if current["status"] in {"implementing", "verified", "draft_created"}:
        for name in ("worker.lock", "draft.lock"):
            handle = ctx.with_resource((out / name).open("a"))
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    change(
        ctx,
        key,
        "dismissed",
        (
            "observed",
            "classified",
            "proposed",
            "approved",
            "reproduced",
            "verification_failed",
            "reopened",
            "implementing",
            "verified",
            "draft_created",
        ),
        expected=current,
        reason="operator_dismissed",
    )


@app.command()
def reopen(ctx: typer.Context, key: str):
    """Return a closed finding to triage without restoring old approvals."""
    change(
        ctx,
        key,
        "reopened",
        ("dismissed", "resolved", "verification_failed"),
        reason="operator_reopened",
    )


@app.command()
def confirm(ctx: typer.Context, reason: str, signature: str | None = None):
    """Record a local operator assessment of integrity or classification. Requires separate reproduction."""
    if reason not in {"integrity", "misclassification"}:
        raise ValueError("Expected integrity or misclassification")

    db = ctx.obj[0]
    variant = obs.digest(signature or uuid4().hex)
    with db:
        obs.record(db, uuid4().hex, "assessment", "failed", reason, variant=variant)
    show(ctx, get(db, obs.digest(("assessment", reason, variant))[:20]))


CASES = {
    "artifact_path_not_approved": (
        "Serve a locked wheel via a relative link outside the index. Repeat with a permitted sibling prefix.",
        "Fetch only the approved hashed wheel and reject the unapproved control.",
    ),
    "unsupported": (
        "Use a disposable project following the unsupported convention and a supported control.",
        "Recognize the approved convention without changing the control.",
    ),
    "regression": (
        "Repeat matched workloads with pinned images, outcomes and machine limits.",
        "Meet the approved latency threshold without reducing verification coverage.",
    ),
    "integrity": (
        "Exercise a synthetic invalid candidate and a valid control.",
        "Reject incorrect evidence while retaining legitimate acceptance.",
    ),
    "misclassification": (
        "Reproduce the disputed outcome and its nearest negative control.",
        "Report both observed states correctly and preserve the original verdict.",
    ),
    "verification_infrastructure": (
        "Run a disposable verifier with and without its prerequisite.",
        "Distinguish unavailable verification from a failing application.",
    ),
    "replay_mismatch": (
        "Replay a synthetic immutable candidate and compare a mismatched control.",
        "Preserve the original rejection and identify incomparable evidence.",
    ),
    "worker_interrupted": (
        "Interrupt a disposable worker during dispatch and restart it.",
        "Recover without repeated dispatch or an incorrect repair charge.",
    ),
}


def specification(item):
    reason = item["reason"]
    if reason not in CASES:
        raise ValueError(
            "Requires local triage. No Factory proposal for this observation"
        )
    procedure, expected = CASES[reason]
    return dict(
        problem=f"Investigate {item['component']} / {reason}",
        observed=reason,
        expected=expected,
        evidence=dict(count=item["occurrences"], versions=item["versions"]),
        scope=item["component"],
        reproduction=procedure,
        remediation=item["action"],
        non_goals="No application changes, new permissions or weaker acceptance.",
        acceptance=[
            expected,
            "Retain a passing control and a regression for the original symptom.",
        ],
        compatibility="Preserve historical replay and offline operation.",
        performance="Compare equivalent workloads under identical limits.",
        verification="Run external checks on the pinned base and candidate, then require enforced review.",
    )


@app.command()
def propose(ctx: typer.Context, key: str):
    """Save a deterministic proposal for operator review. No dispatch."""
    change(
        ctx,
        key,
        "proposed",
        ("classified", "reopened"),
        specification=specification(get(ctx.obj[0], key)),
    )


def policy(out):
    file = out / "improvements.toml"
    raw = github.read_private(file)
    if not raw:
        raise ValueError(
            "Configure private FACTORY_HOME/improvements.toml first (chmod 600)"
        )
    config = tomllib.loads(raw)
    repo = Path(config.get("checkout", ""))
    if (
        not repo.is_absolute()
        or repo.resolve() != repo
        or out.is_relative_to(repo)
        or repo.is_relative_to(out)
    ):
        raise ValueError("Select a separate absolute target checkout outside state")
    return repo, config


def sha(data):
    return hashlib.sha256(data).hexdigest()


def latest(item, status):
    return next(
        entry["detail"]
        for entry in reversed(item["history"])
        if entry["status"] == status
    )


@app.command()
def approve(
    ctx: typer.Context,
    key: str,
    task: Path = typer.Option(...),
    profile: Path = typer.Option(..., "--verification"),
):
    """Freeze an operator-reviewed functional task and trusted external Python regression."""
    db, out, _ = ctx.obj
    item = get(db, key)
    require(item, "proposed")
    repo, config = policy(out)
    if any(p.resolve().is_relative_to(repo) for p in (task, profile)):
        raise ValueError("Use external task and verification files")
    definition = Task.load(task)
    if definition.kind != "functional":
        raise ValueError("Require a functional regression")
    proposal = latest(item, "proposed")["specification"]
    definition.id = "improve-" + key
    definition.acceptance_criteria.extend(proposal["acceptance"])
    data = "".join(
        f"{k} = {json.dumps(v, ensure_ascii=False)}\n"
        for k, v in definition.model_dump().items()
    ).encode()
    Task.model_validate(tomllib.loads(data.decode()))
    raw = profile.read_bytes()
    spec = Verification.model_validate(tomllib.loads(raw.decode()))
    suite = inputs(profile, spec, repo)["acceptance.py"]
    base = workspace.revision(repo)
    image = image_id(spec.image)
    if (out / "approvals").is_symlink():
        raise ValueError("Use private approval storage")
    folder = out / "approvals" / uuid4().hex
    folder.mkdir(mode=0o700, parents=True)
    files = {"task.toml": data, "verification.toml": raw, "acceptance.py": suite}
    for name, content in files.items():
        (folder / name).write_bytes(content)
    change(
        ctx,
        key,
        "approved",
        ("proposed",),
        folder=folder.name,
        base=base,
        image=image,
        target=obs.digest(repo),
        expected=item,
        issue_publication=obs.digest(
            (config.get("destination"), github.read(repo, issue_home=out))
        )
        if config.get("destination")
        else None,
        publication=obs.digest((config.get("destination"), github.read(repo)))
        if config.get("destination")
        else None,
        inputs={k: sha(v) for k, v in files.items()},
    )


def frozen(out, item):
    approval = latest(item, "approved")
    repo, _ = policy(out)
    if obs.digest(repo) != approval["target"]:
        raise ValueError("Approved checkout changed")
    folder = out / "approvals" / approval["folder"]
    files = {k: (folder / k).read_bytes() for k in approval["inputs"]}
    if any(sha(v) != approval["inputs"][k] for k, v in files.items()):
        raise ValueError("Approved inputs changed")
    return repo, approval, files


def exercise(repo, commit, approval, files, *, integrated=False):
    spec = Verification.model_validate(
        tomllib.loads(files["verification.toml"].decode())
    )
    image = image_id(approval["image"])
    if image != approval["image"]:
        raise ValueError("Approved image unavailable")
    with TemporaryDirectory() as tmp:
        root = Path(tmp) / "source"
        workspace.snapshot(repo, root, commit)
        workspace.prepare_source(root)
        suite = Path(tmp) / "test_acceptance.py"
        suite.write_bytes(files["acceptance.py"])
        if integrated:
            result = verification.verify_candidate(root, spec, suite, image)
        else:
            result = verification.verify(root, spec, suite, image, spec.timeout_seconds)
    return {k: result[k] for k in ("status", "exit_code", "checks", "duration_seconds")}


@app.command()
def reproduce(ctx: typer.Context, key: str):
    """Run the approved synthetic regression on a disposable baseline in Docker."""
    db, out, _ = ctx.obj
    item = get(db, key)
    require(item, "approved")
    repo, approval, files = frozen(out, item)
    result = exercise(repo, approval["base"], approval, files)
    reproduced = result["status"] == "failed" and result["checks"].get("failed", 0) > 0
    with db:
        db.execute("BEGIN IMMEDIATE")
        current = get(db, key)
        require(current, "approved")
        if latest(current, "approved") != approval:
            raise ValueError("Approval changed")
        obs.transition(
            db,
            key,
            "reproduced" if reproduced else "approved",
            **approval,
            baseline=result,
        )
    show(ctx, get(db, key))
    if not reproduced:
        raise typer.Exit(1)


def active(run):
    item = get(run.db, run.report["improvement_id"])
    require(item, "implementing", "verified", "draft_created")
    if latest(item, "implementing")["run_id"] != run.path.name:
        raise ValueError("Superseded improvement delivery")
    return item


def publication(out, mode, item):
    repo, config = policy(out)
    issue_home = out if mode == "issues" else None
    field = "issue_publication" if issue_home else "publication"
    request = github.read(repo, issue_home=issue_home)
    if (
        not request
        or obs.digest(repo) != latest(item, "approved")["target"]
        or obs.digest((config.get("destination"), request))
        != latest(item, "approved").get(field)
        or config.get(mode) is not True
        or config.get("destination") != request["host"] + "/" + request["target"]
    ):
        raise ValueError(
            "Require an approved GitHub checkout, destination and explicit improvement publication policy"
        )
    github.recheck(repo, request, issue_home=issue_home)
    return request


@app.command()
def implement(
    ctx: typer.Context,
    key: str,
    fixtures: Path | None = None,
    review_fixtures: Path | None = None,
    agent: str | None = None,
    review_agent: str | None = None,
    publish_draft: bool = False,
    retries: int = typer.Option(0, min=0, max=2),
):
    """Queue once. Use two fixture directories or explicitly select live providers. --publish-draft authorizes a remote draft after live approval."""
    from .agents import LIVE_AGENTS
    from .agents.reviewer import LIVE_REVIEWERS

    db, out, _ = ctx.obj
    item = get(db, key)
    require(item, "reproduced")
    repo, approval, files = frozen(out, item)
    if workspace.revision(repo) != approval["base"]:
        raise ValueError("Checkout advanced. Renew approval")
    scripted = fixtures is not None or review_fixtures is not None
    if scripted:
        if (
            not fixtures
            or not review_fixtures
            or agent
            or review_agent
            or publish_draft
        ):
            raise ValueError(
                "Scripted mode requires both fixtures and disallows publication"
            )
        agent = review_agent = "scripted"
    elif agent not in LIVE_AGENTS or review_agent not in LIVE_REVIEWERS:
        raise ValueError(
            "Select --agent and --review-agent explicitly or provide both fixtures"
        )
    if not scripted and updates.offline():
        raise ValueError("Offline mode requires scripted fixtures")
    request = publication(out, "drafts", item) if publish_draft else None
    with db:
        db.execute("BEGIN IMMEDIATE")
        current = get(db, key)
        require(current, "reproduced")
        if latest(current, "approved") != approval:
            raise ValueError("Approval changed")
        run = Run(out, db)
        run.report.update(improvement_id=key, image_id=approval["image"])
        if request:
            run.report["draft_pr"] = request
        # Run.save commits the reservation and queued task together.
        obs.transition(
            db, key, "implementing", run_id=run.path.name, base=approval["base"]
        )
        run.enqueue(
            files["task.toml"],
            files["verification.toml"],
            files["acceptance.py"],
            repo=str(repo),
            task_id="improve-" + key,
            review_mode="enforced",
            review_agent=review_agent,
            review_model=None,
            agent_model=None,
            base_commit=approval["base"],
            agent=agent,
            execution_type="scripted" if scripted else "live",
            fixtures=str(fixtures.resolve()) if fixtures else None,
            review_fixtures=str(review_fixtures.resolve()) if review_fixtures else None,
            max_retries=retries,
            run_timeout_seconds=900,
            agent_timeout_seconds=300,
        )
    show(ctx, dict(id=key, run_id=run.path.name, status="queued"))


def refresh(db, out):
    # Replayable projection handles a crash between terminal commit and publication.
    for key, status in db.execute(
        "SELECT id,status FROM improvements_v1 WHERE status IN ('implementing','verified')"
    ).fetchall():
        item = get(db, key)
        run = Run.load(out, db, latest(item, "implementing")["run_id"])
        r = run.report
        if r.get("improvement_id") != key or r["status"] not in {"failed", "passed"}:
            continue
        target = "verified" if r["status"] == "passed" else "verification_failed"
        data = dict(run_id=run.path.name, candidate=r.get("candidate_sha256"))
        path = run.path / "draft.json"
        if target == "verified" and path.exists():
            state = json.loads(path.read_text())
            if (
                state.get("status") == "submitted"
                and state["plan"].get("improvement") == key
                and state["plan"]["candidate"] == data["candidate"]
            ):
                target = "draft_created"
                data["number"] = state["number"]
        if target != status:
            with db:
                db.execute("BEGIN IMMEDIATE")
                current = get(db, key)
                if (
                    current["status"] == status
                    and latest(current, "implementing")["run_id"] == run.path.name
                ):
                    obs.transition(db, key, target, **data)


@app.command()
def resolve(ctx: typer.Context, key: str):
    """Recheck the exact delivered tree at the trusted local integration ref."""
    from .execution.drafts import candidate

    db, out, _ = ctx.obj
    item = get(db, key)
    require(item, "verified", "draft_created")
    repo, approval, files = frozen(out, item)
    _, config = policy(out)
    ref = config.get("integration_ref", "")
    if not ref.startswith(("refs/heads/", "refs/remotes/")):
        raise ValueError("Set integration_ref to the trusted local integration branch")
    workspace.git(repo, "check-ref-format", ref)
    commit = workspace.revision(repo, ref)
    run = Run.load(out, db, latest(item, "implementing")["run_id"])
    with TemporaryDirectory() as tmp:
        plan, _ = candidate(run, Path(tmp))
    workspace.git(repo, "merge-base", "--is-ancestor", approval["base"], commit)
    if (
        workspace.git(repo, "rev-parse", commit + "^{tree}").decode().strip()
        != plan["tree"]
        or plan["parent"] != approval["base"]
        or run.report["tests_sha256"] != approval["inputs"]["acceptance.py"]
        or run.report["image_id"] != approval["image"]
    ):
        raise ValueError("Integration does not match verified candidate and approval")
    result = exercise(repo, commit, approval, files, integrated=True)
    if result["status"] != "passed" or workspace.revision(repo, ref) != commit:
        raise ValueError("Integration changed or failed verification")
    build = "unknown"
    try:
        build = tomllib.loads(
            workspace.git(repo, "show", commit + ":pyproject.toml").decode()
        )["project"]["version"]
    except (subprocess.SubprocessError, ValueError, KeyError):
        pass
    change(
        ctx,
        key,
        "resolved",
        ("verified", "draft_created"),
        expected=item,
        revision=commit,
        result=result,
        version=build if re.fullmatch(r"\d+\.\d+\.\d+", str(build)) else "unknown",
    )


@app.command()
def export(ctx: typer.Context, key: str, authorized: bool = False):
    """Print an allowlisted summary only after organizational approval. No upload."""
    if not authorized:
        raise ValueError("Confirm export authorization with --authorized")
    item = get(ctx.obj[0], key)
    show(ctx, dict(schema=1, id=key, specification=specification(item)))


@app.command()
def issue(ctx: typer.Context, key: str, submit: bool = False, authorized: bool = False):
    """Preview locally. --submit --authorized posts the approved generic summary once to GitHub."""
    db, out, _ = ctx.obj
    item = get(db, key)
    require(
        item,
        "reproduced",
        "implementing",
        "verification_failed",
        "verified",
        "draft_created",
    )
    spec = specification(item)
    payload = dict(
        title=f"Factory improvement {key} · {item['reason']}",
        body="\n\n".join(
            [
                spec["problem"],
                "Affected versions: " + ", ".join(item["versions"]),
                "Synthetic regression: " + spec["reproduction"],
                "Acceptance: " + spec["expected"],
                "Baseline failed the approved regression.",
            ]
        ),
    )
    frozen(out, item)
    if not submit:
        _, config = policy(out)
        destination = config.get("destination")
        if destination and not re.fullmatch(
            r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+", destination
        ):
            raise ValueError("Invalid improvement destination")
        show(ctx, dict(payload=payload, destination=destination))
        return
    reserved = f"Issue already reserved. Search open and closed GitHub issues for {key} before reconciliation. Do not resubmit."
    if item.get("issue"):
        raise ValueError(reserved)
    if not authorized or updates.offline():
        raise ValueError("Online submission requires explicit export authorization")
    request = publication(out, "issues", item)
    endpoint = "repos/" + request["target"]
    host = request["host"]
    try:
        metadata = github.api(endpoint, host=host)
    except ValueError:
        raise ValueError(
            "Issue preflight failed. Check gh authentication and repository access"
        ) from None
    if (
        not isinstance(metadata, dict)
        or metadata.get("has_issues") is not True
        or metadata.get("archived")
    ):
        raise ValueError("Need an active repository with GitHub Issues enabled")
    if (
        not github.matches(request, metadata, issues=True)
        or str(metadata.get("full_name", "")).lower() != request["target"]
    ):
        raise ValueError("GitHub identity changed")
    if publication(out, "issues", item) != request:
        raise ValueError("Publication approval changed")
    with db:
        db.execute("BEGIN IMMEDIATE")
        if get(db, key)["history"] != item["history"]:
            raise ValueError("Improvement changed. Review the issue again")
        if not db.execute(
            "INSERT OR IGNORE INTO improvement_issues_v1 VALUES(?,?,NULL)",
            (key, host + "/" + request["target"]),
        ).rowcount:
            raise ValueError(reserved)
    try:
        result = github.api(endpoint + "/issues", payload, host=host)
    except ValueError:
        result = None
    if (
        not isinstance(result, dict)
        or type(result.get("number")) is not int
        or result["number"] < 1
    ):
        raise ValueError(
            "Issue submission uncertain. Check Issues write permission. " + reserved
        )
    with db:
        db.execute(
            "UPDATE improvement_issues_v1 SET number=? WHERE id=?",
            (result["number"], key),
        )
    show(ctx, dict(id=key, number=result["number"]))


@app.command()
def metrics(ctx: typer.Context):
    """Show observed rates by component and version. No inferred causal effectiveness."""
    db = ctx.obj[0]
    rows = list(items(db))
    volumes = [
        dict(
            component=c,
            version=v,
            observations=n,
            failures=f - b,
            blocked=b,
            affected_fraction=f / n,
            failed_elapsed_ms=t,
        )
        for c, v, n, f, b, t in db.execute("""SELECT component,version,count(*),sum(improvement IS NOT NULL),
        sum(outcome='blocked'),sum(CASE WHEN outcome='failed' THEN elapsed_ms END)
        FROM observations_v1 GROUP BY component,version ORDER BY 4 DESC,1,2""")
    ]
    measures = [
        dict(
            component=c,
            before_s=a,
            after_s=b,
            change_pct=100 * (b / a - 1),
            verified_per_hour_before=p * 3600 / a,
            verified_per_hour_after=p * 3600 / b,
        )
        for c, a, b, p in db.execute(
            "SELECT component,before_s,after_s,passed FROM improvement_benchmarks_v1"
        )
    ]
    counts = dict(
        db.execute("SELECT status,count(*) FROM improvement_history_v1 GROUP BY status")
    )
    resolved, recurrences = db.execute(
        """SELECT sum(status='resolved'),sum(status='reopened' AND json_extract(detail,'$.reason')='recurrence') FROM improvement_history_v1"""
    ).fetchone()
    completed = (
        counts.get("verified", 0)
        + db.execute(
            """SELECT count(*) FROM improvement_history_v1 h WHERE status='draft_created' AND (SELECT status FROM improvement_history_v1 WHERE id=h.id AND seq<h.seq ORDER BY seq DESC LIMIT 1)='implementing'"""
        ).fetchone()[0]
    )
    total = completed + counts.get("verification_failed", 0)
    times = [
        dict(id=k, status=s, seconds=t)
        for k, s, t in db.execute("""SELECT h.id,h.status,round((julianday(min(h.at))-julianday(min(o.observed)))*86400,3)
    FROM improvement_history_v1 h JOIN observations_v1 o ON h.id=o.improvement
    WHERE h.status in ('verified','draft_created','resolved') GROUP BY h.id,h.status""")
    ]
    show(
        ctx,
        dict(
            observations=sum(v["observations"] for v in volumes),
            unique=len(rows),
            recurring=[r["id"] for r in rows if r["occurrences"] > 1],
            repositories=db.execute(
                """SELECT count(distinct repository) FROM observations_v1
                JOIN observation_repositories_v1 USING(source) WHERE improvement IS NOT NULL"""
            ).fetchone()[0],
            unattributed_observations=sum(r["unattributed_observations"] for r in rows),
            by_component=volumes,
            implementation_success=completed / total if total else None,
            recurrence_rate=(recurrences or 0) / resolved if resolved else None,
            transitions=counts,
            elapsed=times,
            benchmarks=measures,
            effectiveness="insufficient evidence for causal attribution",
        ),
    )
