"""GitHub.com HTTPS transport for the built-in Actions job. No redirects or retries."""

import http.client
import json
import os
import re
import ssl
import time
from functools import cached_property
from pathlib import Path
from urllib.parse import unquote

from . import downstream, updates

_LIMIT = 16 * 1024 * 1024


class Error(ValueError):
    def __init__(self, message, retry_after=None):
        super().__init__(message)
        self.retry_after = retry_after


class AccessDenied(Error):
    """Authentication or permission failure without a quota signal."""


def _require(ok):
    if not ok:
        raise Error("Invalid GitHub request or response")


def _has_hashed_ca(directory):
    # OpenSSL loads capath entries lazily. Probe separately so only OpenSSL's
    # hash lookup can select a directory certificate during the handshake.
    for entry in Path(directory).iterdir():
        if re.fullmatch(r"[0-9a-f]{8}\.0", entry.name) and entry.is_file():
            probe = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            try:
                probe.load_verify_locations(cafile=entry)
            except OSError:
                continue
            if probe.cert_store_stats()["x509_ca"]:
                return True
    return False


def _rate_limit(response):
    delay = response.getheader("Retry-After", "")
    reset = response.getheader("X-RateLimit-Reset", "")
    if re.fullmatch(r"[0-9]{1,10}", delay):
        return max(1, int(delay))
    if response.getheader("X-RateLimit-Remaining") == "0":
        if re.fullmatch(r"[0-9]{1,12}", reset):
            return max(1, int(reset) - int(time.time()))
        return 60
    if response.status == 429:
        return 60
    # A secondary limit can lack retry headers. Ordinary 403s must still alert.
    try:
        body = json.loads(response.read(8192))
    except (ValueError, RecursionError):
        return None
    message = body.get("message") if isinstance(body, dict) else None
    if isinstance(message, str) and any(
        marker in message.lower()
        for marker in ("secondary rate limit", "rate limit exceeded", "abuse detection")
    ):
        return 60
    return None


class Client(downstream.GitHub):
    """The Actions controller supplies the job token and authorizes each write."""

    @cached_property
    def _tls(self):
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        # Use compiled system paths, never SSL_CERT_FILE or SSL_CERT_DIR.
        paths = ssl.get_default_verify_paths()
        cafile, capath = paths.openssl_cafile, paths.openssl_capath
        try:
            if cafile and os.path.isabs(cafile) and os.path.isfile(cafile):
                tls.load_verify_locations(cafile=cafile)
            has_dir = capath and os.path.isabs(capath) and os.path.isdir(capath)
            if has_dir:
                tls.load_verify_locations(capath=capath)
            if tls.cert_store_stats()["x509_ca"] or (
                has_dir and _has_hashed_ca(capath)
            ):
                return tls
        except OSError:
            pass
        raise Error("GitHub TLS: check the system CA bundle or hashed CA directory")

    def _send(self, token, method, path, payload=None, *, with_status=False):
        if updates.offline():
            raise Error("GitHub access disabled in offline mode")
        remaining = self.deadline - time.monotonic()
        if self.calls >= 400 or remaining <= 0:
            raise Error("GitHub request budget exhausted")
        self.calls += 1
        headers = {
            "Authorization": "Bearer " + token,
            "User-Agent": "FactoryLight",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        try:
            body = None
            if payload is not None:
                headers["Content-Type"] = "application/json"
                body = json.dumps(payload, allow_nan=False).encode()
            conn = http.client.HTTPSConnection(
                "api.github.com", timeout=min(30, remaining), context=self._tls
            )
            try:
                conn.request(method, "/" + path, body, headers)
                response = conn.getresponse()
                if response.status in (401, 403, 429):
                    delay = None if response.status == 401 else _rate_limit(response)
                    if delay is None:
                        raise AccessDenied("GitHub access denied")
                    raise Error("GitHub rate limited", delay)
                accepted = (200, 202, 409) if with_status else (200, 201)
                if response.status not in accepted:
                    raise Error("GitHub request failed")
                raw = response.read(_LIMIT + 1)
                _require(len(raw) <= _LIMIT and time.monotonic() < self.deadline)
                result = json.loads(raw)
                _require(isinstance(result, (list, dict)))
                if with_status:
                    return response.status, result
                return result, response.getheader("ETag")
            finally:
                conn.close()
        except Error:
            raise
        except ssl.SSLCertVerificationError:
            raise Error(
                "GitHub TLS certificate verification failed: check the system CA "
                "trust, certificate chain and clock"
            ) from None
        except (
            OSError,
            http.client.HTTPException,
            ValueError,
            TypeError,
            RecursionError,
            OverflowError,
        ):
            raise Error("GitHub transport or response failure") from None

    def _validate(self, method, path, payload):
        if payload is None:
            _require(method in ("GET", "POST") and isinstance(path, str))
            _require(path == self.prefix or path.startswith(self.prefix + "/"))
            route = unquote(path.partition("?")[0])
            _require(
                "\\" not in route
                and "%" not in route
                and not {".", ".."}.intersection(route.split("/"))
            )
            method = "GET"
        elif path == "graphql":
            _require(method == "POST" and isinstance(payload, dict))
            query, variables = payload.get("query"), payload.get("variables")
            _require(
                isinstance(query, str)
                and query.startswith("query(")
                and "mutation" not in query.lower()
            )
            _require(
                isinstance(variables, dict)
                and [variables.get("owner"), variables.get("name")]
                == self.context.repo.split("/")
            )
        else:
            _require(
                isinstance(path, str)
                and path.startswith(self.prefix + "/")
                and isinstance(payload, dict)
            )
            self._authorize(method, path[len(self.prefix) + 1 :], payload)
        return method

    def request(self, path, payload=None, *, method="POST"):
        method = self._validate(method, path, payload)
        return self._send(self._token, method, path, payload)[0]

    def response(self, method, path, body=None):
        """Return the HTTP status and JSON for one repository request."""
        _require((method == "GET") == (body is None) and path != "graphql")
        self._validate(method, path, body)
        return self._send(self._token, method, path, body, with_status=True)
