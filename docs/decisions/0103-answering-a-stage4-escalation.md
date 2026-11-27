# 0103 · The owner answers a stage-4 escalation; the test reviewer reads its bundle first

- Date: 2026-11-27
- Status: Accepted (the owner chose to answer the pack's AC-037 tag conflict rather than change the pack, and asked for the reviewer prompt change; Claude chose the details, flag if wrong)
- Task: E4-S4-T2
- Brief sections: 7.6, 7.10
- Changes: `agents/test_reviewer.py` (`answer_story_tests`, `StoryAnswerError`, `OWNER_ANSWER_CITE`, the walk, `tests_escalation_id(..., answered)`), `agents/test_writer.py` (`owner_answer_path`, `read_owner_answers`, `owner_answers` in bundles), `prompts/test_reviewer.md`, and the FT-01 harness. No change to the pack or the brief.

## Context

In FT-01 run `b19a1ff6-…`, TLDR-6's test reviewer gave no usable verdict three times:

- a context stop, after re-fetching spec text already in its bundle;
- a failed session that raised a `STUCK-CONFLICT` question;
- a 15-minute timeout.

Its question was right. The pack's own `08-test-plan.md` tags three `build_page_url` tests `@AC-037:unit`, but AC-037 is the `User-Agent` rule; URL building is AC-035/BR-26. That is the third defect found in the input (after decisions 0096 and 0098).

The owner chose to keep the pack and answer as owner. Until now a stage-4 escalation could not be answered: the RPI chain has `resume_task` (decision 0057), stage 4 had nothing.

## Decision

- **Recording an answer.** `answer_story_tests(config, sf, run, story, escalation_id, answer, author=)` does three things:
  - resolves the story-level escalation row with the answer;
  - moves the story row `escalated` → `ready`;
  - writes `tests/<story>/answer-<n>.json` (`{escalation_id, answer, author}`).

  It is repeat-safe. Another answer to an answered escalation raises `StoryAnswerError`.
- **Where an answer acts.** When the stage-4 walk reaches an escalation point and an unused answer is waiting, it goes on instead of escalating, with the rejection and restart counts reset:
  - a reviewer-side stop (no usable verdict, or a stopped reviewer) gets a fresh set of reviewer tries on the same tests;
  - any other stop is a new writer round, with the answer as its finding (`cites: owner-answer`).

  `SAFETY` is never answered away. The walk replays from its files, so the point where the answer acts is the same on every rerun.
- **What the agents see.** Both bundles carry every answer as `owner_answers`. The reviewer prompt says to follow them.
- **Later escalations.** A later escalation of the same story gets its own ID: `tests_escalation_id(run, story, answered)`, where the first keeps the original ID.
- **The reviewer reads its bundle first.** The prompt says the spec text, test plan, and test files are already in the bundle: call the spec tools only for an ID the bundle does not quote, because each repeated lookup uses up a limited context. Use `raise_question` only for a point the bundle and `owner_answers` do not settle.
- **The FT-01 harness.** Its stage 4 opens each escalation as an issue: live on GitHub, with a labeled "not available" diagnosis, since stage 4 has no diagnosis session. `drive()` waits for the owner's `Answer: …` and closed issue, records it, and resumes the graph at `tests`.
- *Claude: a reviewer's or writer's `raise_question` in stage 4 still counts as an invalid verdict, not its own escalation code. The owner chose not to change that now. Flag if wrong.*

## Addendum: the read-only roles read their bundle first; answers show when seen

- TLDR-7's researcher stopped at the context guard three times running (20–25 tool calls each, mostly `get_section` and `search_spec` on text its 39 KB bundle already quotes). The owner chose to give the researcher, planner, and critic prompts the same bundle-first rule as the test reviewer: do not fetch again what the bundle quotes, look up only IDs and sections it does not quote, and read only the files the task names or the bundle points to.
- The owner thought an answer on issue #5 had not been detected. It had been, 4 s after the issue closed, but nothing showed it: the harness printed its "resumed" line only after the resumed chain stopped again, and `resume_task` got no event sink, so no event recorded the answer. The FT-01 harness now prints `*** ANSWER RECEIVED for <key> from <author>` the moment `check_issue` returns an answer (escalations, stage-4 escalations, and plan approvals), and passes the run's event sink to `resume_task`.
