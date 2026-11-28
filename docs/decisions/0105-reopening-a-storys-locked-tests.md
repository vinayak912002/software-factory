# 0105 · The owner reopens a story's locked tests with `reopen-tests:`

- Date: 2026-11-28
- Status: Accepted. The owner chose an owner-triggered writer round over hand edits plus a re-lock, and chose to drop the stage-4 compile check. Claude chose the details below; flag if wrong.
- Task: E4-S4-T2
- Brief sections: 7.6, 7.10
- Changes:
  - new `escalation/reopen.py`;
  - `escalation/poll.py` (`REOPEN_TESTS_PREFIX`, verdict `reopen-tests`, `FORMS`);
  - `escalation/github_issues.py` (a task escalation's "How to answer" names the form);
  - `escalation/resume.py` (`resume_task(..., at=)`);
  - `agents/test_writer.py` (`reopen_path`, `read_reopens`, reopens in `owner_answers`);
  - `agents/test_reviewer.py` (the walk);
  - the FT-01 harness, and the user manual §9.2–9.4.

  No change to the pack or the brief.

## Context

In FT-01 run `b19a1ff6-…`, TLDR-6's approved and locked `tests/lookup_cli.rs` does not compile: it has 8 × E0596, because a mockito `Server` is bound without `mut`. TLDR-7's planner saw this and raised `STUCK-CONFLICT` (issue #7). Its question was right. Nothing could act on it, though: the lock (decision 0063) stops every role from editing tests, and an `Answer:` only resumes the task.

## Decision

- **The form.** On an escalation issue, `reopen-tests: <what to fix>` is a valid answer beside `Answer: <text>`. Its verdict is `reopen-tests`. Only a task escalation's issue body names it. On a story-level escalation it is refused (`ReopenError`).
- **Recording.** `reopen_story_tests(config, sf, escalation_id, text, *, author, worktree, on_event)` runs these steps, in this order:
  1. It refuses an escalation that is not a task's, or a story with no lock.
  2. It records the answer through `record_answer` as `reopen-tests: <text>`. That writes the decision file and row, resolves the escalation, resets the attempts, and moves the task to `in_progress`.
  3. It writes `tests/<story>/reopen-<n>.json` (`factory-tests-reopen/1`).
  4. It moves `lock.json` to `lock-<n>.superseded.json`.
  5. It writes one `tests_reopened` event.

  It is repeat-safe: a rerun finishes moving the lock. A different text for the same escalation is refused.
- **Findings, fixed at record time.** There are three, each with `cites: owner-answer`:
  - the owner's text;
  - `<task> escalated with: <question>`;
  - the last 4,000 characters of the task's newest failing test log (`tests-*.json` in its RPI folder).

  They are saved in the reopen file, so every replay gives the writer the same round.
- **The stage-4 walk.** `run_story_tests` consumes one reopen at each approval it reaches, in order. The approval that made the old lock is then followed by a new writer round with the reopen's findings, and a fresh reviewer. The rejection and context-restart counts reset, so the usual limits apply: one rewrite, then `STUCK-RETRY-LIMIT` for the story. On approval the node locks again, as always. Both bundles carry the reopen in `owner_answers`.
- **Resuming the task.** `resume_reopened(graph, ...)` resumes the task only after the tests are locked again, that is, once `lock.json` exists beside the superseded one. It calls `resume_task(..., at="research")`: the new tests may change what the task must do, so it starts over from research, with the decision in every bundle.
- **The FT-01 harness.** A `reopen-tests:` answer records the reopen, and the graph goes to `tests`. Then the build's `run_task` replays the task to its escalation and resumes it through `resume_reopened`.
- **No stage-4 compile check** (the owner dropped it). A test written before its code cannot compile in a compiled language, so a generic check cannot tell a wrong test from missing code. The merge gate already needs every task's tests to pass, and the planner and implementer can now ask for a reopen through an escalation.
- *Claude: the writer may change any test file of the story in the reopen round. The reviewer, told the owner's text, is what keeps the change to what was asked. Flag if wrong.*
- *Claude: tasks of the story already `done` are not rerun after a reopen. The merge gate reruns every task's tests on the story's `HEAD`. Flag if wrong.*
