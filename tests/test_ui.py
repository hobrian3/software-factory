import hashlib
import json
import threading
from contextlib import closing
from http.client import HTTPConnection

import pytest

from software_factory import ui
from software_factory.artifacts import Run, connect


@pytest.fixture
def saved(tmp_path):
    with closing(connect(tmp_path)) as db:
        run = Run(tmp_path, db)
        r = run.report
        r.update(
            repo="/private/do-not-send/project",
            task_id="fix-orders",
            agent="scripted",
            base_commit="a" * 40,
            error="PRIVATE_INTERNAL",
            failure_class="operator_required",
        )
        for i, status in enumerate(("failed", "passed"), 1):
            folder = run.path / f"attempts/{i:03}"
            folder.mkdir(parents=True)
            data = f"diff --git a/app.py b/app.py\n@@ -1 +1 @@\n+return {i}\n".encode()
            (folder / "change.patch").write_bytes(data)
            r["attempts"].append(
                dict(
                    number=i,
                    status=status,
                    patch_sha256=hashlib.sha256(data).hexdigest(),
                    feedback="PRIVATE_MARKER",
                )
            )
        run.finish("blocked")
    return run


def test_read_only_summary(saved, tmp_path):
    db = tmp_path / "tasks.sqlite3"
    before = db.read_bytes()
    key = saved.path.name
    for n in (1, 2):
        record = ui.read(tmp_path, key, {"attempt": str(n)})
        assert record["status"] == "blocked"
        assert f"return {n}" in record["patch"]["text"]
        assert "private" not in json.dumps(record).lower()
        assert "do-not-send" not in json.dumps(record)
    assert before == db.read_bytes()
    patch = saved.path / "attempts/001/change.patch"
    patch.write_text("tampered")
    assert "mismatch" in ui.read(tmp_path, key, {"attempt": "1"})["patch"]["notice"]
    patch.unlink()
    patch.symlink_to(tmp_path / "tasks.sqlite3")
    assert "text" not in ui.read(tmp_path, key, {"attempt": "1"})["patch"]


@pytest.mark.parametrize(
    "raw",
    [
        b"secret=PRIVATE_payload",
        b"Binary files differ",
        b"x" * 65537,
        b"api_key=aaaaaaaaaaaaaaaa",
    ],
)
def test_hidden_patch(saved, raw):
    from software_factory.ui.summary import patch

    data = b"diff --git a/x b/x\n" + raw
    (saved.path / "attempts/001/change.patch").write_bytes(data)
    assert "text" not in patch(
        saved.path, dict(number=1, patch_sha256=hashlib.sha256(data).hexdigest())
    )


def test_loopback_boundary(tmp_path, saved):
    http, link = ui.server(tmp_path)
    token = link.split("#")[1]
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()

    def get(path="/api/runs", method="GET", **headers):
        with closing(HTTPConnection(*http.server_address)) as c:
            c.request(method, path, headers=headers)
            return c.getresponse().status

    try:
        headers = {"Authorization": "Bearer " + token}
        assert get() == 403
        assert get(**headers) == 200
        assert get(Host="evil.invalid", **headers) == 403
        assert get(Origin="null", **headers) == 403
        assert get("/../tasks.sqlite3", **headers) == 404
        assert get(method="POST", **headers) == 501
    finally:
        http.shutdown()
        http.server_close()
        thread.join()


def persist(saved):
    with closing(connect(saved.path.parent)) as db:
        saved.db = db
        saved.save()


def test_requirements_and_decision(saved, tmp_path):
    r = saved.report
    r["verification_sha256"] = "c" * 64
    r["requirements"] = {
        "requirements": [
            dict(id="R1", check_id="total"),
            dict(id="R2", check_id="no-match"),
        ]
    }
    r["baseline"] = dict(status="failed")
    for a in [r["baseline"], *r["attempts"]]:
        a["project_checks"] = [
            dict(
                name="data",
                status=a["status"],
                checks={"cases": {"total": a["status"]}},
            )
        ]
    persist(saved)
    view = ui.read(tmp_path, saved.path.name, {"attempt": "1"})
    assert view["status"] == "blocked"
    stages = view["verification"]["stages"]
    assert [x["requirements"][0]["status"] for x in stages] == [
        "failed",
        "failed",
        "passed",
    ]
    assert stages[1]["requirements"][1]["status"] == "unverified"
    assert stages[2]["checks"][0]["change"] == "Corrected"
    r["attempts"][1]["verification_sha256"] = "b" * 64
    persist(saved)
    assert (
        ui.read(tmp_path, saved.path.name, {})["verification"]["stages"][2]["checks"][
            0
        ]["change"]
        == "Changed check"
    )


