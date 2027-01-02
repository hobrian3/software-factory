"""Protected downstream merge policy and read-only GitHub diff checks."""

import hashlib
import re
import tomllib
from fnmatch import fnmatchcase
from functools import cache
from typing import Literal

from pydantic import Field, PositiveInt, field_validator

from .downstream_proof import ACCEPTANCE_JOB, Hold
from .models import Model
from .replay.bundle import safe_name
from .test_quality import test_path
from .workspace import CHECK_CONFIG


def _sha(value):
    return (
        isinstance(value, str)
        and re.fullmatch("[a-f0-9]{40}", value)
        and value != "0" * 40
    )


class Policy(Model):
    version: int = Field(ge=1, le=1)
    mode: Literal["report", "merge"]
    base: str
    factorylight_sha: str
    auto_paths: list[str] = Field(max_length=128)
    manual_paths: list[str] = Field(max_length=128)
    hold_labels: list[str] = Field(max_length=128)
    max_files: int = Field(ge=1, le=300)
    max_changed_lines: int = Field(ge=1, le=10000)
    workflow_id: int = Field(default=0, ge=0)
    check_name: str = ACCEPTANCE_JOB
    actions_app_id: PositiveInt = 15368
    reserved_prs: list[PositiveInt] = []
    ownership_confirmed: bool = False

    @field_validator("base")
    @classmethod
    def branch(cls, name):
        if (
            not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,254}", name)
            or ".." in name
            or name.endswith(".")
            or any(
                not part or part.startswith(".") or part.endswith(".lock")
                for part in name.split("/")
            )
        ):
            raise ValueError("Invalid base branch")
        return name

    @field_validator("factorylight_sha")
    @classmethod
    def pin(cls, value):
        if not _sha(value):
            raise ValueError("Invalid FactoryLight pin")
        return value

    @field_validator("manual_paths", "auto_paths")
    @classmethod
    def patterns(cls, values):
        for pattern in values:
            parts = pattern.split("/")
            if (
                not re.fullmatch(r"[a-zA-Z0-9_.*? /+@-]{1,512}", pattern)
                or len(parts) > 32
                or any(
                    not p
                    or p in (".", "..")
                    or p.strip() != p
                    or ("**" in p and p != "**")
                    for p in parts
                )
            ):
                raise ValueError("Expected a repository-relative glob")
        return values

    @field_validator("check_name")
    @classmethod
    def job(cls, value):
        if value != ACCEPTANCE_JOB:
            raise ValueError("Expected the pinned acceptance job name")
        return value

    @field_validator("hold_labels")
    @classmethod
    def labels(cls, values):
        for value in values:
            if (
                not value.strip()
                or value.strip() != value
                or not value.isprintable()
                or len(value) > 255
            ):
                raise ValueError("Invalid name")
        return values


def parse_policy(raw: bytes) -> Policy:
    return _parse(raw, Policy)


def _parse(raw, model):
    if not isinstance(raw, bytes) or len(raw) > 65536:
        raise ValueError("Invalid merge policy size")
    try:
        return model.model_validate(tomllib.loads(raw.decode()))
    except (ValueError, RecursionError):
        raise ValueError("Invalid merge policy") from None


def _matches(pattern, path):
    parts, names = pattern.split("/"), path.split("/")

    @cache
    def match(i, j):
        if i == len(parts):
            return j == len(names)
        if parts[i] == "**":
            return match(i + 1, j) or (j < len(names) and match(i, j + 1))
        return (
            j < len(names) and fnmatchcase(names[j], parts[i]) and match(i + 1, j + 1)
        )

    return match(0, 0)


