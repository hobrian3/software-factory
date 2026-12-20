"""Allowlisted projections of the authoritative report and digest-bound artifacts."""

import hashlib
import json
import os
import re
import stat
from contextlib import ExitStack
from itertools import islice
from pathlib import Path

from ..execution.review_policy import latest_decision
from ..replay.bundle import safe_name, scan

KEY = re.compile("(?:img-)?[a-f0-9]{32}")
PRIVATE = re.compile(
    r"(?i)internal|secret|password|private|token|credential|api[_-]?key|bearer|://|\w@\w|(?:/home/|/users/|/tmp/)|[a-z0-9_-]{48,}"
)
STATES = set(
    "generating reviewing checking_baseline review_finished review_check attempt_finished passed failed blocked running queued verifying skipped unexecuted not_run unknown timeout rejected repeated unverified completed unavailable pending cancelled interrupted waiting unresolved resolved open confirmed contradicted changes_requested unconfirmed ambiguous conflicting success error insufficient_evidence".split()
)


def label(value, default="Unavailable"):
    if (
        isinstance(value, str)
        and re.fullmatch(r"[\w.][\w .,:+()\[\]-]{0,95}", value)
        and not PRIVATE.search(value)
    ):
        return value
    return default


def state(value):
    return value if isinstance(value, str) and value in STATES else "unknown"


def digest(value):
    if isinstance(value, str) and re.fullmatch(
        r"(?:sha256:)?(?:[0-9a-f]{40}|[0-9a-f]{64})", value
    ):
        return value


def number(value):
    return value if type(value) in (int, float) and 0 <= value < 10**12 else None


def read_file(root, name, limit, offset=0):
    # Never follow a link out of a run, even through intermediate directories.
    with ExitStack() as stack:
        parent = None
        for part in (root.name, *name.split("/")):
            if part in ("", ".", ".."):
                raise ValueError("Invalid reference")
            parent = os.open(
                part if parent is not None else root,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=parent,
            )
            stack.callback(os.close, parent)
        if not stat.S_ISREG(os.fstat(parent).st_mode):
            raise ValueError("Not a regular file")
        with os.fdopen(parent, "rb", closefd=False) as f:
            f.seek(offset)
            raw = f.read(limit + 1)
    return raw


def artifact(root, name, expected, limit=65536):
    if not digest(expected):
        raise ValueError("Digest unavailable")
    raw = read_file(root, name, limit)
    if len(raw) > limit:
        raise ValueError("Size limit exceeded")
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("Digest mismatch")
    return raw


def patch(root, a):
    if not a.get("patch_sha256"):
        return {"notice": "No saved patch for this attempt."}
    try:
        data = artifact(
            root, f"attempts/{a['number']:03d}/change.patch", a["patch_sha256"]
        )
    except OSError:
        return {"notice": "Saved patch unavailable."}
    except ValueError as exc:
        return {"notice": str(exc)}
    try:
        if not data:
            return {"notice": "Empty patch."}
        scan(data)
        text = data.decode()
        if "GIT binary patch" in text or "Binary files " in text or "\0" in text:
            return {"notice": "Binary changes hidden."}
        if PRIVATE.search(text) or re.search(
            r"[\x00-\x08\x0b-\x1f\u202a-\u202e]", text
        ):
            raise ValueError
        files = []
        for line in text.splitlines():
            if line.startswith("diff --git "):
                match = re.fullmatch(r"diff --git a/([\w./-]+) b/\1", line)
                if not match:
                    raise ValueError
                safe_name(match[1])
                files.append(match[1])
            if line.startswith(("--- ", "+++ ")):
                prefix = "a/" if line.startswith("--- ") else "b/"
                if not files or line[4:] not in ("/dev/null", prefix + files[-1]):
                    raise ValueError
            if len(line) > 1200:
                raise ValueError
        if not text.startswith("diff --git ") or not files or len(files) > 64:
            raise ValueError
        return dict(files=files, text=text)
    except ValueError:
        return {"notice": "Sensitive or unsupported patch hidden."}


def changes(root, a):
    # Only counts cross the LAN boundary. No filenames, source or patch notices from disk.
    try:
        data = artifact(
            root, f"attempts/{a['number']:03d}/change.patch", a.get("patch_sha256")
        )
    except (OSError, ValueError, KeyError):
        return {"notice": "Change counts unavailable."}
    if (
        not data
        or b"GIT binary patch" in data
        or b"Binary files " in data
        or b"\0" in data
    ):
        return {"notice": "Change counts unavailable."}
    files = added = removed = 0
    hunk = False
    for line in data.splitlines():
        if line.startswith(b"diff --git "):
            files += 1
            hunk = False
        elif line.startswith(b"@@ "):
            hunk = True
        elif hunk:
            added += line.startswith(b"+")
            removed += line.startswith(b"-")
    return dict(files=files, added=added, removed=removed)


def identity(r):
    repo = r.get("repo", "")
    return dict(
        id=r["run_id"],
        task=label(r.get("task_id"), "Task unavailable"),
        repo=label(Path(repo).name),
        checkout=hashlib.sha256(repo.encode()).hexdigest()[:12] if repo else None,
        provider=label(r.get("agent"), "Factory"),
        status=state(r.get("status")),
        kind=label(r.get("execution_type"), "unknown"),
        base=digest(r.get("base_commit")),
    )


