"""Keyset pagination over the selected private database only."""

import json
from datetime import UTC, datetime

from .activity import instant, project
from .summary import KEY, digest, identity, label, number, read_file, state

LIVE = "('queued','running','verifying','waiting')"
LIMIT = 24


def live_status(root):
    # Only recent explicit observations. Never promote silence into a verdict.
    try:
        size = (root / "events.jsonl").lstat().st_size
        data = read_file(root, "events.jsonl", 32768, max(0, size - 32768))
    except (OSError, ValueError):
        return dict(missing=True)
    records = data.split(b"\n")[:-1]
    seen = {}
    latest = None
    for i, line in enumerate(records[-128:]):
        try:
            event = project(root.name, json.loads(line), i)
            stamp = datetime.fromisoformat(event["time"])
            latest = max(stamp, latest or stamp)
            if event["type"] in ("agent", "wait"):
                key = event["owner"]
                if key not in seen or stamp > seen[key][0]:
                    seen[key] = stamp, event["status"] == "waiting"
        except (ValueError, AttributeError, TypeError, RecursionError):
            continue
    if latest is None:
        return dict(missing=True)
    return dict(
        waiting=any(wait for _, wait in seen.values()),
        stale=(datetime.now(UTC) - latest).total_seconds() > 300,
    )


def history(db, query, out):
    view = query.get("view", "runs")
    table = {
        "runs": "tasks",
        "attention": "tasks",
        "images": "image_checks_v1",
        "prep": "preparations",
    }[view]
    data = dict(runs=[], active=[], more=None, gap=False, total=0, preparations=0)
    tables = {
        t
        for (t,) in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('tasks','image_checks_v1','preparations')"
        )
    }
    if "preparations" in tables:
        data["preparations"] = db.execute(
            "SELECT count(*) FROM preparations WHERE outcome IN ('blocked','failed')"
        ).fetchone()[0]
    if table not in tables:
        return data
    data["total"] = db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    before = int(query.get("before", 2**63 - 1))
    params = [before]
    where = "rowid < ?"
    fields = "id,substr(report,1,4194305)"
    if table == "tasks":
        # Only project the small index fields, never full reports into the history page.
        fields = """id,CASE WHEN length(CAST(report AS blob))<=4194304 AND json_valid(report)
        THEN json_object('run_id',json_extract(report,'$.run_id'),'task_id',json_extract(report,'$.task_id'),
        'repo',json_extract(report,'$.repo'),'agent',json_extract(report,'$.agent'),'status',status,
        'execution_type',json_extract(report,'$.execution_type'),'submitted',json_extract(report,'$.submitted'),
        'started',json_extract(report,'$.started'),'finished',json_extract(report,'$.finished'),
        'execution_seconds',json_extract(report,'$.execution_seconds'),'failure_class',json_extract(report,'$.failure_class')) END"""
        for k in ("repo", "provider", "status"):
            if value := query.get(k):
                if k == "repo":
                    db.create_function(
                        "checkout",
                        1,
                        lambda repo: identity({"repo": repo or "", "run_id": ""})[
                            "checkout"
                        ],
                    )
                column = {
                    "repo": "checkout(json_extract(report,'$.repo'))",
                    "provider": "coalesce(json_extract(report,'$.agent'),'Factory')",
                    "status": "status",
                }[k]
                where += f" AND CASE WHEN json_valid(report) THEN {column}=? END"
                params.append(value)
    if table == "preparations":
        fields = "attempt_id,timestamp,project_id,tool,stage,outcome,reason,elapsed_ms"
        if query.get("status") == "issues":
            where += " AND outcome IN ('blocked','failed')"

    def collect(active):
        condition = where
        args = params
        if table == "tasks":
            if active:
                condition = where.replace("rowid < ?", f"status IN {LIVE}")
                args = params[1:]
            else:
                condition += f" AND status NOT IN {LIVE}"
                if view == "attention":
                    condition += (
                        " AND status IN ('blocked','failed','rejected','interrupted')"
                    )
        rows = db.execute(
            f"SELECT rowid,{fields} FROM {table} WHERE {condition} ORDER BY rowid DESC LIMIT ?",
            (*args, LIMIT + 1),
        )
        last = None
        for i, (position, key, *values) in enumerate(rows):
            if i == LIMIT:
                if active:
                    data["gap"] = True
                else:
                    data["more"] = last
                break
            last = position
            try:
                if not KEY.fullmatch(key):
                    raise ValueError
                if table == "preparations":
                    time, project, tool, stage, status, reason, ms = values
                    yield dict(
                        id=key,
                        time=instant(time),
                        project=digest(project),
                        tool=label(tool),
                        stage=label(stage),
                        status=state(status),
                        reason=label(reason),
                        seconds=ms / 1000 if number(ms) is not None else None,
                    )
                    continue
                r = json.loads(values[0])
                if r["run_id"] != key:
                    raise ValueError
                stamp = instant(
                    r.get("finished") or r.get("started") or r.get("submitted")
                )
                row = identity(r)
                if active:
                    row.update(live_status(out / key))
                if table == "image_checks_v1":
                    row.update(
                        repo="Standalone",
                        task=label(r.get("category")),
                        checkout=digest(r.get("repository")),
                    )
                yield dict(
                    **row,
                    time=stamp,
                    seconds=number(r.get("execution_seconds")),
                    reason=label(r.get("failure_class"), None),
                )
            except (TypeError, ValueError, AttributeError, KeyError, RecursionError):
                data["gap"] = True

    if table == "tasks":
        data["active"] = list(collect(True))
    data["runs"] = list(collect(False))
    return data
