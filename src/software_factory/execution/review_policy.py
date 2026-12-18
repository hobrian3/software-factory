"""Factory decisions consume validated recommendations and operator-linked checks."""

import hashlib
import json

from .. import replay
from ..artifacts import Run
from ..harness.outcomes import check_result
from ..review_result import PRIORITY


def _claim(item):
    return item["file"], item["line"], item["category"], item["description"]


def finding_id(item):
    # Changing priority alone must not change the identity of a defect.
    key = [
        "finding-v3",
        *_claim(item),
        item["evidence"],
        item["recommendation"],
        item["suggested_test"],
        item.get("impact"),
    ]
    return hashlib.sha256(json.dumps(key).encode()).hexdigest()


def claim_check(owners, key, manifest):
    # Rerunning the same focused inputs does not make a second independent check.
    files = manifest["artifacts"]
    identity = tuple(
        files.get(name)
        for name in ("verification.toml", "acceptance.py", "cases.json", "approved.png")
    )
    if owners.setdefault(identity, key) != key:
        raise ValueError("Use a different focused check for each finding")


def check_owners(out, db, approved):
    owners = {}
    for key, pin in approved.items():
        source = Run.load(out, db, pin["run_id"])
        if source.report["manifest_sha256"] != pin["manifest_sha256"]:
            raise ValueError("Review check manifest changed")
        claim_check(owners, key, replay.recorded_manifest(source))
    return owners


def decide(record, evidence=()):
    enforced = record["mode"] == "enforced"
    groups = {}
    for item in record["findings"]:
        groups.setdefault(_claim(item), []).append(item)
    findings = []
    for group in groups.values():
        item = min(group, key=lambda f: (PRIORITY[f["severity"]], finding_id(f)))
        key = finding_id(item)
        priority = PRIORITY[item["severity"]]
        ambiguous = any(finding_id(f) != key for f in group)
        checks = [c for c in evidence if c["finding_id"] == key and not ambiguous]
        outcomes = {c["status"] for c in checks}
        confirmation = {
            frozenset(): "unconfirmed",
            frozenset({"failed"}): "confirmed",
            frozenset({"passed"}): "contradicted",
        }.get(frozenset(outcomes), "conflicting")
        if ambiguous:
            confirmation = "ambiguous"
        findings.append(
            dict(
                **{"impact": None, "confidence": None, **item},
                finding_id=key,
                priority=priority,
                confirmation=confirmation,
                resolution="open",
                action={
                    "P0": "human_intervention",
                    "P1": "block"
                    if confirmation == "confirmed" and enforced
                    else "investigate",
                    "P2": "report",
                    "P3": "advisory",
                }[priority],
                independent_evidence=checks,
            )
        )
    findings.sort(key=lambda f: f["priority"])
    serious = [f for f in findings if f["priority"] in ("P0", "P1")]
    if record["status"] != "completed":
        reason = {
            "context_unavailable": "insufficient_evidence",
            "context_too_large": "insufficient_evidence",
            "binary_context": "insufficient_evidence",
            "deadline": "infrastructure_failure",
        }.get(record.get("error"), "reviewer_failure")
    elif serious and serious[0]["priority"] == "P0":
        reason = "human_intervention"
    elif record["verdict"] == "insufficient_evidence":
        reason = "insufficient_evidence"
    elif any(f["confirmation"] != "confirmed" for f in serious):
        reason = "investigate"
    elif serious:
        reason = "confirmed_defect"
    else:
        reason = "non_blocking" if findings else "clear"
    return dict(
        policy="enforced-v2" if enforced else "advisory-v1",
        review_id=record["review_id"],
        base_commit=record["base_commit"],
        patch_sha256=record["patch_sha256"],
        candidate=record.get("candidate_sha256")
        or record.get("head_commit")
        or record["patch_sha256"],
        reason=reason,
        blocked=enforced and reason not in ("clear", "non_blocking"),
        repair_eligible=enforced and reason == "confirmed_defect",
        findings=findings,
    )


def latest_decision(report, review):
    return next(
        (
            d
            for d in reversed(report.get("review_assessments", []))
            if d["review_id"] == review["review_id"]
        ),
        review.get("decision"),
    )