def test_junit_binding_and_limits(saved, tmp_path):
    a = saved.report["attempts"][0]
    raw = b'<testsuite><testcase name="fraction[3]" time="1.3"><skipped/></testcase><system-out>PRIVATE_MARKER</system-out></testsuite>'
    binding = dict(
        run_id=saved.path.name,
        attempt=1,
        index=0,
        patch_sha256=a["patch_sha256"],
        sha256=hashlib.sha256(raw).hexdigest(),
    )
    a["project_checks"] = [dict(name="unit", status="passed", junit=binding)]
    persist(saved)

    def check():
        return ui.read(tmp_path, saved.path.name, {"attempt": "1"})["verification"][
            "stages"
        ][1]["checks"][0]

    assert "missing" in check()["note"]
    dest = saved.path / "attempts/001/evidence"
    dest.mkdir()
    (dest / "check-0.xml").write_bytes(raw)
    assert check()["tests"][0]["status"] == "skipped"
    assert "PRIVATE_MARKER" not in str(check())
    binding["patch_sha256"] = "e" * 64
    persist(saved)
    assert "different" in check()["note"] and not check()["tests"]
    binding["patch_sha256"] = a["patch_sha256"]
    for invalid in (b"<bad", b"<!DOCTYPE x><testsuite/>", b"x" * 140000):
        binding["sha256"] = hashlib.sha256(invalid).hexdigest()
        (dest / "check-0.xml").write_bytes(invalid)
        persist(saved)
        assert "Malformed" in check()["note"]


def test_activity_resume_and_scope(saved, tmp_path):
    key = saved.path.name

    def poll(cursor=""):
        return ui.read(tmp_path, key + "/events", dict(cursor=cursor))

    first = poll()
    payload = dict(
        kind="tool",
        agent_id="same",
        event_id="one",
        action="read",
        result="completed",
        call_id="same",
        attempt=1,
        args="PRIVATE",
    )
    for invocation in ("first", "first", "second"):
        saved.event("activity", invocation=invocation, **payload)
    second = poll(first["cursor"])
    assert "PRIVATE" not in json.dumps(second)
    a, b, c = second["events"]
    assert a["id"] == b["id"] and a["call"] != c["call"] and a["owner"] != c["owner"]
    assert not poll(second["cursor"])["events"]
    (saved.path / "events.jsonl").write_text("invalid\n")
    assert poll(second["cursor"])["gap"]


def test_history_pins_live_across_pages(saved, tmp_path):
    with closing(connect(tmp_path)) as db, db:
        for i in range(1000):
            key = f"{i:032x}"
            status = "running" if i in (2, 5, 7) else "passed"
            db.execute(
                "INSERT INTO tasks VALUES(?,?,?)",
                (
                    key,
                    status,
                    json.dumps(dict(run_id=key, repo=f"/r{i % 2}", agent="scripted")),
                ),
            )
    a = ui.read(tmp_path, "runs", {})
    assert len(a["active"]) == 3 and len(a["runs"]) == 24
    b = ui.read(tmp_path, "runs", dict(before=a["more"]))
    assert a["active"] == b["active"]
    assert not {x["id"] for x in a["runs"]} & {x["id"] for x in b["runs"]}
    c = ui.read(
        tmp_path, "runs", dict(repo=a["runs"][0]["checkout"], provider="scripted")
    )
    assert {x["repo"] for x in c["runs"]} == {"r1"}
    assert ui.read(tmp_path / "other", "runs", {})["total"] == 0
    assert not (tmp_path / "other").exists()


def test_prepare_history(tmp_path):
    from software_factory.artifacts import Preparation

    for status, reason in [("blocked", "hash_required"), ("success", "prepared")]:
        Preparation(stage="lock_validation").save(
            tmp_path, tmp_path / "repo", "a" * 64, "pip", status, reason
        )
    assert ui.read(tmp_path, "runs", {})["total"] == 0
    prep = ui.read(tmp_path, "runs", dict(view="prep"))
    assert prep["preparations"] == 1
    assert [r["status"] for r in prep["runs"]] == ["success", "blocked"]


