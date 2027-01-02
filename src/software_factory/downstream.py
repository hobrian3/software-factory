"""Ordinary PR reconciliation. No checkout, queue, private watcher or candidate input files."""

import base64
import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote

from . import github
from .downstream_checks import branch_rule_request, protected_checks
from .downstream_onboard import POLICY, RECONCILE, VERIFY, render
from .downstream_policy import Hold, changes, parse_policy


def require(ok, reason, outcome="blocked", code=None):
    if not ok:
        raise Hold(outcome, reason, code)


def sha(value):
    require(
        isinstance(value, str)
        and re.fullmatch("[0-9a-f]{40}", value)
        and value != "0" * 40,
        "Invalid revision identity",
    )
    return value


def number(value):
    require(type(value) is int and value > 0, "Invalid GitHub identity")
    return value


@dataclass(frozen=True)
class Context:
    repo: str
    repository_id: int
    pin: str
    mode: str
    ref: str
    workflow_sha: str
    sequence: int
    app_slug: str

    @classmethod
    def runner(cls, env, *, builtin=False):
        job = env["FACTORYLIGHT_MODE"] if builtin else "reconcile"
        slug = "github-actions" if builtin else env["FACTORYLIGHT_APP_SLUG"]
        repo, ref = env["GITHUB_REPOSITORY"], env["GITHUB_REF"]
        pin = sha(env["FACTORYLIGHT_PIN"])
        require(
            re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", repo)
            and env["GITHUB_API_URL"] == "https://api.github.com"
            and env["GITHUB_EVENT_NAME"]
            in ("workflow_run", "workflow_dispatch", "schedule")
            and env["GITHUB_WORKFLOW_REF"] == f"{repo}/{RECONCILE}@{ref}"
            and env["GITHUB_JOB"] == job
            and env["FACTORYLIGHT_MODE"] in ("report", "merge")
            and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,99}", slug)
            and env["GITHUB_RUN_ATTEMPT"] == "1"
            and env["FACTORYLIGHT_ACTION_REF"] == pin
            and env["FACTORYLIGHT_ACTION_REPOSITORY"] == "hobrian3/factorylight"
            and env["FACTORYLIGHT_JOB_TOKEN" if builtin else "GH_TOKEN"].startswith(
                "ghs_"
            ),
            "Require the pinned controller and a repository installation token",
        )
        return cls(
            repo,
            number(int(env["GITHUB_REPOSITORY_ID"])),
            pin,
            env["FACTORYLIGHT_MODE"],
            ref,
            sha(env["FACTORYLIGHT_WORKFLOW_SHA" if builtin else "GITHUB_WORKFLOW_SHA"]),
            number(int(env["GITHUB_RUN_NUMBER"])),
            slug,
        )


class GitHub:
    def __init__(self, context):
        self.context = context
        self.prefix = f"repos/{context.repo}"
        self.calls = 0
        self.deadline = time.monotonic() + 420

    def request(self, path, *args, **kwargs):
        require(
            self.calls < 400 and time.monotonic() < self.deadline,
            "Request budget exhausted. Resume on the next sweep",
        )
        self.calls += 1
        return github.api(path, *args, **kwargs)

    def get(self, path):
        return self.request(self.prefix + ("/" + path if path else ""))

    def pages(self, path, key=None):
        rows = []
        total = None
        for page in range(1, 12):
            response = self.get(
                f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}"
            )
            chunk = response[key] if key else response
            require(
                isinstance(chunk, list) and len(chunk) <= 100, "Invalid GitHub page"
            )
            rows.extend(chunk)
            if key:
                count = response["total_count"]
                require(
                    type(count) is int
                    and count >= len(rows)
                    and total in (None, count),
                    "Inconsistent page counts",
                )
                total = count
                if total == len(rows):
                    return rows
            if len(chunk) < 100:
                require(not key, "Incomplete GitHub pages")
                return rows
        raise Hold("blocked", "Too many results. Narrow the protected pilot")

    def branch_rule(self, branch):
        response = self.request(
            "graphql", branch_rule_request(self.context.repo, branch)
        )
        require("errors" not in response, "Branch rule evidence unavailable")
        repo = response["data"]["repository"]
        require(
            number(repo["databaseId"]) == self.context.repository_id
            and repo["owner"]["__typename"] == "User",
            "Require the same personal repository for branch rule evidence",
        )
        return repo["ref"]

    def review(self, n, *, ordinary=False):
        owner, name = self.context.repo.split("/")
        extra = "stack{id} " if ordinary else ""
        data = self.request(
            "graphql",
            dict(
                query="""query($owner:String!,$name:String!,$n:Int!){
          repository(owner:$owner,name:$name){databaseId pullRequest(number:$n){
          """
                + extra
                + """headRefOid baseRefOid reviewDecision reviewThreads(first:100){pageInfo{hasNextPage} nodes{isResolved}}}}}""",
                variables=dict(owner=owner, name=name, n=n),
            ),
        )
        require(
            "errors" not in data
            and data["data"]["repository"]["databaseId"] == self.context.repository_id,
            "Review evidence unavailable",
        )
        return data["data"]["repository"]["pullRequest"]

    def merge(self, n, head):
        # The PUT and all three confirmation reads can each take 30 seconds.
        require(
            self.calls <= 396 and self.deadline - time.monotonic() > 120,
            "Insufficient confirmation budget. Reassess on a fresh sweep",
        )
        return self.request(
            f"{self.prefix}/pulls/{n}/merge",
            {"sha": head, "merge_method": "merge"},
            method="PUT",
        )


