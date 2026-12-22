import hashlib
import json
import shutil
from pathlib import Path

import pytest

from software_factory import harness
from software_factory.agents import ScriptedAgent
from software_factory.workspace import git


@pytest.fixture
def delivery(tmp_path):
    controls = shutil.copytree(
        Path(__file__).parents[1] / "examples/spans", tmp_path / "operator"
    )
    repo = controls.joinpath("repo").rename(tmp_path / "target")
    git(repo, "init")
    commit(repo)
    return [
        "run",
        "--demo",
        "--repo",
        repo,
        "--task",
        controls / "task.toml",
        "--requirements",
        controls / "requirements.toml",
    ]


def commit(repo):
    git(repo, "add", ".")
    git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        "baseline",
    )


def report(factory):
    key = json.loads(factory("status", "--json"))[0]["run_id"]
    return json.loads(factory("inspect", key))


@pytest.mark.parametrize(
    ("source", "old", "new"),
    [
        ("requirements.toml", 'id = "R2"', 'id = "R3"'),
        ("requirements.toml", 'id = "R2"', 'id = "R1"'),
        ("requirements.toml", "parent-link", "distinct-spans"),
        ("requirements.toml", "parent-link", "unknown"),
        ("requirements.toml", "must_pass", "expected_failure"),
        ("cases.json", "parent-link", "distinct-spans"),
        ("cases.json", '"check_id": "parent-link",', ""),
        (
            "task.toml",
            "allowed_paths = [",
            'allowed_paths = ["specs/span-export/spec.md",',
        ),
    ],
)
def test_invalid_association(factory, delivery, source, old, new):
    path = delivery[-1].parent / source
    path.write_text(path.read_text().replace(old, new))
    expected = {
        "must_pass": "must_pass controls",
        '"check_id": "parent-link",': "golden cases",
        "allowed_paths = [": "Markdown spec in task context",
    }.get(old, "Map each unique spec ID")
    assert expected in factory(*delivery, code=2)
    assert not json.loads(factory("status", "--json"))


def test_unmapped_spec(factory, delivery):
    repo = delivery[3]
    spec = repo / "specs/span-export/spec.md"
    spec.write_text(spec.read_text() + "\n## R3 — Another behavior\n")
    commit(repo)
    assert "unique spec ID" in factory(*delivery, code=2)
    spec.write_text(spec.read_text().replace("R3", "R2"))
    commit(repo)
    assert "unique spec ID" in factory(*delivery, code=2)


@pytest.mark.docker
def test_mapped_delivery(factory, delivery, tmp_path, monkeypatch):
    calls = []
    propose = ScriptedAgent.propose

    def capture(self, request, timeout):
        calls.append(request)
        assert "specs/span-export/spec.md" in request.sources
        for private in ("distinct-spans", "parent-link", "t1", "t2", "cases.json"):
            assert private not in request.model_dump_json()
        return propose(self, request, timeout)

    monkeypatch.setattr(ScriptedAgent, "propose", capture)
    assert "1/2 passed" in factory(*delivery, "--max-retries", "0", code=1)
    partial = report(factory)
    assert partial["status"] == "failed"
    rows = partial["coverage"]["requirements"]
    assert [(r["id"], r["baseline"], r["candidate"]) for r in rows] == [
        ("R1", "failed", "passed"),
        ("R2", "passed", "failed"),
    ]
    assert json.loads(factory("replay", partial["run_id"], code=1))["matches"]
    controls = delivery[-1].parent
    (controls / "1.json").write_text(
        json.dumps(dict(schema_version=1, verdict="passed", summary="OK", findings=[]))
    )
    assert "2/2 passed" in factory(
        *delivery,
        "--max-retries",
        "1",
        "--review",
        "enforced",
        "--review-fixtures",
        controls,
    )
    run = report(factory)
    assert [a["status"] for a in run["attempts"]] == ["failed", "passed"]
    assert run["reviews"][0]["attempt"] == 2
    assert len(calls) == 3
    folder = tmp_path / "state" / run["run_id"]
    assert (
        run["coverage"]["patch_sha256"]
        == hashlib.sha256((folder / "change.patch").read_bytes()).hexdigest()
    )
    for row in run["coverage"]["requirements"]:
        for key in ("baseline", "candidate"):
            path, pointer = row[key + "_evidence"].split("#/")
            result = json.loads((folder / path).read_text())
            for part in pointer.split("/"):
                result = result[int(part)] if isinstance(result, list) else result[part]
            assert result == row[key]
    shutil.rmtree(controls)
    replay = json.loads(factory("replay", run["run_id"]))
    assert replay["matches"] and replay["coverage"]["passed"] == 2
    assert report(factory) == run and len(calls) == 3
    (folder / "requirements.toml").write_text("changed")
    assert "integrity mismatch" in factory("replay", run["run_id"], code=2)


