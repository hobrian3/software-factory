import json

import pytest
from test_maintenance import commit

from software_factory.maintenance.delivery import projected
from software_factory.maintenance.operations import Plan, retire
from software_factory.workspace import git

PROFILE = """version=1
[harness]
capabilities=["commands","data"]
[harness.data]
image="python:3.12-slim"
command=["python","-B","processor.py"]
cases="cases.json"
[[harness.commands]]
name="unit"
image="software-factory-python:local"
command=["python","-m","pytest","-p","no:cacheprovider","-q"]
[harness.test_integrity]
mode="enforce"
check="unit"
"""
MODULE = """from processor import first

def test_first():
    assert first([[1,"A"],[1,"B"]]) == [[1,"A"]]

def test_duplicate():
    assert first([[1,"A"],[1,"B"]]) == [[1,"A"]]

def test_empty():
    assert first([]) == []

def test_order():
    assert first([[2,"B"],[1,"A"]]) == [[2,"B"],[1,"A"]]

def test_preview():
    from _legacy import _preview
    assert _preview(1) == 1
"""
APP = """import json,sys

def first(rows):
    seen={}
    for key,value in rows:
        seen.setdefault(key,[key,value])
    return list(seen.values())

if __name__=="__main__":
    print(json.dumps(first(json.load(sys.stdin))))
"""
RETIRE = """
operation="retire"
path="test_events.py"
[[removals]]
name="test_duplicate"
reason="Identical ordered inputs, payload and first occurrence assertion, no parameters or external side effects"
retained="test_first"
[[removals]]
name="test_preview"
reason="Private preview withdrawn, no migration or compatibility obligation"
withdrawn="Decision 7"
"""
DELETE = 'operation="delete"\npath="_legacy.py"\nsymbol="_preview"'
GUIDE = 'operation="guide"\npath="Guide.md"\nobsolete=["Run preview first."]\nduplicate=["Keep the first valid event."]'
HEADER = 'reason="Decision 7"\npreserve="Keep first payload in order"\nrisk="Check surviving callers"\n'


def private(path, text):
    path.write_text(text)
    path.chmod(0o600)
    return path


@pytest.fixture
def pilot(repo, tmp_path, factory):
    mapping = repo / ".factory/maintenance.toml"
    mapping.parent.mkdir(exist_ok=True)
    mapping.write_text("version=1\nsuggestions=true\n")
    (repo / "test_events.py").write_text(MODULE)
    (repo / "processor.py").write_text(APP)
    (repo / "_legacy.py").write_text("def _preview(x): return x\n")
    (repo / "Guide.md").write_text(
        "Keep the first valid event.\n\nRun preview first.\n\nKeep the first valid event.\n"
    )
    commit(repo)
    private(tmp_path / "verification.toml", PROFILE)
    cases = [
        ([], []),
        ([[1, "A"]], [[1, "A"]]),
        ([[1, "A"], [1, "B"]], [[1, "A"]]),
        ([[2, "B"], [1, "A"]], [[2, "B"], [1, "A"]]),
        ([[1, "B"], [1, "A"]], [[1, "B"]]),
        ([[1, "A"], [2, "B"], [1, "C"]], [[1, "A"], [2, "B"]]),
    ]
    private(
        tmp_path / "cases.json",
        json.dumps([dict(input=a, expected=b) for a, b in cases]),
    )
    private(
        tmp_path / "1.json",
        json.dumps(
            dict(
                schema_version=1,
                verdict="passed",
                summary="Synthetic review",
                findings=[],
            )
        ),
    )

    def cmd(action, *args, code=0):
        output = factory(
            "maintenance", "cleanup", action, *args, "--repo", repo, code=code
        )
        return output if code else json.loads(output)

    def propose(fragment, code=0, finding=None):
        branch = git(repo, "branch", "--show-current").decode().strip()
        plan = private(
            tmp_path / "plan.toml", HEADER + f'branch="{branch}"\n' + fragment
        )
        return cmd(
            "propose",
            *([finding] if finding else []),
            "--plan",
            plan,
            "--verification",
            tmp_path / "verification.toml",
            "--reviewer",
            "scripted",
            "--fixtures",
            tmp_path,
            code=code,
        )

    return cmd, propose


