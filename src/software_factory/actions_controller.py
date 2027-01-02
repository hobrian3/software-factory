"""Built-in job adapter. Decisions and independent proof use downstream.assess_pr."""

import json
import os
import re
import time
from pathlib import Path
from urllib.parse import quote
from uuid import UUID

from . import actions_policy, host_github
from . import downstream as d
from .downstream import Hold, require, result
from .downstream_checks import digest
from .downstream_onboard import RECONCILE, VERIFY, render_actions


class Client(host_github.Client):
    def __init__(self, context, token, run_id):
        d.GitHub.__init__(self, context)
        require(re.fullmatch(r"ghs_[A-Za-z0-9_.-]+", token), "Require the job token")
        self._token = token
        self.run_id = d.number(run_id)
        self.rule = None
        self.write = None

    def get(self, path):
        branch = quote(self.context.ref.removeprefix("refs/heads/"), safe="")
        if path == f"branches/{branch}/protection":
            require(self.rule is not None, "Missing effective rule")
            return self.rule
        item = super().get(path)
        if (
            path == ""
            and isinstance(item, dict)
            and "id" in item
            and item["id"] == self.context.repository_id
            and item.get("full_name") == self.context.repo
            and "allow_merge_commit" not in item
        ):
            # Read-only repository metadata can omit the REST merge settings.
            owner, name = self.context.repo.split("/")
            reply = self.request(
                "graphql",
                dict(
                    query="query($owner:String!,$name:String!){repository(owner:$owner,name:$name){databaseId nameWithOwner mergeCommitAllowed}}",
                    variables=dict(owner=owner, name=name),
                ),
            )
            repo = (reply.get("data") or {}).get("repository") or {}
            require(
                "errors" not in reply
                and repo.get("databaseId") == self.context.repository_id
                and repo.get("nameWithOwner") == self.context.repo
                and repo.get("mergeCommitAllowed") is True,
                "Cannot confirm merge commits are enabled for this repository",
            )
            return dict(item, allow_merge_commit=repo["mergeCommitAllowed"])
        return item

    def _authorize(self, method, route, payload):
        require(
            self.context.mode == "merge" and self.write == (method, route, payload),
            "No authority for this operation",
        )
        self.write = None

    def review(self, n):
        review = super().review(n, ordinary=True)
        require(
            review["stack"] is None, "Stacked PRs require manual review", "human_review"
        )
        return review

    def journal(self):
        # A protected, stable commit makes the head receipts discoverable even
        # after a PR closes, changes heads or disappears from recent listings.
        if not hasattr(self, "anchor"):
            history = self.pages(
                f"commits?sha={self.context.workflow_sha}&path={RECONCILE}"
            )
            self.anchor = d.sha(history[-1]["sha"])
        return self.pages(f"commits/{self.anchor}/statuses")

    def mark(self, record, state):
        self.journal()
        route = f"statuses/{self.anchor}"
        data = dict(
            context=f"factorylight/request-{record['controller_run']}",
            state="success",
            description=f"{state} {record['pr']} {record['head']} {record['receipt']}",
            target_url=f"https://github.com/{self.context.repo}/actions/runs/{self.run_id}",
        )
        self.write = ("POST", route, data)
        saved = self.request(f"{self.prefix}/{route}", data)
        require(
            all(saved[key] == value for key, value in data.items())
            and saved["creator"]["id"] == 41898282,
            "Unconfirmed recovery index",
            "uncertain",
        )

    def reserve(self, record):
        head, n = record["head"], record["pr"]
        name = f"factorylight/attempt-{n}"

        def reservations():
            return [
                row
                for row in self.pages(f"commits/{head}/statuses")
                if row["context"].casefold() == name
            ]

        require(
            not reservations(),
            "Prior attempt on this head. Reconcile manually before a new revision",
            "uncertain",
        )
        route = f"statuses/{head}"
        # Success refers only to recording the attempt. This is never a required check.
        data = dict(
            context=name,
            state="success",
            description=f"Attempt recorded, not acceptance: {digest(record)}",
            target_url=f"https://github.com/{self.context.repo}/actions/runs/{self.run_id}",
        )
        self.write = ("POST", route, data)
        saved = self.request(f"{self.prefix}/{route}", data)
        rows = reservations()
        require(
            len(rows) == 1
            and d.number(saved["id"]) == rows[0]["id"]
            and all(rows[0][key] == value for key, value in data.items()),
            "Could not confirm the unique attempt receipt",
            "uncertain",
        )
        return saved["id"]