def content(api, path, revision):
    item = api.get(f"contents/{path}?ref={revision}")
    require(
        item["type"] == "file"
        and item["path"] == path
        and item["encoding"] == "base64"
        and item["size"] <= 65536,
        "Check protected file identity and size",
    )
    data = base64.b64decode(item["content"].replace("\n", ""), validate=True)
    require(len(data) == item["size"], "Incomplete protected file")
    return data


def tip(api, base):
    branch = api.get("branches/" + quote(base, safe=""))
    require(
        branch["name"] == base and branch["protected"] is True,
        "Protect the default branch",
    )
    return sha(branch["commit"]["sha"])


def mode(api):
    setting = api.get("actions/variables/FACTORYLIGHT_MODE")
    require(
        setting["name"] == "FACTORYLIGHT_MODE"
        and setting["value"] == api.context.mode
        and setting["value"] in ("report", "merge"),
        "Controller disabled or repository grant changed",
    )
    return setting["value"]


def _repository(api):
    c = api.context
    repo = api.get("")
    base = repo["default_branch"]
    require(
        number(repo["id"]) == c.repository_id
        and repo["full_name"] == c.repo
        and c.ref == "refs/heads/" + base
        and repo["allow_merge_commit"] is True
        and repo["archived"] is False,
        "Check repository, default branch and merge commit permission",
    )
    return repo


def repository_identity(api):
    base = _repository(api)["default_branch"]
    return base, tip(api, base)


def authority(api):
    c = api.context
    scope = api.request("installation/repositories?per_page=2")
    require(
        scope["total_count"] == 1
        and len(scope["repositories"]) == 1
        and number(scope["repositories"][0]["id"]) == c.repository_id,
        "Restrict the installation token to this repository",
    )
    base, current = repository_identity(api)
    templates = render(c.pin, base)
    templates[POLICY] = content(api, POLICY, current)
    policy = parse_policy(templates[POLICY])
    require(
        policy.base == base
        and policy.factorylight_sha == c.pin
        and policy.workflow_id > 0
        and policy.ownership_confirmed,
        "Bind the workflow, pin and exclusive merger ownership in protected policy",
    )
    for path in (RECONCILE, VERIFY):
        require(
            content(api, path, current) == templates[path],
            "Restore reviewed protected callers",
        )
        workflow = api.get("actions/workflows/" + path.split("/")[-1])
        require(
            workflow["state"] == "active"
            and workflow["path"] == path
            and (path != VERIFY or workflow["id"] == policy.workflow_id),
            "Check active caller workflow identity",
        )
    if current != c.workflow_sha:
        require(
            content(api, RECONCILE, c.workflow_sha) == templates[RECONCILE],
            "Dispatch the reviewed controller from the default branch",
        )
    env = "environments/factorylight-merge"
    restrictions = api.get(env)["deployment_branch_policy"]
    require(
        restrictions == {"protected_branches": False, "custom_branch_policies": True},
        "Restrict the App environment to the exact default branch",
    )
    rules = api.pages(env + "/deployment-branch-policies", "branch_policies")
    require(
        len(rules) == 1 and rules[0]["type"] == "branch" and rules[0]["name"] == base,
        "Remove other refs from the controller environment",
    )
    return current, policy, mode(api), templates


