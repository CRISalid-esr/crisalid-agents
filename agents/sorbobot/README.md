# Sorbobot

Answers questions about the research expertise of an institution's researchers, read from the CRISalid knowledge
graph: the experts of a research theme (ranked, with a score out of 100), the expertise of a named researcher, a
summary of their work, and the meaning of the OpenAlex research domains returned. Specification:
`specs/22-sorbobot-implementation/prompt.md`, completed by `specs/sorbobot-improvements/prompt.md`.

## How it works

The graph is the ReAct loop of the framework (`agent → tools → agent`). The LLM only sees four business tools; each
runs a deterministic search in Python over crisalid-taxi (text → OpenAlex topics) and the `sorbobot` MCP toolset, and
answers JSON that the LLM turns into the answer. The LLM never writes Cypher and never calls the MCP tools itself.

| Tool | Module | MCP tools |
|---|---|---|
| `find_domain_experts(topic, facets, exclude_domains, include_domains, year_from, year_to, period_weights, recency_half_life, type_weights, ranking_method, new_search, language)` | `experts.py`: taxi topics of the theme and of each facet (relative threshold) → documented topics → topic judge → corrections (excluded / included domains) → evidence rows → siblings when too few researchers; in parallel, the semantic search on titles and abstracts (`semantic.py`); weighting (`weighting.py`) → ranking | `get-concepts-by-uid`, `get-concept-hierarchy`, `search-concept-by-name`, `list-concept-expert-evidence`, `list-concept-siblings`, `get-person-publication-counts`, `publications-by-theme` |
| `get_person_expertise(person_name, language)` | `researchers.py`: first internal researcher of that name (homonyms: `ambiguous_person`; `me`: the signed-in user) → top domains → authored publications (`aut`, `ctb`) | `search-person-by-name`, `get-current-person`, `list-person-research-concepts`, `get-concepts-by-uid`, `get-concept-hierarchy`, `list-person-top-documents` |
| `get_researcher_profile(person_name, question, language)` | `researchers.py`: same, roles `aut`, `ctb`, `ths`, `spk`, publication judge, abstracts and keywords, numbered references | the same plus `list-document-summaries` |
| `explore_domains(topic \| domain_names, facets, language)` | `domains.py`: taxi topics → documented → judged, or displayed names resolved to topics (taxi suggestions for an unknown name) | `search-concept-by-name`, `get-concepts-by-uid`, `get-concept-hierarchy` |

Every call of `find_domain_experts` runs the whole search again, without state. A call that carries a correction or a
weighting is a follow-up: the tool reads the graph state (`InjectedState`, hidden from the LLM) and reuses the
`topic` and `facets` of the last expert search of the conversation (`history.py`, which reads both `ToolMessage`s and
the `<details type="tool_calls">` blocks OpenWebUI replays), unless `new_search` is true. Unknown domain names to
include or explore are never chosen by the tool: up to `SORBOBOT_NAME_CANDIDATES` taxi suggestions are returned as
`candidates` for the user to choose from.

The LLM detects the answer language and passes it as the `language` parameter of every tool call. The `agent` node
handles, without calling the LLM, the empty or too long messages, the technical errors returned by the tools
(`taxi_unavailable`, `graph_unavailable`) and the failures of the LLM itself, with the messages of
`locales/<lang>.json`. Functional hints (`topic_too_short`, `no_topic`, `no_document`, `no_expert`,
`invalid_weighting`, `person_not_found`, `ambiguous_person`, `current_person_unknown`, `no_domain`) are explained by
the LLM.

Until a tool has been called in the turn, the model's answer is not streamed (LangGraph `nostream` tag): it is
checked first (`guard.py`). An answer with `[n]` references, expert scores or a tool block is asked again once with a
reminder, then replaced by `errors.unverified_answer`. The answering model is bound with `max_tokens`
(`SORBOBOT_MAX_ANSWER_TOKENS`); both judges with `temperature=0` and `seed` (`SORBOBOT_JUDGE_SEED`).

## Files

| File | Role |
|---|---|
| `agent.py` | `SorbobotAgent`: builds the components on the first message, the graph, the input control and the error messages |
| `tools.py` | The four tools, turning results, hints and technical errors into JSON |
| `experts.py`, `researchers.py`, `domains.py` | One module per search |
| `topics.py` | Steps shared by the expert search and the exploration: relative selection of the taxi topics per text, facets, documented topics, judged topics and their fallbacks |
| `corrections.py` | Domain names given by the LLM: normalisation, exact resolution, taxi suggestions |
| `semantic.py` | Semantic search on titles and abstracts, pseudo-domain "Publications close to the subject" |
| `weighting.py` | Period filter, period and type weights, recency half-life, validation (pure functions) |
| `ranking.py` | Ranking of the researchers (`weighted_relevance`, `count`), pure functions |
| `history.py` | `previous_search(messages)`: the theme of the last expert search of the conversation |
| `guard.py` | Check of the answers written before any tool call |
| `judges.py` | LLM judges of topics and publications, tolerant parsing of their scores |
| `taxi.py`, `toolbox.py` | Clients of crisalid-taxi and of the MCP toolset (one toolbox client per event loop) |
| `i18n.py`, `locales/` | Predefined messages shown as they are, one JSON catalogue per language |
| `config.py`, `models.py` | Settings read from the environment, rows and helpers |
| `system_prompt.md`, `topic_judge_prompt.md`, `publication_judge_prompt.md` | Prompts |

