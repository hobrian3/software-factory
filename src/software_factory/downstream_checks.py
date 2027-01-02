"""Read-only branch protection, required CI and human review gates."""

import hashlib
import json
import re
from urllib.parse import quote

from .downstream_policy import Hold, Policy
from .downstream_proof import (
    _job_id,
    _listed_run,
    _number,
    _success,
    _verify_listing,
    _verify_pull_request,
    current_check,
    current_checks,
    verify_proof,
)
from .issue_refresh import approved_users


def _positive(value):
    return type(value) is int and value > 0


def _bindings(protection, policy):
    required = protection["required_status_checks"]
    contexts = required["contexts"]
    checks = required["checks"]
    if isinstance(protection, RulesetProtection):
        operation = protection["required_operation"]
        if (
            policy.version != 3
            or operation["merge_action"] != "direct_merge"
            or operation["bypass_rules"] is not False
        ):
            raise Hold("blocked", "Require v3 direct merge without rule bypass")
    elif protection["enforce_admins"]["enabled"] is not True:
        raise Hold("blocked", "Require enforced admins")
    if (
        protection["allow_force_pushes"]["enabled"] is not False
        or protection["allow_deletions"]["enabled"] is not False
        or protection["required_conversation_resolution"]["enabled"] is not True
        or required["strict"] is not True
        or not isinstance(contexts, list)
        or not isinstance(checks, list)
    ):
        raise Hold(
            "blocked",
            "Require strict checks, resolved conversations and no force pushes or deletion",
        )
    bindings = {}
    for check in checks:
        name, app = check["context"], check["app_id"]
        if not isinstance(name, str) or not name.strip() or not _positive(app):
            raise Hold("blocked", "Bind every required check to a specific GitHub App")
        bindings[name] = app
    if (
        len({name.casefold() for name in bindings}) != len(checks)
        or len(contexts) != len(checks)
        or set(contexts) != set(bindings)
        or bindings.get(policy.check_name) != policy.actions_app_id
    ):
        raise Hold(
            "blocked",
            "Require unique app-bound checks including FactoryLight acceptance",
        )
    return bindings


def branch_rule_request(target, branch):
    owner, name = target.split("/")
    return dict(
        query="""query($owner:String!,$name:String!,$ref:String!){
                  repository(owner:$owner,name:$name){databaseId owner{__typename}
                    ref(qualifiedName:$ref){name prefix target{oid} branchProtectionRule{
                      id pattern isAdminEnforced requiresApprovingReviews
                      requiredApprovingReviewCount dismissesStaleReviews requiresCodeOwnerReviews
                      requireLastPushApproval allowsForcePushes allowsDeletions
                      bypassPullRequestAllowances(first:1){totalCount nodes{id} pageInfo{hasNextPage}}
                      bypassForcePushAllowances(first:1){totalCount nodes{id} pageInfo{hasNextPage}}
                    }}}}""",
        variables=dict(owner=owner, name=name, ref="refs/heads/" + branch),
    )


def exact_rule(ref, base, settings):
    """Only a missing REST bypass field can use the effective rule on this exact ref."""
    if ref["prefix"] != "refs/heads/" or ref["name"] != base["ref"]:
        raise Hold("blocked", "Expected the protected branch ref")
    if ref["target"]["oid"] != base["sha"]:
        raise Hold("stale", "Refresh protection evidence for the current base")
    rule = ref["branchProtectionRule"]
    if (
        not isinstance(rule["id"], str)
        or not rule["id"].strip()
        or rule["pattern"] != base["ref"]
        or rule["isAdminEnforced"] is not True
        or rule["requiresApprovingReviews"] is not True
        or rule["allowsForcePushes"] is not False
        or rule["allowsDeletions"] is not False
        or type(rule["requiredApprovingReviewCount"]) is not int
        or rule["requiredApprovingReviewCount"]
        != settings["required_approving_review_count"]
        or type(rule["dismissesStaleReviews"]) is not bool
        or rule["dismissesStaleReviews"] is not settings["dismiss_stale_reviews"]
        or type(rule["requiresCodeOwnerReviews"]) is not bool
        or rule["requiresCodeOwnerReviews"]
        is not settings["require_code_owner_reviews"]
        or type(rule["requireLastPushApproval"]) is not bool
        or rule["requireLastPushApproval"] is not settings["require_last_push_approval"]
    ):
        raise Hold("blocked", "Require a matching exact branch protection rule")
    for key in ("bypassPullRequestAllowances", "bypassForcePushAllowances"):
        empty_bypass(rule[key])
    return rule["id"]


