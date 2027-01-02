"""Exercise Actions reconciliation with real policy, tree, check and landing proof."""

import hashlib
from copy import deepcopy
from dataclasses import replace

import pytest
from test_downstream import BASE, HEAD, LANDED, PATH, PIN, Remote
from test_downstream_onboard import PROFILE

from software_factory import actions_controller, actions_rules, downstream
from software_factory.downstream_onboard import POLICY, RECONCILE, render_actions

ATTEMPT = "factorylight/attempt-1"


class ActionsRemote(Remote):
    def __init__(self, policy_mode="merge"):
        super().__init__()
        self.context = downstream.Context(
            self.context.repo,
            self.context.repository_id,
            PIN,
            "merge",
            "refs/heads/main",
            BASE,
            1,
            "github-actions",
        )
        self.merger = dict(type="Bot", login="github-actions[bot]", id=41898282)
        self.review.update(stack=None)
        self.routes["actions/workflows/factorylight-reconcile.yml"] = dict(
            path=RECONCILE, state="active", id=43
        )
        native_path = ".github/workflows/ci.yml"
        native = b"name: test\n"
        templates = render_actions(PIN, "main")
        templates[POLICY] = (
            templates[POLICY]
            .replace(b'mode = "report"', f'mode = "{policy_mode}"'.encode())
            .replace(b"trusted_authors = []", b"trusted_authors = [13]")
            .replace(b"auto_paths = []", f'auto_paths = ["{PATH}"]'.encode())
            .replace(
                b"native_workflows = {}",
                f'native_workflows = {{ "{native_path}" = "{hashlib.sha256(native).hexdigest()}" }}'.encode(),
            )
            .replace(
                b"native_checks = {}",
                f'native_checks = {{ "Application CI" = "{native_path}" }}'.encode(),
            )
        )
        templates[native_path] = native
        templates[".factory/ci.toml"] = PROFILE.encode()
        templates[".factory/cases.json"] = b'[{"input":49.99,"expected":5}]'
        self.pr["user"].update(login="developer", type="User")
        self.protected.update(templates)
        self.bind(BASE)
        for endpoint, value in self.routes.items():
            if endpoint.startswith("git/trees/"):
                entries = value["tree"]
                entries[:] = [row for row in entries if row["path"] not in templates]
                for path, data in templates.items():
                    oid = hashlib.sha1(
                        b"blob %d\0" % len(data) + data, usedforsecurity=False
                    ).hexdigest()
                    entries.append(dict(path=path, type="blob", mode="100644", sha=oid))
        self.rule = self.routes["branches/main/protection"]
        self.rule["branch_rule_id"] = "rule-1"
        native_routes(self)
        self.checks = self.routes[f"commits/{HEAD}/check-runs?filter=all"]
        self.statuses = self.routes[f"commits/{HEAD}/statuses"]
        self.reply = {}
        self.routes["actions/runs/900"] = dict(
            id=900,
            path=RECONCILE,
            repository=dict(id=self.context.repository_id),
            head_sha=BASE,
            head_branch="main",
            run_attempt=1,
            event="schedule",
        )
        self.uid = "abc12345-0000-4000-8000-123456789abc"
        self.pending = dict(
            status="pending",
            details=dict(
                uuid=self.uid,
                merge_action="direct_merge",
                merge_method="merge",
                expected_head_sha=HEAD,
                bypass_rules=False,
            ),
        )
        self.code = 202
        self.polls = []
        self.responses = []
        self.competing_attempt = False
        self.journal = []
        self.merge_setting = dict(
            databaseId=self.context.repository_id,
            nameWithOwner=self.context.repo,
            mergeCommitAllowed=True,
        )

    def send(
        self, token, method, endpoint, payload=None, etag=None, *, with_status=False
    ):
        assert token == "ghs_fixture"
        if endpoint == "graphql" and "mergeCommitAllowed" in payload["query"]:
            return dict(data=dict(repository=self.merge_setting)), None
        if endpoint.startswith(f"{self.prefix}/compare/"):
            return self.routes[endpoint[len(self.prefix) + 1 :]], None
        if endpoint.startswith(f"{self.prefix}/commits?sha="):
            return [dict(sha=BASE)], None
        if endpoint.startswith(f"{self.prefix}/commits/{BASE}/statuses?"):
            return deepcopy(self.journal), None
        if endpoint == f"{self.prefix}/statuses/{BASE}":
            status = dict(payload, id=50 + len(self.journal), creator=dict(id=41898282))
            self.journal.insert(0, status)
            return deepcopy(status), None
        if with_status:
            path = f"{self.prefix}/pulls/1/merge-async"
            if method == "GET":
                assert endpoint == f"{path}/{self.uid}"
                self.polls.append(endpoint)
                if self.responses:
                    return 200, self.responses.pop(0)
                return 200, dict(status="merged", details={"sha": LANDED}, **self.reply)
            assert endpoint == path and method == "PUT"
            assert payload == dict(
                sha=HEAD,
                merge_method="merge",
                merge_action="direct_merge",
                bypass_rules=False,
            )
            if self.code != 202:
                self.writes.append(payload)
                if self.reply.get("status") == "merged":
                    self.pr.update(merged=True, state="closed", merge_commit_sha=LANDED)
                return self.code, self.reply or self.pending
            try:
                self(
                    path.removesuffix("-async"),
                    dict(sha=HEAD, merge_method="merge"),
                    method="PUT",
                )
            finally:
                self.writes[-1] = payload
            return 202, self.pending
        if endpoint == f"{self.prefix}/statuses/{HEAD}":
            assert method == "POST" and payload["context"] in (
                ATTEMPT,
                "factorylight/async-1",
            )
            status = dict(payload, id=len(self.statuses) + 1, creator=dict(id=41898282))
            self.statuses.insert(0, status)
            if self.competing_attempt:
                self.statuses.append(dict(status, id=99))
            return deepcopy(status), None
        if endpoint == self.prefix:
            self.reads += 1
            if self.reads == 2:
                self.before()
        result = self(endpoint, payload, method=method)
        return result, None

    def run(self, run_id=900):
        api = actions_controller.Client(self.context, "ghs_fixture", run_id)
        return actions_controller.reconcile(api, 1)


