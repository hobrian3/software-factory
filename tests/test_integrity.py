import json

import pytest

from software_factory import harness
from software_factory.harness import integrity
from software_factory.harness.config import parse
from software_factory.test_quality import flags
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


@pytest.mark.parametrize(
    "change",
    ['check="other"', 'mode="strict"', "extra=true", "required=false", '"-n","2"'],
)
def test_policy(change):
    assert (
        "test_integrity"
        not in parse(PROFILE.split("[harness.test_integrity]")[0].encode()).model_dump()
    )
    raw = (
        PROFILE.replace('check="unit"', change)
        if change.startswith("check")
        else PROFILE.replace('mode="enforce"', change)
        if change.startswith("mode")
        else PROFILE.replace('"-q"', change)
        if change.startswith('"')
        else PROFILE.replace('name="unit"', change + '\nname="unit"')
    )
    with pytest.raises(ValueError):
        parse(raw.encode())


def observation(rows, code=0, selected=None, excluded=None):
    job = parse(PROFILE.encode()).commands[0]
    raw = (
        integrity.MARKER
        + json.dumps(
            [
                code,
                selected if selected is not None else ["a" * 64],
                excluded or [],
                rows,
            ]
        ).encode()
    )
    return integrity.observe(job, None, code, raw)[0]


def events(key="a", call="passed", end="passed"):
    return [
        [key * 64, phase, status]
        for phase, status in zip(
            ["setup", "call", "teardown"], ["passed", call, end], strict=True
        )
    ]


@pytest.mark.parametrize(
    "bad",
    [
        [],
        events()[:-1],
        events() * 2,
        events(end="failed"),
        events(call="failed"),
        events(call="secret"),
    ],
)
def test_incomplete(bad):
    assert observation(bad)["status"] == "unverified"
    assert observation([], selected=[])["status"] == "unverified"
    assert observation(events(), selected=["a" * 64] * 2)["status"] == "unverified"
    job = parse(PROFILE.encode()).commands[0]
    for raw in (b"1 passed", integrity.MARKER + b"[0,"):
        assert integrity.observe(job, None, 0, raw)[0]["status"] == "unverified"


@pytest.mark.parametrize(
    "status", ["skipped", "xfail", "xpass", "deselected", "missing"]
)
def test_identity(status):
    base = observation(events())
    new = (
        observation(
            events("b"),
            selected=["b" * 64],
            excluded=["a" * 64] if status == "deselected" else [],
        )
        if status in ("deselected", "missing")
        else observation(events(call=status))
    )
    diff = integrity.compare({"pytest": base}, {"pytest": new})
    assert diff["affected"] == {status: 1}
    assert integrity.compare({"pytest": new}, {"pytest": new})["decision"] == "passed"
    assert observation(events(end="failed"), 1)["counts"] == {"teardown_failed": 1}
    assert (
        integrity.compare(
            {"pytest": base}, {"pytest": dict(new, runtime_sha256="other")}
        )["decision"]
        == "unverified"
    )


def test_advice_and_precedence():
    assert "length_only_check_payload_and_order" in flags(
        "def test_first(): assert len(got)==1", integrity=True
    )
    result = dict(
        status="failed",
        output="external mismatch",
        test_integrity=dict(mode="enforce", decision="unverified", reason="missing"),
    )
    with pytest.raises(RuntimeError, match="external mismatch.*unverified"):
        integrity.enforce(result)
    assert result["output"] == "external mismatch"
    with pytest.raises(RuntimeError):
        integrity.enforce(dict(result, status="passed"))


@pytest.mark.docker
@pytest.mark.parametrize("mode", ["report", "enforce"])
def test_replacement_and_repair(factory, repo, tmp_path, example, mode, monkeypatch):
    (repo / "test_existing.py").write_text("""import pytest,processor
@pytest.mark.parametrize("v",processor.rows)
def test_value(v): assert v
@pytest.mark.skip
def test_skip(): pass
@pytest.mark.xfail
def test_expected(): assert False
""")
    with (repo / "processor.py").open("a") as f:
        f.write('\nrows=["PRIVATE_PARAMETER","B"]\n')
    git(repo, "add", ".")
    git(
        repo,
        "-c",
        "user.name=test",
        "-c",
        "user.email=t@example.invalid",
        "commit",
        "-qm",
        "cases",
    )
    (tmp_path / "verification.toml").write_text(PROFILE.replace("enforce", mode))
    (tmp_path / "cases.json").write_bytes((example / "cases.json").read_bytes())
    task = tmp_path / "task.toml"
    task.write_bytes((example / "task.toml").read_bytes())
    for i, param in enumerate("CB", 1):
        proposal = json.loads((example / "fixtures/2.json").read_bytes())
        proposal["files"][0]["content"] += f'\nrows=["PRIVATE_PARAMETER","{param}"]\n'
        (tmp_path / f"{i}.json").write_text(json.dumps(proposal))
    key = factory(
        "run", "--repo", repo, "--task", task, "--demo", "--fixtures", tmp_path
    ).split()[1]
    r = json.loads(factory("inspect", key))
    assert r["status"] == "passed", r.get("error")
    attempts = r["attempts"]
    assert len(attempts) == len(r["agent_calls"]) == (2 if mode == "enforce" else 1)
    first = attempts[0]
    assert first["test_integrity"]["affected"] == {"missing": 1}
    assert first["test_integrity"]["added"] == {"passed": 1}
    assert first["pytest"]["counts"] == dict(passed=2, xfail=1, skipped=1)
    assert "PRIVATE_PARAMETER" not in json.dumps(first)
    if mode == "enforce":
        assert first["status"] == "failed"
        assert attempts[-1]["test_integrity"]["decision"] == "passed"
    monkeypatch.setenv("FACTORY_OFFLINE", "1")
    assert json.loads(factory("replay", key))["matches"]
    from contextlib import closing

    from software_factory.artifacts import Run, connect
    from software_factory.execution import drafts, review

    with closing(connect(tmp_path / "state")) as db:
        run = Run.load(tmp_path / "state", db, key)
        summary = review.prepare(run, standalone=True).verification["test_integrity"]
        assert summary["outcomes"] == first["pytest"][
            "counts"
        ] and "PRIVATE_PARAMETER" not in json.dumps(summary)
        run.report["attempts"][-1]["test_quality_flags"] = {"fake": ["private_marker"]}
        with pytest.raises(ValueError, match="integrity"):
            review.prepare(run, standalone=True)
        run = Run.load(tmp_path / "state", db, key)
        (tmp_path / "state" / key / "baseline.json").unlink()
        with pytest.raises(ValueError, match="baseline.json"):
            drafts.candidate(run, tmp_path)
    assert "baseline.json" in factory("replay", key, code=2)


