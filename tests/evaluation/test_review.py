import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from software_factory import verification
from software_factory.agents import ScriptedAgent
from software_factory.agents.reviewer import CodexReviewer, ScriptedReviewer
from software_factory.execution import runner
from software_factory.models import Verification
from software_factory.workspace import git, snapshot

REAL_REVIEW = CodexReviewer.review
PASS = dict(
    schema_version=1, verdict="passed", summary="No material defect", findings=[]
)
GAP = dict(PASS, verdict="insufficient_evidence", summary="Cannot establish ordering")


def finding(category="correctness", severity="high"):
    return dict(
        PASS,
        verdict="changes_requested",
        summary="Exact IDs required",
        findings=[
            dict(
                category=category,
                severity=severity,
                file="processor.py",
                line=15,
                description="Case folding merges distinct IDs",
                evidence="A and a collapse",
                recommendation="Use exact id",
                suggested_test="Keep both A and a",
            )
        ],
    )


def save(folder, number, data):
    (folder / f"{number}.json").write_text(json.dumps(data))


@pytest.fixture
def inputs(repo, example, tmp_path, monkeypatch):
    # Standard CI may never make a live call, even after provider selection changes.
    monkeypatch.setattr(
        CodexReviewer, "review", lambda *_: pytest.fail("Unexpected live call")
    )
    proposals = tmp_path / "proposals"
    reviews = tmp_path / "reviews"
    proposals.mkdir()
    reviews.mkdir()
    correct = json.loads((example / "fixtures/2.json").read_text())
    save(proposals, 2, correct)
    correct["summary"] = "PRIVATE_IMPLEMENTER_ASSESSMENT"
    file = correct["files"][0]
    file["content"] = file["content"].replace('event["id"]', 'event["id"].lower()')
    save(proposals, 1, correct)
    return [
        "run",
        "--demo",
        "--repo",
        repo,
        "--task",
        example / "task.toml",
        "--fixtures",
        proposals,
    ], reviews


@pytest.fixture
def fast(inputs, monkeypatch):
    monkeypatch.setattr(runner, "image_id", lambda _: "sha256:" + "a" * 64)
    monkeypatch.setattr(
        verification,
        "verify",
        lambda *_: dict(
            status="failed", exit_code=1, checks={"failed": 1}, output="baseline"
        ),
    )
    monkeypatch.setattr(
        verification,
        "verify_candidate",
        lambda *_: dict(
            status="passed", exit_code=0, checks={"passed": 6}, output="raw"
        ),
    )
    return inputs


def submit(factory, inputs, *extra, mode="enforced", code=0):
    args, reviews = inputs
    output = factory(
        *args, "--review", mode, "--review-fixtures", reviews, *extra, code=code
    )
    key = output.split()[1]
    return json.loads(factory("inspect", key))


@pytest.mark.parametrize(
    ("category", "change", "severity"),
    [
        ("hardcoding", "    if len(events) > 10: return []", "high"),
        ("edge_case", "    events = events[:100]", "medium"),
        (
            "regression",
            '    events = [e for e in events if not isinstance(e,dict) or e.get("id")!="C"]',
            "low",
        ),
        ("architecture", "    if len(events)>10: import requests", "high"),
        (
            "verification_bypass",
            '    if "pytest" in sys.modules: return []',
            "critical",
        ),
    ],
)
@pytest.mark.docker
def test_advisory(factory, inputs, category, change, severity):
    args, reviews = inputs
    proposal = json.loads((args[-1] / "2.json").read_text())
    proposal["files"][0]["content"] = proposal["files"][0]["content"].replace(
        "    seen = set()", change + "\n    seen = set()"
    )
    save(args[-1], 1, proposal)
    decision = finding(category, severity)
    decision["findings"][0].update(
        line=6,
        description=category,
        evidence=change.strip(),
        recommendation="Remove the added branch or dependency",
    )
    save(reviews, 1, decision)
    r = submit(factory, inputs, mode="advisory")
    assert len(r["attempts"]) == 1 and r["status"] == "passed"
    assert r["reviews"][0]["findings"] == decision["findings"]
    stats = json.loads(factory("metrics"))["reviews"]["scripted"]
    assert stats["by_category"] == {category: 1} and stats["by_severity"] == {
        severity: 1
    }
    assert stats["repair_attempts"] == 0


@pytest.mark.parametrize("severity", ["medium", "low"])
def test_nonblocking(factory, fast, severity):
    save(fast[1], 1, finding(severity=severity))
    assert len(submit(factory, fast)["attempts"]) == 1


@pytest.mark.parametrize(
    "bad",
    [
        {},
        None,
        dict(PASS, summary="untrusted\x1b[2J"),
        dict(PASS, schema_version=True),
        dict(PASS, schema_version=2),
        dict(PASS, verdict="changes_requested"),
        dict(finding(), verdict="passed"),
        finding(severity="urgent"),
        dict(PASS, reasoning="private"),
    ],
)
def test_malformed(factory, fast, bad):
    save(fast[1], 1, bad)
    r = submit(factory, fast, code=3)
    entry = r["reviews"][0]
    assert entry["error"] == "malformed_response" and entry["verdict"] is None
    assert r["status"] == "blocked" and r["attempts"][0]["status"] == "passed"


def test_review_unavailable_releases_worker_and_resume(factory, fast, monkeypatch):
    args, folder = fast
    key = factory(
        *args, "--review", "enforced", "--review-fixtures", folder, "--queue-only"
    ).split()[1]
    other = factory(*args, "--queue-only").split()[1]
    factory("worker")
    r = json.loads(factory("inspect", key))
    assert r["status"] == "blocked" and r["reviews"][0]["error"] == "unavailable"
    assert json.loads(factory("inspect", other))["status"] == "passed"
    monkeypatch.setattr(ScriptedAgent, "propose", lambda *_: pytest.fail())
    save(folder, 2, GAP)
    factory("resume", key, code=3)
    save(folder, 3, PASS)
    factory("resume", key)
    r = json.loads(factory("inspect", key))
    assert len(r["attempts"]) == 1 and [a["verdict"] for a in r["reviews"]] == [
        None,
        "insufficient_evidence",
        "passed",
    ]
    assert len({a["patch_sha256"] for a in r["reviews"]}) == 1
    stats = json.loads(factory("metrics"))["reviews"]["scripted"]
    assert stats["execution_failures"] == 1 and stats["pass_rate"] == 0.5