@pytest.mark.docker
def test_approved_sequence(pilot, repo, tmp_path, factory):
    cmd, propose = pilot
    for n, fragment in enumerate([RETIRE, DELETE, GUIDE]):
        factory("maintenance", "assess", "--repo", repo, "--revision", "HEAD", "--json")
        rule = ["TEST_COPY", "PRIVATE_SYMBOL", "DUPLICATE_PROSE"][n]
        finding = next(
            i["id"] for i in cmd("list")["observations"] if i["rule"] == rule
        )
        item = propose(fragment, finding=finding)
        key = item["id"]
        assert propose(fragment, finding=finding)["id"] == key
        approvals = []
        for removed in item["proposal"]["proof"]["removed"]:
            approvals.extend(["--retire", removed["id"] + "=" + removed["sha256"]])
        if not n:
            assert "Approve each exact retirement" in cmd("approve", key, code=2)
        cmd("approve", key, *approvals)
        run = cmd("queue", key)["run"]
        assert "Already queued" in cmd("queue", key, code=2)
        factory("worker")
        report = json.loads(factory("inspect", run))
        assert report["status"] == "passed", report.get("error")
        assert len(report["baseline"]["pytest"]["cases"]) == (5 if n == 0 else 3)
        assert len(report["attempts"][0]["pytest"]["cases"]) == 3
        assert report["reviews"][0]["verdict"] == "passed"
        for result in (report["baseline"], report["attempts"][0]):
            assert result["project_checks"][1]["checks"] == {"passed": 6, "total": 6}
        for _ in range(2):
            assert "Local cleanup only" in factory(
                "draft", run, "--target", "example/project", "--base", "main", code=2
            )
        assert not (tmp_path / "state" / run / "draft.json").exists()
        assert json.loads(factory("replay", run))["matches"]
        assert "Integrate the exact reviewed tree" in cmd("resolve", key, code=2)
        assert not git(repo, "status", "--porcelain")
        git(repo, "apply", "--index", str(tmp_path / "state" / run / "change.patch"))
        commit(repo)
        assert cmd("resolve", key)["status"] == "resolved"
        assert (
            cmd("inspect", key)["integration"]
            == git(repo, "rev-parse", "HEAD").decode().strip()
        )
    (repo / "processor.py").write_text(
        APP.replace("seen.setdefault(key,[key,value])", "seen[key]=[key,value]")
    )
    import subprocess

    failure = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "--network",
            "none",
            "--read-only",
            "--cap-drop",
            "ALL",
            "--user",
            "65534:65534",
            "--tmpfs",
            "/tmp",
            "-v",
            f"{repo}:/app:ro",
            "-w",
            "/app",
            "software-factory-python:local",
            "python",
            "-m",
            "pytest",
            "-p",
            "no:cacheprovider",
            "-q",
        ],
        capture_output=True,
    )
    assert (
        failure.returncode == 1
        and b"FAILED test_events.py::test_first" in failure.stdout
    ), failure.stdout[-500:]
    assert not (repo / "_legacy.py").exists()
    assert (repo / "Guide.md").read_text().strip() == "Keep the first valid event."


def test_exact_removal():
    import tomllib

    plan = Plan.model_validate(tomllib.loads('branch="main"\n' + HEADER + RETIRE))
    text, ids = retire(plan, MODULE)
    assert len(ids) == 2 and text.count("def test_") == 3
    with pytest.raises(ValueError):
        retire(
            plan,
            MODULE.replace(
                'assert first([[1,"A"],[1,"B"]]) == [[1,"A"]]', "assert True", 1
            ),
        )
    with pytest.raises(ValueError):
        retire(
            plan,
            MODULE.replace(
                "def test_first()",
                "@pytest.mark.parametrize('x',[1,2])\ndef test_first(x)",
            ),
        )


@pytest.mark.parametrize(
    "cases",
    [
        {},
        {"t": "passed"},
        {"t": "skipped", "u": "passed"},
        {"t": "passed", "v": "passed"},
    ],
)
def test_bad_collection(cases):
    def result(data):
        return dict(
            status="passed",
            exit_code=0,
            project_checks=[],
            pytest=dict(status="complete", runtime_sha256="same", cases=data),
        )

    with pytest.raises(ValueError):
        projected(
            result({"t": "passed", "u": "passed"}), result(cases), dict(removed=[])
        )


