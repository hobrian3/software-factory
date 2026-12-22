import hashlib
import json

import pytest

from software_factory.agents.reviewer import LIVE_REVIEWERS, ScriptedReviewer
from software_factory.workspace import git


def commit(repo, message):
    git(repo, "add", ".")
    git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        message,
    )
    return git(repo, "rev-parse", "HEAD").decode().strip()


@pytest.fixture
def review(tmp_path, repo, factory, monkeypatch):
    for adapter in LIVE_REVIEWERS.values():
        monkeypatch.setattr(
            adapter, "review", lambda *_: pytest.fail("unexpected model call")
        )
    (tmp_path / "1.json").write_text(
        json.dumps(
            dict(schema_version=1, verdict="passed", summary="Control", findings=[])
        )
    )
    monkeypatch.chdir(repo)

    def invoke(*args, code=0):
        return json.loads(
            factory(
                "review",
                *args,
                "--demo",
                "--review-fixtures",
                tmp_path,
                "--json",
                code=code,
            )
        )

    return invoke


def fingerprint(repo):
    return {p.relative_to(repo): p.read_bytes() for p in repo.rglob("*") if p.is_file()}


def test_local_snapshots(repo, review, tmp_path, monkeypatch):
    guidance = {name: (repo / name).read_text() for name in ("AGENTS.md", "README.md")}
    start = git(repo, "rev-parse", "HEAD").decode().strip()
    git(repo, "checkout", "-b", "upstream")
    (repo / "other").write_text("unrelated")
    base = commit(repo, "other")
    git(repo, "checkout", "-b", "topic", start)
    (repo / "added").write_text("branch")
    head = commit(repo, "topic")
    (repo / "added").write_text("staged")
    git(repo, "add", "added")
    (repo / "processor.py").unlink()
    (repo / "new").write_text("new")
    (repo / "AGENTS.md").write_text("dirty")
    before = fingerprint(repo)
    requests = []
    original = ScriptedReviewer.review

    def observe(self, request, timeout):
        requests.append(request)
        return original(self, request, timeout)

    monkeypatch.setattr(ScriptedReviewer, "review", observe)
    branch = review("--base", "upstream", "--head", "HEAD")
    dirty = review("--working-tree")
    assert fingerprint(repo) == before
    assert (branch["base_commit"], branch["head_commit"], branch["merge_base"]) == (
        base,
        head,
        start,
    )
    assert dirty["base_commit"] == head
    assert branch["patch_sha256"] != dirty["patch_sha256"]
    assert len(requests) == 2
    assert requests[0].candidate == {**guidance, "added": "branch"}
    assert requests[1].candidate == {
        **guidance,
        "added": "staged",
        "new": "new",
        "AGENTS.md": "dirty",
    }
    assert "processor.py" in requests[1].original
    for entry, request in zip((branch, dirty), requests, strict=True):
        assert entry["complete"] and entry["verification_status"] == "unverified"
        assert (
            entry["patch_sha256"] == hashlib.sha256(request.diff.encode()).hexdigest()
        )
        path = tmp_path / "state" / "reviews" / (entry["review_id"] + ".json")
        assert path.stat().st_mode & 0o777 == 0o400
        assert json.loads(path.read_bytes())["policy"] == entry["policy"]


def test_invalid_modes(repo, review, factory):
    for args in [
        (),
        ("--base", "HEAD"),
        ("--head", "HEAD"),
        ("--working-tree", "--base", "x", "--head", "y"),
        ("id", "--working-tree"),
        ("--base", "HEAD", "--head", "HEAD"),
        ("--working-tree",),
        ("--working-tree", "--out", repo),
    ]:
        assert review(*args, code=2)["status"] == "unavailable"
    for args in [
        ("--demo",),
        ("--review-fixtures", repo),
        ("--demo", "--review-agent", "copilot", "--review-fixtures", repo),
    ]:
        expected = (
            "cannot select a live reviewer"
            if "--review-agent" in args
            else "requires both --demo"
        )
        assert expected in factory("review", "--working-tree", *args, code=2)
    git(repo, "tag", "duplicate")
    git(repo, "branch", "duplicate")
    assert (
        "ambiguous"
        in review("--base", "duplicate", "--head", "HEAD", code=2)["error"].lower()
    )


def test_incomplete(repo, review, tmp_path):
    (repo / "big").write_text("X" * 256001)
    result = review("--working-tree", code=2)
    assert not result["complete"] and result["error"] == "context_too_large"
    (repo / "big").write_text("ok")
    (tmp_path / "1.json").write_text("bad")
    result = review("--working-tree", code=2)
    assert not result["complete"] and result["error"] == "malformed_response"
    assert result["verdict"] is None


def test_hidden_and_normalized_edits(repo, review):
    git(repo, "update-index", "--assume-unchanged", "processor.py")
    (repo / "processor.py").write_text("hidden")
    assert "assume-unchanged" in review("--working-tree", code=2)["error"]
    git(repo, "update-index", "--no-assume-unchanged", "processor.py")
    (repo / ".gitattributes").write_text("processor.py text eol=lf\n")
    (repo / "processor.py").write_bytes(b"changed\r\n")
    assert "normalization" in review("--working-tree", code=2)["error"]


def test_provider_inputs_are_identical(repo, factory, monkeypatch):
    monkeypatch.chdir(repo)
    (repo / "change").write_text("manual")
    calls = []

    def observe(self, request, timeout):
        calls.append(request)
        return b'{"schema_version":1,"verdict":"insufficient_evidence","summary":"Missing requirements","findings":[]}'

    for adapter in LIVE_REVIEWERS.values():
        monkeypatch.setattr(adapter, "review", observe)
    for provider in ("codex", "copilot"):
        result = json.loads(
            factory(
                "review", "--working-tree", "--review-agent", provider, "--json", code=1
            )
        )
        assert result["provider"] == provider and result["policy"] == "advisory-v1"
        assert not result["complete"] and result["recommended_action"] == "triage"
    assert len(calls) == 2 and calls[0] == calls[1]
    assert calls[0].task is None and calls[0].verification == {"status": "unverified"}


def test_snapshot_exclusions(repo, review):
    (repo / ".factory").mkdir()
    (repo / ".factory/config.toml").write_text("checks=[]")
    assert "configuration" in review("--working-tree", code=2)["error"]
    (repo / ".factory/config.toml").unlink()
    (repo / "blob").write_bytes(b"a\x00b")
    assert review("--working-tree", code=2)["error"] == "binary_context"
    git(repo, "config", "filter.example.clean", "false")
    assert "external Git filters" in review("--working-tree", code=2)["error"]


@pytest.mark.parametrize("setting", ["false", "off", "0", "true", "./monitor"])
def test_explicit_fsmonitor(repo, review, setting):
    (repo / "change").write_text("manual")
    git(repo, "config", "core.fsmonitor", setting)
    before = fingerprint(repo)
    if setting in {"true", "./monitor"}:
        assert "filesystem monitors" in review("--working-tree", code=2)["error"]
    else:
        assert review("--working-tree")["files"] == ["change"]
    assert fingerprint(repo) == before
