"""The four LangGraph tools the LLM sees (§5 of the spec).

Each one validates its parameters, runs the business algorithm and answers JSON. Functional hints (``hint``) are
explained by the LLM; technical errors (``error``) carry a stable code that the agent node turns into a translated
message without calling the LLM again.
"""

import json
import logging
from datetime import date
from typing import Annotated

from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState
from typing_extensions import TypedDict

from agents.sorbobot.config import SorbobotSettings
from agents.sorbobot.domains import DomainExploration
from agents.sorbobot.experts import ExpertSearch
from agents.sorbobot.history import previous_search
from agents.sorbobot.i18n import Translator
from agents.sorbobot.researchers import ResearcherSearch
from agents.sorbobot.taxi import QueryTooShortError, TaxiUnavailableError
from agents.sorbobot.toolbox import GraphUnavailableError
from agents.sorbobot.weighting import DEFAULT_HALF_LIFE, WeightingError, parse_weighting

logger = logging.getLogger(__name__)

# Technical error code -> translation key of the message displayed by the agent node.
TECHNICAL_ERRORS = {
    "taxi_unavailable": "errors.taxi_unavailable",
    "graph_unavailable": "errors.graph_unavailable",
}

PeriodWeight = TypedDict("PeriodWeight", {"from": int, "to": int, "weight": float}, total=False)


def _json(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False)


def read_result(content) -> dict | None:
    """The JSON object of a tool result, or None when the content is not one."""
    if isinstance(content, list):
        content = "".join(part if isinstance(part, str) else str(part.get("text", "")) for part in content)
    try:
        data = json.loads(content)
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def clean_facets(facets, topic: str, limit: int) -> list[str]:
    """Distinct non-empty facets, other than the theme itself, at most ``limit``."""
    cleaned: list[str] = []
    for facet in facets or []:
        text = " ".join(str(facet or "").split())
        if text and text.casefold() != topic.casefold() and text.casefold() not in {f.casefold() for f in cleaned}:
            cleaned.append(text)
    return cleaned[:limit]


def _names(values) -> list[str]:
    return [str(value) for value in values or [] if str(value or "").strip()]


