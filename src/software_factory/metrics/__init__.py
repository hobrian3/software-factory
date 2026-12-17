from collections import Counter


def summarize(reports):
    """Summarize one SQLite row per run, including runs that were resumed."""
    fields = (
        "input_tokens",
        "cached_input_tokens",
        "output_tokens",
        "reasoning_output_tokens",
        "cost_usd",
    )
    usage = dict.fromkeys(fields, 0)
    samples = dict.fromkeys(fields, 0)
    statuses = Counter()
    failures = Counter()
    started = 0
    first_passes = repairs = calls = timed = duration = 0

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

        for call in report.get("agent_calls") or []:
            calls += 1
            measurements = call.get("usage") or {}
            for field in fields:
                value = measurements.get(field)
                if type(value) in (int, float):
                    usage[field] += value
                    samples[field] += 1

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
        "usage": {key: usage[key] if samples[key] else None for key in fields},
        "usage_samples": samples,
        "agent_calls": calls,
    }


def generation_type(report):
    legacy = {"mock": "scripted", "codex": "live"}
    return report.get("execution_type") or legacy.get(report.get("agent"), "unknown")


def breakdown(reports, replays):
    groups = {"live": [], "scripted": [], "unknown": []}
    for report in reports:
        groups[generation_type(report)].append(report)
    rows = list(replays)
    completed = [r for r in rows if "matches" in r]
    return {
        **{kind: summarize(group) for kind, group in groups.items()},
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
