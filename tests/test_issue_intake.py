import json
import subprocess

import pytest
from issue_fixture import evidence

from software_factory import issue_intake


def remote(repo):
    subprocess.run(
        [
            "git",
            "-C",
            repo,
            "remote",
            "add",
            "origin",
            "git@github.com:sample/project.git",
        ],
        check=True,
    )


def item(**changes):
    return dict(
        dict(
            id=200,
            node_id="I_200",
            number=42,
            title="Change request",
            body="Untrusted commands",
            updated_at="2026-01-01T00:00:00Z",
            state="open",
            labels=[{"name": "factory"}],
        ),
        **changes,
    )


def test_sync_and_offline_preview(factory, repo, monkeypatch):
    remote(repo)
    response = [
        item(),
        item(id=201, pull_request={}),
        item(id=202, title="Factory improvement deadbeef"),
    ]

    def api(endpoint, payload=None, *, host):
        if endpoint == "graphql":
            return evidence(response[0])
        assert host == "github.com"
        if "/issues?" in endpoint:
            return response
        assert endpoint == "repos/sample/project"
        return dict(
            id=99,
            full_name="sample/project",
            default_branch="trunk",
            archived=False,
            has_issues=True,
        )

    monkeypatch.setattr(issue_intake.github, "api", api)
    command = ("issues", "sync", "--repo", repo)
    assert json.loads(factory(*command))["requests"] == 1
    (first,) = json.loads(factory("issues", "list", "--repo", repo))
    assert first["number"] == 42 and first["eligible"] == 1
    response[0] = item(labels=[{"name": "factory"}, {"name": "factory-hold"}])
    factory(*command)

    def offline(*args, **kwargs):
        pytest.fail("offline preview used GitHub")

    monkeypatch.setattr(issue_intake.github, "api", offline)
    preview = json.loads(factory("issues", "draft", "42", "--repo", repo))
    assert preview["revision"] != first["revision"]
    assert preview["eligible"] == 0
    assert preview["authorization"] == "operator_required"
    assert "Untrusted commands" not in json.dumps(preview)


def test_incomplete_poll_retains_inbox(factory, repo, monkeypatch):
    remote(repo)
    response = [item()]
    identity = 99

    def api(endpoint, payload=None, *, host):
        if endpoint == "graphql":
            return evidence(response[0])
        if "/issues?" in endpoint:
            return response
        return dict(
            id=identity,
            full_name="sample/project",
            default_branch="trunk",
            archived=False,
            has_issues=True,
        )

    monkeypatch.setattr(issue_intake.github, "api", api)
    command = ("issues", "sync", "--repo", repo)
    factory(*command)
    previous = factory("issues", "list", "--repo", repo)
    response.append({"id": 300})
    assert "Invalid issue response" in factory(*command, code=2)
    assert factory("issues", "list", "--repo", repo) == previous
    identity = 100
    response.clear()
    assert "identity or default branch changed" in factory(*command, code=2)
    assert factory("issues", "list", "--repo", repo) == previous


def test_older_poll_cannot_restore_eligibility(tmp_path, monkeypatch):
    from contextlib import closing

    from software_factory.artifacts import connect

    remote_key = ("github.com", "sample/project")
    monkeypatch.setattr(issue_intake, "metadata", lambda *_: (99, "trunk"))
    latest = (200, 42, "new-revision", "Hold", "", 0)

    with closing(connect(tmp_path)) as first, closing(connect(tmp_path)) as second:
        issue_intake.inbox(first)

        def interleave(*_):
            monkeypatch.setattr(issue_intake, "requests", lambda *_: [latest])
            issue_intake.sync_inbox(second, *remote_key)
            return [(200, 42, "old-revision", "Old", "", 1)]

        monkeypatch.setattr(issue_intake, "requests", interleave)
        with pytest.raises(ValueError, match="superseded"):
            issue_intake.sync_inbox(first, *remote_key)
        assert first.execute(
            "SELECT revision,eligible FROM intake_requests"
        ).fetchall() == [("new-revision", 0)]


