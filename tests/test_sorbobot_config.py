import pytest

from agents.sorbobot.config import ConfigurationError, SorbobotSettings


def test_defaults_from_a_minimal_environment():
    settings = SorbobotSettings.from_env({"CRISALID_TAXI_URL": "http://taxi:8000/"})
    assert settings.taxi_url == "http://taxi:8000/"
    assert settings.toolset == "sorbobot" and settings.toolbox_url is None
    assert (settings.taxi_timeout_seconds, settings.toolbox_timeout_seconds, settings.judge_timeout_seconds) == (15, 30, 45)
    assert (settings.taxi_max_topics, settings.taxi_min_query_chars) == (100, 25)
    assert (settings.semantic_floor, settings.semantic_margin, settings.max_facets) == (0.45, 0.08, 3)
    assert (settings.judge_seed, settings.judge_fallback_threshold) == (0, 0.4)
    assert settings.semantic_channel is True
    assert (settings.semantic_max_documents, settings.semantic_min_score, settings.semantic_query_similarity) == (50, 0.82, 0.6)
    assert (settings.name_match_threshold, settings.name_candidates) == (0.5, 3)
    assert (settings.min_expert_score, settings.homonym_ratio, settings.max_answer_tokens) == (1, 0.8, 2000)
    assert (settings.max_search_topics, settings.topic_link_threshold, settings.judge_threshold) == (20, 0.57, 0.6)
    assert (settings.min_authors, settings.max_judged_siblings, settings.ranking_method) == (2, 100, "weighted_relevance")
    assert (settings.show_max_authors, settings.show_max_domains) == (10, 5)
    assert (settings.show_max_person_publications, settings.profile_max_publications, settings.explore_max_domains) == (20, 20, 10)
    assert settings.max_message_chars == 1000
    assert settings.topic_sources == "crisalid"
    assert settings.supported_languages == ("en", "fr") and settings.default_language == "en"
    assert settings.judges_enabled


def test_values_are_read_and_converted():
    settings = SorbobotSettings.from_env({
        "CRISALID_TAXI_URL": "http://taxi", "CRISALID_MCP_TOOLBOX_URL": "http://toolbox:5000",
        "SORBOBOT_JUDGE_THRESHOLD": "0", "SORBOBOT_MIN_AUTHORS": "3", "SORBOBOT_RANKING_METHOD": "count",
        "SORBOBOT_SUPPORTED_LANGUAGES": "FR, en", "SORBOBOT_DEFAULT_LANGUAGE": "fr", "SORBOBOT_TAXI_TIMEOUT_SECONDS": "2.5",
        "SORBOBOT_TOPIC_SOURCES": " crisalid ,openalex, ",
    })
    assert settings.toolbox_url == "http://toolbox:5000"
    assert not settings.judges_enabled and settings.min_authors == 3 and settings.ranking_method == "count"
    assert settings.supported_languages == ("fr", "en") and settings.default_language == "fr"
    assert settings.taxi_timeout_seconds == 2.5
    assert settings.topic_sources == "crisalid,openalex"


def test_empty_topic_sources_keep_every_link_source():
    settings = SorbobotSettings.from_env({"CRISALID_TAXI_URL": "http://taxi", "SORBOBOT_TOPIC_SOURCES": ""})
    assert settings.topic_sources == ""


def test_the_agent_specific_toolbox_url_wins():
    settings = SorbobotSettings.from_env({
        "CRISALID_TAXI_URL": "http://taxi", "CRISALID_MCP_TOOLBOX_URL": "http://shared", "SORBOBOT_MCP_TOOLBOX_URL": "http://mine",
    })
    assert settings.toolbox_url == "http://mine"


@pytest.mark.parametrize("env, message", [
    ({}, "CRISALID_TAXI_URL"),
    ({"SORBOBOT_MIN_AUTHORS": "two"}, "SORBOBOT_MIN_AUTHORS must be an integer"),
    ({"SORBOBOT_JUDGE_THRESHOLD": "high"}, "SORBOBOT_JUDGE_THRESHOLD must be a number"),
    ({"SORBOBOT_JUDGE_THRESHOLD": "1.5"}, "between 0 and 1"),
    ({"SORBOBOT_SHOW_MAX_AUTHORS": "0"}, "must be > 0"),
    ({"SORBOBOT_RANKING_METHOD": "random"}, "SORBOBOT_RANKING_METHOD"),
    ({"SORBOBOT_DEFAULT_LANGUAGE": "de"}, "SORBOBOT_DEFAULT_LANGUAGE"),
    ({"SORBOBOT_SUPPORTED_LANGUAGES": " , "}, "SORBOBOT_SUPPORTED_LANGUAGES"),
])
def test_invalid_values_are_deployment_errors(env, message):
    base = {"CRISALID_TAXI_URL": "http://taxi"} if env else {}
    with pytest.raises(ConfigurationError, match=message):
        SorbobotSettings.from_env({**base, **env})