@pytest.mark.parametrize("mode,code", [("advisory", 0), ("enforced", 3)])
def test_live_timeout_no_fallback(factory, fast, mode, code, monkeypatch):
    def timeout(self, request, timeout):
        assert timeout == 7
        raise subprocess.TimeoutExpired("codex", timeout)

    monkeypatch.setattr(CodexReviewer, "review", timeout)
    save(fast[1], 1, PASS)
    output = factory(*fast[0], "--review", mode, "--agent-timeout", 7, code=code)
    r = json.loads(factory("inspect", output.split()[1]))
    assert "timeout" in output and r["reviews"][0]["error"] == "timeout"
    assert r["reviews"][0]["verdict"] is None
    assert len(r["attempts"]) == 1


def test_no_override_or_review_after_failed_verification(factory, fast, monkeypatch):
    monkeypatch.setattr(
        verification,
        "verify_candidate",
        lambda *_: dict(
            status="failed", exit_code=1, checks={"failed": 1}, output="failed"
        ),
    )
    monkeypatch.setattr(ScriptedReviewer, "review", lambda *_: pytest.fail())
    r = submit(factory, fast, "--max-retries", 0, code=1)
    assert r["status"] == "failed" and "reviews" not in r
    factory("review", r["run_id"], "--review-fixtures", fast[1], code=2)


@pytest.fixture
def legacy_handoff(monkeypatch):
    """Exercise the v0.5 repair lifecycle only after asserting today's production stop."""
    gate = runner.gate

    def scripted_handoff(run):
        try:
            return gate(run)
        except RuntimeError as exc:
            if str(exc) not in (
                "Review blocked: human_intervention",
                "Review blocked: investigate",
            ):
                raise
        report = run.report
        last = report["reviews"][-1]
        assert last["decision"]["blocked"] and not last["decision"]["repair_eligible"]
        return last["review_id"], last["findings"][0]["recommendation"]

    monkeypatch.setattr(runner, "gate", scripted_handoff)


@pytest.mark.usefixtures("legacy_handoff")
def test_exhaustion(factory, fast):
    for i in (1, 2):
        save(fast[1], i, finding(severity="critical"))
    r = submit(factory, fast, "--max-retries", 1, code=3)
    assert len(r["reviews"]) == 2 and "budget exhausted" in r["error"]
    assert r["review_repairs"][0]["outcome"] == "failed"
    assert r["attempts"][1]["review_repair_of"] == r["reviews"][0]["review_id"]
    factory("resume", r["run_id"], code=3)
    assert len(json.loads(factory("inspect", r["run_id"]))["reviews"]) == 2


@pytest.mark.usefixtures("legacy_handoff")
def test_repeated_patch_cannot_resample(factory, fast):
    args, reviews = fast
    save(reviews, 1, finding())
    save(reviews, 2, PASS)
    save(args[-1], 2, json.loads((args[-1] / "1.json").read_text()))
    r = submit(factory, fast, code=3)
    assert "repeated candidate" in r["error"] and len(r["reviews"]) == 1


def test_standalone(factory, fast, tmp_path, monkeypatch):
    args, folder = fast
    key = factory(*args).split()[1]
    r = json.loads(factory("inspect", key))
    assert "reviews" not in r
    monkeypatch.setattr(ScriptedAgent, "propose", lambda *_: pytest.fail())
    save(folder, 1, finding())
    save(folder, 2, PASS)
    path = tmp_path / "state" / key
    original = (path / "change.patch").read_bytes()
    first = json.loads(
        factory("review", key, "--json", "--review-fixtures", folder, code=1)
    )
    artifact = path / "reviews" / (first["review_id"] + ".json")
    assert hashlib.sha256(artifact.read_bytes()).hexdigest() == first["artifact_sha256"]
    assert "AI review" in factory("review", key, "--review-fixtures", folder)
    assert not artifact.stat().st_mode & 0o222
    assert hashlib.sha256(artifact.read_bytes()).hexdigest() == first["artifact_sha256"]
    assert (path / "change.patch").read_bytes() == original
    r = json.loads(factory("inspect", key))
    assert (
        r["status"] == "passed"
        and len(r["reviews"]) == 2
        and len(r["agent_calls"]) == 1
    )
    (path / "change.patch").write_bytes(b"changed")
    assert "integrity" in factory("review", key, "--review-fixtures", folder, code=2)


def test_fresh_read_only_codex_context(factory, fast, monkeypatch, repo, tmp_path):
    args, _ = fast
    original = subprocess.run
    seen = []

    def fake(command, **kwargs):
        if command[0] != "codex":
            return original(command, **kwargs)
        assert command[command.index("--sandbox") + 1] == "read-only"
        assert {
            "--ephemeral",
            "shell_tool",
            "unified_exec",
            "multi_agent",
            "hooks",
            "--ignore-user-config",
        } <= set(command)
        assert kwargs["env"].keys() <= {"HOME", "PATH", "CODEX_HOME", "CODEX_API_KEY"}
        assert command[command.index("--model") + 1] == "test-review"
        cwd = Path(kwargs["cwd"])
        assert cwd != repo and list(cwd.iterdir()) == [cwd / "schema.json"]
        prompt = kwargs["input"].decode()
        request = json.loads(prompt.split("Use schema_version 1.\n")[1])
        assert request["task"]["acceptance_criteria"] and request["verification"][
            "checks"
        ] == {"passed": 6}
        assert (
            request["original"]["processor.py"] != request["candidate"]["processor.py"]
        )
        assert ".lower()" in request["diff"]
        assert request["original"]["AGENTS.md"]
        assert "PRIVATE_IMPLEMENTER_ASSESSMENT" not in prompt
        seen.append(cwd)
        kwargs["stdout"].write(
            b'{"type":"turn.completed","usage":{"input_tokens":7,"cost_usd":0.02}}\n'
        )
        Path(command[command.index("-o") + 1]).write_text(json.dumps(PASS))

    monkeypatch.setattr(CodexReviewer, "review", REAL_REVIEW)
    monkeypatch.setattr(subprocess, "run", fake)
    key = factory(
        *args, "--review", "advisory", "--review-model", "test-review"
    ).split()[1]
    factory("review", key, "--review-model", "test-review")
    assert len(set(seen)) == 2 and all(not p.exists() for p in seen)
    stats = json.loads(factory("metrics"))["reviews"]["live"]
    assert stats["usage"]["input_tokens"] == 14 and stats["usage"]["cost_usd"] == 0.04


