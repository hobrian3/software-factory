"""No network listener, workstation certificate store or real state required."""

import asyncio
import hashlib
import ipaddress
import json
import ssl
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from software_factory.cli import app
from software_factory.ui import lan
from software_factory.ui.summary import changes


def test_local_ignores_lan_profile(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    (tmp_path / "software-factory").mkdir()
    (tmp_path / "software-factory/lan.toml").write_text("invalid!")
    seen = []
    monkeypatch.setattr(
        "software_factory.ui.serve", lambda out, port, run: seen.append(port)
    )
    runner = CliRunner()
    for args in [[], ["--port", "0"], ["--port", "8765"]]:
        assert runner.invoke(app, ["ui", *args]).exit_code == 0
    assert seen == [0, 0, 8765]
    result = runner.invoke(app, ["ui", "--lan"])
    assert result.exit_code == 2 and "terminal" in result.output


@pytest.fixture
def profile(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    directory = tmp_path / "software-factory"
    directory.mkdir()
    path = directory / "lan.toml"
    path.write_text(f"""[ui.lan]
bind="192.168.1.42"
allowed_subnet="192.168.1.0/24"
port=8765
cert_file="{directory}/cert"
key_file="{directory}/key"
""")
    return path


def test_profile_and_identity(profile):
    def openssl(*args):
        subprocess.run(
            ["openssl", *args], cwd=profile.parent, check=True, capture_output=True
        )

    with pytest.raises(ValueError, match="PEM"):
        lan.Profile.load()
    openssl(
        "req",
        "-newkey",
        "rsa:2048",
        "-nodes",
        "-keyout",
        "key",
        "-out",
        "request",
        "-subj",
        "/CN=wrong.test",
    )

    def sign(days):
        Path(profile.parent / "san").write_text(
            "subjectAltName=DNS:factory.test,IP:192.168.1.42"
        )
        openssl(
            "x509",
            "-req",
            "-in",
            "request",
            "-signkey",
            "key",
            "-out",
            "cert",
            "-days",
            days,
            "-extfile",
            "san",
        )

    sign("1")
    assert lan.Profile.load().origin == "https://192.168.1.42:8765"
    original = profile.read_text()
    profile.write_text(original + 'hostname="factory.test"')
    assert lan.Profile.load(443).origin == "https://factory.test"
    assert lan.Profile.load(9876).host == "factory.test:9876"
    profile.write_text(original + 'hostname="wrong.test"')
    with pytest.raises(ValueError, match="alternative"):
        lan.Profile.load()
    profile.write_text(original)
    sign("0")
    with pytest.raises(ValueError, match="dates"):
        lan.Profile.load()
    openssl("genrsa", "-out", "key", "2048")
    with pytest.raises(ValueError, match="matching"):
        lan.Profile.load()


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("192.168.1.42", "0.0.0.0"),
        ("192.168.1.42", "192.168.2.5"),
        ("192.168.1.", "8.8.8."),
        ("192.168.1.0/24", "0.0.0.0/0"),
        ("8765", "0"),
        ("8765", "true"),
        ("key_file", "invalid"),
    ],
)
def test_invalid_profile(profile, old, new):
    profile.write_text(profile.read_text().replace(old, new))
    with pytest.raises(ValueError):
        lan.Profile.load()


def test_challenges_and_expiry():
    now = 0
    a = lan.Pairing(lambda: now)
    first = a.issue()
    second = a.issue()
    assert a.exchange("a", first)[0] == 403
    status, t = a.exchange("a", second.replace(" ", ""))
    assert status == 200 and t
    assert a.exchange("a", second)[0] == 403
    expired = a.issue()
    now += 120
    assert a.exchange("b", expired)[0] == 403
    blocked = a.issue()
    for _ in range(5):
        assert a.exchange("a", "")[0] == 403
    assert a.exchange("a", blocked)[0] == 429
    assert a.exchange("c", blocked)[0] == 403
    for i in range(23):
        assert a.exchange(str(i), "")[0] == 403
    assert a.exchange("another", a.issue())[0] == 429
    now = 1800
    a.prune()
    assert not a.sessions
    _, t = a.exchange("a", a.issue())
    a.sessions[t].active = now + 28799
    now += 28800
    a.prune()
    assert not a.sessions


def test_routes_and_revocation(tmp_path):
    now = 0
    access = lan.Pairing(lambda: now)
    profile = lan.Profile(
        "10.0.0.2",
        ipaddress.IPv4Network("10.0.0.0/24"),
        8765,
        "factory.test",
        ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER),
    )
    viewer = lan.application(profile, tmp_path, access)

    def request(
        path,
        status,
        cookie=b"",
        *,
        peer="10.0.0.3",
        host=profile.host,
        origin=profile.origin,
        body=None,
        method="GET",
    ):
        sent = []
        headers = [
            (b"host", host.encode()),
            (b"origin", origin.encode()),
            (b"cookie", cookie),
            (b"x-forwarded-for", b"10.0.0.3"),
            (b"content-type", b"application/json"),
        ]

        async def send(message):
            sent.append(message)

        async def receive():
            return dict(type="http.request", body=json.dumps(body).encode())

        asyncio.run(
            viewer(
                dict(
                    headers=headers,
                    client=(peer, 42),
                    path=path,
                    query_string=b"",
                    scheme="https",
                    method=method,
                ),
                receive,
                send,
            )
        )
        assert sent[0]["status"] == status
        h = dict(sent[0]["headers"])
        assert (
            h[b"cache-control"] == b"no-store"
            and b"access-control-allow-origin" not in h
        )
        return h.get(b"set-cookie", b""), sent[1]["body"]

    assert b"Pair this browser" in request("/", 200)[1]
    for path in ["/app.js", "/api/runs", "/api/secret/events"]:
        assert not request(path, 401)[1]

    def pair():
        code = access.issue()
        request("/pair", 403, origin="https://other.test", method="POST", body=code)
        token, _ = request("/pair", 200, method="POST", body=code)
        assert lan.FLAGS.encode() in token and b"Domain" not in token
        return token.split(b";")[0]

    first, second = pair(), pair()
    assert first != second
    request("/api/runs", 403, first, peer="10.1.2.3")
    request("/api/runs", 403, first, host="factory.test")
    request("/api/runs", 405, first, method="DELETE")
    request("/api/runs", 404, first, method="POST")
    request("/api/runs", 200, first)
    access.revoke("browser-1")
    request("/api/runs", 401, first)
    request("/api/runs", 200, second)
    assert b"Max-Age=0" in request("/signout", 204, second, method="POST")[0]
    request("/api/runs", 401, second)
    third = pair()
    now = 1799
    request("/api/runs", 200, third)
    now += 1
    request("/api/runs", 401, third)
    fourth = pair()
    now += 1799
    request("/active", 204, fourth, method="POST")
    now += 1
    request("/api/runs", 200, fourth)
    access.revoke("all")
    request("/api/runs", 401, fourth)


def test_lan_patch_counts_only(tmp_path):
    path = tmp_path / "attempts/001/change.patch"
    path.parent.mkdir(parents=True)
    raw = b"diff --git a/private b/private\n--- a/private\n+++ b/private\n@@ -1 +1 @@\n-prompt\n+private value\n"
    path.write_bytes(raw)
    attempt = dict(number=1, patch_sha256=hashlib.sha256(raw).hexdigest())
    assert changes(tmp_path, attempt) == dict(files=1, added=1, removed=1)
    path.write_bytes(raw + b"more")
    assert "notice" in changes(tmp_path, attempt)
