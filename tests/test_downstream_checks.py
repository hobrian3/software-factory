"""Synthetic classic protection, CI, review and workflow evidence."""

from copy import deepcopy
from types import SimpleNamespace
from urllib.parse import quote

import pytest
from test_downstream_proof import proof_fixture

from software_factory.downstream_checks import protected_checks
from software_factory.downstream_policy import Hold


def checks_fixture(policy, pr):
    head = pr["head"]["sha"]
    branch = quote(policy.base, safe="")
    bindings = [
        {"context": policy.check_name, "app_id": policy.actions_app_id},
        {"context": "Application CI", "app_id": 5021},
    ]
    checks = [
        {
            "name": binding["context"],
            "app": {"id": binding["app_id"]},
            "id": 662 + index,
            "check_suite": {"id": 310 + index},
            "head_sha": head,
            "status": "completed",
            "conclusion": "success",
        }
        for index, binding in enumerate(bindings)
    ]
    protection = {
        "enforce_admins": {"enabled": True},
        "allow_force_pushes": {"enabled": False},
        "allow_deletions": {"enabled": False},
        "required_conversation_resolution": {"enabled": True},
        "required_status_checks": {
            "strict": True,
            "checks": bindings,
            "contexts": [binding["context"] for binding in bindings],
        },
        "required_pull_request_reviews": {
            "required_approving_review_count": 0,
            "dismiss_stale_reviews": True,
            "require_code_owner_reviews": False,
            "require_last_push_approval": False,
            "bypass_pull_request_allowances": {"teams": [], "users": [], "apps": []},
        },
    }
    api = {
        **proof_fixture(policy, pr, checks[0], pr["merge_commit_sha"]),
        f"branches/{branch}/protection": protection,
        f"rules/branches/{branch}": [],
        f"commits/{head}/check-runs?filter=all": {
            "total_count": 2,
            "check_runs": checks,
        },
        f"commits/{head}/statuses": [],
        f"commits/{pr['merge_commit_sha']}/statuses": [],
        f"commits/{pr['merge_commit_sha']}/check-runs?filter=all": {
            "total_count": 0,
            "check_runs": [],
        },
        f"pulls/{pr['number']}/reviews": [],
    }
    review = {
        "baseRefOid": pr["base"]["sha"],
        "headRefOid": head,
        "reviewDecision": None,
        "reviewThreads": {"pageInfo": {"hasNextPage": False}, "nodes": []},
    }
    return api, review


_HEAD = "c" * 40
_APPROVAL = {
    "state": "APPROVED",
    "commit_id": _HEAD,
    "author_association": "MEMBER",
    "user": {"id": 14, "type": "User", "login": "alice"},
}


@pytest.fixture
def case():
    policy = SimpleNamespace(
        version=1,
        base="stable/1",
        check_name="verify / FactoryLight acceptance",
        actions_app_id=15368,
        workflow_id=43,
        factorylight_sha="a" * 40,
    )
    repo = {"id": 712, "full_name": "example/project"}
    pr = {
        "number": 42,
        "user": {"id": 13},
        "base": {"ref": policy.base, "sha": "b" * 40, "repo": repo},
        "head": {"ref": "topic", "sha": _HEAD, "repo": repo},
        "merge_commit_sha": "d" * 40,
    }
    api, review = checks_fixture(policy, pr)
    protection = api["branches/stable%2F1/protection"]
    for login, uid in [("alice", 14), ("bob", 15)]:
        api[f"collaborators/{login}/permission"] = dict(
            user=dict(id=uid, login=login, type="User"), permission="write"
        )

    def pages(path, key=None):
        return api[path][key] if key else api[path]

    def run():
        return protected_checks(
            api.__getitem__, pages, {42: review}.__getitem__, policy, pr
        )

    return SimpleNamespace(
        run=run,
        api=api,
        review=review,
        protection=protection,
        required=protection["required_status_checks"],
        settings=protection["required_pull_request_reviews"],
        checks=api[f"commits/{_HEAD}/check-runs?filter=all"]["check_runs"],
        rows=api["pulls/42/reviews"],
    )


