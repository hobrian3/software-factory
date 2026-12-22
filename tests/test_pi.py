import json
import os
import shutil
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

import pytest

from software_factory.agents import pi
from software_factory.agents.reviewer import ReviewInput
from software_factory.agents.roles import REVIEWERS
from software_factory.issue_delivery import Grant, resolve
from software_factory.review_result import ReviewResult

PASS = dict(schema_version=1, verdict="passed", summary="Reviewed", findings=[])
BINDING = dict(agent="pi", model="physical-test", profile="plain")


def stream(model, text):
    message = dict(
        role="assistant",
        content=[dict(type="text", text=text)],
        provider="factory-local",
        model=model,
        stopReason="stop",
    )
    messages = [dict(role="system"), dict(role="user"), message]
    return (
        [dict(type=k) for k in ("session", "agent_start", "turn_start")]
        + [dict(type="message_end", message=m) for m in messages]
        + [
            dict(type="turn_end", message=message, toolResults=[]),
            dict(type="agent_end", messages=messages, willRetry=False),
            dict(type="agent_settled", aborted=False),
        ]
    )


def encode(events):
    return b"\n".join(json.dumps(e).encode() for e in events)


@pytest.mark.parametrize(
    "bad",
    [
        "truncated",
        "tool",
        "retry",
        "model",
        "extra",
        "aborted",
        "malformed",
        "oversized",
    ],
)
def test_stream(bad):
    events = stream("physical-test", json.dumps(PASS))
    assert pi.response(encode(events), "physical-test") == (
        json.dumps(PASS).encode(),
        None,
    )
    if bad == "truncated":
        events.pop()
    if bad == "tool":
        events[-3]["toolResults"] = [1]
    if bad == "retry":
        events[-2]["willRetry"] = True
    if bad == "model":
        events[-3]["message"]["model"] = "another"
    if bad == "extra":
        events.insert(5, events[5])
    if bad == "aborted":
        events[-1]["aborted"] = True
    if bad == "malformed":
        events[3] = {}
    if bad == "oversized":
        events *= 500
    with pytest.raises(ValueError):
        pi.response(encode(events), "physical-test")


def grant(**kwargs):
    return Grant(
        host="github.com",
        target="a/b",
        repository_id=10,
        base="trunk",
        checkout="checkout",
        state="state",
        verification="approved",
        allowed_paths=["a.py"],
        acceptance_criteria=["ok"],
        **kwargs,
    )


def test_profile():
    for role in ("planner", "implementer"):
        with pytest.raises(ValueError):
            grant(agents={role: BINDING})
    for change in [
        dict(profile=None),
        dict(profile="unknown"),
        dict(model="active"),
        dict(model="local/active"),
        dict(model=None),
        dict(command="pi"),
    ]:
        with pytest.raises(ValueError):
            grant(agents={"reviewer": BINDING | change})
    g = grant(
        agents={"reviewer": BINDING},
        issue_agents={"11": {"reviewer": {"agent": "codex"}}},
    )
    assert resolve(g, 11).reviewer.model_dump() == {"agent": "codex", "model": None}
    assert resolve(g, 10).reviewer.model_dump() == BINDING


def test_cancellation(tmp_path):
    with pytest.raises(subprocess.TimeoutExpired):
        pi.execute(
            [sys.executable, "-c", "import time;time.sleep(30)"], {}, tmp_path, b"", 0.1
        )
    with pytest.raises(RuntimeError):
        pi.execute([sys.executable, "-c", "raise SystemExit(2)"], {}, tmp_path, b"", 3)