def assess(api, n, record):
    base, policy = actions_policy.authority(api, record)
    return d.assess_pr(
        api, n, record, base, policy, api.context.mode, {}, scope=actions_policy.scope
    )


_INVALID = (ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError)


def _pending(details, head):
    uid = details["uuid"]
    require(
        str(UUID(uid)) == uid
        and details["expected_head_sha"] == head
        and details["merge_method"] == "merge"
        and details["merge_action"] == "direct_merge"
        and details.get("bypass_rules", False) is False,
        "Conflicting async request",
        "uncertain",
    )
    return uid


def _poll(api, record, tree):
    n, uid = record["pr"], record["uuid"]
    for delay in (0, 1, 2, 4):
        if delay:
            time.sleep(delay)
        code, body = api.response("GET", f"{api.prefix}/pulls/{n}/merge-async/{uid}")
        require(code == 200, "Unknown async result", "uncertain")
        state, details = body["status"], body["details"]
        if state == "merged":
            reply = dict(merged=True, sha=d.sha(details["sha"]))
            d.confirm(api, n, record, tree, reply, actor_id=41898282)
            api.mark(record, "merged:" + record["landed"])
            return result(
                record, "merged", "Async operation and exact landing confirmed"
            )
        if state == "failed":
            api.mark(record, "failed")
            return result(
                record,
                "failed",
                "GitHub rejected the async merge. Inspect before a new revision",
            )
        if state == "enqueued":
            return result(
                record, "uncertain", "Unexpected merge queue. Inspect the queue"
            )
        require(
            state == "pending" and _pending(details, record["head"]) == uid,
            "Unexpected async result",
            "uncertain",
        )
    return result(record, "waiting", "Async merge pending. Resume by UUID only")


def _submit(api, record, tree):
    n, head = record["pr"], record["head"]
    route = f"pulls/{n}/merge-async"
    body = dict(
        sha=head, merge_method="merge", merge_action="direct_merge", bypass_rules=False
    )
    api.write = ("PUT", route, body)
    code, reply = api.response("PUT", f"{api.prefix}/{route}", body)
    if code in (200, 409):
        # The server reports an earlier operation, never our own submission.
        if code == 409:
            require(reply["status"] == "pending", "Unexpected conflict", "uncertain")
            other = record["other_uuid"] = str(UUID(reply["details"]["uuid"]))
            status, current = api.response("GET", f"{api.prefix}/{route}/{other}")
            require(
                status == 200
                and current["status"] in ("pending", "enqueued", "failed", "merged"),
                "Unknown conflicting operation",
                "uncertain",
            )
            record["other_status"] = current["status"]
        elif reply["status"] == "merged":
            observed = api.get(f"pulls/{n}")
            require(
                observed["merged"] is True
                and observed["merge_commit_sha"] == d.sha(reply["details"]["sha"]),
                "Conflicting external merge",
                "uncertain",
            )
            record["observed_landed"] = observed["merge_commit_sha"]
        else:
            require(
                reply["status"] == "enqueued", "Unknown existing operation", "uncertain"
            )
        api.mark(record, "external")
        return dict(
            result(
                record,
                "uncertain",
                "Existing merge or queue request. Inspect separately",
            ),
            outcome="external",
        )
    require(
        code == 202 and reply["status"] == "pending", "Unknown submission", "uncertain"
    )
    uid = record["uuid"] = _pending(reply["details"], head)
    route = f"statuses/{head}"
    status = dict(
        context=f"factorylight/async-{n}",
        state="success",
        description=f"{uid} {record['base']} {tree}",
        target_url=f"https://github.com/{api.context.repo}/actions/runs/{api.run_id}",
    )
    api.write = ("POST", route, status)
    saved = api.request(f"{api.prefix}/{route}", status)
    require(
        all(saved[k] == v for k, v in status.items()),
        "Missing operation receipt",
        "uncertain",
    )
    return _poll(api, record, tree)


