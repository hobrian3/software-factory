"""Pinned decision records and static Python dependency boundaries."""

import ast
import hashlib
import re

from pydantic import Field, model_validator

from ..models import Model, Text

SECTIONS = (
    "Problem and justification",
    "Current architecture",
    "Proposed architecture",
    "Alternatives",
    "Dependencies",
    "Invariants",
    "Verification",
    "Compatibility and rollback",
    "Limitations",
)


class Boundary(Model):
    source: Text
    decision: Text
    sha256: str = Field(pattern="^[0-9a-f]{64}$")
    forbidden: list[Text] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def paths(self):
        for name, suffix in ((self.source, ".py"), (self.decision, ".md")):
            if (
                not name.endswith(suffix)
                or not re.fullmatch(r"[\w.-]+(?:/[\w.-]+)*", name)
                or set(name.split("/")) & {".", "..", ".git"}
            ):
                raise ValueError("Use exact repository paths")
        return self


def check(files, boundaries, finding, gaps):
    for rule in boundaries:
        text = files.get(rule.decision) or ""
        digest = hashlib.sha256(text.encode()).hexdigest()
        sections = {
            part.partition("\n")[0]
            for part in re.split(r"^## ", text, flags=re.M)[1:]
            if part.partition("\n")[2].strip()
        }
        if digest != rule.sha256 or set(SECTIONS) - sections:
            finding("ARCH_DESIGN", rule.decision, 1, rule.source, after=digest)
        if not files.get(rule.source):
            gaps.add("missing_architecture_source")
            continue
        try:
            tree = ast.parse(files[rule.source])
        except SyntaxError:
            gaps.add("python_parse")
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Import, ast.ImportFrom)):
                continue
            for alias in node.names:
                module = alias.name
                if isinstance(node, ast.ImportFrom):
                    module = (
                        "." * node.level
                        + (node.module + "." if node.module else "")
                        + alias.name
                    )
                for forbidden in rule.forbidden:
                    if module == forbidden or module.startswith(forbidden + "."):
                        finding(
                            "ARCH_IMPORT",
                            rule.source,
                            node.lineno,
                            module,
                            decision=rule.decision,
                        )


def scope(paths, patch=None):
    dependencies = patch is not None and bool(
        re.search(rb"^[+-]\s*(?:import |from |require\(|export )", patch, re.M)
    )

    return dict(
        version=1,
        assessment="inferred",
        impact="dependency_review"
        if dependencies
        else "documentation"
        if paths and all(p.endswith(".md") for p in paths)
        else "inspect_diff",
        conformance="unverified",
    )
