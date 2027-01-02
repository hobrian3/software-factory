"""Offline HTTPS checks for the built-in Actions controller."""

import json
import ssl
import subprocess
from types import SimpleNamespace

import pytest

from software_factory import actions_controller, downstream
from software_factory import host_github as host

TOKEN = "ghs_synthetic-token"


@pytest.fixture
def client():
    context = SimpleNamespace(
        repo="example/project", ref="refs/heads/main", mode="merge"
    )
    return actions_controller.Client(context, TOKEN, 123)


class Response:
    def __init__(self, content, status=200, **headers):
        self.status, self.content, self.headers = status, content, headers

    def getheader(self, key, default=None):
        return self.headers.get(key, default)

    def read(self, limit):
        if isinstance(self.content, Exception):
            raise self.content
        return json.dumps(self.content).encode()[:limit]


@pytest.fixture
def api(monkeypatch):
    mock = SimpleNamespace(calls=[], responses=[], contexts=[])

    class Connection:
        def __init__(self, domain, timeout, context):
            mock.contexts.append(context)
            assert (
                domain == "api.github.com"
                and 0 < timeout <= 30
                and context.check_hostname
            )

        def request(self, method, path, body, headers):
            assert headers["Authorization"] == "Bearer " + TOKEN
            payload = json.loads(body) if body else None
            mock.calls.append((method, path, payload))
            self.response = mock.responses.pop(0)

        def getresponse(self):
            return self.response

        def close(self):
            pass

    monkeypatch.delenv("FACTORY_OFFLINE", raising=False)
    monkeypatch.delenv("UV_OFFLINE", raising=False)
    monkeypatch.setenv("GH_TOKEN", "unrelated")
    monkeypatch.setattr(host.http.client, "HTTPSConnection", Connection)
    return mock


@pytest.mark.parametrize("flag", ["FACTORY_OFFLINE", "UV_OFFLINE"])
def test_offline_blocks_request(api, client, monkeypatch, flag):
    monkeypatch.setenv(flag, "1")
    with pytest.raises(host.Error, match="offline"):
        client.get("")
    assert not api.contexts


def test_job_transport_and_single_use_write(api, client):
    api.responses.extend([Response([]), Response({}), Response({"id": 1}, 201)])
    assert client.get("pulls") == []
    query = downstream.branch_rule_request(client.context.repo, "main")
    assert client.request("graphql", query) == {}
    route = "statuses/" + "a" * 40
    payload = {"state": "success"}
    client.write = ("POST", route, payload)
    assert client.request(f"{client.prefix}/{route}", payload) == {"id": 1}
    with pytest.raises(downstream.Hold):
        client.request(f"{client.prefix}/{route}", payload)
    assert api.calls == [
        ("GET", "/repos/example/project/pulls", None),
        ("POST", "/graphql", query),
        ("POST", f"/repos/example/project/{route}", payload),
    ]
    assert len(set(api.contexts)) == 1


@pytest.mark.parametrize(
    "path",
    [
        "repos/example/project2",
        "repos/example/project/%2e%2e/other",
        "repos/example/project/%252e%252e/other",
        "installation/repositories?per_page=2",
    ],
)
def test_reject_out_of_scope_reads(api, client, path):
    with pytest.raises(host.Error):
        client.request(path)
    assert not api.calls


def test_reject_graphql_mutation_and_other_repo(api, client):
    query = downstream.branch_rule_request(client.context.repo, "main")
    with pytest.raises(host.Error):
        client.request("graphql", query | {"query": "query(){} mutation{}"})
    with pytest.raises(host.Error):
        client.request(
            "graphql", downstream.branch_rule_request("example/other", "main")
        )
    assert not api.calls


@pytest.fixture
def corporate_ca(tmp_path):
    cert, key = tmp_path / "corporate.pem", tmp_path / "key"
    subprocess.run(
        [
            "openssl",
            "req",
            "-new",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-keyout",
            str(key),
            "-out",
            str(cert),
            "-subj",
            "/CN=Corporate proxy",
            "-addext",
            "basicConstraints=CA:TRUE",
            "-addext",
            "subjectAltName=DNS:api.github.com",
        ],
        check=True,
    )
    directory = tmp_path / "certs"
    directory.mkdir()
    (directory / cert.name).symlink_to(cert)
    subprocess.run(["openssl", "rehash", directory], check=True)
    return cert, directory, key


def _handshake(tls, cert, key, hostname):
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(cert, key)
    incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
    client = tls.wrap_bio(incoming, outgoing, server_hostname=hostname)
    peer = server.wrap_bio(outgoing, incoming, server_side=True)
    for _ in range(5):
        for endpoint in (client, peer):
            try:
                endpoint.do_handshake()
            except ssl.SSLWantReadError:
                continue
            if endpoint is client:
                return
    pytest.fail("TLS handshake did not complete")


