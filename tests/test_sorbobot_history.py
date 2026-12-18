import json

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.utils.function_calling import convert_to_openai_tool

from agents.sorbobot.agent import create_agent
from agents.sorbobot.domains import DomainExploration
from agents.sorbobot.experts import ExpertSearch
from agents.sorbobot.history import conversation_language, previous_search
from agents.sorbobot.i18n import LOCALES_DIR, Translator
from agents.sorbobot.researchers import ResearcherSearch
from agents.sorbobot.tools import build_tools
from agents.sorbobot.topics import TopicFinder
from common.agent import ToolResult
from common.tool_rendering import tool_result_block
from tests.fake_llm import ScriptedChatModel, tool_call_message
from tests.sorbobot_fakes import FakeEmbedder, FakeTaxi, FakeToolbox, evidence, make_settings

TOPIC = "machine learning for medical imaging"
OTHER = "pension systems in the European Union"


def tool_message(result: dict, name: str = "find_domain_experts", call_id: str = "c1") -> ToolMessage:
    return ToolMessage(content=json.dumps(result), tool_call_id=call_id, name=name)


def openwebui_turn(result: dict, args: dict, name: str = "find_domain_experts") -> AIMessage:
    """An assistant message as OpenWebUI replays it: the tool block, then the answer."""
    block = tool_result_block(ToolResult(id="x", name=name, args=args, result=json.dumps(result)))
    return AIMessage(content="\n\n" + block + "Here are the experts.")


# ── previous_search ──────────────────────────────────────────────────


def test_previous_search_reads_tool_messages():
    messages = [HumanMessage(content="q"), tool_message({"topic": TOPIC, "facets": ["a facet"], "experts": []})]
    assert previous_search(messages) == {"topic": TOPIC, "facets": ["a facet"]}
    assert previous_search([HumanMessage(content="hello")]) is None
    assert previous_search([tool_message({"topic": TOPIC}, name="explore_domains")]) is None


def test_previous_search_reads_openwebui_blocks():
    messages = [HumanMessage(content="Qui travaille sur l'imagerie ?"),
                openwebui_turn({"topic": TOPIC, "facets": ["imaging & <radiology>"], "experts": []},
                               {"topic": "llm wording", "language": "fr"}),
                HumanMessage(content="Enlève le #2")]
    assert previous_search(messages) == {"topic": TOPIC, "facets": ["imaging & <radiology>"]}


def test_previous_search_reads_truncated_openwebui_blocks():
    huge = {"topic": TOPIC, "facets": ["first facet", "second facet"],
            "experts": [{"name": "x" * 590, "n": i} for i in range(60)]}
    message = openwebui_turn(huge, {"topic": TOPIC})
    assert "[truncated" in message.content
    assert previous_search([message]) == {"topic": TOPIC, "facets": ["first facet", "second facet"]}


def test_the_last_search_wins_and_errors_are_skipped():
    messages = [
        openwebui_turn({"topic": OTHER, "facets": []}, {"topic": OTHER}),
        tool_message({"topic": TOPIC, "facets": [], "experts": []}, call_id="c2"),
        tool_message({"topic": "short", "hint": "topic_too_short", "min_chars": 25}, call_id="c3"),
        tool_message({"topic": TOPIC, "hint": "invalid_weighting", "parameter": "year_from"}, call_id="c4"),
        tool_message({"error": "taxi_unavailable", "language": "en"}, call_id="c5"),
        openwebui_turn({"topic": "x", "hint": "topic_too_short"}, {"topic": "x"}),
    ]
    assert previous_search(messages) == {"topic": TOPIC, "facets": []}


def test_a_follow_up_result_is_itself_a_previous_search():
    messages = [
        openwebui_turn({"topic": TOPIC, "facets": ["f"]}, {"topic": TOPIC}),
        openwebui_turn({"topic": TOPIC, "facets": ["f"], "topic_reused": True, "excluded": ["T2"]},
                       {"topic": "shortened", "exclude_domains": ["T2"]}),
    ]
    assert previous_search(messages) == {"topic": TOPIC, "facets": ["f"]}


def test_unreadable_results_fall_back_on_the_arguments():
    block = ('<details type="tool_calls" done="true" id="x" name="find_domain_experts" '
             'arguments="{&quot;topic&quot;: &quot;' + TOPIC + '&quot;}">\n<summary>Tool Executed</summary>\n'
             'garbage\n</details>\n')
    assert previous_search([AIMessage(content=block)]) == {"topic": TOPIC, "facets": []}


def test_conversation_language():
    assert conversation_language([openwebui_turn({"topic": TOPIC, "language": "fr"}, {})]) == "fr"
    assert conversation_language([HumanMessage(content="hi")]) is None