def empty_bypass(entries):
    if (
        type(entries["totalCount"]) is not int
        or entries["totalCount"] != 0
        or entries["nodes"] != []
        or entries["pageInfo"]["hasNextPage"] is not False
    ):
        raise Hold("blocked", "Require complete empty branch bypass lists")


def _review_count(settings):
    count = settings["required_approving_review_count"]
    if (
        type(count) is not int
        or not 0 <= count <= 6
        or (count and settings["dismiss_stale_reviews"] is not True)
        or (
            not count
            and (
                settings["require_code_owner_reviews"] is not False
                or settings["require_last_push_approval"] is not False
            )
        )
    ):
        raise Hold(
            "blocked",
            "Require explicit compatible review rules and dismiss stale approvals",
        )
    return count


def _reviews(pr, result, rows, count, get):
    head = pr["head"]["sha"]
    if result["headRefOid"] != head or result["baseRefOid"] != pr["base"]["sha"]:
        raise Hold("stale", "Refresh review evidence for the current base and head")
    threads = result["reviewThreads"]
    if threads["pageInfo"]["hasNextPage"] is not False or not isinstance(
        threads["nodes"], list
    ):
        raise Hold("blocked", "Review thread evidence is incomplete")
    if any(thread["isResolved"] is not True for thread in threads["nodes"]):
        raise Hold(
            "human_review", "Resolve outstanding review conversations", "reviewer"
        )
    if not isinstance(rows, list) or not _positive(pr["user"]["id"]):
        raise Hold("blocked", "Missing review history or pull request author")
    requested = set()
    for row in rows:
        user = row["user"]["id"]
        if not _positive(user):
            raise Hold("blocked", "Missing reviewer identity")
        state = row["state"]
        if state == "CHANGES_REQUESTED":
            requested.add(user)
        elif state == "APPROVED":
            requested.discard(user)
        elif state not in ("COMMENTED", "DISMISSED", "PENDING"):
            raise Hold("blocked", "Unknown pull request review state")
    decision = result["reviewDecision"]
    if requested or decision == "CHANGES_REQUESTED":
        raise Hold("human_review", "Resolve requested changes before merge", "author")
    if decision is None and count == 0:
        return
    users = approved_users(rows, {"head": head}, pr)
    if decision != "APPROVED" or len(users) < max(1, count):
        raise Hold(
            "waiting", "Wait for fresh human approvals on the current head", "reviewer"
        )
    # GitHub's aggregate decision may include bots. Association is not permission.
    for row in reversed(rows):
        user = row["user"]
        if user["id"] not in users:
            continue
        login = user["login"]
        if not re.fullmatch("[A-Za-z0-9_-]{1,100}", login):
            raise Hold("blocked", "Unknown human reviewer")
        access = get(f"collaborators/{login}/permission")
        person = access["user"]
        if (
            person["id"] != user["id"]
            or person["login"] != login
            or person["type"] != "User"
            or access["permission"] not in ("admin", "write")
        ):
            raise Hold(
                "blocked", "Confirm human reviewer identity and write permission"
            )
        users.remove(user["id"])
        count -= 1
        if count <= 0:
            return
    raise Hold("blocked", "Missing human review permission evidence")


def _required_checks(pages, pr, policy, bindings, evidence, history):
    head, merge = pr["head"]["sha"], pr["merge_commit_sha"]
    names = {name.casefold() for name in bindings}
    # This proof format binds check runs to H and the final marker to B/H/M.
    # A same-name result on M can change what GitHub enforces.
    for revision in (head, merge):
        for status in pages(f"commits/{revision}/statuses"):
            if status["context"].casefold() in names:
                raise Hold(
                    "blocked", "A commit status conflicts with a required check name"
                )
    for check in pages(f"commits/{merge}/check-runs?filter=all", "check_runs"):
        if check["name"].casefold() in names:
            raise Hold("blocked", "Resolve competing required checks on the test merge")
    candidates = {}
    ids = set()
    for check in pages(f"commits/{head}/check-runs?filter=all", "check_runs"):
        name = check["name"]
        if name.casefold() not in names:
            continue
        if name not in bindings:
            raise Hold("blocked", "Resolve duplicate or ambiguous required checks")
        if check["head_sha"] != head:
            raise Hold("stale", "Refresh required checks for the current head")
        app = check["app"]["id"]
        if not _positive(app) or app != bindings[name]:
            raise Hold("blocked", "Unexpected GitHub App for a required check")
        if policy.version == 3:
            check_id = _number(check["id"], "check ID")
            if check_id in ids:
                raise Hold("blocked", "Resolve duplicate required check IDs")
            ids.add(check_id)
        candidates.setdefault(name, []).append(check)
    selected = {}
    for name, checks in candidates.items():
        if len(checks) == 1:
            selected[name] = checks
        elif (
            policy.version == 3
            and (name == policy.check_name or name in policy.native_checks)
            and bindings[name] == policy.actions_app_id
        ):
            selected[name] = current_checks(pages, pr, checks, history)
        elif name == policy.check_name:
            selected[name] = [current_check(pages, pr, checks)]
        else:
            raise Hold("blocked", "Resolve duplicate required checks")
    current = [check for group in selected.values() for check in group]
    for check in current:
        if check["status"] not in {
            "queued",
            "in_progress",
            "waiting",
            "requested",
            "pending",
            "completed",
        }:
            raise Hold("blocked", "Inspect unrecognized required check state")
        if check["status"] == "completed" and check["conclusion"] != "success":
            if evidence is not None:
                evidence["failed_check"] = re.sub(
                    r"[^A-Za-z0-9 ./_:-]", "_", check["name"][:150]
                )
            raise Hold("failed", "Inspect failed or inconclusive required checks")
    if len(selected) != len(bindings) or any(
        check["status"] != "completed" for check in current
    ):
        raise Hold("waiting", "Wait for all required checks on the current head")
    return selected


