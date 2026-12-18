"""Answer guard (§11.1 of the improvements spec): an answer written before any tool call of the turn must not look like
a tool result. Pure functions."""

import re

from langchain_core.messages import BaseMessage, HumanMessage, ToolMessage

REMINDER = (
    "Reminder: no tool has been called in this turn. Never write numbered references such as [1], expert scores or "
    "tool blocks yourself, and never state facts about researchers, publications or domains: call the right tool "
    "first, or answer without any of these."
)

_REFERENCE = re.compile(r"\[\d{1,3}\]")
_SCORE = re.compile(r"\bscore\b\s*(?:de\s*|of\s*|:\s*|=\s*)?\d{1,3}\b|\b\d{1,3}\s*/\s*100\b", re.IGNORECASE)
_TOOL_BLOCK = re.compile(r'<details\s+type=(?:"|&quot;)tool_calls|&lt;details\s+type=', re.IGNORECASE)


def unverified(text: str) -> bool:
    """True when the answer contains ``[n]`` references, expert scores or a tool block."""
    return bool(_REFERENCE.search(text) or _SCORE.search(text) or _TOOL_BLOCK.search(text))


def tool_called_in_turn(messages: list[BaseMessage]) -> bool:
    """A tool result follows the last user message."""
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            return False
        if isinstance(message, ToolMessage):
            return True
    return False
