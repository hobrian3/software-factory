"""Bind the required check to one current GitHub Actions acceptance job."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .downstream_policy import Policy

_CALLER = ".github/workflows/factorylight-pr.yml"
_REUSABLE = "hobrian3/factorylight/.github/workflows/verify-downstream.yml"
ACCEPTANCE_JOB = "verify / FactoryLight acceptance"


class Hold(Exception):
    def __init__(self, outcome, reason, code=None):
        super().__init__(reason)
        self.outcome = outcome
        self.reason = reason
        self.code = code or ("pending" if outcome == "waiting" else outcome)


def _number(value, field: str) -> int:
    if type(value) is not int or value <= 0:
        raise Hold("blocked", f"Missing or invalid {field} in acceptance evidence")
    return value


def _one(items, field: str) -> dict:
    if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], dict):
        raise Hold(
            "blocked", f"Expected exactly one {field} for FactoryLight acceptance"
        )
    return items[0]


def _success(record: dict, field: str) -> None:
    status = record.get("status")
    if status in ("queued", "in_progress", "waiting", "requested", "pending"):
        raise Hold("waiting", f"Wait for the current {field} to complete")
    if status != "completed" or not isinstance(record.get("conclusion"), str):
        raise Hold("blocked", f"Incomplete {field} result from GitHub")
    if record["conclusion"] != "success":
        raise Hold("failed", f"Inspect the unsuccessful {field} in GitHub Actions")


def _verify_steps(steps, expected: str) -> None:
    if not isinstance(steps, list):
        raise Hold("blocked", "Missing GitHub Actions job steps")
    previous = 0
    markers = []
    last = None
    for step in steps:
        if not isinstance(step, dict) or not isinstance(step.get("name"), str):
            raise Hold("blocked", "Invalid GitHub Actions job step")
        number = _number(step.get("number"), "step number")
        if number <= previous:
            raise Hold("blocked", "Ambiguous GitHub Actions step order")
        previous = number
        name = step["name"]
        if name.startswith("FactoryLight verified "):
            markers.append(step)
        if not name.startswith("Post ") and name != "Complete job":
            last = step
    marker = _one(markers, "FactoryLight verification step")
    if marker is not last:
        raise Hold(
            "blocked", "FactoryLight verification must be the final non-post step"
        )
    _success(marker, "FactoryLight verification step")
    if marker["name"] != expected:
        raise Hold(
            "stale", "Run acceptance for the current base, head and merge commits"
        )


def _verify_pull_request(run: dict, pr: dict) -> None:
    linked = _one(run["pull_requests"], "associated pull request")
    if _number(linked["number"], "linked PR number") != _number(
        pr["number"], "PR number"
    ):
        raise Hold("blocked", "Workflow run belongs to a different pull request")
    if run["head_sha"] != pr["head"]["sha"]:
        raise Hold("stale", "Run acceptance for the current pull request head")
    for side, repository in (("base", "repository"), ("head", "head_repository")):
        branch = pr[side]
        repo_id = _number(branch["repo"]["id"], "PR repository ID")
        if (
            _number(linked[side]["repo"]["id"], "linked repository ID") != repo_id
            or _number(run[repository]["id"], "run repository ID") != repo_id
            or run[repository]["full_name"] != branch["repo"]["full_name"]
        ):
            raise Hold("blocked", "Workflow repository does not match the pull request")
        if linked[side]["sha"] != branch["sha"] or linked[side]["ref"] != branch["ref"]:
            raise Hold(
                "stale",
                "Run acceptance for the current pull request branches and commits",
            )


def _verify_listing(listed, run, pr):
    """Reject contradictory provenance even if the final run read looks valid."""
    _verify_pull_request(listed, pr)
    if (
        _number(listed["workflow_id"], "listed workflow ID") != run["workflow_id"]
        or listed["path"] != run["path"]
        or listed["event"] != run["event"]
        or (
            "referenced_workflows" in listed
            and listed["referenced_workflows"] != run.get("referenced_workflows")
        )
    ):
        raise Hold("blocked", "Resolve conflicting workflow provenance")


def current_checks(pages, pr, checks, history):
    """Keep one current check per suite, never choose between separate runs."""
    suites = {}
    for check in checks:
        suite = _number(check["check_suite"]["id"], "suite ID")
        suites.setdefault(suite, []).append(check)
    return [
        group[0] if len(group) == 1 else current_check(pages, pr, group, history)
        for _, group in sorted(suites.items())
    ]


def current_check(pages, pr, checks, history=None):
    """Only discard checks proven to belong to earlier attempts of this same run."""
    suite = _number(checks[0]["check_suite"]["id"], "check suite ID")
    name = checks[0]["name"]
    repo = pr["base"]["repo"]["full_name"]
    by_url = {}
    for check in checks:
        check_id = _number(check["id"], "check ID")
        url = f"https://api.github.com/repos/{repo}/check-runs/{check_id}"
        if url in by_url or _number(check["check_suite"]["id"], "suite ID") != suite:
            raise Hold("blocked", "Resolve duplicate or competing required checks")
        by_url[url] = check
    run = _listed_run(pages, suite)
    run_id = _number(run["id"], "run ID")
    current = _number(run["run_attempt"], "run attempt")
    if _number(run["check_suite_id"], "suite ID") != suite:
        raise Hold("blocked", "Unexpected workflow check suite")
    attempts = {}
    unmatched = set(by_url)
    for job in pages(f"actions/runs/{run_id}/jobs?filter=all", "jobs"):
        url = job["check_run_url"]
        if job["name"] != name and url not in by_url:
            continue
        attempt = _number(job["run_attempt"], "job attempt")
        if (
            job["name"] != name
            or url not in unmatched
            or _number(job["run_id"], "job run ID") != run_id
            or job["head_sha"] != pr["head"]["sha"]
            or attempt in attempts
            or attempt > current
            or (
                attempt < current
                and (
                    job["status"] != "completed" or by_url[url]["status"] != "completed"
                )
            )
        ):
            raise Hold("blocked", "Resolve conflicting workflow attempts")
        unmatched.remove(url)
        attempts[attempt] = by_url[url]
        if attempt == current and history is not None:
            history[by_url[url]["id"]] = (run, job)
    if unmatched or current not in attempts:
        raise Hold("blocked", "Missing proof for required check attempts")
    # The normal proof still verifies the current attempt's jobs and rereads the run.
    return attempts[current]


def _listed_run(pages, suite, history=None):
    # Use the exact run and attempt that justified discarding earlier checks.
    if history is not None:
        return history[0]
    return _one(
        pages(f"actions/runs?check_suite_id={suite}", "workflow_runs"),
        "workflow run for the check suite",
    )


def _job_id(job, history):
    identity = _number(job["id"], "job ID")
    if history is not None:
        current = history[1]
        _success(current, "current attempt job")
        if _number(current["id"], "current job ID") != identity:
            raise Hold("blocked", "Resolve conflicting current job identities")
    return identity


def verify_proof(
    get, pages, policy: Policy, pr: dict, check: dict, merge: str, *, history=None
) -> dict[str, int]:
    """Use only repo-scoped REST reads. Never follow URLs from a check or job."""
    try:
        suite = _number(check["check_suite"]["id"], "check suite ID")
        check_id = _number(check["id"], "check ID")
        workflow = _number(policy.workflow_id, "approved workflow ID")
        base, head = pr["base"], pr["head"]
        repo = base["repo"]["full_name"]
        if not isinstance(repo, str) or not repo:
            raise Hold("blocked", "Missing pull request repository")
        for sha in (base["sha"], head["sha"], merge, policy.factorylight_sha):
            if not isinstance(sha, str) or not re.fullmatch("[a-f0-9]{40}", sha):
                raise Hold(
                    "blocked", "Invalid commit or FactoryLight pin in proof inputs"
                )
        if pr["merge_commit_sha"] != merge or check["head_sha"] != head["sha"]:
            raise Hold("stale", "Refresh the pull request and its acceptance check")

        listed = _listed_run(pages, suite, history)
        run_id = _number(listed["id"], "run ID")
        attempt = _number(listed["run_attempt"], "run attempt")
        if _number(listed["check_suite_id"], "run suite ID") != suite:
            raise Hold("blocked", "Workflow run belongs to a different check suite")
        _success(listed, "workflow run")
        path = f"actions/runs/{run_id}"
        job = _one(pages(f"{path}/attempts/{attempt}/jobs", "jobs"), "acceptance job")
        job_id = _job_id(job, history)
        if (
            job["name"] != ACCEPTANCE_JOB
            or check["name"] != ACCEPTANCE_JOB
            or _number(job["run_id"], "job run ID") != run_id
            or job["check_run_url"]
            != f"https://api.github.com/repos/{repo}/check-runs/{check_id}"
        ):
            raise Hold("blocked", "Acceptance job does not identify the required check")
        if (
            _number(job["run_attempt"], "job attempt") != attempt
            or job["head_sha"] != head["sha"]
        ):
            raise Hold(
                "stale",
                "Obtain the acceptance job for the current run attempt and head",
            )
        _success(job, "acceptance job")
        _verify_steps(
            job.get("steps"),
            f"FactoryLight verified {base['sha']} {head['sha']} {merge}",
        )

        # Read the current run after the attempt-specific jobs to catch intervening reruns.
        run = get(path)
        if not isinstance(run, dict):
            raise Hold("blocked", "Missing workflow run details")
        if _number(run["run_attempt"], "current run attempt") != attempt:
            raise Hold("stale", "Refresh acceptance evidence after the workflow rerun")
        _success(run, "workflow run")
        if (
            _number(run["id"], "current run ID") != run_id
            or _number(run["check_suite_id"], "current suite ID") != suite
            or _number(run["workflow_id"], "workflow ID") != workflow
            or run["path"] != _CALLER
            or run["event"] != "pull_request"
        ):
            raise Hold("blocked", "Check the approved PR workflow ID, path and event")
        pin = policy.factorylight_sha
        reference = _one(run["referenced_workflows"], "pinned reusable workflow")
        expected = {"path": f"{_REUSABLE}@{pin}", "sha": pin}
        if reference not in (expected, {**expected, "ref": pin}):
            raise Hold(
                "blocked", "Verify the reusable workflow path and approved commit pin"
            )
        _verify_pull_request(run, pr)
        if getattr(policy, "version", None) == 3:
            _verify_listing(listed, run, pr)
        return {"run_id": run_id, "attempt": attempt, "job_id": job_id}
    except (KeyError, TypeError) as error:
        raise Hold(
            "blocked", "Missing or malformed GitHub acceptance metadata"
        ) from error
