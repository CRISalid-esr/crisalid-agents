import asyncio
import logging

from langchain_core.messages import AIMessage

from agents.sorbobot.experts import ExpertSearch
from agents.sorbobot.judges import TopicJudge
from agents.sorbobot.models import TopicMatch
from agents.sorbobot.topics import TopicFinder, merge_alternating, relative_selection
from tests.fake_llm import ScriptedChatModel
from tests.sorbobot_fakes import FakeTaxi, FakeToolbox, FakeTopicJudge, evidence, make_settings

TOPIC = "machine learning for medical imaging"
FACET_A = "machine learning methods and neural networks"
FACET_B = "medical imaging and radiology techniques"


def finder(taxi, toolbox, judge=None, **settings) -> TopicFinder:
    return TopicFinder(taxi, toolbox, judge, make_settings(**settings))


def path(uid: str) -> str:
    return f"Science [Domain] > Field [Field] > Sub [SubField] > {uid.upper()} [Topic]"


def matches(*pairs) -> list[TopicMatch]:
    return [TopicMatch(uid, similarity) for uid, similarity in pairs]


# ── relative threshold ───────────────────────────────────────────────


def test_margin_keeps_the_topics_close_to_the_best_one():
    kept = relative_selection(matches(("a", 0.70), ("b", 0.63), ("c", 0.61), ("d", 0.50)), 0.45, 0.08)
    assert [m.uid for m in kept] == ["a", "b"]  # threshold max(0.45, 0.70 - 0.08) = 0.62


def test_floor_wins_over_the_margin():
    kept = relative_selection(matches(("a", 0.50), ("b", 0.46), ("c", 0.44)), 0.45, 0.08)
    assert [m.uid for m in kept] == ["a", "b"]  # threshold max(0.45, 0.42) = 0.45
    assert relative_selection(matches(("a", 0.40)), 0.45, 0.08) == []
    assert relative_selection([], 0.45, 0.08) == []


def test_ties_are_sorted_by_uid():
    kept = relative_selection(matches(("t2", 0.7), ("t1", 0.7), ("t3", 0.75)), 0.45, 0.08)
    assert [m.uid for m in kept] == ["t3", "t1", "t2"]


async def test_select_applies_floor_margin_and_cap():
    taxi = FakeTaxi(matches=[("t1", 0.80), ("t2", 0.78), ("t3", 0.75), ("t4", 0.70)])
    toolbox = FakeToolbox(topics={"t1", "t2", "t3", "t4"})
    selection = await finder(taxi, toolbox, max_search_topics=2).select(TOPIC)
    assert [t.uid for t in selection.kept] == ["t1", "t2"]  # t4 below 0.72, t3 cut by the cap
    assert [t.similarity for t in selection.kept] == [0.80, 0.78]
    assert selection.lowest_similarity == 0.78


async def test_no_taxi_topic_gives_no_topic():
    selection = await finder(FakeTaxi([]), FakeToolbox()).select(TOPIC)
    assert selection.hint == "no_topic" and selection.kept == []


async def test_the_judge_always_sees_the_same_order():
    taxi = FakeTaxi(matches=[("t3", 0.88), ("t1", 0.9), ("t2", 0.88)])
    judge = FakeTopicJudge({1: 0.9, 2: 0.9, 3: 0.9})
    await finder(taxi, FakeToolbox(topics={"t1", "t2", "t3"}), judge).select(TOPIC)
    assert judge.calls[0][1] == [path("t1"), path("t2"), path("t3")]  # similarity, then uid


# ── facets ───────────────────────────────────────────────────────────


async def test_a_very_close_facet_does_not_eliminate_the_other_topics():
    taxi = FakeTaxi(by_text={TOPIC: [("t1", 0.70), ("t2", 0.66)], FACET_A: [("f1", 0.95)]})
    selection = await finder(taxi, FakeToolbox(topics={"t1", "t2", "f1"})).select(TOPIC, [FACET_A])
    assert sorted(taxi.queries) == sorted([TOPIC, FACET_A])
    assert [t.uid for t in selection.kept] == ["f1", "t1", "t2"]


async def test_merged_topics_keep_their_best_similarity():
    taxi = FakeTaxi(by_text={TOPIC: [("t1", 0.70)], FACET_A: [("t1", 0.80)]})
    selection = await finder(taxi, FakeToolbox(topics={"t1"})).select(TOPIC, [FACET_A])
    assert [(t.uid, t.similarity) for t in selection.kept] == [("t1", 0.80)]


def test_the_cap_alternates_between_the_theme_and_the_facets():
    theme = matches(("t1", 0.90), ("t2", 0.89), ("t3", 0.88))
    facet_a = matches(("a1", 0.80), ("a2", 0.79))
    facet_b = matches(("b1", 0.70))
    merged = merge_alternating([theme, facet_a, facet_b], 4)
    assert [m.uid for m in merged] == ["t1", "t2", "a1", "b1"]  # t1, a1, b1, then t2; sorted by similarity
    assert [m.uid for m in merge_alternating([theme, matches(("t1", 0.95), ("a1", 0.8))], 3)] == ["t1", "t2", "a1"]


