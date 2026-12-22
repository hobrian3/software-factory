"""Verify one operator-derived patch. No model writes, automatic repairs or publication."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import harness, replay, workspace
from ..artifacts import write
from ..execution import review
from .cleanup import digest, recheck, retirements
from .operations import Plan, apply, derive, require, sha


def active(run):
    r = run.report
    row = run.db.execute(
        "SELECT body,approval FROM cleanup_requests WHERE owner=? AND id=? AND run=? AND status='queued'",
        (r["repository_id"], r["cleanup"], r["run_id"]),
    ).fetchone()
    require(row, "No active cleanup approval")
    data = json.loads(row[0])
    approval = json.loads(row[1])
    require(
        digest(data) == approval["digest"] == r["cleanup"]
        and approval["retire"] == retirements(data)
        and data["base"] == r["base_commit"]
        and data["checks"]["profile"] == r["verification_sha256"]
        and data["checks"]["cases"] == r["extra_inputs"]["cases.json"]
        and data["checks"]["images"] == r["runtime_images"]
        and data["reviewer"] == r["review_agent"]
        and data["fixtures"] == r["review_fixtures"]
        and r["review_mode"] == "enforced"
        and not r["max_retries"],
        "Cleanup binding mismatch",
    )
    recheck(run.db, Path(r["repo"]), data)
    return data, approval


def passing(result):
    sample = result.get("pytest", {})
    require(
        result["status"] == "passed"
        and result["exit_code"] == 0
        and sample.get("status") == "complete"
        and sample.get("cases")
        and set(sample["cases"].values()) == {"passed"}
        and all(c["status"] == "passed" for c in result["project_checks"]),
        "Cleanup needs complete passing acceptance and pytest evidence",
    )
    return sample


def projected(before, after, proof):
    a, b = passing(before), passing(after)
    require(
        all(sha(name.encode()) in a["cases"] for name in proof.get("declared", [])),
        "Incomplete static test collection",
    )
    retired = {sha(i["id"].encode()) for i in proof["removed"]}
    require(
        len(retired) == len(proof["removed"])
        and retired <= a["cases"].keys()
        and a["cases"].keys() - retired == b["cases"].keys()
        and a["runtime_sha256"] == b["runtime_sha256"],
        "Unexpected project test collection or retirement",
    )
    for item in proof["removed"]:
        if item["retained"]:
            survivor = item["id"].split("::")[0] + "::" + item["retained"]
            require(sha(survivor.encode()) in b["cases"], "Missing retained identity")
    return dict(
        before,
        pytest=dict(a, cases={k: v for k, v in a["cases"].items() if k not in retired}),
    )


def execute(run, spec, tests):
    r = run.report
    data, approval = active(run)
    require(
        not r.get("cleanup_started")
        and not r.get("attempts")
        and not r.get("review_started"),
        "Reconcile prior cleanup attempt. No automatic resubmission.",
    )
    plan = Plan.model_validate(data["plan"])
    base = data["base"]
    repo = Path(r["repo"])
    target, proof = derive(repo, base, plan)
    require(proof == data["proof"], "Cleanup source evidence changed")
    r.update(
        image_id=spec.image,
        verification_timeout_seconds=spec.timeout_seconds,
        task_kind="cleanup",
        cleanup_started=True,
    )
    run.save()
    with TemporaryDirectory() as tmp:
        root = Path(tmp) / "source"
        workspace.snapshot(repo, root, base)
        workspace.prepare_source(root)
        run.event("checking_baseline")
        baseline = harness.verify_candidate(
            root, spec, tests, run.path / "baseline", spec.image
        )
        path = run.path / "baseline.json"
        write(path, baseline)
        baseline.pop("output", None)
        r.update(baseline=baseline, baseline_sha256=sha(path.read_bytes()))
        run.save()
        passing(baseline)
        active(run)
        patch = apply(root, plan, target)
        require(
            sha(patch) == data["patch_sha256"]
            and workspace.git(root, "write-tree").decode().strip() == data["tree"],
            "Approved patch changed",
        )
        workspace.prepare_source(root)
        r.update(
            patch_attempt=1,
            patch_sha256=sha(patch),
            candidate_sha256=replay.tree_hash(root),
        )
        folder = run.path / "attempts/001"
        folder.mkdir(parents=True, exist_ok=True)
        for parent in (run.path, folder):
            (parent / "change.patch").write_bytes(patch)
        run.save()
        with TemporaryDirectory() as tmp2:
            stage = Path(tmp2)
            (stage / "change.patch").write_bytes(patch)
            verified = replay.reconstruct(stage, dict(r, file_mode=0o644))
            require(
                workspace.git(verified, "write-tree").decode().strip() == data["tree"],
                "Unexpected reconstructed tree",
            )
            result = harness.verify_candidate(verified, spec, tests, folder, spec.image)
        result.update(
            number=1, patch_sha256=sha(patch), candidate_sha256=r["candidate_sha256"]
        )
        try:
            adjusted = projected(baseline, result, proof)
        except ValueError:
            write(folder / "unverified.json", result)
            raise
        result["test_integrity"] = harness.integrity.decision(
            spec.test_integrity,
            adjusted,
            result,
            run_id=r["run_id"],
            base_commit=base,
            candidate_sha256=r["candidate_sha256"],
            patch_sha256=sha(patch),
            attempt=1,
            verification_sha256=r["verification_sha256"],
            baseline_sha256=r["baseline_sha256"],
        )
        harness.integrity.enforce(result)
        require(result["status"] == "passed", "Integrity failure")
        write(folder / "verification.json", result)
        result.pop("output", None)
        r["attempts"].append(result)
        r["cleanup_record"] = dict(
            version=1,
            approval=approval,
            proof=proof,
            tree=data["tree"],
            operation=plan.operation,
            before=digest(baseline["pytest"]),
            after=digest(result["pytest"]),
        )
        replay.record(run, root, result)
        run.save()
    active(run)
    r["review_started"] = True
    run.save()
    require(review.gate(run) is None, "A new proposal is required for repairs")
    active(run)
    require(
        r["reviews"][-1]["verdict"] == "passed", "Passing independent review required"
    )
    run.finish("passed", disposition="local_patch_requires_human_review")


def integrated(run, repo, data):
    from ..execution.drafts import verified
    from .cleanup import check_branch, profile

    require(run.report["cleanup"] == digest(data), "Run identity mismatch")
    m, _ = verified(run)
    head = check_branch(repo, data["plan"]["branch"])
    workspace.git(repo, "merge-base", "--is-ancestor", data["base"], head)
    require(
        head != data["base"]
        and workspace.git(repo, "rev-parse", head + "^{tree}").decode().strip()
        == data["tree"],
        "Integrate the exact reviewed tree first",
    )
    require(
        profile(repo, Path(data["verification"]))[2] == data["checks"],
        "Verification changed",
    )
    from . import rules

    config, policy = rules.policy(repo, head)
    proof = rules.compare(repo, data["owner"], data["base"], head, config, policy)
    require(
        policy == data["proof"]["policy"]
        and proof["status"] == "reported"
        and not any(
            f["rule"].startswith("DOC_") and f["change"] in ("introduced", "worsened")
            for f in proof["findings"]
        ),
        "Integrated assessment failed",
    )
    require(
        m["cleanup"]["tree"] == data["tree"] and replay.reverify(run)["matches"],
        "Post-integration verification failed",
    )
    require(
        check_branch(repo, data["plan"]["branch"]) == head,
        "Branch moved during verification",
    )
    write(
        run.path / "integration.json",
        dict(head=head, tree=data["tree"], assessment=proof, replay_matches=True),
    )
    return head