@pytest.fixture
def remote(monkeypatch, request):
    server = ActionsRemote(getattr(request, "param", "merge"))
    monkeypatch.setattr(actions_controller.Client, "_send", staticmethod(server.send))
    monkeypatch.setattr(
        actions_rules, "protection", lambda api, branch, base: deepcopy(server.rule)
    )
    return server


@pytest.mark.parametrize(
    "change",
    [
        {},
        {"mergeCommitAllowed": False},
        {"mergeCommitAllowed": None},
        {"databaseId": -1},
        {"nameWithOwner": "other/project"},
    ],
)
def test_job_repository_visibility(remote, change):
    del remote.routes[""]["allow_merge_commit"]
    remote.merge_setting.update(change)
    row = remote.run()
    assert row["outcome"] == ("blocked" if change else "merged"), row
    assert len(remote.writes) == int(not change)


def test_explicit_merge_denial_is_final(remote):
    remote.routes[""]["allow_merge_commit"] = False
    assert remote.run()["outcome"] == "blocked"
    assert not remote.writes


def test_exact_landing(remote):
    result = remote.run()
    assert result["outcome"] == "merged", result
    assert result["landed"] == LANDED
    assert result["head"] == HEAD and result["base"] == BASE
    assert remote.writes == [
        dict(
            sha=HEAD,
            merge_method="merge",
            merge_action="direct_merge",
            bypass_rules=False,
        )
    ]
    assert result["uuid"] == remote.uid
    assert remote.merges == [1]
    assert result["receipt"] == remote.statuses[-1]["id"]
    assert remote.statuses[0]["target_url"] == (
        f"https://github.com/{remote.context.repo}/actions/runs/900"
    )


