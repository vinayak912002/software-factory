# 0110 · Context restarts carry a summary, with no cap

- Date: 2026-11-28
- Status: Accepted. The owner's rule: "whenever an agent reaches the context limit, just spawn another agent of the same type until the task is done, do not stop it; give the summary of the previous run after compressing it so that the context could be saved." Claude chose the details below; flag if wrong.
- Task: E4-S4-T2
- Brief sections: 7.8, 7.16
- Changes:
  - `config.py` (`limits.context_restarts: int | None`);
  - `agents/runner.py` (`SessionResult.context_summary`);
  - `agents/openhands_runner.py` (`summarize_context`, `CONTEXT_SUMMARY_REQUEST`, `CONTEXT_SUMMARY_MAX_CHARS`, `ExecutionOutcome.context_summary`);
  - `rpi/nodes.py` (`CONTEXT_SUMMARY_KEY`, `_Nodes.previous_session`, no cap on `None`);
  - `agents/test_reviewer.py` (`context_summary_of`, no cap on `None`);
  - the researcher, planner, critic, implementer, and test writer prompts;
  - `factory.yaml.example` and the local `factory.yaml` (`context_restarts: null`);
  - user manual §context limits and the limits table;
  - `tests/unit/test_context_limit.py` (+6, 4 changed), `tests/unit/test_review_tests_node.py` (+1).

  No change to the pack or the brief.

## Context

In FT-01 run `b19a1ff6-…`, TLDR-7's critic reached the context limit three times running, which escalated `STUCK-LIMIT` as issue #13:
- the limit was 45 000 tokens, half of the 90 000-token window;
- one `get_section` call returned all of `06-technical-design.md`, about 55 000 characters;
- the cap allowed 2 context restarts.

Each fresh session got only the stopped session's handoff record. A stopped session never calls `finish`, so it has no agent notes. The record therefore said nothing about what had been read, and each new session repeated the same calls.

## Decision

- **No cap.**
  - `limits.context_restarts` may be `null`. The step then restarts after every context stop until it ends some other way.
  - `factory.yaml.example` and the local `factory.yaml` set `null`.
  - A number still caps it as before: the N+1-th stop escalates `STUCK-LIMIT`.
  - The code default when the key is left out stays 2, and the smoke pack keeps 2.
- **What still bounds it:**
  - the task budget (`task_budget_usd`, checked before each session);
  - the story clock;
  - the run budget;
  - the stall watchdog.

  A step that never fits still ends there, not in an endless loop.
- **The summary.**
  - When `ContextGuard` ends a session, `run_agent` makes one more model call before reading the outcome, so its cost is in the session's metrics.
  - The call uses the same agent model and its tool list, because the provider refuses tool history without the tools.
  - The messages are the whole conversation plus `CONTEXT_SUMMARY_REQUEST`. It asks for plain text of at most 300 words, in four parts: Read, Found, Left, Avoid ("Avoid" names calls that cost much context or failed).
  - The guard stops at a share of the window, so the call still fits.
  - The reply is kept up to `CONTEXT_SUMMARY_MAX_CHARS` (4 000) as `ExecutionOutcome.context_summary`, then `SessionResult.context_summary`.
  - A failed call, or one with no text, leaves `None`. The fresh session then starts from the record alone, as before.
- **The handover.**
  - RPI steps: the next bundle's `previous_session` is the handoff record plus `contextSummary`.
  - Stage-4 test writer: `{attempt, files, reason}` plus `contextSummary`.
  - The five prompts tell the fresh session to trust the summary, not to re-read what it lists as read, and to keep tool calls small.

## Not changed

- No in-session condenser (decision 0039): the context is never cut silently.
- `get_section` still returns a whole document for a top-level heading. Bounding it was another option and was not chosen. The summary's "Avoid" part is meant to stop the next session repeating such a call.
