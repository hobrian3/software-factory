import json
from dataclasses import replace
from pathlib import Path

import pytest

from software_factory import evaluation
from software_factory.agents import LIVE_AGENTS, ScriptedAgent
from software_factory.agents.reviewer import LIVE_REVIEWERS, ScriptedReviewer
from software_factory.evaluation import CASES, benchmark
from software_factory.test_quality import flags
from software_factory.workspace import git


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def unexpected(*args):
        pytest.fail("Unexpected live provider")

    for adapter in LIVE_AGENTS.values():
        monkeypatch.setattr(adapter, "propose", unexpected)
    for adapter in LIVE_REVIEWERS.values():
        monkeypatch.setattr(adapter, "review", unexpected)


def test_budget_without_execution(factory, tmp_path):
    catalog = json.loads(factory("eval", "list"))
    assert len(catalog["scenarios"]) >= 10 and "boundary" in catalog["scenarios"]
    pilot = json.loads(factory("eval", "compare"))
    assert pilot["execution_type"] == "plan" and pilot["max_calls"] == 22
    smoke = json.loads(
        factory("eval", "compare", "--configs", "DFGH", "--max-retries", 0)
    )
    assert smoke["max_calls"] == 7
    assert [(c["agent"], c["review_agent"]) for c in smoke["configurations"]] == [
        ("copilot", None),
        ("copilot", "copilot"),
        ("codex", "copilot"),
        ("copilot", "codex"),
    ]
    full = json.loads(factory("eval", "compare", "--suite", "regression"))
    assert full["max_calls"] == 22 * len(CASES)
    assert not (tmp_path / "state").exists()


@pytest.mark.parametrize(
    "args",
    [
        ["--live"],
        ["--live", "--max-calls", 21],
        ["--demo", "--live"],
        ["--configs", "AA"],
        ["--configs", "I"],
        ["--max-calls", 7],
        ["--demo", "--codex-model", "x"],
    ],
)
def test_budget_guards(factory, args):
    expected = (
        "--max-calls of at least"
        if "--live" in args and "--demo" not in args
        else "distinct configurations"
        if "--configs" in args
        else "Live and scripted settings"
    )
    assert expected in factory("eval", "compare", *args, code=2)


def test_credential_preflight(factory, monkeypatch, tmp_path):
    monkeypatch.setattr(benchmark.shutil, "which", lambda _: "stub")
    monkeypatch.delenv("COPILOT_GITHUB_TOKEN", raising=False)
    result = factory(
        "eval", "compare", "--configs", "G", "--live", "--max-calls", 4, code=2
    )
    assert "COPILOT_GITHUB_TOKEN" in result
    assert not (tmp_path / "state").exists()


@pytest.mark.parametrize(
    "source,flag",
    [
        ("pass", "no_tests_found"),
        ("def test_empty(): pass", "no_meaningful_assertion"),
        ("def test_empty(): assert True", "no_meaningful_assertion"),
        ("def test_empty(): assert actual == actual", "no_meaningful_assertion"),
        ("def test_skipped(): pytest.skip()", "skipped_verification"),
        ("def test_mock(): assert Mock()", "check_mocked_behavior"),
        ("def test_incomplete(", "invalid_test_source"),
    ],
)
def test_weak_checks(source, flag):
    assert flag in flags(source)


@pytest.mark.docker
def test_tests_only_patch_and_erased_assertion(factory, repo, example, tmp_path):
    (repo / "test_api.py").write_text("def test_api(): assert process([]) == []")
    git(repo, "add", "test_api.py")
    git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        "Checks",
    )
    task = tmp_path / "task.toml"
    task.write_text(
        (example / "task.toml")
        .read_text()
        .replace('["processor.py"]', '["processor.py","test_api.py"]')
    )
    (tmp_path / "1.json").write_text(
        json.dumps(
            dict(
                summary="tests",
                files=[dict(path="test_api.py", content="def test_api(): pass")],
            )
        )
    )
    key = factory(
        "run",
        "--repo",
        repo,
        "--task",
        task,
        "--verification",
        example / "verification.toml",
        "--demo",
        "--fixtures",
        tmp_path,
        "--max-retries",
        0,
        code=1,
    ).split()[1]
    report = json.loads(factory("inspect", key))
    attempt = report["attempts"][0]
    assert attempt["status"] == "rejected"
    assert set(attempt["test_quality_flags"]["test_api.py"]) == {
        "existing_verification_changed",
        "no_meaningful_assertion",
    }
    assert "assert" in (repo / "test_api.py").read_text()