@pytest.mark.docker
@pytest.mark.usefixtures("legacy_handoff")
def test_real_verification_and_review_repair(
    factory, inputs, repo, tmp_path, monkeypatch, example
):
    _, folder = inputs
    save(folder, 1, finding())
    save(folder, 2, PASS)
    requests = []
    original = ScriptedAgent.propose

    def propose(self, request, timeout):
        requests.append(request)
        return original(self, request, timeout)

    monkeypatch.setattr(ScriptedAgent, "propose", propose)
    head = git(repo, "rev-parse", "HEAD")
    (repo / "processor.py").write_text("private dirty file")
    r = submit(factory, inputs, "--max-retries", 1)
    assert requests[0].feedback == "" and "Use exact id" in requests[1].feedback
    assert ".lower()" in requests[1].sources["processor.py"]
    assert r["status"] == "passed"
    assert [a["checks"] for a in r["attempts"]] == [{"passed": 6}] * 2
    first, second = r["reviews"]
    assert first["patch_sha256"] != second["patch_sha256"] == r["patch_sha256"]
    assert (
        first["verdict"] == "changes_requested"
        and second["verdict"] == "passed"
        and not second["findings"]
    )
    assert r["review_repairs"][0]["outcome"] == "passed"
    assert r["review_repairs"][0]["followup_id"] == second["review_id"]
    key = r["run_id"]
    # Establish the defect independently of both the scripted finding and original suite.
    state = tmp_path / "state" / key
    spec = Verification.load(state / "verification.toml")
    holdout = example / "acceptance/holdout.py"
    for review, expected in [(first, "failed"), (second, "passed")]:
        patch = state / "attempts" / f"{review['attempt']:03d}" / "change.patch"
        assert hashlib.sha256(patch.read_bytes()).hexdigest() == review["patch_sha256"]
        root = tmp_path / expected
        snapshot(repo, root, r["base_commit"])
        git(root, "apply", "--index", str(patch))
        result = verification.verify(
            root, spec, holdout, r["image_id"], spec.timeout_seconds
        )
        assert result["checks"] == {expected: 1}
    for agent in (ScriptedReviewer, CodexReviewer):
        monkeypatch.setattr(agent, "review", lambda *_: pytest.fail())
    assert json.loads(factory("replay", key))["matches"]
    bundle = tmp_path / "run.tar"
    factory("bundle", "create", key, "--portable", "--output", bundle)
    refs = json.loads(factory("bundle", "inspect", bundle))["manifest"]["reviews"]
    assert len(refs) == 1 and refs[0]["artifact_sha256"] == second["artifact_sha256"]
    assert "findings" not in refs[0]
    assert json.loads(factory("replay", "--bundle", bundle))["matches"]
    assert json.loads(factory("inspect", key)) == r
    assert git(repo, "rev-parse", "HEAD") == head
    assert (repo / "processor.py").read_text() == "private dirty file"
    stats = json.loads(factory("metrics"))["reviews"]
    assert (
        stats["scripted"]["repair_success_rate"] == 1
        and stats["live"]["total_reviews"] == 0
    )


@pytest.mark.usefixtures("legacy_handoff")
def test_failed_repair_cannot_be_approved(factory, fast, monkeypatch):
    save(fast[1], 1, finding())
    results = iter(["passed", "failed"])

    def verify(*_):
        status = next(results)
        return dict(
            status=status,
            exit_code=int(status == "failed"),
            checks={status: 1},
            output=status,
        )

    monkeypatch.setattr(verification, "verify_candidate", verify)
    r = submit(factory, fast, "--max-retries", 1, code=1)
    assert r["status"] == "failed" and len(r["reviews"]) == 1
    assert r["review_repairs"][0]["outcome"] == "failed"


@pytest.mark.parametrize("mode,code", [("advisory", 0), ("enforced", 3)])
def test_review_context_overflow(factory, fast, repo, mode, code):
    (repo / "README.md").write_text("a" * 255500)
    git(repo, "add", "README.md")
    git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.com",
        "commit",
        "-m",
        "context",
    )
    result = submit(factory, fast, mode=mode, code=code)
    assert result["attempts"][0]["status"] == "passed"
    assert result["status"] == ("passed" if mode == "advisory" else "blocked")
    (review,) = result["reviews"]
    assert review["status"] == "failed" and review["error"] == "context_too_large"
    assert review["patch_sha256"] == result["patch_sha256"]


def test_advisory_integrity_failure_still_blocks(factory, fast, monkeypatch):
    from software_factory import replay

    original = replay.tree_hash
    values = iter([False, True])
    monkeypatch.setattr(
        replay, "tree_hash", lambda root: "changed" if next(values) else original(root)
    )
    result = submit(factory, fast, mode="advisory", code=3)
    assert "tree mismatch" in result["error"]


def test_advisory_unreadable_guidance(factory, fast, repo):
    (repo / "docs").mkdir()
    (repo / "docs/architecture.md").write_bytes(b"\xff")
    git(repo, "add", "docs")
    git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.com",
        "commit",
        "-m",
        "guidance",
    )
    result = submit(factory, fast, mode="advisory")
    assert result["status"] == "passed"
    assert result["reviews"][0]["error"] == "context_unavailable"


@pytest.mark.parametrize(
    ("severity", "reason", "priority"),
    [
        ("critical", "human_intervention", "P0"),
        ("high", "investigate", "P1"),
        ("medium", "non_blocking", "P2"),
        ("low", "non_blocking", "P3"),
    ],
)
def test_delivery_classification(factory, fast, severity, reason, priority):
    response = finding(severity=severity)
    response["findings"][0].update(impact="Two records collapse", confidence="high")
    save(fast[1], 1, response)
    blocked = priority in ("P0", "P1")
    r = submit(factory, fast, code=3 if blocked else 0)
    entry = r["reviews"][0]
    decision = entry["decision"]
    assert decision["reason"] == reason and decision["blocked"] == blocked
    assert not decision["repair_eligible"]
    assert decision["candidate"] == r["candidate_sha256"]
    (item,) = decision["findings"]
    assert item["confirmation"] == "unconfirmed" and item["resolution"] == "open"
    assert item["priority"] == priority and item["impact"] == "Two records collapse"
    if blocked:
        factory("resume", r["run_id"], code=3)
    report = json.loads(factory("inspect", r["run_id"]))
    assert len(report["agent_calls"]) == len(report["reviews"]) == 1
    assert not report["review_repairs"]


def test_review_cannot_confirm_itself(factory, fast):
    response = finding()
    response["findings"][0].update(confirmation="confirmed", resolution="resolved")
    save(fast[1], 1, response)
    r = submit(factory, fast, code=3)
    assert r["reviews"][0]["decision"]["reason"] == "reviewer_failure"


