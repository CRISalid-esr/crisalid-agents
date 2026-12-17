import logging

from agents.sorbobot.experts import ExpertSearch
from agents.sorbobot.semantic import PSEUDO_DOMAIN_NAME, PSEUDO_DOMAIN_UID, SemanticSearch
from agents.sorbobot.toolbox import GraphUnavailableError
from agents.sorbobot.topics import TopicFinder
from agents.sorbobot.weighting import parse_weighting
from tests.sorbobot_fakes import FakeEmbedder, FakeTaxi, FakeToolbox, evidence, make_settings, theme_document

TOPIC = "machine learning for medical imaging"


def search(toolbox, taxi=None, embedder=None, semantic=True, **settings) -> ExpertSearch:
    values = make_settings(judge_threshold=0, **settings)
    finder = TopicFinder(taxi or FakeTaxi(["t1"]), toolbox, None, values)
    channel = SemanticSearch(toolbox, values, embedder or FakeEmbedder()) if semantic else None
    return ExpertSearch(finder, toolbox, values, channel)


async def test_close_documents_form_a_pseudo_domain_shown_last():
    toolbox = FakeToolbox(
        topics={"t1"}, evidence=[evidence("alice", "d1", "t1", 0.9, "2025")],
        theme_documents=[theme_document("d7", 0.90, "carol", "dan"), theme_document("d8", 0.81, "erin")],
    )
    embedder = FakeEmbedder()
    result = await search(toolbox, embedder=embedder, show_max_domains=1).run(TOPIC)
    assert embedder.texts == [TOPIC]
    assert toolbox.roles["publications_by_theme"] == ["aut,ctb"]
    assert ("publications_by_theme", TOPIC, 50) in toolbox.calls
    # Shown after the domain cap, with its own tag; d8 is under the minimum score.
    assert [(d["tag"], d["name"]) for d in result["domains"]] == [("#1", "T1"), ("#2", PSEUDO_DOMAIN_NAME)]
    pseudo = result["domains"][1]
    assert pseudo["semantic"] is True and pseudo["nb_publications"] == 1 and "uid" not in pseudo
    tags = {e["person_uid"]: e["tags"] for e in result["experts"]}
    assert tags == {"alice": ["#1"], "carol": ["#2"], "dan": ["#2"]}


async def test_a_document_found_both_ways_counts_once():
    toolbox = FakeToolbox(
        topics={"t1"}, totals={"alice": 1},
        evidence=[evidence("alice", "d1", "t1", 0.9, "2025", title="Deep Imaging")],
        theme_documents=[theme_document("d1-copy", 0.95, "alice", title="Deep imaging (preprint)")],
    )
    result = await search(toolbox).run(TOPIC)
    alice = result["experts"][0]
    assert alice["nb_publications_on_topic"] == 1 and alice["tags"] == ["#1", "#2"]


async def test_experts_found_only_by_the_semantic_search_are_shown():
    toolbox = FakeToolbox(topics={"t1"}, theme_documents=[theme_document("d7", 0.9, "carol")])
    result = await search(toolbox).run(TOPIC)
    assert "hint" not in result and [e["person_uid"] for e in result["experts"]] == ["carol"]
    assert [d["name"] for d in result["domains"]] == ["T1", PSEUDO_DOMAIN_NAME]
    no_topic = await search(toolbox, taxi=FakeTaxi([])).run(TOPIC)
    assert [e["person_uid"] for e in no_topic["experts"]] == ["carol"]
    assert [d["name"] for d in no_topic["domains"]] == [PSEUDO_DOMAIN_NAME]


async def test_embedding_and_tool_failures_are_silent(caplog):
    toolbox = FakeToolbox(topics={"t1"}, evidence=[evidence("alice", "d1", "t1")],
                          theme_documents=[theme_document("d7", 0.9, "carol")])
    with caplog.at_level(logging.WARNING, logger="agents.sorbobot.semantic"):
        result = await search(toolbox, embedder=FakeEmbedder(fail=True)).run(TOPIC)
    assert [e["person_uid"] for e in result["experts"]] == ["alice"] and "error" not in result
    assert any("Semantic search skipped" in r.message for r in caplog.records)

    broken = FakeToolbox(topics={"t1"}, evidence=[evidence("alice", "d1", "t1")],
                         theme_error=GraphUnavailableError("publications-by-theme failed"))
    result = await search(broken).run(TOPIC)
    assert [e["person_uid"] for e in result["experts"]] == ["alice"] and "error" not in result


async def test_disabled_channel_and_excluded_pseudo_domain():
    toolbox = FakeToolbox(topics={"t1"}, evidence=[evidence("alice", "d1", "t1")],
                          theme_documents=[theme_document("d7", 0.9, "carol")])
    result = await search(toolbox, semantic=False).run(TOPIC)
    assert [e["person_uid"] for e in result["experts"]] == ["alice"]
    assert not any(call[0] == "publications_by_theme" for call in toolbox.calls)
    excluded = await search(toolbox).run(TOPIC, exclude_domains=[f"#2 {PSEUDO_DOMAIN_NAME}"])
    assert [e["person_uid"] for e in excluded["experts"]] == ["alice"]
    assert excluded["excluded"] == [PSEUDO_DOMAIN_NAME]


async def test_semantic_rows_use_the_query_similarity_and_the_document_score():
    toolbox = FakeToolbox(theme_documents=[theme_document("d7", 0.9, "carol"), theme_document("d8", 0.8, "dan")])
    rows = await SemanticSearch(toolbox, make_settings(semantic_min_score=0.85), FakeEmbedder()).evidence(TOPIC)
    assert [(r.person_uid, r.topic_uid, r.similarity, r.doc_type) for r in rows] == [
        ("carol", PSEUDO_DOMAIN_UID, 0.9, None),
    ]


def conference_weighting():
    return parse_weighting(type_weights={"conference": 3}, default_method="weighted_relevance", current_year=2026)


async def test_a_type_weighting_types_the_documents_found_only_by_the_semantic_search():
    toolbox = FakeToolbox(
        topics={"t1"}, totals={"alice": 2, "carol": 1},
        evidence=[evidence("alice", "d1", "t1", 0.9, "2024", doc_type="JournalArticle")],
        theme_documents=[theme_document("d1", 0.95, "alice"), theme_document("d7", 0.9, "carol")],
        document_types={"d1": "JournalArticle", "d7": "ConferenceArticle"},
    )
    plain = await search(toolbox).run(TOPIC)
    assert not any(call[0] == "get_document_types" for call in toolbox.calls)
    weighted = await search(toolbox).run(TOPIC, weighting=conference_weighting())
    assert [call for call in toolbox.calls if call[0] == "get_document_types"] == [("get_document_types", ["d7"])]
    scores = {e["person_uid"]: e["score"] for e in plain["experts"]}
    weighted_scores = {e["person_uid"]: e["score"] for e in weighted["experts"]}
    assert weighted_scores["carol"] > scores["carol"]


async def test_documents_without_a_known_type_stay_other():
    toolbox = FakeToolbox(topics={"t1"}, theme_documents=[theme_document("d7", 0.9, "carol")])
    result = await search(toolbox).run(TOPIC, weighting=conference_weighting())
    assert [e["person_uid"] for e in result["experts"]] == ["carol"]