def test_new_settings_are_read():
    settings = SorbobotSettings.from_env({
        "CRISALID_TAXI_URL": "http://taxi", "SORBOBOT_SEMANTIC_FLOOR": "0.5", "SORBOBOT_SEMANTIC_MARGIN": "0.1",
        "SORBOBOT_MAX_FACETS": "2", "SORBOBOT_JUDGE_SEED": "42", "SORBOBOT_JUDGE_FALLBACK_THRESHOLD": "0.3",
        "SORBOBOT_SEMANTIC_CHANNEL": "false", "SORBOBOT_SEMANTIC_MAX_DOCUMENTS": "20",
        "SORBOBOT_SEMANTIC_MIN_SCORE": "0.9", "SORBOBOT_SEMANTIC_QUERY_SIMILARITY": "0.5",
        "SORBOBOT_NAME_MATCH_THRESHOLD": "0.6", "SORBOBOT_NAME_CANDIDATES": "10", "SORBOBOT_MIN_EXPERT_SCORE": "5",
        "SORBOBOT_HOMONYM_RATIO": "0.9", "SORBOBOT_MAX_ANSWER_TOKENS": "500", "SORBOBOT_JUDGE_TIMEOUT_SECONDS": "10",
    })
    assert (settings.semantic_floor, settings.semantic_margin, settings.max_facets) == (0.5, 0.1, 2)
    assert (settings.judge_seed, settings.judge_fallback_threshold, settings.judge_timeout_seconds) == (42, 0.3, 10)
    assert settings.semantic_channel is False
    assert (settings.semantic_max_documents, settings.semantic_min_score, settings.semantic_query_similarity) == (20, 0.9, 0.5)
    assert (settings.name_match_threshold, settings.name_candidates) == (0.6, 10)
    assert (settings.min_expert_score, settings.homonym_ratio, settings.max_answer_tokens) == (5, 0.9, 500)


def test_an_empty_judge_seed_sends_no_seed():
    assert SorbobotSettings.from_env({"CRISALID_TAXI_URL": "http://taxi", "SORBOBOT_JUDGE_SEED": ""}).judge_seed is None
    assert SorbobotSettings.from_env({"CRISALID_TAXI_URL": "http://taxi", "SORBOBOT_SEMANTIC_CHANNEL": "TRUE"}).semantic_channel


@pytest.mark.parametrize("env, message", [
    ({"SORBOBOT_SEMANTIC_FLOOR": "1.2"}, "SORBOBOT_SEMANTIC_FLOOR must be between 0 and 1"),
    ({"SORBOBOT_SEMANTIC_MARGIN": "-0.1"}, "SORBOBOT_SEMANTIC_MARGIN must be between 0 and 1"),
    ({"SORBOBOT_MAX_FACETS": "0"}, "SORBOBOT_MAX_FACETS must be > 0"),
    ({"SORBOBOT_JUDGE_SEED": "abc"}, "SORBOBOT_JUDGE_SEED must be an integer"),
    ({"SORBOBOT_JUDGE_FALLBACK_THRESHOLD": "2"}, "SORBOBOT_JUDGE_FALLBACK_THRESHOLD"),
    ({"SORBOBOT_SEMANTIC_CHANNEL": "maybe"}, "SORBOBOT_SEMANTIC_CHANNEL must be true or false"),
    ({"SORBOBOT_SEMANTIC_MAX_DOCUMENTS": "0"}, "SORBOBOT_SEMANTIC_MAX_DOCUMENTS must be > 0"),
    ({"SORBOBOT_SEMANTIC_MIN_SCORE": "1.5"}, "SORBOBOT_SEMANTIC_MIN_SCORE"),
    ({"SORBOBOT_SEMANTIC_QUERY_SIMILARITY": "-1"}, "SORBOBOT_SEMANTIC_QUERY_SIMILARITY"),
    ({"SORBOBOT_NAME_MATCH_THRESHOLD": "3"}, "SORBOBOT_NAME_MATCH_THRESHOLD"),
    ({"SORBOBOT_NAME_CANDIDATES": "0"}, "SORBOBOT_NAME_CANDIDATES must be between 1 and 10"),
    ({"SORBOBOT_NAME_CANDIDATES": "11"}, "SORBOBOT_NAME_CANDIDATES must be between 1 and 10"),
    ({"SORBOBOT_MIN_EXPERT_SCORE": "-1"}, "SORBOBOT_MIN_EXPERT_SCORE"),
    ({"SORBOBOT_HOMONYM_RATIO": "1.1"}, "SORBOBOT_HOMONYM_RATIO"),
    ({"SORBOBOT_MAX_ANSWER_TOKENS": "0"}, "SORBOBOT_MAX_ANSWER_TOKENS must be > 0"),
])
def test_new_settings_are_validated(env, message):
    with pytest.raises(ConfigurationError, match=message):
        SorbobotSettings.from_env({"CRISALID_TAXI_URL": "http://taxi", **env})
