"""Offline checks for status-aware GitHub requests."""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from software_factory import actions_controller, downstream
from software_factory import host_github as host

ROUTE = "pulls/7/merge-async"
BODY = dict(
    sha="a" * 40, merge_method="merge", merge_action="direct_merge", bypass_rules=False
)


@pytest.fixture
def transport(monkeypatch):
    monkeypatch.delenv("FACTORY_OFFLINE", raising=False)
    monkeypatch.delenv("UV_OFFLINE", raising=False)
    context = SimpleNamespace(repo="example/project", mode="merge")
    client = actions_controller.Client(context, "ghs_synthetic", 123)
    client._tls = object()
    connection = MagicMock()
    monkeypatch.setattr(host.http.client, "HTTPSConnection", connection)
    reply = connection.return_value.getresponse.return_value
    reply.read.return_value = b'{"message":"synthetic"}'
    return client, connection.return_value, reply


@pytest.mark.parametrize("status", [200, 202, 409])
def test_single_authorized_request_preserves_status(transport, status):
    client, conn, reply = transport
    reply.status = status
    path = f"{client.prefix}/{ROUTE}"
    client.write = ("PUT", ROUTE, BODY)
    assert client.response("PUT", path, BODY) == (status, {"message": "synthetic"})
    with pytest.raises(downstream.Hold):
        client.response("PUT", path, BODY)
    conn.request.assert_called_once()
    method, target, data, headers = conn.request.call_args.args
    assert (method, target, json.loads(data)) == ("PUT", "/" + path, BODY)
    assert headers["X-GitHub-Api-Version"] == "2022-11-28"
    conn.close.assert_called_once()
    assert client.calls == 1


def test_read_uses_repository_scope(transport):
    client, conn, reply = transport
    reply.status = 200
    with pytest.raises(host.Error):
        client.response("GET", "repos/example/other/pulls/7")
    path = f"{client.prefix}/pulls/7"
    assert client.response("GET", path) == (200, {"message": "synthetic"})
    conn.request.assert_called_once()
    assert conn.request.call_args.args[:3] == ("GET", "/" + path, None)


@pytest.mark.parametrize("status", [202, 409])
def test_legacy_request_still_rejects_async_statuses(transport, status):
    client, conn, reply = transport
    reply.status = status
    client.write = ("PUT", ROUTE, BODY)
    with pytest.raises(host.Error, match="request failed"):
        client.request(f"{client.prefix}/{ROUTE}", BODY, method="PUT")
    conn.request.assert_called_once()


@pytest.mark.parametrize("status", [202, 409, 503])
def test_invalid_response_never_retries(transport, status):
    client, conn, reply = transport
    reply.status = status
    reply.read.return_value = b"not JSON"
    client.write = ("PUT", ROUTE, BODY)
    with pytest.raises(host.Error):
        client.response("PUT", f"{client.prefix}/{ROUTE}", BODY)
    conn.request.assert_called_once()
    conn.close.assert_called_once()
    assert client.write is None
