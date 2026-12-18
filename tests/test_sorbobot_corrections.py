import pytest

from agents.sorbobot.corrections import normalise_name, without_last_parentheses
from agents.sorbobot.domains import DomainExploration
from agents.sorbobot.experts import ExpertSearch
from agents.sorbobot.topics import TopicFinder
from tests.sorbobot_fakes import FakeTaxi, FakeToolbox, FakeTopicJudge, evidence, make_settings

TOPIC = "machine learning for medical imaging"


def topic_row(uid: str, name: str | None = None, kind: str = "Topic") -> dict:
    return {"uid": uid, "name": name or uid.upper(), "type": kind}


def search(taxi, toolbox, judge=None, **settings) -> ExpertSearch:
    values = make_settings(**({"judge_threshold": 0} if judge is None else {}), **settings)
    return ExpertSearch(TopicFinder(taxi, toolbox, judge, values), toolbox, values)


@pytest.mark.parametrize("raw, name", [
    ("Topic Modeling", "Topic Modeling"),
    ("  Topic   Modeling ", "Topic Modeling"),
    ("Physical Sciences [Domain] > Computer Science [Field] > AI [SubField] > Topic Modeling [Topic]", "Topic Modeling"),
    ("Topic Modeling [Topic]", "Topic Modeling"),
    ("Topic Modeling (Artificial Intelligence)", "Topic Modeling (Artificial Intelligence)"),
    ("#2 Topic Modeling (Artificial Intelligence) -> 12 publications", "Topic Modeling (Artificial Intelligence)"),
    ("#3", ""),
])
def test_names_are_normalised(raw, name):
    assert normalise_name(raw) == name


def test_the_last_parenthesised_block_is_removed_for_the_retry():
    assert without_last_parentheses("Topic Modeling (Artificial Intelligence)") == "Topic Modeling"
    assert without_last_parentheses("Logic, Reasoning, and Knowledge") == "Logic, Reasoning, and Knowledge"


async def test_excluded_domains_are_removed_with_their_evidence():
    toolbox = FakeToolbox(
        topics={"t1", "t2", "t3"},
        names={"T2": [topic_row("t2")]},
        evidence=[evidence("a", "d1", "t1"), evidence("b", "d2", "t2"), evidence("c", "d3", "t3")],
    )
    taxi = FakeTaxi(["t1", "t2", "t3"])
    result = await search(taxi, toolbox).run(TOPIC, exclude_domains=["#2 T2 (Sub) -> 2 publications"])
    assert [d["uid"] for d in result["domains"]] == ["t1", "t3"]
    assert sorted(e["person_uid"] for e in result["experts"]) == ["a", "c"]
    assert result["excluded"] == ["T2"] and "unresolved" not in result
    assert taxi.queries == [TOPIC]  # no taxi fallback for an exclusion


async def test_an_unknown_exclusion_is_unresolved_without_suggestions():
    toolbox = FakeToolbox(topics={"t1"}, evidence=[evidence("a", "d1", "t1")])
    taxi = FakeTaxi(["t1"])
    result = await search(taxi, toolbox).run(TOPIC, exclude_domains=["Nothing Like It", "#4"])
    assert result["unresolved"] == ["#4", "Nothing Like It"] and "candidates" not in result
    assert taxi.queries == [TOPIC]


async def test_included_domains_skip_the_judge_and_take_the_lowest_taxi_similarity():
    toolbox = FakeToolbox(
        topics={"t1", "t2", "t9"}, totals={"a": 1, "b": 1},
        names={"Topic Nine": [topic_row("sf", "Sub", "SubField"), topic_row("t9", "Topic Nine")]},
        evidence=[evidence("a", "d1", "t1", 0.8, "2026"), evidence("b", "d9", "t9", 0.8, "2026")],
    )
    judge = FakeTopicJudge({1: 0.9, 2: 0.9})
    taxi = FakeTaxi(matches=[("t1", 0.9), ("t2", 0.85)])
    result = await search(taxi, toolbox, judge).run(TOPIC, include_domains=["Topic Nine (Sub)"])
    assert len(judge.calls) == 1 and len(judge.calls[0][1]) == 2  # t9 was not judged
    assert [d["uid"] for d in result["domains"]] == ["t1", "t2", "t9"] and result["included"] == ["Topic Nine"]
    scores = {e["person_uid"]: e["score"] for e in result["experts"]}
    assert scores == {"a": 100, "b": round(100 * (0.85 / 0.9) ** 2)}