def build_tools(experts: ExpertSearch, researchers: ResearcherSearch, domains: DomainExploration,
                translator: Translator, settings: SorbobotSettings) -> list:
    min_chars = settings.taxi_min_query_chars

    async def guarded(language, run) -> str:
        language = translator.resolve(language)
        try:
            data = await run()
        except TaxiUnavailableError:
            data = {"error": "taxi_unavailable"}
        except GraphUnavailableError:
            data = {"error": "graph_unavailable"}
        data["language"] = language
        return _json(data)

    def too_short(topic: str) -> dict:
        return {"topic": topic, "hint": "topic_too_short", "min_chars": min_chars}

    @tool
    async def find_domain_experts(
        topic: str,
        state: Annotated[dict, InjectedState] = None,
        language: str | None = None,
        facets: list[str] | None = None,
        exclude_domains: list[str] | None = None,
        include_domains: list[str] | None = None,
        year_from: int | None = None,
        year_to: int | None = None,
        period_weights: list[PeriodWeight] | None = None,
        recency_half_life: float | None = None,
        type_weights: dict[str, float] | None = None,
        ranking_method: str | None = None,
        new_search: bool = False,
    ) -> str:
        """Find the internal researchers who work on a research theme, ranked with a score out of 100, with the
        OpenAlex domains closest to the theme.

        `topic`: the theme in English, as a descriptive phrase of at least 25 characters (expand acronyms, make
        vague subjects more specific). `facets`: when the question combines several subjects, up to 3 sub-themes in
        English, one per subject. `language`: the ISO 639-1 code of the language to answer in (e.g. "en", "fr"),
        always provided.

        To correct the domains of a previous answer, call again with the same `topic` and `facets` and the full
        lists of `exclude_domains` and `include_domains` (domain names, as displayed or as chosen by the user).
        To weight the score: `year_from`/`year_to` keep only the publications of that period; `period_weights`
        is a list of {from, to, weight} multiplying the publications of a period (a single year: from = to);
        `recency_half_life` is the half-life in years of the weight of a publication (5 by default, 0 for no
        decay, and no decay when `period_weights` is given without it); `type_weights` gives a
        weight per document type among article, book, chapter, conference, thesis and other; `ranking_method` is
        "weighted_relevance" or "count". Weights are between 0 and 10. `new_search`: true only when the user
        changes the subject."""

        async def run() -> dict:
            weighting_args = {
                "year_from": year_from, "year_to": year_to, "period_weights": period_weights,
                "recency_half_life": recency_half_life, "type_weights": type_weights,
                "ranking_method": ranking_method,
            }
            neutral = {"recency_half_life": DEFAULT_HALF_LIFE, "ranking_method": settings.ranking_method}
            follow_up = bool(exclude_domains or include_domains) or any(
                value not in (None, "", [], {}) and value != neutral.get(name)
                for name, value in weighting_args.items())
            theme = (topic or "").strip()
            sub_themes = facets
            reused = False
            if follow_up and not new_search:
                previous = previous_search((state or {}).get("messages", []))
                if previous is not None:
                    if previous["topic"] != theme or previous["facets"] != list(facets or []):
                        logger.info("Follow-up call: topic %r and facets %s replaced by the previous search %r %s",
                                    theme, facets, previous["topic"], previous["facets"])
                    theme, sub_themes, reused = previous["topic"], previous["facets"], True
            if len(theme) < min_chars:
                return too_short(topic)
            try:
                weighting = parse_weighting(**weighting_args, default_method=settings.ranking_method,
                                            current_year=date.today().year)
            except WeightingError as exc:
                return {"topic": theme, "hint": "invalid_weighting", "parameter": exc.parameter, "detail": str(exc)}
            try:
                result = await experts.run(theme, clean_facets(sub_themes, theme, settings.max_facets),
                                           _names(exclude_domains), _names(include_domains), weighting)
            except QueryTooShortError:
                return too_short(topic)
            if reused:
                result["topic_reused"] = True
            return result

        return await guarded(language, run)

    @tool
    async def get_person_expertise(person_name: str, language: str | None = None) -> str:
        """Give the research domains of a named internal researcher and their publications in those domains.
        `person_name`: the name as the user wrote it, or "me" for the signed-in user. `language`: the ISO 639-1
        code of the language to answer in, always provided."""
        return await guarded(language, lambda: researchers.expertise(person_name or ""))

    @tool
    async def get_researcher_profile(person_name: str, question: str, language: str | None = None) -> str:
        """Gather what is needed to summarise a named researcher's work or to answer a question about it: their
        domains and their most relevant publications with abstracts, keywords and numbered references. Use it for
        summaries and for any question about a researcher's work. `person_name`: the name, from the question or the
        conversation, or "me" for the signed-in user. `question`: the user's question as asked. `language`: the
        ISO 639-1 code of the language to answer in, always provided."""
        return await guarded(language, lambda: researchers.profile(person_name or "", question or ""))

    @tool
    async def explore_domains(topic: str | None = None, domain_names: list[str] | None = None,
                              facets: list[str] | None = None, language: str | None = None) -> str:
        """Describe research domains: what they cover and how they differ. Give either `topic` (a domain described
        in English in at least 25 characters, with `facets` when it combines several subjects, up to 3 English
        sub-themes) or `domain_names` (the names of domains displayed earlier in the conversation, copied as
        displayed); `domain_names` wins when both are given. `language`: the ISO 639-1 code of the language to
        answer in, always provided."""

        async def run() -> dict:
            names = _names(domain_names)
            theme = (topic or "").strip()
            if not names and len(theme) < min_chars:
                return too_short(topic or "")
            try:
                return await domains.run(theme or None, names or None,
                                         clean_facets(facets, theme, settings.max_facets))
            except QueryTooShortError:
                return too_short(topic or "")

        return await guarded(language, run)

    return [find_domain_experts, get_person_expertise, get_researcher_profile, explore_domains]
