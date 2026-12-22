import hashlib
import json
import sqlite3
from types import SimpleNamespace

import pytest

from software_factory.maintenance import candidate, inspect_revision, rules, schedule
from software_factory.workspace import git


def commit(repo):
    git(repo, "add", ".")
    git(
        repo,
        "-c",
        "user.name=fixture",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-qm",
        "test",
    )
    return git(repo, "rev-parse", "HEAD").decode().strip()


def configure(repo):
    f = repo / rules.CONFIG
    f.parent.mkdir(exist_ok=True)
    f.write_text("""version=1
enforce=["DOC_DEFAULT"]
[[interfaces]]
source="processor.py"
symbol="run"
guide="Guide.md"
command="demo run"
""")
    (repo / "processor.py").write_text("def run(limit=1): pass\nprint(0)\n")
    (repo / "Guide.md").write_text("`demo run`\n| `demo run --limit` | `1` |\n")
    commit(repo)
    return hashlib.sha256(f.read_bytes()).hexdigest()


def test_default_and_base_policy(factory, repo):
    digest = configure(repo)
    base = git(repo, "rev-parse", "HEAD").decode().strip()
    (repo / "processor.py").write_text("def run(limit=2): pass\n")
    (repo / "README.md").write_text("Cosmetic")
    (repo / rules.CONFIG).write_text("version=1")
    head = commit(repo)
    args = ["maintenance", "check", "--repo", repo, "--json", "--base", base, "--head"]
    for _ in range(2):
        report = json.loads(factory(*args, head, code=1))
        assert (
            report["policy"] == digest and report["documentation"] == "update_required"
        )
        assert {"DOC_DEFAULT", "DOC_GUIDE"} <= {i["rule"] for i in report["findings"]}
    assert json.loads(factory(*args, "f" * 40, code=2))["status"] == "unverified"
    result = {"status": "passed"}
    candidate(repo, base, ["owner", digest], result)
    assert result["status"] == "failed" and "Guide.md" in result["output"]
    (repo / "Guide.md").write_text("`demo run`\n| `demo run --limit` | `2` |\n")
    assert json.loads(factory(*args, commit(repo)))["documentation"] == "updated"
    assert (
        json.loads(factory("maintenance", "status", "--repo", repo, "--json"))[
            "pending"
        ]
        == 0
    )


def test_existing_debt(repo):
    configure(repo)
    path = repo / "processor.py"
    path.write_text("def run(limit=1):\n" + "    if limit: pass\n" * 11)
    base = commit(repo)
    path.write_text(path.read_text() + "    return limit\n")
    result = inspect_revision(repo, commit(repo), base)
    assert result["documentation"] == "unaffected"
    assert result["findings"][0]["change"] == "pre_existing"
    path.write_text(path.read_text() + "    if limit: pass\n")
    item = inspect_revision(repo, commit(repo), base)["findings"][0]
    assert (
        item["change"] == "worsened"
        and item["after"]["branches"] == item["before"]["branches"] + 1
    )


def test_static_examples():
    policy = rules.Policy(
        version=1,
        interfaces=[
            dict(source="a.py", symbol="Options", guide="g.md", settings=["jobs"]),
            dict(source="a.py", symbol="run", command="tool run", guide="g.md"),
        ],
    )
    files = {
        "a.py": "class Options:\n jobs: int = 1\ndef run(): pass",
        "g.md": "[bad](#missing)\n`tool run`\n`tool run --gone`\n```toml Options\nold=2\n```\n",
    }
    issues, *_ = rules.analyze(files, set(), policy)
    assert {i[0] for i in issues} == {
        "DOC_CONFIG",
        "DOC_DEFAULT",
        "DOC_OPTION",
        "DOC_LINK",
    }
    with pytest.raises(ValueError):
        rules.Policy(version=1, enforce=["PY_BRANCH"])


def grant():
    return SimpleNamespace(
        host="github.com",
        target="fixture/demo",
        checkout="a",
        repository_id=1,
        base="main",
        maintenance_sha256="policy",
    )