# Inherited repository controls are a floor, not an allowlist override.
_CONTROL = re.compile(
    r"(?:^|[._ -])(?:ci|cd|actions?|workflows?|pipelines?|scripts?|hooks?|"
    r"circleci|buildkite|cloudbuild|buildspec|appveyor|bitbucket|travis|"
    r"owners?|codeowners|maintainers?|agents?|skills?|factorylight|factory|security|"
    r"controls?|polic(?:y|ies)|rulesets?|permissions?|approval[s]?|migrations?|"
    r"architecture|authori[sz]ation|merge|proof|evidence|integrity|reviews?|"
    r"sandbox(?:ing)?|isolation|install(?:er|ation)?|distribution|registry|"
    r"checks?|verification|acceptance|fixtures?|specs?|tests?|testing|e2e|"
    r"credentials?|secrets?|tokens?|passwords?|private|keys?|auth(?:n|z)?|oauth|env|"
    r"id_(?:rsa|dsa|ecdsa|ed25519)|kubeconfig|keystore|certificates?|"
    r"deps|dependencies|vendor|node_modules|lock|lockfile|build|dist|deploy(?:ment)?s?|release|"
    r"infra(?:structure)?|terraform|k8s|kubernetes|helm|charts?|ansible|docker|"
    r"compose|dockerfile|containerfile|jenkinsfile|makefile|gnumakefile|cmakelists|"
    r"cmake|bazel|bzl|workspace|serverless|vercel|netlify|cloudformation|"
    r"package|package-lock|npm-shrinkwrap|yarn|pnpm-lock|bun|deno|tsconfig|"
    r"pyproject|setup|requirements\w*|constraints\w*|pipfile|poetry|pip|uv|"
    r"cargo|gemfile|composer|pom|gradle|gradlew|mvnw|gemspec|csproj|sln|"
    r"go\.mod|go\.sum|go\.work|justfile|taskfile|procfile|vagrantfile|"
    r"pytest|tox|ruff|jest|vitest|cypress|playwright|eslint|prettier|"
    r"sh|bash|cmd|bat|ps1|tf|tfvars|pem|crt|cer|jks)(?:$|[._ -])"
)


def _review(reason, path=""):
    # Never reflect control characters, workflow commands or markup into reports.
    label = (
        re.sub(r"[^a-zA-Z0-9._/+-]", "_", path[:200]) if isinstance(path, str) else ""
    )
    raise Hold("human_review", f"{reason}: {label}" if label else reason, "scope")


def _ordinary(policy, path):
    if not isinstance(path, str) or not re.fullmatch(
        r"[a-zA-Z0-9_./+@ -]{1,512}", path
    ):
        _review("Unsafe path", path)
    try:
        safe_name(path)
    except ValueError:
        _review("Sensitive path", path)
    lower = path.lower()
    if test_path(lower) or any(
        part.startswith(".")
        or part.strip() != part
        or part.endswith(".")
        or part in CHECK_CONFIG
        or _CONTROL.search(part)
        or part.endswith(("test.java", "tests.cs", "test.cs", "test.kt"))
        for part in lower.split("/")
    ):
        _review("Protected path", path)
    if any(_matches(pattern, path) for pattern in policy.manual_paths):
        _review("Manual path", path)
    if not any(_matches(pattern, path) for pattern in policy.auto_paths):
        _review("Outside automatic paths", path)


def _text(patch, additions, deletions):
    """Require complete unified hunks, not just a patch field or a line total."""
    if not isinstance(patch, str) or "\0" in patch or "\ufffd" in patch:
        return False
    if not patch.startswith("@@ "):
        return False
    old = new = 0
    for line in patch.removesuffix("\n").split("\n"):
        if line.startswith("@@"):
            header = re.fullmatch(
                r"@@ -\d{1,10}(?:,(\d{1,10}))? \+\d{1,10}(?:,(\d{1,10}))? @@.*", line
            )
            if not header or old or new:
                return False
            old, new = map(int, header.groups("1"))
        elif line.startswith("+"):
            additions -= 1
            new -= 1
        elif line.startswith("-"):
            deletions -= 1
            old -= 1
        elif line.startswith(" "):
            old -= 1
            new -= 1
        elif line != r"\ No newline at end of file":
            return False
    return old == new == additions == deletions == 0


