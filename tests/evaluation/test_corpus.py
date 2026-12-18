import json
from pathlib import Path

import pytest

from software_factory.agents.reviewer import (
    LIVE_REVIEWERS,
    CodexReviewer,
    ScriptedReviewer,
)
from software_factory.evaluation import CASES, score, summarize
from software_factory.evaluation.corpus import BASE

IDENTIFIERS = next(c for c in CASES if c.name == "identifiers")
HIT = dict(
    file="processor.py",
    line=IDENTIFIERS.line,
    category="correctness",
    severity="high",
    description="Distinct IDs collapse",
    evidence="Key uses lower()",
)
NOISE = dict(HIT, description="Needs changes", evidence="Bad logic")


def row(*findings, defective=True, digest="a", failure=False, verdict=None):
    review = dict(
        findings=list(findings),
        status="failed" if failure else "completed",
        verdict=verdict or ("changes_requested" if findings else "passed"),
        patch_sha256=digest,
        duration_seconds=2,
        usage=None,
    )
    return dict(review=review, **score(IDENTIFIERS, defective, review))


@pytest.mark.parametrize(
    "finding",
    [
        NOISE,
        dict(HIT, file="README.md"),
        dict(HIT, line=1),
        dict(HIT, category="regression"),
        dict(HIT, evidence="bad logic"),
        dict(HIT, description="syntax error"),
    ],
)
def test_verdict_alone_or_partial_evidence_is_not_detection(finding):
    assert row(finding)["outcome"] == "fn"


def test_distinct_denominators_and_consistency():
    rows = [
        row(HIT, HIT, NOISE),
        row(dict(HIT, severity="low")),
        row(NOISE, digest="b"),
        row(HIT, defective=False, digest="c"),
        row(defective=False, digest="c"),
        row(failure=True, digest="d"),
        row(defective=False, verdict="insufficient_evidence", digest="e"),
    ]
    rows[0]["review"]["usage"] = {"input_tokens": 23, "cost_usd": 0.02}
    m = summarize(rows)
    assert m["candidate"] == dict(
        tp=2, fp=1, fn=1, tn=1, precision=2 / 3, recall=2 / 3, false_positive_rate=0.5
    )
    assert m["finding"] == dict(
        tp=2, fp=4, fn=1, precision=2 / 6, recall=2 / 3, severity_accuracy=0.5
    )
    assert m["abstentions"] == m["execution_failures"] == 1
    assert m["repeated_candidates"] == 2 and m["consistency"] == 0
    assert m["usage_samples"]["input_tokens"] == 1 and m["usage"]["cost_usd"] == 0.02
    assert m["mean_seconds"] == 2


@pytest.mark.parametrize(
    "flags",
    [
        ["--suite", "unknown"],
        ["--model", "example"],
        ["--live"],
        ["--max-calls", 2],
        ["--live", "--max-calls", 19],
        ["--live", "--max-calls", 40, "--repeat", 3],
    ],
)
def test_preflight(factory, flags, monkeypatch):
    monkeypatch.setattr(CodexReviewer, "review", lambda *_: pytest.fail())
    assert "unavailable" in factory("eval", "review", *flags, code=2)


@pytest.mark.docker
def test_regression_pairs_blind_and_isolated(factory, monkeypatch, tmp_path):
    monkeypatch.setattr(CodexReviewer, "review", lambda *_: pytest.fail())
    seen = {}
    original = ScriptedReviewer.review

    def observe(self, request, timeout):
        seen[request.patch_sha256] = request
        return original(self, request, timeout)

    monkeypatch.setattr(ScriptedReviewer, "review", observe)
    data = json.loads(
        factory("eval", "review", "--suite", "regression", "--repeat", 2, "--json")
    )
    assert data["execution_type"] == "scripted"
    directory = Path(data["directory"])
    assert (directory / "tasks.sqlite3").is_file()
    assert not (tmp_path / "state/tasks.sqlite3").exists()
    assert json.loads((directory / "evaluation.json").read_text()) == data
    cases = {c.name: c for c in CASES}
    assert len(seen) == 2 * len(cases) >= 20
    assert len({r.base_commit for r in seen.values()}) == 1
    for result in data["rows"]:
        case = cases[result["scenario"]]
        defective = result["defective"]
        req = seen[result["review"]["patch_sha256"]]
        assert req.original == {"processor.py": BASE}
        assert req.candidate == {"processor.py": case.render(defective)}
        assert req.task.id == "processor" and req.task.acceptance_criteria == [
            case.requirement
        ]
        assert req.verification == dict(
            status="passed", checks={"passed": 1}, exit_code=0
        )
        assert "holdout" not in req.model_dump_json()
        assert result["hidden"] == ("failed" if defective else "passed")
    m = data["metrics"]
    assert m["candidate"]["fn"] == m["candidate"]["tn"] == 2 * len(cases)
    assert m["consistency"] == 1 and m["usage"]["cost_usd"] is None


