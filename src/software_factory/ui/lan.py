"""Foreground HTTPS viewer. All grants belong to one event loop and one process."""

import asyncio
import ipaddress
import json
import os
import re
import secrets
import socket
import sqlite3
import ssl
import sys
import time
import tomllib
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs

from . import ASSETS, read
from .summary import KEY

PRIVATE = tuple(
    ipaddress.IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)
COOKIE = "__Host-factory"
FLAGS = "; Path=/; Secure; HttpOnly; SameSite=Strict"


@dataclass(frozen=True)
class Profile:
    bind: str
    subnet: ipaddress.IPv4Network
    port: int
    identity: str
    context: ssl.SSLContext

    @property
    def host(self):
        return self.identity if self.port == 443 else f"{self.identity}:{self.port}"

    @property
    def origin(self):
        return "https://" + self.host

    @classmethod
    def load(cls, override=None):
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        if not base.is_absolute():
            raise ValueError("XDG_CONFIG_HOME must be absolute")
        path = base / "software-factory/lan.toml"
        try:
            with path.open("rb") as f:
                data = tomllib.load(f)["ui"]["lan"]
            bind = ipaddress.IPv4Address(data["bind"])
            network = ipaddress.IPv4Network(data["allowed_subnet"])
            identity = data.get("hostname", str(bind))
            port = override if override is not None else data["port"]
            cert = Path(data["cert_file"])
            key = Path(data["key_file"])
            if (
                not isinstance(data["bind"], str)
                or "/" not in data["allowed_subnet"]
                or set(data)
                - {
                    "bind",
                    "allowed_subnet",
                    "hostname",
                    "port",
                    "cert_file",
                    "key_file",
                }
            ):
                raise ValueError
        except (KeyError, ValueError, TypeError, OSError):
            raise ValueError(
                "Check [ui.lan] in the private software-factory/lan.toml profile and its required fields"
            ) from None
        if (
            not any(network.subnet_of(n) for n in PRIVATE)
            or bind not in network
            or bind in (network.network_address, network.broadcast_address)
        ):
            raise ValueError(
                "Choose a private IPv4 host address inside one RFC1918 subnet"
            )
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("Set an HTTPS port between 1 and 65535")
        if "hostname" in data and (
            not isinstance(identity, str)
            or len(identity) > 253
            or not all(
                re.fullmatch("[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", part)
                for part in identity.split(".")
            )
            or not re.search("[a-zA-Z]", identity.split(".")[-1])
        ):
            raise ValueError(
                "Use a DNS hostname without a scheme or port, or omit hostname"
            )
        if not cert.is_absolute() or not key.is_absolute():
            raise ValueError("Use absolute certificate and key paths")
        return cls(str(bind), network, port, identity.lower(), tls(cert, key, identity))


def tls(cert, key, identity):
    # Validate the exact loaded server identity with OpenSSL before binding.
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.minimum_version = ssl.TLSVersion.TLSv1_2
    try:
        server.load_cert_chain(cert, key, password=lambda: b"")
        client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        client.hostname_checks_common_name = False
        client.load_verify_locations(cafile=str(cert))
        client.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
        incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
        peer = client.wrap_bio(incoming, outgoing, server_hostname=identity)
        local = server.wrap_bio(outgoing, incoming, server_side=True)
        for _ in range(10):
            for endpoint in (peer, local):
                try:
                    endpoint.do_handshake()
                except ssl.SSLWantReadError:
                    continue
                if endpoint is peer:
                    return server
    except ssl.SSLCertVerificationError:
        raise ValueError(
            "Check certificate dates and the DNS or IP subject alternative name"
        ) from None
    except (OSError, ValueError):
        raise ValueError(
            "Check the PEM chain and matching readable server key"
        ) from None
    raise ValueError("Could not verify the HTTPS certificate")


@dataclass
class Grant:
    handle: str
    started: float
    active: float


