import pytest

from agents.sorbobot.ranking import rank_experts
from agents.sorbobot.weighting import Weighting, WeightingError, document_type, parse_weighting
from tests.sorbobot_fakes import evidence

YEAR = 2026


def weighting(**values) -> Weighting:
    return parse_weighting(**values, default_method="weighted_relevance", current_year=YEAR)


def scores(rows, w: Weighting, similarities=None, totals=None) -> dict[str, int]:
    ranked = rank_experts(rows, similarities or {"t1": 1.0}, totals or {}, w.ranking_method, YEAR, w)
    return {expert.person_uid: expert.score for expert in ranked}


def test_defaults_change_nothing():
    w = weighting()
    assert (w.ranking_method, w.year_from, w.year_to, w.periods, w.half_life, w.type_weights) == (
        "weighted_relevance", None, None, (), 5.0, {})
    assert w.as_dict() == {"ranking_method": "weighted_relevance", "year_from": None, "year_to": None,
                           "period_weights": [], "recency_half_life": 5.0, "type_weights": {}, "changed": []}


@pytest.mark.parametrize("doc_type, expected", [
    ("JournalArticle", "article"), ("Article", "article"), ("Book", "book"), ("BookChapter", "chapter"),
    ("ConferenceArticle", "conference"), ("Proceedings", "conference"), ("Thesis", "thesis"),
    ("Document", "other"), (None, "other"),
])
def test_document_types(doc_type, expected):
    assert document_type(doc_type) == expected


def test_the_period_filter_keeps_only_dated_publications_of_the_period():
    rows = [
        evidence("a", "d1", "t1", date="2018"), evidence("a", "d2", "t1", date="2024"),
        evidence("b", "d3", "t1", date="2012"), evidence("c", "d4", "t1", date=None),
    ]
    ranked = rank_experts(rows, {"t1": 1.0}, {}, "count", YEAR, weighting(year_from=2015, year_to=2025, ranking_method="count"))
    assert [(e.person_uid, e.nb_publications_on_topic) for e in ranked] == [("a", 2)]
    only_from = rank_experts(rows, {"t1": 1.0}, {}, "count", YEAR, weighting(year_from=2020, ranking_method="count"))
    assert [(e.person_uid, e.nb_publications_on_topic) for e in only_from] == [("a", 1)]  # undated "c" excluded


def test_period_weights_multiply_the_publications_of_the_period():
    rows = [evidence("a", "d1", "t1", date="2026"), evidence("b", "d2", "t1", date="2010")]
    w = weighting(recency_half_life=0, period_weights=[{"from": 2000, "to": 2015, "weight": 3}])
    # Same total for both: score = 100 × (raw ratio)²; b weighs 3, a weighs 1.
    assert scores(rows, w, totals={"a": 1, "b": 1}) == {"b": 100, "a": round(100 * (1 / 3) ** 2)}
    assert w.as_dict()["period_weights"] == [{"from": 2000, "to": 2015, "weight": 3.0}]
    open_ended = weighting(recency_half_life=0, period_weights=[{"from": 2020, "weight": 0}])
    assert scores(rows, open_ended, totals={"a": 1, "b": 1}) == {"b": 100, "a": 0}


def test_period_weights_without_half_life_remove_the_decay():
    rows = [evidence("a", "d1", "t1", date="2026"), evidence("b", "d2", "t1", date="2016")]
    w = weighting(period_weights=[{"from": 2015, "to": 2019, "weight": 3}])
    assert w.half_life == 0 and w.recency_off_for_periods
    assert scores(rows, w, totals={"a": 1, "b": 1}) == {"b": 100, "a": round(100 * (1 / 3) ** 2)}
    assert w.changed() == ["period_weights"] and w.as_dict()["recency_off_for_periods"] is True
    explicit = weighting(period_weights=[{"from": 2015, "to": 2019, "weight": 3}], recency_half_life=5)
    assert explicit.half_life == 5 and not explicit.recency_off_for_periods
    assert "recency_off_for_periods" not in explicit.as_dict()


def test_a_single_year_is_a_period():
    rows = [evidence("a", "d1", "t1", date="2018"), evidence("b", "d2", "t1", date="2019")]
    w = weighting(period_weights=[{"from": 2018, "to": 2018, "weight": 2}])
    assert scores(rows, w, totals={"a": 1, "b": 1}) == {"a": 100, "b": round(100 * (1 / 2) ** 2)}


@pytest.mark.parametrize("filters, period", [
    ({"year_from": 2020}, {"from": 2015, "to": 2019, "weight": 3}),
    ({"year_to": 2010}, {"from": 2015, "weight": 3}),
    ({"year_from": 2000, "year_to": 2005}, {"to": 1999, "weight": 3}),
])
def test_a_period_outside_the_year_filter_is_ignored(filters, period):
    w = weighting(**filters, period_weights=[period])
    assert w.periods == () and len(w.ignored_periods) == 1
    assert "period_weights" not in w.changed() and w.as_dict()["period_weights"] == []
    assert w.as_dict()["ignored_periods"] == [w.ignored_periods[0].as_dict()]
    assert w.half_life == 5.0 and not w.recency_off_for_periods


