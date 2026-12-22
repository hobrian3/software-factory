import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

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
    assert "private state outside" in factory(
        "findings", *args, "--out", repo / "state", code=2
    )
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
    assert "later passing check" in factory(*link, key, code=2)
    assert "original check and verification profile" in factory(*link, passed, code=2)
    with closing(sqlite3.connect(state / "tasks.sqlite3")) as db, db:
        assert not db.execute("SELECT * FROM finding_links_v1").fetchall()
        db.execute(
            "INSERT INTO finding_links_v1 VALUES(?,?,?,?)",
            (item["id"], revision, findings.fingerprint("run"), passed),
        )
    linked = json.loads(factory("findings", item["id"], *args))
    assert linked["correction"]["verification"] == "unverified"
    assert linked.pop("correction")["confirming_run"] == passed and linked == item
    assert json.loads(factory("inspect", key)) == report
    # Whole-run associations for observations are operator assertions only.
    note = factory(
        "note-finding", "check-failure", *args, "--evidence", "b" * 64
    ).strip()
    with closing(sqlite3.connect(state / "tasks.sqlite3")) as db, db:
        db.execute(
            "UPDATE finding_notes_v1 SET created=?", ("2025-01-01T00:00:00+00:00",)
        )
    link[1] = note
    assert (
        json.loads(factory(*link, passed))["correction"]["verification"] == "unverified"
    )
    assert factory(*link, passed) == factory("findings", note, *args)


def test_observation_and_home(factory, repo, tmp_path):
    args = ["--repo", repo]
    state = json.loads(factory("doctor", *args, code=2))["storage"]
    assert state["mode"] == "temporary" and "warning" in state
    assert (
        findings.storage(Path("/home/example/.local/state"), "default")["mode"]
        == "persistent"
    )
    note = ["note-finding", "permission-denied", *args, "--evidence"]
    assert "opaque evidence" in factory(*note, "https://SECRET_MARKER.invalid", code=2)
    event = factory(*note, "a" * 64).strip()
    assert factory(*note, "a" * 64).strip() == event
    (observation,) = json.loads(factory("findings", *args))
    assert observation["origin"] == "external" and observation["run_id"] is None
    assert json.loads(factory("status", "--json")) == []
    assert "Unknown run ID" in factory(
        "bundle", "create", event, "--output", tmp_path / "bundle.tar", code=2
    )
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
        if ref == "blocked":
            return dict(status="blocked", category="probe_unavailable")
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
    assert "original check and verification profile" in factory(
        *args, unrelated["run_id"], code=2
    )
    profile.write_text(policy)
    assert "later passing check" in factory(*args, run("blocked", 2)["run_id"], code=2)
    with monkeypatch.context() as patch:
        patch.setattr(final_image, "verifier", lambda: "f" * 64)
        assert "Incompatible verification evidence" in factory(
            *args, run("other", 0)["run_id"], code=2
        )
    good = run("good", 0)
    linked = json.loads(factory(*args, good["run_id"]))
    assert (
        linked["status"] == "failed"
        and linked["correction"]["confirming_run"] == good["run_id"]
    )
    assert linked["correction"]["verification"] == "verified"
    assert linked["correction"]["regression"] == "final-image"
    assert linked["correction"]["check_id"] == good["run_id"]
    assert json.loads(factory("inspect", bad["run_id"])) == bad
    bundle = tmp_path / "image.tar"
    assert "Unknown run ID" in factory(
        "bundle", "create", bad["run_id"], "--output", bundle, code=2
    )
    assert not bundle.exists()
    database = tmp_path / "state/tasks.sqlite3"
    assert b"SECRET_MARKER" not in database.read_bytes()
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("UPDATE image_checks_v1 SET policy='{}'")
    assert "incompatible" in factory("replay", bad["run_id"], code=2)


def test_commit_evidence(factory, repo, tmp_path):
    head = git(repo, "rev-parse", "HEAD").decode().strip()
    note = ["note-finding", "check-failure", "--repo", repo, "--evidence", "a" * 64]
    attached = factory(*note)
    git(repo, "checkout", "--detach", head)
    assert factory(*note) == attached
    for ref in (
        "ref: refs/heads/unborn",
        "d" * 40,
        git(repo, "rev-parse", "HEAD^{tree}").decode().strip(),
    ):
        (repo / ".git/HEAD").write_text(ref + "\n")
        assert "existing Git commit" in factory(*note, code=2)
        assert "existing Git commit" in factory(
            "verify-image",
            "example",
            "--repo",
            repo,
            "--verification",
            tmp_path / "unused",
            code=2,
        )
    assert len(json.loads(factory("findings", "--repo", repo))) == 1


@pytest.mark.docker
def test_project_confirmation(factory, repo, tmp_path, monkeypatch):
    from software_factory import replay

    profile = tmp_path / "profile.toml"
    policy = """version=1
[harness]
capabilities=["commands"]
[[harness.commands]]
name="regression"
image="python:3.12-slim"
command=["python","-I","-c","import pathlib; assert pathlib.Path('fixed').is_file()"]
"""

    def record(text=policy, code=0):
        profile.write_text(text)
        return json.loads(
            factory(
                "verify", "--json", "--verification", profile, "--repo", repo, code=code
            )
        )

    failed = record(code=1)
    key = failed["run_id"] + "-1-1"

    def link(run, name="regression", code=2, fix=None):
        return factory(
            "link-finding",
            key,
            "--repo",
            repo,
            "--fix",
            fix or run["base_commit"],
            "--confirm",
            run["run_id"],
            "--regression",
            name,
            code=code,
        )

    link(record(code=1))
    (repo / "fixed").touch()
    git(repo, "add", "fixed")
    git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        "correction",
    )
    link(record(policy.replace("regression", "another")), "another")
    link(record(policy.replace("assert pathlib.Path('fixed').is_file()", "pass")))
    with monkeypatch.context() as patch:
        environment = replay.environment()
        patch.setattr(
            replay, "environment", lambda: dict(environment, verifier_sha256="f" * 64)
        )
        link(record())
    good = record()
    link(good, fix=failed["base_commit"])
    link(good, fix="d" * 40)
    link(good, fix=git(repo, "rev-parse", "HEAD^{tree}").decode().strip())
    assert "correction" not in json.loads(factory("findings", key, "--repo", repo))
    linked = link(good, code=0)
    assert linked == link(good, code=0)
    assert json.loads(linked)["correction"]["verification"] == "verified"
    assert "already linked" in link(record())
    assert factory("findings", key, "--repo", repo) == linked
    (tmp_path / "state" / good["run_id"] / "manifest.json").unlink()
    previous = json.loads(factory("findings", key, "--repo", repo))
    assert previous["status"] == "failed"
    assert previous["correction"]["verification"] == "unverified"
