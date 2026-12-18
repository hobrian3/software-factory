import hashlib
import json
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


def test_exhaustion(factory, fast):
    for i in (1, 2):
        save(fast[1], i, finding(severity="critical"))
    r = submit(factory, fast, "--max-retries", 1, code=3)
    assert len(r["reviews"]) == 2 and "budget exhausted" in r["error"]
    assert r["review_repairs"][0]["outcome"] == "failed"
    assert r["attempts"][1]["review_repair_of"] == r["reviews"][0]["review_id"]
    factory("resume", r["run_id"], code=3)
    assert len(json.loads(factory("inspect", r["run_id"]))["reviews"]) == 2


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
