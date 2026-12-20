"""Private delivery subscriptions and a durable, independently drained outbox."""

import http.client
import json
import os
import re
import sys
import time
import tomllib
from contextlib import closing
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field

from . import updates
from .artifacts import Run, connect
from .notification_report import decision, documents, render, saved, sha
from .registry import trust
from .ui.summary import read_file


class Route(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(pattern=r"^[a-z][a-z0-9-]{0,39}$")
    repository: Path
    alias: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9 -]{0,49}$")
    audience: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9 -]{0,49}$")
    provider: Literal["slack", "teams"]
    authentication: Literal["webhook"]
    webhook_file: Path
    ca_file: Path | None = None
    events: list[Literal["passed", "failed", "blocked", "attention"]] = Field(
        min_length=1
    )
    evidence: Literal["summary", "optional", "required"]
    report_origin: str | None = None
    approved_files: list[str] = Field(default_factory=list, max_length=64)


def config():
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    if not base.is_absolute():
        raise ValueError
    return base / "software-factory"


def private(path):
    info = path.lstat()
    if (
        not path.is_absolute()
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
        or info.st_size > 65536
    ):
        raise ValueError
    return read_file(path.parent, path.name, 65536)


def routes(*, strict=False):
    path = config() / "notifications.toml"
    if not path.exists():
        return {}
    data = tomllib.loads(private(path).decode())
    if set(data) != {"routes"} or not isinstance(data["routes"], list):
        raise ValueError
    valid = {}
    destinations = set()
    aliases = {}
    for item in data["routes"]:
        try:
            r, identity, endpoint, pem = load_route(item, path)
        except (ValueError, TypeError, OSError, RuntimeError):
            if strict:
                raise
            print(
                "Invalid notification route disabled. Check the private profile.",
                file=sys.stderr,
            )
            continue
        if aliases.setdefault(r.repository, r.alias) != r.alias:
            raise ValueError
        if r.name in valid or (r.repository, endpoint) in destinations:
            raise ValueError
        destinations.add((r.repository, endpoint))
        valid[r.name] = (r, identity, endpoint, pem)
    return valid


def load_route(item, path):
    r = Route.model_validate(item)
    if not r.repository.is_absolute() or r.repository.resolve() != r.repository:
        raise ValueError
    if r.evidence != "summary":
        if not re.fullmatch(
            r"https://(?:[a-z0-9-]+\.)+[a-z]{2,24}", r.report_origin or ""
        ) or r.report_origin.endswith((".localhost", ".local", ".arpa")):
            raise ValueError
    if any(
        p.resolve().is_relative_to(r.repository)
        for p in (path, r.webhook_file, r.ca_file)
        if p
    ):
        raise ValueError
    url = private(r.webhook_file).decode().strip()
    endpoint = urlsplit(updates.https(url))
    if (
        not url.startswith("https://")
        or not endpoint.path
        or endpoint.fragment
        or endpoint.port == 0
        or not re.fullmatch("[!-~]+", url)
    ):
        raise ValueError
    pem = b""
    if r.ca_file:
        if not r.ca_file.is_absolute():
            raise ValueError
        pem = read_file(r.ca_file.parent, r.ca_file.name, 1048576)
        if not 0 < len(pem) <= 1048576:
            raise ValueError
        trust(pem)
    identity = sha(
        json.dumps(
            [r.model_dump(mode="json"), sha(url.encode()), sha(pem)], sort_keys=True
        ).encode()
    )
    return r, identity, endpoint, pem


