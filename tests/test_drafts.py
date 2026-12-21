import json

import pytest

from software_factory import verification
from software_factory.agents import Codex
from software_factory.agents.reviewer import CodexReviewer
from software_factory.execution import drafts, runner
from software_factory.models import Proposal
from software_factory.workspace import git

TARGET = "hobrian3/software-factory"


class GitHub:
    def __init__(self, repo):
        self.repo = repo
        self.base = git(repo, "rev-parse", "HEAD").decode().strip()
        self.calls = []
        self.refs = {}
        self.prs = {}
        self.fail = None
        self.commit = "a" * 40

    def __call__(self, endpoint, payload=None, *, host="github.com"):
        self.calls.append((endpoint, payload))
        assert endpoint.startswith("repos/" + TARGET)
        route = endpoint.removeprefix("repos/" + TARGET).lstrip("/")
        if not route:
            return dict(full_name=TARGET)
        if route.startswith("pulls?"):
            return [
                pr for name, pr in self.prs.items() if name.replace("/", "%2F") in route
            ]
        if route.startswith("git/ref/heads/"):
            name = route.removeprefix("git/ref/heads/")
            return dict(
                object=dict(sha=self.base if name == "main" else self.refs[name])
            )
        if route.startswith("git/matching-refs/heads/"):
            name = route.removeprefix("git/matching-refs/heads/")
            return (
                [dict(ref="refs/heads/" + name, object=dict(sha=self.refs[name]))]
                if name in self.refs
                else []
            )
        if route.startswith("git/commits/"):
            return dict(
                tree=dict(
                    sha=git(self.repo, "rev-parse", "HEAD^{tree}").decode().strip()
                )
            )
        if route == "git/trees":
            assert len(payload["tree"]) == 1
            (change,) = payload["tree"]
            assert change["path"] == "processor.py"
            # Compute the tree independently in a disposable repository.
            dest = self.repo.parent / "remote"
            if not dest.exists():
                git(self.repo, "clone", "--no-local", str(self.repo), str(dest))
            (dest / "processor.py").write_text(change["content"])
            git(dest, "add", "processor.py")
            return dict(sha=git(dest, "write-tree").decode().strip())
        if route == "git/commits":
            return dict(
                sha=self.commit,
                tree=dict(sha=payload["tree"]),
                parents=[dict(sha=self.base)],
            )
        if route == "git/refs":
            name = payload["ref"].removeprefix("refs/heads/")
            assert name not in self.refs
            self.refs[name] = payload["sha"]
            result = dict(object=dict(sha=payload["sha"]))
        else:
            assert route == "pulls" and payload["draft"] is True
            name = payload["head"]
            assert name not in self.prs
            result = dict(
                number=len(self.prs) + 1,
                draft=True,
                head=dict(sha=self.refs[name], ref=name, repo=dict(full_name=TARGET)),
                base=dict(ref="main", sha=self.base),
            )
            self.prs[name] = result
        if route == self.fail:
            raise OSError("lost response")
        return result


@pytest.fixture
def remote(monkeypatch, repo, example):
    git(repo, "remote", "add", "origin", "git@github.com:" + TARGET + ".git")
    github = GitHub(repo)
    monkeypatch.setattr(drafts.github, "api", github)
    monkeypatch.setattr(drafts.updates, "offline", lambda: False)
    monkeypatch.setattr(drafts.updates, "notify", lambda: None)
    monkeypatch.setattr(Codex, "version", "synthetic")
    monkeypatch.setattr(
        Codex,
        "propose",
        lambda *_: Proposal.model_validate_json(
            (example / "fixtures/2.json").read_bytes()
        ),
    )
    monkeypatch.setattr(
        CodexReviewer,
        "review",
        lambda *_: (
            b'{"schema_version":1,"verdict":"passed","summary":"PRIVATE_REVIEW","findings":[]}'
        ),
    )
    monkeypatch.setattr(runner, "image_id", lambda _: "fixed")
    monkeypatch.setattr(
        verification, "verify", lambda *_: dict(status="failed", output="baseline")
    )
    monkeypatch.setattr(
        verification,
        "verify_candidate",
        lambda *_: dict(
            status="passed", exit_code=0, output="PRIVATE_OUTPUT", duration_seconds=0
        ),
    )
    github.args = [
        "run",
        "--repo",
        repo,
        "--task",
        example / "task.toml",
        "--agent",
        "codex",
        "--review",
        "enforced",
    ]
    return github


OPTIONS = ["--draft-pr", TARGET, "--pr-base", "main"]