@pytest.mark.parametrize("remote", ["report"], indirect=True)
def test_report_policy_prevents_merge_job_writes(remote):
    assert remote.context.mode == "merge"
    result = remote.run()
    assert result["outcome"] == "eligible", result
    assert not remote.statuses and not remote.writes


@pytest.mark.parametrize(
    "case, outcome",
    [
        ("workflow base", "stale"),
        ("PR base", "stale"),
        ("required human", "human_review"),
        ("missing acceptance", "waiting"),
        ("failed acceptance", "failed"),
        ("outside scope", "human_review"),
        ("fork", "human_review"),
        ("untrusted author", "human_review"),
        ("disabled", "blocked"),
        ("missing proof", "blocked"),
    ],
)
def test_no_attempt_without_proof(remote, case, outcome):
    if case == "workflow base":
        remote.context = replace(remote.context, workflow_sha=HEAD)
    elif case == "PR base":
        remote.pr["base"]["sha"] = HEAD
    elif case == "required human":
        remote.rule["required_pull_request_reviews"][
            "required_approving_review_count"
        ] = 1
    elif case == "missing acceptance":
        remote.checks.update(total_count=0, check_runs=[])
    elif case == "failed acceptance":
        remote.checks["check_runs"][0]["conclusion"] = "failure"
    elif case == "outside scope":
        remote.files[0]["filename"] = "scripts/change.py"
    elif case == "fork":
        remote.pr["head"]["repo"]["id"] += 1
    elif case == "untrusted author":
        remote.pr["user"]["id"] += 1
    elif case == "disabled":
        remote.routes["actions/workflows/factorylight-reconcile.yml"]["state"] = (
            "disabled_manually"
        )
    elif case == "missing proof":
        del remote.routes["actions/runs/501"]
    result = remote.run()
    assert result["outcome"] == outcome, result
    assert not remote.statuses and not remote.writes


def test_revocation_on_refresh(remote):
    workflow = remote.routes["actions/workflows/factorylight-reconcile.yml"]
    remote.before = lambda: workflow.update(state="disabled_manually")
    result = remote.run()
    assert remote.reads >= 2 and not remote.statuses
    assert result["outcome"] == "blocked", result
    assert not remote.writes


def test_new_base_before_reservation(remote):
    remote.before = lambda: remote.routes[remote.branch]["commit"].update(sha=LANDED)
    assert remote.run()["outcome"] == "stale"
    assert not remote.statuses and not remote.writes


@pytest.mark.parametrize(
    "change", ["base", "hold", "disable", "native", "verifier", "attempt", "review"]
)
def test_final_revocation_after_reservation(remote, monkeypatch, change):
    reserve = actions_controller.Client.reserve

    def alter(api, record):
        receipt = reserve(api, record)
        if change == "base":
            remote.routes[remote.branch]["commit"].update(sha=LANDED)
        elif change == "hold":
            remote.pr["labels"].append({"name": "hold"})
        elif change in ("native", "verifier"):
            path = "ci.yml" if change == "native" else "factorylight-pr.yml"
            remote.routes["actions/workflows/" + path]["state"] = "disabled_manually"
        elif change == "attempt":
            remote.routes["actions/runs/501"]["run_attempt"] += 1
        elif change == "review":
            remote.rule["required_pull_request_reviews"][
                "required_approving_review_count"
            ] = 1
        else:
            remote.routes["actions/workflows/factorylight-reconcile.yml"]["state"] = (
                "disabled_manually"
            )
        return receipt

    monkeypatch.setattr(actions_controller.Client, "reserve", alter)
    assert remote.run()["outcome"] in ("blocked", "stale", "human_review", "waiting")
    assert len(remote.statuses) == 1 and not remote.writes


