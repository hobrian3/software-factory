import json

import pytest
from test_cleanup import APP, pilot, private  # noqa: F401

from software_factory.maintenance import comparison
from software_factory.maintenance.architecture import SECTIONS
from software_factory.workspace import git


@pytest.mark.parametrize(
    "base,small,fresh,expected",
    [
        ([5] * 3, [5] * 3, [5] * 3, "keep"),
        ([5] * 3, [4] * 3, [4] * 3, "refactor"),
        ([5] * 3, [4] * 3, [3] * 3, "replacement"),
        ([5] * 3, [4] * 3, [1, 1, 2], "inconclusive"),
        ([5] * 3, [], [1] * 3, "inconclusive"),
        ([5] * 3, [4] * 3, [float("nan")] * 3, "inconclusive"),
    ],
)
def test_frozen_threshold(base, small, fresh, expected):
    assert (
        comparison.choose(dict(base=base, refactor=small, replacement=fresh), 15, 3)
        == expected
    )


@pytest.fixture
def alternatives(pilot, repo, tmp_path):  # noqa: F811
    for name, body in (
        ("refactor", APP.replace("seen", "items")),
        (
            "replacement",
            APP.replace(
                "seen.setdefault(key,[key,value])",
                "if len(rows)>2: seen[key]=[key,value]\n        else: seen.setdefault(key,[key,value])",
            ),
        ),
    ):
        (repo / "processor.py").write_text(body)
        private(
            tmp_path / (name + ".patch"),
            git(repo, "diff", "--", "processor.py").decode(),
        )
    (repo / "processor.py").write_text(APP)
    private(
        tmp_path / "decision.md",
        "\n".join(f"## {h}\nFixture decision" for h in SECTIONS),
    )
    return private(
        tmp_path / "compare.toml",
        """path="processor.py"
requirement="EVENT-1"
cases=["empty","one","duplicate","order","reverse","interleaved"]
samples=3
minimum_percent=15
objective="verification_seconds"
component="pure-stateless"
review="independent"
""",
    )


def test_scope_and_revocation(alternatives, repo, monkeypatch):
    monkeypatch.setattr(comparison.cleanup, "resolve", lambda *args: None)
    frozen, _ = comparison.freeze(repo, alternatives)
    from software_factory.maintenance.cleanup import digest

    key = digest(frozen)
    assert frozen["harness"] == comparison.harness.fingerprint()
    alternatives.write_text(alternatives.read_text().replace("15", "25"))
    with pytest.raises(ValueError, match="Stale approval"):
        comparison.experiment(repo, alternatives, "run", key, key, None)
    (repo / "test_events.py").write_text("")
    with (alternatives.parent / "refactor.patch").open("ab") as patch:
        patch.write(git(repo, "diff", "--", "test_events.py"))
    with pytest.raises(ValueError, match="Only replace"):
        comparison.freeze(repo, alternatives)


@pytest.mark.docker
def test_fast_wrong_answer_rejected(repo, alternatives, factory, monkeypatch):
    def run(action, *args, code=0):
        return json.loads(
            factory(
                "maintenance",
                "compare",
                action,
                "--repo",
                repo,
                "--plan",
                alternatives,
                *args,
                code=code,
            )
        )

    key = run("preview")["approval"]
    monkeypatch.setattr(
        comparison,
        "choose",
        lambda *args: pytest.fail("Never rank a failed alternative"),
    )
    report = run("run", "--id", key, "--approve", key, code=2)
    assert report == run("inspect", "--id", key, code=2)
    assert report["status"] == "unverified" and "recommendation" not in report
    wrong = report["steps"][-1]
    assert wrong["route"] == "replacement" and set(wrong["pytest"].values()) == {
        "passed"
    }
    assert wrong["acceptance"]["interleaved"] == "failed"
    assert not git(repo, "status", "--porcelain")


@pytest.mark.parametrize("broken", [True, False, "pre_review"])
def test_recovery_required(alternatives, repo, monkeypatch, broken):
    monkeypatch.setattr(comparison.cleanup, "resolve", lambda *args: None)
    monkeypatch.setattr(comparison, "resolve", lambda *args: None)

    def scripted(root, *args, **kwargs):
        return dict(
            status="passed",
            exit_code=0,
            pytest=dict(
                status="complete", cases={"case": "passed"}, runtime_sha256="runtime"
            ),
            project_checks=[
                dict(
                    name="data",
                    status="passed",
                    checks=dict(
                        cases=dict.fromkeys(
                            [
                                "empty",
                                "one",
                                "duplicate",
                                "order",
                                "reverse",
                                "interleaved",
                            ],
                            "passed",
                        )
                    ),
                )
            ],
        )

    monkeypatch.setattr(comparison.harness, "verify_candidate", scripted)
    monkeypatch.setattr(comparison, "choose", lambda *args: "replacement")

    def invoke(action, key="", review=None):
        return comparison.experiment(repo, alternatives, action, key, key, review)

    key = invoke("preview")["approval"]
    if broken is True:

        def fail(root, *args, **kwargs):
            if "--reverse" in args:
                raise ValueError("Rollback unavailable")
            return git(root, *args, **kwargs)

        monkeypatch.setattr(comparison.workspace, "git", fail)
    report = invoke("run", key)
    with pytest.raises(ValueError, match="Inspect existing"):
        invoke("run", key)
    if broken is True:
        assert report["status"] == "unverified" and report["provisional"] is None
        return
    assert report["status"] == "awaiting_review" and report["rollback"] == "passed"
    assert invoke("replay", key)["matches"]
    receipt = private(
        alternatives.parent / "review.json",
        json.dumps(
            dict(
                evidence=report["evidence"],
                reviewer="fixture",
                verdict="passed",
                diff_and_design="scripted",
                limitations="no actual review",
            )
        ),
    )
    if broken != "pre_review":
        assert invoke("review", key, receipt)["recommendation"] == "replacement"
        assert invoke("inspect", key)["review"]["reviewer"] == "fixture"
    monkeypatch.setattr(
        comparison.harness,
        "verify_candidate",
        lambda *a, **k: (_ for _ in ()).throw(ValueError("Missing check")),
    )
    assert not invoke("replay", key)["matches"]
    assert invoke("inspect", key)["status"] == "unverified"
    with pytest.raises(ValueError, match="successful replay"):
        invoke("review", key, receipt)


def test_reject_linked_state(repo, tmp_path, monkeypatch):
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "--detach", str(linked))
    state = linked / "state"
    monkeypatch.setenv("FACTORY_HOME", str(state))
    with pytest.raises(ValueError, match="outside all linked"):
        comparison.experiment(repo, None, "inspect", "", "1" * 64, None)
    assert not state.exists()
