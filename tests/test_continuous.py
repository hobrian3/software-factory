import json

from test_maintenance import commit, configure

from software_factory.maintenance import rules


def test_prior_misses():
    files = {
        "test_app.py": """
import pytest
@pytest.fixture
def data():
    return [1,2]

@pytest.fixture
def duplicate():
    return [1,2]

@pytest.fixture
def other():
    return [2,1]

def test_send(data, unused):
    first = deliver(data)
    second = deliver(data)
    assert first == 1

def test_gate():
    assert propose(code=2)

def test_specific():
    assert "Unknown path" in propose(code=2)

def _internal(arg, ignored):
    return arg
"""
    }
    issues, *_ = rules.analyze(files, set(), rules.Policy(version=1, suggestions=True))
    assert {key[0] for key in issues} >= {
        "SETUP_UNUSED",
        "REPEATED_SETUP",
        "HELPER_COPY",
        "PRIVATE_ARGUMENT",
        "EXIT_ONLY",
    }
    assert [k[2] for k in issues if k[0] == "HELPER_COPY"] == ["duplicate"]
    assert [k[2] for k in issues if k[0] == "EXIT_ONLY"] == ["test_gate"]


def test_all_findings(repo, factory):
    configure(repo)
    (repo / "large.py").write_text(
        "".join(
            f"def branch{i}(x):\n" + "    if x: return 1\n" * 12 for i in range(140)
        )
    )
    commit(repo)
    factory("maintenance", "assess", "--repo", repo, "--revision", "HEAD", "--json")

    def page(offset):
        return json.loads(
            factory(
                "maintenance",
                "status",
                "--repo",
                repo,
                "--offset",
                str(offset),
                "--json",
            )
        )

    first = page(0)
    assert first["total"] == 140
    assert len({f["id"] for i in range(0, 140, 20) for f in page(i)["findings"]}) == 140


def test_pinned_installer():
    policy = rules.Policy(
        version=1,
        suggestions=True,
        release=dict(
            guide="Guide.md",
            heading="## Current",
            version="2.0.0",
            archives=["demo-VERSION-offline-linux-amd64.tar.gz"],
        ),
    )
    files = {
        "Guide.md": "## Current\n`demo-1.0.0-offline-linux-arm64.tar.gz`\n## Historical\n/releases/tag/v1.0.0\n",
        "test_docs.py": 'def test_setup():\n assert "/releases/tag/v1.0.0" in current',
    }
    assert {i[0] for i in rules.analyze(files, set(), policy)[0]} == {
        "DOC_INSTALL",
        "INSTALL_PIN",
    }
    files["Guide.md"] = files["Guide.md"].replace(
        "1.0.0-offline-linux-arm64", "VERSION-offline-linux-amd64"
    )
    files["test_docs.py"] = files["test_docs.py"].replace("v1.0.0", "v2.0.0")
    assert not rules.analyze(files, set(), policy)[0]
    policy.release.version = None
    gaps = set()
    rules.analyze(files, gaps, policy)
    assert gaps == {"missing_release_metadata"}


def test_release_review(repo, factory, tmp_path, monkeypatch):
    from software_factory import observations
    from software_factory.agents.reviewer import CodexReviewer

    configure(repo)
    calls = []

    def provider(self, request, timeout):
        calls.append(request)
        from software_factory.agents.reviewer import guidance

        assert guidance(request).startswith(
            "Read-only architecture and maintenance assessment"
        )
        assert list(request.candidate) == ["processor.py"]
        return json.dumps(
            dict(
                schema_version=1,
                verdict="changes_requested",
                summary="review",
                findings=[
                    dict(
                        file="processor.py",
                        line=1,
                        severity="critical",
                        category="architecture",
                        evidence="run returns None",
                        impact="no output",
                        description="no processing",
                        recommendation="Check contract",
                        suggested_test="call run",
                    )
                ],
            )
        ).encode()

    monkeypatch.setattr(CodexReviewer, "review", provider)
    path = tmp_path / "review.toml"
    path.write_text(
        f'repository="{observations.repository_id(repo)}"\npaths=["processor.py"]\ntriggers=["release"]\nagent="codex"\nbudget=1\ntimeout=20'
    )
    path.chmod(0o600)

    def invoke(*args):
        return json.loads(
            factory(
                "maintenance",
                "release",
                "v2.0.0",
                "--repo",
                repo,
                "--revision",
                "HEAD",
                "--json",
                *args,
            )
        )

    assert "review" not in invoke() and not calls
    assert invoke("--review-policy", path)["findings"][0]["source"] == "reviewer"
    assert invoke("--review-policy", path)["status"] == "reported" and len(calls) == 1
    (repo / "README.md").write_text("other")
    commit(repo)
    assert (
        invoke("--review-policy", path)["review_status"] == "unverified"
        and len(calls) == 1
    )