def test_checkpoint_and_cooldown():
    db = sqlite3.connect(":memory:")
    p = grant()
    ids = set()
    scans = []

    def scan(sha):
        assert not db.in_transaction
        scans.append(sha)
        return dict(
            repository=p.checkout,
            head=sha,
            status="reported",
            policy="policy",
            findings=[],
        )

    def tick(now=1):
        return schedule.tick(db, p, lambda _: ("head", ids.copy()), scan, lambda: now)

    assert tick() == "below_threshold"
    ids.update(map(str, range(19)))
    assert tick() == tick() == "below_threshold"
    assert schedule.summary(db, "a")["pending"] == 19
    ids.add("19")
    assert tick() == "completed"
    ids.update(map(str, range(20, 43)))
    assert tick(3 * 86400) == "cooldown"
    assert schedule.summary(db, "a")["pending"] == 23
    p.checkout = "b"
    p.repository_id = 2
    assert tick() == "below_threshold" and not schedule.summary(db, "b")["pending"]
    p.checkout = "a"
    p.repository_id = 1
    assert tick(schedule.WEEK + 1) == "completed" and len(scans) == 2
    assert not schedule.summary(db, "a")["pending"]


def test_history(monkeypatch):
    pages = []

    def api(endpoint, payload, host):
        cursor = payload["variables"]["cursor"]
        pages.append(cursor)
        return dict(
            data=dict(
                repository=dict(
                    databaseId=1,
                    defaultBranchRef=dict(name="main", target=dict(oid="a" * 40)),
                    pullRequests=dict(
                        totalCount=2,
                        nodes=[
                            dict(id=cursor or "first", merged=True, baseRefName="main")
                        ],
                        pageInfo=dict(hasNextPage=not cursor, endCursor="second"),
                    ),
                )
            )
        )

    monkeypatch.setattr(schedule.github, "api", api)
    assert schedule.history(grant())[1] == {"first", "second"} and pages == [
        None,
        "second",
    ]
    monkeypatch.setattr(
        schedule.github,
        "api",
        lambda *a, **kw: {**api(*a, **kw), "errors": ["partial"]},
    )
    with pytest.raises(ValueError):
        schedule.history(grant())


def test_interruption_and_competing_poll(repo, monkeypatch):
    from contextlib import closing

    from software_factory import observations

    p = grant()
    p.execute = False
    p.maintenance_sha256 = configure(repo)
    sha = git(repo, "rev-parse", "HEAD").decode().strip()
    ids = set()
    monkeypatch.setattr(schedule, "history", lambda _: (sha, ids.copy()))

    def poll():
        return schedule.poll(repo, p, sha)

    assert schedule.poll(repo, p, "0" * 40) == "incomplete_history"
    assert poll() == "below_threshold"

    def incomplete(_):
        raise ValueError

    monkeypatch.setattr(schedule, "history", incomplete)
    assert poll() == "incomplete_history"
    monkeypatch.setattr(schedule, "history", lambda _: (sha, ids.copy()))
    ids.update(map(str, range(20)))
    original = rules.compare

    def interrupt(*args):
        assert poll() == "busy"
        raise KeyboardInterrupt

    monkeypatch.setattr(rules, "compare", interrupt)
    with pytest.raises(KeyboardInterrupt):
        poll()

    def complete(*args):
        ids.add("late")
        assert poll() == "busy"
        return original(*args)

    monkeypatch.setattr(rules, "compare", complete)
    assert poll() == "completed" and poll() == "below_threshold"
    with closing(schedule.connect(observations.home())) as db:
        assert schedule.summary(db, "a")["pending"] == 1
        assert db.execute("SELECT count(*) FROM maintenance_reports").fetchone() == (1,)


def test_incomplete_analysis(repo):
    configure(repo)
    base = git(repo, "rev-parse", "HEAD").decode().strip()
    (repo / "bad.py").write_text("def ()")
    assert inspect_revision(repo, commit(repo), base)["status"] == "unverified"


