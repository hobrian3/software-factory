"""Opt-in draft PRs. Only the operator's submission can authorize a remote write."""

import fcntl
import json
import re
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode

from .. import github, replay, updates, workspace
from ..agents import LIVE_AGENTS
from ..agents.reviewer import LIVE_REVIEWERS
from ..artifacts import outcome_fields, write
from ..models import Task
from .review_policy import validate_review


def verified(run):
    r = run.report
    m = replay.recorded_manifest(run)
    n = len(r["attempts"])
    if (
        r["status"] != "passed"
        or not n
        or m["attempt"] != n
        or r["patch_attempt"] != n
        or r["repo"] != m["repo"]
        or r["task_sha256"] != m["artifacts"]["task.toml"]
        or r["verification_sha256"] != m["artifacts"]["verification.toml"]
        or r["tests_sha256"] != m["artifacts"]["acceptance.py"]
        or not re.fullmatch("[0-9a-f]{40}", r["base_commit"])
    ):
        raise ValueError("A passed GitHub delivery at the recorded base is required")
    a = r["attempts"][-1]
    saved = json.loads(
        replay.read_checked(
            run.path / f"attempts/{n:03d}/verification.json",
            m["artifacts"][f"attempts/{n:03d}/verification.json"],
        )
    )
    saved.pop("output", None)
    if (
        saved != a
        or a["number"] != n
        or a["exit_code"] != 0
        or outcome_fields(a) != m["original"]
        or a["candidate_sha256"] != r["candidate_sha256"]
        or a["patch_sha256"] != r["patch_sha256"]
    ):
        raise ValueError("Verification identity mismatch")
    review = next(
        (v for v in reversed(r.get("reviews", [])) if not v["standalone"]), None
    )
    if not review or not re.fullmatch("[0-9a-f]{32}", review["review_id"]):
        raise ValueError("A passing enforced delivery review is required")
    validate_review(run, review, m)
    if (
        review["run_id"] != r["run_id"]
        or review["mode"] != "enforced"
        or review["status"] != "completed"
        or review["verdict"] != "passed"
        or review["decision"]["blocked"]
        or review["verification_status"] != "passed"
        or review["candidate_sha256"] != r["candidate_sha256"]
        or review["provider"] != r["review_agent"]
        or (
            r.get("intake")
            and ("model" not in review or review["model"] != r.get("review_model"))
        )
    ):
        raise ValueError("Review does not approve this candidate")
    if r.get("review_profile") and (
        review.get("profile") != r["review_profile"]
        or review.get("observed_model") != r["review_model"]
        or any(review.get(k) != v for k, v in r["review_runtime"].items())
    ):
        raise ValueError("Review runtime mismatch")
    return m, review


def candidate(run, folder, *, move=None):
    if run.report.get("cleanup") and not move:
        raise ValueError(
            "Local cleanup only. Draft publication and automatic merge are unsupported."
        )
    r = run.report
    if (
        r.get("review_profile")
        or r.get("review_agent") == "pi"
        or any(v.get("provider") == "pi" for v in r.get("reviews", []))
    ):
        raise ValueError("Local Pi reviews cannot authorize publication")
    m, review = verified(run)
    (folder / "change.patch").write_bytes(
        replay.read_checked(run.path / "change.patch", r["patch_sha256"])
    )
    root = replay.reconstruct(folder, m)
    tree = workspace.git(root, "write-tree").decode().strip()
    task = Task.load(run.path / "task.toml")
    changes = []
    for path in (
        workspace.git(root, "diff", "--cached", "--name-only", "-z", "HEAD")
        .decode()
        .split("\0")[:-1]
    ):
        if path not in task.allowed_paths:
            raise ValueError("Change outside approved scope")
        mode, oid, _ = (
            workspace.git(root, "ls-files", "--stage", "--", path)
            .decode()
            .split(maxsplit=2)
        )
        if mode not in ("100644", "100755"):
            raise ValueError("Only regular text files can be published")
        content = workspace.git(root, "cat-file", "blob", oid).decode()
        changes.append(dict(path=path, mode=mode, type="blob", content=content))
    if not changes:
        raise ValueError("Empty draft")
    if move:
        if (
            tree != move["tree"]
            or r["patch_sha256"] != move["patch_sha256"]
            or [c["path"] for c in changes] != [move["plan"]["path"]]
            or m["cleanup"]["tree"] != tree
            or r["execution_type"] != "maintenance"
            or review["execution_type"] != "live"
            or review["provider"] not in LIVE_REVIEWERS
        ):
            raise ValueError("Verified rename and live independent review required")
    live = (
        r["execution_type"] == review["execution_type"] == "live"
        and r["agent"] in LIVE_AGENTS
        and review["provider"] in LIVE_REVIEWERS
    )
    return dict(
        branch=f"factory/{r['run_id']}-{tree[:12]}",
        tree=tree,
        parent=r["base_commit"],
        candidate=r["candidate_sha256"],
        live=live,
    ), changes


