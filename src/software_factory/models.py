import tomllib
from pathlib import Path
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

Text = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16000)
]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    @classmethod
    def load(cls, path: Path):
        return cls.model_validate(tomllib.loads(path.read_text()))


class Task(Model):
    kind: Literal["functional", "documentation"] = "functional"
    id: Text
    title: Text
    description: Text
    allowed_paths: list[Text] = Field(min_length=1, max_length=64)
    acceptance_criteria: list[Text] = Field(min_length=1, max_length=64)
    context: list[Text] = Field(default_factory=list, max_length=64)

    @field_validator("allowed_paths")
    @classmethod
    def protect_config(cls, paths):
        if any(".factory" in Path(p).parts for p in paths):
            raise ValueError("Factory configuration cannot be edited by candidates")
        return paths

    @field_validator("allowed_paths", "context")
    @classmethod
    def relative(cls, paths):
        for name in paths:
            p = Path(name)
            if (
                p.is_absolute()
                or any(part in ("", ".", "..", ".git") for part in name.split("/"))
                or "\\" in name
                or "\0" in name
            ):
                raise ValueError(f"Unsafe path {name!r}")
        return paths


class Command(Model):
    command: list[Text] = Field(min_length=1, max_length=128)
    timeout_seconds: int = Field(default=60, ge=1, le=300)

    @field_validator("command")
    @classmethod
    def valid_command(cls, command):
        if command[0].startswith("-") or any("\0" in part for part in command):
            raise ValueError("Expected an executable and arguments")
        return command


class Check(Command):
    name: Text = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


class Verification(Command):
    image: Text = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._/@:-]*$")
    tests: Text
    checks: list[Check] = Field(default_factory=list, max_length=16)

    @model_validator(mode="after")
    def unique_checks(self):
        if len({c.name for c in self.checks}) != len(self.checks):
            raise ValueError("Duplicate check name")
        return self


class Edit(Model):
    path: str
    content: str


class Proposal(Model):
    summary: str
    files: list[Edit]


class Request(Model):
    task: Task
    sources: dict[str, str]
    attempt: int
    feedback: str
