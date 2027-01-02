"""Ordinary Actions author and current-attempt evidence, without a live repository."""

from copy import deepcopy
from types import SimpleNamespace

import pytest
from test_actions_matrix import ActionsRemote
from test_downstream import BASE

from software_factory.actions_policy import parse_policy
from software_factory.downstream import Hold, open_pr
from software_factory.downstream_checks import digest, protected_checks
from software_factory.downstream_onboard import POLICY


@pytest.fixture
def ordinary():
    remote = ActionsRemote()
    remote.routes[""]["owner"] = dict(type="User", id=13, login="developer")
    raw = remote.protected[POLICY].replace(b"[13]", b'["@owner"]')
    remote.policy = parse_policy(raw).model_copy(update={"workflow_id": 42})
    api = SimpleNamespace(get=remote.routes.__getitem__, context=remote.context)
    remote.open = lambda: open_pr(api, 1, remote.policy, BASE, {})
    return remote


def test_owner_and_explicit_ids_never_trust_logins(ordinary):
    ordinary.pr["user"]["login"] = "renamed"
    assert ordinary.open() == ordinary.pr
    ordinary.pr["user"].update(login="developer", id=14)
    with pytest.raises(Hold):
        ordinary.open()
    ordinary.policy = ordinary.policy.model_copy(update={"trusted_authors": [14]})
    assert ordinary.open() == ordinary.pr
    ordinary.pr["user"]["type"] = "Bot"
    with pytest.raises(Hold):
        ordinary.open()


@pytest.mark.parametrize(
    "change", [{"type": "Organization"}, {"id": True}, {"id": "13"}]
)
def test_owner_must_be_a_numeric_personal_identity(ordinary, change):
    ordinary.routes[""]["owner"].update(change)
    with pytest.raises(Hold):
        ordinary.open()


@pytest.mark.parametrize("marker", ["branch", "title", "label", "body"])
def test_reserved_delivery(ordinary, marker):
    pr = ordinary.pr
    if marker == "branch":
        pr["head"]["ref"] = "Factory/work"
    elif marker == "title":
        pr["title"] = "Verified factory change: docs"
    elif marker == "label":
        pr["labels"] = [dict(name="FactoryLight-delivery")]
    else:
        pr["body"] = "<!-- factory:delivery -->"
    with pytest.raises(Hold, match="Reserved"):
        ordinary.open()


@pytest.fixture
def native(ordinary):
    routes = ordinary.routes
    checks = ordinary.checks["check_runs"]
    previous = dict(checks[1], id=660, conclusion="failure")
    checks.append(previous)
    jobs = deepcopy(routes["actions/runs/502/attempts/2/jobs"]["jobs"])
    old = dict(
        jobs[0],
        id=800,
        run_attempt=1,
        check_run_url=f"https://api.github.com/repos/{ordinary.context.repo}/check-runs/660",
        conclusion="failure",
    )
    jobs.insert(0, old)
    routes["actions/runs/502/jobs?filter=all"] = dict(jobs=jobs)

    def verify():
        evidence = dict(
            protection=digest([ordinary.rule, None]),
            native_workflow_ids={".github/workflows/ci.yml": 44},
        )
        proof = protected_checks(
            routes.__getitem__,
            lambda path, key=None: routes[path][key] if key else routes[path],
            lambda n: ordinary.review,
            ordinary.policy,
            ordinary.pr,
            evidence=evidence,
        )
        return {**evidence, **proof}

    return SimpleNamespace(verify=verify, previous=previous, jobs=jobs, checks=checks)


def repeat(ordinary, index):
    routes = ordinary.routes
    checks = ordinary.checks["check_runs"]
    check = dict(checks[index], id=670 + index, check_suite={"id": 320 + index})
    checks.append(check)
    source = f"actions/runs/{501 + index}"
    run = deepcopy(routes[source])
    run.update(id=510 + index, check_suite_id=320 + index, run_attempt=1)
    target = f"actions/runs/{run['id']}"
    routes[target] = run
    routes[f"actions/runs?check_suite_id={320 + index}"] = dict(
        workflow_runs=[deepcopy(run)]
    )
    job = deepcopy(routes[f"{source}/attempts/2/jobs"]["jobs"][0])
    job.update(
        id=810 + index,
        run_id=run["id"],
        run_attempt=1,
        check_run_url=f"https://api.github.com/repos/{ordinary.context.repo}/check-runs/{check['id']}",
    )
    routes[f"{target}/attempts/1/jobs"] = dict(jobs=[job])
    return check, run, job


def test_separate_runs_and_rerun_bind_all_evidence(ordinary, native):
    for index in (0, 1):
        repeat(ordinary, index)
    proof = native.verify()
    for index, name in enumerate((ordinary.policy.check_name, "Application CI")):
        runs = proof["repeated_runs"][name]
        assert [r["run_id"] for r in runs] == [501 + index, 510 + index]
        assert [r["attempt"] for r in runs] == [2, 1]
        assert [r["check_id"] for r in runs] == [662 + index, 670 + index]
    native.checks.reverse()
    assert native.verify() == proof


