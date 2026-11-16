# 0057 · Record the owner's answer and resume the task from its checkpoint

- Date: 2026-11-16
- Status: Accepted. The items marked **(flag if wrong)** are my choices, made because the brief does not settle them (decision 0056: small design gaps).
- Task: E2-S5-T1
- Brief sections: 7.10 (step 5), 7.2, 7.13
- Builds on: decisions 0023 and 0034 (the RPI graph and its routes), 0024 (checkpointer), 0029 (questions and `answers`), 0030 (bundles), 0044 (stop codes, the `escalate` node, `attempts.source`), 0054 (the escalation flow), 0055 (answer polling)

## LangGraph API confirmed (installed `langgraph` 1.2.21, read in `.venv/Lib/site-packages/langgraph/`)

- `langgraph.types.Command(update=..., goto=...)` may be the input of `invoke` on a thread that has a checkpoint. `pregel/_loop.py` (`_first`) treats any `Command` input as resuming existing state (`input_is_command`). `pregel/_io.py` `map_command` turns `goto="<node>"` into a write to `branch:to:<node>` and `update` into channel writes.
- This works on a thread whose chain already ended (the `escalate` node routes to `END`). The update is applied, the named node runs, and the graph then follows its normal edges. I checked this with a probe graph on `InMemorySaver`, and the chain tests below check it on the real RPI graph.
- If the resumed node raises, the update is already saved, and `get_state(...).next` is empty. `invoke(None, thread)` still runs the named node from the saved pending write. `resume_task` relies on this and does not use `next` to tell an interrupted resume.
- The resumed node does not appear as any checkpoint's `next`. Tests read each `loop` checkpoint's `step` field instead.
- `Command` is generic. mypy needs `Command[str](...)` for a `goto` given as a node name.

## Design (`factory.escalation.resume`)

1. **`record_answer(escalation_id, answer_text, db_session, *, config, worktree=None, author=None, now=None)`** runs in the caller's transaction and only flushes. In order:
   - It refuses, with nothing written, when the escalation is unknown, is not of kind `escalation`, names no story, has an empty answer, already has a different answer, or has no story worktree.
   - It writes `docs/decisions/<escalation-id>.md` in the story's worktree, `<workspace_root>/worktrees/<run-id>/<story-key>/`. The app repository holds `docs/decisions/` (brief §7.13). **(flag if wrong)** The file is named by the escalation ID, the same ID the dry-run issue file uses.
   - It commits only that file on the story branch, as the orchestrator's git identity. Other changes in the worktree, staged or not, are left alone. Nothing is pushed. **(flag if wrong)** Committing means the decision travels with the story's branch and pull request, whatever the implementer commits.
   - It adds one `decisions` row: `title` is `<task>: owner's answer (<stop code>)`, and `doc_path` is relative to the app repository.
   - It sets `escalations.answer`, `status` to `resolved`, and `resolved_at`.
   - It resets the task's attempts (see 3).
   - It moves the task and its story from `escalated` to `in_progress`, and leaves any other status alone. Nothing sets `escalated` on those rows yet; that is the scheduler's job in E3.
2. **Repeat-safe.** `decisions.escalation_id` is unique (migration 0006). A second call with the same answer changes nothing: the same row, the first `resolved_at`, and no new commit. The decision file is rewritten only when its `## Answer` section differs from the answer. So a file left by a transaction that rolled back is reused, and the rerun adds no second commit.
3. **The attempt count is reset by marking, not deleting.** **(flag if wrong)** Migration 0006 adds `attempts.reset_by`, a nullable FK to `escalations.id` with `ON DELETE CASCADE`, which follows decision 0014: only audit tables' FKs to runs, stories, and tasks restrict. `decisions.escalation_id` cascades the same way. `reset_attempts(task_id, escalation_id, db_session)` marks the task's unreset rows with the escalation. `attempt_count` counts only rows with no reset. The rows stay as history for the next escalation's "what was tried". I chose this because deleting rows loses data, which is the owner's call under decision 0056. Marking meets "reset the attempt count" without losing anything.
4. **The answer in the bundles.** `BundleSpec` gains `decisions` and `append_decision(decision)`. `append_decision` returns a copy and skips a decision whose `escalation_id` is already held. The base bundle has a `decisions` list (escalation ID, stop code, task, cited IDs, question, options, answer, doc path) only when there are some. **(flag if wrong)** The decisions are the whole story's, not only the task's own, because brief §7.10 says "add it to the story's bundle". Two new pieces read the database each time, so a chain compiled before the answer was recorded still sees it:
   - `RpiContext.decision_lookup` (`database_decision_lookup(session_factory)`) adds each decision when a bundle is built.
   - `RpiContext(answers=RecordedAnswers(session_factory, run_uuid))` marks an agent's question answered, so `from_questions` does not stop the task again, and fills the question's `answer` in the bundle.
5. **`resume_task(graph, escalation_id, answer_text, *, session_factory, config, thread=None, ...)`** does, in order:
   - **Check.** The chain's last checkpoint, on thread `<run-id>:<task-key>` (`task_thread`, recursion limit 200), must name this escalation. If it is `escalated`, the task is resumed. If it is `running`, an earlier resume was interrupted and is continued with `invoke(None)`. If it has ended since (`done`, `escalated` again under a new ID, and so on), it is returned and nothing runs. Any other escalation ID, or no checkpoint, raises `ResumeError` before anything is written.
   - **Record.** `record_answer` runs in its own transaction, which must commit before any node runs. So no work starts until the answer is recorded.
   - **Resume.** It sends `Command(update=resume_update(step), goto=step)`. The update sets `status` to `running`, clears the stop fields, and resets `step_tries`, `context_restarts`, `previous_session`, `fingerprint_counts`, and `revise_count` to their starting values. It keeps `escalation_id` and `escalations`, which number the next escalation. It writes the events `escalation_answered` and then `task_resumed`.
6. **Which step runs first: `resume_step`.** **(flag if wrong)** "Resume from the checkpoint" reruns the step that found the stop, with two exceptions, each made so the rerun is not a repeat of the stop:
   - A `test_run` that hit the retry limit resumes at `implement`. Rerunning the same tests on the same code would only repeat the failure. It would also send the last implement session's record again with different tests, which `save_record` refuses.
   - A `critique` that blocked, or whose revise verdicts reached `attempts_per_check`, resumes at `plan`. A new plan with the answer is then a new critique round. `plan_reviews` holds one critic row per round, so a second verdict on the same round would be lost.
   - Every other stop reruns its step: a question, a limit, drift, a guard block, or failed sessions. The step starts a new session (`sessions[step] + 1`), because a stop after a session records that session's number.

## Not built here

- Brief §7.10 step 6: an answer that changes an input document needs a pack pull request and a new readiness check before resuming. Nothing detects that yet.
- `resume_task` runs a synchronous chain, as the RPI chains run today (`graph.invoke`). The scheduler (E3) calls it with the answer from `poll_for_answer` (`answer.text`, `answer.author`) and gives the story's slot back.
