# Sorbobot — improvements

This spec changes Sorbobot as described in `specs/22-sorbobot-implementation/prompt.md`.

## 1. Goal

1. **Correct the list of domains.** After an answer, the user must be able to remove domains from the displayed list
   or add domains to it.
2. **Find the experts.** A search must no longer answer "no expert" when experts exist.
3. **Weight the score.** The user must be able to ask for a specific weighting by period and by document type.

The agent must also fix the following limitations:

- always call a tool before answering;
- never make up a result;
- keep the same theme from one turn to the next.

## 2. Branches and scope

- **`crisalid-ai-skills`**: create the `sorbobot-improvements` branch from `dev-main`.
- **`crisalid-agents`**: create the `sorbobot-improvements` branch from `22-sorbobot-implementation`.

In `crisalid-agents`, only change:

- `agents/sorbobot/`;
- the `tests/*sorbobot*` tests;
- `specs/22-sorbobot-implementation/prompt.md`;
- the Sorbobot lines of `.env.sample`.

Use `common/` and `chat_api/` without changing them.

## 3. crisalid-ai-skills: MCP tools

Apply the same changes to `mcp-toolbox/tools.yaml` and `mcp-toolbox/tools-auth.yaml`.

### 3.1 MCP tools to change

Change:

- **`list-concept-expert-evidence`**:
  - add the `roles` parameter;
  - add the `doc_type` column.
- **`get-person-publication-counts`**:
  - add the `roles` parameter;
  - count documents with `count(DISTINCT doc)`.
- **`list-person-research-concepts`**:
  - add the `roles` parameter;
  - count documents with `count(DISTINCT doc)`.
- **`list-person-top-documents`**:
  - add the `roles` parameter;
  - return one row per document, with the person's roles merged;
  - add the `doc_type` column.

### 3.2 Values of the new fields

- **`roles`** is a comma-separated list of LoC codes (`aut,ctb`). It replaces the roles hard-coded in the Cypher
  queries (`aut`, `ths`, `spk`): today a supervised thesis or a talk counts as a publication, while `ctb` (the role
  set when the source does not specify one) is ignored. Use the same filter as `publications-by-theme`. The default
  value is `""`: a call without `roles` keeps every role. `list-person-top-documents` only returns the requested
  roles. Update the tool descriptions, which still mention `aut`, `ths` and `spk`.
- **`doc_type`** is the most specific label of the document. Priority order:
  `Thesis`, `JournalArticle`, `ConferenceArticle`, `BookChapter`, `Proceedings`, `Book`, `Article`.
  Without any of these labels, return `Document`.

### 3.3 Toolset and tool to add

Add `publications-by-theme` to the `sorbobot` toolset list, without changing the tool.

### 3.4 Tests

Adapt `tests/test_mcp_toolbox_sorbobot_tools.py` and `tests/test_mcp_toolbox_toolsets.py` to cover:

- `roles`;
- document deduplication;
- role merging;
- `doc_type`.

## 4. crisalid-agents: topic selection

### 4.1 Relative threshold

Replace the fixed threshold `SORBOBOT_SEMANTIC_THRESHOLD` with a relative selection:

- ask taxi for the topics above `SORBOBOT_SEMANTIC_FLOOR` (0.45);
- keep those whose similarity is at least `max(floor, best − SORBOBOT_SEMANTIC_MARGIN)`, with a margin of 0.08;
- then limit them to `SORBOBOT_MAX_SEARCH_TOPICS` (20);
- sort by decreasing similarity, then by uid.

If taxi returns no topic, return the `no_topic` hint instead of `no_expert`. The LLM then suggests rephrasing.

### 4.2 Compound questions

Add a `facets` parameter to `find_domain_experts` and `explore_domains`. It is a list of sub-themes in English, at
most `SORBOBOT_MAX_FACETS` (3), that the LLM extracts from a question combining several subjects.

1. Send the theme and each facet to taxi, in parallel.
2. Apply the rule of §4.1 to each of them separately, with its own best similarity.
3. Merge the topics, keeping the best similarity of each.
4. Apply the cap by alternating between the theme and the facets.
5. Have the judge score the topics against the full `topic`, not against the facets.

A facet too short for taxi is ignored.

## 5. crisalid-agents: judges

### 5.1 LLM settings

