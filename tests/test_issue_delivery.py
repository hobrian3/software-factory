import json
import shutil

import pytest

from software_factory import issue_delivery as delivery
from software_factory.workspace import git


class Remote:
    def __init__(self, repo):
        self.repo = repo
        self.base = git(repo, "rev-parse", "HEAD").decode().strip()
        self.number = 1
        self.pr = None
        self.merges = []
        self.pulls = []
        self.green = False
        self.issue = dict(
            id=81,
            number=1,
            state="open",
            title="First",
            body="PRIVATE_REQUEST",
            updated_at="1",
            labels=[dict(name="factory")],
        )

    def api(self, endpoint, payload=None, *, host, method="POST"):
        assert host == "github.com"
        if endpoint == "graphql" and "lastEditedAt" in payload["query"]:
            return dict(
                data=dict(
                    repository=dict(
                        issue=dict(
                            databaseId=self.issue["id"],
                            title=self.issue["title"],
                            body=self.issue["body"],
                            lastEditedAt=None,
                        )
                    )
                )
            )
        if endpoint == "graphql":
            return {
                "data": {
                    "repository": {
                        "pullRequest": dict(
                            headRefOid=self.commit,
                            baseRefOid=self.base,
                            reviewDecision=None,
                            reviewThreads=dict(
                                nodes=[], pageInfo=dict(hasNextPage=False)
                            ),
                        )
                    }
                }
            }
        assert endpoint.startswith("repos/sample/project")
        route = endpoint.removeprefix("repos/sample/project").lstrip("/")
        if not route:
            return dict(
                id=99,
                full_name="sample/project",
                default_branch="trunk",
                archived=False,
                has_issues=True,
                permissions=dict(push=True),
            )
        if route.startswith("issues?"):
            return [self.issue]
        if route.endswith("/events?per_page=100"):
            return [
                dict(
                    event="labeled",
                    label=dict(name="factory"),
                    actor=dict(login="maintainer"),
                    created_at="2",
                )
            ]
        if route.startswith("issues/"):
            return self.issue
        if route == "git/ref/heads/trunk":
            return dict(object=dict(sha=self.base))
        if route.startswith("pulls?"):
            return (
                [self.pr]
                if self.pr and self.pr["head"]["ref"] in route.replace("%2F", "/")
                else []
            )
        if route.startswith("git/matching-refs/"):
            return []
        if route.startswith("git/commits/"):
            if route.endswith(getattr(self, "commit", "-")):
                return dict(
                    tree=dict(sha=self.tree), parents=[dict(sha=self.pr["base"]["sha"])]
                )
            return dict(tree=dict(sha=self.base))
        if route == "git/trees":
            for edit in payload["tree"]:
                (self.repo / edit["path"]).write_text(edit["content"])
            git(self.repo, "add", ".")
            self.tree = git(self.repo, "write-tree").decode().strip()
            return dict(sha=self.tree)
        if route == "git/commits":
            git(
                self.repo,
                "-c",
                "user.name=fixture",
                "-c",
                "user.email=test@example.invalid",
                "commit",
                "-qm",
                "proposed",
            )
            self.commit = git(self.repo, "rev-parse", "HEAD").decode().strip()
            return dict(
                sha=self.commit, tree=dict(sha=self.tree), parents=[dict(sha=self.base)]
            )
        if route == "git/refs" or route.startswith("git/ref/heads/"):
            return dict(object=dict(sha=self.commit))
        if route == "pulls":
            assert f"Closes #{self.number}" in payload["body"]
            assert "PRIVATE" not in json.dumps(payload)
            repository = dict(id=99, full_name="sample/project")
            self.pr = dict(
                number=100 + self.number,
                body=payload["body"],
                head=dict(sha=self.commit, ref=payload["head"], repo=repository),
                base=dict(sha=self.base, ref="trunk", repo=repository),
                draft=False,
                state="open",
                merged=False,
                labels=[],
                mergeable=True,
                mergeable_state="clean",
            )
            self.pulls.append(self.pr)
            return self.pr
        if route.endswith("/merge"):
            assert method == "PUT" and payload["sha"] == self.commit
            self.merges.append(self.commit)
            self.base = self.commit
            self.pr.update(merged=True, merge_commit_sha=self.commit)
            return dict(merged=True, sha=self.commit)
        if route.startswith("pulls/"):
            return self.pr
        if route.endswith("/protection"):
            return dict(
                enforce_admins=dict(enabled=True),
                required_pull_request_reviews=None,
                required_status_checks=dict(
                    strict=True,
                    contexts=["verify"],
                    checks=[dict(context="verify", app_id=44)],
                ),
            )
        if route.startswith("rules/"):
            return []
        if route.startswith("commits/") and getattr(self, "no_checks", False):
            return dict(total_count=0, check_runs=[])
        if route.startswith("commits/"):
            return dict(
                total_count=1,
                check_runs=[
                    dict(
                        name="verify",
                        app=dict(id=44),
                        head_sha=self.commit,
                        status="completed" if self.green else "queued",
                        conclusion="success",
                    )
                ],
            )
        raise AssertionError(route)