@pytest.mark.docker
def test_deletion_limits(pilot, repo):
    _, propose = pilot
    (repo / "conftest.py").write_text("def _preview(): return 1\n")
    commit(repo)
    assert "Reference or export remains" in propose(DELETE, code=2)
    for path, reason in (
        ("../_legacy.py", "Unsupported or protected path"),
        ("./_legacy.py", "Unsupported or protected path"),
        ("conftest.py", "Protected project check inputs"),
        (".factory/maintenance.toml", "Unsupported or protected path"),
        ("test_events.py", "Protected project check inputs"),
        ("preview", "Unsupported or protected path"),
        ("missing.py", "Expected a tracked regular file"),
    ):
        assert reason in propose(DELETE.replace("_legacy.py", path), code=2)


def test_dismissal_is_durable(pilot, repo, factory):
    cmd, _ = pilot
    for _ in range(2):
        factory("maintenance", "assess", "--repo", repo, "--revision", "HEAD", "--json")
        copies = [
            row for row in cmd("list")["observations"] if row["rule"] == "TEST_COPY"
        ]
        assert len(copies) == 1
        if not _:
            cmd("dismiss", copies[0]["id"])
        else:
            assert copies[0]["status"] == "dismissed"


@pytest.mark.docker
@pytest.mark.parametrize(
    "change", ["revoke", "base", "profile", "failed", "interrupted"]
)
def test_cleanup_grants(pilot, repo, tmp_path, factory, change):
    cmd, propose = pilot
    if change == "failed":
        (repo / "processor.py").write_text(
            APP.replace("seen.setdefault(key,[key,value])", "seen[key]=[key,value]")
        )
        commit(repo)
    key = propose(GUIDE)["id"]
    cmd("approve", key)
    run = cmd("queue", key)["run"]
    if change == "revoke":
        cmd("revoke", key)
    if change == "base":
        (repo / "late").write_text("late")
        commit(repo)
    if change == "profile":
        private(tmp_path / "cases.json", "[]")
    if change == "interrupted":
        from contextlib import closing

        from software_factory.artifacts import Run, connect

        with closing(connect(tmp_path / "state")) as db:
            current = Run.load(tmp_path / "state", db, run)
            current.transition("running")
        factory("worker")
        assert json.loads(factory("inspect", run))["status"] == "blocked"
        factory("resume", run)
        assert json.loads(factory("inspect", run))["status"] == "passed"
        return
    factory("worker")
    report = json.loads(factory("inspect", run))
    assert (
        report["status"] == "blocked"
        and not report["attempts"]
        and not report.get("reviews")
    )
    if change == "failed":
        assert report["baseline"]["status"] == "failed"
        path = tmp_path / "state" / run / "baseline.json"
        previous = path.stat().st_mtime_ns
        assert "recorded cleanup" in factory("resume", run, code=2)
        assert path.stat().st_mtime_ns == previous


def test_dynamic_reference_and_link(pilot, repo):
    import tomllib

    from software_factory.maintenance.operations import Plan, derive

    (repo / "test_events.py").write_text("def test_ok(): assert 1\n")
    (repo / "processor.py").write_text("lookup=globals()\n")
    base = commit(repo)

    def check(fragment):
        return derive(
            repo,
            base,
            Plan.model_validate(tomllib.loads(HEADER + 'branch="main"\n' + fragment)),
        )

    with pytest.raises(ValueError, match="Dynamic use"):
        check(DELETE)
    with pytest.raises(ValueError):
        check(GUIDE.replace("Run preview first.", "Just edit cosmetics."))


@pytest.mark.docker
def test_broken_link(pilot, repo):
    (repo / "Guide.md").write_text("[guide](README.md)\n")
    commit(repo)
    assert "Fix new documentation or code findings first" in pilot[1](
        'operation="guide"\npath="Guide.md"\nlinks={"README.md"="missing.md"}', code=2
    )


