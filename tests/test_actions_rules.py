"""Effective branch protection for the built-in Actions token."""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from software_factory.actions_rules import protection
from software_factory.downstream_checks import branch_controls, digest
from software_factory.downstream_policy import ACCEPTANCE_JOB, Hold

BRANCH = "stable/1"
SHA = "a" * 40


@pytest.fixture
def case():
    def empty():
        return dict(totalCount=0, nodes=[], pageInfo=dict(hasNextPage=False))

    rule = dict(
        id="rule-1",
        pattern=BRANCH,
        isAdminEnforced=True,
        allowsForcePushes=False,
        allowsDeletions=False,
        requiresConversationResolution=True,
        requiresStatusChecks=True,
        requiresStrictStatusChecks=True,
        requiredStatusCheckContexts=[ACCEPTANCE_JOB, "CI"],
        requiredStatusChecks=[
            dict(context=ACCEPTANCE_JOB, app=dict(databaseId=15368)),
            dict(context="CI", app=dict(databaseId=17)),
        ],
        requiresApprovingReviews=True,
        requiredApprovingReviewCount=0,
        dismissesStaleReviews=False,
        requiresCodeOwnerReviews=False,
        requireLastPushApproval=False,
        bypassPullRequestAllowances=empty(),
        bypassForcePushAllowances=empty(),
    )
    ref = dict(
        name=BRANCH,
        prefix="refs/heads/",
        target=dict(oid=SHA),
        branchProtectionRule=rule,
    )
    repo = dict(databaseId=1, owner={"__typename": "User"}, ref=ref, mergeQueue=None)
    response = dict(data=dict(repository=repo))
    api = Mock(context=SimpleNamespace(repo="user/repo", repository_id=1))
    api.request.return_value = response
    api.pages.return_value = []
    return SimpleNamespace(api=api, response=response, repo=repo, ref=ref, rule=rule)


@pytest.mark.parametrize("count", [0, 2])
def test_protection(case, count):
    case.rule.update(
        requiredApprovingReviewCount=count,
        dismissesStaleReviews=bool(count),
        requiresCodeOwnerReviews=bool(count),
        requireLastPushApproval=bool(count),
    )
    result = protection(case.api, BRANCH, SHA)
    case.api.pages.assert_called_once_with("rules/branches/stable%2F1")
    case.api.get.assert_not_called()
    route, payload = case.api.request.call_args.args
    assert route == "graphql"
    assert payload["variables"] == dict(
        owner="user", name="repo", ref="refs/heads/" + BRANCH, branch=BRANCH
    )
    assert all(field in payload["query"] for field in case.rule)
    assert "requiredStatusChecks{context app{databaseId}}" in payload["query"]
    policy = SimpleNamespace(
        base=BRANCH, check_name=ACCEPTANCE_JOB, actions_app_id=15368
    )
    base = dict(ref=BRANCH, sha=SHA)
    assert branch_controls(lambda path: result, case.api.pages, policy, base, None) == (
        result,
        {ACCEPTANCE_JOB: 15368, "CI": 17},
        count,
        None,
    )
    assert result["branch_rule_id"] == "rule-1"
    reviews = result["required_pull_request_reviews"]
    assert reviews["require_last_push_approval"] is bool(count)
    assert reviews["require_code_owner_reviews"] is bool(count)
    case.rule["id"] = "rule-2"
    assert digest(protection(case.api, BRANCH, SHA)) != digest(result)