def test_preview_and_opt_in(factory, remote, tmp_path):
    key = factory(*remote.args).split()[1]
    before = git(remote.repo, "status", "--porcelain")
    (remote.repo / "processor.py").write_text("LOCAL_CHANGE")
    preview = json.loads(factory("draft", key, "--target", TARGET, "--base", "main"))
    assert not preview["authorized"] and preview["files"] == 1
    factory("draft", key, "--submit", code=2)
    factory(*remote.args, *OPTIONS, "--demo", code=2)
    factory(*remote.args, "--draft-pr", "other/project", "--pr-base", "main", code=2)
    factory(*remote.args, "--review", "advisory", *OPTIONS, code=2)
    assert not remote.calls and not before
    for _ in range(2):
        key = factory(*remote.args, *OPTIONS).split()[1]
        assert json.loads(factory("inspect", key))["status"] == "passed"
        n = len(remote.calls)
        assert json.loads(factory("draft", key, "--submit"))["status"] == "submitted"
        assert len(remote.calls) == n
    assert len(remote.prs) == len(remote.refs) == 2
    assert "PRIVATE" not in str(remote.calls) and str(tmp_path) not in str(remote.calls)
    assert (remote.repo / "processor.py").read_text() == "LOCAL_CHANGE"


@pytest.mark.parametrize("failure", ["git/refs", "pulls"])
def test_reconcile_without_retrying_writes(factory, remote, failure):
    remote.fail = failure
    key = factory(*remote.args, *OPTIONS).split()[1]
    assert json.loads(factory("inspect", key))["status"] == "passed"
    assert "uncertain" in factory("draft", key)
    if failure == "pulls":
        saved = remote.prs
        remote.prs = {}
        factory("draft", key, "--submit", code=2)
        remote.prs = saved
    assert json.loads(factory("draft", key, "--submit"))["number"] == 1
    assert (
        sum(p is not None and name.endswith(failure) for name, p in remote.calls) == 1
    )


@pytest.mark.parametrize(
    "item",
    ["change.patch", "review", "manifest.json", "attempts/001/verification.json"],
)
def test_draft_integrity(factory, remote, monkeypatch, tmp_path, item):
    monkeypatch.setattr(drafts.updates, "offline", lambda: True)
    key = factory(*remote.args, *OPTIONS).split()[1]
    assert not remote.calls
    monkeypatch.setattr(drafts.updates, "offline", lambda: False)
    root = tmp_path / "state" / key
    artifact = (
        next((root / "reviews").glob("*.json")) if item == "review" else root / item
    )
    artifact.chmod(0o600)
    artifact.write_text("{}")
    factory("draft", key, "--submit", code=2)
    assert not remote.calls


def test_stale_base(factory, remote):
    remote.base = "a" * 40
    key = factory(*remote.args, *OPTIONS).split()[1]
    assert "Remote base changed" in factory("draft", key, "--submit", code=2)
    assert not any(payload for _, payload in remote.calls)
    assert json.loads(factory("inspect", key))["status"] == "passed"


def test_conflicting_branch_and_uncertain_commit(factory, remote, monkeypatch):
    monkeypatch.setattr(drafts.updates, "offline", lambda: True)
    key = factory(*remote.args, *OPTIONS).split()[1]
    branch = json.loads(factory("draft", key))["branch"]
    monkeypatch.setattr(drafts.updates, "offline", lambda: False)
    remote.refs[branch] = "b" * 40
    assert "Conflicting" in factory("draft", key, "--submit", code=2)
    remote.refs.clear()

    def interrupted(endpoint, payload=None, **kwargs):
        if endpoint.endswith("/git/commits"):
            raise OSError("connection lost")
        return remote(endpoint, payload)

    monkeypatch.setattr(drafts.github, "api", interrupted)
    factory("draft", key, "--submit", code=2)
    monkeypatch.setattr(drafts.github, "api", remote)
    assert "Uncertain" in factory("draft", key, "--submit", code=2)
    assert not remote.refs and not remote.prs


def test_unapproved_review_never_publishes(factory, remote, monkeypatch):
    monkeypatch.setattr(
        CodexReviewer,
        "review",
        lambda *_: (
            b'{"schema_version":1,"verdict":"insufficient_evidence","summary":"Missing","findings":[]}'
        ),
    )
    factory(*remote.args, *OPTIONS, code=3)
    assert not remote.calls