def test_physical_lines_and_normalized_references():
    import tomllib

    from software_factory.maintenance.operations import code, sha

    def plan(fragment):
        return Plan.model_validate(tomllib.loads('branch="main"\n' + HEADER + fragment))

    text, ids = retire(plan(RETIRE), "# page\fbreak\n" + MODULE)
    assert "assert first([]) == []" in text and "test_preview" not in text
    assert ids[0]["sha256"] == sha(
        MODULE[
            MODULE.index("def test_duplicate") : MODULE.index("\n\ndef test_empty") + 1
        ].encode()
    )
    source = "def _preview(): return 1\ndef public(): return _ｐreview()\n"
    with pytest.raises(ValueError, match="Reference"):
        code(plan(DELETE.replace("delete", "helper")), source, {"_legacy.py": source})


def test_guide_scope():
    from software_factory.maintenance.operations import guide

    plan = Plan(
        branch="main",
        path="Guide.md",
        operation="guide",
        reason="old",
        preserve="current",
        risk="links",
        links={"old.md": "//external.example"},
    )
    with pytest.raises(ValueError):
        guide(plan, "[read](old.md)")
    with pytest.raises(ValueError):
        guide(
            plan.model_copy(update=dict(links={}, obsolete=["remove"])),
            "~~~\n\nremove\n\n~~~",
        )


def test_extra_retirement():
    from software_factory.maintenance.operations import sha

    def result(names):
        return dict(
            status="passed",
            exit_code=0,
            project_checks=[],
            pytest=dict(
                status="complete",
                runtime_sha256="same",
                cases={sha(name.encode()): "passed" for name in names},
            ),
        )

    with pytest.raises(ValueError, match="Unexpected"):
        projected(
            result("abc"), result("a"), dict(removed=[dict(id="c", retained=None)])
        )


@pytest.mark.parametrize(
    ("operation", "source", "expected"),
    [
        (
            "consolidate",
            "def _choose(a,b):\n    if a: return 1\n    if b: return 1\n    return 2\n",
            "if a or b:",
        ),
        (
            "simplify",
            "def _choose(a):\n    if a: return 1\n    else: return 2\n",
            "\n    return 2",
        ),
        ("helper", "def _choose(): return 1\nvalue = 3\n", "value = 3"),
        ("import", "import math as _choose\nvalue = 3\n", "value = 3"),
    ],
)
def test_private_edits(operation, source, expected):
    from software_factory.maintenance.operations import code

    plan = Plan(
        branch="main",
        path="app.py",
        operation=operation,
        symbol="_choose",
        reason="duplicate",
        preserve="value",
        risk="calls",
    )
    assert expected in code(plan, source, {"app.py": source})


def test_indirect_callers_and_markdown_structure():
    from software_factory.maintenance.operations import code, guide

    plan = Plan(
        branch="main",
        path="app.py",
        operation="helper",
        symbol="_preview",
        reason="unused",
        preserve="public",
        risk="calls",
    )
    with pytest.raises(ValueError, match="Dynamic"):
        code(
            plan,
            "def _preview(): return 1\n",
            {"other.py": "import app\napp.__dict__['_pre' + 'view']()"},
        )
    for paragraph in ("[link]: Guide.md", "Contents\n========", "<a id='intro'>"):
        with pytest.raises(ValueError):
            guide(
                plan.model_copy(update=dict(obsolete=[paragraph])),
                "Read [help][link].\n\n" + paragraph + "\n",
            )


def test_recurring_observation():
    import sqlite3
    from contextlib import closing

    from software_factory.maintenance import cleanup, schema

    with closing(sqlite3.connect(":memory:")) as db:
        schema(db)
        for n in (1, 2, 1, 1):
            finding = dict(
                rule="PY_BRANCH",
                path="app.py",
                symbol="f",
                after=n,
                change="introduced",
            )
            cleanup.capture(
                db, dict(repository="app", policy="a", head="base", findings=[finding])
            )
            (row,) = db.execute(
                "SELECT body FROM cleanup_findings WHERE status='observed'"
            )
            assert json.loads(row[0])["after"] == n
            if n == 1:
                db.execute(
                    "UPDATE cleanup_findings SET status='resolved' WHERE status='observed'"
                )


