"""Expert search: the internal researchers working on a research theme.

Every call runs the whole search again, without any state: topic selection (theme and facets), removal of the
excluded domains, addition of the included ones, evidence, siblings when too few researchers, semantic search in
parallel, weighting and ranking.
"""

import asyncio
import dataclasses
import logging
import time
from datetime import date

from agents.sorbobot.config import AUTHORSHIP_ROLES, RECENT_PUBLICATIONS, SorbobotSettings
from agents.sorbobot.corrections import DomainResolver, NameResolution, normalise_name
from agents.sorbobot.models import Domain, EvidenceRow, tag, tag_key, year_of
from agents.sorbobot.ranking import rank_experts
from agents.sorbobot.semantic import PSEUDO_DOMAIN_NAME, PSEUDO_DOMAIN_UID, SemanticSearch, is_pseudo_domain
from agents.sorbobot.topics import Topic, TopicFinder, TopicSelection, by_similarity
from agents.sorbobot.weighting import Weighting

logger = logging.getLogger(__name__)


class ExpertSearch:
    def __init__(self, finder: TopicFinder, toolbox, settings: SorbobotSettings,
                 semantic: SemanticSearch | None = None):
        self._finder = finder
        self._toolbox = toolbox
        self._settings = settings
        self._semantic = semantic
        self._resolver = DomainResolver(finder, toolbox, settings)

    async def run(self, topic_text: str, facets=(), exclude_domains=(), include_domains=(),
                  weighting: Weighting | None = None) -> dict:
        started = time.monotonic()
        settings = self._settings
        facets = list(facets or [])
        weighting = weighting or Weighting(ranking_method=settings.ranking_method,
                                           default_method=settings.ranking_method)
        semantic_excluded = any(is_pseudo_domain(normalise_name(name)) for name in exclude_domains or [])
        exclude_names = [name for name in exclude_domains or [] if not is_pseudo_domain(normalise_name(name))]
        use_semantic = self._semantic is not None and not semantic_excluded

        selection, semantic_rows, excluded, included = await asyncio.gather(
            self._finder.select(topic_text, facets),
            self._semantic.evidence(topic_text) if use_semantic else _nothing(),
            self._resolver.resolve(exclude_names, suggest=False),
            self._resolver.resolve(include_domains or [], suggest=True),
        )
        result = {"topic": topic_text, "facets": facets}
        excluded_uids = {name.uid for name in excluded.resolved}
        kept = [topic for topic in selection.kept if topic.uid not in excluded_uids]
        lowest = selection.lowest_similarity
        fallback_similarity = lowest if lowest is not None else settings.semantic_floor

        added = await self._included_topics(included, kept, excluded_uids, fallback_similarity)
        kept = sorted(kept, key=by_similarity) + added

        evidence = await self._evidence(kept, excluded_uids)
        siblings: list[Topic] = []
        if kept and len({row.person_uid for row in evidence}) < settings.min_authors:
            siblings = await self._widen_to_siblings(topic_text, kept, excluded_uids, fallback_similarity)
            if siblings:
                widened = await self._evidence(kept + siblings, excluded_uids)
                if widened:
                    evidence = widened

        if semantic_rows and "type_weights" in weighting.changed():
            semantic_rows = await self._typed(semantic_rows, {row.doc_uid for row in evidence})
        rows = evidence + semantic_rows
        totals = await self._toolbox.get_publication_counts(sorted({row.person_uid for row in rows}), AUTHORSHIP_ROLES)
        similarities = {t.uid: t.similarity for t in kept + siblings if t.similarity is not None}
        if semantic_rows:
            similarities[PSEUDO_DOMAIN_UID] = settings.semantic_query_similarity
        ranked = rank_experts(rows, similarities, totals, weighting.ranking_method, date.today().year, weighting)
        visible = [expert for expert in ranked if expert.score >= settings.min_expert_score]
        logger.info(
            "Expert search %r (facets %s): %.1fs, %d taxi topic(s), %d documented, %d kept%s, %d excluded, %d included, "
            "%d sibling(s), %d evidence row(s), %d semantic row(s), %d expert(s), %d shown",
            topic_text, facets, time.monotonic() - started, selection.matched, len(selection.documented),
            len(selection.kept), " (relaxed)" if selection.relaxed else "", len(excluded_uids), len(added),
            len(siblings), len(evidence), len(semantic_rows), len(ranked), len(visible),
        )
        self._corrections(result, excluded, included, semantic_excluded)
        result["weighting"] = weighting.as_dict()
        if not visible:
            result["experts"] = []
            result["hint"] = self._hint(selection, kept)
            return result

        topics = kept[: settings.show_max_domains]
        topics += sorted(siblings, key=by_similarity)[: max(0, settings.show_max_domains - len(topics))]
        domains = [topic.as_domain(number) for number, topic in enumerate(topics, 1)]
        semantic_docs = {row.doc_uid for row in semantic_rows if weighting.keeps(year_of(row.publication_date))}
        if semantic_docs:
            domains.append(Domain(tag=tag(len(domains) + 1), uid=PSEUDO_DOMAIN_UID, name=PSEUDO_DOMAIN_NAME,
                                  path=PSEUDO_DOMAIN_NAME, nb_publications=len(semantic_docs), definition=""))
        tags_by_uid = {domain.uid: domain.tag for domain in domains}
        experts = []
        for expert in visible[: settings.show_max_authors]:
            tags = sorted({tags_by_uid[uid] for uid in expert.topic_uids if uid in tags_by_uid}, key=tag_key)
            experts.append({
                "person_uid": expert.person_uid,
                "name": expert.name,
                "score": expert.score,
                "tags": tags,
                "nb_publications_on_topic": expert.nb_publications_on_topic,
                "nb_publications_total": expert.nb_publications_total,
                "recent_publications": [
                    {"title": work.title, "year": work.year} for work in expert.recent_works(RECENT_PUBLICATIONS)
                ],
            })
        result["ranking_method"] = weighting.ranking_method
        if selection.relaxed:
            result["relaxed"] = True
        result["domains"] = [self._domain_dict(domain) for domain in domains]
        result["experts"] = experts
        return result

    async def _typed(self, semantic_rows: list[EvidenceRow], known_uids: set[str]) -> list[EvidenceRow]:
        types = await self._toolbox.get_document_types({row.doc_uid for row in semantic_rows} - known_uids)
        return [dataclasses.replace(row, doc_type=types[row.doc_uid]) if row.doc_uid in types else row
                for row in semantic_rows]

    @staticmethod
    def _domain_dict(domain: Domain) -> dict:
        data = domain.as_dict()
        if domain.uid == PSEUDO_DOMAIN_UID:
            data.pop("uid")
            data["semantic"] = True
        return data

    @staticmethod
    def _hint(selection: TopicSelection, kept: list[Topic]) -> str:
        if not kept and selection.hint in ("no_topic", "no_document"):
            return selection.hint
        return "no_expert"

    @staticmethod
    def _corrections(result: dict, excluded: NameResolution, included: NameResolution, semantic_excluded: bool):
        names = [name.name for name in excluded.resolved] + ([PSEUDO_DOMAIN_NAME] if semantic_excluded else [])
        if names:
            result["excluded"] = names
        if included.resolved:
            result["included"] = [name.name for name in included.resolved]
        unresolved = excluded.unresolved + included.unresolved
        if unresolved:
            result["unresolved"] = unresolved
        if included.candidates:
            result["candidates"] = included.candidates

    async def _included_topics(self, included: NameResolution, kept: list[Topic], excluded_uids: set[str],
                               similarity: float) -> list[Topic]:
        """The included domains not already selected: no judge, the lowest taxi similarity."""
        present = {topic.uid for topic in kept}
        uids = [name.uid for name in included.resolved if name.uid not in present and name.uid not in excluded_uids]
        topics = await self._finder.describe(uids, {uid: similarity for uid in uids})
        return sorted(topics, key=by_similarity)

    async def _evidence(self, topics: list[Topic], excluded_uids: set[str]) -> list[EvidenceRow]:
        rows = await self._toolbox.list_expert_evidence([t.uid for t in topics], self._settings.topic_link_threshold,
                                                        AUTHORSHIP_ROLES)
        return [row for row in rows if row.topic_uid not in excluded_uids]

    async def _widen_to_siblings(self, question: str, kept: list[Topic], excluded_uids: set[str],
                                 lowest_similarity: float) -> list[Topic]:
        """The documented siblings of the kept topics that the judge accepts (all of them without a judge). Their
        similarity is the lowest taxi similarity times the judge's score on them."""
        present = {t.uid for t in kept}
        sibling_uids = [uid for uid in await self._toolbox.list_siblings([t.uid for t in kept])
                        if uid not in present and uid not in excluded_uids]
        documented = await self._finder.describe(sibling_uids)
        documented.sort(key=lambda t: (-t.concept.nb_docs, t.uid))
        candidates = documented[: self._settings.max_judged_siblings]
        if not candidates:
            return []
        accepted, judge_failed = await self._finder.judge(question, candidates)
        if judge_failed:
            logger.warning("Sibling judgement failed for %r: no sibling added", question)
            return []
        for sibling in accepted:
            score = sibling.judge_score if sibling.judge_score is not None else 1.0
            sibling.similarity = lowest_similarity * score
        return accepted


async def _nothing() -> list:
    return []