def _files(policy, files):
    if not isinstance(files, list) or not 0 < len(files) <= policy.max_files:
        _review("Empty or excessive change set")
    result = {}
    total = 0
    for item in files:
        if not isinstance(item, dict):
            _review("Missing file metadata")
        path = item.get("filename")
        if "previous_filename" in item:
            _review("Rename or copy", item["previous_filename"])
        _ordinary(policy, path)
        if (
            path in result
            or item.get("status") != "modified"
            or item.get("truncated", False) is not False
            or item.get("binary", False) is not False
            or not _sha(item.get("sha"))
        ):
            _review("Expected a unique modified file", path)
        added, deleted, count = (
            item.get(k) for k in ("additions", "deletions", "changes")
        )
        patch = item.get("patch")
        if (
            any(type(n) is not int or n < 0 for n in (added, deleted, count))
            or not count
            or count != added + deleted
            or not _text(patch, added, deleted)
        ):
            _review("Incomplete or non-text change", path)
        total += count
        if total > policy.max_changed_lines:
            _review("Changed line limit exceeded", path)
        result[path] = (item["sha"], added, deleted, patch)
    return result


def _tree(get, sha):
    commit = get(f"git/commits/{sha}")
    if (
        not isinstance(commit, dict)
        or commit.get("sha") != sha
        or not isinstance(commit.get("tree"), dict)
    ):
        _review("Unbound commit")
    root = commit["tree"].get("sha")
    if not _sha(root):
        _review("Missing tree identity")
    tree = get(f"git/trees/{root}?recursive=1")
    if (
        not isinstance(tree, dict)
        or tree.get("sha") != root
        or tree.get("truncated") is not False
        or not isinstance(tree.get("tree"), list)
    ):
        _review("Incomplete tree")
    entries = {}
    for entry in tree["tree"]:
        if not isinstance(entry, dict):
            _review("Invalid tree entry")
        path = entry.get("path")
        if (
            not isinstance(path, str)
            or not path
            or path in entries
            or not _sha(entry.get("sha"))
        ):
            _review("Invalid tree entry", path)
        entries[path] = (entry.get("type"), entry.get("mode"), entry["sha"])
    return entries


def check_controls(before, controls):
    # Contents can dereference symlinks. Bind every trusted byte to its own Git blob.
    for name, data in controls.items():
        oid = hashlib.sha1(
            f"blob {len(data)}\0".encode() + data, usedforsecurity=False
        ).hexdigest()
        if before.get(name) != ("blob", "100644", oid):
            raise Hold(
                "blocked",
                "Require regular protected policy and workflow blobs",
                "controls",
            )


def changes(policy, files, base, head, get, *, controls=None):
    expected = _files(policy, files)
    if not _sha(base) or not _sha(head) or base == head:
        _review("Invalid comparison revisions")
    comparison = get(f"compare/{base}...{head}")
    if (
        not isinstance(comparison, dict)
        or comparison.get("status") != "ahead"
        or comparison.get("truncated", False) is not False
        or not isinstance(comparison.get("commits"), list)
        or not comparison["commits"]
    ):
        _review("Missing comparison")
    for commit, sha in (
        (comparison.get("base_commit"), base),
        (comparison.get("merge_base_commit"), base),
        (comparison["commits"][-1], head),
    ):
        if not isinstance(commit, dict) or commit.get("sha") != sha:
            _review("Unbound comparison")
    actual = _files(policy, comparison.get("files"))
    for path in sorted(expected.keys() | actual.keys()):
        if actual.get(path) != expected.get(path):
            _review("Comparison differs from PR files", path)
    before, after = _tree(get, base), _tree(get, head)
    check_controls(before, controls or {})
    for path, (sha, *_) in expected.items():
        if (
            path not in before
            or before[path][:2] != ("blob", "100644")
            or before[path][2] == sha
            or after.get(path) != ("blob", "100644", sha)
        ):
            _review("Expected modified regular file with unchanged mode", path)
    for path in before.keys() | after.keys():
        if path in expected or before.get(path) == after.get(path):
            continue
        if (
            path not in before
            or path not in after
            or before[path][:2] != ("tree", "040000")
            or after[path][:2] != ("tree", "040000")
            or not any(p.startswith(path + "/") for p in expected)
        ):
            _review("Unreported tree change", path)
