"""One explicitly budgeted assessment per snapshot. Never called by PR checks."""

import json
import tomllib
from pathlib import Path

from pydantic import Field

from .. import updates
from ..agents.reviewer import LIVE_REVIEWERS, ReviewInput
from ..models import Model, Text
from ..review_result import ReviewResult
from . import rules
from .cleanup import digest, private, require


class Permission(Model):
    repository: Text
    triggers: list[Text]
    paths: list[Text] = Field(min_length=1, max_length=10)
    budget: int = Field(ge=1, le=10)
    timeout: int = Field(ge=10, le=120)
    agent: Text
    model: Text | None = None


def review(db, repo, root, path, result, trigger, valid):
    path = Path(path).absolute()
    raw = private(repo, path)
    grant = Permission.model_validate(tomllib.loads(raw))
    owner = result["repository"]
    head = result["head"]
    require(
        grant.repository == owner
        and trigger in grant.triggers
        and grant.agent in LIVE_REVIEWERS,
        "Review not approved for this repository, trigger or reviewer",
    )
    config, policy = rules.policy(root, head)
    require(policy == result["policy"], "Maintenance policy changed")
    files, gaps, _ = rules.snapshot(root, head, config)
    context = {name: files.get(name) for name in grant.paths}
    require(
        not gaps and all(context.values()) and len(json.dumps(context)) <= 48000,
        "Check approved review paths and 48k context limit",
    )
    key = digest([owner, head, policy, trigger, digest(raw), rules.VERSION])
    db.execute(
        "CREATE TABLE IF NOT EXISTS maintenance_reviews(owner TEXT,id TEXT PRIMARY KEY,grant_id TEXT,body TEXT)"
    )
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT body FROM maintenance_reviews WHERE id=?", (key,)
        ).fetchone()
        if row:
            require(
                row[0],
                "Previous review uncertain. Inspect before renewing authorization",
            )
            return json.loads(row[0])
        require(not updates.offline(), "Offline. Use saved reviews only")
        require(
            db.execute(
                "SELECT count(*) FROM maintenance_reviews WHERE owner=? AND grant_id=?",
                (owner, digest(raw)),
            ).fetchone()[0]
            < grant.budget,
            "Review budget exhausted",
        )
        db.execute(
            "INSERT INTO maintenance_reviews VALUES(?,?,?,NULL)",
            (owner, key, digest(raw)),
        )
    request = ReviewInput(
        task=None,
        base_commit=head,
        patch_sha256=digest(context),
        diff="",
        original={},
        candidate=context,
        verification={
            "maintenance_snapshot": True,
            "status": "unverified",
            "trigger": trigger,
        },
    )
    if trigger == "scheduled":
        require(valid and valid(), "Watcher grant changed")
    require(raw == private(repo, path), "Review grant changed")
    response = LIVE_REVIEWERS[grant.agent](grant.model).review(request, grant.timeout)
    require(
        len(response) <= 128000
        and raw == private(repo, path)
        and (trigger != "scheduled" or valid()),
        "Invalid review or changed permission",
    )
    assessment = ReviewResult.model_validate_json(response)
    findings = []
    for item in assessment.findings:
        require(
            item.file in context
            and item.line <= len(context[item.file].splitlines())
            and item.impact,
            "Missing review location or impact",
        )
        findings.append(
            dict(
                rule="REVIEW",
                path=item.file,
                line=item.line,
                symbol=item.category + "-" + str(item.line),
                severity="advisory",
                source="reviewer",
                change="present",
                action=item.recommendation,
                after=digest(
                    [context[item.file].splitlines()[item.line - 1], item.evidence]
                ),
                evidence=item.evidence,
                reason=item.description,
                impact=item.impact,
                example=item.suggested_test,
            )
        )
    receipt = dict(
        id=key,
        agent=grant.agent,
        model=grant.model,
        verdict=assessment.verdict,
        findings=findings,
    )
    with db:
        db.execute(
            "UPDATE maintenance_reviews SET body=? WHERE id=?",
            (json.dumps(receipt), key),
        )
    return receipt