- Build the model of both judges (topics and publications) with `llm.bind(temperature=0, seed=…)`. The `seed` comes
  from `SORBOBOT_JUDGE_SEED` (0 by default).
- Do not change the model that writes the answers.
- Set the default of `SORBOBOT_JUDGE_TIMEOUT_SECONDS` to 45 s.
- Always present the topics to the judge in the same order: decreasing similarity, then uid.

### 5.2 Fallbacks

- **The judge fails or times out**: keep every topic and log the error as a WARNING.
- **The judge rejects every topic**: keep at most the 3 best-scored topics above
  `SORBOBOT_JUDGE_FALLBACK_THRESHOLD` (0.4). Add `relaxed: true` to the result; the LLM says these domains are only
  close to the subject.
- **Siblings**: their fallback similarity is the lowest taxi similarity multiplied by the judge's score on that
  sibling. Display them after the direct topics.

## 6. crisalid-agents: semantic search

### 6.1 Search

Add a second search path to `find_domain_experts`, in a new `semantic.py` module. It is enabled by
`SORBOBOT_SEMANTIC_CHANNEL` (`true` by default).

1. Compute the theme vector with `common/embedding.py` and `common/semantic_params.py`.
2. Call `publications-by-theme` with:
   - `internal_only = true`;
   - `roles = "aut,ctb"`;
   - `use_abstract = true`;
   - `limit = SORBOBOT_SEMANTIC_MAX_DOCUMENTS` (50).
3. Keep the documents whose score reaches `SORBOBOT_SEMANTIC_MIN_SCORE` (0.82).
4. Attach their internal contributors to a pseudo-domain "Publications close to the subject". The similarity of this
   domain to the question is `SORBOBOT_SEMANTIC_QUERY_SIMILARITY` (0.6).
5. Count only once a document also found through the topics (`work_key`).

Run this path in parallel with the topic selection.

### 6.2 Display

Display the pseudo-domain last, with its own tag, without counting it in `SORBOBOT_SHOW_MAX_DOMAINS`.

### 6.3 Fallbacks

- **The embedding or the tool fails**: continue without this path and log a warning. Show no error to the user.
- **The topics give no expert but this path does**: display these experts.

`publications-by-theme` is required in the toolset only when the channel is enabled.

## 7. crisalid-agents: correcting the domains

### 7.1 Exclude and include

Add `exclude_domains` and `include_domains` to `find_domain_experts`.

1. **Normalise each name**:

   - last segment of a `… > X` path;
   - `[Topic]` suffix removed;
   - extra whitespace removed.

   The LLM itself replaces a `#n` tag with the domain name.
2. **Resolve the name** with `search-concept-by-name`. If nothing is found, retry without the last parenthesised block
   (`Name (SubField)` label).
3. **Run the whole search again**, without keeping any state: selection, removal of the excluded domains, addition of
   the included ones, evidence, ranking. Included domains do not go through the judge and take the lowest taxi
   similarity.
4. **Return** `excluded`, `included` and `unresolved` in the result.

Apply the same normalisation to the `domain_names` of `explore_domains`.

### 7.2 Unknown name: suggest, never choose

This fallback applies when a name to include, or a name passed to `explore_domains`, is not found as such.

1. Send the name to taxi, prefixed with `Research domain: ` if it is too short.
2. Keep the topics above `SORBOBOT_NAME_MATCH_THRESHOLD` (0.5) that have publications, at most
   `SORBOBOT_NAME_CANDIDATES` (3).
3. Do not add or describe these domains. Return them in
   `candidates: [{asked, options: [{name, label, similarity, nb_publications}]}]`, without uid.
4. Run the search with the rest of the parameters.
5. If no candidate is found, put the name in `unresolved`.

For `exclude_domains`, only use exact matching: no taxi, no candidates.

## 8. crisalid-agents: weighting

### 8.1 Parameters

Add the following parameters to `find_domain_experts`, handled in a new weighting module, `weighting.py`:

- **`year_from`, `year_to`**: keep only the publications of the period. An undated publication is excluded as soon as
  a bound is given.
