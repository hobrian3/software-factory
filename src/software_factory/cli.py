import fcntl
import hashlib
import json
import os
import shlex
import sqlite3
import subprocess
import sys
import tarfile
import tomllib
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal
from uuid import uuid4

import typer

from . import (
    decisions,
    dependencies,
    distribution,
    evidence,
    findings,
    github,
    improvements,
    issue_intake,
    maintenance,
    manager,
    observations,
    updates,
)
from .agents import LIVE_AGENTS
from .agents.reviewer import DEFAULT_REVIEWER, LIVE_REVIEWERS
from .artifacts import Preparation, Run, connect, now, write
from .discovery import discover
from .evaluation import CASES, experiment, validate
from .evaluation.benchmark import CONFIGS, compare
from .execution import drafts
from .execution.git_review import prepare_git
from .execution.repair import authorize
from .execution.review import evaluate, review_once
from .execution.review_policy import latest_decision
from .execution.worker import drain
from .harness.config import (
    PRESETS,
    Harness,
    error_message,
    inputs,
    parse,
    project_checks,
)
from .harness.requirements import approve
from .metrics import breakdown
from .models import Task
from .replay import bundle, reverify
from .skills import skills
from .traceability import trace
from .verification import final_image
from .workspace import git, revision, safe_file

app = typer.Typer(pretty_exceptions_enable=False)
app.add_typer(skills, name="skills")
app.add_typer(evidence.app, name="evidence")
app.add_typer(decisions.app, name="decision")
app.command("trace")(trace)
app.add_typer(improvements.app, name="improvements")
app.add_typer(issue_intake.app, name="issues")
app.add_typer(manager.app, name="manager")
app.add_typer(maintenance.commands(), name="maintenance")
app.command()(updates.update)
evaluations = typer.Typer(
    help="Measure review quality against isolated reference cases."
)
app.add_typer(evaluations, name="eval")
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
def factory(ctx: typer.Context):
    """Generate and independently verify a local Git patch."""
    # These commands acquire protection after Typer handles their eager help.
    if ctx.invoked_subcommand not in ("update", "prepare", "doctor", "verify"):
        protect(
            ctx,
            notify=ctx.invoked_subcommand
            not in (
                "draft",
                "improvements",
                "onboard",
                "issues",
                "manager",
                "maintenance",
                "evidence",
                "decision",
            ),
        )


def protect(ctx, *, notify=False):
    prefix = Path(sys.prefix)
    if (prefix / "uv-receipt.toml").is_file():
        try:
            ctx.meta["installation_lock"] = ctx.with_resource(
                distribution.tool_lock(prefix.parent, exclusive=False)
            )
        except ValueError as exc:
            raise typer.BadParameter(str(exc)) from exc
    if notify:
        updates.notify()


def show_review(entry, decision=None):
    typer.echo(
        f"AI review ({entry['mode']}, {entry['execution_type']}): {entry['verdict'] or entry.get('error')}"
    )
    if entry.get("summary"):
        typer.echo(entry["summary"])
    decision = decision or entry.get("decision")
    if decision:
        typer.echo(
            f"Policy {decision['policy']}: {decision['reason']} | blocked={decision['blocked']} | repair eligible={decision['repair_eligible']}"
        )
        for item in decision["findings"]:
            typer.echo(
                f"  [{item['priority']} {item['confirmation']} {item['resolution']}] {item['file']}:{item['line']} {item['description']} — {item['recommendation']}"
            )
            if item["impact"]:
                typer.echo(f"    Impact: {item['impact']}")
            typer.echo(
                f"    Evidence: {item['evidence']}\n    Finding: {item['finding_id']}"
            )
        return
    for item in entry["findings"]:
        typer.echo(
            f"  [{item['severity']}] {item['file']}:{item['line']} {item['description']} — {item['recommendation']}"
        )


def outcome(run: Run):
    state = run.report["status"]
    typer.echo(
        f"{state} after {len(run.report['attempts'])} attempt(s). Artifacts in {run.path}"
    )
    if trace := run.report.get("coverage"):
        typer.echo(
            f"Requirements {trace['passed']}/{trace['total']} passed · patch {trace['patch_sha256'] or 'unverified'}"
        )
        if checks := trace.get("checks"):
            typer.echo(f"Checks {checks['passed']}/{checks['total']} passed")
        for finding in trace.get("findings", []):
            typer.echo(f"Advisory: {finding}")
        for requirement, excluded in trace.get("exclusions", {}).items():
            for kind, reason in excluded.items():
                typer.echo(f"{requirement} excluded {kind}: {reason}")
        for row in trace["requirements"]:
            if "kind" in row:
                typer.echo(
                    f"{row['id']} {row['kind']} · expected: {row['expected']} · observed: {row['observed'] or 'not observed'}"
                )
            typer.echo(
                f"{row['id']} {row['check_id']} · baseline {row['baseline']} ({row['baseline_evidence'] or '-'}) · candidate {row['candidate']} ({row['candidate_evidence'] or '-'})"
            )
    if run.report.get("review_mode", "off") != "off" and run.report.get("attempts"):
        last = run.report["attempts"][-1]
        typer.echo(
            f"Deterministic verification: {last['status'] if 'exit_code' in last else 'not run'}"
        )
        for entry in run.report.get("reviews", []):
            if entry["attempt"] == last["number"]:
                show_review(entry, latest_decision(run.report, entry))
    if budget := run.report.get("repair_budget"):
        typer.echo(
            f"Review repairs: {budget['used']} used, {budget['remaining']} remaining"
        )
    if "error" in run.report:
        typer.echo(run.report["error"], err=True)
    if state == "blocked":
        raise typer.Exit(3)
    if state == "failed":
        if run.report.get("manifest_sha256"):
            last = run.report["attempts"][-1]
            if last.get("feedback"):
                typer.echo(last["feedback"][:500], err=True)
            typer.echo(
                f"Recheck the saved candidate with factory replay {run.path.name}",
                err=True,
            )
        raise typer.Exit(1)