@pytest.mark.docker
def test_paired_assertions(repo, tmp_path):
    spec = parse(PROFILE.encode())
    job = spec.commands[0]
    pair = [{"id": "same", "payload": v} for v in "AB"]
    control = [pair[0], dict(pair[1], id="other")]
    (tmp_path / "cases.json").write_text(
        json.dumps(
            [
                dict(input=pair, expected=pair[:1], check_id="first"),
                dict(input=control, expected=control, check_id="order"),
            ]
        )
    )
    base = (repo / "processor.py").read_text()
    for expected, variant in [
        ("last", "last"),
        ("first", "first"),
        ("weak", "first"),
        ("weak", "last"),
    ]:
        (repo / "processor.py").write_text(base)
        assertion = (
            "len(got)==1"
            if expected == "weak"
            else f"got=={pair[:1] if expected == 'first' else pair[1:]}"
        )
        (repo / "test_new.py").write_text(
            f"from processor import process\ndef test_new():\n got=process({pair})\n assert {assertion}\n"
        )
        code, raw = harness.execute(repo, job, job.command)
        assert code == 1 and b"AssertionError" in raw and b"ERROR" not in raw
        expr = "events[:1]" if variant == "first" else "events[-1:]"
        (repo / "processor.py").write_text(
            base.replace(
                "return events",
                f'return {expr} if events[0]["id"]==events[1]["id"] else events',
            )
        )
        result = harness.verify(repo, spec, tmp_path, tmp_path / expected)
        assert result["pytest"]["counts"] == {"passed": 1}
        assert result["project_checks"][1]["checks"]["cases"] == dict(
            order="passed", first="passed" if variant == "first" else "failed"
        )
        assert result["status"] == ("passed" if variant == "first" else "failed")


@pytest.mark.docker
@pytest.mark.parametrize("hold", [True, False])
def test_incomplete_and_rejected_repair(
    factory, repo, tmp_path, example, monkeypatch, hold
):
    (repo / "test_base.py").write_text("def test_base(): assert True\n")
    git(repo, "add", ".")
    git(
        repo,
        "-c",
        "user.name=test",
        "-c",
        "user.email=t@example.invalid",
        "commit",
        "-qm",
        "cases",
    )
    (tmp_path / "verification.toml").write_text(PROFILE)
    (tmp_path / "cases.json").write_bytes((example / "cases.json").read_bytes())
    task = tmp_path / "task.toml"
    task.write_bytes((example / "task.toml").read_bytes())
    proposal = json.loads((example / "fixtures/2.json").read_bytes())
    if not hold:
        proposal["files"][0]["content"] = (
            repo / "processor.py"
        ).read_text() + "\n# still broken\n"
    (tmp_path / "1.json").write_text(json.dumps(proposal))
    proposal["files"][0]["path"] = "test_base.py"
    (tmp_path / "2.json").write_text(json.dumps(proposal))
    with monkeypatch.context() as patch:
        if hold:
            real = integrity.observe
            counter = []

            def missing(job, deps, code, raw):
                counter.append(code)
                return real(job, deps, code, b"" if len(counter) == 2 else raw)

            patch.setattr(integrity, "observe", missing)
        key = factory(
            "run",
            "--demo",
            "--repo",
            repo,
            "--task",
            task,
            "--fixtures",
            tmp_path,
            "--max-retries",
            "1",
            code=3 if hold else 1,
        ).split()[1]
    r = json.loads(factory("inspect", key))
    if hold:
        assert r["integrity_hold"]["decision"] == "unverified" and not r["attempts"]
        factory("resume", key)
        done = json.loads(factory("inspect", key))
        assert (
            done["status"] == "passed"
            and len(done["agent_calls"]) == 1
            and "integrity_hold" not in done
        )
    else:
        assert [a["status"] for a in r["attempts"]] == ["failed", "rejected"]
        replay = json.loads(factory("replay", key, code=1))
        assert (
            replay["matches"]
            and replay["attempt"] == 1
            and replay["replayed"]["status"] == "failed"
        )