def resume(api, n, head, origin, receipt):
    """Read-only recovery. A reservation alone never identifies an operation."""
    rows = api.pages(f"commits/{head}/statuses")
    pending = [r for r in rows if r["context"].casefold() == f"factorylight/async-{n}"]
    record = dict(pr=n, head=head, controller_run=origin, receipt=receipt)
    try:
        (attempt,) = [
            r for r in rows if r["context"].casefold() == f"factorylight/attempt-{n}"
        ]
        (operation,) = pending
        url = attempt["target_url"]
        require(
            operation["target_url"] == url
            and url == f"https://github.com/{api.context.repo}/actions/runs/{origin}"
            and attempt["id"] == receipt
            and re.fullmatch(
                r"Attempt recorded, not acceptance: [0-9a-f]{64}",
                attempt["description"],
            )
            and all(
                r["creator"]["id"] == 41898282 and r["state"] == "success"
                for r in (attempt, operation)
            )
            and d.number(attempt["id"]) < d.number(operation["id"]),
            "Invalid operation receipts",
        )
        uid, base, tree = operation["description"].split()
        record.update(
            uuid=str(UUID(uid)),
            base=d.sha(base),
        )
        run = api.get(f"actions/runs/{record['controller_run']}")
        require(
            run["id"] == record["controller_run"]
            and run["path"] == RECONCILE
            and run["repository"]["id"] == api.context.repository_id
            and run["head_sha"] == record["base"]
            and "refs/heads/" + run["head_branch"] == api.context.ref
            and run["run_attempt"] == 1
            and run["event"] in ("workflow_run", "workflow_dispatch", "schedule")
            and d.content(api, RECONCILE, base)
            == render_actions(api.context.pin, run["head_branch"])[RECONCILE]
            and api.get(f"git/commits/{head}")["tree"]["sha"] == d.sha(tree),
            "Unverified async origin",
        )
        if api.context.mode != "merge":
            return result(
                record,
                "waiting",
                "Read-only report. Only the merge job can poll this UUID",
            )
        return _poll(api, record, tree)
    except (Hold, *_INVALID):
        return result(
            record, "uncertain", "Check async receipt and landing. Never resubmit"
        )


def reconcile(api, n):
    record = dict(pr=d.number(n), controller_run=api.run_id)
    phase = "read"
    try:
        decision = assess(api, n, record)
        policy, tree, branch = decision
        if policy.mode != "merge" or api.context.mode != "merge":
            return result(record, "eligible", "Report only. No write")

        def revalidate():
            fresh = dict(pr=n, controller_run=api.run_id)
            require(
                assess(api, n, fresh) == decision and fresh == record,
                "Decision changed during reassessment",
                "stale",
            )

        revalidate()
        require(
            api.calls <= 320 and api.deadline - time.monotonic() > 120,
            "Insufficient submission budget. Reassess on a fresh sweep",
            "waiting",
        )
        phase = "reserve"
        receipt = api.reserve(record)
        phase = "read"
        # A status receipt fences retries. It never freezes CI or review authority.
        revalidate()
        record["receipt"] = receipt
        phase = "reserve"
        api.mark(record, "reserved")
        phase = "final"
        latest = d.open_pr(api, n, policy, record["base"], {})
        require(
            latest["head"]["sha"] == record["head"]
            and latest["head"]["ref"] == branch
            and latest["user"]["id"] == record["author_id"]
            and latest["merge_commit_sha"] == record["test_merge"]
            and latest["mergeable_state"] == "clean"
            and actions_policy.active(api) == record["controller_id"]
            and d.tip(api, policy.base) == record["base"],
            "PR, authorization or base changed",
            "stale",
        )
        require(
            api.calls <= 390 and api.deadline - time.monotonic() > 90,
            "Insufficient budget for submission and receipt",
            "uncertain",
        )
        phase = "merge"
        return _submit(api, record, tree)
    except Hold as exc:
        if phase == "final":
            try:
                api.mark(record, "withdrawn")
            except (Hold, *_INVALID):
                return result(record, "uncertain", "Check aborted operation receipt")
        if phase != "merge":
            if exc.code == "reviewer":
                return dict(
                    result(record, "human_review", exc.reason), owner="reviewer"
                )
            return result(record, exc.outcome, exc.reason)
    except host_github.AccessDenied:
        if phase == "read":
            return result(
                record, "blocked", "Job token cannot read required GitHub evidence"
            )
    except host_github.Error:
        if phase == "read":
            return result(
                dict(record, transient=True),
                "waiting",
                "Temporary GitHub read failure or quota",
            )
    except _INVALID:
        if phase == "read":
            return result(
                record,
                "blocked",
                "Invalid protected policy or incomplete GitHub evidence",
            )
    # A shared bot and a landed tree cannot attribute a lost response to this run.
    try:
        pr = api.get(f"pulls/{n}")
        if pr["merged"] is True:
            record["observed_landed"] = d.sha(pr["merge_commit_sha"])
            if pr["merged_by"]["id"] != 41898282:
                return dict(
                    result(record, "uncertain", "Another actor merged this PR"),
                    outcome="external",
                )
    except (Hold, *_INVALID):
        pass
    return result(
        record, "uncertain", "Unknown write outcome. Do not resubmit this head"
    )