def findings(db, r, n):
    result = []
    for review in r.get("reviews", [])[:80]:
        if not n or n > len(r["attempts"]) or review.get("attempt") != n:
            continue
        if review.get("patch_sha256") != r["attempts"][n - 1].get("patch_sha256"):
            continue
        decision = latest_decision(r, review) or {}
        for item in decision.get("findings", [])[:30]:
            key = digest(item.get("finding_id"))
            if not key:
                continue
            repairs = [
                dict(
                    attempt=number(p.get("attempt")),
                    outcome=state(p.get("outcome")),
                    candidate=digest(p.get("candidate")),
                    recheck=state(p.get("resolution", {}).get(key)),
                )
                for p in r.get("review_repairs", [])[:100]
                if p.get("review_id") == review.get("review_id")
                and key in p.get("findings", [])
            ]
            pin = r.get("repair_policy", {}).get("checks", {}).get(key, {})
            check = pin.get("run_id", "")
            evidence = [
                dict(id=c["run_id"], status=state(c.get("status")))
                for c in islice(item.get("independent_evidence", []), 64)
                if KEY.fullmatch(c.get("run_id", ""))
            ]
            result.append(
                dict(
                    id=key,
                    evidence=evidence,
                    priority=label(item.get("priority")),
                    confirmation=state(item.get("confirmation")),
                    action=label(item.get("action")),
                    authorized=check if KEY.fullmatch(check) else None,
                    repairs=repairs,
                )
            )
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='finding_links_v1' AND type='table'"
    ).fetchone():
        prefix = f"{r['run_id']}-{n}" if n else r["run_id"]
        for key, fix, confirmation in db.execute(
            "SELECT id,revision,confirmation FROM finding_links_v1 WHERE id=? OR id GLOB ? LIMIT 32",
            (prefix, prefix + "-[0-9]*"),
        ):
            if KEY.fullmatch(confirmation):
                result.append(dict(id=label(key), fix=digest(fix), link=confirmation))
    return result


def blocker(r):
    # Errors can contain file names, provider messages and command arguments.
    for prefix in (
        "Missing executable or input file",
        "Execution budget exhausted",
        "Baseline verification timed out",
        "Required baseline check timed out",
        "Check baseline runtime dependencies and timeout limits",
        "Missing passing requirement evidence",
        "Baseline must reproduce the mapped failures",
        "Acceptance checks already pass on the base commit",
        "Worker interrupted",
        "Local verification interrupted",
        "Review blocked",
        "Verification infrastructure failed",
    ):
        if str(r.get("error", "")).startswith(prefix):
            return prefix
    return label(r.get("failure_class") or r.get("category"), None)


def detail(db, out, key, selected, *, remote=False):
    from .activity import boundaries
    from .verification import verification

    image = key.startswith("img-")
    table = "image_checks_v1" if image else "tasks"
    row = db.execute(
        f"SELECT report FROM {table} WHERE id=? AND length(CAST(report AS BLOB))<=4194304",
        (key,),
    ).fetchone()
    if not row:
        raise ValueError
    r = json.loads(row[0])
    if r["run_id"] != key:
        raise ValueError
    attempts = list(r.get("attempts", []))
    if r.get("patch_attempt") == len(attempts) + 1:
        attempts.append(
            dict(
                number=r["patch_attempt"],
                patch_sha256=r["patch_sha256"],
                status="unknown",
            )
        )
    n = selected or len(attempts)
    if not 0 <= n <= len(attempts) <= 100:
        raise ValueError
    if any(a.get("number") != i for i, a in enumerate(attempts, 1)):
        raise ValueError
    a = attempts[n - 1] if n else {}
    root = out / key
    budget = r.get("repair_budget", {})
    last = next(
        (
            v
            for v in reversed(r.get("reviews", []))
            if not v.get("standalone") and v.get("attempt") == len(attempts)
        ),
        {},
    )
    decision = (latest_decision(r, last) or {}) if last else {}
    action = label(last.get("recommended_action"), None)
    if decision.get("repair_eligible"):
        action = "review_repair_eligibility"
    elif decision.get("reason") == "investigate":
        action = "investigate"
    candidate = a.get("candidate_sha256")
    if r.get("patch_attempt") == n and r.get("patch_sha256") == a.get("patch_sha256"):
        candidate = candidate or r.get("candidate_sha256")
    data = identity(r)
    if image:
        data.update(
            kind="standalone image",
            task="Final image",
            repo="Standalone",
            checkout=digest(r.get("repository")),
            base=digest(r.get("revision")),
        )
    if n and not candidate and r.get("manifest_sha256"):
        try:
            m = json.loads(
                artifact(root, "manifest.json", r["manifest_sha256"], 262144)
            )
            if (
                m["run_id"] == key
                and m["attempt"] == n
                and m["artifacts"]["change.patch"] == a.get("patch_sha256")
            ):
                candidate = m["candidate_sha256"]
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return dict(
        **data,
        boundaries=boundaries(r),
        verification=verification(root, r, attempts, n),
        attempts=[state(x.get("status")) for x in attempts],
        selected=n,
        candidate=digest(candidate),
        patch_id=digest(a.get("patch_sha256")),
        patch=changes(root, a) if remote else patch(root, a),
        scope=label(a.get("scope"), "No explicit scope result"),
        findings=findings(db, r, n),
        reason=blocker(r),
        review=label(decision.get("reason"), None),
        action=action,
        mode=label(r.get("mode"), None),
        image=digest(r.get("image_id")),
        platform=r["platform"]
        if re.fullmatch(r"linux/[a-z0-9_]{1,16}", r.get("platform") or "")
        else None,
        uid=number(r.get("uid")),
        remaining=number(budget.get("remaining")),
        overall=number(budget.get("overall_remaining")),
        elapsed=number(r.get("execution_seconds")),
        attempt_seconds=number(a.get("attempt_seconds")),
    )
