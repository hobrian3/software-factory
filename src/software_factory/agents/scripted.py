from pathlib import Path

from ..models import Proposal, Request


class ScriptedAgent:
    version = "fixture-v1"

    def __init__(self, fixtures: Path):
        self.fixtures = fixtures

    def propose(self, request: Request, timeout: int) -> Proposal:
        return Proposal.model_validate_json(
            (self.fixtures / f"{request.attempt}.json").read_bytes()
        )
