"""Operator-approved links between committed Markdown and external golden cases."""

import json
import re
import tomllib
from typing import Literal

from pydantic import Field

from .. import workspace
from ..models import Model


class Requirement(Model):
    id: str = Field(pattern=r"^R[1-9][0-9]{0,8}$")
    check_id: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")
    baseline: Literal["expected_failure", "must_pass"]


class Mapping(Model):
    version: Literal[1]
    spec: str
    requirements: list[Requirement] = Field(min_length=2, max_length=32)


def unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON field in data check")
    return obj


def approve(path, repo, base, task, profile, files, verification):
    if task.kind != "functional" or not getattr(profile, "data", None):
        raise ValueError(
            "Requirements need a functional task with external data checks"
        )
    path = path.resolve(strict=True)
    if path.is_relative_to(repo) or not path.is_file() or path.stat().st_size > 64000:
        raise ValueError("Supply a small requirements mapping outside the repository")
    raw = path.read_bytes()
    mapping = Mapping.model_validate(tomllib.loads(raw.decode()))
    name = mapping.spec
    if (
        not name.endswith(".md")
        or name not in task.context
        or name in task.allowed_paths
    ):
        raise ValueError(
            "Put the Markdown spec in task context only, never allowed_paths"
        )
    source = workspace.safe_file(repo, name)
    if source.stat().st_size > 64000:
        raise ValueError("Spec exceeds 64 KB")
    approved = source.read_bytes()
    if approved != workspace.git(repo, "show", f"{base}:{name}"):
        raise ValueError("Commit the approved spec before submission")
    ids = []
    for line in approved.decode().splitlines():
        if re.match(r"^\s*(?:```|~~~)", line):
            raise ValueError("Fenced blocks are unsupported in requirement specs")
        if re.match(r"^\s*##(?:\s|$)", line):
            heading = re.fullmatch(r"## (R[1-9][0-9]{0,8}) — \S.*", line)
            if not heading:
                raise ValueError("Expected requirement heading: ## R1 — Behavior")
            ids.append(heading[1])
    rows = mapping.requirements
    cases = json.loads(files["cases.json"], object_pairs_hook=unique_object)
    # One invocation compares the entire JSON value, so repeating an input
    # cannot provide independent evidence for a second requirement.
    json.dumps(cases, allow_nan=False)
    if len({json.dumps(c["input"], sort_keys=True) for c in cases}) != len(cases):
        raise ValueError("Use distinct data inputs for independent checks")
    checks = [case["check_id"] for case in cases]
    if (
        len(ids) != len(set(ids))
        or sorted(ids) != sorted(row.id for row in rows)
        or not all(isinstance(c, str) for c in checks)
        or len(checks) != len(set(checks))
        or sorted(checks) != sorted(row.check_id for row in rows)
        or set(checks) & set(profile.runtimes())
    ):
        raise ValueError("Map each unique spec ID to exactly one distinct data check")
    if len({row.baseline for row in rows}) != 2:
        raise ValueError("Require both expected_failure and must_pass controls")
    files.update({"requirements.toml": raw, "spec.md": approved})
    return dict(
        requirements=mapping.model_dump(),
        approval_sources={
            "requirements.toml": str(path),
            "spec.md": str(source),
            "verification.toml": str(verification.resolve()),
            "cases.json": str((verification.parent / profile.data.cases).resolve()),
        },
    )


def outcomes(result):
    data = [c for c in result.get("project_checks", []) if c["name"] == "data"]
    if len(data) != 1:
        return {}
    return data[0].get("checks", {}).get("cases", {})


def reproduced(mapping, baseline):
    actual = outcomes(baseline)
    if any(
        actual.get(row["check_id"]) not in ("passed", "failed")
        for row in mapping["requirements"]
    ):
        raise RuntimeError("Baseline missing a behavioral data result")
    return (
        baseline["status"] == "failed"
        and all(
            actual[row["check_id"]]
            == ("failed" if row["baseline"] == "expected_failure" else "passed")
            for row in mapping["requirements"]
        )
        and all(
            c["status"] == "passed"
            for c in baseline["project_checks"]
            if c["name"] != "data" and c["required"]
        )
    )


def reference(result, path, check):
    for i, entry in enumerate(result.get("project_checks", [])):
        if entry["name"] == "data" and check in outcomes(result):
            return f"{path}/project_checks/{i}/checks/cases/{check}"


def coverage(mapping, baseline, candidate, evidence):
    before, after = outcomes(baseline), outcomes(candidate)
    rows = []
    for row in mapping["requirements"]:
        check = row["check_id"]
        rows.append(
            dict(
                id=row["id"],
                check_id=check,
                baseline=before.get(check, "unverified"),
                candidate=after.get(check, "unverified"),
                baseline_evidence=reference(baseline, "baseline.json#", check),
                candidate_evidence=reference(candidate, evidence, check),
            )
        )
    return dict(
        patch_sha256=candidate.get("patch_sha256"),
        passed=sum(r["candidate"] == "passed" for r in rows),
        total=len(rows),
        requirements=rows,
    )