def reviewer_name(name):
    if name is None:
        return DEFAULT_REVIEWER
    if name not in LIVE_REVIEWERS:
        raise ValueError("Choose --review-agent from " + ", ".join(LIVE_REVIEWERS))
    return name


ReviewRepair = Annotated[
    list[str] | None,
    typer.Option(
        help="Authorize P1 repair for FINDING_ID=VERIFY_RUN_ID. Attest check relevance. Repeatable, enforced only."
    ),
]
RepairLimit = Annotated[
    int | None,
    typer.Option(
        min=1, max=10, help="Review repair ceiling (default 2), within --max-retries."
    ),
]


@app.command()
def run(
    repo: Path = typer.Option(..., exists=True, resolve_path=True, file_okay=False),
    task: Path = typer.Option(..., exists=True, dir_okay=False),
    verification: Path | None = None,
    maintenance_sha256: str | None = typer.Option(
        None, help="Pin reviewed maintenance policy at the task base."
    ),
    requirements: Annotated[
        Path | None,
        typer.Option(
            help="External TOML mapping of Markdown requirements to named data checks."
        ),
    ] = None,
    agent: str | None = None,
    agent_model: str | None = None,
    review: Literal["off", "advisory", "enforced"] = "off",
    review_repair: ReviewRepair = None,
    max_review_repairs: RepairLimit = None,
    review_agent: str | None = None,
    review_model: str | None = None,
    review_fixtures: Path | None = None,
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
    draft_pr: Annotated[
        str | None,
        typer.Option(
            help="Authorize automatic GitHub draft creation for OWNER/REPO after a live enforced pass."
        ),
    ] = None,
    pr_base: str | None = None,
    no_draft_pr: bool = False,
    after: Annotated[
        list[str] | None,
        typer.Option(
            help="Wait for this delivery to pass. Repeatable. Does not integrate patches."
        ),
    ] = None,
    out: Output = DEFAULT,
):
    """Submit committed HEAD and drain the queue unless --queue-only. Configure pytest integrity in an external --verification profile."""
    submitted = False
    try:
        request = None
        if draft_pr is not None and no_draft_pr:
            raise ValueError("Choose one draft policy")
        if (draft_pr is None) != (pr_base is None):
            raise ValueError("Use --draft-pr OWNER/REPO with --pr-base BRANCH")
        if draft_pr is not None:
            if demo or review != "enforced":
                raise ValueError(
                    "Drafts require a live delivery with --review enforced"
                )
            request = github.destination(repo, draft_pr, pr_base)
        if max_review_repairs and not review_repair:
            raise ValueError("--max-review-repairs requires --review-repair")
        if review_repair and review != "enforced":
            raise ValueError("--review-repair requires --review enforced")
        if review == "off" and (
            review_agent is not None or review_model or review_fixtures
        ):
            raise ValueError("Select --review advisory or enforced")
        if review_fixtures and (not demo or review_model or review_agent is not None):
            raise ValueError(
                "Scripted review requires --demo and no live reviewer or model"
            )
        provider = reviewer_name(review_agent)
        if demo and (agent or agent_model):
            raise ValueError("Choose either --demo or a live --agent")
        if not demo:
            agent = agent or os.getenv("FACTORY_AGENT")
            if agent not in LIVE_AGENTS:
                raise ValueError(
                    "Configure --agent or FACTORY_AGENT with "
                    + ", ".join(LIVE_AGENTS)
                    + ". Use --demo for testing."
                )
            if fixtures:
                raise ValueError("--fixtures requires --demo")
        verification = verification or task.parent / "verification.toml"
        task_data = task.read_bytes()
        definition = Task.model_validate(tomllib.loads(task_data.decode()))
        policy = verification.read_bytes()
        if include_project_checks:
            names = project_checks(repo)
            if not names:
                raise ValueError("No project checks configured")
            for name in names:
                policy += f'\n[[checks]]\nname = "{name}"\ncommand = {json.dumps(PRESETS[name])}\n'.encode()
        spec = parse(policy)
        if (
            isinstance(spec, Harness)
            and spec.test_integrity
            and definition.kind != "functional"
        ):
            raise ValueError("Test integrity requires a functional task")
        if isinstance(spec, Harness) and not (spec.browser or spec.data):
            raise ValueError("Independent tasks require browser or data acceptance")
        files = inputs(verification, spec, repo, named=requirements is not None)
        if any(path.resolve().is_relative_to(repo) for path in (out, verification)):
            raise ValueError(
                "Keep verification and artifacts outside the target repository"
            )
        base = revision(repo)
        maintenance_settings = {}
        if maintenance_sha256:
            from .observations import repository_id

            maintenance.approved(repo, base, maintenance_sha256)
            maintenance_settings["maintenance_selection"] = [
                repository_id(repo),
                maintenance_sha256,
            ]
        warning = False
        if not no_draft_pr and not demo and review == "enforced" and request is None:
            try:
                request = github.read(repo)
                if request:
                    github.recheck(repo, request)
            except (OSError, ValueError, subprocess.SubprocessError):
                warning = True
                request = None
        approval = {}
        if requirements:
            try:
                approval = approve(
                    requirements, repo, base, definition, spec, files, verification
                )
            except ValueError as exc:
                if not str(exc).startswith("Map each unique spec ID"):
                    raise
                raise ValueError(
                    f"{exc}. Compare spec headings and case IDs with the mapping. "
                    "Check for missing or duplicate IDs and runtime name collisions."
                ) from exc
        with closing(connect(out)) as db:
            if after:
                if not queue_only:
                    raise ValueError("--after requires --queue-only")
                for key in dict.fromkeys(after):
                    prior = Run.load(out, db, key).report
                    if (
                        prior.get("execution_type") not in ("live", "scripted")
                        or "max_retries" not in prior
                    ):
                        raise ValueError("--after requires a delivery run")
            repairs = (
                authorize(out, db, base, review_repair, max_review_repairs)
                if review_repair
                else None
            )
            record = Run(out, db)
            if request:
                record.report["draft_pr"] = request
            if after:
                record.report["after"] = list(dict.fromkeys(after))
            if repairs:
                record.report["repair_policy"] = repairs
            record.enqueue(
                task_data,
                policy,
                files.pop("acceptance.py"),
                extra_inputs=files,
                **approval,
                **maintenance_settings,
                repo=str(repo),
                task_id=definition.id,
                agent_model=agent_model,
                review_mode=review,
                review_agent=("scripted" if review_fixtures else provider)
                if review != "off"
                else None,
                review_model=review_model,
                review_fixtures=str(review_fixtures.resolve())
                if review_fixtures
                else None,
                base_commit=base,
                agent="scripted" if demo else agent,
                execution_type="scripted" if demo else "live",
                fixtures=str((fixtures or task.parent / "fixtures").resolve()),
                max_retries=max_retries,
                run_timeout_seconds=timeout,
                agent_timeout_seconds=agent_timeout,
            )
            submitted = True
            typer.echo(f"Queued {record.path.name} at committed HEAD {base}")
            if warning:
                typer.echo(
                    "GitHub approval unavailable. Recheck onboarding. No draft authorized.",
                    err=True,
                )
            if not queue_only:
                drain(out, db)
            outcome(Run.load(out, db, record.path.name))
    except (ValueError, OSError, sqlite3.Error, subprocess.SubprocessError) as exc:
        if not submitted:
            observations.event("submission", "invalid_submission", repo, out=out)
        raise typer.BadParameter(error_message(exc)) from exc