@pytest.mark.parametrize("index", [0, 1], ids=["acceptance", "native"])
@pytest.mark.parametrize(
    "conflict",
    [
        "failed",
        "pending",
        "workflow",
        "pr",
        "base",
        "head",
        "job",
        "attempt",
        "duplicate",
    ],
)
def test_separate_run_conflict_blocks_green(ordinary, native, index, conflict):
    check, run, job = repeat(ordinary, index)
    if conflict == "failed":
        native.checks[index]["conclusion"] = "failure"
    elif conflict == "pending":
        check["status"] = "queued"
    elif conflict == "workflow":
        run["workflow_id"] = 123
    elif conflict == "pr":
        run["pull_requests"][0]["number"] += 1
    elif conflict in ("base", "head"):
        run["pull_requests"][0][conflict]["sha"] = "f" * 40
    elif conflict == "job":
        job["conclusion"] = "failure"
    elif conflict == "attempt":
        run["run_attempt"] += 1
    else:
        job["id"] = 802 + index
    with pytest.raises(Hold):
        native.verify()


@pytest.mark.parametrize("index", [0, 1], ids=["acceptance", "native"])
@pytest.mark.parametrize("change", ["workflow", "base"])
def test_separate_run_listing_disagrees_with_details(ordinary, native, index, change):
    repeat(ordinary, index)
    listed = ordinary.routes[f"actions/runs?check_suite_id={320 + index}"][
        "workflow_runs"
    ][0]
    if change == "workflow":
        listed["workflow_id"] += 1
    else:
        listed["pull_requests"][0]["base"]["sha"] = "f" * 40
    with pytest.raises(Hold):
        native.verify()


@pytest.mark.parametrize("change", ["pin", "marker"])
def test_every_acceptance_run_needs_independent_proof(ordinary, native, change):
    _, run, job = repeat(ordinary, 0)
    if change == "pin":
        run["referenced_workflows"][0]["sha"] = "f" * 40
    else:
        job["steps"].pop(1)
    with pytest.raises(Hold):
        native.verify()


@pytest.mark.parametrize("index", [0, 1], ids=["acceptance", "native"])
@pytest.mark.parametrize("change", [{"id": 999}, {"conclusion": "failure"}])
def test_attempt_history_must_match_current_job(ordinary, native, index, change):
    if index == 0:
        native.checks.append(dict(native.checks[0], id=661, conclusion="failure"))
        job = deepcopy(ordinary.routes["actions/runs/501/attempts/2/jobs"]["jobs"][0])
        previous = dict(
            job,
            id=801,
            run_attempt=1,
            conclusion="failure",
            check_run_url=f"https://api.github.com/repos/{ordinary.context.repo}/check-runs/661",
        )
        ordinary.routes["actions/runs/501/jobs?filter=all"] = dict(jobs=[previous, job])
    else:
        job = native.jobs[1]
    job.update(change)
    with pytest.raises(Hold):
        native.verify()


def test_attempt_selection_uses_one_suite_listing(ordinary, native):
    routes = ordinary.routes
    path = "actions/runs?check_suite_id=311"
    listed = routes[path]
    first = deepcopy(listed)
    first["workflow_runs"][0]["run_attempt"] = 3
    for job in native.jobs[1:]:
        job["run_attempt"] = 3

    class Listing(dict):
        def __getitem__(self, key):
            routes[path] = listed
            return super().__getitem__(key)

    routes[path] = Listing(first)
    with pytest.raises(Hold):
        native.verify()


@pytest.mark.parametrize("identity", ["check", "job"])
def test_repeated_native_identity_cannot_alias_acceptance(ordinary, native, identity):
    check, _, job = repeat(ordinary, 1)
    if identity == "check":
        check["id"] = 662
        job["check_run_url"] = (
            f"https://api.github.com/repos/{ordinary.context.repo}/check-runs/662"
        )
    else:
        job["id"] = 802
    with pytest.raises(Hold):
        native.verify()


def test_native_contexts_can_share_a_consistent_run(ordinary, native):
    required = ordinary.rule["required_status_checks"]
    required["contexts"].append("other")
    required["checks"].append(dict(context="other", app_id=15368))
    ordinary.policy.native_checks["other"] = ".github/workflows/ci.yml"
    native.checks.append(dict(native.checks[1], name="other", id=664))
    job = ordinary.routes["actions/runs/502/attempts/2/jobs"]["jobs"][1]
    job["check_run_url"] = (
        f"https://api.github.com/repos/{ordinary.context.repo}/check-runs/664"
    )
    assert native.verify()["native_runs"]["other"]["run_id"] == 502


def test_current_native_attempt_and_acceptance(native):
    proof = native.verify()
    assert proof["check_ids"]["Application CI"] == 663
    assert proof["native_runs"]["Application CI"] == dict(
        workflow_id=44, suite_id=311, run_id=502, attempt=2, job_id=803
    )
    assert proof["run_id"] == 501 and proof["job_id"] == 802


@pytest.mark.parametrize(
    "change",
    [
        {"app": {"id": 8}},
        {"check_suite": {"id": 312}},
        {"id": 663},
        {"name": "application ci"},
        {"status": "in_progress"},
    ],
)
def test_conflicting_check_cannot_be_ignored(native, change):
    native.previous.update(change)
    with pytest.raises(Hold):
        native.verify()


def test_missing_current_check_cannot_reuse_previous_success(native):
    native.previous["conclusion"] = "success"
    native.checks.pop(1)
    with pytest.raises(Hold):
        native.verify()


def test_missing_attempt_history(native):
    native.jobs.pop(0)
    with pytest.raises(Hold):
        native.verify()
