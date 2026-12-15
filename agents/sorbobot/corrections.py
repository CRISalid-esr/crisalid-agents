"""Domain names given by the LLM (§7 of the improvements spec): normalisation, resolution against the graph and, for
an unknown name, suggestions from taxi that the user must choose from."""

import asyncio
import logging
import re
from dataclasses import dataclass, field

from agents.sorbobot.config import SorbobotSettings
from agents.sorbobot.models import label_of
from agents.sorbobot.taxi import QueryTooShortError, TaxiUnavailableError
from agents.sorbobot.topics import TopicFinder

logger = logging.getLogger(__name__)

NAME_PREFIX = "Research domain: "

_TAG = re.compile(r"^#\d+\s*")
_PUBLICATIONS = re.compile(r"\s*->\s*\d+\s*\w*\s*$")
_KIND_SUFFIX = re.compile(r"\s*\[(Domain|Field|SubField|Topic)\]\s*$", re.IGNORECASE)
_LAST_PARENTHESES = re.compile(r"\s*\([^()]*\)\s*$")


def normalise_name(raw) -> str:
    """The domain name in a displayed form: last segment of a ``… > X`` path, ``[Topic]`` suffix removed, extra
    whitespace removed. A leading ``#n`` tag and a trailing ``-> n publications`` are dropped as well."""
    text = " ".join(str(raw or "").split())
    text = _PUBLICATIONS.sub("", _TAG.sub("", text))
    if " > " in text:
        text = text.rsplit(" > ", 1)[1]
    return _KIND_SUFFIX.sub("", text).strip()


def without_last_parentheses(name: str) -> str:
    """``Name (SubField)`` -> ``Name``; the name unchanged without a final parenthesised block."""
    return _LAST_PARENTHESES.sub("", name).strip()


@dataclass(frozen=True)
class ResolvedName:
    asked: str
    uid: str
    name: str


@dataclass
class NameResolution:
    resolved: list[ResolvedName] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)
    candidates: list[dict] = field(default_factory=list)


class DomainResolver:
    def __init__(self, finder: TopicFinder, toolbox, settings: SorbobotSettings):
        self._finder = finder
        self._toolbox = toolbox
        self._settings = settings

    async def exact(self, name: str) -> tuple[str, str] | None:
        """(uid, name) of the concept with that label, preferring a Topic; retried without the last parenthesised
        block (the ``Name (SubField)`` label)."""
        tries = [name]
        shorter = without_last_parentheses(name)
        if shorter and shorter != name:
            tries.append(shorter)
        for text in tries:
            rows = await self._toolbox.search_concepts_by_name(text)
            topics = [row for row in rows if row.get("type") == "Topic"] or rows
            if topics:
                return topics[0]["uid"], topics[0].get("name") or text
        return None

    async def resolve(self, names, suggest: bool) -> NameResolution:
        """Resolve each name exactly; an unknown name gets taxi suggestions when ``suggest`` (never chosen here), and
        goes to ``unresolved`` otherwise or when there is none."""
        resolution = NameResolution()
        wanted = []
        for raw in names or []:
            name = normalise_name(raw)
            if name and name not in wanted:
                wanted.append(name)
            elif not name and str(raw or "").strip():
                resolution.unresolved.append(str(raw).strip())  # a bare "#n" tag: the LLM should have named it
        found = await asyncio.gather(*(self.exact(name) for name in wanted))
        unknown = []
        for name, match in zip(wanted, found):
            if match is None:
                unknown.append(name)
            elif match[0] not in {r.uid for r in resolution.resolved}:
                resolution.resolved.append(ResolvedName(asked=name, uid=match[0], name=match[1]))
        if not unknown:
            return resolution
        if not suggest:
            resolution.unresolved.extend(unknown)
            return resolution
        suggestions = await asyncio.gather(*(self.candidates(name) for name in unknown))
        for name, options in zip(unknown, suggestions):
            if options:
                resolution.candidates.append({"asked": name, "options": options})
            else:
                resolution.unresolved.append(name)
        return resolution

    async def candidates(self, name: str) -> list[dict]:
        """At most ``SORBOBOT_NAME_CANDIDATES`` topics close to the name, with publications, most similar first.
        Neither added nor described: the user chooses among them."""
        settings = self._settings
        text = name if len(name) >= settings.taxi_min_query_chars else NAME_PREFIX + name
        try:
            matches = await self._finder.taxi.match_topics(text, settings.name_match_threshold)
        except (QueryTooShortError, TaxiUnavailableError) as exc:
            logger.warning("No suggestion for the domain name %r: %r", name, exc)
            return []
        matches = sorted((m for m in matches if m.similarity >= settings.name_match_threshold),
                         key=lambda m: (-m.similarity, m.uid))
        topics = await self._finder.describe([m.uid for m in matches], {m.uid: m.similarity for m in matches})
        topics.sort(key=lambda t: (-(t.similarity or 0.0), t.uid))
        return [
            {"name": topic.concept.name, "label": label_of(topic.concept.name, topic.path),
             "similarity": round(topic.similarity or 0.0, 2), "nb_publications": topic.concept.nb_docs}
            for topic in topics[: settings.name_candidates]
        ]
