"""Verify one complete protection source with the built-in Actions token."""

from types import SimpleNamespace
from urllib.parse import quote

from .downstream import number, require, sha
from .downstream_checks import (
    RulesetProtection,
    _bindings,
    _review_count,
    digest,
    exact_rule,
)
from .downstream_policy import ACCEPTANCE_JOB, Hold, Policy

_QUERY = """query($owner:String!,$name:String!,$ref:String!,$branch:String!){
  repository(owner:$owner,name:$name){databaseId owner{__typename} mergeQueue(branch:$branch){id}
    ref(qualifiedName:$ref){name prefix target{oid} branchProtectionRule{
      id pattern isAdminEnforced allowsForcePushes allowsDeletions
      requiresConversationResolution requiresStatusChecks requiresStrictStatusChecks
      requiredStatusCheckContexts requiredStatusChecks{context app{databaseId}}
      requiresApprovingReviews requiredApprovingReviewCount dismissesStaleReviews
      requiresCodeOwnerReviews requireLastPushApproval
      bypassPullRequestAllowances(first:1){totalCount nodes{id} pageInfo{hasNextPage}}
      bypassForcePushAllowances(first:1){totalCount nodes{id} pageInfo{hasNextPage}}
    }}}}"""


_RULESET = """query($owner:String!,$name:String!,$ref:String!,$branch:String!,$id:ID!){
  repository(owner:$owner,name:$name){databaseId owner{__typename} mergeQueue(branch:$branch){id}
    ref(qualifiedName:$ref){name prefix target{oid}}}
  node(id:$id){... on RepositoryRuleset{id databaseId enforcement}}}"""


def _ruleset(api, active, base, variables):
    kinds = {"deletion", "non_fast_forward", "pull_request", "required_status_checks"}
    require(
        isinstance(active, list)
        and len(active) == len(kinds)
        and {row["type"] for row in active} == kinds,
        "Require one complete strict ruleset without queues",
        code="queue",
    )
    rid = number(active[0]["ruleset_id"])
    source = api.context.repo
    require(
        all(
            number(row["ruleset_id"]) == rid
            and row["ruleset_source_type"] == "Repository"
            and row["ruleset_source"] == source
            for row in active
        ),
        "Mixed ruleset sources",
    )
    detail = api.get(f"rulesets/{rid}")
    node_id = detail["node_id"]
    rules = detail["rules"]
    require(
        number(detail["id"]) == rid
        and isinstance(node_id, str)
        and node_id.strip()
        and detail["target"] == "branch"
        and detail["enforcement"] == "active"
        and detail["source_type"] == "Repository"
        and detail["source"] == source
        and detail["conditions"]
        == {"ref_name": {"include": [variables["ref"]], "exclude": []}}
        and isinstance(rules, list)
        and len(rules) == len(kinds)
        and {row["type"] for row in rules} == kinds,
        "Require an exact active repository ruleset",
    )
    expected = {row["type"]: row.get("parameters") for row in rules}
    require(
        digest(expected)
        == digest({row["type"]: row.get("parameters") for row in active}),
        "Effective rules differ from the repository ruleset",
    )
    data = _read(api, _RULESET, dict(variables, id=node_id), base)
    node = data["node"]
    require(
        node["id"] == node_id
        and number(node["databaseId"]) == rid
        and node["enforcement"] == "ACTIVE",
        "Ruleset identity changed",
    )
    pr = expected["pull_request"]
    fields = (
        "dismiss_stale_reviews_on_push",
        "require_code_owner_review",
        "require_last_push_approval",
    )
    require(
        set(pr)
        <= {
            *fields,
            "required_approving_review_count",
            "required_review_thread_resolution",
            "allowed_merge_methods",
            "required_reviewers",
            "require_extra_approval_for_unattributed_changes",
        }
        # GitHub applies conditional approvals through reviewDecision and the merge gate.
        and type(pr.get("require_extra_approval_for_unattributed_changes", False))
        is bool
        and pr.get("required_reviewers", []) == []
        and isinstance(pr.get("allowed_merge_methods", []), list)
        and "merge" in pr.get("allowed_merge_methods", ["merge"])
        and all(type(pr[key]) is bool for key in fields),
        "Unsupported or incomplete review settings",
    )
    reviews = dict(
        required_approving_review_count=pr["required_approving_review_count"],
        dismiss_stale_reviews=pr[fields[0]],
        require_code_owner_reviews=pr[fields[1]],
        require_last_push_approval=pr[fields[2]],
    )
    _review_count(reviews)
    status = expected["required_status_checks"]
    require(
        status["do_not_enforce_on_create"] is False, "Require checks on branch creation"
    )
    checks = [
        dict(context=c["context"], app_id=c["integration_id"])
        for c in status["required_status_checks"]
    ]
    return RulesetProtection(
        branch_rule_id=node_id,
        active_rules_digest=digest(active),
        # This constrains the v3 submission. It says nothing about other actors.
        required_operation=dict(merge_action="direct_merge", bypass_rules=False),
        allow_force_pushes=dict(enabled=False),
        allow_deletions=dict(enabled=False),
        required_conversation_resolution=dict(
            enabled=pr["required_review_thread_resolution"]
        ),
        required_pull_request_reviews=reviews,
        required_status_checks=dict(
            strict=status["strict_required_status_checks_policy"],
            contexts=[c["context"] for c in checks],
            checks=checks,
        ),
    )


