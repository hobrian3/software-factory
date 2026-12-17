import shutil
from pathlib import Path

import pytest

from software_factory.workspace import git

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/events"


@pytest.fixture
def repo(tmp_path):
    target = shutil.copytree(EXAMPLE / "repo", tmp_path / "target")
    git(target, "init")
    git(target, "add", ".")
    git(
        target,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        "baseline",
    )
    return target


@pytest.fixture
def example():
    return EXAMPLE
