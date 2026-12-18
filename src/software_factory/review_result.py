from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from .models import Model

PRIORITY = {"critical": "P0", "high": "P1", "medium": "P2", "low": "P3"}

Detail = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=1500,
        pattern=r"^[^\x00-\x08\x0b-\x1f\x7f-\x9f]+$",
    ),
]


class Finding(Model):
    severity: Literal["critical", "high", "medium", "low"]
    category: Literal[
        "correctness",
        "requirements",
        "edge_case",
        "regression",
        "data_integrity",
        "concurrency",
        "resources",
        "security",
        "privacy",
        "architecture",
        "performance",
        "verification_bypass",
        "hardcoding",
        "maintainability",
    ]
    file: Detail
    line: int = Field(ge=1)
    description: Detail
    impact: Detail | None
    confidence: Literal["high", "medium", "low"] | None
    evidence: Detail
    recommendation: Detail
    suggested_test: Detail

    @model_validator(mode="before")
    @classmethod
    def legacy_fields(cls, value):
        if isinstance(value, dict):
            fields = {"impact": None, "confidence": None, **value}
            for severity, priority in PRIORITY.items():
                if fields.get("severity") == priority:
                    fields["severity"] = severity
            return fields
        return value


class ReviewResult(Model):
    schema_version: int = Field(ge=1, le=1)
    verdict: Literal["passed", "changes_requested", "insufficient_evidence"]
    summary: Detail
    findings: list[Finding] = Field(max_length=16)

    @property
    def blocking(self):
        return [f for f in self.findings if f.severity in ("critical", "high")]

    @model_validator(mode="after")
    def consistent(self):
        if self.verdict == "passed" and self.blocking:
            raise ValueError("A pass cannot contain blocking findings")
        if self.verdict == "changes_requested" and not self.findings:
            raise ValueError("Changes require findings")
        return self