async def test_unknown_inclusions_get_candidates_and_nothing_is_added():
    toolbox = FakeToolbox(
        topics={"t1", "c1", "c2", "c3", "c4"}, counts={"c4": 0},
        evidence=[evidence("a", "d1", "t1")],
    )
    taxi = FakeTaxi(["t1"], by_text={"Research domain: Robotics": [("c1", 0.55), ("c2", 0.71), ("c3", 0.60),
                                                                     ("c4", 0.90), ("c5", 0.49)],
                                    "Research domain: Unheard Of": []})
    result = await search(taxi, toolbox, name_candidates=2).run(TOPIC, include_domains=["Robotics", "Unheard Of"])
    assert result["candidates"] == [{"asked": "Robotics", "options": [
        {"name": "C2", "label": "C2 (Sub)", "similarity": 0.71, "nb_publications": 2},
        {"name": "C3", "label": "C3 (Sub)", "similarity": 0.6, "nb_publications": 2},
    ]}]  # c4 has no publication, c5 is under the name threshold
    assert result["unresolved"] == ["Unheard Of"] and "included" not in result
    assert [d["uid"] for d in result["domains"]] == ["t1"]  # nothing added without the user's choice
    assert "Research domain: Robotics" in taxi.queries
    assert taxi.thresholds[taxi.queries.index("Research domain: Robotics")] == 0.5


async def test_a_long_unknown_name_is_sent_to_taxi_as_it_is():
    long_name = "Reinforcement learning for robotic manipulation"
    toolbox = FakeToolbox(topics={"t1", "c1"}, evidence=[evidence("a", "d1", "t1")])
    taxi = FakeTaxi(["t1"], by_text={long_name: [("c1", 0.7)]})
    result = await search(taxi, toolbox).run(TOPIC, include_domains=[long_name])
    assert result["candidates"][0]["options"][0]["name"] == "C1"


async def test_the_chosen_option_is_included_on_the_next_call():
    toolbox = FakeToolbox(topics={"t1", "c2"}, names={"C2": [topic_row("c2")]},
                          evidence=[evidence("a", "d1", "t1"), evidence("b", "d2", "c2")])
    result = await search(FakeTaxi(["t1"]), toolbox).run(TOPIC, include_domains=["C2"])
    assert result["included"] == ["C2"] and [d["uid"] for d in result["domains"]] == ["t1", "c2"]
    assert "candidates" not in result


async def test_explore_domains_offers_candidates_for_unknown_names():
    toolbox = FakeToolbox(topics={"t1", "c1"}, names={"T1": [topic_row("t1")]})
    taxi = FakeTaxi(by_text={"Research domain: Robotics": [("c1", 0.66)]})
    values = make_settings(judge_threshold=0)
    exploration = DomainExploration(TopicFinder(taxi, toolbox, None, values), toolbox, values)
    result = await exploration.run(None, ["Science [Domain] > T1 [Topic]", "Robotics"])
    assert [d["uid"] for d in result["domains"]] == ["t1"]
    assert result["candidates"] == [{"asked": "Robotics", "options": [
        {"name": "C1", "label": "C1 (Sub)", "similarity": 0.66, "nb_publications": 2}]}]
    only_unknown = await exploration.run(None, ["Robotics"])
    assert only_unknown["domains"] == [] and "hint" not in only_unknown and only_unknown["candidates"]