def sweep(api, priority=None):
    pulls = api.pages("pulls?state=open&sort=created&direction=asc")
    ids = [d.number(pr["number"]) for pr in pulls]
    require(len(ids) == len(set(ids)), "Unstable PR list")
    if not ids:
        record = {}
        actions_policy.authority(api, record)
        return [result(record, "waiting", "No open PRs")]
    # Fixed-size rounds, independent of the growing queue length. Reserve the
    # first slot for recovery even under a continuous stream of completions.
    start = ((api.context.sequence - 1) % 1100) % len(ids)
    order = ids[start:] + ids[:start]
    if priority in order[1:]:
        order.remove(priority)
        order.insert(1, priority)
    rows = []
    for n in order[:5]:
        row = reconcile(api, n)
        rows.append(row)
        if "receipt" in row or row["outcome"] in ("merged", "external", "uncertain"):
            break
    return rows


def recover_operations(api):
    # Status history is newest first. Completed operations need no API lookup
    # after GitHub expires their result. Retain the original PR/head fence.
    seen = set()
    rows = []
    for item in api.journal():
        match = re.fullmatch(r"factorylight/request-([0-9]+)", item["context"])
        if not match or item["context"] in seen:
            continue
        require(
            item["creator"]["id"] == 41898282 and item["state"] == "success",
            "Untrusted async index",
        )
        seen.add(item["context"])
        state, n, head, receipt = item["description"].split()
        if state == "reserved":
            rows.append(
                resume(
                    api,
                    d.number(int(n)),
                    d.sha(head),
                    d.number(int(match[1])),
                    d.number(int(receipt)),
                )
            )
        else:
            require(
                re.fullmatch("merged:[0-9a-f]{40}|failed|external|withdrawn", state),
                "Unknown async receipt",
            )
    return rows


def recovery(api, event):
    """Only a fresh manual report may reset an interrupted controller chain."""
    c = api.context
    if c.mode == "report" and (event == "workflow_dispatch" or c.sequence == 1):
        return
    reason = "Inspect interrupted writes, then dispatch a new manual report"
    runs = api.get(
        "actions/workflows/factorylight-reconcile.yml/runs?per_page=100&page=1"
    )["workflow_runs"]
    for sequence in range(c.sequence - 1, max(0, c.sequence - 11), -1):
        previous = [run for run in runs if run["run_number"] == sequence]
        require(len(previous) == 1, reason)
        run = previous[0]
        require(run["status"] == "completed" and run["run_attempt"] == 1, reason)
        jobs = api.pages(f"actions/runs/{d.number(run['id'])}/attempts/1/jobs", "jobs")
        if not jobs and run["conclusion"] == "cancelled":
            continue
        branch = c.ref.removeprefix("refs/heads/")
        require(
            run["conclusion"] == "success"
            and run["head_branch"] == branch
            and run["event"] in ("workflow_run", "workflow_dispatch", "schedule")
            and [j["name"] for j in jobs if j["conclusion"] == "success"]
            in (["merge"], ["report"])
            and d.content(api, RECONCILE, d.sha(run["head_sha"]))
            == render_actions(c.pin, branch)[RECONCILE],
            reason,
        )
        return
    raise Hold("blocked", reason)


