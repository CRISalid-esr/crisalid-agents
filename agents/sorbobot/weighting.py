"""Weighting of an expert search by period and document type (§8 of the improvements spec). Pure functions.

The weight of a publication is ``max_t[sim_q × sim_d] × 2^(−age/half_life) × w_period × w_type``; with the ``count``
method, ``w_period × w_type`` multiplies the count of each publication.
"""

import math
from dataclasses import dataclass, field

from agents.sorbobot.config import RANKING_METHODS

DEFAULT_HALF_LIFE = 5.0
MIN_YEAR = 1900
MAX_WEIGHT = 10.0
MAX_HALF_LIFE = 100.0

DOCUMENT_TYPES = ("article", "book", "chapter", "conference", "thesis", "other")

# Most specific graph label of a document (``doc_type`` of the MCP tools) -> weighting type.
_TYPE_OF_LABEL = {
    "JournalArticle": "article",
    "Article": "article",
    "Book": "book",
    "BookChapter": "chapter",
    "ConferenceArticle": "conference",
    "Proceedings": "conference",
    "Thesis": "thesis",
}


def document_type(doc_type: str | None) -> str:
    """The weighting type of a document; a document without a known label (or found only by the semantic search)
    counts as ``other``."""
    return _TYPE_OF_LABEL.get(doc_type or "", "other")


class WeightingError(ValueError):
    """An out-of-range weighting parameter: the tool answers the ``invalid_weighting`` hint naming it."""

    def __init__(self, parameter: str, message: str):
        super().__init__(message)
        self.parameter = parameter


@dataclass(frozen=True)
class Period:
    start: int | None
    end: int | None
    weight: float

    def contains(self, year: int) -> bool:
        return (self.start is None or year >= self.start) and (self.end is None or year <= self.end)

    def overlaps(self, start: int | None, end: int | None) -> bool:
        return (self.end is None or start is None or self.end >= start) and (
            self.start is None or end is None or self.start <= end)

    def as_dict(self) -> dict:
        return {"from": self.start, "to": self.end, "weight": self.weight}


@dataclass(frozen=True)
class Weighting:
    ranking_method: str = "weighted_relevance"
    year_from: int | None = None
    year_to: int | None = None
    periods: tuple[Period, ...] = ()
    half_life: float = DEFAULT_HALF_LIFE
    type_weights: dict[str, float] = field(default_factory=dict)
    default_method: str = "weighted_relevance"
    ignored_periods: tuple[Period, ...] = ()
    recency_off_for_periods: bool = False

    def keeps(self, year: int | None) -> bool:
        """Inside the period; an undated publication is excluded as soon as a bound is given."""
        if self.year_from is None and self.year_to is None:
            return True
        if year is None:
            return False
        return (self.year_from is None or year >= self.year_from) and (self.year_to is None or year <= self.year_to)

    def decay(self, age: float) -> float:
        return 1.0 if self.half_life == 0 else math.pow(2.0, -max(0.0, age) / self.half_life)

    def multiplier(self, year: int | None, doc_type: str | None) -> float:
        """``w_period × w_type`` of a publication; an undated publication takes no period weight."""
        factor = self.type_weights.get(document_type(doc_type), 1.0)
        if year is not None:
            for period in self.periods:
                if period.contains(year):
                    factor *= period.weight
        return factor

    def changed(self) -> list[str]:
        names = []
        if self.ranking_method != self.default_method:
            names.append("ranking_method")
        if self.year_from is not None:
            names.append("year_from")
        if self.year_to is not None:
            names.append("year_to")
        if self.periods:
            names.append("period_weights")
        if self.half_life != DEFAULT_HALF_LIFE and not self.recency_off_for_periods:
            names.append("recency_half_life")
        if any(weight != 1.0 for weight in self.type_weights.values()):
            names.append("type_weights")
        return names

    def as_dict(self) -> dict:
        data = {
            "ranking_method": self.ranking_method,
            "year_from": self.year_from,
            "year_to": self.year_to,
            "period_weights": [period.as_dict() for period in self.periods],
            "recency_half_life": self.half_life,
            "type_weights": dict(self.type_weights),
            "changed": self.changed(),
        }
        if self.ignored_periods:
            data["ignored_periods"] = [period.as_dict() for period in self.ignored_periods]
        if self.recency_off_for_periods:
            data["recency_off_for_periods"] = True
        return data


