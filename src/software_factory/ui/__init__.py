"""Private loopback viewer. Never initialize or migrate the selected database."""

import hashlib
import json
import secrets
import sqlite3
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .activity import page
from .history import history
from .summary import KEY, detail

ASSETS = {
    "history.js": ("history.js", "text/javascript"),
    "activity.js": ("activity.js", "text/javascript"),
    "verify.js": ("verify.js", "text/javascript"),
    "": ("index.html", "text/html"),
    "app.js": ("app.js", "text/javascript"),
    "style.css": ("style.css", "text/css"),
}


def read(out, path, query, *, remote=False):
    file = out / "tasks.sqlite3"
    if file.is_symlink():
        raise ValueError
    if not file.exists():
        if path != "runs":
            raise ValueError
        return dict(runs=[], active=[], more=None, gap=False, total=0, preparations=0)
    with closing(
        sqlite3.connect(file.as_uri() + "?mode=ro", uri=True, timeout=0.3)
    ) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        if path == "runs":
            return history(db, query, out)
        if (
            path.endswith("/events")
            and KEY.fullmatch(path[:-7])
            and db.execute("SELECT 1 FROM tasks WHERE id=?", (path[:-7],)).fetchone()
        ):
            return page(out / path[:-7], query.get("cursor", ""))
        if KEY.fullmatch(path):
            return detail(db, out, path, int(query.get("attempt", "0")), remote=remote)
        raise ValueError


def server(out, port=0):
    token = secrets.token_urlsafe(32)

    class Viewer(BaseHTTPRequestHandler):
        timeout = 5

        def log_message(self, *args):
            pass

        def send(self, code, content=b"", mime="text/plain", etag=None):
            self.send_response(code)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            if code != 304:
                self.send_header("Content-Length", str(len(content)))
            if etag:
                self.send_header("ETag", etag)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; object-src 'none'",
            )
            self.end_headers()
            self.wfile.write(content)

        def do_GET(self):
            if (
                self.headers.get_all("Host") != [host]
                or self.headers.get_all("Origin", [origin]) != [origin]
                or self.headers.get("Sec-Fetch-Site", "none")
                not in ("none", "same-origin")
            ):
                return self.send(403)
            try:
                url = urlsplit(self.path)
                if url.netloc or url.scheme or len(self.path) > 1024:
                    return self.send(400)
                if url.path[1:] in ASSETS:
                    name, mime = ASSETS[url.path[1:]]
                    return self.send(
                        200, Path(__file__).with_name(name).read_bytes(), mime
                    )
                if not url.path.startswith("/api/"):
                    return self.send(404)
                if not secrets.compare_digest(
                    self.headers.get("Authorization", "").encode(),
                    b"Bearer " + token.encode(),
                ):
                    return self.send(403)
                params = {
                    k: v[0] for k, v in parse_qs(url.query, max_num_fields=10).items()
                }
                data = read(out, url.path[5:], params)
                content = json.dumps(data, allow_nan=False).encode()
            except (
                ValueError,
                TypeError,
                KeyError,
                AttributeError,
                IndexError,
                RecursionError,
                OverflowError,
            ):
                return self.send(404)
            except (sqlite3.Error, OSError):
                return self.send(503)
            tag = '"' + hashlib.sha256(content).hexdigest() + '"'
            if self.headers.get("If-None-Match") == tag:
                return self.send(304, etag=tag)
            self.send(200, content, "application/json", etag=tag)

    http = ThreadingHTTPServer(("127.0.0.1", port), Viewer)
    host = f"127.0.0.1:{http.server_port}"
    origin = "http://" + host
    return http, origin + "/#" + token


def serve(out, port, run):
    if run and not KEY.fullmatch(run):
        raise ValueError("Invalid run ID")
    http, url = server(out.resolve(), port)
    with http:
        print(url + ("/" + run if run else ""), flush=True)
        try:
            http.serve_forever()
        except KeyboardInterrupt:
            pass
