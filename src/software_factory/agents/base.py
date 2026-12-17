from typing import Protocol

from ..models import Proposal, Request


class Agent(Protocol):
    version: str

    def propose(self, request: Request, timeout: int) -> Proposal: ...
