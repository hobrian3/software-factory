"""One checkpoint per GitHub target in a shared private state home."""

import fcntl
import json
import re
import time
from contextlib import closing

from .. import github, observations
from . import ERRORS, approved, connect, rules, schema, store

WEEK = 7 * 86400
QUERY = """query($owner:String!,$name:String!,$branch:String!,$cursor:String){
 repository(owner:$owner,name:$name){
 databaseId defaultBranchRef{name target{oid}}
 pullRequests(first:100,after:$cursor,states:[MERGED],baseRefName:$branch,orderBy:{field:CREATED_AT,direction:ASC}){
 totalCount nodes{id merged baseRefName} pageInfo{hasNextPage endCursor}
 }}}"""


def history(p):
    owner, name = p.target.split("/")
    ids = set()
    cursor = pin = None
    for _ in range(10):
        response = github.api(
            "graphql",
            dict(
                query=QUERY,
                variables=dict(owner=owner, name=name, branch=p.base, cursor=cursor),
            ),
            host=p.host,
        )
        repo = response["data"]["repository"]
        branch = repo["defaultBranchRef"]
        page = repo["pullRequests"]
        sha = branch["target"]["oid"]
        if (
            response.get("errors")
            or repo["databaseId"] != p.repository_id
            or branch["name"] != p.base
            or not re.fullmatch("[0-9a-f]{40}", sha)
            or type(page["totalCount"]) is not int
            or not isinstance(page["nodes"], list)
        ):
            raise ValueError
        current = (sha, page["totalCount"])
        if pin and pin != current:
            raise ValueError
        pin = current
        for row in page["nodes"]:
            key = row["id"]
            if (
                row["merged"] is not True
                or row["baseRefName"] != p.base
                or not isinstance(key, str)
                or not 0 < len(key) <= 256
                or key in ids
            ):
                raise ValueError
            ids.add(key)
        info = page["pageInfo"]
        if info["hasNextPage"] is False and len(ids) == pin[1]:
            return sha, ids
        cursor = info["endCursor"]
        if info["hasNextPage"] is not True or not cursor:
            raise ValueError
    raise ValueError("Incomplete merge history")


def summary(db, owner, offset=0, limit=20):
    row = db.execute(
        "SELECT last_scan, revision, reason FROM maintenance_schedule WHERE owner=?",
        (owner,),
    ).fetchone()
    last, revision, reason = row or (None, None, "not_initialized")
    count = db.execute(
        "SELECT count(*) FROM maintenance_merges WHERE owner=? AND covered=0", (owner,)
    ).fetchone()[0]
    latest = db.execute(
        "SELECT result FROM maintenance_reports WHERE owner=? AND kind='automatic' ORDER BY rowid DESC LIMIT 1",
        (owner,),
    ).fetchone()
    scan = json.loads(latest[0]) if latest else {}
    total = db.execute(
        "SELECT COUNT(*) FROM cleanup_findings WHERE owner=?", (owner,)
    ).fetchone()[0]
    rows = db.execute(
        "SELECT id,status,body FROM cleanup_findings WHERE owner=? ORDER BY rowid DESC LIMIT ? OFFSET ?",
        (owner, limit, offset),
    )
    poll = db.execute(
        "SELECT observed,policy FROM maintenance_poll WHERE owner=?", (owner,)
    ).fetchone()
    return dict(
        last_complete_poll=poll[0] if poll else None,
        observed_policy=poll[1] if poll else None,
        recent_scans=[
            dict(id=i, kind=k)
            for i, k in db.execute(
                "SELECT id,kind FROM maintenance_reports WHERE owner=? ORDER BY rowid DESC LIMIT 20",
                (owner,),
            )
        ],
        repository=owner,
        status="unverified"
        if reason
        in {"incomplete_history", "scan_failed", "retry_limit", "identity_changed"}
        else "status",
        required=False,
        reason=[reason],
        last_scan=last,
        revision=revision,
        pending=count,
        next_eligible=None if last is None else last + WEEK,
        latest_automatic={
            k: scan[k]
            for k in ("head", "status", "review_status", "reason", "review")
            if k in scan
        },
        total=total,
        offset=offset,
        findings=[
            dict(json.loads(body), id=key, state=status) for key, status, body in rows
        ],
    )


