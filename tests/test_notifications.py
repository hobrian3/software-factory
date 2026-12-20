"""Synthetic decisions and local TLS receivers only."""

import json
import ssl
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from typer.testing import CliRunner

from software_factory import notifications as n
from software_factory.artifacts import Run, connect
from software_factory.cli import app
from software_factory.execution import worker
from software_factory.notification_report import sha


@pytest.fixture
def setup(tmp_path, monkeypatch):
    for key in ["FACTORY_OFFLINE", "UV_OFFLINE"]:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    config = n.config()
    config.mkdir(mode=0o700)
    repo = tmp_path / "checkout"
    repo.mkdir()
    out = tmp_path / "history"
    with closing(connect(out)) as db:
        yield Run(out, db), repo, out


def configure(
    repo, providers=("slack", "teams"), *, mode="summary", port=7777, ca=None
):
    config = n.config()
    profile = config / "notifications.toml"
    lines = []
    for provider in providers:
        secret = config / provider
        secret.write_text(f"https://127.0.0.1:{port}/{provider}?sig=PRIVATE_webhook")
        secret.chmod(0o600)
        lines.append(f"""[[routes]]
name="{provider}"
repository="{repo}"
provider="{provider}"
alias="Service A"
audience="Engineering"
authentication="webhook"
events=["blocked","attention","passed","failed"]
evidence="{mode}"
report_origin="https://reports.example.org"
webhook_file="{secret}"
""")
        if ca:
            lines.append(f'ca_file="{ca}"\n')
    profile.write_text("".join(lines))
    profile.chmod(0o600)
    return profile


def finish(run, repo, status="failed", *, kind="live", enroll=True):
    if enroll:
        n.enroll(run, repo)
    run.report.update(
        execution_type=kind,
        repo=str(repo),
        agent="fixture",
        base_commit="a" * 40,
        execution_seconds=24,
        runtime_images={"never_export": "PRIVATE_image"},
        task_id="PRIVATE_task",
        attempts=[
            dict(
                number=1,
                status=status,
                candidate_sha256="b" * 64,
                patch_sha256="c" * 64,
                project_checks=[
                    dict(
                        name="unit",
                        status="passed",
                        checks={"passed": 156},
                        stdout="PRIVATE_output",
                    ),
                    dict(
                        name="data",
                        status="failed",
                        checks={
                            "cases": {"restart": "failed", "PRIVATE_customer": "passed"}
                        },
                    ),
                ],
            )
        ],
    )
    run.finish(
        status,
        error="PRIVATE_input @channel",
        failure_class="operator_required"
        if status == "blocked"
        else "acceptance_failed",
    )
    n.collect(run.path.parent, run.db)


def test_disabled_historical_demo_and_wrong_repo(setup):
    run, repo, out = setup
    finish(run, repo)
    configure(repo)
    finish(Run(out, run.db), repo, kind="scripted")
    finish(Run(out, run.db), repo, enroll=False)
    finish(Run(out, run.db), repo.parent)
    assert not n.status(out)


def test_block_then_resume_and_preview(setup, monkeypatch):
    run, repo, out = setup
    configure(repo)
    finish(run, repo, "blocked")
    n.collect(out, run.db)
    rows = n.status(out)
    assert sorted(i["kind"] for i in rows) == [
        "attention",
        "attention",
        "blocked",
        "blocked",
    ]
    first = run.path / "notifications" / rows[0]["event"] / "manifest.json"
    frozen = first.read_bytes()

    def resume(record):
        record.report["attempts"].append(
            dict(number=2, candidate_sha256="d" * 64, status="passed")
        )
        record.finish("passed")

    monkeypatch.setattr(worker, "execute", resume)
    worker.drain(out, run.db, resume_id=run.path.name)
    assert len(n.status(out)) == 6
    assert first.read_bytes() == frozen
    assert json.loads(frozen)["candidate"] == "b" * 64
    assert (
        json.loads(n.saved(run.path, n.status(out)[0]["event"])[0])["candidate"]
        == "d" * 64
    )
    monkeypatch.setattr(n.updates, "notify", lambda: pytest.fail("unexpected update"))
    monkeypatch.setattr(n, "post", lambda *a: pytest.fail("unexpected send"))
    result = CliRunner().invoke(
        app, ["notify", "preview", run.path.name, "--out", str(out)]
    )
    assert result.exit_code == 0 and "PASSED" in result.output
    assert len(n.status(out)) == 6