@pytest.mark.docker
@pytest.mark.parametrize(
    "loss", ["none", "pulls", "merge", "review", "draft", "stale", "edit"]
)
def test_issue_cycle(factory, repo, example, tmp_path, monkeypatch, loss):
    original = git(repo, "rev-parse", "HEAD")
    git(repo, "remote", "add", "origin", "https://github.com/sample/project")
    remote = Remote(shutil.copytree(repo, tmp_path / "remote"))
    lost = []

    def api(endpoint, payload=None, **kwargs):
        result = remote.api(endpoint, payload, **kwargs)
        if payload and endpoint.endswith("/" + loss) and not lost:
            lost.append(endpoint)
            raise ValueError("lost response")
        return result

    monkeypatch.setattr(delivery.github, "api", api)
    monkeypatch.setattr(delivery.updates, "offline", lambda: False)

    def refresh(root, p, sha):
        root.mkdir(parents=True, exist_ok=True)
        git(root, "init", "-q")
        git(root, "fetch", str(remote.repo), sha)
        git(root, "update-ref", "refs/heads/bases/" + sha, sha)

    monkeypatch.setattr(delivery, "fetch", refresh)
    setup = json.loads(factory("issues", "setup", "--repo", repo))
    profile = tmp_path / "verification.toml"
    profile.write_text(
        'image="python:3.12-slim"\ncommand=["python","-B","processor.py"]\ntests="acceptance.py"\n'
    )
    profile.chmod(0o600)
    tests = tmp_path / "acceptance.py"
    tests.write_text("def test_value(execute):\n    assert execute(None) == 1\n")
    next_profile = tmp_path / "second.toml"
    next_profile.write_text(profile.read_text().replace("acceptance.py", "second.py"))
    next_profile.chmod(0o600)
    (tmp_path / "second.py").write_text(
        "def test_value(execute):\n    assert execute(None) == 2\n"
    )
    tests.chmod(0o600)
    (tmp_path / "second.py").chmod(0o600)
    policy = tmp_path / "private.toml"
    policy.write_text(
        "".join(
            f"{k} = {json.dumps(v)}\n"
            for k, v in dict(
                **setup,
                verification=str(profile),
                allowed_paths=["processor.py"],
                acceptance_criteria=["Return the requested value"],
                maintainers=["maintainer"],
                execute=True,
                publish=True,
                merge=loss != "review",
                checks=["verify"],
            ).items()
        )
    )
    policy.write_text(policy.read_text() + f'[profiles]\n82 = "{next_profile}"\n')
    policy.chmod(0o600)
    answers = iter([0, 1, 2])

    def fake(self, prompt, contract, timeout):
        if contract == delivery.Plan:
            value = dict(
                decision="implement", summary="Fix processor", paths=["processor.py"]
            )
        elif contract.__name__ == "Proposal":
            value = dict(
                summary="Fix",
                files=[dict(path="processor.py", content=f"print({next(answers)})\n")],
            )
        else:
            value = dict(
                schema_version=1, verdict="passed", summary="Checked", findings=[]
            )
        return json.dumps(value).encode()

    monkeypatch.setattr(delivery.CodexSession, "invoke", fake)
    from software_factory.agents import Codex

    monkeypatch.setattr(Codex, "version", property(lambda self: "fixture"))
    cmd = ("issues", "run", "--repo", repo, "--policy", policy)
    assert json.loads(factory(*cmd, "--dry-run"))["mode"] == "preview"
    if loss == "none":
        remote.no_checks = True
    factory(*cmd)

    def current():
        return json.loads(factory("issues", "list", "--repo", repo))[-1]

    first = current()
    if loss == "pulls":
        assert first["phase"] == "publication_uncertain"
        factory(*cmd)
        first = current()
    if loss == "review":
        assert first["phase"] == "held" and not remote.pr["draft"]
        assert "human review" in first["reason"]
        return
    assert first["phase"] == "pending", first
    assert len(json.loads(factory("inspect", first["run"]))["attempts"]) == 2
    if loss == "none":
        assert first["reason"] == "Waiting for required check"
        other = tmp_path / "other.toml"
        other.write_text(policy.read_text().replace("merge = true", "merge = false"))
        other.chmod(0o600)
        factory("issues", "run", "--repo", repo, "--policy", other)
        assert current()["phase"] == "pending"
        remote.no_checks = False
        factory(*cmd)
        assert current()["reason"] == "CI pending"
        remote.green = True
        remote.pr["mergeable"] = None
        factory(*cmd)
        assert (
            current()["reason"] == "Waiting for GitHub mergeability"
            and not remote.merges
        )
        remote.pr["mergeable"] = True
    remote.green = True
    if loss == "draft":
        remote.pr["draft"] = True
    if loss == "edit":
        remote.issue["body"] = "New request"
    if loss == "stale":
        remote.base = "f" * 40
        git(remote.repo, "update-ref", "refs/heads/new", remote.commit)
        monkeypatch.setattr(delivery, "fetch", lambda *_: None)
    factory(*cmd)
    if loss in ("draft", "edit", "stale"):
        assert current()["phase"] == "held" and not remote.merges
        return
    if loss == "merge":
        assert current()["phase"] == "merge_uncertain"
        factory(*cmd)
    assert current()["phase"] == "merged"
    factory(*cmd)
    assert len(remote.merges) == 1
    remote.number = 2
    remote.issue.update(id=82, number=2, title="Second")

    factory(*cmd)
    second = current()
    assert second["phase"] == "merged", second
    report = json.loads(factory("inspect", second["run"]))
    assert report["base_commit"] == remote.merges[0]
    assert len(remote.pulls) == len(remote.merges) == 2
    assert git(repo, "rev-parse", "HEAD") == original
    assert not git(repo, "status", "--porcelain")
    monkeypatch.setenv("FACTORY_OFFLINE", "1")
    for row in (first, second):
        assert json.loads(factory("replay", row["run"]))["matches"]