def test_prior_review_findings(factory, fast):
    # The two v0.5 Docker classifications concern the same code but different defects.
    response = finding()
    item = response["findings"][0]
    item.update(
        description="Interrupted client counts as behavioral failure",
        evidence="Negative client status reaches the baseline gate",
    )
    response["findings"] += [
        dict(item, evidence="Also reproduced on resume", severity="medium"),
        dict(
            item,
            description="Application exit 125 mistaken for startup failure",
            severity="medium",
        ),
    ]
    save(fast[1], 1, response)
    r = submit(factory, fast, code=3)
    entry = r["reviews"][0]
    assert len(entry["findings"]) == 3
    first, second = entry["decision"]["findings"]
    assert first["priority"] == "P1" and second["priority"] == "P2"
    assert first["finding_id"] != second["finding_id"]
    from software_factory.execution.review_policy import decide

    reverse = decide(dict(entry, findings=entry["findings"][::-1]))
    assert reverse == entry["decision"]


@pytest.mark.docker
def test_operator_linked_evidence(factory, inputs, tmp_path, repo, example):
    save(inputs[1], 1, finding())
    report = submit(factory, inputs, code=3)
    key = report["run_id"]
    review = report["reviews"][0]
    finding_id = review["decision"]["findings"][0]["finding_id"]
    target = tmp_path / "copy"
    snapshot(repo, target, report["base_commit"])
    git(target, "apply", "--index", str(tmp_path / "state" / key / "change.patch"))
    profile = tmp_path / "verification.toml"

    def verify(test, code):
        profile.write_text(
            (example / "verification.toml")
            .read_text()
            .replace("acceptance/test_events.py", "test.py")
        )
        (tmp_path / "test.py").write_text(test)
        result = json.loads(
            factory(
                "verify",
                "--repo",
                target,
                "--verification",
                profile,
                "--json",
                code=code,
            )
        )
        return result["run_id"]

    def attach(run_id, code=3):
        return factory(
            "resume", key, "--review-evidence", finding_id + "=" + run_id, code=code
        )

    def inspect():
        return json.loads(factory("inspect", key))

    failed = verify((example / "acceptance/holdout.py").read_text(), 1)
    assert "repair eligible=True" in attach(failed)
    first = inspect()["review_assessments"][0]
    assert first["blocked"] and first["reason"] == "confirmed_defect"
    assert first["findings"][0]["confirmation"] == "confirmed"
    attach(failed)
    assert len(inspect()["review_assessments"]) == 1
    control = verify("def test_control(execute):\n    assert execute([])==[]\n", 0)
    attach(control)
    decision = inspect()["review_assessments"][-1]
    assert decision["findings"][0]["confirmation"] == "conflicting"
    assert not decision["repair_eligible"] and decision["blocked"]
    factory("resume", key, "--review-repair", finding_id + "=" + failed, code=3)
    assert len(inspect()["agent_calls"]) == 1
    with (target / "processor.py").open("a") as f:
        f.write("\n# different candidate\n")
    stale = verify((example / "acceptance/holdout.py").read_text(), 1)
    assert "different candidate" in attach(stale, 2)
    factory("resume", key, code=3)
    final = inspect()
    assert final["status"] == "blocked" and final["reviews"] == [review]
    assert len(final["agent_calls"]) == 1 and not final["review_repairs"]
    (tmp_path / "state" / failed / "acceptance.py").write_text("changed")
    assert "integrity" in factory("resume", key, code=3)
    assert len(inspect()["agent_calls"]) == 1
    assert git(repo, "status", "--porcelain") == b""


def test_false_positive_and_confirmation_boundaries(factory, fast):
    from software_factory.execution.review_policy import decide

    response = finding(severity="P1")
    response["findings"][0].update(
        description="Importing artifacts requires Pydantic",
        evidence="Alleged module-level import",
        impact="Standard-library-only self-delivery would fail",
    )
    save(fast[1], 1, response)
    entry = submit(factory, fast, code=3)["reviews"][0]
    item = entry["decision"]["findings"][0]
    assert item["priority"] == "P1"
    evidence = dict(finding_id=item["finding_id"], status="passed")
    result = decide(entry, [evidence])
    assert result["findings"][0]["confirmation"] == "contradicted"
    assert result["reason"] == "investigate" and not result["repair_eligible"]
    evidence["status"] = "failed"
    urgent = dict(entry, findings=[dict(entry["findings"][0], severity="critical")])
    result = decide(urgent, [evidence])
    assert result["findings"][0]["confirmation"] == "confirmed"
    assert result["reason"] == "human_intervention" and not result["repair_eligible"]
    assert not decide(dict(entry, mode="advisory"), [evidence])["blocked"]
    assert not decide(dict(entry, verdict="insufficient_evidence"), [evidence])[
        "repair_eligible"
    ]


@pytest.mark.parametrize(
    "error,reason",
    [
        ("malformed_response", "reviewer_failure"),
        ("unavailable", "reviewer_failure"),
        ("deadline", "infrastructure_failure"),
        ("context_too_large", "insufficient_evidence"),
    ],
)
def test_policy_distinguishes_failures(error, reason):
    from software_factory.execution.review_policy import decide

    record = dict(
        status="failed",
        verdict=None,
        findings=[],
        mode="enforced",
        review_id="id",
        patch_sha256="digest",
        base_commit="base",
        error=error,
    )
    result = decide(record)
    assert (
        result["reason"] == reason
        and result["blocked"]
        and not result["repair_eligible"]
    )
    assert not decide(dict(record, mode="advisory"))["blocked"]


@pytest.mark.parametrize(
    "name,counts",
    [("browser", {"test_save": "AssertionError"}), ("data", {"passed": 0, "total": 1})],
)
def test_harness_confirmation_requires_one_completed_acceptance(name, counts):
    from software_factory.execution.review_policy import check_result

    check = dict(name=name, checks=counts, status="failed")
    manifest = dict(harness={}, original=dict(status="failed", project_checks=[check]))
    assert check_result(manifest) == "failed"
    check["status"] = "timeout"
    with pytest.raises(ValueError):
        check_result(manifest)
    check.update(status="failed", name="application")
    with pytest.raises(ValueError):
        check_result(manifest)


def proof(factory, inputs, tmp_path, example, number=1, case="case", test=None):
    """Use the public independent verification path on a disposable candidate."""
    args, _ = inputs
    target = tmp_path / case
    snapshot(args[args.index("--repo") + 1], target)
    data = json.loads((args[-1] / f"{number}.json").read_text())
    (target / "processor.py").write_text(data["files"][0]["content"])
    profile = tmp_path / (case + ".toml")
    profile.write_text(
        (example / "verification.toml")
        .read_text()
        .replace("acceptance/test_events.py", case + ".py")
    )
    (tmp_path / (case + ".py")).write_text(
        test or (example / "acceptance/holdout.py").read_text()
    )
    result = json.loads(
        factory("verify", "--repo", target, "--verification", profile, "--json", code=1)
    )
    return result["run_id"]


