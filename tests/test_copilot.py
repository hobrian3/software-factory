import json
import os
import subprocess
from pathlib import Path

import pytest

from software_factory.agents import CopilotAgent
from software_factory.agents.copilot import usage
from software_factory.models import Request, Task
from software_factory.workspace import git


def events(content):
    return (
        json.dumps(
            {
                "type": "assistant.message",
                "data": {"content": content, "toolRequests": []},
            }
        )
        + "\n"
        + json.dumps({"type": "result", "exitCode": 0})
        + "\n"
    ).encode()


@pytest.fixture
def request_data(example):
    return Request(
        task=Task.load(example / "task.toml"),
        sources={"processor.py": "PRIVATE_SOURCE"},
        attempt=2,
        feedback="fix validation",
    )


def test_copilot_contract(request_data, example, monkeypatch):
    monkeypatch.setenv("COPILOT_GITHUB_TOKEN", "github-sentinel")
    for name in (
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "CODEX_API_KEY",
        "COPILOT_ALLOW_ALL",
        "COPILOT_PROVIDER_API_KEY_COMMAND",
    ):
        monkeypatch.setenv(name, "never-forward")
    directories = []

    def mock(args, **kw):
        root = Path(kw["cwd"])
        directories.append(root)
        assert not list(root.iterdir())
        assert kw["timeout"] == 17 and kw["check"]
        assert kw["env"]["HOME"] == str(root)
        assert kw["env"]["COPILOT_GITHUB_TOKEN"] == "github-sentinel"
        assert "never-forward" not in kw["env"].values()
        assert kw["stderr"] == subprocess.DEVNULL
        assert {
            "--silent",
            "--output-format=json",
            "--stream=off",
            "--no-custom-instructions",
            "--sync-session=off",
            "--available-tools=factory_no_tools",
            "--disable-builtin-mcps",
            "--deny-tool=shell,read,write,url",
            "--no-ask-user",
            "--model=test-model",
        } <= set(args)
        assert not any(arg.startswith("--allow") for arg in args)
        for marker in ("PRIVATE_SOURCE", "fix validation"):
            assert marker.encode() in kw["input"] and marker not in str(args)
        assert "github-sentinel" not in str(args) + str(kw["input"])
        assert b'"additionalProperties":false' in kw["input"]
        (root / "usage.json").write_text(
            json.dumps(
                {
                    "totalPremiumRequestCost": 3,
                    "modelMetrics": {
                        "test": {
                            "usage": {
                                "inputTokens": 10,
                                "outputTokens": 4,
                                "cacheReadTokens": 2,
                                "private": "ignore",
                            }
                        }
                    },
                }
            )
        )
        kw["stdout"].write(events((example / "fixtures/2.json").read_text()))

    monkeypatch.setattr(subprocess, "run", mock)
    agent = CopilotAgent("test-model")
    assert agent.propose(request_data, 17).files[0].path == "processor.py"
    assert agent.usage == {
        "input_tokens": 10,
        "output_tokens": 4,
        "cached_input_tokens": 2,
    }
    assert not directories[0].exists()


@pytest.mark.parametrize(
    "response,error",
    [
        (b"not JSON", ValueError),
        (b'{"type":"assistant.message","data":{"content":"{}"}}', ValueError),
        (b'{"type":"assistant.message","data":{"toolRequests":[{}]}}', ValueError),
        (b'{"type":"tool.execution_start"}', RuntimeError),
        (b'{"type":"result","exitCode":1}', RuntimeError),
        (events("{}") + events("{}"), ValueError),
        (events('{"files":[],"summary":"token-sentinel"}'), RuntimeError),
        (events("x" * 1048577), ValueError),
        (None, subprocess.TimeoutExpired),
    ],
)
def test_bad_response(request_data, monkeypatch, response, error):
    monkeypatch.setenv("COPILOT_GITHUB_TOKEN", "token-sentinel")
    roots = []

    def mock(args, **kw):
        roots.append(Path(kw["cwd"]))
        if response is None:
            raise subprocess.TimeoutExpired(args, kw["timeout"])
        kw["stdout"].write(response)

    monkeypatch.setattr(subprocess, "run", mock)
    with pytest.raises(error):
        CopilotAgent().propose(request_data, 5)
    assert not roots[0].exists()


def test_reject_ambient_credentials(request_data, monkeypatch, tmp_path):
    monkeypatch.delenv("COPILOT_GITHUB_TOKEN", raising=False)
    monkeypatch.setenv("GH_TOKEN", "do-not-use")
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_k: pytest.fail())
    with pytest.raises(RuntimeError, match="COPILOT_GITHUB_TOKEN"):
        CopilotAgent().propose(request_data, 3)
    path = tmp_path / "usage.json"
    path.write_text(
        '{"modelMetrics":{"m":{"usage":{"inputTokens":true,"outputTokens":-1}}}}'
    )
    assert usage(path) is None