def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS notification_opt_in(
        run TEXT PRIMARY KEY, routes TEXT NOT NULL, observed TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS notifications(
        event TEXT, destination TEXT, route_hash TEXT, run TEXT, kind TEXT,
        version INTEGER, manifest TEXT, report TEXT, expires REAL,
        status TEXT DEFAULT 'pending', attempts INTEGER DEFAULT 0, due REAL DEFAULT 0,
        PRIMARY KEY(event,destination,kind))""")


def enroll(run, repo):
    try:
        selected = {
            name: h for name, (r, h, _, _) in routes().items() if r.repository == repo
        }
        if selected:
            with run.db as db:
                schema(db)
                db.execute(
                    "INSERT INTO notification_opt_in VALUES(?,?,NULL)",
                    (run.path.name, json.dumps(selected)),
                )
    except Exception:
        print(
            "Notifications disabled for this run. Check the private profile, permissions and queue.",
            file=sys.stderr,
        )


def collect(out, db):
    """Run under the worker lock after publication, including restart recovery."""
    try:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='notification_opt_in'"
        ).fetchone():
            return
        for (
            key,
            pinned,
        ) in db.execute("""SELECT id,routes FROM notification_opt_in JOIN tasks ON id=run
            WHERE status IN ('passed','failed','blocked') AND observed IS NOT json_extract(report,'$.finished')
            AND id NOT IN (SELECT id FROM pending_reports)""").fetchall():
            try:
                run = Run.load(out, db, key)
                if run.report.get("execution_type") != "live":
                    continue
                queue(run, json.loads(pinned))
            except Exception:
                print(
                    "Notification record unavailable. Check private storage and route settings.",
                    file=sys.stderr,
                )
    except Exception:
        print("Notification queue unavailable. Check private state.", file=sys.stderr)


def queue(run, pinned):
    r = run.report
    current = routes()
    jobs = []
    for name, identity in pinned.items():
        if name not in current:
            continue
        route, h, _, _ = current[name]
        if h != identity or str(route.repository) != r["repo"]:
            continue
        events = [r["status"]]
        if r["status"] == "blocked" and r.get("failure_class") == "operator_required":
            events.append("attention")
        jobs.extend((route, h, event) for event in events if event in route.events)
    with run.db as db:
        if jobs:
            approved_files = set.intersection(
                *(set(route.approved_files) for route, _, _ in jobs)
            )
            report = decision(run, jobs[0][0].alias, approved_files)
            event = report["event"]
            root = run.path / "notifications"
            if root.is_symlink() or run.path.is_symlink():
                raise ValueError
            root.mkdir(mode=0o700, exist_ok=True)
            target = root / event
            target.mkdir(mode=0o700, exist_ok=True)
            if target.is_symlink():
                raise ValueError
            raw, page = documents(report)
            for name, content in (("manifest.json", raw), ("report.html", page)):
                if len(content) > 8388608:
                    raise ValueError
                path = target / name
                if not path.exists():
                    from tempfile import NamedTemporaryFile

                    with NamedTemporaryFile(dir=target, delete=False) as temp:
                        temp.write(content)
                    os.replace(temp.name, path)
            if saved(run.path, event) != [raw, page]:
                raise ValueError
            for route, h, kind in jobs:
                db.execute(
                    """INSERT OR IGNORE INTO notifications
                    (event,destination,route_hash,run,kind,version,manifest,report,expires)
                    VALUES(?,?,?,?,?,?,?,?,?)""",
                    (
                        event,
                        route.name,
                        h,
                        run.path.name,
                        kind,
                        report["version"],
                        sha(raw),
                        sha(page),
                        time.time() + 86400,
                    ),
                )
        db.execute(
            "UPDATE notification_opt_in SET observed=? WHERE run=?",
            (r["finished"], run.path.name),
        )


def approved(route, event, checksum):
    if route.evidence == "summary":
        return None
    try:
        receipt = json.loads(
            private(config() / "receipts" / event / (route.name + ".json"))
        )
        url = f"{route.report_origin}/reports/{event}/{checksum}/report.html"
        if receipt == dict(url=url, audience=route.audience, access="authenticated"):
            return url
    except (OSError, ValueError):
        pass
    return None


def post(endpoint, pem, body):
    connection = http.client.HTTPSConnection(
        endpoint.hostname, endpoint.port, timeout=5, context=trust(pem)
    )
    try:
        try:
            connection.connect()
        except OSError:
            return "pending"
        try:
            connection.request(
                "POST",
                endpoint.path + ("?" + endpoint.query if endpoint.query else ""),
                body,
                {"Content-Type": "application/json"},
            )
            status = connection.getresponse().status
        except (OSError, http.client.HTTPException):
            return "uncertain"
        if 200 <= status < 300:
            return "accepted"
        return "pending" if status in (429, 503) else "failed"
    finally:
        connection.close()


def send(out):
    if updates.offline():
        return
    with closing(connect(out)) as db:
        schema(db)
        with db:
            db.execute(
                "UPDATE notifications SET status='expired' WHERE status IN ('pending','held') AND expires<=?",
                (time.time(),),
            )
        for row in db.execute(
            """SELECT rowid,run,event,destination,route_hash,manifest,report,kind,attempts
            FROM notifications WHERE status IN ('pending','held') AND due<=? ORDER BY rowid LIMIT 100""",
            (time.time(),),
        ).fetchall():
            index, key, event, name, identity, manifest, checksum, kind, count = row
            # Commit before network I/O. A killed sender leaves an ambiguous send quarantined.
            with db:
                if not db.execute(
                    """UPDATE notifications SET status='uncertain' WHERE rowid=?
                    AND status IN ('pending','held') AND attempts=? AND due<=? AND expires>?""",
                    (index, count, time.time(), time.time()),
                ).rowcount:
                    continue
            status = "failed"
            try:
                route, h, endpoint, pem = routes()[name]
                if (
                    h != identity
                    or not re.fullmatch("[0-9a-f]{32}", key)
                    or not re.fullmatch("[0-9a-f]{64}", event)
                ):
                    raise ValueError
                raw, page = saved(out / key, event)
                if sha(raw) != manifest or sha(page) != checksum:
                    raise ValueError
                link = approved(route, event, checksum)
                if not link and route.evidence == "required":
                    status = "held"
                else:
                    body = json.dumps(
                        render(
                            json.loads(raw),
                            route.provider,
                            kind,
                            link,
                            not link and route.evidence == "optional",
                        )
                    ).encode()
                    count += 1
                    status = "uncertain"
                    status = post(endpoint, pem, body)
                    if status == "pending" and count >= 3:
                        status = "failed"
            except FileNotFoundError:
                status = "expired"
            except Exception:
                print(
                    "Notification disabled. Check route authorization and report integrity.",
                    file=sys.stderr,
                )
            with db:
                db.execute(
                    "UPDATE notifications SET status=?,attempts=?,due=? WHERE rowid=?",
                    (status, count, time.time() + 30 * max(1, count), index),
                )


def preview(out, key, provider):
    if not re.fullmatch("[a-f0-9]{32}", key):
        raise ValueError
    import sqlite3

    with closing(
        sqlite3.connect((out / "tasks.sqlite3").as_uri() + "?mode=ro", uri=True)
    ) as db:
        run = Run.load(out, db, key)
        if run.report.get("execution_type") not in ("live", "scripted"):
            raise ValueError
        report = decision(run, "Preview")
        return render(report, provider, report["verdict"])


def status(out):
    with closing(connect(out)) as db:
        schema(db)
        return [
            dict(
                run=r,
                event=e,
                destination=d,
                kind=k,
                status=s,
                attempts=a,
                report_sha256=h,
                version=v,
            )
            for r, e, d, k, s, a, h, v in db.execute(
                "SELECT run,event,destination,kind,status,attempts,report,version FROM notifications ORDER BY rowid DESC LIMIT 100"
            )
        ]