def test_activity_parallel_invocations_and_late_events(saved, tmp_path):
    key = saved.path.name
    saved.report["agent_calls"] = [
        dict(attempt=1, invocation="dispatch", duration_seconds=1)
    ]
    persist(saved)
    for i in range(260):
        saved.event(
            "activity",
            invocation="dispatch",
            attempt=1,
            event_id=str(i),
            kind="agent",
            agent_id="kid",
            parent_id="orphan",
            depends_on="root",
            action="analysis",
            result="waiting",
        )
    page = ui.read(tmp_path, key + "/events", {})
    events = page["events"]
    while page["more"]:
        page = ui.read(tmp_path, key + "/events", dict(cursor=page["cursor"]))
        events.extend(page["events"])
    assert len({e["id"] for e in events if e["type"] == "agent"}) == 260
    assert events[-1]["parent"] != events[-1]["depends"]
    assert (
        events[-1]["invocation"]
        == ui.read(tmp_path, key, {})["boundaries"][0]["invocation"]
    )
    file = saved.path / "events.jsonl"
    with file.open("ab") as fp:
        fp.write(b'{"time":"2023-01-01T00:00:00+00:00",')
        fp.flush()
        assert not ui.read(tmp_path, key + "/events", dict(cursor=page["cursor"]))[
            "events"
        ]
        fp.write(b'"status":"queued"}\n')
    assert (
        ui.read(tmp_path, key + "/events", dict(cursor=page["cursor"]))["events"][0][
            "status"
        ]
        == "queued"
    )


def test_image_and_unverified_link(saved, tmp_path):
    key = "img-" + "4" * 32
    with closing(connect(tmp_path)) as db, db:
        db.execute("CREATE TABLE image_checks_v1 (id TEXT, report TEXT, policy TEXT)")
        db.execute(
            "INSERT INTO image_checks_v1 VALUES (?,?,?)",
            (
                key,
                json.dumps(
                    dict(
                        run_id=key,
                        repository="a" * 64,
                        image_id="sha256:" + "2" * 64,
                        status="failed",
                        category="service_exit",
                    )
                ),
                "SECRET",
            ),
        )
        db.execute(
            "CREATE TABLE finding_links_v1 (id TEXT, revision TEXT, confirmation TEXT)"
        )
        db.execute(
            "INSERT INTO finding_links_v1 VALUES (?,?,?)",
            (key, "a" * 40, saved.path.name),
        )
    view = ui.read(tmp_path, key, {})
    assert view["kind"] == "standalone image" and view["status"] == "failed"
    assert view["findings"][0]["link"] == saved.path.name
    assert view["verification"]["stages"][0]["target"] == view["image"]
    assert "SECRET" not in str(view)
    assert ui.read(tmp_path, "runs", dict(view="images"))["total"] == 1
    assert ui.read(tmp_path, "runs", {})["total"] == 1


def test_visibility_demo(tmp_path):
    import runpy
    from pathlib import Path

    demo = runpy.run_path(str(Path(__file__).parents[1] / "examples/dashboard.py"))
    demo["populate"](tmp_path, 6)
    history = ui.read(tmp_path, "runs", {})
    assert (
        len(history["active"]) == 4
        and len({a["checkout"] for a in history["active"]}) == 2
    )
    assert sum(bool(a.get("waiting")) for a in history["active"]) == 2
    blocked, complete = history["runs"]
    report = ui.read(tmp_path, blocked["id"], {})
    assert report["status"] == "blocked"
    last = report["verification"]["stages"][-1]
    assert [q["status"] for q in last["requirements"]] == [
        "passed",
        "failed",
        "unverified",
    ]
    assert last["checks"][0]["tests"][-1]["status"] == "skipped"
    assert "missing" in last["checks"][2]["note"]
    assert "different" in last["checks"][3]["note"]
    first = ui.read(tmp_path, complete["id"], {"attempt": 1})
    second = ui.read(tmp_path, complete["id"], {})
    assert first["status"] == second["status"] == "passed"
    assert first["patch"] != second["patch"]
    assert first["attempts"] == ["failed", "passed"]
    assert second["verification"]["stages"][-1]["checks"][-1]["change"] == "Corrected"