@pytest.mark.docker
def test_cleanup_conflict_sets(pilot, repo, tmp_path):
    from contextlib import closing

    from software_factory.artifacts import Run, connect
    from software_factory.execution.worker import conflicts, scope

    cmd, propose = pilot
    (repo / "Other.md").write_text((repo / "Guide.md").read_text())
    (repo / "AGENTS.md").write_text((repo / "Guide.md").read_text())
    commit(repo)
    assert "Protect historical decisions" in propose(
        GUIDE.replace("Guide.md", "AGENTS.md"), code=2
    )
    runs = []
    for fragment in [
        GUIDE,
        GUIDE.split("duplicate=")[0],
        GUIDE.replace("Guide.md", "Other.md"),
    ]:
        key = propose(fragment)["id"]
        cmd("approve", key)
        runs.append(cmd("queue", key)["run"])
    out = tmp_path / "state"
    with closing(connect(out)) as db:
        first, second, other = [scope(Run.load(out, db, run)) for run in runs]
    assert conflicts(first, second)
    assert not conflicts(first, other)


def test_unavailable_runtime_is_separate(pilot, monkeypatch):
    from software_factory.maintenance import cleanup

    def unavailable(*args):
        raise ValueError("Docker engine unavailable")

    monkeypatch.setattr(cleanup, "resolve", unavailable)
    assert "Docker engine unavailable" in pilot[1](GUIDE, code=2)
    assert "Unsupported or protected path" in pilot[1](
        DELETE.replace("_legacy.py", "../bad.py"), code=2
    )


@pytest.mark.docker
def test_verified_rename_draft(pilot, repo, tmp_path, factory, monkeypatch):
    from test_drafts import TARGET, GitHub

    from software_factory import github, observations, updates
    from software_factory.agents.reviewer import CodexReviewer

    cmd, _ = pilot
    git(repo, "branch", "-M", "main")
    git(repo, "remote", "add", "origin", "https://github.com/" + TARGET)
    (repo / "Guide.md").write_text("[start](old.md)\n")
    (repo / "old.md").write_text("A unique document")
    commit(repo)
    (repo / "old.md").rename(repo / "new.md")
    commit(repo)
    factory("maintenance", "assess", "--repo", repo, "--revision", "HEAD", "--json")
    finding = next(
        f["id"] for f in cmd("list")["observations"] if f["rule"] == "DOC_LINK"
    )
    policy = private(
        tmp_path / "repair.toml",
        f'repository="{observations.repository_id(repo)}"\noperation="repair_link"\nbranch="main"\nlimit=1\ndraft_repository_id=77\ndraft_host="github.com"\ndraft_target="{TARGET}"\npath="Guide.md"',
    )
    item = cmd(
        "repair-link",
        finding,
        "--plan",
        policy,
        "--verification",
        tmp_path / "verification.toml",
        "--reviewer",
        "codex",
    )
    key = item["id"]
    assert item["proposal"]["plan"]["links"] == {"old.md": "new.md"}
    cmd("approve", key)
    run = cmd("queue", key)["run"]
    monkeypatch.setattr(
        CodexReviewer, "review", lambda *_: (tmp_path / "1.json").read_bytes()
    )
    monkeypatch.setattr(updates, "offline", lambda: False)
    monkeypatch.setattr(updates, "notify", lambda: None)
    remote = GitHub(repo)
    remote.path = "Guide.md"

    def api(endpoint, payload=None, **kwargs):
        value = remote(endpoint, payload, **kwargs)
        if endpoint == "repos/" + TARGET:
            value.update(id=77, default_branch="main", permissions={"push": True})
        return value

    monkeypatch.setattr(github, "api", api)
    monkeypatch.setattr(github, "read", lambda repo: None)
    factory("worker")
    report = json.loads(factory("inspect", run))
    assert report["status"] == "passed", report.get("error")
    assert json.loads(factory("replay", run))["matches"]
    assert "draft approval required" in cmd("draft", key, code=2)
    assert not remote.calls
    monkeypatch.setattr(
        github,
        "read",
        lambda repo, **kwargs: dict(
            host="github.com",
            target=TARGET,
            base="main",
            remote="origin",
            repository_id=77,
            approved_at="today",
        ),
    )
    remote.fail = "pulls"
    assert "Check private inputs" in cmd("draft", key, code=2)
    for _ in range(2):
        assert cmd("draft", key)["status"] == "submitted"
    assert (
        len(remote.prs) == 1 and sum(k.endswith("/pulls") for k, _ in remote.calls) == 1
    )
    cmd("revoke", key)
    assert "Draft requires" in cmd("draft", key, code=2)
