"""GitHub Copilot CLI in non-interactive, proposal-only mode."""

import json
import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile

from ..models import Proposal, Request
from .base import ProviderUnavailable, implementation_prompt


def usage(path):
    try:
        metrics = json.loads(path.read_bytes())["modelMetrics"]
        entries = [model["usage"] for model in metrics.values()]
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None
    totals = {}
    for name, field in (
        ("input_tokens", "inputTokens"),
        ("output_tokens", "outputTokens"),
        ("cached_input_tokens", "cacheReadTokens"),
    ):
        if entries and all(
            isinstance(item, dict) and type(item.get(field)) is int and item[field] >= 0
            for item in entries
        ):
            totals[name] = sum(item[field] for item in entries)
    return totals or None


def environment(tmp):
    return dict(
        PATH=os.environ["PATH"],
        HOME=tmp,
        COPILOT_HOME=str(Path(tmp) / ".copilot"),
        COPILOT_AUTO_UPDATE="false",
        COPILOT_DISABLE_LOGIN_SHELL_ENV="true",
    )


def response(output, token):
    # The CLI's text renderer reflows code and interprets underscores as Markdown.
    output.seek(0)
    content = None
    complete = False
    for line in output:
        event = json.loads(line)
        if complete or not isinstance(event, dict):
            raise ValueError("Invalid Copilot event stream")
        kind = event.get("type")
        if kind in ("session.error", "tool.execution_start"):
            raise RuntimeError("Copilot session failed or attempted tool execution")
        if kind == "assistant.message":
            data = event.get("data")
            if (
                not isinstance(data, dict)
                or content is not None
                or data.get("toolRequests")
            ):
                raise ValueError("Expected one tool-free Copilot response")
            content = data.get("content")
            if not isinstance(content, str) or len(content.encode()) > 1_048_576:
                raise ValueError("Invalid Copilot response")
        if kind == "result":
            if event.get("exitCode") != 0:
                raise RuntimeError("Copilot session failed")
            complete = True
    if not complete or not content:
        raise ValueError("Incomplete Copilot response")
    if token in content or token in json.dumps(json.loads(content), ensure_ascii=False):
        raise RuntimeError("Copilot returned sensitive output")
    return content.encode()


class CopilotSession:
    usage = None

    def __init__(self, model=None):
        self.model = model

    def invoke(self, prompt, contract, timeout):
        self.usage = None
        token = os.getenv("COPILOT_GITHUB_TOKEN")
        if not token:
            raise ProviderUnavailable(
                "Copilot requires COPILOT_GITHUB_TOKEN in the worker environment"
            )
        with TemporaryDirectory() as tmp, TemporaryFile() as output:
            stats = Path(tmp) / "usage.json"
            command = [
                "copilot",
                "--silent",
                "--output-format=json",
                "--stream=off",
                "--no-ask-user",
                "--no-auto-update",
                "--sync-session=off",
                "--no-custom-instructions",
                "--disable-builtin-mcps",
                "--disable-client-telemetry",
                "--log-level=none",
                "--disallow-temp-dir",
                # An empty allowlist enables default tools in CLI 1.0.128.
                "--available-tools=factory_no_tools",
                "--deny-tool=shell,read,write,url",
                "--secret-env-vars=COPILOT_GITHUB_TOKEN",
                "--usage-output-file=usage.json",
            ]
            if self.model:
                command.append("--model=" + self.model)
            schema = json.dumps(contract.model_json_schema(), separators=(",", ":"))
            message = (
                "Return only a JSON object without Markdown satisfying this schema:\n"
                + schema
                + "\n"
                + prompt
            )
            try:
                subprocess.run(
                    command,
                    cwd=tmp,
                    env={**environment(tmp), "COPILOT_GITHUB_TOKEN": token},
                    input=message.encode(),
                    stdout=output,
                    stderr=subprocess.DEVNULL,
                    timeout=timeout,
                    check=True,
                )
            finally:
                self.usage = usage(stats)
            return response(output, token)


class CopilotAgent(CopilotSession):
    @property
    def version(self):
        with TemporaryDirectory() as tmp:
            raw = subprocess.check_output(
                ["copilot", "--version"],
                cwd=tmp,
                env=environment(tmp),
                stdin=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
            )
        match = re.match(rb"GitHub Copilot CLI [0-9]+\.[0-9]+\.[0-9]+", raw)
        if not match:
            raise RuntimeError("Unrecognized GitHub Copilot CLI version")
        return match[0].decode()

    def propose(self, request: Request, timeout: int) -> Proposal:
        return Proposal.model_validate_json(
            self.invoke(implementation_prompt(request), Proposal, timeout)
        )