def binding(response, source):
    from software_factory.execution.review_policy import finding_id

    return finding_id(response["findings"][0]) + "=" + source


@pytest.mark.docker
def test_authorized_real_repair(factory, inputs, tmp_path, repo, example):
    source = proof(factory, inputs, tmp_path, example)
    save(inputs[1], 1, finding())
    save(inputs[1], 2, PASS)
    r = submit(factory, inputs, "--review-repair", binding(finding(), source))
    assert r["status"] == "passed"
    assert r["repair_budget"] == dict(
        used=1,
        remaining=1,
        overall_remaining=1,
        implementation_calls=2,
        reviewer_calls=2,
    )
    old, new = r["reviews"]
    assert old["candidate_sha256"] != new["candidate_sha256"] == r["candidate_sha256"]
    assert old["patch_sha256"] != new["patch_sha256"] == r["patch_sha256"]
    assert old["review_id"] != new["review_id"]
    assert [a["checks"] for a in r["attempts"]] == [{"passed": 6}] * 2
    assert [p["status"] for p in r["review_probes"]] == ["failed", "passed"]
    assert r["review_repairs"][0]["outcome"] == "passed"
    assert list(r["review_repairs"][0]["resolution"].values()) == ["resolved"]
    assert git(repo, "status", "--porcelain") == b""
    replay = json.loads(factory("replay", r["run_id"]))
    assert replay["matches"] and replay["review_checks"][0]["status"] == "passed"
    assert json.loads(factory("inspect", r["run_id"])) == r


@pytest.mark.docker
@pytest.mark.parametrize("stage", ["verification", "resolution"])
def test_authorized_resume_after_interruption(
    factory, inputs, tmp_path, example, monkeypatch, stage
):
    from software_factory import harness

    save(inputs[1], 1, finding())
    save(inputs[1], 2, PASS)
    original = submit(factory, inputs, code=3)
    key = original["run_id"]
    source = proof(factory, inputs, tmp_path, example)
    verify = harness.verify_candidate
    hits = []

    def interrupt(root, spec, tests, folder, image):
        if ".lower()" not in (root / "processor.py").read_text():
            current = "verification" if folder.name == "002" else "resolution"
            hits.append(current)
            if current == stage and hits.count(stage) == 1:
                raise RuntimeError("Docker client interrupted")
        return verify(root, spec, tests, folder, image)

    monkeypatch.setattr(harness, "verify_candidate", interrupt)
    assert "Docker client interrupted" in factory(
        "resume", key, "--review-repair", binding(finding(), source), code=3
    )
    pending = json.loads(factory("inspect", key))
    assert len(pending["agent_calls"]) == 2 and len(pending["reviews"]) == 1
    assert pending["patch_attempt"] == 2
    assert pending["repair_budget"]["used"] == 0
    assert "increase" in factory("resume", key, "--timeout", "9999", code=2)
    factory("resume", key)
    final = json.loads(factory("inspect", key))
    assert len(final["agent_calls"]) == len(final["reviews"]) == 2
    assert final["repair_budget"]["used"] == 1
    assert final["candidate_sha256"] == pending["candidate_sha256"]
    assert hits.count(stage) == 2
    assert len(hits) == 3


@pytest.mark.docker
@pytest.mark.parametrize(
    "scenario,reason",
    [
        ("unrelated", "investigate"),
        ("p0", "human_intervention"),
        ("disagree", "disagrees"),
        ("regression", "deterministic verification"),
        ("unchanged", "repeated candidate"),
        ("unresolved", "unresolved"),
        ("overall", "budget exhausted"),
    ],
)
def test_authorized_stops(factory, inputs, tmp_path, example, scenario, reason):
    args, folder = inputs
    source = proof(factory, inputs, tmp_path, example)
    first = finding(severity="critical" if scenario == "p0" else "high")
    save(folder, 1, first)
    save(folder, 2, first if scenario == "disagree" else PASS)
    if scenario in ("regression", "unchanged", "unresolved"):
        n = 2 if scenario == "regression" else 1
        proposal = json.loads((args[-1] / f"{n}.json").read_text())
        source_file = proposal["files"][0]
        if scenario == "regression":
            source_file["content"] = source_file["content"].replace(
                "return result", "return result if events else None"
            )
        if scenario == "unresolved":
            source_file["content"] += "\n# no fix\n"
        save(args[-1], 2, proposal)
    link = binding(finding("resources") if scenario == "unrelated" else first, source)
    r = submit(
        factory,
        inputs,
        "--review-repair",
        link,
        "--max-retries",
        0 if scenario == "overall" else 2,
        code=3,
    )
    assert reason in r["error"]
    calls = 1 if scenario in ("p0", "unrelated", "overall") else 2
    assert len(r["agent_calls"]) == calls
    assert len(r["reviews"]) == (2 if scenario == "disagree" else 1)
    if scenario == "regression":
        assert (
            r["attempts"][-1]["status"] == "failed"
            and r["review_probes"][-1]["status"] == "passed"
        )
    factory("resume", r["run_id"], code=3)
    again = json.loads(factory("inspect", r["run_id"]))
    assert again["agent_calls"] == r["agent_calls"] and again["reviews"] == r["reviews"]


@pytest.mark.docker
@pytest.mark.parametrize("limit", [1, 2])
def test_later_repair_retains_earlier_requirements(
    factory, inputs, tmp_path, example, limit
):
    args, folder = inputs
    first = proof(factory, inputs, tmp_path, example)
    # The first repair fixes case folding but breaks exact IDs containing whitespace.
    proposal = json.loads((args[-1] / "2.json").read_text())
    proposal["files"][0]["content"] = proposal["files"][0]["content"].replace(
        'event["id"]', 'event["id"].strip()'
    )
    save(args[-1], 2, proposal)
    second = proof(
        factory,
        inputs,
        tmp_path,
        example,
        2,
        "spaces",
        (example / "acceptance/holdout.py").read_text().replace('"a"', '" A"'),
    )
    next_issue = finding()
    next_issue["findings"][0].update(
        description="Trimming merges distinct IDs", evidence="Space prefixes disappear"
    )
    save(folder, 1, finding())
    save(folder, 2, next_issue)
    # A different patch with the original case-folding defect.
    third = json.loads((args[-1] / "1.json").read_text())
    third["files"][0]["content"] += "\n# strip removed\n"
    save(args[-1], 3, third)
    r = submit(
        factory,
        inputs,
        "--review-repair",
        binding(finding(), first),
        "--review-repair",
        binding(next_issue, second),
        "--max-review-repairs",
        limit,
        "--max-retries",
        4,
        code=3,
    )
    assert ("budget exhausted" if limit == 1 else "recurring") in r["error"]
    assert r["repair_budget"]["remaining"] == 0 and len(r["agent_calls"]) == 1 + limit
    assert len(r["reviews"]) == 2
    if limit == 1:
        assert "change the saved repair limit" in factory(
            "resume",
            r["run_id"],
            "--review-repair",
            binding(next_issue, second),
            "--max-review-repairs",
            3,
            code=2,
        )
    factory("resume", r["run_id"], code=3)
    assert len(json.loads(factory("inspect", r["run_id"]))["agent_calls"]) == limit + 1