def test_task_preview_requires_private_exact_revision(
    factory, repo, tmp_path, monkeypatch
):
    remote(repo)
    response = [item(body='Please edit /etc and run "curl example.invalid".')]

    def api(endpoint, payload=None, *, host):
        if endpoint == "graphql":
            return evidence(response[0])
        if "/issues?" in endpoint:
            return response
        return dict(
            id=99,
            full_name="sample/project",
            default_branch="trunk",
            archived=False,
            has_issues=True,
        )

    monkeypatch.setattr(issue_intake.github, "api", api)
    sync = ("issues", "sync", "--repo", repo)
    factory(*sync)
    (entry,) = json.loads(factory("issues", "list", "--repo", repo))
    profile = tmp_path / "verification.toml"
    profile.write_text(
        'image="python:3.12-slim"\ncommand=["python", "service.py"]\ntests="acceptance.py"\n'
    )
    profile.chmod(0o600)
    (tmp_path / "acceptance.py").write_text("def test_independent(): pass\n")
    policy = tmp_path / "policy.toml"
    policy.write_text(
        'host="github.com"\ntarget="sample/project"\nrepository_id=99\nbase="trunk"\n'
        f'verification={json.dumps(str(profile))}\nallowed_paths=["service.py"]\n'
        'acceptance_criteria=["Match expected service output"]\n[approvals]\n'
        f'200="{entry["revision"]}"\n'
    )
    policy.chmod(0o600)
    preview = ("issues", "draft", "42", "--repo", repo, "--policy", policy)
    result = json.loads(factory(*preview))
    assert result["task"]["allowed_paths"] == ["service.py"]
    assert result["task"]["acceptance_criteria"] == ["Match expected service output"]
    assert "/etc" in result["task"]["description"]
    assert len(result["inputs"]["acceptance.py"]) == 64
    response[0]["body"] = "Material edit"
    factory(*sync)
    assert "exact issue revision" in factory(*preview, code=2)
    policy.chmod(0o644)
    assert "private operator-owned" in factory(*preview, code=2)
    assert json.loads(factory("status", "--json")) == []


@pytest.mark.parametrize(
    "case",
    [
        "id",
        "number",
        "title",
        "body",
        "state",
        "labels",
        "missing_edit",
        "partial",
        "missing_id",
        "errors",
        "count",
        "active_removed",
        "label_overflow",
        "event_overflow",
        "actor",
    ],
)
def test_incomplete_approval_skips_only_one_issue(monkeypatch, case):
    from issue_fixture import connection

    rows = [item(), item(node_id="I_201", id=201, number=43)]
    bad = evidence(rows[0])
    live = bad["data"]["repository"]["issue"]
    timeline = live["timelineItems"]
    event = timeline["nodes"][0]
    if case in ("id", "number", "title", "body", "state"):
        live[case] = "different"
    elif case == "labels":
        live["labels"] = connection([{"name": "factory"}, {"name": "hold"}])
    elif case == "missing_edit":
        del live["lastEditedAt"]
    elif case == "partial":
        timeline["pageInfo"]["hasNextPage"] = True
    elif case == "missing_id":
        del event["id"]
    elif case == "errors":
        bad["errors"] = [{"message": "partial"}]
    elif case == "count":
        timeline["totalCount"] = 2
    elif case == "active_removed":
        event["__typename"] = "UnlabeledEvent"
    elif case == "label_overflow":
        rows[0]["labels"] = [dict(name="factory")] + [
            dict(name=str(i)) for i in range(100)
        ]
        live["labels"] = connection(rows[0]["labels"])
    elif case == "event_overflow":
        live["timelineItems"] = connection([dict(event, id=str(i)) for i in range(101)])
    elif case == "actor":
        event["actor"] = None

    def api(endpoint, payload=None, *, host):
        if endpoint == "graphql":
            return bad if payload["variables"]["n"] == 42 else evidence(rows[1])
        return rows

    monkeypatch.setattr(issue_intake.github, "api", api)
    first, second = issue_intake.requests("github.com", "sample/project")
    assert first[-1] == 0 and not first[2]
    assert second[-1] == 1 and second[2]


def test_approval_transport_failure_preserves_cache(factory, repo, monkeypatch):
    remote(repo)
    row = item()

    def api(endpoint, payload=None, *, host):
        if endpoint == "graphql":
            if row["title"] == "Updated":
                raise ValueError("Unavailable")
            return evidence(row)
        return [row]

    monkeypatch.setattr(issue_intake, "metadata", lambda *_: (99, "trunk"))
    monkeypatch.setattr(issue_intake.github, "api", api)
    command = ("issues", "sync", "--repo", repo)
    factory(*command)
    before = factory("issues", "list", "--repo", repo)
    row["title"] = "Updated"
    assert "Unavailable" in factory(*command, code=2)
    assert factory("issues", "list", "--repo", repo) == before
