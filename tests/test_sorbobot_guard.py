import json

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from agents.sorbobot.agent import create_agent
from agents.sorbobot.guard import REMINDER, unverified
from agents.sorbobot.judges import judge_model
from common.agent import ToolCall, ToolResult
from tests.fake_llm import ScriptedChatModel, tool_call_message
from tests.sorbobot_fakes import FakeEmbedder, FakeTaxi, FakeToolbox, RecordingChatModel, evidence, make_settings

TOPIC = "machine learning for medical imaging"
UNVERIFIED_EN = "I could not check this answer against the CRISalid knowledge graph"


def run(responses, model=ScriptedChatModel, message="Who works on imaging?", **settings):
    llm = model(responses=responses, calls=[], **({"kwargs": []} if model is RecordingChatModel else {}))
    toolbox = FakeToolbox(topics={"t1"}, evidence=[evidence("alice", "d1", "t1"), evidence("bob", "d2", "t1")])
    agent = create_agent(llm=llm, settings=make_settings(**{"judge_threshold": 0, **settings}), taxi=FakeTaxi(["t1"]),
                         toolbox=toolbox, embedder=FakeEmbedder())
    events = list(agent.stream([HumanMessage(content=message)]))
    return events, llm


def text_of(events) -> str:
    return "".join(e for e in events if isinstance(e, str))


@pytest.mark.parametrize("answer", [
    "Alice Martin works on it [1].",
    "- **Alice Martin** (score 87) #1",
    "Alice a un score de 72 sur ce sujet.",
    "Alice: 87/100",
    '<details type="tool_calls" name="find_domain_experts">{}</details>',
    "&lt;details type=&quot;tool_calls&quot;",
])
def test_answers_that_look_like_tool_results_are_detected(answer):
    assert unverified(answer)


@pytest.mark.parametrize("answer", [
    "I can find the experts of a research theme, describe a researcher's expertise, or explain domains.",
    "A neural network is a model made of layers of connected units.",
    "Which researcher do you mean? Please give their full name.",
])
def test_ordinary_answers_are_not_flagged(answer):
    assert not unverified(answer)


def test_a_suspicious_answer_is_asked_again_and_the_draft_is_never_shown():
    events, llm = run([AIMessage(content="Alice Martin (score 91) works on imaging [1]."),
                       AIMessage(content="Let me search the knowledge graph first: could you confirm the subject?")])
    assert text_of(events) == "Let me search the knowledge graph first: could you confirm the subject?"
    assert "Alice" not in text_of(events) and len(llm.calls) == 2
    assert REMINDER in llm.calls[1][0].content and REMINDER not in llm.calls[0][0].content


def test_a_second_suspicious_answer_is_replaced():
    events, llm = run([AIMessage(content="Alice [1]."), AIMessage(content="Bob (score 80).")])
    assert text_of(events).startswith(UNVERIFIED_EN)
    assert "Alice" not in text_of(events) and "Bob" not in text_of(events) and len(llm.calls) == 2


def test_the_replacement_uses_the_conversation_language():
    llm = ScriptedChatModel(responses=[AIMessage(content="[1]"), AIMessage(content="[2]")], calls=[])
    agent = create_agent(llm=llm, settings=make_settings(judge_threshold=0), taxi=FakeTaxi(["t1"]),
                         toolbox=FakeToolbox(), embedder=FakeEmbedder())
    history = [HumanMessage(content="Qui ?"),
               AIMessage(content='<details type="tool_calls" name="find_domain_experts" arguments="{}">\n'
                                 '{&quot;topic&quot;: &quot;x&quot;, &quot;language&quot;: &quot;fr&quot;}\n</details>'),
               HumanMessage(content="Et Bob ?")]
    text = text_of(agent.stream(history))
    assert text.startswith("Je n'ai pas pu vérifier cette réponse")


def test_an_ordinary_answer_goes_through_once_without_leading_blank_lines():
    events, llm = run([AIMessage(content="\n\n   I can find experts, describe expertise or explain domains.")],
                      message="hello")
    assert text_of(events) == "I can find experts, describe expertise or explain domains." and len(llm.calls) == 1


def test_no_text_is_shown_before_a_tool_call_and_answers_after_a_tool_stream():
    call = tool_call_message("find_domain_experts", {"topic": TOPIC, "language": "en"})
    call.content = "Let me look this up."
    events, llm = run([call, AIMessage(content="Alice and Bob [1] work on it.")])
    assert isinstance(events[0], ToolCall) and isinstance(events[1], ToolResult)
    # After a tool call the answer is not checked: references are legitimate there.
    assert text_of(events) == "Alice and Bob [1] work on it." and len(llm.calls) == 2


def test_max_tokens_goes_to_the_answering_model_only_and_the_judges_are_deterministic():
    events, llm = run([
        tool_call_message("find_domain_experts", {"topic": TOPIC, "language": "en"}),
        AIMessage(content='{"scores": [{"id": 1, "score": 0.9}]}'),
        AIMessage(content="Here they are."),
    ], model=RecordingChatModel, judge_threshold=0.6, max_answer_tokens=1234)
    assert text_of(events) == "Here they are."
    answer_kwargs, judge_kwargs, final_kwargs = llm.kwargs
    assert answer_kwargs == final_kwargs == {"max_tokens": 1234}
    assert judge_kwargs == {"temperature": 0, "seed": 0}
    assert json.loads(next(e for e in events if isinstance(e, ToolResult)).result)["domains"][0]["uid"] == "t1"


async def test_judge_model_without_a_seed():
    llm = RecordingChatModel(responses=[AIMessage(content="{}"), AIMessage(content="{}")], calls=[], kwargs=[])
    await judge_model(llm, None).ainvoke("q")
    await judge_model(llm, 7).ainvoke("q")
    assert llm.kwargs == [{"temperature": 0}, {"temperature": 0, "seed": 7}]