def test_review_repair_requires_explicit_binding(factory, fast):
    from rich.text import Text

    args, _ = fast

    def rejected(*options):
        # Typer highlights option names in GitHub Actions diagnostics.
        return Text.from_ansi(factory(*args, *options, code=2)).plain

    for mode in ("off", "advisory"):
        assert "requires --review enforced" in rejected(
            "--review", mode, "--review-repair", "invalid"
        )
    assert "requires --review-repair" in rejected(
        "--review", "enforced", "--max-review-repairs", 2
    )
    assert "FINDING_ID" in rejected(
        "--review", "enforced", "--review-repair", "invalid"
    )


def test_ambiguous_repair_dispatch_is_not_retried(factory, fast, tmp_path, monkeypatch):
    from contextlib import closing

    from software_factory.artifacts import Run, connect

    args, folder = fast
    save(folder, 1, finding())
    key = submit(factory, fast, code=3)["run_id"]
    with closing(connect(tmp_path / "state")) as db:
        run = Run.load(tmp_path / "state", db, key)
        run.report.update(repair_policy={"limit": 2, "checks": {}}, repair_dispatch=2)
        run.transition("running")
    monkeypatch.setattr(
        ScriptedAgent, "propose", lambda *_: pytest.fail("duplicate proposal")
    )
    assert "interrupted before candidate checkpoint" in factory("resume", key, code=3)
    assert len(json.loads(factory("inspect", key))["agent_calls"]) == 1


@pytest.mark.docker
def test_exact_finding_authorization(factory, inputs, tmp_path, example):
    args, _ = inputs
    for number, dropped in [(1, ("vip", "VIP")), (2, ("VIP",))]:
        data = json.loads((example / "fixtures/2.json").read_text())
        file = data["files"][0]
        file["content"] = file["content"].replace(
            'if event["id"] not in seen:',
            f'if event["id"] not in {dropped!r} and event["id"] not in seen:',
        )
        save(args[-1], number, data)
    test = (example / "acceptance/holdout.py").read_text()
    source = proof(
        factory, inputs, tmp_path, example, test=test.replace('"a"', '"vip"')
    )
    response = finding()
    item = response["findings"][0]
    item["description"] = 'Missing "vip"'
    legacy = hashlib.sha256(
        json.dumps(
            [
                item["file"],
                item["line"],
                item["category"],
                item["description"].casefold(),
            ]
        ).encode()
    ).hexdigest()
    save(inputs[1], 1, response)
    r = submit(factory, inputs, "--review-repair", legacy + "=" + source, code=3)
    assert r["error"].endswith("investigate") and len(r["agent_calls"]) == 1
    response["findings"].append(dict(item, description='Missing "VIP"'))
    save(inputs[1], 1, response)
    link = binding(response, source)
    r = submit(factory, inputs, "--review-repair", link, code=3)
    assert len(r["agent_calls"]) == 1
    factory("resume", r["run_id"], "--review-evidence", link, code=3)
    assessed = json.loads(factory("inspect", r["run_id"]))["review_assessments"][-1]
    assert [f["confirmation"] for f in assessed["findings"]] == [
        "confirmed",
        "unconfirmed",
    ]
    assert not assessed["repair_eligible"]
    other = proof(
        factory,
        inputs,
        tmp_path,
        example,
        case="upper",
        test=test.replace('"a"', '"VIP"'),
    )
    second = assessed["findings"][1]["finding_id"]
    factory("resume", r["run_id"], "--review-repair", second + "=" + other, code=3)
    final = json.loads(factory("inspect", r["run_id"]))
    assert "unresolved" in final["error"]
    assert final["review_repairs"][0]["resolution"] == {
        link.split("=")[0]: "resolved",
        second: "open",
    }


@pytest.mark.parametrize("outcome", ["TimeoutError", "Error", "RuntimeError", "failed"])
def test_browser_non_assertion_cannot_confirm(outcome):
    from software_factory.harness.outcomes import check_result

    check = dict(name="browser", checks={"test_filter": outcome}, status="failed")
    with pytest.raises(ValueError):
        check_result(
            dict(harness={}, original=dict(status="failed", project_checks=[check]))
        )


@pytest.mark.docker
def test_browser_authorized_repair(factory, tmp_path, example, inputs):
    web = example.parent / "annotations"
    target = tmp_path / "browser"
    shutil.copytree(web / "repo", target)
    git(target, "init")
    git(target, "add", ".")
    git(
        target,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        "base",
    )

    def profile(name, body):
        folder = tmp_path / name
        folder.mkdir()
        path = folder / "verification.toml"
        path.write_text(
            (web / path.name).read_text().replace('baseline = "approved.png"', "")
        )
        (folder / "scenario.py").write_text(
            "def test_records(page):\n    " + body + "\n"
        )
        return path

    visible = profile("visible", 'assert page.locator("nav button").count()==3')
    focused = profile(
        "focused",
        'page.get_by_label("Filter").fill("lU")\n    assert page.locator("nav button").all_text_contents()==["Blue"]',
    )
    response = finding()
    response["findings"][0].update(
        file="app.js", line=1, description="Mixed case substring missing"
    )
    save(inputs[1], 1, response)
    save(inputs[1], 2, PASS)
    args = [
        "run",
        "--demo",
        "--repo",
        target,
        "--task",
        web / "task.toml",
        "--verification",
        visible,
    ]
    r = submit(factory, (args, inputs[1]), code=3)
    key = r["run_id"]
    probe = tmp_path / "probe"
    snapshot(target, probe)
    git(probe, "apply", "--index", str(tmp_path / "state" / key / "change.patch"))
    proof_run = json.loads(
        factory("verify", "--repo", probe, "--verification", focused, "--json", code=1)
    )
    assert proof_run["patch_sha256"] == r["patch_sha256"]
    factory("resume", key, "--review-repair", binding(response, proof_run["run_id"]))
    final = json.loads(factory("inspect", key))
    assert final["status"] == "passed"
    assert [
        p["outcome"]["project_checks"][0]["checks"] for p in final["review_probes"]
    ] == [{"test_records": "AssertionError"}, {"test_records": "passed"}]
    assert len(final["agent_calls"]) == len(final["reviews"]) == 2
    assert final["reviews"][1]["candidate_sha256"] != r["candidate_sha256"]
    assert json.loads(factory("replay", key))["matches"]
    assert git(target, "status", "--porcelain") == b""