def _native_run(get, pages, pr, check, path, workflow_id, history):
    """Bind one required Actions context to its approved PR workflow and current job."""
    suite = _number(check["check_suite"]["id"], "native check suite")
    listed = _listed_run(pages, suite, history)
    if _number(listed["check_suite_id"], "native suite") != suite:
        raise Hold("blocked", "Require one native run per check suite", "native_ci")
    _success(listed, "native workflow run")
    run_id = _number(listed["id"], "native run ID")
    attempt = _number(listed["run_attempt"], "native run attempt")
    route = f"actions/runs/{run_id}"
    jobs = pages(f"{route}/attempts/{attempt}/jobs", "jobs")
    repo = pr["base"]["repo"]["full_name"]
    url = f"https://api.github.com/repos/{repo}/check-runs/{check['id']}"
    matches = [
        j for j in jobs if j["name"] == check["name"] or j["check_run_url"] == url
    ]
    if len(matches) != 1:
        raise Hold("blocked", "Require one matching native job", "native_ci")
    job = matches[0]
    if (
        job["name"] != check["name"]
        or job["check_run_url"] != url
        or _number(job["run_id"], "native job run ID") != run_id
        or _number(job["run_attempt"], "native job attempt") != attempt
        or job["head_sha"] != pr["head"]["sha"]
    ):
        raise Hold("blocked", "Check native job identity", "native_ci")
    _success(job, "native job")
    # Read the current run last so a rerun cannot reuse an older successful job.
    run = get(route)
    if (
        _number(run["id"], "native run ID") != run_id
        or _number(run["run_attempt"], "native run attempt") != attempt
        or _number(run["check_suite_id"], "native suite") != suite
        or _number(run["workflow_id"], "native workflow ID") != workflow_id
        or run["path"] != path
        or run["event"] != "pull_request"
    ):
        raise Hold("blocked", "Check current native workflow and attempt", "native_ci")
    _success(run, "native workflow run")
    _verify_pull_request(run, pr)
    _verify_listing(listed, run, pr)
    return dict(
        workflow_id=workflow_id,
        suite_id=suite,
        run_id=run_id,
        attempt=attempt,
        job_id=_job_id(job, history),
    )


def _record_runs(evidence, name, checks, runs, identities):
    for check, run in zip(checks, runs, strict=True):
        suite = check["check_suite"]["id"]
        identity = (suite, run["run_id"], run["attempt"], run.get("workflow_id"))
        # Different contexts may share one workflow run, but never a job.
        for key in (("suite", suite), ("run", run["run_id"])):
            if identities.setdefault(key, identity) != identity:
                raise Hold("blocked", "Resolve conflicting workflow identities")
        job = ("job", run["job_id"])
        if job in identities:
            raise Hold("blocked", "Resolve duplicate required job IDs")
        identities[job] = identity
    if len(runs) == 1:
        return
    evidence.setdefault("repeated_runs", {})[name] = [
        dict(run, check_id=check["id"], suite_id=check["check_suite"]["id"])
        for check, run in zip(checks, runs, strict=True)
    ]


class RulesetProtection(dict):
    """Locally verified protection, never a marker accepted from a REST payload."""


