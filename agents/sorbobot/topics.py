"""Steps shared by the expert search and the domain exploration: taxi topics -> documented topics -> judged topics.

Taxi is asked for the topics above a floor; each text (the theme and every facet) keeps the topics close to its own
best similarity, the lists are merged and capped by alternating between them, and the judge scores the result against
the full theme.
"""

import asyncio
import logging
from dataclasses import dataclass, field

from agents.sorbobot.config import SorbobotSettings
from agents.sorbobot.judges import TopicJudge
from agents.sorbobot.models import Concept, Domain, TopicMatch, tag, truncate
from agents.sorbobot.taxi import QueryTooShortError

logger = logging.getLogger(__name__)

# How many topics the judge may save when it rejects them all (§5.2 of the improvements spec).
RELAXED_TOPICS = 3


@dataclass
class Topic:
    uid: str
    concept: Concept
    path: str
    similarity: float | None = None  # question similarity given by taxi; None for a sibling before it is judged
    judge_score: float | None = None

    def as_domain(self, number: int) -> Domain:
        return Domain(
            tag=tag(number), uid=self.uid, name=self.concept.name, path=self.path or self.concept.name,
            nb_publications=self.concept.nb_docs, definition=truncate(self.concept.description),
        )


@dataclass
class TopicSelection:
    """What the first steps of a search found."""

    matched: int = 0  # topics kept from taxi, before the publication check
    documented: list[Topic] = field(default_factory=list)
    kept: list[Topic] = field(default_factory=list)
    judge_failed: bool = False
    relaxed: bool = False  # the judge rejected every topic: the best-scored ones were kept anyway
    hint: str | None = None

    @property
    def lowest_similarity(self) -> float | None:
        """The lowest taxi similarity of the selected topics: the similarity given to siblings and added domains."""
        values = [topic.similarity for topic in self.documented if topic.similarity is not None]
        return min(values) if values else None


def by_similarity(topic) -> tuple:
    """Decreasing similarity, then uid: the same order on every run."""
    return -(topic.similarity or 0.0), topic.uid


def relative_selection(matches: list[TopicMatch], floor: float, margin: float) -> list[TopicMatch]:
    """The matches at least ``max(floor, best - margin)``, by decreasing similarity then uid."""
    if not matches:
        return []
    best = max(match.similarity for match in matches)
    threshold = max(floor, best - margin)
    return sorted((m for m in matches if m.similarity >= threshold), key=lambda m: (-m.similarity, m.uid))


def merge_alternating(lists: list[list[TopicMatch]], cap: int) -> list[TopicMatch]:
    """Merge the per-text selections: best similarity per topic, at most ``cap`` topics taken in turn from each list
    (the theme first), sorted by decreasing similarity then uid."""
    best: dict[str, float] = {}
    for matches in lists:
        for match in matches:
            best[match.uid] = max(best.get(match.uid, 0.0), match.similarity)
    chosen: list[str] = []
    position = 0
    while len(chosen) < cap and any(position < len(matches) for matches in lists):
        for matches in lists:
            if position < len(matches) and matches[position].uid not in chosen and len(chosen) < cap:
                chosen.append(matches[position].uid)
        position += 1
    return sorted((TopicMatch(uid, best[uid]) for uid in chosen), key=lambda m: (-m.similarity, m.uid))


class TopicFinder:
    def __init__(self, taxi, toolbox, judge: TopicJudge | None, settings: SorbobotSettings):
        self._taxi = taxi
        self._toolbox = toolbox
        self._judge = judge
        self._settings = settings

    @property
    def taxi(self):
        return self._taxi

    async def describe(self, uids: list[str], similarities: dict[str, float] | None = None) -> list[Topic]:
        """Information and paths of the topics, read in parallel; topics without publications are discarded."""
        if not uids:
            return []
        threshold = self._settings.topic_link_threshold
        concepts, paths = await asyncio.gather(
            self._toolbox.get_concepts(uids, threshold), self._toolbox.get_concept_paths(uids)
        )
        topics = []
        for uid in uids:
            concept = concepts.get(uid)
            if concept is None or concept.nb_docs <= 0:
                continue
            topics.append(Topic(uid=uid, concept=concept, path=paths.get(uid, concept.name),
                                similarity=(similarities or {}).get(uid)))
        return topics

    async def judge(self, question: str, topics: list[Topic]) -> tuple[list[Topic], bool]:
        """(topics scored at least the threshold, judge failed). Without a judge, every topic is kept; when the judge
        fails or times out, every topic is kept as well."""
        if self._judge is None or not topics:
            return list(topics), False
        scores = await self._judge.score(question, [topic.path for topic in topics])
        if scores is None:
            logger.warning("Topic judge failed for %r: the %d topic(s) are kept unjudged", question, len(topics))
            return list(topics), True
        kept = []
        for number, topic in enumerate(topics, 1):
            topic.judge_score = scores.get(number)
            if topic.judge_score is not None and topic.judge_score >= self._settings.judge_threshold:
                kept.append(topic)
        return kept, False

    async def _matches(self, text: str, required: bool) -> list[TopicMatch]:
        """The relative selection of one text. A facet too short for taxi is ignored; the theme is not."""
        try:
            matches = await self._taxi.match_topics(text)
        except QueryTooShortError:
            if required:
                raise
            logger.info("Facet %r ignored: too short for taxi", text)
            return []
        return relative_selection(matches, self._settings.semantic_floor, self._settings.semantic_margin)

    async def select(self, question: str, facets: list[str] | tuple[str, ...] = ()) -> TopicSelection:
        settings = self._settings
        lists = await asyncio.gather(
            self._matches(question, required=True), *(self._matches(facet, required=False) for facet in facets)
        )
        matches = merge_alternating(list(lists), settings.max_search_topics)
        selection = TopicSelection(matched=len(matches))
        if not matches:
            logger.info("crisalid-taxi matched no topic above %.2f for %r", settings.semantic_floor, question)
            selection.hint = "no_topic"
            return selection
        selection.documented = await self.describe(
            [match.uid for match in matches], {match.uid: match.similarity for match in matches}
        )
        if not selection.documented:
            logger.warning("None of the %d topic(s) matched for %r has a publication", len(matches), question)
            selection.hint = "no_document"
            return selection
        selection.documented.sort(key=by_similarity)
        selection.kept, selection.judge_failed = await self.judge(question, selection.documented)
        if not selection.kept and not selection.judge_failed:
            selection.kept = self._relaxed(selection.documented)
            selection.relaxed = bool(selection.kept)
        return selection

    def _relaxed(self, judged: list[Topic]) -> list[Topic]:
        """The judge rejected every topic: at most the three best-scored above the fallback threshold."""
        threshold = self._settings.judge_fallback_threshold
        candidates = [topic for topic in judged if topic.judge_score is not None and topic.judge_score >= threshold]
        candidates.sort(key=lambda topic: (-(topic.judge_score or 0.0), *by_similarity(topic)))
        return sorted(candidates[:RELAXED_TOPICS], key=by_similarity)