@pytest.mark.docker
def test_control_failure(factory, delivery):
    path = delivery[-1].with_name("cases.json")
    cases = json.loads(path.read_text())
    cases[1]["expected"] = []
    path.write_text(json.dumps(cases))
    factory(*delivery, code=1)
    run = report(factory)
    assert not run.get("agent_calls") and not run["attempts"]
    assert run["coverage"]["requirements"][1]["baseline"] == "failed"


@pytest.mark.docker
def test_reject_spec_edit(factory, delivery):
    (delivery[-1].parent / "fixtures/1.json").write_text(
        json.dumps(
            dict(
                summary="edit criteria",
                files=[dict(path="specs/span-export/spec.md", content="changed")],
            )
        )
    )
    factory(*delivery, "--max-retries", "0", code=1)
    run = report(factory)
    assert run["attempts"][0]["status"] == "rejected"
    assert all(r["candidate"] == "unverified" for r in run["coverage"]["requirements"])


@pytest.mark.docker
@pytest.mark.parametrize(("code", "output"), [(124, b""), (1, b"[]"), (0, b"not JSON")])
def test_missing_behavioral_result(factory, delivery, monkeypatch, code, output):
    monkeypatch.setattr(harness, "execute", lambda *args, **kwargs: (code, output))
    factory(*delivery, code=3)
    assert not report(factory).get("agent_calls")


@pytest.mark.docker
def test_changed_approval_on_resume(factory, delivery, monkeypatch, tmp_path):
    with monkeypatch.context() as m:
        m.setattr(harness, "execute", lambda *args, **kwargs: (124, b""))
        factory(*delivery, code=3)
    key = report(factory)["run_id"]
    for path in [
        delivery[-1],
        delivery[-1].with_name("cases.json"),
        delivery[3] / "specs/span-export/spec.md",
        tmp_path / "state" / key / "requirements.toml",
    ]:
        original = path.read_bytes()
        path.write_bytes(original + b"\n")
        assert "changed" in factory("resume", key, code=3)
        assert not report(factory).get("agent_calls")
        path.write_bytes(original)
    assert "2/2 passed" in factory("resume", key)


@pytest.mark.docker
def test_legacy_report(factory, repo, example):
    factory("run", "--demo", "--repo", repo, "--task", example / "task.toml")
    run = report(factory)
    assert "coverage" not in run
    assert "coverage" not in json.loads(factory("replay", run["run_id"]))


@pytest.mark.docker
def test_generic_pass_is_not_coverage(factory, delivery, monkeypatch):
    monkeypatch.setattr(
        harness,
        "verify_candidate",
        lambda *a: dict(
            status="passed",
            exit_code=0,
            project_checks=[
                dict(name="data", status="passed", checks={"passed": 2, "total": 2})
            ],
            output="",
        ),
    )
    assert "Missing passing requirement evidence" in factory(*delivery, code=3)
    assert report(factory)["coverage"]["passed"] == 0


@pytest.mark.docker
def test_mandatory_check_remains_required(factory, delivery):
    profile = delivery[-1].with_name("verification.toml")
    profile.write_text(
        profile.read_text().replace('["data"]', '["data","commands"]')
        + """
[[harness.commands]]
name = "regression"
image = "python:3.12-slim"
command = ["python", "-c", "assert 'trace_id' in open('exporter.py').read()"]
"""
    )
    factory(*delivery, "--max-retries", "1", code=1)
    run = report(factory)
    assert run["coverage"]["passed"] == 2 and run["status"] == "failed"
    assert run["attempts"][-1]["project_checks"][-1]["status"] == "failed"


def test_duplicate_json_association(factory, delivery):
    path = delivery[-1].with_name("cases.json")
    path.write_text(
        path.read_text().replace('"parent-link"', '"other", "check_id": "parent-link"')
    )
    assert "Duplicate JSON field" in factory(*delivery, code=2)


def test_missing_image_blocks_generation(factory, delivery, monkeypatch):
    def missing(_):
        raise FileNotFoundError()

    monkeypatch.setattr("software_factory.harness.config.image_id", missing)
    assert "Missing Docker image" in factory(*delivery, code=3)
    assert not report(factory).get("agent_calls")
    assert report(factory)["coverage"]["passed"] == 0


@pytest.mark.docker
@pytest.mark.parametrize(
    "transform",
    [
        "records.sort(key=lambda row: row['span_id'])",
        "if len(records) > 1:\n    for row in records:\n        row.pop('parent_id', None)",
    ],
    ids=["sorted", "lost-same-trace-parent"],
)
def test_same_trace_regressions(factory, delivery, transform):
    fixture = delivery[-1].parent / "fixtures/1.json"
    proposal = json.loads(fixture.read_text())
    proposal["files"][0]["content"] = (
        "import json, sys\nrecords = json.load(sys.stdin)\n"
        + transform
        + "\nprint(json.dumps(records))\n"
    )
    fixture.write_text(json.dumps(proposal))
    factory(*delivery, "--max-retries", "0", code=1)
    rows = report(factory)["coverage"]["requirements"]
    assert [(r["id"], r["candidate"]) for r in rows] == [
        ("R1", "failed"),
        ("R2", "passed"),
    ]
