"""Bounded HTTPS reads for operator-approved endpoints. Also used by the build probe."""

import base64
import http.client
import json
import re
import socket
import ssl
from pathlib import Path
from urllib.parse import unquote, urlsplit


class RegistryError(ValueError):
    """Only fixed, non-sensitive diagnostics may cross the CLI boundary."""

    def __init__(self, message, *, reason=None):
        super().__init__(message)
        self.reason = reason


def endpoint(url):
    try:
        parsed = urlsplit(url)
        if (
            not re.fullmatch(
                r"https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?/[a-zA-Z0-9_@.+/-]*", url
            )
            or not parsed.hostname
            or parsed.port == 0
            or {"..", "."}.intersection(parsed.path.split("/"))
            or "//" in parsed.path
        ):
            raise ValueError
    except ValueError:
        raise RegistryError(
            "Expected an approved HTTPS registry without credentials or query"
        ) from None
    return parsed


def trust(pem):
    try:
        # Avoid ambient SSLKEYLOGFILE and per-process trust overrides.
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        if pem:
            if b"PRIVATE KEY" in pem or pem.count(
                b"-----BEGIN CERTIFICATE-----"
            ) != pem.count(b"-----END CERTIFICATE-----"):
                raise ValueError
            context.load_verify_locations(cadata=pem.decode("ascii"))
            if not context.get_ca_certs():
                raise ValueError
            return context
        paths = ssl.get_default_verify_paths()
        context.load_verify_locations(
            cafile=paths.openssl_cafile
            if Path(paths.openssl_cafile).is_file()
            else None,
            capath=paths.openssl_capath,
        )
        return context
    except (ValueError, OSError):
        raise RegistryError("Invalid PEM CA bundle") from None


def fetch(base, url, ca, proxy="", token="", *, probe=False):
    target = endpoint(url)
    if not url.startswith(base):
        raise RegistryError("Unapproved registry origin or path")
    context = trust(ca)
    headers = {"Accept": "text/html" if url.endswith("/") else "*/*"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if proxy:
        address = urlsplit(proxy)
        if (
            address.scheme != "http"
            or not address.hostname
            or address.path not in ("", "/")
            or address.query
            or address.fragment
        ):
            raise RegistryError("Expected an HTTP CONNECT proxy")
        tunnel = {}
        if address.username:
            auth = unquote(address.username) + ":" + unquote(address.password or "")
            tunnel["Proxy-Authorization"] = (
                "Basic " + base64.b64encode(auth.encode()).decode()
            )
        conn = http.client.HTTPSConnection(
            address.hostname, address.port or 80, context=context, timeout=4
        )
        conn.set_tunnel(target.hostname, target.port or 443, headers=tunnel)
    else:
        conn = http.client.HTTPSConnection(
            target.hostname, target.port, timeout=4, context=context
        )
    try:
        conn.request("GET", target.path, headers=headers)
        response = conn.getresponse()
        if 300 <= response.status < 400:
            raise RegistryError("Registry redirect refused")
        if response.status == 407:
            raise RegistryError("Proxy authentication required")
        if response.status in (401, 403):
            raise RegistryError("Registry access denied")
        if response.status == 404:
            raise RegistryError(
                "Registry endpoint unavailable" if probe else "Package unavailable"
            )
        if response.status != 200:
            raise RegistryError("Registry HTTP error")
        if probe:
            return b""
        limit = 128 * 1024 * 1024
        data = response.read(limit + 1)
        if len(data) > limit:
            raise RegistryError("Package exceeds 128 MiB")
        return data
    except socket.gaierror:
        raise RegistryError("DNS lookup failed") from None
    except TimeoutError:
        raise RegistryError("Connection timed out") from None
    except ssl.SSLCertVerificationError as exc:
        raise RegistryError(
            "TLS hostname mismatch"
            if exc.verify_code in (62, 64)
            else "TLS certificate trust failed"
        ) from None
    except ssl.SSLError:
        raise RegistryError("TLS negotiation failed") from None
    except (OSError, http.client.HTTPException) as exc:
        if "Tunnel connection failed: 407" in str(exc):
            raise RegistryError("Proxy authentication required") from None
        raise RegistryError("Registry connection failed") from None
    finally:
        conn.close()


def probe_all(urls, ca, proxy):
    results = []
    for url in urls:
        try:
            fetch(url, url, ca, proxy, probe=True)
            results.append("reachable")
        except RegistryError as exc:
            results.append(str(exc))
    return results


if __name__ == "__main__":
    secrets = Path("/run/secrets")
    urls, proxy = json.loads((secrets / "probe").read_bytes())
    print(
        "FACTORY_PROBE="
        + json.dumps(probe_all(urls, (secrets / "ca").read_bytes(), proxy))
    )
