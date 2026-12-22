import shutil
import tomllib
from pathlib import Path

import pytest
from typer.testing import CliRunner

from software_factory.cli import app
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


@pytest.fixture(autouse=True)
def private_state(tmp_path, monkeypatch):
    # Direct CliRunner calls and installer receipts also need isolated defaults.
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("FACTORY_HOME", str(tmp_path / "state"))


@pytest.fixture
def factory():
    def invoke(*args, code=0):
        result = CliRunner().invoke(app, list(map(str, args)))
        assert result.exit_code == code, (result.output, result.exception)
        return result.output

    return invoke


@pytest.fixture
def self_image():
    project = tomllib.loads((EXAMPLE.parents[1] / "pyproject.toml").read_text())[
        "project"
    ]
    return "software-factory-self:" + project["version"]