def _read(api, query, variables, base):
    response = api.request("graphql", dict(query=query, variables=variables))
    require(
        "errors" not in response,
        "Cannot verify classic or ruleset protection: strict checks, reviews and bypass allowances",
    )
    data = response["data"]
    repo = data["repository"]
    require(
        number(repo["databaseId"]) == number(api.context.repository_id)
        and repo["owner"]["__typename"] == "User",
        "Require the same personal repository for branch rule evidence",
    )
    require(repo["mergeQueue"] is None, "Merge queues are unsupported", code="queue")
    ref = repo["ref"]
    require(
        ref["prefix"] == "refs/heads/" and ref["name"] == base["ref"],
        "Expected the protected branch ref",
    )
    require(
        ref["target"]["oid"] == base["sha"],
        "Refresh protection evidence for the current base",
        "stale",
    )
    return data


def protection(api, branch: str, base_sha: str) -> dict:
    """Bind the effective rule to the personal repository, exact branch and tip."""
    try:
        Policy.branch(branch)
        base = dict(ref=branch, sha=sha(base_sha))
        owner, name = api.context.repo.split("/")
        variables = dict(
            owner=owner, name=name, ref="refs/heads/" + branch, branch=branch
        )
        active = api.pages(f"rules/branches/{quote(branch, safe='')}")
        if active != []:
            result = _ruleset(api, active, base, variables)
            _bindings(
                result,
                SimpleNamespace(
                    version=3, check_name=ACCEPTANCE_JOB, actions_app_id=15368
                ),
            )
            return result
        ref = _read(api, _QUERY, variables, base)["repository"]["ref"]
        rule = ref["branchProtectionRule"]
        reviews = dict(
            required_approving_review_count=rule["requiredApprovingReviewCount"],
            dismiss_stale_reviews=rule["dismissesStaleReviews"],
            require_code_owner_reviews=rule["requiresCodeOwnerReviews"],
            require_last_push_approval=rule["requireLastPushApproval"],
        )
        rule_id = exact_rule(ref, base, reviews)
        _review_count(reviews)
        # exact_rule proved both bypass connections complete and empty.
        reviews["bypass_pull_request_allowances"] = dict(users=[], teams=[], apps=[])
        checks = rule["requiredStatusChecks"]
        require(
            rule["requiresStatusChecks"] is True and isinstance(checks, list),
            "Require explicit status checks",
        )
        result = dict(
            branch_rule_id=rule_id,
            enforce_admins=dict(enabled=rule["isAdminEnforced"]),
            allow_force_pushes=dict(enabled=rule["allowsForcePushes"]),
            allow_deletions=dict(enabled=rule["allowsDeletions"]),
            required_conversation_resolution=dict(
                enabled=rule["requiresConversationResolution"]
            ),
            required_pull_request_reviews=reviews,
            required_status_checks=dict(
                strict=rule["requiresStrictStatusChecks"],
                contexts=rule["requiredStatusCheckContexts"],
                checks=[
                    dict(context=item["context"], app_id=item["app"]["databaseId"])
                    for item in checks
                ],
            ),
        )
        _bindings(
            result, SimpleNamespace(check_name=ACCEPTANCE_JOB, actions_app_id=15368)
        )
        return result
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise Hold("blocked", "Incomplete branch protection evidence") from exc