## Configuration

Read from the environment on the first message; an invalid value is a deployment error.

| Variable | Default | Purpose |
|---|---|---|
| `CRISALID_TAXI_URL` | **required** | crisalid-taxi base URL |
| `SORBOBOT_MCP_TOOLBOX_URL` / `SORBOBOT_MCP_TOOLBOX_TOOLSET` | `CRISALID_MCP_TOOLBOX_URL` / `sorbobot` | MCP Toolbox |
| `KEYCLOAK_*` | – | authentication to the toolbox (see below) |
| `EMBEDDING_*` | – | embedding service of the semantic search (`common/embedding.py`) |
| `SORBOBOT_TAXI_TIMEOUT_SECONDS`, `SORBOBOT_TOOLBOX_TIMEOUT_SECONDS`, `SORBOBOT_JUDGE_TIMEOUT_SECONDS` | 15, 30, 45 | timeouts |
| `SORBOBOT_TAXI_MAX_TOPICS`, `SORBOBOT_TAXI_MIN_QUERY_CHARS` | 100, 25 | taxi request |
| `SORBOBOT_SEMANTIC_FLOOR`, `SORBOBOT_SEMANTIC_MARGIN` | 0.45, 0.08 | taxi topics above the floor, kept when at least `max(floor, best − margin)` |
| `SORBOBOT_MAX_SEARCH_TOPICS`, `SORBOBOT_MAX_FACETS` | 20, 3 | topics kept (alternating between the theme and the facets), facets per question |
| `SORBOBOT_TOPIC_LINK_THRESHOLD` | 0.57 | minimum publication-to-topic similarity |
| `SORBOBOT_TOPIC_SOURCES` | `crisalid` | `HAS_TOPIC` link sources taken into account (comma-separated; empty keeps every source) |
| `SORBOBOT_JUDGE_THRESHOLD` | 0.6 | minimum judge score; `0` disables both judges |
| `SORBOBOT_JUDGE_SEED` | 0 | seed of the judges; empty sends none |
| `SORBOBOT_JUDGE_FALLBACK_THRESHOLD` | 0.4 | when the judge rejects every topic, the 3 best scored above it are kept (`relaxed`) |
| `SORBOBOT_MIN_AUTHORS`, `SORBOBOT_MAX_JUDGED_SIBLINGS` | 2, 100 | sibling widening |
| `SORBOBOT_RANKING_METHOD` | `weighted_relevance` | or `count`; a request may choose the other one |
| `SORBOBOT_SEMANTIC_CHANNEL` | `true` | semantic search on titles and abstracts (needs `publications-by-theme` in the toolset) |
| `SORBOBOT_SEMANTIC_MAX_DOCUMENTS`, `SORBOBOT_SEMANTIC_MIN_SCORE`, `SORBOBOT_SEMANTIC_QUERY_SIMILARITY` | 50, 0.82, 0.6 | documents asked, minimum score kept, similarity of the pseudo-domain to the question |
| `SORBOBOT_NAME_MATCH_THRESHOLD`, `SORBOBOT_NAME_CANDIDATES` | 0.5, 3 (1 to 10) | taxi suggestions for an unknown domain name |
| `SORBOBOT_MIN_EXPERT_SCORE` | 1 | experts whose rounded score is lower are hidden |
| `SORBOBOT_HOMONYM_RATIO` | 0.8 | a second candidate scored at least this ratio of the first, with another name, makes the name ambiguous |
| `SORBOBOT_SHOW_MAX_AUTHORS`, `SORBOBOT_SHOW_MAX_DOMAINS`, `SORBOBOT_SHOW_MAX_PERSON_PUBLICATIONS`, `SORBOBOT_PROFILE_MAX_PUBLICATIONS`, `SORBOBOT_EXPLORE_MAX_DOMAINS` | 10, 5, 20, 20, 10 | result sizes |
| `SORBOBOT_MAX_MESSAGE_CHARS`, `SORBOBOT_MAX_ANSWER_TOKENS` | 1000, 2000 | maximum length of a user message, of an answer |
| `SORBOBOT_SUPPORTED_LANGUAGES`, `SORBOBOT_DEFAULT_LANGUAGE` | `en,fr`, `en` | answer languages (each needs a catalogue in `locales/`) |

## Authentication

`tools-auth.yaml` of crisalid-ai-skills requires a Keycloak token on every tool. With `KEYCLOAK_ISSUER`,
`KEYCLOAK_CLIENT_ID` and `KEYCLOAK_CLIENT_SECRET`, `common/mcp_toolbox_client.py` sends a service-account token
(`client_credentials`): every search works, but the token carries no user, so `get-current-person` finds nobody and a
question about "me" answers `current_person_unknown`.

To answer about the signed-in user, the toolbox must receive the user's delegated token instead: the user's access
token exchanged for the toolbox audience (`crisalid-graph-mcp`, RFC 8693) by the client in front of the agent.
`get-current-person` then reads `preferred_username` from that token (the parameter is bound to the token, never
supplied by the caller) and resolves the person; Sorbobot only passes `person_name: "me"` through to it. Without auth
(`tools.yaml`, local development) the tool expects a `username` parameter that Sorbobot does not send, so "me" also
answers `current_person_unknown`.

## Run it

```bash
uv run uvicorn chat_api.main:app --port 9100             # chat API: POST /agents/sorbobot/chat
uv run pytest tests -k sorbobot                          # offline tests (fake LLM, taxi and toolbox)
```