@pytest.mark.parametrize(
    "case",
    [
        "missing_rules",
        "missing_check",
        "wrong_app",
        "failed",
        "missing_review",
        "unresolved",
        "queue",
        "hold",
        "unknown_protection",
        "head",
    ],
)
def test_merge_gate_requires_complete_evidence(repo, monkeypatch, case):
    from types import SimpleNamespace

    remote = Remote(repo)
    remote.commit = "a" * 40
    remote.green = True
    p = SimpleNamespace(
        repository_id=99,
        host="github.com",
        target="sample/project",
        base="trunk",
        checks=["verify"],
        merge=True,
    )
    d = dict(head=remote.commit, base=remote.base, pr=23)
    pr = dict(
        number=23,
        head=dict(sha=remote.commit, repo=dict(id=99)),
        base=dict(sha=remote.base, ref="trunk", repo=dict(id=99)),
        state="open",
        draft=False,
        labels=[],
        mergeable=True,
        mergeable_state="clean",
    )
    if case == "hold":
        pr["labels"] = [dict(name="hold")]
    if case == "head":
        pr["head"]["sha"] = "b" * 40

    def api(endpoint, payload=None, **kwargs):
        result = remote.api(endpoint, payload, **kwargs)
        if endpoint.endswith("/protection"):
            if case == "missing_check":
                result["required_status_checks"]["checks"].append(
                    dict(context="absent", app_id=25)
                )
            if case == "unknown_protection":
                del result["required_pull_request_reviews"]
        if "rules/branches/" in endpoint:
            if case == "missing_rules":
                return None
            if case == "queue":
                return [{"type": "merge_queue"}]
        if "check-runs?" in endpoint:
            if case == "wrong_app":
                result["check_runs"][0]["app"]["id"] = 45
            if case == "failed":
                result["check_runs"][0]["conclusion"] = "failure"
        if endpoint == "graphql":
            review = result["data"]["repository"]["pullRequest"]
            if case == "missing_review":
                review["reviewDecision"] = "REVIEW_REQUIRED"
            if case == "unresolved":
                review["reviewThreads"]["nodes"] = [{"isResolved": False}]
        return result

    monkeypatch.setattr(delivery.github, "api", api)
    with pytest.raises(delivery.Hold):
        delivery.checks(p, d, pr)


