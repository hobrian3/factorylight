"""Issue capabilities. Registration grants no publication authority."""

from . import LIVE_AGENTS, external_agent
from .codex import CodexSession
from .copilot import CopilotSession
from .pi import PiReviewer
from .reviewer import LIVE_REVIEWERS, external_reviewer


def external_session(model: str):
    from .external import ExternalSession

    return ExternalSession(model)


PLANNERS = {
    "codex": CodexSession,
    "copilot": CopilotSession,
    "external": external_session,
}
IMPLEMENTERS = {**LIVE_AGENTS, "external": external_agent}
REVIEWERS = {
    **LIVE_REVIEWERS,
    "pi": PiReviewer,
    "external": external_reviewer,
}
ROLES = {"planner": PLANNERS, "implementer": IMPLEMENTERS, "reviewer": REVIEWERS}