def branch_controls(get, pages, policy, base, branch_rule):
    branch = quote(policy.base, safe="")
    protection = get(f"branches/{branch}/protection")
    active = pages(f"rules/branches/{branch}")
    if isinstance(protection, RulesetProtection):
        if digest(active) != protection["active_rules_digest"]:
            raise Hold("stale", "Effective rules changed during assessment")
    elif active != []:
        raise Hold(
            "blocked", "Rulesets and merge queues require manual review", "queue"
        )
    bindings = _bindings(protection, policy)
    settings = protection["required_pull_request_reviews"]
    count = _review_count(settings)
    if isinstance(protection, RulesetProtection):
        # The ruleset ID is already in protection. No classic allowances were read.
        return protection, bindings, count, None
    rule_id = None
    if "bypass_pull_request_allowances" not in settings:
        if branch_rule is None:
            raise Hold("blocked", "Missing branch bypass evidence")
        rule_id = exact_rule(branch_rule(policy.base), base, settings)
    elif settings["bypass_pull_request_allowances"] != {
        "users": [],
        "teams": [],
        "apps": [],
    }:
        raise Hold("blocked", "Require explicit empty PR bypass lists")
    return protection, bindings, count, rule_id


def digest(value):
    normalized = json.dumps(
        value, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(normalized.encode()).hexdigest()


def protected_checks(
    get, pages, review, policy: Policy, pr: dict, *, branch_rule=None, evidence=None
) -> dict[str, int | str | dict[str, int]]:
    """Require protected CI and fresh review evidence before accepting the job proof."""
    try:
        head, number = pr["head"]["sha"], pr["number"]
        if not _positive(number) or not re.fullmatch("[0-9a-f]{40}", head):
            raise Hold("blocked", "Invalid pull request identity")
        if pr["base"]["ref"] != policy.base:
            raise Hold("stale", "Refresh the pull request against the protected branch")
        try:
            protection, bindings, count, rule_id = branch_controls(
                get, pages, policy, pr["base"], branch_rule
            )
        except (KeyError, TypeError, AttributeError, IndexError) as exc:
            if evidence is not None:
                raise Hold(
                    "blocked", "Missing protection evidence", "protection_drift"
                ) from exc
            raise
        except Hold as exc:
            if evidence is not None:
                raise Hold(exc.outcome, exc.reason, "protection_drift") from exc
            raise
        if evidence is not None and evidence["protection"] != digest(
            [protection, rule_id]
        ):
            raise Hold(
                "stale",
                "Branch protection changed during assessment",
                "protection_drift",
            )
        settings = protection["required_pull_request_reviews"]
        decision = review(number)
        rows = pages(f"pulls/{number}/reviews")
        _reviews(pr, decision, rows, count, get)
        history = {}
        identities = {}
        groups = _required_checks(pages, pr, policy, bindings, evidence, history)
        # Keep the original scalar report fields stable, independent of API order.
        checks = {name: group[0] for name, group in groups.items()}
        if evidence is not None:
            # Bind both protection evidence paths, including secondary CI and reviews.
            evidence.update(
                required_checks=bindings,
                required_approving_review_count=count,
                reviews=digest([decision, rows]),
                check_ids={name: check["id"] for name, check in checks.items()},
                suite_id=checks[policy.check_name]["check_suite"]["id"],
            )
            if not all(_positive(value) for value in evidence["check_ids"].values()):
                raise Hold("blocked", "Missing required check identity")
        if policy.version == 3:
            if evidence is None:
                raise Hold(
                    "blocked", "Missing Actions workflow identities", "native_ci"
                )
            evidence["native_runs"] = {}
            for name, app in bindings.items():
                if name == policy.check_name or app != policy.actions_app_id:
                    continue
                path = policy.native_checks[name]
                runs = [
                    _native_run(
                        get,
                        pages,
                        pr,
                        check,
                        path,
                        evidence["native_workflow_ids"][path],
                        history.get(check["id"]),
                    )
                    for check in groups[name]
                ]
                evidence["native_runs"][name] = runs[0]
                _record_runs(evidence, name, groups[name], runs, identities)
        acceptance = groups[policy.check_name]
        proofs = [
            verify_proof(
                get,
                pages,
                policy,
                pr,
                check,
                pr["merge_commit_sha"],
                history=history.get(check["id"]),
            )
            for check in acceptance
        ]
        if policy.version == 3:
            _record_runs(evidence, policy.check_name, acceptance, proofs, identities)
        proof = proofs[0]
        if rule_id is not None:
            # GitHub can change the effective settings without replacing the rule.
            return {
                **proof,
                "branch_rule_id": rule_id,
                "required_checks": bindings,
                "required_approving_review_count": count,
                "dismiss_stale_reviews": settings["dismiss_stale_reviews"],
                "require_code_owner_reviews": settings["require_code_owner_reviews"],
                "require_last_push_approval": settings["require_last_push_approval"],
            }
        return proof
    except (KeyError, TypeError, AttributeError) as error:
        raise Hold(
            "blocked", "Missing or malformed branch protection, review or CI evidence"
        ) from error