def submit(path, plan, changes, state, *, authorize=None, issue_body=None):
    def api(endpoint, payload=None):
        if payload is not None and authorize:
            authorize()
        return github.api(endpoint, payload, host=plan["host"])

    target, branch, base = plan["target"], plan["branch"], plan["base"]
    prefix = f"repos/{target}/"

    def save(status, **values):
        state.update(status=status, **values)
        write(path, state)

    def confirm(pr):
        if (
            state["status"] != "pr_uncertain"
            or pr["draft"] is not (issue_body is None)
            or pr["head"]["ref"] != branch
            or pr["base"]["ref"] != base
            or pr["head"]["repo"]["full_name"].lower() != target.lower()
            or pr["head"]["sha"] != state["commit"]
            or pr["base"]["sha"] != plan["parent"]
            or type(pr["number"]) is not int
            or pr["number"] < 1
        ):
            raise ValueError("Unexpected pull request identity")
        save("submitted", number=pr["number"])

    def current():
        if api(prefix + "git/ref/heads/" + base)["object"]["sha"] != plan["parent"]:
            raise ValueError("Remote base changed. Verify a new delivery")

    if state["status"] == "commit_uncertain":
        raise ValueError(
            "Uncertain Git commit creation. Inspect GitHub before continuing"
        )
    metadata = api(prefix.rstrip("/"))
    if metadata["full_name"].lower() != target.lower():
        raise ValueError("GitHub repository mismatch")
    if "approved_at" in plan and not github.matches(plan, metadata):
        raise ValueError(
            "GitHub identity, permissions or default branch changed. Renew approval"
        )
    query = urlencode(dict(state="all", head=target.split("/")[0] + ":" + branch))
    pulls = api(prefix + "pulls?" + query)
    if pulls:
        if len(pulls) != 1:
            raise ValueError("Conflicting remote pull requests")
        confirm(pulls[0])
        return
    if state["status"] == "pr_uncertain":
        raise ValueError("Uncertain PR creation. Inspect GitHub before reconciliation")
    current()
    refs = api(prefix + "git/matching-refs/heads/" + branch)
    if refs:
        if (
            len(refs) != 1
            or refs[0]["ref"] != "refs/heads/" + branch
            or refs[0]["object"]["sha"] != state.get("commit")
        ):
            raise ValueError("Conflicting remote branch")
    elif state["status"] in ("ref_uncertain", "branch_created"):
        raise ValueError("Uncertain or removed remote branch")
    elif state["status"] != "commit_created":
        base_tree = api(prefix + "git/commits/" + plan["parent"])["tree"]["sha"]
        tree = api(prefix + "git/trees", dict(base_tree=base_tree, tree=changes))
        if tree["sha"] != plan["tree"]:
            raise ValueError("Remote tree mismatch")
        save("commit_uncertain")
        commit = api(
            prefix + "git/commits",
            dict(
                message="Verified Factory change",
                tree=plan["tree"],
                parents=[plan["parent"]],
            ),
        )
        if (
            commit["tree"]["sha"] != plan["tree"]
            or [p["sha"] for p in commit["parents"]] != [plan["parent"]]
            or not re.fullmatch("[0-9a-f]{40}", commit["sha"])
        ):
            raise ValueError("Remote commit mismatch")
        save("commit_created", commit=commit["sha"])
    if not refs:
        current()
        save("ref_uncertain")
        ref = api(
            prefix + "git/refs", dict(ref="refs/heads/" + branch, sha=state["commit"])
        )
        if ref["object"]["sha"] != state["commit"]:
            raise ValueError("Remote branch mismatch")
    save("branch_created")
    current()
    if api(prefix + "git/ref/heads/" + branch)["object"]["sha"] != state["commit"]:
        raise ValueError("Remote head changed")
    save("pr_uncertain")
    pr = api(
        prefix + "pulls",
        dict(
            head=branch,
            base=base,
            draft=issue_body is None,
            title="Verified Factory change " + plan["tree"][:12],
            body=issue_body
            or plan.get("cleanup_summary")
            or "Deterministic verification and enforced review passed. Human review required."
            + (
                " Factory improvement " + plan["improvement"]
                if "improvement" in plan
                else ""
            ),
        ),
    )
    confirm(pr)