def test_a_period_overlapping_the_year_filter_is_kept():
    w = weighting(year_from=2018, period_weights=[{"from": 2015, "to": 2019, "weight": 3},
                                                  {"from": 2010, "to": 2012, "weight": 2}])
    assert [p.as_dict() for p in w.periods] == [{"from": 2015, "to": 2019, "weight": 3.0}]
    assert [p.as_dict() for p in w.ignored_periods] == [{"from": 2010, "to": 2012, "weight": 2.0}]
    assert w.changed() == ["year_from", "period_weights"] and w.recency_off_for_periods


def test_type_weights_use_the_document_type():
    rows = [evidence("a", "d1", "t1", date="2026", doc_type="Thesis"),
            evidence("b", "d2", "t1", date="2026", doc_type="JournalArticle"),
            evidence("c", "d3", "t1", date="2026", doc_type=None)]
    w = weighting(type_weights={"article": 2, "Thesis": 0.5})
    result = scores(rows, w, totals={"a": 1, "b": 1, "c": 1})
    assert result == {"b": 100, "c": round(100 * 0.5 ** 2), "a": round(100 * 0.25 ** 2)}
    assert w.type_weights == {"article": 2.0, "thesis": 0.5} and w.changed() == ["type_weights"]


def test_half_life_zero_removes_the_decay():
    rows = [evidence("a", "d1", "t1", date="2026"), evidence("b", "d2", "t1", date="2006")]
    assert scores(rows, weighting(recency_half_life=0), totals={"a": 1, "b": 1}) == {"a": 100, "b": 100}
    halved = scores(rows, weighting(recency_half_life=20), totals={"a": 1, "b": 1})
    assert halved == {"a": 100, "b": round(100 * 0.5 ** 2)}


def test_count_method_multiplies_the_count_by_the_weights():
    rows = [evidence("a", "d1", "t1", date="2026", doc_type="Book"), evidence("a", "d2", "t1", date="2026"),
            evidence("b", "d3", "t1", date="2026", doc_type="Book"), evidence("b", "d4", "t1", date="2026", doc_type="Book")]
    w = weighting(ranking_method="count", type_weights={"book": 3})
    # a: 3 + 1 = 4, b: 3 + 3 = 6. Recency plays no part in the count.
    assert scores(rows, w) == {"b": 100, "a": round(100 * 4 / 6)}
    assert w.changed() == ["ranking_method", "type_weights"]


def test_exact_ordering_with_every_weight():
    rows = [
        evidence("a", "d1", "t1", 0.9, "2025", doc_type="JournalArticle"),
        evidence("b", "d2", "t1", 0.9, "2025", doc_type="Book"),
        evidence("c", "d3", "t1", 0.9, "2015", doc_type="JournalArticle"),
        evidence("d", "d4", "t1", 0.9, "2005", doc_type="JournalArticle"),
    ]
    w = weighting(year_from=2010, period_weights=[{"from": 2010, "to": 2019, "weight": 4}], recency_half_life=10,
                  type_weights={"book": 0.5})
    ranked = rank_experts(rows, {"t1": 1.0}, {"a": 1, "b": 1, "c": 1, "d": 1}, w.ranking_method, YEAR, w)
    weights = {"a": 0.9 * 2 ** -0.1, "b": 0.9 * 2 ** -0.1 * 0.5, "c": 0.9 * 2 ** -1.1 * 4}
    best = max(weights.values())
    assert [(e.person_uid, e.score) for e in ranked] == [
        (uid, round(100 * (value / best) ** 2)) for uid, value in sorted(weights.items(), key=lambda kv: -kv[1])
    ]
    assert [e.person_uid for e in ranked] == ["c", "a", "b"]
    assert w.changed() == ["year_from", "period_weights", "recency_half_life", "type_weights"]


@pytest.mark.parametrize("values, parameter", [
    ({"year_from": 1899}, "year_from"),
    ({"year_from": YEAR + 1}, "year_from"),
    ({"year_to": 1800}, "year_to"),
    ({"year_to": "soon"}, "year_to"),
    ({"year_from": 2020, "year_to": 2010}, "year_from"),
    ({"period_weights": [{"from": 2010, "to": 2015, "weight": 11}]}, "period_weights"),
    ({"period_weights": [{"from": 2010, "to": 2015, "weight": -1}]}, "period_weights"),
    ({"period_weights": [{"from": 2016, "to": 2015, "weight": 1}]}, "period_weights"),
    ({"period_weights": [{"from": 1850, "to": 2015, "weight": 1}]}, "period_weights"),
    ({"period_weights": [{"from": 2010}]}, "period_weights"),
    ({"period_weights": "recent"}, "period_weights"),
    ({"type_weights": {"article": 10.5}}, "type_weights"),
    ({"type_weights": {"article": -0.1}}, "type_weights"),
    ({"type_weights": {"poster": 1}}, "type_weights"),
    ({"type_weights": {"book": "a lot"}}, "type_weights"),
    ({"recency_half_life": -1}, "recency_half_life"),
    ({"recency_half_life": "short"}, "recency_half_life"),
    ({"ranking_method": "random"}, "ranking_method"),
])
def test_every_out_of_range_value_names_its_parameter(values, parameter):
    with pytest.raises(WeightingError) as raised:
        weighting(**values)
    assert raised.value.parameter == parameter


def test_bounds_are_inclusive():
    w = weighting(year_from=1900, year_to=YEAR, type_weights={"other": 0, "book": 10},
                  period_weights=[{"from": 1900, "to": 1900, "weight": 10}])
    assert (w.year_from, w.year_to, w.type_weights) == (1900, YEAR, {"other": 0.0, "book": 10.0})
