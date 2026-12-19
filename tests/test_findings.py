import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

from software_factory import findings
from software_factory.workspace import git


def test_upgrade_and_retrieval(factory, repo, tmp_path):
    old = tmp_path / "older.sqlite3"
    key = "1" * 32
    passed = "2" * 32
    revision = git(repo, "rev-parse", "HEAD").decode().strip()
    report = dict(
        repo=str(repo),
        run_id=key,
        base_commit=revision,
        status="failed",
        submitted="2025-01-02T00:00:00+00:00",
        verification_sha256="3" * 64,
        attempts=[
            dict(
                status="failed",
                project_checks=[dict(name="SECRET_MARKER", status="failed")],
                feedback="https://SECRET_MARKER.invalid/",
            )
        ],
    )
    with closing(sqlite3.connect(old)) as db, db:
        db.execute("CREATE TABLE tasks (id TEXT PRIMARY KEY,status TEXT,report TEXT)")
        db.execute(
            "INSERT INTO tasks VALUES(?,?,?)", (key, "failed", json.dumps(report))
        )
        db.execute(
            "INSERT INTO tasks VALUES(?,?,?)",
            (
                passed,
                "passed",
                json.dumps(
                    dict(
                        report,
                        run_id=passed,
                        attempts=[],
                        status="passed",
                        submitted="2025-01-03T00:00:00+00:00",
                    )
                ),
            ),
        )
    state = tmp_path / "state"
    state.mkdir()
    shutil.copyfile(old, state / "tasks.sqlite3")
    args = ["--repo", repo]
    raw = factory("findings", *args)
    assert "SECRET_MARKER" not in raw and str(repo) not in raw
    (item,) = json.loads(raw)
    assert item["check_sha256"] == findings.fingerprint("SECRET_MARKER")
    assert item["run_id"] == key and item["profile_sha256"] == "3" * 64
    assert factory("findings", *args) == raw
    assert json.loads(factory("findings", *args, "--out", tmp_path / "other")) == []
    assert json.loads(factory("findings", "--repo", repo.parent / "another")) == []
    factory("findings", *args, "--out", repo / "state", code=2)
    assert not (repo / "state").exists()
    link = [
        "link-finding",
        item["id"],
        *args,
        "--fix",
        revision,
        "--regression",
        "run",
        "--confirm",
    ]
    factory(*link, key, code=2)
    assert factory(*link, passed) == factory(*link, passed)
    linked = json.loads(factory("findings", item["id"], *args))
    assert linked.pop("correction")["confirming_run"] == passed and linked == item
    assert json.loads(factory("inspect", key)) == report


def test_observation_and_home(factory, repo, tmp_path):
    args = ["--repo", repo]
    state = json.loads(factory("doctor", *args, code=2))["storage"]
    assert state["mode"] == "temporary" and "warning" in state
    assert (
        findings.storage(Path("/home/example/.local/state"), "default")["mode"]
        == "persistent"
    )
    note = ["note-finding", "permission-denied", *args, "--evidence"]
    factory(*note, "https://SECRET_MARKER.invalid", code=2)
    event = factory(*note, "a" * 64).strip()
    assert factory(*note, "a" * 64).strip() == event
    (observation,) = json.loads(factory("findings", *args))
    assert observation["origin"] == "external" and observation["run_id"] is None
    assert json.loads(factory("status", "--json")) == []
    factory("bundle", "create", event, "--output", tmp_path / "bundle.tar", code=2)
    assert not (tmp_path / "bundle.tar").exists()
    assert b"SECRET_MARKER" not in (tmp_path / "state/tasks.sqlite3").read_bytes()


def test_image_link_and_private_replay(factory, repo, tmp_path, monkeypatch):
    from software_factory.verification import final_image

    profile = tmp_path / "check.toml"
    policy = f"""platform="linux/amd64"
uid=1234
timeout_seconds=2
probe_id="sha256:{"d" * 64}"
port=5000
path="/ready"
status=200
field="state"
value="ok"
# SECRET_MARKER
"""
    profile.write_text(policy)

    def check(ref, spec):
        return dict(
            status="failed" if ref == "bad" else "passed",
            category="service_exit" if ref == "bad" else "ready",
            image_id="sha256:" + "e" * 64,
        )

    monkeypatch.setattr(final_image, "check", check)

    def run(ref, code):
        return json.loads(
            factory(
                "verify-image",
                ref,
                "--repo",
                repo,
                "--verification",
                profile,
                code=code,
            )
        )

    bad = run("bad", 1)
    profile.write_text(policy.replace("1234", "4321"))
    unrelated = run("other", 0)
    args = [
        "link-finding",
        bad["run_id"],
        "--repo",
        repo,
        "--fix",
        bad["revision"],
        "--regression",
        "final-image",
        "--confirm",
    ]
    factory(*args, unrelated["run_id"], code=2)
    profile.write_text(policy)
    good = run("good", 0)
    linked = json.loads(factory(*args, good["run_id"]))
    assert (
        linked["status"] == "failed"
        and linked["correction"]["confirming_run"] == good["run_id"]
    )
    assert linked["correction"]["regression"] == "final-image"
    assert linked["correction"]["check_id"] == good["run_id"]
    assert json.loads(factory("inspect", bad["run_id"])) == bad
    bundle = tmp_path / "image.tar"
    factory("bundle", "create", bad["run_id"], "--output", bundle, code=2)
    assert not bundle.exists()
    database = tmp_path / "state/tasks.sqlite3"
    assert b"SECRET_MARKER" not in database.read_bytes()
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("UPDATE image_checks_v1 SET policy='{}'")
    assert "incompatible" in factory("replay", bad["run_id"], code=2)