def draft(run, *, send=False, preview=None):
    if not send:
        return _draft(run, preview=preview)
    from ..observations import event

    try:
        state = _draft(run, send=True)
    except Exception:
        event(
            "draft", "publication_failed", run.report.get("repo"), out=run.path.parent
        )
        raise
    event(
        "draft",
        "submitted",
        run.report.get("repo"),
        success=True,
        out=run.path.parent,
        source="draft:" + run.path.name,
    )
    return state


def _draft(run, *, send=False, preview=None):
    path = run.path / "draft.json"
    r = run.report
    request = r.get("draft_pr")
    if send and (not request or updates.offline()):
        raise ValueError("Requires an authorized delivery and online mode")
    with TemporaryDirectory() as tmp:
        plan, changes = candidate(run, Path(tmp))
    if key := r.get("improvement_id"):
        from ..improvements import active, publication

        if not re.fullmatch("[a-f0-9]{20}", key):
            raise ValueError("Improvement publication not approved")
        plan["improvement"] = key
    repo = Path(r["repo"])
    plan.update(request or github.destination(repo, **preview))
    if not send:
        return dict(
            **plan,
            authorized=bool(request),
            files=len(changes),
            publication=json.loads(path.read_text()) if path.exists() else None,
        )
    if not plan["live"]:
        raise ValueError("Requires live delivery and live review")
    with (run.path.parent / "draft.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if key and publication(run.path.parent, "drafts", active(run)) != request:
            raise ValueError("Improvement authorization changed")
        github.recheck(repo, request)
        state = (
            json.loads(path.read_text())
            if path.exists()
            else dict(plan=plan, status="pending")
        )
        if state["plan"] != plan:
            raise ValueError("Publication identity changed")
        if state["status"] != "submitted":
            write(path, state)
            if r["attempts"][-1].get("test_integrity"):
                submit(
                    path,
                    plan,
                    changes,
                    state,
                    authorize=lambda: verified(run),
                )
            else:
                submit(path, plan, changes, state)
        return state


def automatic(run):
    if run.report.get("draft_pr") and run.report["status"] == "passed":
        try:
            draft(run, send=True)
        except Exception:
            print(
                f"Draft pending. Inspect with factory draft {run.path.name}",
                file=sys.stderr,
            )


def cleanup_draft(run, key):
    """Explicit operator action. Separate from automatic issue integration."""
    from ..maintenance.delivery import active

    repo = Path(run.report["repo"])
    request = github.read(repo)
    if not request or updates.offline():
        raise ValueError("Online mode and repository draft approval required")
    path = run.path / "draft.json"
    with (run.path.parent / "draft.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)

        def authorize():
            github.recheck(repo, request)
            data, _ = active(run)
            if (
                run.report["cleanup"] != key
                or not data.get("move_policy")
                or data["plan"]["branch"] != request["base"]
                or data["reviewer"] not in LIVE_REVIEWERS
            ):
                raise ValueError(
                    "Only approved link repairs with live review can publish"
                )
            if data.get("destination") != {
                k: request[k] for k in ("repository_id", "host", "target")
            }:
                raise ValueError("No link repair permission for this GitHub repository")
            verified(run)
            return data

        data = authorize()
        with TemporaryDirectory() as folder:
            plan, changes = candidate(run, Path(folder), move=data)
        plan.update(
            request,
            cleanup_summary="Repair a moved Markdown link in `"
            + data["plan"]["path"]
            + "`. Independent acceptance, pytest integrity and review passed. Human integration required.",
        )
        state = (
            json.loads(path.read_text())
            if path.exists()
            else dict(plan=plan, status="pending")
        )
        if state["plan"] != plan:
            raise ValueError("Publication identity changed")
        if state["status"] != "submitted":
            write(path, state)
            submit(path, plan, changes, state, authorize=authorize)
        return state