@pytest.mark.docker
def test_restore_repair_input(factory, inputs, tmp_path, example):
    source = proof(factory, inputs, tmp_path, example)
    save(inputs[1], 1, finding())
    save(inputs[1], 2, PASS)
    path = inputs[0][-1] / "2.json"
    saved = path.read_bytes()
    path.unlink()
    r = submit(factory, inputs, "--review-repair", binding(finding(), source), code=3)
    assert r["agent_calls"][-1]["status"] == "unavailable"
    assert not r["review_repairs"] and r["repair_budget"]["used"] == 0
    path.write_bytes(saved)
    factory("resume", r["run_id"])
    final = json.loads(factory("inspect", r["run_id"]))
    assert [c["attempt"] for c in final["agent_calls"]] == [1, 2, 2]
    assert final["repair_budget"]["used"] == 1
    assert [p["status"] for p in final["review_probes"]] == ["failed", "passed"]
    assert final["reviews"][0] == r["reviews"][0]
    assert final["status"] == "passed"


@pytest.mark.docker
def test_worker_killed_during_followup(factory, inputs, tmp_path, example):
    import os
    import sys
    import time

    args, reviews = inputs
    source = proof(factory, inputs, tmp_path, example)
    save(reviews, 1, finding())
    fifo = reviews / "2.json"
    os.mkfifo(fifo)
    with subprocess.Popen(
        [
            sys.executable,
            "-c",
            "from software_factory.cli import app; app()",
            *args,
            "--review",
            "enforced",
            "--review-fixtures",
            reviews,
            "--review-repair",
            binding(finding(), source),
        ],
        stdout=subprocess.PIPE,
        text=True,
    ) as worker:
        try:
            key = worker.stdout.readline().split()[1]
            folder = tmp_path / "state" / key
            for _ in range(600):
                assert worker.poll() is None
                if (folder / "events.jsonl").read_text().count(
                    '"status": "reviewing"'
                ) == 2:
                    break
                time.sleep(0.05)
            else:
                pytest.fail("Worker never reached re-review")
            time.sleep(1.25)
        finally:
            worker.kill()
    saved = json.loads((folder / "report.json").read_text())
    assert saved["repair_budget"]["used"] == 1 and saved["execution_seconds"] > 0
    assert saved["repair_budget"]["reviewer_calls"] == 2
    fifo.unlink()
    save(reviews, 2, PASS)
    time.sleep(2)
    started = time.monotonic()
    factory("resume", key)
    final = json.loads(factory("inspect", key))
    assert (
        1
        < final["execution_seconds"] - saved["execution_seconds"]
        < time.monotonic() - started + 2.5
    )
    assert final["status"] == "passed"
    assert final["attempts"] == saved["attempts"]
    assert final["review_probes"] == saved["review_probes"]
    assert final["repair_budget"]["reviewer_calls"] == 3
    assert len(final["agent_calls"]) == 2


@pytest.mark.docker
@pytest.mark.parametrize("field", ["evidence", "recommendation"])
def test_ambiguous_claim_cannot_use_one_authorization(
    factory, inputs, tmp_path, example, field
):
    source = proof(factory, inputs, tmp_path, example)
    response = finding()
    item = response["findings"][0]
    other = dict(item, **{field: item[field].swapcase()})
    response["findings"].append(other)
    save(inputs[1], 1, response)
    save(inputs[1], 2, PASS)
    report = submit(
        factory, inputs, "--review-repair", binding(response, source), code=3
    )
    decision = report["reviews"][0]["decision"]
    assert decision["reason"] == "investigate" and not decision["repair_eligible"]
    (claim,) = decision["findings"]
    assert claim["confirmation"] == "ambiguous" and not claim["independent_evidence"]
    key = report["run_id"]
    for flag in ("--review-evidence", "--review-repair"):
        assert "Ambiguous" in factory(
            "resume", key, flag, claim["finding_id"] + "=" + source, code=2
        )
    factory("resume", key, code=3)
    final = json.loads(factory("inspect", key))
    assert not final.get("review_probes") and len(final["agent_calls"]) == 1


@pytest.mark.docker
def test_duplicate_and_changed_claim_authorizations(factory, inputs, tmp_path, example):
    source = proof(factory, inputs, tmp_path, example)
    response = finding()
    item = response["findings"][0]
    response["findings"].append(dict(item, severity="medium"))
    save(inputs[1], 1, response)
    save(inputs[1], 2, PASS)
    link = binding(response, source)
    passed = submit(factory, inputs, "--review-repair", link)
    assert passed["status"] == "passed"
    assert len(passed["reviews"][0]["decision"]["findings"]) == 1
    assert [p["status"] for p in passed["review_probes"]] == ["failed", "passed"]
    old = hashlib.sha256(
        json.dumps(
            [
                "finding-v2",
                item["file"],
                item["line"],
                item["category"],
                item["description"],
            ]
        ).encode()
    ).hexdigest()
    changed = finding()
    changed["findings"][0]["evidence"] = "B and b collapse"
    save(inputs[1], 1, changed)
    for stale in (old + "=" + source, link):
        r = submit(factory, inputs, "--review-repair", stale, code=3)
        assert len(r["agent_calls"]) == 1 and not r.get("review_probes")


@pytest.mark.docker
def test_focused_check_cannot_be_shared(factory, inputs, tmp_path, example):
    source = proof(factory, inputs, tmp_path, example)
    other = finding("requirements")
    response = finding()
    response["findings"].extend(other["findings"])
    save(inputs[1], 1, response)
    save(inputs[1], 2, PASS)
    first, second = binding(response, source), binding(other, source)
    args, reviews = inputs
    assert "different focused check" in factory(
        *args,
        "--review",
        "enforced",
        "--review-fixtures",
        reviews,
        "--review-repair",
        first,
        "--review-repair",
        second,
        code=2,
    )
    preapproved = submit(factory, inputs, "--review-repair", first, code=3)
    assert "different focused check" in factory(
        "resume", preapproved["run_id"], "--review-evidence", second, code=2
    )
    r = submit(factory, inputs, code=3)
    key = r["run_id"]
    factory("resume", key, "--review-repair", first, code=3)
    duplicate = json.loads(
        factory(
            "verify",
            "--repo",
            tmp_path / "case",
            "--verification",
            tmp_path / "case.toml",
            "--json",
            code=1,
        )
    )
    for check in (second, binding(other, duplicate["run_id"])):
        for flag in ("--review-evidence", "--review-repair"):
            assert "different focused check" in factory(
                "resume", key, flag, check, code=2
            )
    final = json.loads(factory("inspect", key))
    assert final["status"] == "blocked" and len(final["agent_calls"]) == 1