class Pairing:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.sessions = {}
        self.challenge = None
        self.recent = []
        self.serial = 0

    def issue(self):
        code = f"{secrets.randbelow(10**10):010}"
        self.challenge = (code, self.clock() + 120, 5)
        return code[:5] + " " + code[5:]

    def exchange(self, source, code):
        now = self.clock()
        self.recent = [(t, s) for t, s in self.recent if now - t < 60]
        if len(self.recent) >= 30 or sum(s == source for _, s in self.recent) >= 5:
            return 429, None
        self.recent.append((now, source))
        if not self.challenge or now >= self.challenge[1]:
            self.challenge = None
            return 403, None
        expected, until, left = self.challenge
        self.challenge = None
        if not re.fullmatch("[0-9]{5} ?[0-9]{5}", code) or not secrets.compare_digest(
            code.replace(" ", ""), expected
        ):
            if left > 1:
                self.challenge = expected, until, left - 1
            return 403, None
        token = secrets.token_urlsafe(32)
        self.serial += 1
        self.sessions[token] = Grant(f"browser-{self.serial}", now, now)
        return 200, token

    def prune(self):
        now = self.clock()
        self.sessions = {
            t: g
            for t, g in self.sessions.items()
            if now - g.active < 1800 and now - g.started < 28800
        }

    def revoke(self, handle):
        self.sessions = {
            t: g for t, g in self.sessions.items() if handle not in ("all", g.handle)
        }


def qr(url):
    """Optional libqrencode rendering. The public origin is the only input."""
    import ctypes as c
    from ctypes.util import find_library

    class Matrix(c.Structure):
        _fields_ = [
            ("version", c.c_int),
            ("width", c.c_int),
            ("data", c.POINTER(c.c_ubyte)),
        ]

    name = find_library("qrencode")
    if not name:
        raise ValueError
    lib = c.CDLL(name)
    encode = lib.QRcode_encodeString8bit
    encode.argtypes = [c.c_char_p, c.c_int, c.c_int]
    encode.restype = c.POINTER(Matrix)
    result = encode(url.encode("ascii"), 0, 0)
    if not result:
        raise ValueError
    try:
        size = result.contents.width
        data = result.contents.data
        blank = "  " * (size + 8)
        rows = [
            "        "
            + "".join("██" if data[i * size + j] & 1 else "  " for j in range(size))
            + "        "
            for i in range(size)
        ]
        return "\n".join(
            "\033[30;47m" + line + "\033[0m"
            for line in [blank] * 4 + rows + [blank] * 4
        )
    finally:
        lib.QRcode_free(result)


def terminal(server, access, profile):
    line = sys.stdin.readline()
    command = line.strip()
    access.prune()
    if not line:
        server.should_exit = True
        asyncio.get_running_loop().remove_reader(sys.stdin)
    elif command == "pair":
        print(
            "One use · valid for two minutes · five attempts",
            access.issue(),
            flush=True,
        )
    elif command == "sessions":
        print(
            ", ".join(g.handle for g in access.sessions.values())
            or "No paired browsers",
            flush=True,
        )
    elif command.startswith("revoke "):
        before = len(access.sessions)
        access.revoke(command[7:].strip())
        print("Browsers revoked", before - len(access.sessions), flush=True)
    elif command == "qr":
        try:
            print(qr(profile.origin + "/"), flush=True)
        except (AttributeError, OSError, ValueError):
            print(
                "Optional QR unavailable. Open the printed HTTPS link instead.",
                flush=True,
            )
    else:
        print(
            "pair   qr   sessions   revoke <handle>   revoke all   Ctrl+C", flush=True
        )