def test_unrelated_inherited_link(repo):
    configure(repo)
    policy = repo / rules.CONFIG
    policy.write_text(policy.read_text().replace("DOC_DEFAULT", "DOC_LINK"))
    guide = repo / "Guide.md"
    guide.write_text(guide.read_text() + "[inherited](absent.md)\n")
    base = commit(repo)
    guide.write_text(guide.read_text().replace("`1`", "`2`"))
    (repo / "processor.py").write_text("def run(limit=2): pass\n")
    result = inspect_revision(repo, commit(repo), base)
    assert result["status"] == "reported" and result["documentation"] == "updated"
    assert [(i["rule"], i["change"]) for i in result["findings"]] == [
        ("DOC_LINK", "pre_existing")
    ]


def test_first_mapping_needs_trusted_base(repo, factory):
    before = git(repo, "rev-parse", "HEAD").decode().strip()
    configure(repo)
    check = [
        "maintenance",
        "check",
        "--repo",
        repo,
        "--head",
        "HEAD",
        "--json",
        "--base",
    ]
    held = json.loads(factory(*check, before, code=2))
    assert held["status"] == "unverified"
    assert held["reason"] == ["missing_history_policy_or_analysis"]
    assert json.loads(factory(*check, "HEAD"))["status"] == "reported"


def test_retry_only_after_limit(repo, factory):
    from contextlib import closing

    from software_factory import observations

    p = grant()
    p.checkout = observations.repository_id(repo)
    ids = set()
    with closing(schedule.connect(observations.home())) as db:

        def tick():
            return schedule.tick(
                db,
                p,
                lambda _: ("head", ids.copy()),
                lambda _: {"status": "unverified"},
            )

        def retry():
            result = json.loads(
                factory("maintenance", "status", "--repo", repo, "--retry", "--json")
            )
            assert result["pending"] == 20 and result["last_scan"] is None
            return result["reason"]

        assert tick() == "below_threshold"
        ids.update(map(str, range(20)))
        for _ in range(3):
            assert tick() == "scan_failed"
            assert retry() == ["scan_failed"]
        assert tick() == "retry_limit"
        assert retry() == ["retry_requested"]
        assert tick() == "scan_failed"


def test_new_nesting_is_separate_from_inherited_debt(repo):
    configure(repo)
    path = repo / "branch.py"
    inherited = "def inherited(x):\n" + "    if x: return x\n" * 11
    path.write_text(inherited + "def changed(x): return x\n")
    base = commit(repo)
    nested = "".join("    " * i + "if x and x > 0:\n" for i in range(1, 6))
    path.write_text(
        inherited + "def changed(x):\n" + nested + "    " * 6 + "return x\n"
    )
    result = inspect_revision(repo, commit(repo), base)
    assert result["status"] == "reported"
    findings = {row["symbol"]: row for row in result["findings"]}
    assert findings["inherited"]["change"] == "pre_existing"
    change = findings["changed"]
    assert change["change"] == "introduced" and change["severity"] == "advisory"
    assert change["before"] == dict(complexity=1, nesting=0, branches=0)
    assert change["after"] == dict(complexity=11, nesting=5, branches=5)


def test_cross_module_evidence(repo, factory):
    (repo / ".factory").mkdir(exist_ok=True)
    (repo / rules.CONFIG).write_text("version=1\nsuggestions=true")
    for file, amount in [("one", 50), ("two", 50), ("boundary", 49)]:
        (repo / f"test_{file}.py").write_text(
            f"from {file} import fee\n\ndef test_fee():\n    assert fee({amount}) == 0\n"
        )
    rev = commit(repo)
    report = json.loads(
        factory("maintenance", "assess", "--repo", repo, "--revision", rev, "--json")
    )
    copies = [x for x in report["findings"] if x["rule"] == "TEST_COPY_CROSS"]
    assert len(copies) == 1 and "test_one.py:3" in copies[0]["retained"]
    assert copies[0]["path"] == "test_two.py" and copies[0]["recommendation"] == "keep"
    args = ["maintenance", "status", "--repo", repo, "--json"]
    state = json.loads(factory(*args))
    assert (
        state["checkout_policy"] == report["policy"]
        and state["last_complete_poll"] is None
    )
    saved = json.loads(factory(*args, "--scan", report["scan_id"]))
    assert saved["findings"] == report["findings"] and saved["total"] == len(
        report["findings"]
    )