def test_competing_attempt_during_reservation(remote):
    remote.competing_attempt = True
    assert remote.run()["outcome"] == "uncertain"
    assert len(remote.statuses) == 2 and not remote.writes


@pytest.mark.parametrize(
    "case", ["id", "login", "type", "sha", "merged", "after", "before"]
)
def test_unknown_is_not_success(remote, case):
    if case in ("after", "before"):
        remote.loss = case
    elif case in ("sha", "merged"):
        remote.responses = [
            dict(status="merged", details=dict(sha=HEAD))
            if case == "sha"
            else dict(status="unknown", details={})
        ]
    else:
        remote.merger[case] = {"id": 77, "login": "other[bot]", "type": "User"}[case]
    result = remote.run()
    assert result["outcome"] == ("external" if case == "id" else "uncertain"), result
    assert len(remote.writes) == 1
    assert len(remote.statuses) == (1 if remote.loss else 2)
    if case == "before":
        assert not remote.merges
        assert remote.run(run_id=901)["outcome"] == "uncertain"
        assert len(remote.writes) == len(remote.statuses) == 1


@pytest.mark.parametrize(
    "code,state", [(200, "enqueued"), (200, "merged"), (409, "pending")]
)
def test_existing_request_is_not_ours(remote, code, state):
    remote.code = code
    if code == 200:
        remote.reply = dict(status=state, details=dict(sha=LANDED))
    row = remote.run()
    assert row["outcome"] == "external" and "landed" not in row and "uuid" not in row
    assert remote.run(901)["outcome"] != "merged"
    assert len(remote.writes) == 1 and len(remote.polls) == int(code == 409)


@pytest.mark.parametrize(
    "case",
    [
        "changed run",
        "missing ancestry",
        "valid ancestor",
        "interrupted",
        "pending mismatch",
    ],
)
def test_async_recheck(remote, case):
    if case == "pending mismatch":
        remote.pending["details"]["bypass_rules"] = True
        assert remote.run()["outcome"] == "uncertain"
        assert not remote.polls
        return
    remote.responses = [dict(status="unknown", details={})]
    assert remote.run()["outcome"] == "uncertain"
    if case == "changed run":
        remote.routes["actions/runs/900"]["path"] = ".github/workflows/other.yml"
    if case in ("missing ancestry", "valid ancestor"):
        tip = "f" * 40
        remote.routes[remote.branch]["commit"]["sha"] = tip
        remote.routes[f"compare/{LANDED}...{tip}?per_page=1"] = dict(
            status="ahead",
            merge_base_commit=dict(sha=LANDED if case == "valid ancestor" else BASE),
        )
    api = actions_controller.Client(remote.context, "ghs_fixture", 901)
    (row,) = actions_controller.recover_operations(api)
    assert row["outcome"] == (
        "merged" if case in ("valid ancestor", "interrupted") else "uncertain"
    )
    assert len(remote.writes) == 1


def test_lost_reply_follows_original_head(remote):
    remote.loss = "after"
    assert remote.run()["outcome"] == "uncertain"
    remote.pr["head"]["sha"] = "d" * 40
    api = actions_controller.Client(remote.context, "ghs_fixture", 901)
    (row,) = actions_controller.recover_operations(api)
    assert row["head"] == HEAD and row["outcome"] == "uncertain"
    assert not remote.polls and len(remote.writes) == 1


def test_stop_round_on_pending(remote, monkeypatch):
    api = actions_controller.Client(remote.context, "ghs_fixture", 900)
    remote.peers[2] = remote
    remote.responses = [remote.pending] * 4
    monkeypatch.setattr(actions_controller.time, "sleep", lambda n: None)
    (row,) = actions_controller.sweep(api)
    assert row["outcome"] == "waiting" and row["uuid"] == remote.uid
    assert len(remote.writes) == 1