@pytest.mark.docker
def test_parallel_conflicts_and_combined_regression(
    factory, repo, tmp_path, monkeypatch
):
    import os
    import sys

    for name in ("left", "right"):
        (repo / f"{name}.py").write_text("value=0\n")
    (repo / "processor.py").write_text(
        "import left,right\nprint(left.value+right.value)\n"
    )
    git(repo, "add", ".")
    git(
        repo,
        "-c",
        "user.name=fixture",
        "-c",
        "user.email=fixture@example.invalid",
        "commit",
        "-qm",
        "sum",
    )
    original = git(repo, "rev-parse", "HEAD")
    git(repo, "remote", "add", "origin", "https://github.com/sample/project")
    remote = Remote(shutil.copytree(repo, tmp_path / "remote"))
    remote.green = True
    issues = [
        dict(remote.issue, number=i, id=80 + i, title=name)
        for i, name in enumerate(["left", "right", "left"], 1)
    ]

    def api(endpoint, payload=None, **options):
        if "/issues?" in endpoint:
            return issues
        if "/issues/" in endpoint:
            remote.issue = issues[int(endpoint.split("/issues/")[1].split("/")[0]) - 1]
        return remote.api(endpoint, payload, **options)

    monkeypatch.setattr(delivery.github, "api", api)
    monkeypatch.setattr(delivery.updates, "offline", lambda: False)

    def refresh(root, p, sha):
        root.mkdir(parents=True, exist_ok=True)
        git(root, "init", "-q")
        git(root, "fetch", str(remote.repo), sha)
        git(root, "update-ref", "refs/heads/bases/" + sha, sha)

    monkeypatch.setattr(delivery, "fetch", refresh)

    def planner(p, issue):
        return delivery.Plan(
            decision="implement",
            summary="Set component",
            paths=[issue["title"] + ".py"],
        )

    monkeypatch.setattr(delivery, "plan", planner)
    provider = tmp_path / "codex"
    provider.write_text(
        f"#!{sys.executable}\n"
        + r"""
import json,sys,time
from pathlib import Path
if "--version" in sys.argv:
    print("fixture")
    sys.exit()
root=Path(__file__).parent
prompt=sys.stdin.read()
schema=json.loads(Path(sys.argv[sys.argv.index("--output-schema")+1]).read_text())
if schema["title"]=="Proposal":
    task=json.loads(prompt.split("\n")[-1])["task"]
    key=task["id"].split("-")[-1]
    path=task["allowed_paths"][0]
    (root/key).write_text(str(time.monotonic_ns()))
    deadline=time.monotonic()+25
    while not all((root/k).exists() for k in ["81","82"]):
        if time.monotonic()>deadline:
            raise TimeoutError("barrier")
        time.sleep(.05)
    value=dict(summary="component",files=[dict(path=path,content="value=1\n")])
else:
    value=dict(schema_version=1,verdict="passed",summary="Checked",findings=[])
Path(sys.argv[sys.argv.index("-o")+1]).write_text(json.dumps(value))
"""
    )
    provider.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    profile = tmp_path / "verification.toml"
    profile.write_text(
        'image="python:3.12-slim"\ncommand=["python","-B","processor.py"]\ntests="acceptance.py"\n'
    )
    profile.chmod(0o600)
    (tmp_path / "acceptance.py").write_text(
        "def test_value(execute):\n    assert execute(None) == 1\n"
    )
    (tmp_path / "acceptance.py").chmod(0o600)
    policy = tmp_path / "policy.toml"
    config = json.loads(factory("issues", "setup", "--repo", repo))
    config.update(
        verification=str(profile),
        allowed_paths=["left.py", "right.py"],
        acceptance_criteria=["Exactly one component enabled"],
        maintainers=["maintainer"],
        execute=True,
        publish=True,
        merge=True,
        checks=["verify"],
        jobs=2,
        batch=3,
    )
    policy.write_text("".join(f"{k} = {json.dumps(v)}\n" for k, v in config.items()))
    policy.chmod(0o600)
    from contextlib import closing

    from software_factory.artifacts import Run, connect

    with closing(connect(tmp_path / "state")) as db:
        unrelated = Run(tmp_path / "state", db)
        unrelated.transition("queued")
    factory("issues", "run", "--repo", repo, "--policy", policy)
    listed = json.loads(factory("issues", "list", "--repo", repo))
    assert [d["phase"] for d in listed] == ["merged", "held", "held"], listed
    assert "Base advanced" in listed[1]["reason"]
    assert len(remote.merges) == 1
    reports = [json.loads(factory("inspect", d["run"])) for d in listed]
    assert all(
        r["status"] == "passed" and r["base_commit"] == original.decode().strip()
        for r in reports
    )
    assert reports[2]["started"] >= reports[0]["finished"]
    assert len({r["candidate_sha256"] for r in reports}) == 2
    assert json.loads(factory("inspect", unrelated.path.name))["status"] == "queued"
    assert git(repo, "rev-parse", "HEAD") == original and not git(
        repo, "status", "--porcelain"
    )
    (remote.repo / "right.py").write_text("value=1\n")
    task = tmp_path / "combined.toml"
    task.write_text(
        'id="combined"\ntitle="Combined"\ndescription="Combined check"\nallowed_paths=["right.py"]\nacceptance_criteria=["Exactly one component enabled"]\n'
    )
    result = json.loads(
        factory(
            "verify",
            "--repo",
            remote.repo,
            "--task",
            task,
            "--verification",
            profile,
            "--json",
            code=1,
        )
    )
    assert result["status"] == "failed"