def test_synthetic_webhooks_and_overlap(setup, monkeypatch, tmp_path):
    run, repo, out = setup
    ca = tmp_path / "issuer.pem"
    key = tmp_path / "key"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-keyout",
            key,
            "-out",
            ca,
            "-days",
            "1",
            "-subj",
            "/CN=Fixture",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
        ],
        check=True,
        capture_output=True,
    )
    observed = {}

    class Fixture(BaseHTTPRequestHandler):
        def do_POST(self):
            name = self.path.split("?")[0]
            observed.setdefault(name, []).append(
                json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            )
            if name == "/teams":
                return
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Fixture) as server:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(ca, key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        configure(repo, port=server.server_port, ca=ca)
        finish(run, repo)
        before = (run.path / "report.json").read_bytes()
        monkeypatch.setenv("FACTORY_OFFLINE", "1")
        n.send(out)
        assert not observed and {r["status"] for r in n.status(out)} == {"pending"}
        monkeypatch.delenv("FACTORY_OFFLINE")
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            with ThreadPoolExecutor(2) as pool:
                list(pool.map(n.send, [out, out]))
            n.send(out)
        finally:
            server.shutdown()
            thread.join()
    assert {r["destination"]: r["status"] for r in n.status(out)} == {
        "slack": "accepted",
        "teams": "uncertain",
    }
    (slack,) = observed["/slack"]
    (teams,) = observed["/teams"]
    assert (
        slack["blocks"][0]["text"]["type"] == "plain_text" and not slack["unfurl_links"]
    )
    assert teams["attachments"][0]["content"]["type"] == "AdaptiveCard"
    assert "FAILED" in slack["text"] and "Independent acceptance #2" in slack["text"]
    assert (
        "Repository check" in slack["text"]
        and "Evidence available locally" in slack["text"]
    )
    assert before == (run.path / "report.json").read_bytes()
    raw, page = n.saved(run.path, n.status(out)[0]["event"])
    assert json.loads(raw)["stages"][-1]["checks"][0]["counts"] == {"passed": 156}
    for marker in ("PRIVATE_", "@channel", str(repo), "127.0.0.1"):
        assert marker.encode() not in raw + page + json.dumps(observed).encode()


@pytest.mark.parametrize("mode", ["optional", "required"])
def test_publisher_receipt(setup, monkeypatch, mode):
    run, repo, out = setup
    configure(repo, ("teams",), mode=mode)
    finish(run, repo)
    messages = []
    monkeypatch.setattr(
        n, "post", lambda _, pem, body: messages.append(body) or "accepted"
    )
    n.send(out)
    (row,) = n.status(out)
    if mode == "optional":
        assert (
            b"Shared report unavailable" in messages[0] and b"https:" not in messages[0]
        )
        return
    assert row["status"] == "held" and not messages
    event = row["event"]
    path = n.config() / "receipts" / event / "teams.json"
    path.parent.mkdir(parents=True)
    checksum = sha(n.saved(run.path, event)[1])
    link = f"https://reports.example.org/reports/{event}/{checksum}/report.html"
    for url in ("https://localhost/report", link):
        path.write_text(
            json.dumps(dict(url=url, access="authenticated", audience="Engineering"))
        )
        path.chmod(0o600)
        with run.db:
            run.db.execute("UPDATE notifications SET due=0")
        n.send(out)
        assert len(messages) == int(url == link)
    assert link.encode() in messages[0]


@pytest.mark.parametrize("change", ["remove", "replace", "tamper", "expired"])
def test_authorization_before_dispatch(setup, monkeypatch, change):
    run, repo, out = setup
    profile = configure(repo, ("slack",))
    finish(run, repo)
    if change == "remove":
        profile.unlink()
    if change == "replace":
        (n.config() / "slack").write_text("https://127.0.0.1/other")
    if change == "tamper":
        next(run.path.glob("notifications/*/report.html")).write_text("modified")
    if change == "expired":
        with run.db:
            run.db.execute("UPDATE notifications SET expires=0")
    monkeypatch.setattr(n, "post", lambda *a: pytest.fail("unauthorized send"))
    n.send(out)
    assert n.status(out)[0]["status"] == (
        "expired" if change == "expired" else "failed"
    )


def test_retry_limit_and_invalid_auth(setup, monkeypatch, capsys):
    run, repo, out = setup
    p = configure(repo, ("slack",))
    p.write_text(
        p.read_text().replace('authentication="webhook"', 'authentication="tenant"')
    )
    n.enroll(run, repo)
    assert "Invalid notification route disabled" in capsys.readouterr().err
    configure(repo, ("slack",))
    finish(run, repo)
    monkeypatch.setattr(n, "post", lambda *a: "pending")
    for _ in range(4):
        with run.db:
            run.db.execute("UPDATE notifications SET due=0")
        n.send(out)
    (row,) = n.status(out)
    assert row["status"] == "failed" and row["attempts"] == 3


def test_submission_and_queue_failure_preserve_verdict(
    setup, factory, repo, example, monkeypatch
):
    _, _, out = setup
    configure(repo, ("slack",))
    monkeypatch.setenv("FACTORY_OFFLINE", "1")
    monkeypatch.setitem(worker.LIVE_AGENTS, "fixture", object)
    monkeypatch.setattr(worker, "execute", lambda run: run.finish("passed"))
    args = ("run", "--repo", repo, "--task", example / "task.toml", "--out", out)
    factory(*args, "--demo")
    assert n.status(out) == []
    factory(*args, "--agent", "fixture")
    (row,) = n.status(out)
    assert row["kind"] == "passed"

    def unavailable(*_args):
        raise OSError("PRIVATE_message")

    monkeypatch.setattr(n, "documents", unavailable)
    output = factory(*args, "--agent", "fixture")
    assert "passed after" in output and "PRIVATE_message" not in output
    assert len(n.status(out)) == 1


def test_approved_names_only_and_frozen_digest(setup, monkeypatch):
    run, repo, out = setup
    profile = configure(repo, ("slack",))
    profile.write_text(profile.read_text() + 'approved_files=["processor.py"]\n')
    path = run.path / "attempts/001/change.patch"
    path.parent.mkdir(parents=True)
    path.write_bytes(
        b"diff --git a/processor.py b/processor.py\n--- a/processor.py\n+++ b/processor.py\n@@ -1 +1 @@\n-old\n+replacement\ndiff --git a/other.py b/other.py\n"
    )
    n.enroll(run, repo)
    run.report.update(
        execution_type="live",
        repo=str(repo),
        attempts=[dict(number=1, status="failed", patch_sha256=sha(path.read_bytes()))],
    )
    run.finish("failed")
    n.collect(out, run.db)
    (row,) = n.status(out)
    raw, page = n.saved(run.path, row["event"])
    assert json.loads(raw)["stages"][1]["approved_files"] == ["processor.py"]
    assert b"other.py" not in page + raw and b"replacement" not in page + raw
    path.unlink()
    assert n.saved(run.path, row["event"]) == [raw, page]


@pytest.mark.parametrize("provider", ["slack", "teams"])
@pytest.mark.parametrize("event", ["blocked", "attention"])
def test_operator_block_separate_from_verification(setup, provider, event):
    run, repo, _ = setup
    finish(run, repo, "blocked", enroll=False)
    run.report["error"] = (
        "Missing executable or input file: /tmp/PRIVATE_input @channel"
    )
    run.save()
    report = n.decision(run, "Fixture")
    payload = n.render(report, provider, event)
    if provider == "slack":
        text = payload["text"]
        assert text == payload["blocks"][0]["text"]["text"]
    else:
        text = "\n".join(
            item["text"] for item in payload["attachments"][0]["content"]["body"]
        )
    assert "Blocker · Missing executable or input file" in text.splitlines()
    assert "Verification · Independent acceptance #2 · failed" in text.splitlines()
    assert all(
        marker not in json.dumps(payload) for marker in ("/tmp/", "PRIVATE", "@channel")
    )
    report["reason"] = "Untrusted diagnostic"
    fallback = json.dumps(n.render(report, provider, event))
    assert "Untrusted diagnostic" not in fallback and "Reason unavailable" in fallback