def test_ui_skips_update_and_database_creation(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from software_factory.cli import app

    monkeypatch.setattr(
        "software_factory.cli.updates.notify", lambda: pytest.fail("update check")
    )
    monkeypatch.setattr(ui, "serve", lambda out, port, run: None)
    assert (
        CliRunner().invoke(app, ["ui", "--out", str(tmp_path / "missing")]).exit_code
        == 0
    )
    assert not (tmp_path / "missing").exists()


def test_dashboard_evidence_gaps(tmp_path):
    import runpy
    from pathlib import Path

    demo = runpy.run_path(str(Path(__file__).parents[1] / "examples/dashboard.py"))
    demo["populate"](tmp_path, 6)
    key = ui.read(tmp_path, "runs", {})["runs"][0]["id"]
    with closing(connect(tmp_path)) as db:
        run = Run.load(tmp_path, db, key)
        r = run.report
        a = r["attempts"][0]
        r["requirements"]["requirements"][0]["check_id"] = "x" * 52
        r["baseline"]["project_checks"][0]["checks"]["cases"] = {
            "x" * 52: "failed",
            "precision": "passed",
        }
        r["reviews"] = [
            dict(
                review_id="1" * 32,
                standalone=False,
                attempt=1,
                patch_sha256=a["patch_sha256"],
                recommended_action="investigate",
                decision=dict(reason="investigate"),
            )
        ]
        r["review_assessments"] = [
            dict(review_id="1" * 32, reason="confirmed_defect", repair_eligible=True)
        ]
        file = run.path / "attempts/001/evidence/check-0.xml"
        for count in (1, 3):
            raw = f'<testsuite tests="{count}"><testcase name="disabled" status="notrun" result="suppressed"/></testsuite>'.encode()
            file.write_bytes(raw)
            a["project_checks"][0]["junit"]["sha256"] = hashlib.sha256(raw).hexdigest()
            run.save()
            result = ui.read(tmp_path, key, {})
            assert result["action"] == "review_repair_eligibility"
            stage = result["verification"]["stages"][1]
            assert (
                stage["requirements"][0]["check"]
                and stage["requirements"][2]["check"] is None
            )
            assert stage["checks"][-1]["source"] == "AI review"
            assert stage["checks"][-2]["change"] == "Different failing cases"
            check = stage["checks"][0]
            if count == 1:
                assert check["tests"][0]["status"] == "unexecuted"
            else:
                assert not check["tests"] and "Incomplete" in check["note"]


@pytest.mark.parametrize(
    "xml",
    [
        '<testsuites tests="2"><testsuite tests="1"><testcase name="one"/></testsuite></testsuites>',
        '<testsuite tests="1" failures="1"><testcase name="one"/></testsuite>',
        '<testsuite errors="0"><testcase name="x"><error/></testcase></testsuite>',
        '<testsuites skipped="1"><testsuite><testcase name="x"/></testsuite></testsuites>',
        '<testsuite><testcase name="x" status="passed"><failure/></testcase></testsuite>',
        '<testsuite><testcase name="x"><skipped/><failure/></testcase></testsuite>',
        '<testsuites tests="2"><testsuite tests="2"><testcase name="x"/></testsuite><testsuite><testcase name="y"/></testsuite></testsuites>',
        '<testsuite failures="0">'
        + '<testcase name="ok"/>' * 200
        + '<testcase name="last"><failure/></testcase></testsuite>',
    ],
    ids=[
        "wrapper",
        "failure-total",
        "error-total",
        "skipped-total",
        "status-conflict",
        "mixed-markers",
        "nested",
        "after-limit",
    ],
)
def test_inconsistent_junit(saved, xml):
    cases, note = read_junit(saved, xml)
    assert not cases
    assert note.startswith(("Incomplete report", "Inconsistent report"))


def read_junit(saved, xml):
    from software_factory.ui.verification import junit

    raw = xml.encode()
    path = saved.path / "attempts/001/evidence/check-0.xml"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(raw)
    attempt = saved.report["attempts"][0]
    ref = dict(
        run_id=saved.path.name,
        attempt=1,
        index=0,
        patch_sha256=attempt["patch_sha256"],
        sha256=hashlib.sha256(raw).hexdigest(),
    )
    return junit(saved.path, 1, 0, attempt, ref)


def test_nested_junit_consistent_outcomes(saved):
    cases, note = read_junit(
        saved,
        """<testsuites tests="5" failures="1" errors="1" skipped="1" disabled="1">
    <testsuite tests="2" failures="1"><testcase name="ok"/><testcase name="bad"><failure/></testcase></testsuite>
    <testsuite tests="3"><testcase name="exception"><error/></testcase><testcase name="skip"><skipped/></testcase><testcase name="off" status="notrun"/></testsuite></testsuites>""",
    )
    assert [c["status"] for c in cases] == [
        "passed",
        "failed",
        "error",
        "skipped",
        "unexecuted",
    ]
    assert "project-reported" in note


def test_junit_partial_and_unknown_result(saved):
    cases, note = read_junit(
        saved, '<testsuite truncated="true"><testcase name="one"/></testsuite>'
    )
    assert not cases and "Incomplete" in note
    cases, _ = read_junit(
        saved,
        '<testsuite><testcase name="one" status="passed" result="pending"/></testsuite>',
    )
    assert cases[0]["status"] == "unknown"


@pytest.mark.parametrize(
    "case",
    [
        '<testcase name="one" incomplete="true"/>',
        '<testcase name="one" truncated="1"/>',
        '<testcase name="one"><result><failure/></result></testcase>',
        '<testcase name="one"><failure xmlns="urn:test"/></testcase>',
    ],
    ids=["incomplete-case", "truncated-case", "misplaced-marker", "namespaced-marker"],
)
def test_junit_unsupported_evidence(saved, case):
    cases, note = read_junit(saved, "<testsuite>" + case + "</testsuite>")
    assert not cases and note.startswith(("Incomplete", "Inconsistent"))