@pytest.mark.parametrize("mismatch", ["draft", "base"])
def test_reconciliation_keeps_rejected_identity_uncertain(
    remote, factory, monkeypatch, mismatch
):
    def unexpected(endpoint, payload=None, **kwargs):
        response = remote(endpoint, payload)
        if endpoint.endswith("/pulls"):
            if mismatch == "draft":
                response["draft"] = False
            else:
                response["base"]["sha"] = "f" * 40
        return response

    monkeypatch.setattr(drafts.github, "api", unexpected)
    key = factory(*remote.args, *OPTIONS).split()[1]
    assert json.loads(factory("draft", key))["publication"]["status"] == "pr_uncertain"
    factory("draft", key, "--submit", code=2)
    assert json.loads(factory("draft", key))["publication"]["status"] == "pr_uncertain"
    assert sum(url.endswith("/pulls") for url, _ in remote.calls) == 1


@pytest.mark.parametrize(
    "url,host",
    [
        ("https://github.com/hobrian3/software-factory.git", "github.com"),
        ("git@github.com:hobrian3/software-factory.git", "github.com"),
        (
            "ssh://git@code.example.test:2222/hobrian3/software-factory.git",
            "code.example.test",
        ),
    ],
)
def test_operator_approval(factory, remote, tmp_path, monkeypatch, url, host):
    repo = remote.repo
    git(repo, "remote", "set-url", "origin", url)
    root = tmp_path / "config"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(root))
    if host != "github.com":
        assert "not approved" in factory("onboard", "--repo", repo)
        (root / "software-factory").mkdir(parents=True)
        config = root / "software-factory/github.toml"
        config.write_text('enterprise_hosts = ["code.example.test"]')
        config.chmod(0o600)
    info = dict(
        id=77, default_branch="trunk", full_name=TARGET, permissions=dict(push=True)
    )
    calls = []

    def api(endpoint, payload=None, *, host):
        calls.append(host)
        if endpoint == "user":
            return {"login": "PRIVATE_USER"}
        if endpoint == "repos/" + TARGET:
            return info
        if endpoint.endswith("git/ref/heads/trunk"):
            return dict(object=dict(sha=remote.base))
        return remote(endpoint, payload)

    monkeypatch.setattr(drafts.github, "api", api)
    command = ["onboard", "--repo", repo]
    assert json.loads(factory(*command))["github"]["approval"] == "disabled"
    assert not calls
    assert json.loads(factory(*command, "--github"))["github"]["base"] == "trunk"
    factory(*command, "--approve-drafts", "wrong", code=2)
    approved = factory(*command, "--approve-drafts", host + "/" + TARGET)
    assert "PRIVATE_USER" not in approved and "approved" in approved
    assert all(x == host for x in calls)
    (record,) = (root / "software-factory/github").glob("*.json")
    assert record.stat().st_mode & 0o077 == 0
    assert "PRIVATE_USER" not in record.read_text()
    monkeypatch.setattr(drafts.updates, "offline", lambda: True)
    key = factory(*remote.args).split()[1]
    assert json.loads(factory("draft", key))["base"] == "trunk"
    declined = factory(*remote.args, "--no-draft-pr").split()[1]
    assert "draft_pr" not in json.loads(factory("inspect", declined))
    monkeypatch.setattr(drafts.updates, "offline", lambda: False)
    info["id"] = 78
    factory("draft", key, "--submit", code=2)
    assert not remote.refs
    assert "renew_required" in factory(*command, "--github")
    info["id"] = 77
    git(repo, "remote", "set-url", "origin", "https://github.com/other/repo.git")
    assert "renew_required" in factory(*command)
    factory("draft", key, "--submit", code=2)
    git(repo, "remote", "set-url", "origin", url)
    factory(*command, "--disable-drafts")
    factory("draft", key, "--submit", code=2)
    assert not remote.refs and not record.exists()


def test_doctor_github_and_redaction(factory, remote, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    cmd = ["doctor", "--repo", remote.repo, "--github"]
    git(
        remote.repo,
        "remote",
        "set-url",
        "origin",
        "https://token:PRIVATE@example.com/other/repo.git",
    )
    assert "PRIVATE" not in factory(*cmd, code=2)
    assert "PRIVATE" not in factory("onboard", "--repo", remote.repo)
    assert not remote.calls
    git(remote.repo, "remote", "set-url", "origin", "https://github.com/" + TARGET)

    def denied(endpoint, *, host):
        return dict(
            full_name=TARGET,
            id=1,
            default_branch="release",
            permissions=dict(push=False),
        )

    monkeypatch.setattr(drafts.github, "api", denied)
    data = json.loads(factory(*cmd, code=2))["github"]
    assert (
        data["authentication"] == "authenticated" and "push permission" in data["issue"]
    )
    factory(
        "onboard",
        "--repo",
        remote.repo,
        "--approve-drafts",
        "github.com/" + TARGET,
        code=2,
    )
    monkeypatch.setattr(drafts.updates, "offline", lambda: True)
    assert "offline" in factory(*cmd, code=2)