- **`period_weights`**: list of `{from, to, weight}` that multiplies the weight of the publications of the period.
- **`recency_half_life`**: half-life in years, 5 by default; `0` removes the decay with age.
- **`type_weights`**: weight per type, among `article`, `book`, `chapter`, `conference`, `thesis` and `other`. Derive
  the type from `doc_type`; a document found only by the semantic search counts as `other`.
- **`ranking_method`**: `weighted_relevance` or `count`, for this request only.

### 8.2 Computation and validation

Compute the weight of a publication as:

`max_t[sim_q × sim_d] × 2^(−age/half_life) × w_period × w_type`

With `count`, the weights multiply the count of each publication.

Validate the parameters:

- each weight is between 0 and 10;
- years are between 1900 and the current year;
- `year_from ≤ year_to`.

An out-of-range value returns the `invalid_weighting` hint, with the name of the parameter at fault.

Return in `weighting` the settings applied, with the list of those that differ from the defaults.

## 9. crisalid-agents: keeping the theme

A call to `find_domain_experts` that carries a correction (§7) or a weighting (§8) is a **follow-up call**. For a
follow-up call, use the `topic` and `facets` of the last `find_domain_experts` result of the conversation, not those
sent by the LLM.

### 9.1 Reading the history

- Receive the graph state in the tool with `Annotated[dict, InjectedState]`. This parameter must not appear in the
  schema seen by the LLM.
- Write a pure function `previous_search(messages)`. It reads the `ToolMessage`s and the
  `<details type="tool_calls" name="find_domain_experts">` blocks that OpenWebUI puts in the history.
- Skip results with an input error (`topic_too_short`, `invalid_weighting`).

### 9.2 Special cases

- **Change of subject**: add a `new_search` parameter (`false` by default). When `true`, use the LLM's theme.
- **No previous search**: use the LLM's theme.
- **Theme reused**: return the `topic` actually used and `topic_reused: true` when it was reused, and log the
  replacement at INFO level.

## 10. crisalid-agents: researchers and display

### 10.1 Researchers

- **Roles**: always pass `roles` to the four tools of §3.1: `aut,ctb` for experts, totals and expertise, and
  `aut,ctb,ths,spk` for the profile, which shows supervised theses and talks in their own sections. Treat a document
  where the researcher has the `ctb` role as a publication they authored.
- **Duplicates**: in `work_key`, remove a final block in parentheses or brackets, even when followed by punctuation.
- **Homonyms**: if the second internal candidate of `search-person-by-name` has a score of at least
  `SORBOBOT_HOMONYM_RATIO` (0.8) times the first one's, with a different name, return `ambiguous_person` with
  `candidates`. Each candidate has a name and its laboratories; return at most 5.
- **"me"**: accept `person_name = "me"` in `get_person_expertise` and `get_researcher_profile`, and call
  `get-current-person`. Add this tool to `REQUIRED_TOOLS`. Without a known user, or if the tool fails, return
  `current_person_unknown`.

### 10.2 Display

- Hide the experts whose rounded score is below `SORBOBOT_MIN_EXPERT_SCORE` (1).
- Add to each domain a `label` field in the `<name> (<SubField>)` format.
- Display the domains everywhere with the `#n <label> -> <n> publications` template. Only display the full path in
  `explore_domains`.

## 11. crisalid-agents: answer reliability

### 11.1 Guard

As long as no tool has been called in the turn, do not stream the model's answer: check it first. Use the LangGraph
`nostream` tag.

The check triggers if the answer contains any of:

- `[n]` references;
- expert scores;
- a `<details type="tool_calls"` block.

In that case:

1. Run the model once more, with a reminder added to the system prompt.
2. If it does it again, replace the answer with the `errors.unverified_answer` message, to be added to the locales.

### 11.2 Answer length and start

- Pass `max_tokens = SORBOBOT_MAX_ANSWER_TOKENS` (2000) to the answering model only.
- Strip leading whitespace and blank lines from every answer.

### 11.3 System prompt

Add these rules to the system prompt:

- **Absence claims**: never state that there is no expert, domain or publication without having called a tool in the
  turn.
- **Tool calls**:
  - write nothing before a tool call;
  - never write a tool block yourself.
- **Examples**: give examples in French of "who works on…" questions, including "l'apprentissage automatique pour
  l'imagerie médicale".
