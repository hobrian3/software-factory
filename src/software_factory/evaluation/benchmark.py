"""Matched provider runs. The hidden oracle executes only after delivery has stopped."""

import os
import shutil
from contextlib import closing

from ..artifacts import connect, write
from ..metrics import measurements
from . import delivery, holdout, ratio, select, setup
from .corpus import BASE

# One-shot adapter baselines still use the common sandbox and external scorer.
CONFIGS = {
    "A": ("codex", None),
    "B": ("copilot", None),
    "C": ("codex", None),
    "D": ("copilot", None),
    "E": ("codex", "codex"),
    "F": ("copilot", "copilot"),
    "G": ("codex", "copilot"),
    "H": ("copilot", "codex"),
}


def plan(configs, count, retries, models):
    if (
        not configs
        or len(set(configs)) != len(configs)
        or not set(configs) <= CONFIGS.keys()
    ):
        raise ValueError("Select distinct configurations A through H")
    rows = []
    for key in configs:
        agent, reviewer = CONFIGS[key]
        standalone = key in "AB"
        limit = 0 if standalone else retries
        calls = count * (1 + limit)
        rows.append(
            dict(
                config=key,
                mode="standalone" if standalone else "factory",
                agent=agent,
                agent_model=models.get(agent),
                review_agent=reviewer,
                review_model=models.get(reviewer),
                review_mode="enforced" if reviewer else "off",
                max_retries=limit,
                implementation_calls_max=calls,
                review_calls_max=calls if reviewer else 0,
            )
        )
    return rows


def metrics(rows):
    count = len(rows)
    repaired = [r for r in rows if r["attempts"] > 1]
    return dict(
        tasks=count,
        task_completion_rate=ratio(sum(r["status"] == "passed" for r in rows), count),
        acceptance_success_rate=ratio(
            sum(r["acceptance"] == "passed" for r in rows), count
        ),
        hidden_success_rate=ratio(sum(r["hidden"] == "passed" for r in rows), count),
        hidden_evaluated=sum(r["hidden"] is not None for r in rows),
        repair_attempts=sum(max(0, r["attempts"] - 1) for r in rows),
        repair_effectiveness=ratio(
            sum(r["status"] == "passed" and r["hidden"] == "passed" for r in repaired),
            len(repaired),
        ),
        intervention_required_rate=ratio(
            sum(r["status"] == "blocked" for r in rows), count
        ),
        human_intervention_rate=ratio(sum(r["resumes"] > 0 for r in rows), count),
        execution_seconds=round(sum(r["execution_seconds"] for r in rows), 3),
        review_seconds=round(sum(r["review_seconds"] for r in rows), 3),
        implementation_calls=sum(r["implementation_calls"] for r in rows),
        review_calls=sum(r["review_calls"] for r in rows),
        **measurements(rows),
    )


def trial(directory, db, repo, case, config, demo):
    settings = {
        k: config[k]
        for k in ("agent", "agent_model", "review_agent", "review_model", "review_mode")
    }
    if demo:
        settings.update(
            agent="scripted",
            proposals=[BASE.replace("return None", "return False"), case.render(False)],
        )
    run = delivery(directory, db, repo, case, retries=config["max_retries"], **settings)
    r = run.report
    attempts = r["attempts"]
    reviews = r.get("reviews", [])
    calls = r.get("agent_calls", [])
    last = attempts[-1] if attempts else {}
    acceptance = last.get("status") if "exit_code" in last else None
    hidden = holdout(run, case) if r["status"] == "passed" else None
    return dict(
        config=config["config"],
        scenario=case.name,
        run_id=r["run_id"],
        execution_type=r["execution_type"],
        agent=r["agent"],
        agent_model=r["agent_model"],
        review_agent=r["review_agent"],
        review_model=r["review_model"],
        review_mode=r["review_mode"],
        base_commit=r["base_commit"],
        image_id=r.get("image_id"),
        patch_sha256=r.get("patch_sha256"),
        status=r["status"],
        acceptance=acceptance,
        hidden=hidden,
        attempts=len(attempts),
        resumes=r.get("resumes", 0),
        implementation_calls=len(calls),
        review_calls=len(reviews),
        execution_seconds=r["execution_seconds"],
        review_seconds=sum(v["duration_seconds"] for v in reviews),
        **measurements(calls + reviews),
    )


def compare(out, suite, configs, retries, live, demo, max_calls, models):
    cases = select(suite)
    matrix = plan(configs, len(cases), retries, models)
    budget = sum(c["implementation_calls_max"] + c["review_calls_max"] for c in matrix)
    if live and demo or not live and (max_calls or any(models.values()) and demo):
        raise ValueError("Live and scripted settings cannot be combined")
    report = dict(
        version=1,
        execution_type="live" if live else "scripted" if demo else "plan",
        suite=suite,
        configurations=matrix,
        max_calls=budget,
        estimated_cost_usd=None,
    )
    if not live and not demo:
        return report
    if live:
        if not max_calls or budget > max_calls:
            raise ValueError(
                f"Live benchmark requires --max-calls of at least {budget}"
            )
        providers = {c[k] for c in matrix for k in ("agent", "review_agent") if c[k]}
        for provider in sorted(providers):
            if not shutil.which(provider):
                raise ValueError(f"{provider} is unavailable on PATH")
        if "copilot" in providers and not os.getenv("COPILOT_GITHUB_TOKEN"):
            raise ValueError("Missing COPILOT_GITHUB_TOKEN")
    directory, repo = setup(out)
    report.update(directory=str(directory), rows=[], metrics={})
    with closing(connect(directory)) as db:
        for config in matrix:
            group = []
            for case in cases:
                row = trial(directory, db, repo, case, config, demo)
                group.append(row)
                report["rows"].append(row)
                report["metrics"][config["config"]] = metrics(group)
                write(directory / "comparison.json", report)
    return report