@pytest.fixture
def pi_endpoint(tmp_path, monkeypatch):
    root = tmp_path / "state/pi"
    root.mkdir(parents=True)
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append(data)
            result = PASS
            if "left.py" in json.dumps(data) and "test_integrity" in json.dumps(data):
                result = PASS | {
                    "findings": [
                        dict(
                            file="left.py",
                            line=1,
                            severity="low",
                            category="maintainability",
                            description="Unexplained value",
                            evidence="value=1",
                            recommendation="Document the switch",
                            suggested_test="Exercise both switch states",
                        )
                    ]
                }
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for delta, reason in [
                ({"role": "assistant", "content": json.dumps(result)}, None),
                ({}, "stop"),
            ]:
                event = dict(
                    id="test",
                    object="chat.completion.chunk",
                    created=1,
                    model="wrong" if data["model"] == "redirected" else data["model"],
                    choices=[dict(delta=delta, finish_reason=reason, index=0)],
                )
                self.wfile.write(("data: " + json.dumps(event) + "\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n")

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    settings = root / "plain.toml"
    settings.write_text(f"port={server.server_port}")
    settings.chmod(0o600)
    if source := os.getenv("FACTORY_TEST_PI_ROOT"):
        shutil.copytree(
            Path(source) / "node_modules", root / "node_modules", symlinks=True
        )
    else:
        package = root / "node_modules" / pi.PACKAGE
        (package / "dist/bundle").mkdir(parents=True)
        (package / "package.json").write_text(
            json.dumps(dict(name=pi.PACKAGE, version=pi.VERSION))
        )
        (package / "dist/bundle/cli.js").touch()
        node = tmp_path / "node"
        node.write_text(
            f"#!{sys.executable}\n"
            + """import sys,json,os,urllib.request
assert '--no-tools' in sys.argv and '--no-session' in sys.argv and '--no-extensions' in sys.argv
model=sys.argv[sys.argv.index('--model')+1]
payload=json.dumps(dict(model=model,messages=[sys.stdin.read()])).encode()
with urllib.request.urlopen(os.environ["FACTORY_COMPLETION"],data=payload,timeout=3) as r:
    reply=json.loads(r.readline()[6:])
    open("observed","w").write(reply["model"])
    text=reply['choices'][0]['delta']['content']
"""
            + __import__("inspect").getsource(stream)
            + "\nfor e in stream(model,text):print(json.dumps(e))\n"
        )
        node.chmod(0o700)
        monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    try:
        yield calls
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def test_pi_wire(tmp_path, pi_endpoint, monkeypatch):
    out = tmp_path / "state"
    monkeypatch.setenv("UNRELATED_MARKER", "PRIVATE_MARKER_123")
    approved = pi.runtime(out)[3]
    reviewer = pi.PiReviewer("physical-test", out=out, approved=approved)
    request = ReviewInput(
        task=None,
        base_commit="a",
        patch_sha256="b",
        diff="test-only",
        original={},
        candidate={},
        verification={"status": "passed"},
    )
    assert (
        ReviewResult.model_validate_json(reviewer.review(request, 15)).verdict
        == "passed"
    )
    assert reviewer.observed_model == "physical-test"
    with pytest.raises((ValueError, RuntimeError)):
        pi.PiReviewer("redirected", out=out, approved=approved).review(request, 15)
    assert pi_endpoint.pop()["model"] == "redirected"
    (out / "pi/plain.toml").write_text("port=1")
    with pytest.raises(ValueError):
        reviewer.review(request, 10)
    assert (
        len(pi_endpoint) == 1
        and pi_endpoint[0]["model"] == "physical-test"
        and not pi_endpoint[0].get("tools")
    )
    assert "PRIVATE_MARKER_123" not in json.dumps(pi_endpoint)


def test_other_wire_format(monkeypatch):
    class Other:
        usage = None

        def __init__(self, model):
            pass

        def review(self, request, timeout):
            result = {"accepted": False}
            return json.dumps(
                PASS
                | {
                    "verdict": "passed"
                    if result["accepted"]
                    else "insufficient_evidence"
                }
            ).encode()

    monkeypatch.setitem(REVIEWERS, "other", Other)
    assert (
        grant(agents={"reviewer": {"agent": "other"}}).agents.reviewer.agent == "other"
    )
    assert (
        ReviewResult.model_validate_json(
            REVIEWERS["other"](None).review(None, 1)
        ).verdict
        == "insufficient_evidence"
    )