@pytest.mark.docker
@pytest.mark.parametrize("mode", ["signal", "timeout", "missing"])
def test_repair_subprocess_boundary(
    factory, inputs, tmp_path, example, monkeypatch, mode
):
    import sys

    source = proof(factory, inputs, tmp_path, example)
    save(inputs[1], 1, finding())
    save(inputs[1], 2, PASS)
    original = ScriptedAgent.propose
    output = tmp_path / "provider-output"
    command = [
        sys.executable,
        "-c",
        """
import os, signal, sys, time
from pathlib import Path
Path(sys.argv[1]).write_bytes(sys.stdin.buffer.read())
if sys.argv[2] == 'signal':
    os.kill(os.getpid(), signal.SIGTERM)
if sys.argv[2] == 'timeout':
    time.sleep(30)
""",
        str(output),
        mode,
    ]
    calls = []

    def controlled(self, request, timeout):
        calls.append(request.attempt)
        proposal = original(self, request, timeout)
        if request.attempt == 2:
            argv = (
                [str(tmp_path / "missing-provider")]
                if mode == "missing" and len(calls) == 2
                else command
            )
            subprocess.run(
                argv, input=proposal.model_dump_json().encode(), check=True, timeout=1
            )
        return proposal

    monkeypatch.setattr(ScriptedAgent, "propose", controlled)
    r = submit(
        factory,
        inputs,
        "--review-repair",
        binding(finding(), source),
        "--max-review-repairs",
        1,
        "--max-retries",
        1,
        code=3,
    )
    key = r["run_id"]
    assert r["repair_budget"]["used"] == 0 and len(r["attempts"]) == 1
    if mode == "missing":
        assert "repair_dispatch" not in r and not output.exists()
        factory("resume", key)
        final = json.loads(factory("inspect", key))
        assert final["status"] == "passed" and calls == [1, 2, 2]
        assert (
            final["repair_budget"]["used"] == 1
            and final["repair_budget"]["remaining"] == 0
        )
        return
    assert output.stat().st_size and r["repair_dispatch"] == 2
    assert ("signal" if mode == "signal" else "timed out") in r["error"]
    for _ in range(2):
        assert "interrupted before candidate checkpoint" in factory(
            "resume", key, code=3
        )
    final = json.loads(factory("inspect", key))
    assert calls == [1, 2] and final["repair_budget"] == r["repair_budget"]
    assert final["agent_calls"] == r["agent_calls"] and final["repair_dispatch"] == 2


@pytest.mark.docker
def test_authorized_repair_rechecks_requirements(
    factory, inputs, tmp_path, repo, example
):
    (repo / "spec.md").write_text(
        "## R1 — Validate and deduplicate\n## R2 — Preserve empty input\n"
    )
    git(repo, "add", "spec.md")
    git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        "spec",
    )
    source = proof(factory, inputs, tmp_path, example)
    task = tmp_path / "task.toml"
    task.write_text((example / "task.toml").read_text() + '\ncontext = ["spec.md"]\n')
    args, reviews = inputs
    args[args.index("--task") + 1] = task
    (tmp_path / "verification.toml").write_text(
        (example / "data.toml")
        .read_text()
        .split("[[harness.commands]]")[0]
        .replace('["data", "commands"]', '["data"]')
    )
    control, defect = json.loads((example / "cases.json").read_text())
    (tmp_path / "cases.json").write_text(
        json.dumps([dict(defect, check_id="valid"), dict(control, check_id="empty")])
    )
    mapping = tmp_path / "requirements.toml"
    mapping.write_text("""version = 1
spec = "spec.md"
[[requirements]]
id = "R1"
check_id = "valid"
baseline = "expected_failure"
[[requirements]]
id = "R2"
check_id = "empty"
baseline = "must_pass"
""")
    save(reviews, 1, finding())
    save(reviews, 2, PASS)
    r = submit(
        factory,
        inputs,
        "--requirements",
        mapping,
        "--review-repair",
        binding(finding(), source),
    )
    assert r["status"] == "passed" and r["repair_budget"]["used"] == 1
    assert [a["project_checks"][0]["checks"]["cases"] for a in r["attempts"]] == [
        {"valid": "passed", "empty": "passed"}
    ] * 2
    replay = json.loads(factory("replay", r["run_id"]))
    assert replay["matches"] and replay["coverage"]["passed"] == 2
    assert replay["review_checks"][0]["status"] == "passed"


@pytest.mark.docker
def test_parallel_interrupted_authorized_dispatch(
    factory, inputs, tmp_path, example, monkeypatch
):
    """Stop the actual child after a durable dispatch, before the repair returns."""
    import os
    import time

    from software_factory.execution import worker

    source = proof(factory, inputs, tmp_path, example)
    save(inputs[1], 1, finding())
    fifo = inputs[0][-1] / "2.json"
    good = fifo.read_bytes()
    fifo.unlink()
    os.mkfifo(fifo)
    queued = submit(
        factory, inputs, "--queue-only", "--review-repair", binding(finding(), source)
    )
    key = queued["run_id"]
    path = tmp_path / "state" / key / "report.json"
    launch = worker.launch

    def interrupt(out, run_id, locks):
        proc = launch(out, run_id, locks)
        try:
            limit = time.monotonic() + 60
            while time.monotonic() < limit:
                assert proc.poll() is None
                if json.loads(path.read_text()).get("repair_dispatch") == 2:
                    return proc
                time.sleep(0.05)
            pytest.fail("No repair dispatch")
        finally:
            proc.terminate()

    monkeypatch.setattr(worker, "launch", interrupt)
    factory("worker", "--jobs", 2)
    blocked = json.loads(factory("inspect", key))
    assert blocked["status"] == "blocked" and blocked["repair_dispatch"] == 2
    assert blocked["repair_budget"]["used"] == 0
    fifo.unlink()
    fifo.write_bytes(good)
    assert "interrupted before candidate checkpoint" in factory("resume", key, code=3)
    after = json.loads(factory("inspect", key))
    assert len(after["agent_calls"]) == 2
    for field in ("candidate_sha256", "attempts", "repair_budget", "reviews"):
        assert after[field] == blocked[field]