def test_grant_scope_and_competing_watcher(factory, repo, tmp_path, monkeypatch):
    import fcntl

    from software_factory import observations

    git(repo, "remote", "add", "origin", "https://github.com/sample/project")
    remote = Remote(repo)
    monkeypatch.setattr(delivery.github, "api", remote.api)
    monkeypatch.setattr(delivery.updates, "offline", lambda: False)
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "--detach", str(linked), "HEAD")
    profile = tmp_path / "verify.toml"
    profile.write_text(
        'image="python:3.12-slim"\ncommand=["python","processor.py"]\ntests="test.py"\n'
    )
    profile.chmod(0o600)
    (tmp_path / "test.py").write_text("def test_control(): pass\n")
    config = json.loads(factory("issues", "setup", "--repo", repo))
    config.update(
        verification=str(profile),
        allowed_paths=["processor.py"],
        acceptance_criteria=["Contract"],
    )
    (tmp_path / "test.py").chmod(0o600)
    policy = tmp_path / "grant.toml"
    policy.write_text("".join(f"{k} = {json.dumps(v)}\n" for k, v in config.items()))
    policy.chmod(0o600)
    args = ("issues", "run", "--policy", policy, "--dry-run", "--repo")
    assert json.loads(factory(*args, linked))["mode"] == "preview"
    lock = (
        tmp_path / "state" / (observations.digest(("github.com", 99)) + ".issues.lock")
    )
    with lock.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        factory(*args, repo, code=2)
    unsafe = linked / "grant.toml"
    shutil.copy(policy, unsafe)
    factory("issues", "run", "--policy", unsafe, "--dry-run", "--repo", repo, code=2)
    git(repo, "remote", "set-url", "origin", "https://github.com/sample/another")
    factory(*args, repo, code=2)
    git(repo, "remote", "set-url", "origin", "https://github.com/sample/project")
    monkeypatch.setenv("FACTORY_HOME", str(tmp_path / "another"))
    factory(*args, repo, code=2)
    monkeypatch.setenv("FACTORY_HOME", str(tmp_path / "state"))
    policy.unlink()
    factory(*args, repo, code=2)


