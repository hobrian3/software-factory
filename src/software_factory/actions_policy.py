"""Bind reviewed ordinary PR policy to the protected default branch."""

import hashlib
import re
from typing import Literal

from pydantic import Field, PositiveInt, field_validator, model_validator

from . import actions_rules, downstream, downstream_policy
from .downstream import number, require
from .downstream_checks import branch_controls, digest
from .downstream_onboard import (
    POLICY,
    RECONCILE,
    VERIFY,
    _reviewed_workflow,
    profile_error,
    render_actions,
)
from .downstream_policy import Policy, check_controls


class ActionsPolicy(Policy):
    version: int = Field(ge=3, le=3)
    manual_paths: list[str] = Field(default_factory=list, max_length=128)
    trusted_authors: list[PositiveInt | Literal["@owner"]] = Field(max_length=128)
    workflow_id: Literal[0] = 0
    ownership_confirmed: Literal[False] = False
    auto_paths: list[str] = Field(max_length=128)
    native_workflows: dict[str, str] = Field(max_length=16)
    native_checks: dict[str, str] = Field(max_length=64)
    actions_app_id: Literal[15368] = 15368

    @field_validator("native_workflows")
    @classmethod
    def native(cls, values):
        for path, expected in values.items():
            if (
                path.casefold() in (VERIFY, RECONCILE)
                or not re.fullmatch(
                    r"\.github/workflows/[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,127}\.ya?ml",
                    path,
                )
                or not re.fullmatch(r"[0-9a-f]{64}", expected)
            ):
                raise ValueError(
                    "Require exact native workflow paths and SHA-256 digests"
                )
        return values

    @model_validator(mode="after")
    def reviewed_paths(self):
        if not set(self.native_checks.values()) <= self.native_workflows.keys():
            raise ValueError("Map checks only to inventoried workflows")
        if self.mode == "merge" and not (
            self.native_checks
            and self.auto_paths
            and self.trusted_authors
            and self.hold_labels
        ):
            raise ValueError("Approve native checks, paths, authors and hold labels")
        return self

    @field_validator("auto_paths")
    @classmethod
    def exact(cls, values):
        if len(set(values)) != len(values) or any("*" in v or "?" in v for v in values):
            raise ValueError("Require unique exact entries")
        return values


def scope(policy, paths, lines):
    require(
        isinstance(policy, ActionsPolicy)
        and isinstance(paths, (list, tuple, set))
        and all(isinstance(path, str) for path in paths)
        and 0 < len(paths) == len(set(paths)) <= policy.max_files
        and type(lines) is int
        and len(paths) <= lines <= policy.max_changed_lines,
        "Review file and changed line limits",
        "human_review",
        "scope",
    )
    for path in paths:
        downstream_policy._ordinary(policy, path)
        require(
            path in policy.auto_paths
            and path.endswith(
                (
                    ".md",
                    ".py",
                    ".js",
                    ".jsx",
                    ".ts",
                    ".tsx",
                    ".css",
                    ".html",
                    ".go",
                    ".rs",
                    ".java",
                )
            )
            and not re.search(
                r"worker|credential|secret|security|dependenc|password|auth|permission|"
                r"(?:^|[./_-])(?:config|settings|admin|login|billing|payment|middleware|db|database|schema|deploy|release|build|vendor|generated)(?:[./_-]|$)",
                path,
                re.I,
            ),
            "Require explicitly approved low-risk source or documentation",
            "human_review",
            "scope",
        )