def open_pr(api, n, policy, base, record):
    pr = api.get(f"pulls/{n}")
    require(
        number(pr["number"]) == n
        and number(pr["base"]["repo"]["id"]) == api.context.repository_id,
        "PR identity mismatch",
    )
    require(
        number(pr["head"]["repo"]["id"]) == api.context.repository_id
        and pr["base"]["ref"] == policy.base,
        "Fork or different target branch",
        "human_review",
    )
    head = sha(pr["head"]["sha"])
    record.update(base=base, head=head)
    require(
        pr["state"] == "open" and pr["merged"] is False and pr["draft"] is False,
        "Closed, merged or draft PR. Refresh state",
        "human_review",
    )
    require(
        pr["base"]["sha"] == base, "Refresh the PR against the current base", "stale"
    )
    require(
        n not in policy.reserved_prs
        and not pr["head"]["ref"].casefold().startswith("factory/")
        and pr["auto_merge"] is None,
        "Reserved watcher delivery or other merge owner",
        "human_review",
        "ownership",
    )
    labels = {v["name"].casefold() for v in pr["labels"]}
    holds = {
        "hold",
        "factory-hold",
        "factory",
        *(x.casefold() for x in policy.hold_labels),
    }
    require(
        not labels.intersection(holds),
        "Maintainer hold or watcher label",
        "human_review",
        "hold",
    )
    if policy.version == 3:
        require(
            pr.get("stack") is None, "Stacked PRs require manual review", "human_review"
        )
        require(
            not any(re.match(r"factory(?:light)?\b", label) for label in labels)
            and not pr["title"].casefold().startswith("verified factory change")
            and not re.search(r"<!--\s*factory", pr.get("body") or "", re.I),
            "Reserved Factory delivery marker",
            "human_review",
            "ownership",
        )
        author = pr["user"]
        trusted = set(policy.trusted_authors)
        if "@owner" in trusted:
            owner = _repository(api)["owner"]
            require(owner["type"] == "User", "Require a personal repository owner")
            trusted.add(number(owner["id"]))
        require(
            author["type"] == "User" and number(author["id"]) in trusted,
            "Review unapproved author",
            "human_review",
        )
    require(
        pr["mergeable_state"] != "behind",
        "Update branch and rerun acceptance",
        "stale",
        "author",
    )
    require(
        pr["mergeable"] is not False,
        "Resolve merge conflicts",
        "human_review",
        "author",
    )
    require(
        pr["mergeable"] is True and pr["merge_commit_sha"] is not None,
        "Wait for the GitHub test merge",
        "waiting",
    )
    return pr


def assess(api, n, record):
    base, policy, setting, controls = authority(api)
    return assess_pr(api, n, record, base, policy, setting, controls)


def assess_pr(api, n, record, base, policy, setting, controls, *, scope=None):
    pr = open_pr(api, n, policy, base, record)
    head = record["head"]
    merge = record["test_merge"] = sha(pr["merge_commit_sha"])
    count = number(pr["changed_files"])
    require(
        count <= policy.max_files,
        "Review change size and scope",
        "human_review",
        "scope",
    )
    files = api.pages(f"pulls/{n}/files")
    require(len(files) == count, "Incomplete PR file list")
    changes(policy, files, base, head, api.get, controls=controls)
    if scope is not None:
        paths = sorted(item["filename"] for item in files)
        lines = sum(item["changes"] for item in files)
        scope(policy, paths, lines)
        record.update(paths=paths, lines=lines, author_id=number(pr["user"]["id"]))
    commit = api.get("git/commits/" + merge)
    require(
        commit["sha"] == merge
        and [v["sha"] for v in commit["parents"]] == [base, head],
        "Wait for the exact synthetic merge",
        "stale",
    )
    tree = sha(commit["tree"]["sha"])
    require(
        tree == api.get("git/commits/" + head)["tree"]["sha"],
        "Test merge differs from the up-to-date head",
        "stale",
    )
    record.update(
        protected_checks(
            api.get,
            api.pages,
            api.review,
            policy,
            pr,
            branch_rule=api.branch_rule,
            evidence=record if scope is not None else None,
        )
    )
    require(
        pr["mergeable_state"] == "clean",
        "Check remaining GitHub merge requirements",
        "waiting",
    )
    record.update(policy_mode=policy.mode, repository_mode=setting)
    return policy, tree, pr["head"]["ref"]