def link_evidence(run, links):
    """Under the worker lock, bind explicitly selected verification records to a blocked review."""
    r = run.report
    review = next(
        (v for v in reversed(r.get("reviews", [])) if not v["standalone"]), None
    )
    if (
        not review
        or r.get("review_mode") != "enforced"
        or not review.get("decision", {}).get("blocked")
    ):
        raise ValueError("Expected a blocked enforced review")
    current = latest_decision(r, review)
    decision = assess(run, review, links)
    if decision != current:
        r.setdefault("review_assessments", []).append(decision)
    r["error"] = "Review blocked: " + decision["reason"]


def assess(run, review, links=()):
    """Recheck immutable artifacts even when resuming a previous assessment."""
    origin = replay.recorded_manifest(run, running=True)
    validate_review(run, review, origin)
    current = latest_decision(run.report, review)
    if not current:
        return decide(review)
    ids = {f["finding_id"] for f in review["decision"]["findings"]}
    fresh = decide(review)
    if ids != {f["finding_id"] for f in fresh["findings"]}:
        raise ValueError(
            "Legacy finding identities require a new delivery and authorization"
        )
    ambiguous = {
        f["finding_id"] for f in fresh["findings"] if f["confirmation"] == "ambiguous"
    }
    approved = run.report.get("repair_policy", {}).get("checks", {})
    owners = check_owners(run.path.parent, run.db, approved) if links else {}
    prior = [
        c
        for f in current["findings"]
        for c in f["independent_evidence"]
        if not c.get("reproduced")
    ]
    evidence = []
    previous_links = [c["finding_id"] + "=" + c["run_id"] for c in prior]
    for link in [*previous_links, *links]:
        key, _, run_id = link.partition("=")
        if key not in ids or not run_id:
            raise ValueError("Expected FINDING_ID=VERIFY_RUN_ID for this review")
        if key in ambiguous:
            raise ValueError("Ambiguous review findings require investigation")
        source = Run.load(run.path.parent, run.db, run_id)
        s = source.report
        if s.get("execution_type") != "verification" or s.get("mode") != "independent":
            raise ValueError("Expected independent factory verify evidence")
        m = replay.recorded_manifest(source)
        if (
            any(m[k] != origin[k] for k in ("base_commit", "candidate_sha256"))
            or m["artifacts"]["change.patch"] != review["patch_sha256"]
        ):
            raise ValueError("Verification evidence belongs to a different candidate")
        claim_check(owners, key, m)
        check = dict(
            finding_id=key,
            run_id=run_id,
            manifest_sha256=s["manifest_sha256"],
            status=check_result(m),
        )
        if check not in evidence:
            evidence.append(check)
    if any(c not in evidence for c in prior):
        raise ValueError("Independent evidence changed")
    for probe in run.report.get("review_probes", []):
        if (
            probe["stage"] == "confirmation"
            and probe["review_id"] == review["review_id"]
        ):
            if (
                probe["candidate_sha256"] != origin["candidate_sha256"]
                or probe["patch_sha256"] != review["patch_sha256"]
            ):
                raise ValueError("Stale confirmation")
            evidence.append(
                dict(
                    finding_id=probe["finding_id"],
                    run_id=probe["run_id"],
                    manifest_sha256=probe["manifest_sha256"],
                    status=probe["status"],
                    reproduced=True,
                )
            )
    return decide(review, evidence)


def validate_review(run, review, manifest):
    data = replay.read_checked(
        run.path / "reviews" / (review["review_id"] + ".json"),
        review["artifact_sha256"],
    )
    if (
        json.loads(data) != {k: v for k, v in review.items() if k != "artifact_sha256"}
        or manifest["base_commit"] != run.report["base_commit"]
        or manifest["artifacts"]["change.patch"] != run.report["patch_sha256"]
        or manifest["candidate_sha256"]
        != run.report.get("candidate_sha256", manifest["candidate_sha256"])
        or review["base_commit"] != manifest["base_commit"]
        or review["patch_sha256"] != manifest["artifacts"]["change.patch"]
        or review.get("candidate_sha256", manifest["candidate_sha256"])
        != manifest["candidate_sha256"]
        or review["attempt"] != manifest["attempt"]
        or review["mode"] != run.report["review_mode"]
        or manifest["original"]["status"] != "passed"
    ):
        raise ValueError("Review evidence does not match the verified candidate")