def held(case, outcome="blocked"):
    with pytest.raises(Hold) as error:
        case.run()
    assert error.value.outcome == outcome
    assert error.value.reason


@pytest.mark.parametrize(
    "field,value",
    [
        ("allow_deletions", {"enabled": True}),
        ("allow_deletions", {}),
        ("allow_deletions", None),
        ("bypass_pull_request_allowances", None),
        ("bypass_pull_request_allowances", {"apps": []}),
    ],
)
def test_partial_controls(case, field, value):
    obj = case.settings if field.startswith("bypass") else case.protection
    if value is None:
        del obj[field]
    else:
        obj[field] = value
    held(case)


@pytest.mark.parametrize("permission", ["read", "none", "unrecognized", None])
def test_bot_and_read_only_member_are_not_a_human_grant(case, permission):
    case.settings["required_approving_review_count"] = 1
    case.review["reviewDecision"] = "APPROVED"
    case.rows.extend([_APPROVAL, {**_APPROVAL, "user": {"id": 56, "type": "Bot"}}])
    access = case.api["collaborators/alice/permission"]
    access["permission"] = permission
    held(case)
    access.update(permission="admin", user=dict(id=16, login="alice", type="User"))
    held(case)


def test_schema_one_preserves_secondary_actions_context(case):
    case.required["checks"][1]["app_id"] = case.checks[1]["app"]["id"] = 15368
    assert case.run() == {"run_id": 501, "attempt": 2, "job_id": 802}


def test_legacy_acceptance_still_rejects_separate_suites(case):
    case.checks.append(dict(case.checks[0], id=664, check_suite={"id": 312}))
    with pytest.raises(Hold, match="competing required checks"):
        case.run()


def test_same_sha_rerun_requires_proof_of_superseded_check(case):
    current = case.checks[0]
    old = dict(current, id=661, conclusion="failure")
    case.checks.insert(0, old)
    held(case)
    job = case.api["actions/runs/501/attempts/2/jobs"]["jobs"][0]
    previous = dict(
        job,
        id=801,
        run_attempt=1,
        conclusion="failure",
        check_run_url="https://api.github.com/repos/example/project/check-runs/661",
    )
    case.api["actions/runs/501/jobs?filter=all"] = {"jobs": [job, previous]}
    assert case.run() == {"run_id": 501, "attempt": 2, "job_id": 802}
    previous["run_attempt"] = 2
    held(case)


def test_zero_reviews_still_requires_proof(case):
    assert case.run() == {"run_id": 501, "attempt": 2, "job_id": 802}
    case.api["actions/runs/501"]["run_attempt"] = 3
    held(case, "stale")


@pytest.mark.parametrize(
    "field",
    ["enforce_admins", "allow_force_pushes", "required_conversation_resolution"],
)
def test_enforced_protection(case, field):
    case.protection[field]["enabled"] = not case.protection[field]["enabled"]
    held(case)


@pytest.mark.parametrize("rule", ["merge_queue", "deletion"])
def test_active_rules(case, rule):
    case.api["rules/branches/stable%2F1"].append({"type": rule})
    held(case)


@pytest.mark.parametrize(
    "change",
    ["strict", "unbound", "missing", "duplicate", "wrong_app", "missing_acceptance"],
)
def test_bindings(case, change):
    bindings = case.required["checks"]
    names = case.required["contexts"]
    if change == "strict":
        case.required["strict"] = False
    elif change == "unbound":
        bindings[1]["app_id"] = -1
    elif change == "missing":
        names.pop()
    elif change == "duplicate":
        names.append(names[0])
        bindings.append(bindings[0])
    elif change == "wrong_app":
        bindings[0]["app_id"] = case.checks[0]["app"]["id"] = 7
    else:
        names.pop(0)
        bindings.pop(0)
    held(case)