def test_running_claim_survives_busy_coordinator(tmp_path):
    from contextlib import closing

    from software_factory.artifacts import Run, connect

    with closing(connect(tmp_path)) as db:
        delivery.schema(db)
        run = Run(tmp_path, db)
        run.transition("running")
        key = ("github.com", 99, 81)
        with db:
            db.execute(
                "INSERT INTO issue_deliveries(host,repository,issue,run,phase) VALUES(?,?,?,?,'queued')",
                (*key, run.path.name),
            )
        delivery.integrate(db, tmp_path, None, None, None, key)
        assert delivery.status(db, key)["phase"] == "queued"


def test_cached_permission_never_expands_restored_grant(monkeypatch):
    from types import SimpleNamespace

    active = SimpleNamespace(execute=True, publish=True, merge=False)
    stale = SimpleNamespace(execute=True, publish=True, merge=True)
    row = dict(issue=3, grant_hash="saved")
    monkeypatch.setattr(delivery, "load", lambda *_: (active, "saved"))
    monkeypatch.setattr(delivery.updates, "offline", lambda: False)
    assert delivery.same_grant(None, None, None, active, row)
    with pytest.raises(delivery.Hold, match="Policy or verification changed"):
        delivery.validate(None, None, None, stale, row, writing=True)


@pytest.mark.parametrize(
    "change", ["closed", "hold", "unlabeled", "transfer", "edited", "push", "offline"]
)
def test_action_revalidates_current_authority(repo, monkeypatch, change):
    from types import SimpleNamespace

    remote = Remote(repo)
    issue = remote.issue
    digest = delivery.revision(issue)
    row = dict(
        issue=81, number=1, revision=digest, grant_hash="saved", base=remote.base
    )
    grant = SimpleNamespace(
        host="github.com",
        target="sample/project",
        repository_id=99,
        base="trunk",
        execute=True,
        publish=True,
        approvals={"81": digest},
    )
    monkeypatch.setattr(delivery, "load", lambda *_: (grant, "saved"))
    monkeypatch.setattr(delivery.updates, "offline", lambda: change == "offline")
    if change == "closed":
        issue["state"] = "closed"
    if change == "hold":
        issue["labels"].append({"name": "hold"})
    if change == "unlabeled":
        issue["labels"].clear()
    if change == "transfer":
        issue["id"] = 888
    if change == "edited":
        issue["title"] = "Edited"

    def api(endpoint, payload=None, **kwargs):
        assert payload is None
        result = remote.api(endpoint, payload, **kwargs)
        if change == "push" and endpoint == "repos/sample/project":
            result["permissions"]["push"] = False
        return result

    monkeypatch.setattr(delivery.github, "api", api)
    with pytest.raises(delivery.Hold):
        delivery.validate(repo, None, None, grant, row, writing=True)


def test_out_of_scope_plan_cannot_reserve_run():
    from types import SimpleNamespace

    proposal = delivery.Plan(
        decision="implement", summary="Unauthorized", paths=["other.py"]
    )
    with pytest.raises(delivery.Hold, match="clarification"):
        delivery.enqueue(
            None,
            None,
            None,
            None,
            None,
            SimpleNamespace(allowed_paths=["main.py"]),
            None,
            None,
            proposal,
        )
