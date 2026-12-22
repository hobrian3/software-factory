"""Container-only pytest plugin. Emit no test names, values or captured text."""

import hashlib
import json
import sys

import pytest

LIMIT = 1000
selected = []
excluded = []
phases = []
collected = finished = invalid = False


def identity(item):
    return hashlib.sha256(item.nodeid.encode()).hexdigest()


def pytest_collectreport(report):
    global invalid
    invalid |= report.failed


def pytest_deselected(items):
    global invalid
    invalid |= len(excluded) + len(items) > LIMIT
    if not invalid:
        excluded.extend(map(identity, items))


def pytest_collection_finish(session):
    global collected, invalid
    invalid |= (
        collected
        or len(session.items) > LIMIT
        or bool(getattr(session.config.option, "numprocesses", None))
    )
    collected = True
    if not invalid:
        selected.extend(map(identity, session.items))


def pytest_runtest_logreport(report):
    global invalid
    invalid |= len(phases) >= 3 * LIMIT
    if not invalid:
        outcome = report.outcome
        if hasattr(report, "wasxfail"):
            outcome = {"skipped": "xfail", "passed": "xpass"}.get(outcome, outcome)
        elif report.failed and str(report.longrepr).startswith("[XPASS(strict)]"):
            outcome = "strict_xpass"
        phases.append((identity(report), report.when, outcome))


def pytest_sessionfinish(session, exitstatus):
    global finished, invalid
    invalid |= finished or session.testscollected != len(selected)
    finished = True


if __name__ == "__main__":
    code = pytest.main(sys.argv[1:], plugins=[sys.modules[__name__]])
    if collected and finished and not invalid:
        print(
            "\nFACTORY-PYTEST-1 "
            + json.dumps([code, selected, excluded, phases], separators=(",", ":"))
        )
    sys.exit(code)
