"""Project append-only Factory events. Local IDs never cross invocation boundaries."""

import hashlib
import json
import os
import re
import stat
from datetime import datetime

from .summary import label, number, state

STAGES = set(
    "queued running verifying checking_baseline generating reviewing review_check review_finished attempt_finished blocked failed passed rejected activity".split()
)
ACTIONS = set(
    "implementation review verification planning analysis read search test edit handoff wait retry approval".split()
)


def instant(value):
    if isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value)
            if dt.tzinfo:
                return dt.isoformat()
        except ValueError:
            pass


def opaque(*parts):
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:20]


def project(key, e, offset):
    stage = e.get("status")
    if stage not in STAGES or not instant(e.get("time")):
        raise ValueError
    n = number(e.get("attempt"))
    inv = e.get("invocation") or e.get("review_id")
    scope = (
        (key, "review", inv)
        if stage != "activity" and e.get("review_id")
        else (key, n, inv)
    )
    output = dict(
        id=opaque(key, offset),
        time=instant(e["time"]),
        type="factory",
        action=stage,
        attempt=n,
        status=state(e.get("result") or e.get("status_review") or stage),
        invocation=opaque(*scope) if inv else None,
    )
    if stage != "activity":
        return output
    if not inv or not n or not e.get("event_id") or not e.get("agent_id"):
        raise ValueError

    def agent(field):
        if e.get(field):
            return opaque(*scope, e[field])

    kind = e.get("kind")
    if kind not in ("agent", "tool", "test", "handoff", "wait", "retry"):
        raise ValueError
    action = e.get("action")
    if kind == "tool" and not e.get("call_id"):
        raise ValueError
    output.update(
        id=opaque(*scope, e["event_id"]),
        type=kind,
        owner=agent("agent_id"),
        parent=agent("parent_id"),
        depends=agent("depends_on"),
        action=action if action in ACTIONS else "unknown",
        status=state(e.get("result")),
        call=opaque(*scope, e["agent_id"], e["call_id"]) if kind == "tool" else None,
        retry=number(e.get("retry")),
        approval=e.get("approval")
        if e.get("approval") in ("pending", "approved", "denied")
        else None,
        start=instant(e.get("started")),
        finish=instant(e.get("finished")),
        duration=number(e.get("duration_seconds")),
    )
    return output


def page(root, cursor):
    # Resume at complete JSONL boundaries. Inode and first record detect replacement.
    result = []
    gap = False
    if root.is_symlink():
        raise ValueError
    try:
        fd = os.open(root / "events.jsonl", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return dict(events=[], gap=True, cursor="", more=False)
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError
        version = opaque(root.name, info.st_dev, info.st_ino, f.readline(4096).hex())
        offset = 0
        if cursor:
            if not re.fullmatch("[0-9a-f]{20}-[0-9]{1,16}", cursor):
                raise ValueError
            previous, position = cursor.split("-")
            offset = int(position)
            if previous != version or offset > info.st_size:
                gap = True
                offset = 0
        f.seek(offset)
        for _ in range(128):
            start = f.tell()
            if start:
                f.seek(start - 1)
                boundary = f.read(1) == b"\n"
            else:
                boundary = True
            raw = f.readline(65537)
            if not raw:
                break
            if not raw.endswith(b"\n") and len(raw) < 65537:
                f.seek(start)
                break
            try:
                if not boundary or len(raw) > 65536:
                    raise ValueError
                result.append(project(root.name, json.loads(raw), start))
            except (ValueError, AttributeError, TypeError, RecursionError):
                gap = True
            if f.tell() - offset >= 131072:
                break
        position = f.tell()
    return dict(
        events=result,
        gap=gap,
        cursor=f"{version}-{position}",
        more=position > offset and position < info.st_size,
    )


def boundaries(r):
    result = []
    for kind, entries in (
        ("Implementation", r.get("agent_calls", [])),
        ("Reviewer", r.get("reviews", [])),
    ):
        for i, a in enumerate(entries[:100]):
            n = number(a.get("attempt"))
            inv = a.get("invocation") or a.get("review_id")
            if not inv:
                inv = f"{kind}-{i}"
            result.append(
                dict(
                    invocation=opaque(r["run_id"], "review", inv)
                    if kind == "Reviewer"
                    else opaque(r["run_id"], n, inv),
                    attempt=n,
                    role=kind,
                    provider=label(a.get("provider", r.get("agent"))),
                    start=instant(a.get("started")),
                    finish=instant(a.get("finished")),
                    duration=number(a.get("duration_seconds")),
                    status=state(
                        a.get(
                            "status",
                            "completed"
                            if a.get("duration_seconds") is not None
                            else "unknown",
                        )
                    ),
                )
            )
    return result