@pytest.fixture
def ruleset(case):
    case.ref.pop("branchProtectionRule")
    case.node = dict(
        id="RS_12",
        databaseId=12,
        enforcement="ACTIVE",
    )
    case.response["data"]["node"] = case.node
    case.detail = dict(
        id=12,
        node_id="RS_12",
        target="branch",
        source="user/repo",
        source_type="Repository",
        enforcement="active",
        conditions=dict(ref_name=dict(include=["refs/heads/stable/1"], exclude=[])),
        rules=[
            dict(type="deletion"),
            dict(type="non_fast_forward"),
            dict(
                type="pull_request",
                parameters=dict(
                    required_approving_review_count=0,
                    dismiss_stale_reviews_on_push=False,
                    require_code_owner_review=False,
                    require_last_push_approval=False,
                    required_review_thread_resolution=True,
                ),
            ),
            dict(
                type="required_status_checks",
                parameters=dict(
                    strict_required_status_checks_policy=True,
                    do_not_enforce_on_create=False,
                    required_status_checks=[
                        dict(context=ACCEPTANCE_JOB, integration_id=15368),
                        dict(context="CI", integration_id=17),
                    ],
                ),
            ),
        ],
    )
    case.active = deepcopy(case.detail["rules"])
    for row in case.active:
        row.update(
            ruleset_id=12,
            ruleset_source_type="Repository",
            ruleset_source="user/repo",
        )
    case.api.pages.return_value = case.active
    case.api.get.return_value = case.detail
    return case


@pytest.mark.parametrize("extra", [True, False, None, 1])
def test_ruleset_extra_review_setting(ruleset, extra):
    for rows in (ruleset.active, ruleset.detail["rules"]):
        rows[2]["parameters"].update(
            require_extra_approval_for_unattributed_changes=extra,
            allowed_merge_methods=["merge", "squash", "rebase"],
            required_reviewers=[],
        )
    if type(extra) is not bool:
        with pytest.raises(Hold):
            protection(ruleset.api, BRANCH, SHA)
        return
    result = protection(ruleset.api, BRANCH, SHA)
    assert (
        result["required_pull_request_reviews"]["required_approving_review_count"] == 0
    )
    ruleset.active[2]["parameters"][
        "require_extra_approval_for_unattributed_changes"
    ] = not extra
    with pytest.raises(Hold):
        protection(ruleset.api, BRANCH, SHA)


def test_exact_repository_ruleset(ruleset):
    api = ruleset.api
    result = protection(api, BRANCH, SHA)
    api.pages.assert_called_once_with("rules/branches/stable%2F1")
    api.get.assert_called_once_with("rulesets/12")
    route, payload = api.request.call_args.args
    assert route == "graphql"
    assert "RS_12" in payload["variables"].values()
    assert "refs/heads/stable/1" in payload["variables"].values()
    assert "enforcement" in payload["query"]
    assert "bypassActors" not in payload["query"]
    assert "mergeQueue(branch:$branch)" in payload["query"]
    assert payload["variables"]["branch"] == BRANCH
    checks = result["required_status_checks"]
    assert checks["strict"] is True
    assert {c["context"]: c["app_id"] for c in checks["checks"]} == {
        ACCEPTANCE_JOB: 15368,
        "CI": 17,
    }
    assert result["allow_force_pushes"]["enabled"] is False
    assert result["allow_deletions"]["enabled"] is False
    assert result["required_conversation_resolution"]["enabled"] is True
    reviews = result["required_pull_request_reviews"]
    assert reviews["required_approving_review_count"] == 0
    assert "bypass_pull_request_allowances" not in reviews
    assert "enforce_admins" not in result
    assert result["required_operation"] == dict(
        merge_action="direct_merge", bypass_rules=False
    )


def test_actor_privileges_do_not_authorize_bypass(ruleset):
    ruleset.detail.update(
        bypass_actors=[
            dict(actor_id=1, actor_type="RepositoryRole", bypass_mode="always")
        ],
        current_user_can_bypass="always",
    )
    result = protection(ruleset.api, BRANCH, SHA)
    assert result["required_operation"]["bypass_rules"] is False
    assert "enforce_admins" not in result
    assert (
        "bypass_pull_request_allowances" not in result["required_pull_request_reviews"]
    )