def application(profile, out, access, run=None):
    async def app(scope, receive, send):
        async def respond(code, body=b"", mime="text/plain", cookie=None):
            headers = [
                (b"content-type", (mime + "; charset=utf-8").encode()),
                (b"cache-control", b"no-store"),
                (b"referrer-policy", b"no-referrer"),
                (b"x-content-type-options", b"nosniff"),
                (
                    b"content-security-policy",
                    b"default-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; object-src 'none'",
                ),
            ]
            if cookie is not None:
                headers.append(
                    (
                        b"set-cookie",
                        f"{COOKIE}={cookie}{FLAGS}{'' if cookie else '; Max-Age=0'}".encode(),
                    )
                )
            await send(
                {"type": "http.response.start", "status": code, "headers": headers}
            )
            await send({"type": "http.response.body", "body": body})

        source = scope["client"][0]
        if (
            scope["scheme"] != "https"
            or ipaddress.ip_address(source) not in profile.subnet
        ):
            return await respond(403)
        headers = {}
        for k, v in scope["headers"]:
            if k in (b"host", b"origin", b"cookie", b"sec-fetch-site", b"content-type"):
                if k in headers:
                    return await respond(400)
                headers[k] = v
        post = scope["method"] == "POST"
        origin = headers.get(b"origin")
        if (
            headers.get(b"host") != profile.host.encode()
            or headers.get(b"sec-fetch-site", b"none") not in (b"same-origin", b"none")
            or (post or origin is not None)
            and origin != profile.origin.encode()
        ):
            return await respond(403)
        path = scope["path"]
        if len(path) + len(scope["query_string"]) > 1024:
            return await respond(400)
        if scope["method"] not in ("POST", "GET"):
            return await respond(405)
        match = re.search(
            rb"(?:^|; *)__Host-factory=([A-Za-z0-9_-]{43})(?:;|$)",
            headers.get(b"cookie", b""),
        )
        token = match[1].decode() if match else None
        access.prune()
        if post:
            if headers.get(b"content-type") != b"application/json":
                return await respond(415)
            if path == "/pair":
                body = b""
                try:
                    async with asyncio.timeout(5):
                        while True:
                            part = await receive()
                            if part["type"] == "http.disconnect":
                                return
                            body += part["body"]
                            if len(body) > 128:
                                return await respond(413)
                            if not part.get("more_body"):
                                break
                    value = json.loads(body)
                except (ValueError, TimeoutError):
                    return await respond(400)
                code, new = access.exchange(
                    source, value if isinstance(value, str) else ""
                )
                if new and token:
                    access.sessions.pop(token, None)
                return await respond(code, cookie=new)
            grant = access.sessions.get(token)
            if not grant:
                return await respond(401)
            if path == "/signout":
                del access.sessions[token]
                return await respond(204, cookie="")
            if path == "/active":
                grant.active = access.clock()
                return await respond(204)
            return await respond(404)
        if path in ("/pair.js", "/pair.css") or (
            path == "/" and token not in access.sessions
        ):
            name, mime = {
                "/": ("pair.html", "text/html"),
                "/pair.js": ("pair.js", "text/javascript"),
                "/pair.css": ("pair.css", "text/css"),
            }[path]
            return await respond(200, Path(__file__).with_name(name).read_bytes(), mime)
        if token not in access.sessions:
            return await respond(401)
        if path[1:] in ASSETS:
            name, mime = ASSETS[path[1:]]
            body = Path(__file__).with_name(name).read_bytes()
            if path == "/" and run:
                body = body.replace(b"<body>", f'<body data-initial="{run}">'.encode())
            return await respond(200, body, mime)
        if not path.startswith("/api/"):
            return await respond(404)
        try:
            params = {
                k: v[0]
                for k, v in parse_qs(
                    scope["query_string"].decode("ascii"), max_num_fields=10
                ).items()
            }
            data = await asyncio.to_thread(read, out, path[5:], params, remote=True)
            body = json.dumps(data, allow_nan=False).encode()
        except (
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            IndexError,
            RecursionError,
            OverflowError,
        ):
            return await respond(404)
        except (sqlite3.Error, OSError):
            return await respond(503)
        access.prune()
        if token not in access.sessions:
            return await respond(401)
        await respond(200, body, "application/json")

    return app


def share(out, port, run):
    import uvicorn

    if (
        not sys.stdin.isatty()
        or not sys.stdout.isatty()
        or os.tcgetpgrp(sys.stdin.fileno()) != os.getpgrp()
    ):
        raise ValueError(
            "LAN viewing requires a foreground interactive terminal for pairing"
        )
    if run and not KEY.fullmatch(run):
        raise ValueError("Invalid run ID")
    profile = Profile.load(port)
    access = Pairing()
    config = uvicorn.Config(
        application(profile, out.resolve(), access, run),
        host=profile.bind,
        port=profile.port,
        interface="asgi3",
        http="h11",
        ws="none",
        lifespan="off",
        proxy_headers=False,
        access_log=False,
        log_config=None,
        log_level="critical",
        server_header=False,
        limit_concurrency=32,
        timeout_keep_alive=4,
        timeout_graceful_shutdown=3,
        ssl_context_factory=lambda *_: profile.context,
    )
    server = uvicorn.Server(config)

    async def foreground(listener):
        loop = asyncio.get_running_loop()
        loop.add_reader(sys.stdin, terminal, server, access, profile)
        try:
            print(
                "Factory UI · LAN viewing enabled\nDashboard ",
                profile.origin,
                "\nAccess     Paired browsers · read-only · all repositories in this state home",
                "\nSubnet    ",
                profile.subnet,
                "\nCommands   pair   qr   sessions   revoke <handle>   revoke all",
                "\nCtrl+C ends viewing only. Workers continue.",
                flush=True,
            )
            await server.serve(sockets=[listener])
        finally:
            loop.remove_reader(sys.stdin)

    with socket.socket(socket.AF_INET) as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind((profile.bind, profile.port))
            listener.listen(32)
        except OSError:
            raise ValueError(
                "Select an assigned private address and an available permitted port"
            ) from None
        try:
            asyncio.run(foreground(listener))
        except KeyboardInterrupt:
            pass