def test_old_exit_only_patterns():
    files = {
        "test_input.py": """def test_path():
    propose(DELETE, code=2)
def test_reference(pilot):
    pilot[1]('links', code=2)
def test_rejection(pilot):
    assert 'Broken link' in pilot[1]('links', code=2)
"""
    }
    issues, *_ = rules.analyze(files, set(), rules.Policy(version=1, suggestions=True))
    assert {i[2] for i in issues if i[0] == "EXIT_ONLY"} == {
        "test_path",
        "test_reference",
    }


def test_runtime_signal():
    import sqlite3

    from software_factory.maintenance import integrity_failure, schedule

    with sqlite3.connect(":memory:") as db:
        evidence = dict(
            decision="failed",
            lost={"id": "skipped"},
            affected={"skipped": 1},
            check="unit",
            attempt=1,
            candidate_sha256="abc",
            base_commit="def",
            run_id="run",
        )
        for i in (1, 2):
            evidence["attempt"] = i
            integrity_failure(
                db,
                {"maintenance_selection": ["target", "policy"]},
                {"test_integrity": evidence},
            )
        (row,) = schedule.summary(db, "target")["findings"]
        assert row["source"] == "runtime" and row["severity"] == "critical"
        assert schedule.summary(db, "another")["total"] == 0


def test_ambiguous_move(repo):
    import pytest

    from software_factory.maintenance.links import plan_for

    (repo / "old.md").write_text("intro")
    commit(repo)
    (repo / "old.md").rename(repo / "new.md")
    (repo / "another.md").write_text("intro")
    head = commit(repo)
    with pytest.raises(ValueError, match="one exact tracked move"):
        plan_for(
            repo,
            'operation="repair_link"\nrepository="test"\npath="Guide.md"\nbranch="main"\nlimit=1',
            "test",
            dict(rule="DOC_LINK", symbol="old.md", path="Guide.md", revision=head),
        )


def test_before_after_pr_trigger():
    from pathlib import Path

    workflow = (
        Path(__file__).parents[1] / ".github/workflows/maintenance.yml"
    ).read_text()
    assert "  pull_request:" in workflow and "pull_request_target:" not in workflow
    assert "opened, reopened, synchronize" in workflow
    assert "runs-on: ubuntu-24.04" in workflow and "secrets." not in workflow
    assert 'test "$(git rev-parse HEAD)" = "$BASE_SHA"' in workflow
    assert 'test "$(git rev-parse FETCH_HEAD)" = "$HEAD_SHA"' in workflow
    assert "ref: ${{ github.event.pull_request.base.sha }}" in workflow
    assert "persist-credentials: false" in workflow and "contents: read" in workflow
    assert 'git fetch --no-tags origin "refs/pull/$NUMBER/head"' in workflow
    assert 'maintenance check --base "$BASE_SHA" --head "$HEAD_SHA"' in workflow


def test_secondary_setup_and_retained_behavior():
    shared = "def save(repo):\n    stage(repo)\n    commit(repo)\n"
    files = {
        "test_a.py": shared + "    return revision(repo)\n",
        "test_b.py": shared
        + """
@pytest.fixture
def existing():
    return submit(1)

def test_more(existing):
    assert submit(2)

def test_consumes(existing):
    assert existing != submit(2)
""",
    }
    issues, *_ = rules.analyze(files, set(), rules.Policy(version=1, suggestions=True))
    assert ("SHARED_SETUP", "test_b.py", "save") in issues
    assert [k[2] for k in issues if k[0] == "REPEATED_SETUP"] == ["test_more.existing"]


def test_legacy_maintenance_projection(repo):
    from software_factory.maintenance import candidate
    from software_factory.workspace import git

    configure(repo)
    (repo / ".factory/maintenance.toml").write_text("version=1\nsuggestions=true\n")
    base = commit(repo)
    (repo / "test_unused.py").write_text("def test_one(unused): pass\n")
    git(repo, "add", ".")
    digest = rules.policy(repo, base)[1]
    old = candidate(repo, base, ["a", digest], {"status": "passed"}, version=1)
    new = candidate(repo, base, ["a", digest], {"status": "passed"})
    assert old["version"] == 1 and not old["findings"]
    assert new["version"] == 2 and new["findings"][0]["rule"] == "SETUP_UNUSED"


def test_architecture_reassessment(repo):
    from hashlib import sha256

    from software_factory.maintenance import inspect_revision
    from software_factory.maintenance.architecture import SECTIONS

    configure(repo)
    text = "".join("## " + s + "\nScoped evidence\n" for s in SECTIONS)
    decision = repo / "decision.md"
    decision.write_text(text)
    (repo / rules.CONFIG).write_text(f"""version=1
enforce=["ARCH_IMPORT","ARCH_DESIGN"]
[[boundaries]]
source="processor.py"
decision="decision.md"
sha256="{sha256(text.encode()).hexdigest()}"
forbidden=["vendor.agent"]
""")
    base = commit(repo)
    assert (
        inspect_revision(repo, base)["architecture"]["conformance"]
        == "static_checks_passed"
    )
    (repo / "processor.py").write_text("from vendor import agent as shadow\n")
    decision.write_text("An attractive diagram")
    head = commit(repo)
    for target in (None, base):
        result = inspect_revision(repo, head, target)
        assert result["status"] == "failed"
        assert {i["rule"] for i in result["findings"]} == {"ARCH_IMPORT", "ARCH_DESIGN"}
        assert result["architecture"]["conformance"] == "contradiction"
    (repo / "processor.py").write_text("import vendor.agent_extra\n")
    decision.write_text(text)
    assert inspect_revision(repo, commit(repo), head)["status"] == "reported"