@pytest.mark.docker
def test_matched_repair_has_blind_context_and_replays(factory, monkeypatch):
    requests = []
    reviews = []
    propose = ScriptedAgent.propose
    review = ScriptedReviewer.review

    def record(self, request, timeout):
        requests.append(request)
        return propose(self, request, timeout)

    def inspect(self, request, timeout):
        reviews.append(request)
        return review(self, request, timeout)

    monkeypatch.setattr(ScriptedAgent, "propose", record)
    monkeypatch.setattr(ScriptedReviewer, "review", inspect)
    result = json.loads(factory("eval", "compare", "--configs", "AH", "--demo"))
    assert result["execution_type"] == "scripted"
    one, repaired = result["rows"]
    assert (
        one["base_commit"] == repaired["base_commit"]
        and one["image_id"] == repaired["image_id"]
    )
    assert one["status"] == "failed" and one["hidden"] is None
    assert repaired["agent"] == repaired["review_agent"] == "scripted"
    assert repaired["hidden"] == repaired["status"] == "passed"
    assert result["metrics"]["H"]["repair_effectiveness"] == 1
    assert len(requests) == 3 and requests[-1].feedback
    assert len(reviews) == 1
    for request in requests + reviews:
        payload = request.model_dump_json()
        for forbidden in (
            "holdout",
            "defective",
            "reference_solution",
            "value.lower()",
            '"A"',
            "expected_severity",
        ):
            assert forbidden not in payload
    directory = Path(result["directory"])
    assert git(directory / "repo", "ls-files") == b"processor.py\n"
    assert git(directory / "repo", "rev-list", "--count", "HEAD").strip() == b"1"
    assert json.loads(factory("replay", repaired["run_id"], "--out", directory))[
        "matches"
    ]
    assert len(requests) == 3 and len(reviews) == 1


PROPERTY = """from itertools import product
from processor import process

def test_exact_stable_distinct():
    for size in range(4):
        for sequence in product(("A", "a", "B"), repeat=size):
            items = list(sequence)
            assert process(items + items) == list(dict.fromkeys(items))
"""


@pytest.mark.docker
@pytest.mark.parametrize(
    "source,expected",
    [
        (PROPERTY, set()),
        (
            "from processor import process\ndef test_basic(): assert process(['a','a']) == ['a']",
            {"surviving_defect"},
        ),
        (
            "from processor import process\ndef test_wrong(): assert process(['A','a']) == ['A']",
            {"fails_reference_check_specification", "surviving_defect"},
        ),
        (
            "from unittest.mock import Mock\ndef test_mock(): assert Mock(return_value=1)()==1",
            {"check_mocked_behavior", "surviving_defect"},
        ),
    ],
)
def test_generated_quality(factory, tmp_path, source, expected):
    probe = tmp_path / "generated.py"
    probe.write_text(source)
    result = json.loads(
        factory(
            "eval",
            "run",
            "--suite",
            "identifiers",
            "--tests",
            probe,
            code=int(bool(expected)),
        )
    )
    assert set(result["test_quality_flags"]) == expected
    assert [row["hidden"] for row in result["rows"]] == ["failed", "passed"]
    if not expected:
        assert [row["generated_tests"] for row in result["rows"]] == [
            "failed",
            "passed",
        ]


@pytest.mark.docker
def test_crash_is_not_a_calibrated_defect(tmp_path, monkeypatch):
    original = next(c for c in CASES if c.name == "identifiers")
    # The seeded lower() call raises on the invalid calibration input.
    monkeypatch.setattr(
        evaluation, "CASES", (replace(original, hidden=([1], [1], [])),)
    )
    with pytest.raises(RuntimeError, match="Verification infrastructure failed"):
        evaluation.validate(tmp_path, "regression", None)
    assert not list(tmp_path.rglob("validation.json"))