async def test_a_facet_too_short_for_taxi_is_ignored():
    taxi = FakeTaxi(by_text={TOPIC: [("t1", 0.70)]})
    selection = await finder(taxi, FakeToolbox(topics={"t1"})).select(TOPIC, ["imaging"])
    assert [t.uid for t in selection.kept] == ["t1"] and selection.hint is None


async def test_the_judge_scores_against_the_full_topic():
    taxi = FakeTaxi(by_text={TOPIC: [("t1", 0.70)], FACET_A: [("f1", 0.80)], FACET_B: [("f2", 0.75)]})
    judge = FakeTopicJudge({1: 0.9, 2: 0.9, 3: 0.9})
    await finder(taxi, FakeToolbox(topics={"t1", "f1", "f2"}), judge).select(TOPIC, [FACET_A, FACET_B])
    assert len(judge.calls) == 1 and judge.calls[0][0] == TOPIC
    assert judge.calls[0][1] == [path("f1"), path("f2"), path("t1")]


# ── judge fallbacks ──────────────────────────────────────────────────


async def test_a_failing_judge_keeps_every_topic_with_a_warning(caplog):
    taxi = FakeTaxi(["t1", "t2"])
    with caplog.at_level(logging.WARNING, logger="agents.sorbobot.topics"):
        selection = await finder(taxi, FakeToolbox(topics={"t1", "t2"}), FakeTopicJudge(None)).select(TOPIC)
    assert [t.uid for t in selection.kept] == ["t1", "t2"] and selection.judge_failed and not selection.relaxed
    assert any("judge failed" in record.message for record in caplog.records)


class SlowModel(ScriptedChatModel):
    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        await asyncio.sleep(0.5)
        return await super()._agenerate(messages, stop, run_manager, **kwargs)


async def test_a_judge_timeout_keeps_every_topic():
    judge = TopicJudge(SlowModel(responses=[AIMessage(content='{"scores": {"1": 0.1}}')], calls=[]), "p", 0.05)
    selection = await finder(FakeTaxi(["t1", "t2"]), FakeToolbox(topics={"t1", "t2"}), judge).select(TOPIC)
    assert [t.uid for t in selection.kept] == ["t1", "t2"] and selection.judge_failed


async def test_rejected_topics_fall_back_to_the_three_best_scored_above_the_fallback_threshold():
    taxi = FakeTaxi(["t1", "t2", "t3", "t4", "t5"])
    judge = FakeTopicJudge({1: 0.50, 2: 0.45, 3: 0.30, 4: 0.55, 5: 0.41})
    selection = await finder(taxi, FakeToolbox(topics={"t1", "t2", "t3", "t4", "t5"}), judge).select(TOPIC)
    assert selection.relaxed and [t.uid for t in selection.kept] == ["t1", "t2", "t4"]

    nothing = await finder(FakeTaxi(["t1"]), FakeToolbox(topics={"t1"}), FakeTopicJudge({1: 0.39})).select(TOPIC)
    assert nothing.kept == [] and not nothing.relaxed


async def test_relaxed_is_reported_by_the_expert_search():
    toolbox = FakeToolbox(topics={"t1", "t2"}, evidence=[evidence("a", "d1", "t1"), evidence("b", "d2", "t2")])
    settings = make_settings()
    search = ExpertSearch(TopicFinder(FakeTaxi(["t1", "t2"]), toolbox, FakeTopicJudge({1: 0.5, 2: 0.2}), settings),
                          toolbox, settings)
    result = await search.run(TOPIC)
    assert result["relaxed"] is True and [d["uid"] for d in result["domains"]] == ["t1"]


async def test_sibling_similarity_is_the_lowest_taxi_similarity_times_the_judge_score():
    toolbox = FakeToolbox(
        topics={"t1", "t2", "s1"}, siblings={"t1": ["s1"]}, totals={"a": 1, "b": 1},
        evidence=[evidence("a", "d1", "t1", 0.8, "2026"), evidence("b", "d2", "s1", 0.8, "2026")],
    )
    settings = make_settings(min_authors=3)
    judge = FakeTopicJudge({1: 0.9, 2: 0.9}, {1: 0.8})
    taxi = FakeTaxi(matches=[("t1", 0.90), ("t2", 0.85)])  # t2 has no evidence; the lowest similarity is 0.85
    result = await ExpertSearch(TopicFinder(taxi, toolbox, judge, settings), toolbox, settings).run(TOPIC)
    assert [d["uid"] for d in result["domains"]] == ["t1", "t2", "s1"]  # siblings after the direct topics
    scores = {e["person_uid"]: e["score"] for e in result["experts"]}
    ratio = (0.85 * 0.8 * 0.8) / (0.9 * 0.8)  # same totals: the share ratio equals the weight ratio
    assert scores == {"a": 100, "b": round(100 * ratio * ratio)}
