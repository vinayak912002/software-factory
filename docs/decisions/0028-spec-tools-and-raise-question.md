# 0028 · `get_section`, `search_spec`, and `raise_question` on the spec server

- Date: 2026-11-14
- Status: Accepted (interpretations; the owner may overturn any of them). Item 6 and the open question are superseded by decision 0029 (owner chose option (b))
- Brief sections: 7.3, 7.10
- Builds on: decision 0027 (MCP SDK API, error results), decision 0014 (`escalations` table)
- Task: E1-S3-T2

## Context

Brief §7.3 lists the last three spec tools and gives only their signatures. `raise_question` "records a blocking question and pauses the task". §7.10 maps it to `STUCK-MISSING-INFO` (a detail is missing) and `STUCK-CONFLICT` (a test contradicts the spec or two documents conflict, "citing both IDs"). §8 blocks builder-container network access except to the package registries and the LLM proxy.

## Decisions

1. **`get_section(file, heading)`** returns `{"file", "heading", "text"}`. The heading in the result is normalised the way the parser does it (strip, collapse whitespace), and `file` is stripped. An unknown or ambiguous section returns `{"error": <SpecLookupError message>}` as a normal result, the same pattern as 0027.
2. **`search_spec(query)`** returns `{"query", "matches": [{"id", "file", "heading"}, ...]}`. It is a dict, not a bare list, so the text block the agent reads is a JSON object. `id` is `null` for a section without an ID. The line number `SearchHit` carries is left out, because the plan names only these three keys. A section's text holds its subsections, so a parent section matches along with the entry inside it.
3. **Stop codes an agent may raise:** `STUCK-MISSING-INFO`, `STUCK-CONFLICT`, `STUCK-POLICY`, `STUCK-SAFETY` (`QUESTION_STOP_CODES`), the same decisions-for-a-person set a critic `block` may name. `RETRY-LIMIT`, `LIMIT`, and `PERMISSION` are detected in code (§7.10), so an agent's request for one gets an error that lists the allowed codes.
4. **Argument checks**, all returning `{"error": ...}` with no row written:
   - the question must not be blank;
   - `ids` and `options` are stripped and de-duplicated in order, and may not hold blanks;
   - every cited ID must exist in the index (`ID not found: BR-99, AC-777`);
   - `STUCK-CONFLICT` needs at least two IDs.
   Other codes may cite no IDs, because a missing detail may have no ID to cite. `options` may be empty.
5. **Row and stop signal:** the question becomes one `escalations` row with `kind=escalation`, `status=open`, the code, IDs, question, and options. `issue_ref` and `answer` stay empty until E2 opens the issue. The tool returns `{"stop": true, "escalation_id", "stop_code", "message"}`, and `STOP_KEY = "stop"` is the key the runner or graph can look for. Pausing the task (checkpoint, story escalated, issue) is E2's escalation handling, which reads the open row. This task does not change the task's status.
6. **Wiring:** `create_spec_server(index, recorder=None)`. `recorder` is a `QuestionRecorder` (`Callable[[Question], RaisedQuestion]`), normally `database_recorder(session_factory, QuestionContext(run_id, story_id, task_id))`. With no recorder, `raise_question` is still listed but answers with an error telling the agent to put the question in its final message. `python -m factory.spec.mcp_server --pack P --run-id R [--story-id S] [--task-id T]` builds the database recorder from `DATABASE_URL`. `spec_mcp_config(..., context=, env=)` adds those arguments and an `env` entry, because a stdio MCP server inherits only a short safe list of variables (`mcp.client.stdio.DEFAULT_INHERITED_ENV_VARS`: `PATH`, `HOME`/`USERPROFILE`, and similar), never `DATABASE_URL`.

## Open question for E1-S5 (flag if wrong)

The server is meant to run over stdio inside the builder container (0027), but §8 gives that container no route to PostgreSQL, so `database_recorder` cannot work there as wired. The options are:

- **(a)** run the spec server outside the container, in the factory process, and connect agents to it over the internal network (OpenHands `mcp_config` also takes `url`);
- **(b)** have the in-container recorder write the question to a file in the run directory, which the factory reads into `escalations` after the session;
- **(c)** allow the builder network to reach the database. This widens access, so it is not recommended.

The `QuestionRecorder` seam takes any of these without changing the tool. E1-S5-T1 or E1-S5-T2 should settle it, asking the owner if needed. Note that `env={"DATABASE_URL": ...}` puts a credential in the agent's `mcp_config`, which OpenHands may persist with the conversation state. (a) and (b) avoid that too.