def tick(db, p, read, scan, clock=time.time):
    # Caller owns the per-target flock. Never hold a SQLite transaction over Git or HTTP.
    owner = p.checkout
    schema(db)

    def mark(reason):
        with db:
            db.execute(
                "UPDATE maintenance_schedule SET reason=? WHERE owner=?",
                (reason, owner),
            )
        return reason

    target = (p.host, p.repository_id, p.base)
    row = db.execute(
        "SELECT host,repository,branch,last_scan,attempts,initialized FROM maintenance_schedule WHERE owner=?",
        (owner,),
    ).fetchone()
    if row and row[:3] != target:
        return mark("identity_changed")
    with db:
        db.execute(
            "INSERT OR IGNORE INTO maintenance_schedule(owner,host,repository,branch,reason) VALUES(?,?,?,?,'initializing')",
            (owner, *target),
        )
    try:
        sha, ids = read(p)
    except (*ERRORS, KeyError, TypeError):
        return mark("incomplete_history")
    with db:
        db.execute("BEGIN IMMEDIATE")
        known = dict(
            db.execute(
                "SELECT pr,covered FROM maintenance_merges WHERE owner=?", (owner,)
            )
        )
        if known.keys() - ids:
            db.rollback()
            return mark("incomplete_history")
        db.execute(
            "INSERT OR REPLACE INTO maintenance_poll VALUES(?,?,?)",
            (owner, int(clock()), p.maintenance_sha256),
        )
        first = not row or not row[5]
        db.execute(
            "UPDATE maintenance_schedule SET initialized=1 WHERE owner=?", (owner,)
        )
        db.executemany(
            "INSERT INTO maintenance_merges VALUES(?,?,?)",
            ((owner, i, int(first)) for i in ids - known.keys()),
        )
        pending = [i for i in ids if not known.get(i, first)]
        if len(pending) < 20:
            return mark("below_threshold")
        if row[3] is not None and clock() < row[3] + WEEK:
            return mark("cooldown")
        if row[4] >= 3:
            return mark("retry_limit")
        db.execute(
            "UPDATE maintenance_schedule SET attempts=attempts+1,reason='scanning' WHERE owner=?",
            (owner,),
        )
    try:
        result = scan(sha)
        if (
            result["status"] not in ("reported", "failed")
            or result["head"] != sha
            or result["repository"] != owner
            or result["policy"] != p.maintenance_sha256
        ):
            raise ValueError
    except (*ERRORS, KeyError, TypeError):
        return mark("scan_failed")
    with db:
        store(db, result, "automatic")
        db.executemany(
            "UPDATE maintenance_merges SET covered=1 WHERE owner=? AND pr=?",
            ((owner, i) for i in pending),
        )
        db.execute(
            "UPDATE maintenance_schedule SET attempts=0,last_scan=?,revision=?,reason='completed' WHERE owner=?",
            (int(clock()), sha, owner),
        )
    if result["status"] == "failed":
        return "completed_with_violations"
    return "completed"


def poll(repo, p, base, valid=None):

    out = observations.home().resolve()
    if not p.maintenance_sha256:
        return
    key = observations.digest((p.host, p.repository_id))
    with (
        closing(connect(out)) as db,
        (out / (key + ".maintenance.lock")).open("a") as lock,
    ):
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return "busy"
        schema(db)
        if db.execute(
            "SELECT 1 FROM maintenance_schedule WHERE host=? AND repository=? AND owner!=?",
            (p.host, p.repository_id, p.checkout),
        ).fetchone():
            return "identity_changed"

        def read(grant):
            sha, ids = history(grant)
            if sha != base:
                raise ValueError("Head changed during reconciliation")
            return sha, ids

        def scan(sha):
            root = out / "issue-bases" / key if p.execute else repo
            config = approved(root, sha, p.maintenance_sha256)
            result = rules.compare(
                root, p.checkout, None, sha, config, p.maintenance_sha256
            )

            if (
                getattr(p, "maintenance_review", None)
                and result["status"] != "unverified"
            ):
                from . import reviewed

                reviewed(
                    db, repo, root, p.maintenance_review, result, "scheduled", valid
                )
            return result

        return tick(db, p, read, scan)