@pytest.mark.parametrize("store", ["file", "directory"])
def test_system_ca_sources(client, monkeypatch, corporate_ca, tmp_path, store):
    cert, directory, key = corporate_ca
    missing = tmp_path / "missing"
    monkeypatch.setenv("SSL_CERT_FILE", str(missing))
    monkeypatch.setenv("SSL_CERT_DIR", str(missing))
    paths = ssl.get_default_verify_paths()._replace(
        openssl_cafile=str(cert if store == "file" else missing),
        openssl_capath=str(directory if store == "directory" else missing),
    )
    monkeypatch.setattr(ssl, "get_default_verify_paths", lambda: paths)
    tls = client._tls
    assert tls.check_hostname and tls.verify_mode == ssl.CERT_REQUIRED
    _handshake(tls, cert, key, "api.github.com")
    with pytest.raises(ssl.SSLCertVerificationError):
        _handshake(tls, cert, key, "wrong.example")


@pytest.mark.parametrize(
    "store", ["missing", "empty", "unhashed", "bad_hash", "bad_file"]
)
def test_no_system_ca_rejects_environment_trust(
    api, client, monkeypatch, corporate_ca, tmp_path, store
):
    cert, directory, _ = corporate_ca
    monkeypatch.setenv("SSL_CERT_FILE", str(cert))
    monkeypatch.setenv("SSL_CERT_DIR", str(directory))
    bundle, hashes = tmp_path / "bundle", tmp_path / "hashes"
    if store != "missing":
        hashes.mkdir()
    if store == "unhashed":
        (hashes / cert.name).symlink_to(cert)
    if store == "bad_hash":
        (hashes / "01234567.0").write_text("not a certificate")
    if store == "bad_file":
        bundle.write_text("not a certificate")
    paths = ssl.get_default_verify_paths()._replace(
        openssl_cafile=str(bundle), openssl_capath=str(hashes)
    )
    monkeypatch.setattr(ssl, "get_default_verify_paths", lambda: paths)
    with pytest.raises(host.Error, match="system CA"):
        client.get("")
    assert not api.calls


def test_certificate_failure_diagnostic(api, client):
    api.responses.append(Response(ssl.SSLCertVerificationError("private details")))
    with pytest.raises(host.Error, match="TLS certificate verification") as exc:
        client.get("")
    assert "private details" not in str(exc.value)


@pytest.mark.parametrize("status", [401, 403])
def test_access_denial_does_not_signal_quota(client, api, status):
    api.responses.append(Response({"message": TOKEN}, status))
    with pytest.raises(host.AccessDenied) as exc:
        client.get("")
    assert TOKEN not in str(exc.value)
    assert exc.value.retry_after is None


@pytest.mark.parametrize(
    "response,delay",
    [
        (Response({}, 429), 60),
        (Response({}, 403, **{"Retry-After": "17"}), 17),
        (Response({}, 403, **{"X-RateLimit-Remaining": "0"}), 60),
        (Response({"message": "You have exceeded a secondary rate limit."}, 403), 60),
        (Response({"message": "API rate limit exceeded"}, 403), 60),
        (Response({"message": "Triggered an abuse detection mechanism."}, 403), 60),
    ],
)
def test_quota_and_secondary_limit_backoff(client, api, response, delay):
    api.responses.append(response)
    with pytest.raises(host.Error) as exc:
        client.get("")
    assert exc.value.retry_after == delay


def test_budget_and_no_retry_or_redirect(client, api, monkeypatch):
    monkeypatch.setattr(host.time, "time", lambda: 1000)
    for response, delay in [
        (Response(TOKEN, 307, Location="https://elsewhere.invalid"), None),
        (Response(TOKEN, 429, **{"Retry-After": "14"}), 14),
        (
            Response(
                TOKEN,
                403,
                **{"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1020"},
            ),
            20,
        ),
        (Response(TimeoutError(TOKEN)), None),
    ]:
        api.responses.append(response)
        with pytest.raises(host.Error) as exc:
            client.get("")
        assert TOKEN not in str(exc.value) and exc.value.retry_after == delay
    client.calls = 400
    with pytest.raises(host.Error):
        client.get("")
    client.calls, client.deadline = 0, 0
    with pytest.raises(host.Error):
        client.get("")
    assert len(api.calls) == 4


def test_response_budget(client, api, monkeypatch):
    monkeypatch.setattr(host, "_LIMIT", 2)
    api.responses.extend([Response({}), Response([1])])
    assert client.get("") == {}
    with pytest.raises(host.Error):
        client.get("")