@app.command()
def draft(
    run_id: str,
    out: Output = DEFAULT,
    target: str | None = None,
    base: str | None = None,
    submit: bool = False,
):
    """Preview locally or reconcile an explicitly authorized draft with --submit."""
    with operation("Draft"), closing(connect(out)) as db:
        record = Run.load(out, db, run_id)
        preview = None
        if target is not None or base is not None:
            if not target or not base or submit or "draft_pr" in record.report:
                raise ValueError(
                    "--target and --base are only for an unconfigured preview"
                )
            preview = dict(target=target, base=base)
        elif not submit and "draft_pr" not in record.report:
            raise ValueError("Supply --target OWNER/REPO --base BRANCH for a preview")
        typer.echo(json.dumps(drafts.draft(record, send=submit, preview=preview)))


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
            ,json_extract(report, '$.after') AS dependencies
            FROM tasks ORDER BY rowid DESC""")
        summaries = [dict(row) for row in rows]
        statuses = {item["run_id"]: item["status"] for item in summaries}
        for item in summaries:
            if deps := item.pop("dependencies"):
                item["after"] = json.loads(deps)
                item["waiting_for"] = {
                    key: statuses.get(key, "missing")
                    for key in item["after"]
                    if statuses.get(key) != "passed"
                }
        if as_json:
            typer.echo(json.dumps(summaries))
            return
        typer.echo("RUN ID                            STATUS    TASK")
        for item in summaries:
            suffix = ""
            if pending := item.get("waiting_for"):
                suffix = " waiting for " + ", ".join(
                    f"{k} ({v})" for k, v in pending.items()
                )
            typer.echo(
                f"{item['run_id']}  {item['status']:9} {item['task_id']}{suffix}"
            )


@app.command("findings")
def list_findings(
    finding_id: Annotated[str | None, typer.Argument()] = None,
    repo: Path = Path("."),
    out: Output = DEFAULT,
):
    """List repository failures or inspect one local finding."""
    with operation("Findings"), findings.database(out, repo) as db:
        typer.echo(
            json.dumps(findings.query(db, out, repo.resolve(), finding_id), indent=2)
        )


@app.command()
def note_finding(
    observation: findings.Observation,
    evidence: Annotated[str, typer.Option()],
    repo: Path = Path("."),
    out: Output = DEFAULT,
):
    """Record an external observation with an opaque evidence hash."""
    repo = repo.resolve()
    with operation("Observation"), findings.database(out, repo) as db:
        typer.echo(findings.note(db, repo, revision(repo), observation, evidence))


@app.command()
def link_finding(
    finding_id: str,
    fix: Annotated[str, typer.Option()],
    regression: Annotated[str, typer.Option()],
    confirm: Annotated[str, typer.Option()],
    repo: Path = Path("."),
    out: Output = DEFAULT,
):
    """Link a later pass of the failed check at a full fix commit. Other observations remain unverified."""
    with operation("Link"), findings.database(out, repo) as db:
        result = findings.link(
            db, out, repo.resolve(), finding_id, fix, regression, confirm
        )
        typer.echo(json.dumps(result, indent=2))


@app.command()
def metrics(out: Output = DEFAULT):
    """Aggregate observed runs in this queue as JSON."""
    with closing(connect(out)) as db:
        reports = (json.loads(row[0]) for row in db.execute("SELECT report FROM tasks"))
        replays = (json.loads(p.read_text()) for p in (out / "replays").glob("*.json"))
        typer.echo(json.dumps(breakdown(reports, replays), indent=2))


@app.command()
def inspect(run_id: str, out: Output = DEFAULT, classify: bool = False):
    """Print a run report as JSON, including configured test integrity outcomes per attempt."""
    with closing(connect(out)) as db:
        try:
            if run_id.startswith("img-"):
                if classify:
                    raise ValueError(
                        "Classification requires a completed candidate manifest"
                    )
                report = final_image.load(db, run_id)[0]
            else:
                run = Run.load(out, db, run_id)
                report = run.report
                if classify:
                    if report["run_id"] != run_id:
                        raise ValueError("Incomplete run evidence")
                    report = dict(report, classification=evidence.classify_run(run))
            typer.echo(json.dumps(report, indent=2))
        except (KeyError, TypeError, OSError, IndexError) as exc:
            raise typer.BadParameter("Incomplete run evidence") from exc
        except (ValueError, sqlite3.Error) as exc:
            raise typer.BadParameter(error_message(exc)) from exc


def read_state(out):
    return closing(
        sqlite3.connect(
            (out / "tasks.sqlite3").resolve().as_uri() + "?mode=ro", uri=True
        )
    )


def read_run(out, run_id):
    with read_state(out) as db:
        return Run.load(out, db, run_id)


@contextmanager
def operation(name, *, as_json=False):
    try:
        yield
    except typer.Exit:
        raise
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
        message = f"{name} unavailable: {error_message(exc)[:500]}"
        if as_json:
            typer.echo(json.dumps({"status": "unavailable", "error": message}))
        else:
            typer.echo(message, err=True)
        raise typer.Exit(2) from exc


@evaluations.command("list")
def list_evaluations():
    """List corpus scenarios and benchmark configurations."""
    typer.echo(
        json.dumps(
            dict(scenarios=[c.name for c in CASES], configs=list(CONFIGS)), indent=2
        )
    )


@evaluations.command("run")
def validate_evaluations(
    out: Output = DEFAULT,
    suite: str = "regression",
    tests: Path | None = typer.Option(
        None,
        exists=True,
        dir_okay=False,
        help="Probe one generated pytest file against both variants.",
    ),
):
    """Validate the paired corpus in Docker without model calls."""
    with operation("Evaluation"):
        report = validate(out, suite, tests)
    typer.echo(json.dumps(report, indent=2))
    if report["test_quality_flags"]:
        raise typer.Exit(1)


@evaluations.command("compare")
def compare_evaluations(
    out: Output = DEFAULT,
    suite: str = "identifiers",
    configs: str = typer.Option(
        ",".join(CONFIGS), help="Comma-separated: one-shot,repair,review."
    ),
    max_retries: int = typer.Option(1, min=0, max=1),
    live: bool = typer.Option(False, "--live"),
    demo: bool = typer.Option(False, "--demo"),
    max_calls: int | None = typer.Option(None, min=1, max=40),
    agent: str | None = None,
    agent_model: str | None = None,
    review_agent: str | None = None,
    review_model: str | None = None,
):
    """Print a budget plan. Execute only with --demo or --live --agent NAME --max-calls N.

    Live review defaults to Codex even for other implementers. Set --review-agent to override it.
    """
    with operation("Benchmark"):
        report = compare(
            out,
            suite,
            configs,
            max_retries,
            live,
            demo,
            max_calls,
            agent=agent,
            agent_model=agent_model,
            review_agent=review_agent,
            review_model=review_model,
        )
    typer.echo(json.dumps(report, indent=2))
    if any(row["status"] == "blocked" for row in report.get("rows", [])):
        raise typer.Exit(3)


@evaluations.command("review")
def evaluate_review(
    out: Output = DEFAULT,
    suite: str = "regression",
    repeat: int = typer.Option(1, min=1, max=10),
    live: bool = typer.Option(
        False, "--live", help="Request live reviews. Requires --max-calls."
    ),
    model: str | None = None,
    review_agent: str | None = None,
    max_calls: int | None = typer.Option(None, min=1, max=40),
    approval: Path | None = None,
    responses: Path | None = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
):
    """Evaluate paired Docker candidates or an approved maintenance review corpus."""
    with operation("Evaluation"):
        if not live and review_agent is not None:
            raise ValueError("--review-agent requires --live")
        if suite == "maintenance":
            from .evaluation import semantic

            if not approval or (responses and live):
                raise ValueError(
                    "Use --approval and provide --responses only for scripted review"
                )
            report = semantic.experiment(
                out,
                repeat,
                live,
                model,
                max_calls,
                reviewer_name(review_agent),
                approval,
                responses=responses,
            )
        else:
            if approval or responses:
                raise ValueError(
                    "Use --suite maintenance for --approval or --responses"
                )
            report = experiment(
                out, suite, repeat, live, model, max_calls, reviewer_name(review_agent)
            )
    if as_json:
        typer.echo(json.dumps(report))
    else:
        typer.echo(f"{report['execution_type']} reviews in {report['directory']}")
        typer.echo(json.dumps(report["metrics"], indent=2))
        if suite == "maintenance":
            typer.echo(
                f"Quality: {report['quality']} · Qualification: {report['qualification']}"
            )
    if (
        report["metrics"]["execution_failures"]
        or report.get("quality") == "below_threshold"
    ):
        raise typer.Exit(1)
    if report.get("qualification") == "unverified":
        raise typer.Exit(2)


@app.command()
def review(
    run_id: Annotated[str | None, typer.Argument()] = None,
    out: Output = DEFAULT,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    base: Annotated[
        str | None,
        typer.Option(help="Compare from the merge base of this ref and --head."),
    ] = None,
    head: Annotated[
        str | None,
        typer.Option(help="Review this commit or ref, ignoring local edits."),
    ] = None,
    working_tree: Annotated[
        bool,
        typer.Option(
            "--working-tree",
            help="Review local edits against HEAD, including eligible untracked files.",
        ),
    ] = False,
    demo: Annotated[
        bool,
        typer.Option(
            "--demo", help="Use --review-fixtures DIR for offline Git review."
        ),
    ] = False,
    review_agent: str | None = None,
    review_model: str | None = None,
    review_fixtures: Path | None = None,
):
    """Fresh advisory review of RUN_ID or a Git change from the repository root. Defaults to live Codex. No checks or repair."""
    with operation("Review", as_json=as_json):
        refs = base is not None or head is not None
        if sum((run_id is not None, working_tree, refs)) != 1 or (
            refs and not (base and head)
        ):
            raise ValueError(
                "Choose exactly one of RUN_ID, --base REF --head REF or --working-tree"
            )
        if review_fixtures and (review_agent is not None or review_model is not None):
            raise ValueError("Scripted review cannot select a live reviewer or model")
        options = dict(
            mode="advisory",
            model=review_model,
            provider=reviewer_name(review_agent),
            fixtures=review_fixtures,
        )
        if run_id is None:
            if demo != bool(review_fixtures):
                raise ValueError(
                    "Scripted Git review requires both --demo and --review-fixtures DIR"
                )
            repo = Path.cwd()
            if out.resolve().is_relative_to(repo):
                raise ValueError("Keep state outside the repository")
            revision(repo)
            scope, request, error = prepare_git(repo, base, head)
            out.mkdir(mode=0o700, parents=True, exist_ok=True)
            if (out / "reviews").is_symlink():
                raise ValueError("Invalid review state directory")
            entry = review_once(out, request, error, scope, **options)
        else:
            if demo:
                raise ValueError(
                    "Saved reviews inherit demo eligibility from the run. Omit --demo"
                )
            with closing(connect(out)) as db, (out / "worker.lock").open("a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as exc:
                    raise ValueError("Worker busy") from exc
                run = Run.load(out, db, run_id)
                if review_fixtures and run.report["agent"] not in ("scripted", "mock"):
                    raise ValueError("Review fixtures are only for demonstration runs")
                entry = evaluate(run, standalone=True, **options)
    if as_json:
        typer.echo(json.dumps(entry, indent=2))
    else:
        typer.echo(f"{entry['scope']} {entry['patch_sha256']} ({entry['policy']})")
        if refs:
            typer.echo(
                f"Base {entry['base_commit']} Head {entry['head_commit']} Merge base {entry['merge_base']}"
            )
        typer.echo(f"Deterministic verification: {entry['verification_status']}")
        show_review(entry)
        typer.echo(
            f"Complete: {entry['complete']}  Next: {entry['recommended_action']}"
        )
    if entry["status"] != "completed":
        raise typer.Exit(2)
    if entry["verdict"] != "passed":
        raise typer.Exit(1)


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
        if (
            not bundle.compatible(m.environment, bundle.environment())
            or m.controller != bundle.controller()
        ):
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
    """Reverify without a coding agent. Image replay reports observed failure evidence separately from the verdict."""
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
                with read_state(out) as db:
                    result = (
                        final_image.replay(db, run_id)
                        if run_id.startswith("img-")
                        else reverify(Run.load(out, db, run_id))
                    )
        finally:
            out.mkdir(mode=0o700, parents=True, exist_ok=True)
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
    review_repair: ReviewRepair = None,
    max_review_repairs: RepairLimit = None,
    review_evidence: Annotated[
        list[str] | None,
        typer.Option(
            help="Link FINDING_ID=VERIFY_RUN_ID to a blocked review. Repeatable. Stays blocked."
        ),
    ] = None,
):
    """Resume a blocked run or attach independent evidence without restarting it."""
    with closing(connect(out)) as db:
        try:
            if max_review_repairs and not review_repair:
                raise ValueError("--max-review-repairs requires --review-repair")
            if review_repair and review_evidence:
                raise ValueError(
                    "Choose evidence attachment or explicit repair authorization"
                )
            if review_evidence and timeout is not None:
                raise ValueError("Evidence attachment does not restart the worker")
            drain(
                out,
                db,
                run_id,
                timeout,
                review_evidence,
                review_repair,
                max_review_repairs,
            )
            outcome(Run.load(out, db, run_id))
        except ValueError as exc:
            observations.event("resume", "resume_rejected", out=out)
            raise typer.BadParameter(error_message(exc)) from exc


@app.command()
def worker(
    ctx: typer.Context,
    out: Output = DEFAULT,
    jobs: Annotated[
        int,
        typer.Option(min=1, max=4, help="Maximum simultaneous tasks (1, 2 or 4)."),
    ] = 1,
    per_repo: Annotated[
        int, typer.Option(min=1, max=2, help="Maximum tasks per Git repository.")
    ] = 1,
):
    """Drain queued tasks and exit. One coordinator per state directory."""
    if jobs == 3 or per_repo > jobs:
        raise typer.BadParameter(
            "Choose --jobs 1, 2 or 4 and --per-repo no greater than --jobs"
        )
    with closing(connect(out)) as db:
        drain(
            out,
            db,
            jobs=jobs,
            per_repo=per_repo,
            installation_lock=ctx.meta.get("installation_lock"),
        )


@app.command()
def onboard(
    project: str = ".",
    repo: Path = typer.Option(..., exists=True, resolve_path=True, file_okay=False),
    write: bool = False,
    github_check: Annotated[
        bool,
        typer.Option(
            "--github", help="Check GitHub identity and default branch online."
        ),
    ] = False,
    github_remote: str | None = None,
    approve_drafts: str | None = None,
    disable_drafts: bool = False,
    approve_issues: str | None = None,
    disable_issues: bool = False,
    github_ci: Annotated[
        bool,
        typer.Option("--github-ci", help="Preview offline PR verification callers."),
    ] = False,
    controller: Annotated[
        bool,
        typer.Option(
            "--controller", help="Include legacy GitHub App reconciliation and policy."
        ),
    ] = False,
    automerge: Annotated[
        bool,
        typer.Option(
            "--automerge",
            help="Preview offline Actions reconciliation and a report-only starter policy.",
        ),
    ] = False,
    check: Annotated[
        bool,
        typer.Option("--check", help="Check local GitHub CI files without writing."),
    ] = False,
    factorylight_sha: Annotated[
        str | None,
        typer.Option(
            help="Reviewed commit. Automerge defaults to the packaged release pin. "
            "Required for development builds and other CI writes."
        ),
    ] = None,
    base: Annotated[
        str | None, typer.Option(help="Controller base branch (default: main).")
    ] = None,
):
    """Inspect local metadata. With --write create a config or requested CI files."""
    try:
        issue_action = approve_issues is not None or disable_issues
        draft_action = approve_drafts is not None or disable_drafts
        if github_ci:
            from .downstream_onboard import onboard_ci

            if (
                project != "."
                or github_check
                or github_remote is not None
                or issue_action
                or draft_action
            ):
                raise ValueError(
                    "Run --github-ci separately at the repository root, without GitHub access or approvals"
                )
            info = onboard_ci(
                repo,
                factorylight_sha,
                "main" if base is None else base,
                controller,
                write,
                check,
                automerge=automerge,
            )
            typer.echo(json.dumps(info, indent=2))
            if check and not info["local_ok"]:
                raise typer.Exit(2)
            return
        if (
            check
            or controller
            or automerge
            or factorylight_sha is not None
            or base is not None
        ):
            raise ValueError(
                "Use --github-ci with --check, --controller, --automerge, --factorylight-sha or --base"
            )
        if issue_action and draft_action:
            raise ValueError("Manage issue and draft approvals separately")
        if write and (issue_action or draft_action):
            raise ValueError("Approve GitHub separately from writing project files")
        if "" in (approve_drafts, approve_issues):
            raise ValueError("Confirm HOST/OWNER/REPO")
        head = revision(repo)
        root = repo / project
        if not root.is_relative_to(repo) or root.resolve() != root:
            raise ValueError("Select a project inside the repository")
        if project != "." and write:
            raise ValueError("Use a versioned profile with command cwd for subprojects")
        info = discover(root)
        config = safe_file(repo, ".factory/config.toml")
        if write:
            config.parent.mkdir(exist_ok=True)
            with config.open("x") as f:
                print("checks = " + json.dumps(info["suggested_checks"]), file=f)
        info.update(head=head, configured=config.exists())
        if config.exists() and "harness" in tomllib.loads(config.read_text()):
            spec = parse(config.read_bytes())
            info.update(
                capabilities=spec.capabilities,
                commands={job.name: job.command for job in spec.commands},
            )
        else:
            checks = (
                project_checks(repo) if config.exists() else info["suggested_checks"]
            )
            info["commands"] = {name: PRESETS[name] for name in checks}
        if not info.get("capabilities") and not info["commands"]:
            info["limitations"].append(
                "No checks selected. Choose reviewed Python presets or a versioned harness before committing. An empty list cannot verify changes."
            )
        elif write:
            info["next_step"] = (
                "Review and commit .factory/config.toml, then run factory doctor --repo ."
            )
        info["github"] = github.inspect(
            repo,
            online=github_check,
            remote=github_remote,
            approve=approve_issues or approve_drafts,
            disable=disable_issues or disable_drafts,
            issue_home=observations.home() if issue_action else None,
        )
        if (github_check or draft_action or issue_action) and info["github"].get(
            "issue"
        ):
            observations.event("onboarding", "github_configuration", repo)
            typer.echo(json.dumps(info, indent=2))
            raise typer.Exit(2)
        ready = bool(info.get("capabilities") or info["commands"])
        observations.event(
            "onboarding", "configured" if ready else "unsupported", repo, success=ready
        )
        typer.echo(json.dumps(info, indent=2))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        if not (github_ci or automerge):
            observations.event("onboarding", "invalid_configuration", repo)
        raise typer.BadParameter(error_message(exc)) from exc


@app.command()
def diff(run_id: str, out: Output = DEFAULT):
    """Print the saved patch after checking its digest."""
    from .replay import read_checked

    with operation("Diff"):
        run = read_run(out, run_id)
        typer.echo(
            read_checked(run.path / "change.patch", run.report["patch_sha256"]),
            nl=False,
        )


@app.command()
def verify(
    ctx: typer.Context,
    repo: Path = Path("."),
    task: Path | None = None,
    verification: Path | None = None,
    capability: Literal["browser", "commands", "data"] | None = None,
    as_json: bool = typer.Option(False, "--json"),
    out: Output = DEFAULT,
):
    """Verify working tree edits without an agent. Use committed checks or external acceptance. Standalone pytest integrity supports report mode only."""
    protect(ctx, notify=True)
    from .harness.local import HiddenEdit, local

    repo = repo.resolve()
    if out.resolve().is_relative_to(repo):
        raise typer.BadParameter("Keep state outside the repository")
    with operation("Verification", as_json=as_json), closing(connect(out)) as db:
        base = revision(repo)
        hints = {}
        try:
            run = local(
                out,
                db,
                repo,
                base,
                task,
                verification or (task.parent / "verification.toml" if task else None),
                capability,
                hints=None if as_json else hints,
            )
        except HiddenEdit as exc:
            typer.echo(str(exc), err=True)
            if as_json:
                typer.echo(json.dumps({"status": "failed", "error": str(exc)}))
            raise typer.Exit(1) from exc
        result = run.report["attempts"][0]
        out_arg = (
            ""
            if out == Path(os.getenv("FACTORY_HOME", DEFAULT)).resolve()
            else f" --out {shlex.quote(str(out))}"
        )
        rerun = f"factory replay {run.path.name}{out_arg}"
        if as_json:
            typer.echo(
                json.dumps({**run.report, "artifacts": str(run.path), "rerun": rerun})
            )
        else:
            from .harness import diagnosis

            checks = result.get("project_checks", [])
            feedback = result.get("feedback")
            if feedback and (not checks or checks[0]["name"] == "application"):
                typer.echo(feedback)
            for check in checks:
                typer.echo(diagnosis(check))
                if hint := hints.get(check["name"]):
                    typer.echo(f"  {hint}")
            if result["status"] != "passed":
                typer.echo(f"factory inspect {run.path.name}{out_arg}")
            typer.echo(
                f"{run.report['mode']} {result['status']} · {run.path} · {rerun}"
            )
        if result["status"] != "passed":
            raise typer.Exit(1)


@app.command()
def verify_image(
    image: str,
    verification: Annotated[Path, typer.Option()],
    repo: Path = Path("."),
    out: Output = DEFAULT,
):
    """Check a prebuilt image independently of candidate acceptance."""
    repo = repo.resolve()
    if out.resolve().is_relative_to(repo):
        raise typer.BadParameter("Keep state outside the repository")
    with operation("Image verification", as_json=True), closing(connect(out)) as db:
        result = final_image.record(db, repo, revision(repo), image, verification)
    observations.capture(out, observations.image, result, repo=repo)
    typer.echo(json.dumps(result, indent=2))
    if result["status"] != "passed":
        raise typer.Exit(2 if result["status"] == "blocked" else 1)


@app.command()
def prepare(
    ctx: typer.Context,
    operator: Annotated[Path, typer.Option()],
    tool: Annotated[Literal["pip", "uv", "npm"], typer.Option()],
    repo: Path = Path("."),
    project: str = ".",
    image: str | None = None,
):
    """Build a local image from approved locked dependencies without project code."""
    attempt = Preparation()
    project_id = None
    outcome, reason = "failed", "interrupted"
    image = image or ("factory-deps:npm" if tool == "npm" else "factory-deps:python")
    try:
        protect(ctx)
        repo = repo.resolve()
        revision(repo)
        project_id = hashlib.sha256(os.fsencode((repo / project).resolve())).hexdigest()
        result = dependencies.prepare(
            operator, repo, project, tool, image, attempt=attempt
        )
        outcome, reason = "success", "prepared"
    except typer.BadParameter:
        outcome, reason = "blocked", "coordination_unavailable"
        raise
    except dependencies.RegistryError as exc:
        reason = exc.reason or attempt.stage + "_rejected"
        outcome = (
            "failed"
            if reason == "hash_mismatch" or attempt.stage in ("build", "receipt")
            else "blocked"
        )
        raise typer.BadParameter(str(exc)) from None
    except (
        ValueError,
        OSError,
        RuntimeError,
        subprocess.SubprocessError,
        KeyError,
        TypeError,
        AttributeError,
        IndexError,
    ):
        outcome, reason = "failed", attempt.stage + "_error"
        raise typer.BadParameter(
            "Invalid project, operator inputs or unavailable preparation tools"
        ) from None
    finally:
        try:
            out = Path(os.getenv("FACTORY_HOME", DEFAULT))
            attempt.save(out, repo, project_id, tool, outcome, reason)
        except (OSError, ValueError, RuntimeError, sqlite3.Error, ImportError):
            typer.echo(
                "Preparation history unavailable. Check writable private FACTORY_HOME outside the repository.",
                err=True,
            )
    typer.echo(json.dumps(dict(image=image, **result), indent=2))


@app.command()
def doctor(
    ctx: typer.Context,
    out: Output = DEFAULT,
    repo: Path = Path("."),
    verification: Path | None = None,
    operator: Path | None = None,
    connect: bool = False,
    github_check: Annotated[
        bool,
        typer.Option(
            "--github",
            help="Check GitHub authentication, identity and permissions online.",
        ),
    ] = False,
):
    """Check verification prerequisites. Run verify to test application dependencies."""
    protect(ctx)
    from .harness import browser_check
    from .harness.config import resolve
    from .harness.local import policy
    from .verification.engine import check_engine, image_id
    from .workspace import snapshot

    repo = repo.resolve()
    issues = []
    data = dict(
        storage=findings.storage(out, ctx.get_parameter_source("out").name.lower()),
        head=None,
        docker="unavailable",
        configuration="unchecked",
        issues=issues,
        scope="Prerequisites only. Run factory verify to test application dependencies.",
    )
    try:
        data["head"] = revision(repo)
    except (OSError, ValueError, subprocess.SubprocessError):
        issues.append("Install Git and select a repository root with a committed HEAD.")

    try:
        check_engine()
        data["docker"] = "ready"
    except ValueError as exc:
        data["docker"] = "unsupported"
        issues.append(str(exc))
    except (OSError, subprocess.SubprocessError):
        issues.append(
            "Install or start Docker and check daemon permissions with docker info."
        )
    data["environment_ready"] = bool(data["head"]) and data["docker"] == "ready"

    with TemporaryDirectory() as tmp:
        kinds = set()
        if data["head"]:
            try:
                if git(
                    repo,
                    "status",
                    "--porcelain",
                    "--untracked-files=all",
                    "--",
                    ".factory",
                ):
                    data["configuration"] = "uncommitted"
                    raise ValueError(
                        "Review and commit or revert changes under .factory before verifying."
                    )
                if verification and verification.resolve().is_relative_to(repo):
                    raise ValueError(
                        "Keep the trusted --verification profile outside the target repository."
                    )
                root = Path(tmp) / "source"
                snapshot(repo, root, data["head"])
                if not verification and not (root / ".factory/config.toml").exists():
                    data["configuration"] = "missing"
                    raise ValueError(
                        "Run factory onboard --repo . --write, review checks and commit .factory/config.toml, or supply an external --verification PATH."
                    )
                path, _, spec = policy(root, verification, None)
                inputs(
                    path,
                    spec,
                    repo if verification else root,
                    development=not verification,
                )
                if isinstance(spec, Harness):
                    kinds = {
                        job.dependencies for job in spec.commands if job.dependencies
                    }
                data["configuration"] = "external" if verification else "committed"
                data["capabilities"] = (
                    spec.capabilities if isinstance(spec, Harness) else ["legacy"]
                )
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                if data["configuration"] == "unchecked":
                    data["configuration"] = "invalid"
                issues.append(error_message(exc)[:500])

        if operator:
            try:
                machine = dependencies.diagnose(
                    operator,
                    repo,
                    connect and data["configuration"] not in ("invalid", "uncommitted"),
                    kinds or None,
                )
                data["operator"] = machine
                issues.extend(
                    base["error"]
                    for base in machine["bases"].values()
                    if "error" in base
                )
                if connect and machine["offline"]:
                    issues.append("Offline mode. Connections untested")
                elif connect and any(
                    v != "reachable"
                    for k in ("host", "build_container")
                    for v in machine[k].values()
                ):
                    issues.append("Operator endpoint checks failed")
            except dependencies.RegistryError as exc:
                issues.append(str(exc))
            except (ValueError, OSError, subprocess.SubprocessError):
                issues.append("Invalid operator settings or unavailable tools")
        elif connect:
            issues.append("Connection checks require --operator")
        if kinds:
            try:
                data["dependencies"] = dependencies.validate(
                    root, spec, bases=data.get("operator", {}).get("bases")
                )
            except dependencies.RegistryError as exc:
                issues.append(str(exc))

    if not issues:
        try:
            if isinstance(spec, Harness):
                data["images"] = {}
                resolve(spec, data["images"])
                if spec.browser:
                    data["browser"] = browser_check(spec, None)
            else:
                data["image"] = image_id(spec.image)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            issues.append(
                f"{error_message(exc)[:500]}. Build or load the trusted images and check their dependencies."
            )
    data["verification_ready"] = not issues
    if data["head"]:
        data["github"] = github.inspect(repo, online=github_check)
        if github_check and (
            data["github"].get("issue")
            or data["github"]["approval"] == "renew_required"
        ):
            issues.append(data["github"].get("issue", "Renew GitHub draft approval"))
    typer.echo(json.dumps(data, indent=2))
    if issues:
        raise typer.Exit(2)