def test_provider_validation(factory, repo, example, monkeypatch):
    args = ["run", "--repo", repo, "--task", example / "task.toml", "--queue-only"]
    monkeypatch.setenv("FACTORY_AGENT", "copilot")
    assert "Select --review" in factory(*args, "--review-agent", "codex", code=2)
    assert "Choose --review-agent" in factory(
        *args, "--review", "enforced", "--review-agent", "missing", code=2
    )
    assert "Scripted review requires" in factory(
        *args,
        "--demo",
        "--review",
        "enforced",
        "--review-agent",
        "copilot",
        "--review-fixtures",
        example,
        code=2,
    )
    assert "--review-agent requires --live" in factory(
        "eval", "review", "--review-agent", "copilot", code=2
    )
    key = factory(*args, "--review", "advisory", "--review-agent", "codex").split()[1]
    r = json.loads(factory("inspect", key))
    assert (r["agent"], r["review_agent"]) == ("copilot", "codex")


@pytest.mark.docker
def test_cross_provider_recovery_and_replay(
    factory, repo, example, tmp_path, monkeypatch
):
    """Real subprocess boundaries with fixture executables, never live accounts."""
    binary = tmp_path / "bin"
    binary.mkdir()
    monkeypatch.setenv("PATH", str(binary) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("CODEX_API_KEY", "codex-private")
    monkeypatch.delenv("COPILOT_GITHUB_TOKEN", raising=False)
    proposal1 = (example / "fixtures/1.json").read_text()
    proposal2 = (example / "fixtures/2.json").read_text()
    verdict = json.dumps(
        dict(schema_version=1, verdict="passed", summary="Checked", findings=[])
    )
    copilot = binary / "copilot"
    codex = binary / "codex"
    copilot.write_text(f"""#!/usr/bin/env python3
import os,sys
assert 'CODEX_API_KEY' not in os.environ
if "--version" in sys.argv:
    assert "COPILOT_GITHUB_TOKEN" not in os.environ
    print("GitHub Copilot CLI 1.0.128.\\nextra output")
    sys.exit()
assert os.environ["COPILOT_GITHUB_TOKEN"]=="copilot-private"
body=sys.stdin.read()
if "Independently review" in body:
    sys.stdout.buffer.write({events(verdict)!r})
else:
    sys.stdout.buffer.write({events(proposal1)!r} if '"attempt":1' in body else {events(proposal2)!r})
""")
    codex.write_text(f"""#!/usr/bin/env python3
import os,sys,pathlib
assert "COPILOT_GITHUB_TOKEN" not in os.environ
assert os.environ["CODEX_API_KEY"]=="codex-private"
assert "Independently review" in sys.stdin.read()
pathlib.Path(sys.argv[sys.argv.index("-o")+1]).write_text({verdict!r})
""")
    for path in (copilot, codex):
        path.chmod(0o700)
    (repo / "processor.py").write_text("dirty")
    head = git(repo, "rev-parse", "HEAD")
    output = factory(
        "run",
        "--repo",
        repo,
        "--task",
        example / "task.toml",
        "--agent",
        "copilot",
        "--review",
        "advisory",
        "--review-agent",
        "codex",
        "--max-retries",
        1,
        code=3,
    )
    key = output.split()[1]
    assert "COPILOT_GITHUB_TOKEN" in output
    monkeypatch.setenv("COPILOT_GITHUB_TOKEN", "copilot-private")
    factory("resume", key)
    report = json.loads(factory("inspect", key))
    assert (
        report["status"] == "passed"
        and report["agent_version"] == "GitHub Copilot CLI 1.0.128"
    )
    assert [a["status"] for a in report["attempts"]] == ["failed", "passed"]
    (first,) = report["reviews"]
    assert first["provider"] == "codex" and first["verdict"] == "passed"
    second = json.loads(factory("review", key, "--review-agent", "copilot", "--json"))
    assert (
        second["provider"] == "copilot"
        and second["patch_sha256"] == first["patch_sha256"]
    )
    assert json.loads(factory("metrics"))["by_agent"]["copilot"]["success_rate"] == 1
    for path in (copilot, codex):
        path.write_text("#!/bin/sh\nexit 1\n")
    assert json.loads(factory("replay", key))["matches"]
    bundle = tmp_path / "run.tar"
    factory("bundle", "create", key, "--portable", "--output", bundle)
    assert json.loads(factory("replay", "--bundle", bundle))["matches"]
    assert (
        git(repo, "rev-parse", "HEAD") == head
        and (repo / "processor.py").read_text() == "dirty"
    )
    for path in [bundle, *(tmp_path / "state").rglob("*")]:
        if path.is_file():
            assert b"copilot-private" not in path.read_bytes()
            assert b"codex-private" not in path.read_bytes()


def test_issue_prerequisites_are_role_specific(monkeypatch):
    from types import SimpleNamespace

    from software_factory import issue_delivery as intake

    monkeypatch.setattr(
        intake, "shutil", SimpleNamespace(which=lambda name: name == "codex")
    )
    monkeypatch.delenv("COPILOT_GITHUB_TOKEN", raising=False)
    intake.prerequisites(intake.Roles())
    roles = intake.Roles(reviewer=intake.Binding(agent="copilot"))
    with pytest.raises(intake.Hold, match="Install copilot for reviewer"):
        intake.prerequisites(roles)
    monkeypatch.setattr(intake, "shutil", SimpleNamespace(which=lambda name: True))
    with pytest.raises(intake.Hold, match="COPILOT_GITHUB_TOKEN"):
        intake.prerequisites(roles)
