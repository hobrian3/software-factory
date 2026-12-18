import json
import math
import os
import subprocess
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile

from ..models import Proposal, Request
from .base import implementation_prompt


def codex_usage(events):
    totals = Counter()
    for line in events:
        try:
            event = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if not isinstance(event, dict) or event.get("type") != "turn.completed":
            continue
        usage = event.get("usage")
        if not isinstance(usage, dict):
            continue
        for key in (
            "input_tokens",
            "cached_input_tokens",
            "output_tokens",
            "reasoning_output_tokens",
            "cost_usd",
        ):
            value = usage.get(key)
            if (
                type(value) is int
                or (key == "cost_usd" and type(value) is float and math.isfinite(value))
            ) and value >= 0:
                totals[key] += value
    return dict(totals) or None


class CodexSession:
    usage = None

    def __init__(self, model=None):
        self.model = model

    def invoke(self, prompt, contract, timeout):
        self.usage = None
        with TemporaryDirectory() as tmp, TemporaryFile() as events:
            schema = Path(tmp) / "schema.json"

            schema.write_text(json.dumps(contract.model_json_schema()))
            output = Path(tmp) / "response.json"
            command = [
                "codex",
                "exec",
                "--ephemeral",
                *(["--model", self.model] if self.model else []),
                "-c",
                "project_doc_max_bytes=0",
                "--json",
                "--skip-git-repo-check",
                "--sandbox",
                "read-only",
                "--ignore-user-config",
                "--ignore-rules",
                "--disable",
                "shell_tool",
                "--disable",
                "unified_exec",
                "--disable",
                "hooks",
                "--disable",
                "multi_agent",
                "--output-schema",
                str(schema),
                "-o",
                str(output),
                "-",
            ]
            try:
                subprocess.run(
                    command,
                    cwd=tmp,
                    env={
                        k: os.environ[k]
                        for k in ("PATH", "HOME", "CODEX_HOME", "CODEX_API_KEY")
                        if k in os.environ
                    },
                    input=prompt.encode(),
                    stdout=events,
                    stderr=subprocess.DEVNULL,
                    check=True,
                    timeout=timeout,
                )
            finally:
                events.seek(0)
                self.usage = codex_usage(events)
            try:
                return output.read_bytes()
            except OSError as exc:
                raise RuntimeError(
                    "Codex completed without a readable response"
                ) from exc


class Codex(CodexSession):
    @property
    def version(self):
        return subprocess.check_output(
            ["codex", "--version"],
            env={"PATH": os.environ["PATH"]},
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            text=True,
            timeout=10,
        ).strip()

    def propose(self, request: Request, timeout: int) -> Proposal:
        return Proposal.model_validate_json(
            self.invoke(implementation_prompt(request), Proposal, timeout)
        )