@pytest.mark.parametrize(
    ("change", "outcome"),
    [
        ({"status": "queued"}, "waiting"),
        ({"conclusion": "neutral"}, "failed"),
        ({"conclusion": "skipped"}, "failed"),
        ({"head_sha": "e" * 40}, "stale"),
        ({"app": {"id": 123}}, "blocked"),
        ({"app": None}, "blocked"),
    ],
)
def test_secondary_check(case, change, outcome):
    case.checks[1].update(change)
    held(case, outcome)


@pytest.mark.parametrize("name", ["application ci", "verify / FactoryLight acceptance"])
def test_legacy_status_collision(case, name):
    statuses = case.api[f"commits/{_HEAD}/statuses"]
    statuses.extend([{"context": "unrelated", "state": "success"}] * 100)
    assert case.run()["job_id"] == 802
    statuses.append({"context": name, "state": "success"})
    held(case)


@pytest.mark.parametrize("source", ["status", "check"])
def test_synthetic_merge_cannot_shadow_required_head_evidence(case, source):
    merge = "d" * 40
    if source == "status":
        case.api[f"commits/{merge}/statuses"].append(
            {"context": "Application CI", "state": "failure"}
        )
    else:
        rows = case.api[f"commits/{merge}/check-runs?filter=all"]
        rows.update(
            total_count=1,
            check_runs=[dict(case.checks[1], head_sha=merge, conclusion="failure")],
        )
    held(case)


def test_unknown_check_state_is_not_ordinary_pending_ci(case):
    case.checks[1]["status"] = "unexpected"
    held(case)


def test_duplicate_or_missing_secondary_check(case):
    secondary = case.checks.pop()
    held(case, "waiting")
    case.checks.extend([secondary, {**secondary, "id": 900}])
    held(case)


@pytest.mark.parametrize(
    "change",
    [
        {"required_approving_review_count": False},
        {"required_approving_review_count": -1},
        {"require_code_owner_reviews": True},
        {"require_last_push_approval": True},
        {"bypass_pull_request_allowances": {"teams": [{"id": 2}]}},
        {"required_approving_review_count": 1, "dismiss_stale_reviews": False},
    ],
)
def test_invalid_review_policy(case, change):
    case.settings.update(change)
    held(case)


def test_explicit_review_setting_required(case):
    case.protection["required_pull_request_reviews"] = None
    held(case)


def test_even_zero_reviews_respects_requested_changes(case):
    case.review["reviewDecision"] = "CHANGES_REQUESTED"
    held(case, "human_review")
    case.review["reviewDecision"] = None
    case.rows.append({**_APPROVAL, "state": "CHANGES_REQUESTED"})
    held(case, "human_review")
    case.rows.append(_APPROVAL)
    assert case.run()["attempt"] == 2


def test_review_revision_and_threads(case):
    case.review["reviewThreads"]["nodes"].append({"isResolved": False})
    held(case, "human_review")
    case.review["reviewThreads"]["pageInfo"]["hasNextPage"] = True
    held(case)
    case.review["baseRefOid"] = "f" * 40
    held(case, "stale")


def test_distinct_current_humans_and_aggregate_decision(case):
    case.settings["required_approving_review_count"] = 2
    case.rows.extend([_APPROVAL, deepcopy(_APPROVAL)])
    case.review["reviewDecision"] = "APPROVED"
    held(case, "waiting")
    case.rows.append({**_APPROVAL, "user": {"id": 15, "type": "User", "login": "bob"}})
    assert case.run()["run_id"] == 501
    case.review["reviewDecision"] = "REVIEW_REQUIRED"
    held(case, "waiting")
    case.review["reviewDecision"] = "APPROVED"
    case.rows.append({**_APPROVAL, "state": "DISMISSED"})
    held(case, "waiting")


@pytest.mark.parametrize(
    "change",
    [
        {"user": {"id": 13, "type": "User"}},
        {"user": {"id": 14, "type": "Bot"}},
        {"commit_id": "e" * 40},
        {"author_association": "NONE"},
    ],
)
def test_nonqualifying_approval(case, change):
    case.settings["required_approving_review_count"] = 1
    case.review["reviewDecision"] = "APPROVED"
    case.rows.append({**_APPROVAL, **change})
    held(case, "waiting")
