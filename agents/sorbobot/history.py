"""Reading the conversation history (§9 of the improvements spec). Pure functions.

Within a turn, tool results are ``ToolMessage``s. Across turns, OpenWebUI replays the assistant messages with the
``<details type="tool_calls" …>`` blocks it displayed: the arguments and the result are HTML-escaped, and a long
result may be truncated, so the result is read as JSON when possible and with patterns otherwise.
"""

import html
import json
import re

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage

EXPERT_TOOL = "find_domain_experts"

# Results that are input errors: their topic was never searched.
INPUT_ERRORS = frozenset({"topic_too_short", "invalid_weighting"})

_DETAILS = re.compile(r'<details\s+type="tool_calls"(?P<attributes>[^>]*)>(?P<body>.*?)(?:</details>|$)', re.S)
_ATTRIBUTE = re.compile(r'(\w+)="([^"]*)"')
_SUMMARY = re.compile(r"<summary>.*?</summary>", re.S)
_TOPIC = re.compile(r'"topic"\s*:\s*"((?:[^"\\]|\\.)*)"')
_FACETS = re.compile(r'"facets"\s*:\s*(\[[^\]]*\])')
_HINT = re.compile(r'"hint"\s*:\s*"(\w+)"')
_ERROR = re.compile(r'"error"\s*:\s*"(\w+)"')
_LANGUAGE = re.compile(r'"language"\s*:\s*"([a-z]{2})"')


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(part if isinstance(part, str) else str(part.get("text", "")) for part in content)
    return ""


def _json_object(text: str) -> dict | None:
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _facets(value) -> list[str]:
    return [str(facet) for facet in value if str(facet).strip()] if isinstance(value, list) else []


def _search_of(result: dict) -> dict | None:
    if result.get("error") or result.get("hint") in INPUT_ERRORS:
        return None
    topic = result.get("topic")
    if not isinstance(topic, str) or not topic.strip():
        return None
    return {"topic": topic, "facets": _facets(result.get("facets"))}


def _search_of_text(text: str) -> dict | None:
    """A result that is not valid JSON (truncated by OpenWebUI): its fields read with patterns."""
    hint, error = _HINT.search(text), _ERROR.search(text)
    if error or (hint and hint.group(1) in INPUT_ERRORS):
        return None
    topic = _TOPIC.search(text)
    if topic is None:
        return None
    try:
        value = json.loads(f'"{topic.group(1)}"')
    except ValueError:
        return None
    facets = _FACETS.search(text)
    parsed = _json_object(f'{{"f": {facets.group(1)}}}') if facets else None
    return {"topic": value, "facets": _facets(parsed.get("f")) if parsed else []}


def _details_searches(content: str) -> list[dict | None]:
    """The ``find_domain_experts`` searches of the OpenWebUI blocks of one message, in order (None for a block that
    is not a usable search)."""
    searches = []
    for block in _DETAILS.finditer(content):
        attributes = dict(_ATTRIBUTE.findall(block.group("attributes")))
        if attributes.get("name") != EXPERT_TOOL:
            continue
        body = html.unescape(_SUMMARY.sub("", block.group("body"))).strip()
        result = _json_object(body)
        search = _search_of(result) if result is not None else _search_of_text(body)
        if search is None and result is None and not _HINT.search(body) and not _ERROR.search(body):
            # Nothing readable in the result: fall back on the arguments of the call.
            arguments = _json_object(html.unescape(attributes.get("arguments", "")))
            search = _search_of(arguments) if arguments else None
        searches.append(search)
    return searches


def previous_search(messages: list[BaseMessage]) -> dict | None:
    """``{"topic", "facets"}`` of the last ``find_domain_experts`` result of the conversation, input errors skipped;
    None when there is none."""
    last = None
    for message in messages:
        if isinstance(message, ToolMessage):
            if message.name != EXPERT_TOOL:
                continue
            text = _text(message.content)
            result = _json_object(text)
            search = _search_of(result) if result is not None else _search_of_text(text)
            if search is not None:
                last = search
        elif isinstance(message, AIMessage) or getattr(message, "type", "") in ("ai", "assistant"):
            for search in _details_searches(_text(message.content)):
                if search is not None:
                    last = search
    return last


def conversation_language(messages: list[BaseMessage]) -> str | None:
    """The last answer language a tool reported in the conversation, if any."""
    for message in reversed(messages):
        if isinstance(message, (ToolMessage, AIMessage)):
            text = html.unescape(_text(message.content))
            found = _LANGUAGE.findall(text)
            if found:
                return found[-1]
    return None