@pytest.mark.parametrize(
    "change",
    [
        lambda c: c.active.pop(),
        lambda c: c.active.append(c.active[0].copy()),
        lambda c: c.active[0].update(ruleset_id=13),
        lambda c: c.active[0].update(ruleset_source="user/other"),
        lambda c: c.active[0].update(ruleset_source_type="Organization"),
        lambda c: c.active[0].pop("ruleset_id"),
        lambda c: c.detail.update(id=13),
        lambda c: c.detail.update(node_id="RS_13"),
        lambda c: c.detail.update(source="user/other"),
        lambda c: c.detail.update(source_type="Organization"),
        lambda c: c.detail.update(target="tag"),
        lambda c: c.detail.update(enforcement="evaluate"),
        lambda c: c.repo.pop("mergeQueue"),
        lambda c: c.repo.update(mergeQueue=dict(id="queue")),
        lambda c: c.detail["conditions"]["ref_name"].update(include=["refs/heads/*"]),
        lambda c: c.detail["conditions"]["ref_name"]["include"].append(
            "refs/heads/dev"
        ),
        lambda c: c.detail["conditions"]["ref_name"]["exclude"].append(
            "refs/heads/dev"
        ),
        lambda c: c.detail["rules"].pop(),
        lambda c: c.detail["rules"][3]["parameters"]["required_status_checks"][
            1
        ].update(integration_id=18),
        lambda c: c.response.update(errors=[{"type": "FORBIDDEN"}]),
        lambda c: c.repo.update(databaseId=2),
        lambda c: c.repo.update(owner={"__typename": "Organization"}),
        lambda c: c.ref.update(name="other"),
        lambda c: c.ref.update(prefix="refs/tags/"),
        lambda c: c.node.update(id="RS_13"),
        lambda c: c.node.update(databaseId=13),
        lambda c: c.node.update(enforcement="DISABLED"),
    ],
)
def test_untrusted_ruleset_evidence(ruleset, change):
    change(ruleset)
    with pytest.raises(Hold) as exc:
        protection(ruleset.api, BRANCH, SHA)
    assert exc.value.outcome == "blocked"


@pytest.mark.parametrize(
    "change",
    [
        lambda rows: rows.pop(0),
        lambda rows: rows.append(rows[0].copy()),
        lambda rows: rows.append(dict(rows[0], type="merge_queue")),
        lambda rows: rows[2]["parameters"].update(unknown=True),
        lambda rows: rows[3]["parameters"].pop("do_not_enforce_on_create"),
        lambda rows: rows[3]["parameters"].update(do_not_enforce_on_create=True),
        lambda rows: rows[2]["parameters"].update(
            required_approving_review_count=False
        ),
        lambda rows: rows[2]["parameters"].update(required_review_thread_resolution=1),
        lambda rows: rows[3]["parameters"].update(
            strict_required_status_checks_policy=False
        ),
        lambda rows: rows[3]["parameters"]["required_status_checks"][0].update(
            integration_id=99
        ),
    ],
)
def test_matching_rules_still_require_safe_controls(ruleset, change):
    change(ruleset.active)
    change(ruleset.detail["rules"])
    with pytest.raises(Hold):
        protection(ruleset.api, BRANCH, SHA)


def test_ruleset_recheck_and_remote_marker_rejection(ruleset):
    result = protection(ruleset.api, BRANCH, SHA)
    policy = SimpleNamespace(
        version=3, base=BRANCH, check_name=ACCEPTANCE_JOB, actions_app_id=15368
    )

    def check(value):
        return branch_controls(
            lambda path: value,
            ruleset.api.pages,
            policy,
            dict(ref=BRANCH, sha=SHA),
            None,
        )

    assert check(result)[2] == 0
    policy.version = 1
    with pytest.raises(Hold, match="v3"):
        check(result)
    policy.version = 3
    changed = deepcopy(result)
    changed["required_operation"]["merge_action"] = "default"
    with pytest.raises(Hold, match="v3"):
        check(changed)
    for bypass in (True, 0, None):
        changed = deepcopy(result)
        changed["required_operation"]["bypass_rules"] = bypass
        with pytest.raises(Hold, match="without rule bypass"):
            check(changed)
    with pytest.raises(Hold, match="manual review"):
        check(dict(result))
    ruleset.active.clear()
    with pytest.raises(Hold, match="changed"):
        check(result)