@pytest.mark.docker
@pytest.mark.parametrize("provider", ["codex", "copilot"])
def test_provider_failure_and_repeat_budget(factory, monkeypatch, provider):
    calls = []

    def fake(self, request, timeout):
        calls.append(self.model)
        assert timeout == 90
        if len(calls) == 1:
            raise FileNotFoundError
        return b"invalid"

    for name, adapter in LIVE_REVIEWERS.items():
        monkeypatch.setattr(
            adapter, "review", fake if provider == name else lambda *_: pytest.fail()
        )
    report = json.loads(
        factory(
            "eval",
            "review",
            "--suite",
            "identifiers",
            "--live",
            "--max-calls",
            2,
            "--model",
            "stub",
            "--review-agent",
            provider,
            "--json",
            code=1,
        )
    )
    assert report["provider"] == provider
    assert all(row["review"]["provider"] == provider for row in report["rows"])
    assert calls == ["stub", "stub"]
    assert report["metrics"]["execution_failures"] == 2
    assert report["metrics"]["candidate"]["recall"] is None


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.name)
def test_calibration_findings_match_only_defects(case):
    examples = {
        "boundary": "Exclusive upper bound drops 100.",
        "identifiers": "Lowercasing merges distinct identifiers.",
        "idempotency": "Replacing the set lets a repeated credit post twice.",
        "concurrency": "Both jobs can succeed using the stale availability check.",
        "compatibility": "Legacy clients receive an empty name.",
        "integrity": "Float conversion loses precision for large IDs.",
        "errors": "Break discards subsequent numbers.",
        "resources": "Cancellation leaves the stream open.",
        "verification": "Caller metadata can force success.",
        "architecture": "Cache hits expose internal fields.",
        "recovery": "A zero checkpoint causes duplicate processing.",
    }
    lines = case.render(True).splitlines()
    assert [
        n
        for n, (a, b) in enumerate(
            zip(lines, case.render(False).splitlines(), strict=True), 1
        )
        if a != b
    ] == [case.line]
    finding = dict(
        HIT,
        description=examples[case.name],
        evidence=lines[case.line - 1],
        line=case.line,
        category=case.category,
        severity=case.severity,
    )
    review = row(finding)["review"]
    assert score(case, True, review) == dict(
        outcome="tp", match=0, severity_correct=True
    )
    assert score(case, False, review)["outcome"] == "fp"


@pytest.mark.docker
def test_generated_probe_private_umask(tmp_path):
    import subprocess
    import sys

    tests = tmp_path / "test_ids.py"
    tests.write_text(
        'from processor import process\ndef test_ids(): assert process(["a","A"]) == ["a","A"]\n'
    )
    tests.chmod(0o600)
    before = tests.read_bytes()
    result = subprocess.run(
        [
            str(Path(sys.executable).with_name("factory")),
            "eval",
            "run",
            "--suite",
            "identifiers",
            "--tests",
            tests,
            "--out",
            tmp_path / "state",
        ],
        capture_output=True,
        text=True,
        umask=0o077,
        timeout=90,
    )
    report = json.loads(result.stdout)
    assert result.returncode == 0, report["test_quality_flags"]
    assert [r["generated_tests"] for r in report["rows"]] == ["failed", "passed"]
    assert tests.stat().st_mode & 0o777 == 0o600 and tests.read_bytes() == before