def confirm(api, n, record, tree, reply, *, actor_id=None):
    pr = api.get(f"pulls/{n}")
    landed = sha(pr["merge_commit_sha"])
    commit = api.get("git/commits/" + landed)
    require(
        pr["number"] == n
        and pr["merged"] is True
        and pr["merged_by"]["type"] == "Bot"
        and pr["merged_by"]["login"] == api.context.app_slug + "[bot]"
        and number(pr["merged_by"]["id"])
        and (actor_id is None or pr["merged_by"]["id"] == actor_id)
        and pr["state"] == "closed"
        and pr["head"]["sha"] == record["head"]
        and pr["base"]["repo"]["id"] == api.context.repository_id
        and pr["base"]["ref"] == api.context.ref.removeprefix("refs/heads/")
        and commit["sha"] == landed
        and commit["tree"]["sha"] == tree
        and [p["sha"] for p in commit["parents"]] == [record["base"], record["head"]]
        and (reply is None or (reply["merged"] is True and reply["sha"] == landed)),
        "Merge confirmation incomplete",
    )
    current = tip(api, pr["base"]["ref"])
    if actor_id == 41898282 and current != landed:
        comparison = api.get(f"compare/{landed}...{current}?per_page=1")
        require(
            comparison["status"] == "ahead"
            and comparison["merge_base_commit"]["sha"] == landed,
            "Landed commit missing from target history",
        )
    else:
        require(current == landed, "Merge confirmation incomplete")
    record.update(landed=landed)


_NEXT = {
    "eligible": (
        "maintainer",
        "Report only. Review both grants before enabling writes",
    ),
    "merged": ("controller", "Confirmed. Reassess peers against the new base"),
    "uncertain": (
        "operator",
        "Check PR, commit and protected branch before another attempt",
    ),
    "stale": ("author", "Update if needed and obtain fresh acceptance"),
    "failed": ("author", "Inspect the failed check and correct the change"),
    "human_review": ("maintainer", "Review manually under existing protections"),
    "waiting": ("controller", "Recheck on the next sweep"),
    "blocked": ("operator", "Restore permissions or complete missing evidence"),
}


def result(record, outcome, reason):
    owner, action = _NEXT[outcome]
    return dict(record, outcome=outcome, reason=reason, owner=owner, next_step=action)


def reconcile(api, n):
    record = dict(repository_id=api.context.repository_id, pr=number(n))
    try:
        policy, tree, branch = assess(api, n, record)
        if policy.mode != "merge" or api.context.mode != "merge":
            return result(record, "eligible", "All required checks passed. No write")
        fresh = dict(repository_id=api.context.repository_id, pr=n)
        decision = assess(api, n, fresh)
        require(
            decision == (policy, tree, branch) and fresh == record,
            "Decision inputs changed. Reassess",
            "stale",
        )
        require(
            tip(api, policy.base) == record["base"] and mode(api) == "merge",
            "Base or authority changed",
            "stale",
        )
        # Retargeting and holds do not change the conditional merge SHA.
        latest = open_pr(api, n, policy, record["base"], {})
        require(
            latest["head"]["sha"] == record["head"]
            and latest["head"]["ref"] == branch
            and latest["merge_commit_sha"] == record["test_merge"]
            and latest["mergeable_state"] == "clean",
            "PR changed during the final check",
            "stale",
        )
    except Hold as exc:
        return result(record, exc.outcome, exc.reason)
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError):
        return result(
            record,
            "blocked",
            "Check GitHub access, rate limits, policy and response completeness",
        )
    # A pre-submission budget hold is not an attempted write.
    reply = None
    try:
        reply = api.merge(n, record["head"])
    except Hold as exc:
        return result(record, exc.outcome, exc.reason)
    except ValueError:
        # The response may have been lost. Read back once, never retry here.
        pass
    try:
        confirm(api, n, record, tree, reply)
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, Hold):
        return result(
            record, "uncertain", "Cannot confirm the exact merge. Do not repeat blindly"
        )
    return result(record, "merged", "Confirmed the exact merge on GitHub")


