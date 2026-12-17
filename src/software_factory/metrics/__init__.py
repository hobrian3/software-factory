from collections import Counter

from ..agents import LIVE_AGENTS
from ..artifacts import review_repairs


def measurements(calls):
    fields = (
        "input_tokens",
        "cached_input_tokens",
        "output_tokens",
        "reasoning_output_tokens",
        "cost_usd",
    )
    usage = dict.fromkeys(fields, 0)
    samples = dict.fromkeys(fields, 0)
    for call in calls:
        values = call.get("usage") or {}
        for field in fields:
            value = values.get(field)
            if type(value) in (int, float):
                usage[field] += value
                samples[field] += 1
    return {
        "usage": {key: usage[key] if samples[key] else None for key in fields},
        "usage_samples": samples,
    }


def summarize(reports):
    """Summarize one SQLite row per run, including runs that were resumed."""
    calls = []
    statuses = Counter()
    failures = Counter()
    started = 0
    first_passes = repairs = timed = duration = 0

    for report in reports:
        status = report["status"]
        statuses[status] += 1
        if status != "queued" or report.get("started"):
            started += 1

        attempts = report.get("attempts", [])
        repairs += max(0, len(attempts) - 1)
        if status == "passed" and len(attempts) == 1:
            first_passes += 1
        for attempt in attempts:
            outcome = attempt.get("status")
            if outcome in {"failed", "rejected", "timeout", "repeated"}:
                failures[outcome] += 1

        baseline = report.get("baseline") or {}
        if status == "failed" and baseline.get("status") == "passed":
            failures["baseline_passed"] += 1
        if (
            status == "blocked"
            or report.get("block_count", 0) > 0
            or report.get("resumes", 0) > 0
        ):
            failures["blocked"] += 1

        seconds = report.get("execution_seconds")
        if type(seconds) in (int, float):
            duration += seconds
            timed += 1

        calls.extend(report.get("agent_calls") or [])

    passed = statuses["passed"]
    failed = statuses["failed"]
    completed = passed + failed
    blocked = failures["blocked"]
    return {
        "total_runs": statuses.total(),
        "total_executions": started,
        "completed": completed,
        "status_counts": dict(statuses),
        "success_rate": passed / completed if completed else None,
        "failure_rate": failed / completed if completed else None,
        "first_attempt_success_rate": first_passes / completed if completed else None,
        "repair_attempts": repairs,
        "blocked_runs": blocked,
        "blocked_rate": blocked / started if started else None,
        "failure_categories": dict(failures),
        "duration_seconds": duration if timed else None,
        "timed_runs": timed,
        **measurements(calls),
        "agent_calls": len(calls),
    }


def generation_type(report):
    legacy = {"mock": "scripted", **dict.fromkeys(LIVE_AGENTS, "live")}
    return report.get("execution_type") or legacy.get(report.get("agent"), "unknown")


def review_metrics(reports, kind):
    reviews = [
        review
        for r in reports
        for review in r.get("reviews", [])
        if review["execution_type"] == kind
    ]
    ids = {r["review_id"] for r in reviews}
    repairs = [a for r in reports for a in review_repairs(r) if a["review_id"] in ids]
    completed = [r for r in reviews if r["status"] == "completed"]
    findings = [f for r in completed for f in r["findings"]]
    return dict(
        total_reviews=len(reviews),
        execution_failures=len(reviews) - len(completed),
        pass_rate=sum(r["verdict"] == "passed" for r in completed) / len(completed)
        if completed
        else None,
        verdicts=dict(Counter(r["verdict"] for r in completed)),
        by_severity=dict(Counter(f["severity"] for f in findings)),
        by_category=dict(Counter(f["category"] for f in findings)),
        repair_attempts=len(repairs),
        repair_success_rate=sum(a["outcome"] == "passed" for a in repairs)
        / len(repairs)
        if repairs
        else None,
        duration_seconds=round(sum(r["duration_seconds"] for r in reviews), 3)
        if reviews
        else None,
        **measurements(reviews),
    )


def breakdown(reports, replays):
    reports = list(reports)
    groups = {"live": [], "scripted": [], "unknown": []}
    for report in reports:
        groups.setdefault(generation_type(report), []).append(report)
    rows = list(replays)
    completed = [r for r in rows if "matches" in r]
    return {
        **{kind: summarize(group) for kind, group in groups.items()},
        "by_agent": {
            provider: summarize(
                [r for r in groups["live"] if r.get("agent") == provider]
            )
            for provider in LIVE_AGENTS
        },
        "reviews": {
            kind: review_metrics(reports, kind) for kind in ("live", "scripted")
        },
        "replay": {
            "total_executions": len(rows),
            "unavailable": len(rows) - len(completed),
            "matches": sum(r["matches"] for r in completed),
            "match_rate": sum(r["matches"] for r in completed) / len(completed)
            if completed
            else None,
            "verified_passes": sum(
                r["matches"] and r["replayed"]["status"] == "passed" for r in completed
            ),
            "duration_seconds": sum(r["duration_seconds"] for r in completed)
            if completed
            else None,
            "agent_calls": 0,
        },
    }