def test_stale_ruleset_ref(ruleset):
    with pytest.raises(Hold) as exc:
        protection(ruleset.api, BRANCH, "b" * 40)
    assert exc.value.outcome == "stale"


def test_active_strict_checks_alone_are_incomplete(case):
    case.api.pages.return_value = [
        dict(
            type="required_status_checks",
            ruleset_id=12,
            parameters=dict(
                strict_required_status_checks_policy=True,
                required_status_checks=[
                    dict(context=ACCEPTANCE_JOB, integration_id=15368)
                ],
            ),
        )
    ]
    with pytest.raises(Hold, match="complete strict ruleset"):
        protection(case.api, BRANCH, SHA)
    case.api.request.assert_not_called()


def test_classic_graphql_denial_is_not_an_empty_rule(case):
    case.response.update(errors=[{"type": "FORBIDDEN"}])
    with pytest.raises(Hold, match="classic.*strict.*bypass"):
        protection(case.api, BRANCH, SHA)


def test_every_rule_field_required(case):
    for field in list(case.rule):
        value = case.rule.pop(field)
        with pytest.raises(Hold):
            protection(case.api, BRANCH, SHA)
        case.rule[field] = value


@pytest.mark.parametrize(
    "field", ["bypassPullRequestAllowances", "bypassForcePushAllowances"]
)
@pytest.mark.parametrize(
    "change",
    [
        dict(totalCount=1),
        dict(totalCount=False),
        dict(nodes=[None]),
        dict(pageInfo={}),
        dict(pageInfo=dict(hasNextPage=True)),
    ],
)
def test_incomplete_or_nonempty_bypass(case, field, change):
    case.rule[field].update(change)
    with pytest.raises(Hold):
        protection(case.api, BRANCH, SHA)


@pytest.mark.parametrize(
    "change",
    [
        lambda c: setattr(c.api.pages, "return_value", [{"type": "merge_queue"}]),
        lambda c: c.response.update(errors=[{}]),
        lambda c: c.repo.pop("mergeQueue"),
        lambda c: c.repo.update(mergeQueue=dict(id="queue")),
        lambda c: c.repo.update(databaseId=True),
        lambda c: c.repo.update(databaseId=2),
        lambda c: c.repo.update(owner={"__typename": "Organization"}),
        lambda c: c.ref.update(prefix="refs/tags/"),
        lambda c: c.ref.update(name="other"),
        lambda c: c.ref.update(branchProtectionRule=None),
        lambda c: c.rule.update(pattern="stable/*"),
        lambda c: c.rule.update(id=""),
        lambda c: c.rule.update(isAdminEnforced=False),
        lambda c: c.rule.update(allowsForcePushes=True),
        lambda c: c.rule.update(allowsDeletions=True),
        lambda c: c.rule.update(requiresConversationResolution=1),
        lambda c: c.rule.update(requiresStatusChecks=False),
        lambda c: c.rule.update(requiresStrictStatusChecks=False),
        lambda c: c.rule.update(requiresApprovingReviews=False),
        lambda c: c.rule.update(requiredApprovingReviewCount=True),
        lambda c: c.rule.update(requiredApprovingReviewCount=1),
        lambda c: c.rule.update(requireLastPushApproval=True),
        lambda c: c.rule.update(requiredStatusCheckContexts=[ACCEPTANCE_JOB]),
        lambda c: c.rule["requiredStatusChecks"][0].update(app=None),
        lambda c: c.rule["requiredStatusChecks"][0].update(app=dict(databaseId=99)),
        lambda c: c.rule["requiredStatusChecks"][1].update(app=dict(databaseId=True)),
        lambda c: c.rule["requiredStatusChecks"][1].update(
            context=ACCEPTANCE_JOB.lower()
        ),
    ],
)
def test_untrusted_evidence(case, change):
    change(case)
    with pytest.raises(Hold) as exc:
        protection(case.api, BRANCH, SHA)
    assert exc.value.outcome == "blocked"


def test_stale_ref(case):
    with pytest.raises(Hold) as exc:
        protection(case.api, BRANCH, "b" * 40)
    assert exc.value.outcome == "stale"