def _year(value, parameter: str, current_year: int) -> int | None:
    if value is None:
        return None
    try:
        year = int(value)
    except (TypeError, ValueError) as exc:
        raise WeightingError(parameter, f"{parameter} must be a year, got {value!r}") from exc
    if isinstance(value, float) and value != year:
        raise WeightingError(parameter, f"{parameter} must be a whole year, got {value!r}")
    if not MIN_YEAR <= year <= current_year:
        raise WeightingError(parameter, f"{parameter} must be between {MIN_YEAR} and {current_year}, got {year}")
    return year


def _weight(value, parameter: str) -> float:
    try:
        weight = float(value)
    except (TypeError, ValueError) as exc:
        raise WeightingError(parameter, f"{parameter} weights must be numbers, got {value!r}") from exc
    if math.isnan(weight) or not 0 <= weight <= MAX_WEIGHT:
        raise WeightingError(parameter, f"{parameter} weights must be between 0 and {MAX_WEIGHT:g}, got {value!r}")
    return weight


def parse_weighting(*, year_from=None, year_to=None, period_weights=None, recency_half_life=None, type_weights=None,
                    ranking_method=None, default_method: str, current_year: int) -> Weighting:
    """Validate the weighting parameters of one request; raises ``WeightingError`` naming the parameter at fault."""
    method = default_method if ranking_method in (None, "") else str(ranking_method).strip()
    if method not in RANKING_METHODS:
        raise WeightingError("ranking_method", f"ranking_method must be one of {RANKING_METHODS}, got {ranking_method!r}")
    start = _year(year_from, "year_from", current_year)
    end = _year(year_to, "year_to", current_year)
    if start is not None and end is not None and start > end:
        raise WeightingError("year_from", f"year_from ({start}) must not be after year_to ({end})")

    periods = []
    if period_weights is not None:
        if not isinstance(period_weights, (list, tuple)):
            raise WeightingError("period_weights", "period_weights must be a list of {from, to, weight}")
        for item in period_weights:
            if not isinstance(item, dict) or "weight" not in item:
                raise WeightingError("period_weights", f"each period needs a weight, got {item!r}")
            period_start = _year(item.get("from"), "period_weights", current_year)
            period_end = _year(item.get("to"), "period_weights", current_year)
            if period_start is not None and period_end is not None and period_start > period_end:
                raise WeightingError("period_weights", f"a period starts after it ends: {item!r}")
            periods.append(Period(period_start, period_end, _weight(item["weight"], "period_weights")))

    kept = tuple(period for period in periods if period.overlaps(start, end))
    ignored = tuple(period for period in periods if not period.overlaps(start, end))

    half_life = 0.0 if kept and recency_half_life is None else DEFAULT_HALF_LIFE
    if recency_half_life is not None:
        try:
            half_life = float(recency_half_life)
        except (TypeError, ValueError) as exc:
            raise WeightingError("recency_half_life", f"recency_half_life must be a number, got {recency_half_life!r}") from exc
        if math.isnan(half_life) or not 0 <= half_life <= MAX_HALF_LIFE:
            raise WeightingError("recency_half_life",
                                 f"recency_half_life must be between 0 and {MAX_HALF_LIFE:g} years, got {recency_half_life!r}")

    weights: dict[str, float] = {}
    if type_weights is not None:
        if not isinstance(type_weights, dict):
            raise WeightingError("type_weights", "type_weights must map a document type to a weight")
        for name, value in type_weights.items():
            key = str(name).strip().lower()
            if key not in DOCUMENT_TYPES:
                raise WeightingError("type_weights", f"unknown document type {name!r}; types are {DOCUMENT_TYPES}")
            weights[key] = _weight(value, "type_weights")

    return Weighting(ranking_method=method, year_from=start, year_to=end, periods=kept, half_life=half_life,
                     type_weights=weights, default_method=default_method, ignored_periods=ignored,
                     recency_off_for_periods=bool(kept) and recency_half_life is None)