def test_resume_closed(remote, monkeypatch):
    delays = []
    monkeypatch.setattr(actions_controller.time, "sleep", delays.append)
    remote.responses = [remote.pending] * 4
    assert remote.run()["outcome"] == "waiting"
    assert delays == [1, 2, 4]
    api = actions_controller.Client(remote.context, "ghs_fixture", 901)
    report = actions_controller.Client(
        replace(remote.context, mode="report"), "ghs_fixture", 902
    )
    assert actions_controller.recover_operations(report)[0]["outcome"] == "waiting"
    assert len(remote.polls) == 4 and len(remote.journal) == 1
    remote.statuses[0]["creator"]["id"] = 9
    assert actions_controller.recover_operations(api)[0]["outcome"] == "uncertain"
    remote.statuses[0]["creator"]["id"] = 41898282
    (row,) = actions_controller.recover_operations(api)
    assert row["outcome"] == "merged" and row["uuid"] == remote.uid
    assert len(remote.writes) == 1 and len(remote.polls) == 5
    assert actions_controller.recover_operations(api) == []
    assert len(remote.polls) == 5


@pytest.mark.parametrize(
    "state,expected",
    [("failed", "failed"), ("enqueued", "uncertain"), ("unexpected", "uncertain")],
)
def test_result_status(remote, state, expected):
    remote.responses = [dict(status=state, details={})]
    assert remote.run()["outcome"] == expected


@pytest.mark.parametrize("case", ["absent", "stack"])
def test_graphql_stack(remote, case):
    if case == "absent":
        del remote.review["stack"]
    else:
        remote.review["stack"] = dict(id="abc")
    assert remote.run()["outcome"] in ("human_review", "blocked")
    assert not remote.writes


def test_stack(remote):
    remote.pr["stack"] = {"size": 2}
    assert remote.run()["outcome"] == "human_review"
    assert not remote.writes


def native_routes(remote):
    routes = remote.routes
    required = routes["branches/main/protection"]["required_status_checks"]
    required["checks"][1]["app_id"] = 15368
    check = routes[f"commits/{HEAD}/check-runs?filter=all"]["check_runs"][1]
    check["app"]["id"] = 15368
    path = ".github/workflows/ci.yml"
    routes["actions/workflows/ci.yml"] = dict(path=path, state="active", id=44)
    run = dict(
        routes["actions/runs/501"],
        id=502,
        check_suite_id=311,
        workflow_id=44,
        path=path,
        referenced_workflows=[],
    )
    routes["actions/runs/502"] = run
    routes["actions/runs?check_suite_id=311"] = dict(
        total_count=1, workflow_runs=[deepcopy(run)]
    )
    job = dict(
        routes["actions/runs/501/attempts/2/jobs"]["jobs"][0],
        id=803,
        name="Application CI",
        run_id=502,
        check_run_url=f"https://api.github.com/repos/{remote.context.repo}/check-runs/663",
    )
    jobs = [job, dict(job, id=804, name="other", check_run_url="other")]
    routes["actions/runs/502/attempts/2/jobs"] = dict(total_count=2, jobs=jobs)


@pytest.mark.parametrize(
    "change",
    [
        {"workflow_id": 42},
        {"path": ".github/workflows/other.yml"},
        {"event": "push"},
        {"check_suite_id": 310},
        {"head_sha": BASE},
        {"pull_requests": []},
        {"run_attempt": 3},
        {"conclusion": "failure"},
    ],
)
def test_native_run_drift(remote, change):
    remote.routes["actions/runs/502"].update(change)
    assert remote.run()["outcome"] != "merged"
    assert not remote.writes


@pytest.mark.parametrize(
    "change",
    [
        {"name": "other"},
        {"run_id": 501},
        {"run_attempt": 1},
        {"check_run_url": "wrong"},
        {"head_sha": BASE},
        {"conclusion": "skipped"},
    ],
)
def test_native_job_drift(remote, change):
    remote.routes["actions/runs/502/attempts/2/jobs"]["jobs"][0].update(change)
    assert remote.run()["outcome"] != "merged"
    assert not remote.writes