# ── the tool ─────────────────────────────────────────────────────────


def expert_tool(taxi=None, toolbox=None):
    values = make_settings(judge_threshold=0)
    taxi = taxi or FakeTaxi(["t1"])
    toolbox = toolbox or FakeToolbox(topics={"t1"}, evidence=[evidence("a", "d1", "t1")])
    finder = TopicFinder(taxi, toolbox, None, values)
    translator = Translator.load(LOCALES_DIR, values.default_language, values.supported_languages)
    tools = build_tools(ExpertSearch(finder, toolbox, values), ResearcherSearch(toolbox, None, values),
                        DomainExploration(finder, toolbox, values), translator, values)
    return tools[0], taxi


async def call(tool, state_messages, **args) -> dict:
    return json.loads(await tool.ainvoke({**args, "state": {"messages": state_messages}}))


def test_the_state_parameter_is_hidden_from_the_llm():
    tool, _ = expert_tool()
    assert "state" not in tool.args
    assert "state" not in convert_to_openai_tool(tool)["function"]["parameters"]["properties"]


async def test_a_follow_up_call_reuses_the_previous_topic_and_facets():
    tool, taxi = expert_tool()
    history = [openwebui_turn({"topic": TOPIC, "facets": ["medical image analysis methods"]}, {"topic": TOPIC})]
    result = await call(tool, history, topic="imaging", year_from=2015, language="en")
    assert result["topic"] == TOPIC and result["topic_reused"] is True and "hint" not in result
    assert result["facets"] == ["medical image analysis methods"]
    assert taxi.queries[:1] == [TOPIC] and "imaging" not in taxi.queries


async def test_a_plain_call_or_a_new_search_uses_the_llm_topic():
    tool, taxi = expert_tool()
    history = [tool_message({"topic": TOPIC, "facets": []})]
    plain = await call(tool, history, topic=OTHER, language="en")
    assert plain["topic"] == OTHER and "topic_reused" not in plain
    new = await call(tool, history, topic=OTHER, exclude_domains=["T1"], new_search=True, language="en")
    assert new["topic"] == OTHER and "topic_reused" not in new


async def test_default_weighting_values_do_not_make_a_follow_up():
    tool, _ = expert_tool()
    history = [tool_message({"topic": TOPIC, "facets": []})]
    plain = await call(tool, history, topic=OTHER, ranking_method="weighted_relevance", recency_half_life=5,
                       period_weights=[], type_weights={}, language="en")
    assert plain["topic"] == OTHER and "topic_reused" not in plain
    weighted = await call(tool, history, topic=OTHER, type_weights={"article": 2}, language="en")
    assert weighted["topic"] == TOPIC and weighted["topic_reused"] is True


async def test_a_follow_up_without_previous_search_uses_the_llm_topic():
    tool, _ = expert_tool()
    result = await call(tool, [HumanMessage(content="q")], topic=TOPIC, recency_half_life=0, language="en")
    assert result["topic"] == TOPIC and "topic_reused" not in result
    assert result["weighting"]["changed"] == ["recency_half_life"]


async def test_invalid_weighting_names_the_parameter():
    tool, _ = expert_tool()
    result = await call(tool, [], topic=TOPIC, type_weights={"article": 12}, language="fr")
    assert result["hint"] == "invalid_weighting" and result["parameter"] == "type_weights"
    assert result["language"] == "fr"


def test_the_state_is_injected_by_the_graph():
    """Two turns through the agent: the follow-up call sends a shortened topic, the search uses the previous one."""
    llm = ScriptedChatModel(responses=[
        tool_call_message("find_domain_experts", {"topic": "imaging", "exclude_domains": ["T2"], "language": "en"}),
        AIMessage(content="Updated list."),
    ], calls=[])
    taxi = FakeTaxi(["t1", "t2"])
    toolbox = FakeToolbox(topics={"t1", "t2"}, names={"T2": [{"uid": "t2", "name": "T2", "type": "Topic"}]},
                          evidence=[evidence("a", "d1", "t1"), evidence("b", "d2", "t2")])
    agent = create_agent(llm=llm, settings=make_settings(judge_threshold=0), taxi=taxi, toolbox=toolbox,
                         embedder=FakeEmbedder())
    history = [HumanMessage(content="Who works on imaging?"),
               openwebui_turn({"topic": TOPIC, "facets": []}, {"topic": TOPIC}),
               HumanMessage(content="Remove T2")]
    events = list(agent.stream(history))
    result = json.loads(next(e for e in events if isinstance(e, ToolResult)).result)
    assert result["topic"] == TOPIC and result["topic_reused"] is True and result["excluded"] == ["T2"]
    assert [d["uid"] for d in result["domains"]] == ["t1"]
