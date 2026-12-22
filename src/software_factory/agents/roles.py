"""Issue capabilities. Registration grants no publication authority."""

from . import LIVE_AGENTS
from .codex import CodexSession
from .copilot import CopilotSession
from .pi import PiReviewer
from .reviewer import LIVE_REVIEWERS

PLANNERS = {"codex": CodexSession, "copilot": CopilotSession}
REVIEWERS = {**LIVE_REVIEWERS, "pi": PiReviewer}
ROLES = {"planner": PLANNERS, "implementer": LIVE_AGENTS, "reviewer": REVIEWERS}