def _controls(api, base, policy, raw, reconcile):
    expected = render_actions(api.context.pin, policy.base)[VERIFY]
    require(
        downstream.content(api, VERIFY, base) == expected,
        "Restore the pinned verifier caller",
        code="controls",
    )
    files = {POLICY: raw, VERIFY: expected, RECONCILE: reconcile}
    tree = downstream_policy._tree(api.get, base)
    workflows = {
        path
        for path in tree
        if path.casefold().startswith(".github/workflows/")
        and path.casefold().endswith((".yaml", ".yml"))
    }
    require(
        workflows == {VERIFY, RECONCILE, *policy.native_workflows},
        "Remove competing or unreviewed workflows",
        code="ownership",
    )
    for path in policy.native_workflows:
        data = downstream.content(api, path, base)
        require(
            _reviewed_workflow(path, data, policy.native_workflows),
            "Review native CI bytes and competing merge authority",
            code="ownership",
        )
        files[path] = data

    def acceptance(path):
        files[path] = downstream.content(api, path, base)
        return files[path]

    require(
        profile_error(acceptance) is None,
        "Check independent data profile and cases",
        code="acceptance",
    )
    check_controls(tree, files)
    for path in policy.auto_paths:
        scope(policy, [path], 1)
        require(
            tree.get(path, ())[:2] == ("blob", "100644"),
            "Approve existing regular files only",
            code="scope",
        )
    trusted = {
        path: value for path, value in tree.items() if path.startswith(".factory/")
    }
    trusted.update(
        {path: hashlib.sha256(data).hexdigest() for path, data in files.items()}
    )
    return trusted


def _native_ids(api, policy, bindings):
    contexts = {
        name
        for name, app in bindings.items()
        if name != policy.check_name and app == policy.actions_app_id
    }
    paths = set(policy.native_checks.values())
    require(
        bool(contexts)
        and contexts == policy.native_checks.keys()
        and paths <= policy.native_workflows.keys(),
        "Map every required native Actions context to a reviewed workflow",
        code="native_ci",
    )
    ids = {}
    for path in sorted(paths):
        workflow = api.get("actions/workflows/" + path.split("/")[-1])
        identity = number(workflow["id"])
        require(
            workflow["state"] == "active"
            and workflow["path"] == path
            and identity != policy.workflow_id
            and identity not in ids.values(),
            "Check active native workflow identities",
            code="native_ci",
        )
        ids[path] = identity
    return ids


def parse_policy(raw):
    return downstream_policy._parse(raw, ActionsPolicy)


def active(api):
    item = api.get("actions/workflows/factorylight-reconcile.yml")
    downstream.require(
        item["state"] == "active" and item["path"] == RECONCILE,
        "Reconciliation is disabled or replaced",
    )
    return downstream.number(item["id"])


def authority(api, record):
    c = api.context
    branch, base = downstream.repository_identity(api)
    record.update(base=base, repository_id=c.repository_id)
    downstream.require(
        base == c.workflow_sha, "Dispatch from the current default branch", "stale"
    )
    raw = downstream.content(api, POLICY, base)
    policy = parse_policy(raw)
    template = render_actions(c.pin, branch)[RECONCILE]
    downstream.require(
        policy.base == branch
        and policy.factorylight_sha == c.pin
        and downstream.content(api, RECONCILE, base) == template,
        "Restore reviewed Actions policy, pin and caller",
    )
    record["controller_id"] = active(api)
    workflow = api.get("actions/workflows/factorylight-pr.yml")
    downstream.require(
        workflow["state"] == "active" and workflow["path"] == VERIFY,
        "Enable the reviewed acceptance caller",
    )
    record["workflow_id"] = downstream.number(workflow["id"])
    # Bind identities discovered from the trusted job to the reviewed workflow bytes.
    policy = policy.model_copy(update={"workflow_id": workflow["id"]})
    record["controls"] = digest(_controls(api, base, policy, raw, reconcile=template))
    api.rule = actions_rules.protection(api, branch, base)
    protection, bindings, _, rule = branch_controls(
        api.get, api.pages, policy, dict(ref=branch, sha=base), None
    )
    downstream.require(
        all(app == policy.actions_app_id for app in bindings.values()),
        "Only reviewed Actions checks are supported",
    )
    record.update(
        protection=digest([protection, rule]),
        native_workflow_ids=_native_ids(api, policy, bindings),
    )
    return base, policy
