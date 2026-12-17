import json
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from software_factory import workspace
from software_factory.agents import Codex, ScriptedAgent
from software_factory.artifacts import Run
from software_factory.cli import app
from software_factory.execution import runner
from software_factory.models import Edit, Proposal, Request, Task, Verification


@pytest.mark.parametrize(
    "name", ["../secret", "/tmp/x", ".git/config", "a/../b", "a//b", "./b", ""]
)
def test_reject_paths(name, example):
    data = Task.load(example / "task.toml").model_dump()
    with pytest.raises(ValueError):
        Task(**(data | {"allowed_paths": [name]}))


def test_context_and_new_file(repo, example, tmp_path):
    task = Task.load(example / "task.toml")
    task.allowed_paths = ["sub/new.py"]
    (repo / "sub").mkdir()
    (repo / "sub/AGENTS.md").write_text("local")
    assert {"AGENTS.md", "sub/AGENTS.md", "README.md"} <= workspace.context(
        repo, task
    ).keys()
    patch = workspace.apply(
        repo,
        task,
        Proposal(summary="", files=[Edit(path="sub/new.py", content="x=1\n")]),
    )
    assert b"new file mode" in patch
    (repo / "link").symlink_to(tmp_path)
    task.allowed_paths = ["link/escape"]
    with pytest.raises(ValueError):
        workspace.apply(
            repo,
            task,
            Proposal(summary="", files=[Edit(path="link/escape", content="bad")]),
        )
    assert not (tmp_path / "escape").exists()


def test_atomic_rejection(repo, example):
    old = (repo / "processor.py").read_bytes()
    with pytest.raises(ValueError):
        workspace.apply(
            repo,
            Task.load(example / "task.toml"),
            Proposal(
                summary="",
                files=[
                    Edit(path="processor.py", content="bad"),
                    Edit(path="README.md", content="bad"),
                ],
            ),
        )
    assert old == (repo / "processor.py").read_bytes()


def test_codex_contract(example, monkeypatch):
    request = Request(
        task=Task.load(example / "task.toml"),
        sources={},
        attempt=2,
        feedback="failed check",
    )
    monkeypatch.setenv("UNRELATED_TOKEN", "secret")

    def fake(args, **kwargs):
        assert "--json" in args
        kwargs["stdout"].write(
            b'{"type":"turn.completed","usage":{"input_tokens":5,"cached_input_tokens":3,"output_tokens":2,"cost_usd":0.01,"private":"secret"}}\n'
        )
        assert kwargs["timeout"] == 17 and kwargs["check"]
        assert "UNRELATED_TOKEN" not in kwargs["env"]
        assert b"failed check" in kwargs["input"]
        assert "shell_tool" in args and "read-only" in args
        assert (
            json.loads(Path(args[args.index("--output-schema") + 1]).read_text())[
                "additionalProperties"
            ]
            is False
        )
        Path(args[args.index("-o") + 1]).write_bytes(
            (example / "fixtures/2.json").read_bytes()
        )

    monkeypatch.setattr(subprocess, "run", fake)
    adapter = Codex()
    assert adapter.propose(request, 17).files[0].path == "processor.py"
    assert adapter.usage == dict(
        input_tokens=5, cached_input_tokens=3, output_tokens=2, cost_usd=0.01
    )


def test_repair_context_and_repeat_stop(repo, example, tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "image_id", lambda image: "test")
    monkeypatch.setattr(
        runner.verification,
        "verify",
        lambda *args: {"status": "failed", "output": "diagnostic"},
    )
    requests = []

    class Repeat(ScriptedAgent):
        def propose(self, request, timeout):
            requests.append(request)
            return Proposal.model_validate_json((self.fixtures / "1.json").read_bytes())

    run = Run(tmp_path / "out")
    runner.deliver(
        run,
        repo,
        Task.load(example / "task.toml"),
        Verification.load(example / "verification.toml"),
        example / "task.toml",
        Repeat(example / "fixtures"),
        5,
    )
    assert len(requests) == 2 and requests[1].feedback == "diagnostic"
    assert "seen" in requests[1].sources["processor.py"]
    assert run.report["attempts"][-1]["status"] == "repeated"


def test_fail_closed(repo, example, tmp_path, monkeypatch):
    def missing(image):
        raise FileNotFoundError("docker")

    monkeypatch.setattr(runner, "image_id", missing)
    args = [
        "run",
        "--demo",
        "--repo",
        str(repo),
        "--task",
        str(example / "task.toml"),
        "--verification",
        str(example / "verification.toml"),
        "--out",
    ]
    cli = CliRunner()
    assert cli.invoke(app, [*args, str(repo / "runs")]).exit_code == 2
    assert not (repo / "runs").exists()
    result = cli.invoke(app, [*args, str(tmp_path / "out")])
    assert result.exit_code == 3
    assert (
        json.loads(next(tmp_path.glob("out/*/report.json")).read_text())["status"]
        == "blocked"
    )


@pytest.mark.parametrize("command", [[], ["-i"], [""], ["ls\0"]])
def test_invalid_checks(command):
    from software_factory.models import Check

    with pytest.raises(ValueError):
        Check(name="bad", command=command)


def test_check_inputs_are_protected(repo, example):
    task = Task.load(example / "task.toml")
    with pytest.raises(ValueError):
        Task.model_validate(
            task.model_dump() | {"allowed_paths": [".factory/config.toml"]}
        )
    task.allowed_paths = ["pytest.ini", "test_api.py"]
    (repo / "test_api.py").write_text("def test_api(): pass")
    workspace.git(repo, "add", "test_api.py")
    workspace.git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        "test",
    )
    for name in task.allowed_paths:
        proposal = Proposal(summary="", files=[Edit(path=name, content="")])
        with pytest.raises(ValueError, match="Protected"):
            workspace.apply(repo, task, proposal, protect_checks=True)