def test_no_missing_enforced_metadata():
    for rule, gap in (
        ("DOC_INSTALL", "missing_release_metadata"),
        ("ARCH_IMPORT", "missing_architecture_policy"),
    ):
        gaps = set()
        rules.analyze({}, gaps, rules.Policy(version=1, enforce=[rule]))
        assert gap in gaps


def test_scheduled_revocation(repo, tmp_path, monkeypatch):
    from test_maintenance import grant

    from software_factory import observations
    from software_factory.agents.reviewer import CodexReviewer
    from software_factory.maintenance import schedule
    from software_factory.workspace import revision

    p = grant()
    p.checkout = observations.repository_id(repo)
    p.maintenance_sha256 = configure(repo)
    sha = revision(repo)
    p.execute = False
    path = tmp_path / "grant.toml"
    path.write_text(
        f'repository="{p.checkout}"\npaths=["processor.py"]\ntriggers=["scheduled"]\nagent="codex"\nbudget=1\ntimeout=20'
    )
    path.chmod(0o600)
    p.maintenance_review = str(path)
    ids = set()
    calls = []
    monkeypatch.setattr(schedule, "history", lambda _: (sha, ids.copy()))
    monkeypatch.setattr(CodexReviewer, "review", lambda *_: calls.append(1))
    assert schedule.poll(repo, p, sha) == "below_threshold"
    ids.update(map(str, range(20)))
    assert schedule.poll(repo, p, sha, valid=lambda: False) == "completed"
    with schedule.connect(observations.home()) as db:
        assert (
            schedule.summary(db, p.checkout)["latest_automatic"]["review_status"]
            == "unverified"
        )
    assert not calls


def test_change_install_version():
    release = rules.signals.Release(
        guide="g.md", heading="## Install", archives=["demo.tar.gz"], version="2.0.0"
    )

    def evaluate(v):
        files = {"g.md": "## Install\ndemo.tar.gz /releases/tag/v" + v}
        hits = rules.analyze(files, set(), rules.Policy(version=1, release=release))[0]
        return next(iter(hits.values()))["after"]

    assert evaluate("1.0.0") != evaluate("1.1.0")


def test_duplicate_edge_is_worse(repo):
    from hashlib import sha256

    from software_factory.maintenance import inspect_revision
    from software_factory.maintenance.architecture import SECTIONS

    configure(repo)
    text = "".join("## " + s + "\nReview implementation\n" for s in SECTIONS)
    (repo / "decision.md").write_text(text)
    (repo / rules.CONFIG).write_text(f"""version=1
enforce=["ARCH_IMPORT"]
[[boundaries]]
source="processor.py"
decision="decision.md"
sha256="{sha256(text.encode()).hexdigest()}"
forbidden=["vendor.agent"]
""")
    source = repo / "processor.py"
    source.write_text("import vendor.agent\n")
    base = commit(repo)
    source.write_text(source.read_text() + "import vendor.agent as other\n")
    result = inspect_revision(repo, commit(repo), base)
    assert (
        result["status"] == "failed" and result["findings"][0]["change"] == "worsened"
    )


def test_cleanup_cannot_rewrite_boundary(repo):
    import pytest

    from software_factory.maintenance.operations import Plan, derive

    configure(repo)
    (repo / "adr.md").write_text("[guide](old.md)")
    (repo / rules.CONFIG).write_text(f"""version=1
[[boundaries]]
source="processor.py"
decision="adr.md"
sha256="{"a" * 64}"
forbidden=["vendor.agent"]
""")
    base = commit(repo)
    plan = Plan(
        branch="main",
        path="adr.md",
        operation="guide",
        links={"old.md": "new.md"},
        reason="moved",
        risk="navigation",
        preserve="meaning",
    )
    with pytest.raises(ValueError, match="separate reviewed architecture"):
        derive(repo, base, plan)


def test_inspect_saved_integrity(repo, factory):
    import json

    from software_factory import observations
    from software_factory.artifacts import connect
    from software_factory.maintenance import integrity_failure

    owner = observations.repository_id(repo)
    with connect(observations.home()) as db:
        integrity_failure(
            db,
            {"maintenance_selection": [owner, "policy"]},
            {
                "test_integrity": dict(
                    decision="failed",
                    lost={"id": "skipped"},
                    affected={"skipped": 1},
                    check="unit",
                    attempt=1,
                    candidate_sha256="abc",
                    base_commit="def",
                    run_id="run",
                )
            },
        )
    args = ["maintenance", "status", "--repo", repo, "--json"]
    key = json.loads(factory(*args))["recent_scans"][0]["id"]
    assert json.loads(factory(*args, "--scan", key))["reason"] == ["lost_passing_tests"]
    assert "TEST_LOST" in factory(*args[:-1], "--scan", key)