def trigger(api, event, payload):
    c = api.context
    run = api.get(f"actions/runs/{api.run_id}")
    require(
        run["id"] == api.run_id
        and run["event"] == event
        and run["run_attempt"] == 1
        and run["repository"]["id"] == c.repository_id
        and run["run_number"] == c.sequence
        and run["workflow_id"] == actions_policy.active(api)
        and run["head_sha"] == c.workflow_sha
        and "refs/heads/" + run["head_branch"] == c.ref,
        "Controller run identity changed",
    )
    if event == "workflow_dispatch" and c.mode == "report":
        actor = run["actor"]
        require(
            actor["type"] == "User"
            and actor["login"].casefold() == c.repo.split("/")[0].casefold(),
            "Only the personal repository owner can dispatch a recovery report",
        )
    if event != "workflow_run":
        return None
    # The event supplies a lookup key, not authority or a check result.
    source_id = d.number(payload["workflow_run"]["id"])
    source = api.get(f"actions/runs/{source_id}")
    caller = api.get("actions/workflows/factorylight-pr.yml")
    require(
        source["id"] == source_id
        and source["repository"]["id"] == c.repository_id
        and source["event"] == "pull_request"
        and source["status"] == "completed"
        and source["workflow_id"] == d.number(caller["id"])
        and caller["path"] == VERIFY
        and caller["state"] == "active"
        and source["path"] == VERIFY
        and source["run_attempt"] == payload["workflow_run"]["run_attempt"],
        "Discard stale or unrelated workflow completion",
        "stale",
    )
    prs = source["pull_requests"]
    if (
        len(prs) == 1
        and prs[0]["head"]["sha"] == source["head_sha"]
        and prs[0]["base"]["repo"]["id"] == c.repository_id
    ):
        return d.number(prs[0]["number"])
    return None


def main():
    env = os.environ
    recovered = False
    stage = "protected workflow and job identity"
    try:
        context = d.Context.runner(env, builtin=True)
        token = env.pop("FACTORYLIGHT_JOB_TOKEN")
        require(
            env["GITHUB_JOB"] == env["FACTORYLIGHT_MODE"]
            and env["GITHUB_SHA"] == env["FACTORYLIGHT_WORKFLOW_SHA"],
            "Require the protected job and current caller",
        )
        api = Client(context, token, int(env["GITHUB_RUN_ID"]))
        event = env["GITHUB_EVENT_NAME"]
        resetting = context.mode == "report" and event == "workflow_dispatch"
        stage = "controller run and recovery evidence"
        try:
            recovery(api, event)
        except Hold as exc:
            trigger(api, event, json.loads(Path(env["GITHUB_EVENT_PATH"]).read_bytes()))
            rows = [
                result({}, exc.outcome, exc.reason),
                *recover_operations(api),
            ]
        else:
            recovered = not resetting
            priority = trigger(
                api, event, json.loads(Path(env["GITHUB_EVENT_PATH"]).read_bytes())
            )
            stage = "attempt history"
            rows = recover_operations(api)
            if not rows:
                stage = "open pull request evidence"
                rows = sweep(api, priority)
        if resetting:
            # PR-level stale decisions can precede any protected control reads.
            # Require independent current authority even for an empty sweep.
            stage = "protected repository and policy evidence"
            actions_policy.authority(api, {})
            recovered = all(
                row["outcome"] not in ("blocked", "uncertain")
                and not row.get("uuid")
                and not row.get("transient")
                for row in rows
            )
    except Hold as exc:
        rows = [result({}, exc.outcome, exc.reason)]
    except host_github.AccessDenied:
        rows = [result({}, "blocked", "Missing job token read permission")]
    except host_github.Error:
        rows = [result({}, "waiting", "Retry GitHub reads on the next sweep")]
    except (OSError, *_INVALID):
        rows = [result({}, "blocked", f"Check {stage}")]
    print(json.dumps(rows, sort_keys=True))
    with Path(env["GITHUB_STEP_SUMMARY"]).open("a") as out:
        print("### FactoryLight decisions", file=out)
        for row in rows:
            print(
                f"- #{row.get('pr', '—')} **{row['outcome']}**: {row['reason']}. {row['owner']}: {row['next_step']}",
                file=out,
            )
            for key in (
                "repository_id",
                "workflow_id",
                "base",
                "head",
                "test_merge",
                "run_id",
                "attempt",
                "receipt",
                "uuid",
                "other_uuid",
                "landed",
            ):
                if key in row:
                    print(f"  {key}: `{row[key]}`", file=out)
    return int(
        not recovered
        or any(
            row["outcome"] == "uncertain"
            or ("pr" not in row and row["outcome"] == "blocked")
            for row in rows
        )
    )