- **Facets**: explain the rule, with the example of pensions in the European Union.
- **Correcting or weighting**:
  - call `find_domain_experts` again, copying the `topic` and `facets` of the previous turn, without shortening them;
  - keep the full lists of exclusions and inclusions;
  - never recompute a list from memory;
  - do not check the weight bounds yourself.
- **Change of subject**: pass `new_search: true` only when the subject changes.
- **Candidates**:
  - display the options numbered `1)`, `2)`, `3)`, never `#n`;
  - add nothing without the user's choice;
  - when the user chooses, call the tool again with the exact `name` of the option;
  - when the user answers "none", do not call the tool again.
- **Explanations to give**:
  - the `no_topic`, `invalid_weighting`, `ambiguous_person` and `current_person_unknown` hints;
  - `relaxed`;
  - the pseudo-domain;
  - a sentence describing the weighting applied.

## 12. crisalid-agents: configuration and documentation

Add these variables to `config.py`, validated like the others, and to `.env.sample` with their default value:

- `SORBOBOT_SEMANTIC_FLOOR` (0.45)
- `SORBOBOT_SEMANTIC_MARGIN` (0.08)
- `SORBOBOT_MAX_FACETS` (3)
- `SORBOBOT_JUDGE_SEED` (0)
- `SORBOBOT_JUDGE_FALLBACK_THRESHOLD` (0.4)
- `SORBOBOT_SEMANTIC_CHANNEL` (`true`)
- `SORBOBOT_SEMANTIC_MAX_DOCUMENTS` (50)
- `SORBOBOT_SEMANTIC_MIN_SCORE` (0.82)
- `SORBOBOT_SEMANTIC_QUERY_SIMILARITY` (0.6)
- `SORBOBOT_NAME_MATCH_THRESHOLD` (0.5)
- `SORBOBOT_NAME_CANDIDATES` (3, between 1 and 10)
- `SORBOBOT_MIN_EXPERT_SCORE` (1)
- `SORBOBOT_HOMONYM_RATIO` (0.8)
- `SORBOBOT_MAX_ANSWER_TOKENS` (2000)

Also set the default of `SORBOBOT_JUDGE_TIMEOUT_SECONDS` to 45.

Update the Sorbobot README: tools, variables, and authentication with the user's delegated token. Update
`specs/22-sorbobot-implementation/prompt.md` wherever these changes affect it.

## 13. Tests

### 13.1 Offline tests

Write the tests with the fakes of `tests/sorbobot_fakes.py`, without a real LLM. Add `tests/test_sorbobot_weighting.py`
and `tests/test_sorbobot_topics.py`.

- **Topic selection**:
  - floor, margin and cap;
  - `no_topic`;
  - stable sort;
  - facets: a very close facet does not eliminate the others, alternating cap, facet too short ignored.
- **Judges**:
  - `temperature=0` and `seed` passed to the judges only;
  - no `seed` when the variable is empty;
  - failure and timeout: every topic kept;
  - `relaxed` fallback;
  - sibling similarity.
- **Semantic search**:
  - pseudo-domain and deduplication;
  - experts found only through this path;
  - embedding and tool failures without error;
  - channel disabled.
- **Corrections**:
  - names, paths, labels and tags;
  - `unresolved`;
  - candidates: sorted, limited, no domain without publications, nothing added, no uid;
  - follow-up call with the chosen name;
  - no taxi fallback for `exclude_domains`;
  - candidates in `explore_domains`.
- **Weighting**:
  - period filter, period and type weights;
  - half-life 0 and `count` method;
  - exact ordering;
  - every `invalid_weighting` case.
- **Keeping the theme**:
  - `previous_search` on `ToolMessage`s and on OpenWebUI blocks, truncated ones included;
  - follow-up of a follow-up call;
  - errors skipped;
  - `new_search`;
  - too-short theme reused without `topic_too_short`;
  - state parameter absent from the schema.
- **Researchers**: `roles`, `work_key`, homonyms, `me`.
- **Display**: display threshold and `label`.
- **Guard**:
  - answer with references, scores or a fake tool block: run again, then replaced;
  - the rejected draft is never shown;
  - an ordinary answer goes through.
- **Length**: `max_tokens` passed to the answering model only.
- **Configuration**: defaults and validation.

`uv run pytest` must pass entirely. In `crisalid-ai-skills`, run the toolbox test suite and `ruff check`.