def sweep(api):
    # Rotate the first priority on every run, including scheduled recovery after coalescing.
    pulls = api.pages("pulls?state=open&sort=created&direction=asc")
    ids = [number(p["number"]) for p in pulls]
    require(len(set(ids)) == len(ids), "Unstable PR pagination. Repeat the sweep")
    if not ids:
        authority(api)
        return []
    start = (api.context.sequence - 1) % len(ids)
    rows = []
    for n in (ids[start:] + ids[:start])[:5]:
        row = reconcile(api, n)
        rows.append(row)
        if row["outcome"] == "uncertain":
            break
    return rows


def hosted_sweep(api, event):
    # A cancelled or failed controller may have submitted a merge. Only an
    # operator's new, read-only dispatch can resume after an unresolved run.
    c = api.context
    if c.mode == "report" and event == "workflow_dispatch":
        authority(api)
        return sweep(api)
    recovery = (
        "Inspect interrupted merges, then dispatch a new controller run in report mode"
    )
    runs = api.get(
        "actions/workflows/factorylight-reconcile.yml/runs?per_page=100&page=1"
    )["workflow_runs"]
    # Coalesced events can have no job. Never skip a missing run or started job.
    for sequence in range(c.sequence - 1, max(0, c.sequence - 11), -1):
        previous = [row for row in runs if row["run_number"] == sequence]
        require(len(previous) == 1, recovery)
        run = previous[0]
        require(run["status"] == "completed" and run["run_attempt"] == 1, recovery)
        jobs = api.pages(f"actions/runs/{number(run['id'])}/attempts/1/jobs", "jobs")
        if not jobs and run["conclusion"] == "cancelled":
            continue
        require(
            run["conclusion"] == "success"
            and run["head_branch"] == c.ref.removeprefix("refs/heads/")
            and run["event"] in ("workflow_run", "workflow_dispatch", "schedule")
            and len(jobs) == 1
            and jobs[0]["name"] == "reconcile"
            and jobs[0]["conclusion"] == "success"
            and content(api, RECONCILE, sha(run["head_sha"]))
            == render(c.pin, run["head_branch"])[RECONCILE],
            recovery,
        )
        return sweep(api)
    raise Hold("blocked", recovery)


def main():
    if os.environ.get("FACTORYLIGHT_BUILTIN") == "true":
        from .actions_controller import main as builtin

        return builtin()
    started = time.monotonic()
    api = None
    try:
        context = Context.runner(os.environ)
        api = GitHub(context)
        with TemporaryDirectory() as folder:
            os.environ["GH_CONFIG_DIR"] = folder
            rows = hosted_sweep(api, os.environ["GITHUB_EVENT_NAME"])
    except Hold as exc:
        rows = [result({}, "blocked", exc.reason)]
    except (ValueError, TypeError, KeyError, IndexError, AttributeError):
        rows = [
            result(
                {},
                "blocked",
                "Check controller source, repository access, scope and API availability",
            )
        ]
    report = dict(
        decisions=rows,
        api_calls=api.calls if api else 0,
        elapsed_seconds=round(time.monotonic() - started, 3),
    )
    print(json.dumps(report, sort_keys=True))
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a") as out:
        print("### FactoryLight reconciliation", file=out)
        for row in rows:
            print(
                f"- #{row.get('pr', '—')} **{row['outcome']}**: {row['reason']}. {row['owner']}: {row['next_step']}. Head `{row.get('head', '—')}`",
                file=out,
            )
        print(
            f"\n{len(rows)} assessed, {report['api_calls']} API calls. Scheduled sweeps rotate priority.",
            file=out,
        )
    # A held PR is a completed decision, not an interrupted controller.
    return int(any(row["outcome"] == "uncertain" or "pr" not in row for row in rows))
