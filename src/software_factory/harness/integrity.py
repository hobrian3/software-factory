"""Compare bounded project observations independently of trusted acceptance."""

import hashlib
import json
import re
from collections import Counter
from pathlib import Path

WORKER = Path(__file__).with_name("pytest_worker.py")
MARKER = b"\nFACTORY-PYTEST-1 "


def fingerprint(job, dependencies):
    return hashlib.sha256(
        WORKER.read_bytes()
        + json.dumps([job.model_dump(), dependencies], sort_keys=True).encode()
    ).hexdigest()


def observe(job, dependencies, code, raw):
    record = dict(
        version=1,
        check=job.name,
        runtime_sha256=fingerprint(job, dependencies),
        exit_code=code,
        status="unverified",
        reason="incomplete_report",
    )
    logs, marker, data = raw.partition(MARKER)
    if not marker or len(data) > 512000:
        return record, logs
    try:
        reported, selected, excluded, rows = json.loads(data)
        if (
            type(reported) is not int
            or reported != code
            or code not in (0, 1)
            or not all(isinstance(v, list) for v in (selected, excluded, rows))
            or not selected
            or len(selected) + len(excluded) > 1000
            or not all(re.fullmatch("[a-f0-9]{64}", key) for key in selected + excluded)
            or len(set(selected + excluded)) != len(selected) + len(excluded)
        ):
            raise ValueError
        cases = dict.fromkeys(excluded, "deselected")
        phases = {key: {} for key in selected}
        for key, when, status in rows:
            current = phases[key]
            if when in current or status not in (
                "passed",
                "failed",
                "skipped",
                "xfail",
                "xpass",
                "strict_xpass",
            ):
                raise ValueError
            current[when] = status
        failures = False
        for key, events in phases.items():
            setup, end = events["setup"], events["teardown"]
            if list(events) != (
                ["setup", "call", "teardown"]
                if setup == "passed"
                else ["setup", "teardown"]
            ) or {setup, end} & {"xpass", "strict_xpass"}:
                raise ValueError
            if end != "passed":
                cases[key] = "teardown_" + end
            elif setup != "passed":
                cases[key] = "setup_failed" if setup == "failed" else setup
            else:
                cases[key] = events["call"]
            failures |= bool(set(events.values()) & {"failed", "strict_xpass"})
        if failures != bool(code):
            raise ValueError
        record.update(
            status="complete",
            reason=None,
            cases=cases,
            phases=phases,
            counts=dict(Counter(cases.values())),
        )
    except (ValueError, TypeError, KeyError, RecursionError):
        record["reason"] = "inconsistent_report"
    return record, logs


def compare(base, candidate):
    before, after = (item.get("pytest", {}) for item in (base, candidate))
    for side, record in (("baseline", before), ("candidate", after)):
        if record.get("status") != "complete":
            return dict(
                decision="unverified",
                reason=side + "_" + record.get("reason", "unavailable"),
            )
    if before["runtime_sha256"] != after["runtime_sha256"]:
        return dict(decision="unverified", reason="runtime_changed")
    old, new = before["cases"], after["cases"]
    lost = {
        k: new.get(k, "missing")
        for k, v in old.items()
        if v == "passed" and new.get(k) != "passed"
    }
    added = Counter(new[k] for k in new.keys() - old.keys())
    return dict(
        decision="failed" if lost else "passed",
        reason="lost_passing_tests" if lost else None,
        lost=lost,
        affected=dict(Counter(lost.values())),
        added=dict(added),
        unchanged=dict(Counter(v for k, v in old.items() if new.get(k) == v)),
    )


def decision(
    policy,
    baseline,
    result,
    *,
    run_id,
    base_commit,
    candidate_sha256,
    patch_sha256,
    attempt,
    verification_sha256,
    baseline_sha256,
):
    return dict(
        version=1,
        mode=policy.mode,
        check=policy.check,
        run_id=run_id,
        base_commit=base_commit,
        candidate_sha256=candidate_sha256,
        patch_sha256=patch_sha256,
        attempt=attempt,
        verification_sha256=verification_sha256,
        baseline_sha256=baseline_sha256,
        **compare(baseline, result),
    )


def enforce(result):
    evidence = result["test_integrity"]
    if evidence["mode"] != "enforce":
        return
    if evidence["decision"] == "unverified":
        previous = result.get("output", "") if result["status"] != "passed" else ""
        raise RuntimeError(
            (previous + " " if previous else "")
            + "Test integrity unverified: "
            + evidence["reason"]
        )
    if result["status"] == "passed" and evidence["decision"] == "failed":
        result.update(
            status="failed",
            exit_code=1,
            output="Project test integrity: previously passing tests no longer pass. Restore their execution.",
        )
