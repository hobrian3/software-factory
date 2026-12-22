"""The only generated operation is repairing one verified Markdown move."""

import re
import tomllib
from pathlib import Path
from typing import Literal

from ..models import Model, Text
from ..workspace import git, revision
from .operations import Plan, require


class Move(Model):
    repository: Text
    operation: Literal["repair_link"]
    branch: Text
    path: Text
    limit: Literal[1]
    draft_host: Text | None = None
    draft_target: Text | None = None
    draft_repository_id: int | None = None


def plan_for(repo, raw, owner, finding):
    config = Move.model_validate(tomllib.loads(raw))
    head = revision(repo)
    require(
        finding
        and finding["rule"] == "DOC_LINK"
        and config.repository == owner
        and config.path == finding["path"]
        and finding["revision"] == head,
        "Select a current link finding and approved guide",
    )
    old = finding["symbol"]
    require(
        re.fullmatch(r"[\w-]+(?:/[\w-]+)*\.md", old, re.ASCII),
        "Only simple relative Markdown links",
    )
    folder = Path(config.path).parent
    source = str(folder / old)
    parents = git(repo, "rev-list", "--parents", "-1", head).split()
    require(len(parents) == 2, "Expected one parent with the original target")

    def entries(commit):
        data = git(repo, "ls-tree", "-rz", commit).split(b"\0")[:-1]
        require(len(data) <= 10000, "Check rename manually")
        return {
            path.decode(): info
            for info, path in (line.split(b"\t", 1) for line in data)
        }

    before = entries(parents[1].decode())
    after = entries(head)
    blob = before.get(source, b"")
    targets = [p for p, v in after.items() if v == blob]
    require(
        blob.startswith(b"100644 blob ")
        and source not in after
        and list(before.values()).count(blob) == 1
        and len(targets) == 1
        and targets[0] not in before
        and targets[0].endswith(".md")
        and Path(targets[0]).is_relative_to(folder),
        "Cannot prove one exact tracked move",
    )
    target = str(Path(targets[0]).relative_to(folder))
    return Plan(
        branch=config.branch,
        path=config.path,
        operation="guide",
        reason="Moved Markdown target",
        preserve="Preserve link text and supported behavior",
        risk="Confirm navigation and intended destination",
        links={old: target},
    )
