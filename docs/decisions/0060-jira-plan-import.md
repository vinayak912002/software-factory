# 0060 · Jira plan import (stage 3)

- Date: 2026-11-16
- Status: Accepted (Claude's design inside brief §3, §7.4, §7.14; every item is "flag if wrong", decision 0056)
- Task: E3-S1-T1
- Brief sections: 3, 7.4, 7.13, 7.14

## Context

Stage 3 builds the run plan from the Jira recording. Its gate is that the plan passes the §7.4 plan checks. Two kinds of pack drift do not fail the gate: a task that cites an AC or BR the pack does not define, and a pack AC that no task covers. Each escalates `STUCK-MISSING-INFO` for that task or AC only, and other work continues. The build plan asks for the plan in `runs/<run-id>/plan/plan.json` and rendered into the app repo's `plan/`, for story and task rows with Jira keys and risk, and for a repeat-safe node keyed by the Jira file hash.

## Decision

1. **Code.** `factory.jira.importer` holds the steps. `factory.graph.nodes.make_import_plan_node(config, session_factory, *, index=, on_escalation=, on_event=, track_jira=True)` is the stage-3 node. `importer` is not exported from `factory.jira`, because `factory.checks.plan_checks` imports `factory.jira` (an import cycle otherwise).
2. **`import_plan(recording_dir, index, config) -> RunPlan`** loads the recording (E0-S7-T1) and runs `check_plan` (E0-S7-T2) with the manifest's codebase roots. A load or check failure raises `PlanImportError(problems)`. The node turns that into run status `failed` and a `jira_plan_import_failed` event, and writes nothing. Levels map by `hierarchyLevel` in the loader, as before.
3. **Jira file hash.** `recording_hash(dir)` is the SHA-256 over every file in the recording folder, in relative-path order. Each file adds `<posix path>\0<sha256 of its bytes>\n`. It is stored in `plan.json` and in `runs.jira_file_hash`.
4. **`plan.json`** (`format: factory-run-plan/1`) holds the project key, the hash, the epics, the stories (with `task_keys`), every task's Jira data, and the drift findings. It is written atomically with LF line ends. `RunPlan.from_json` reads it back to the same `JiraPlan`.
5. **Repeat-safe.**
   - If `plan.json` exists for the run with the same hash, the recording is neither loaded nor checked again; the saved plan is used.
   - A different hash raises `JiraPlanChangedError`. A run's plan never changes under it. The error is raised, not turned into `failed`, so the run stays resumable once the recording is restored. `persist_plan` also refuses a run row whose `jira_file_hash` differs, which catches a deleted `plan.json`.
   - Every later step is repeat-safe on its own, so a crash after `plan.json` is finished by the rerun.
6. **App repo.** `plan/plan.md` is rendered from the run plan: one section per epic and story, a task table (key, summary, layer, risk, dependencies, ACs, BRs, test IDs, files), each task's checklist, and the drift findings. It is written in the main app clone (`ensure_app_clone`) and committed alone with `commit_file` on `app_default_branch`, so story worktrees made later start with it. Nothing is pushed. An unchanged file makes no commit. Jira text is put on one line and `|` is escaped, so it stays data.
7. **Rows.** One `stories` row per story (`ready`) and one `tasks` row per task (`pending`, or `escalated` when drifted), with Jira key, title, epic key, risk, layer, files, test IDs, linked IDs (ACs then BRs), dependencies, and checklist items. Existing rows are left as they are, so a rerun never moves a task back. The node's `stories`/`tasks` state is read from the rows.
8. **Drift escalations.** The node writes one open `escalations` row per drift subject:
   - **Drifted task:** one row for all of the task's findings, with its `story_id` and `task_id`. `ids` lists the IDs the pack lacks. `question` is the findings' text. The task row starts `escalated`.
   - **Uncovered AC:** one row with no story or task. `ids = [AC]`.
   - The ID is `uuid5(ESCALATION_NAMESPACE, "<run>/jira_import/<subject>")`. This is not a chain's numbered ID, so the task's own RPI chain cannot collide with it later.
   - The state gets an `EscalationRef` for each row.
   - A `drift_escalated` event is written once, when the row is created.
   - `on_escalation(EscalationRequest)` (step `jira_import`, detector `drift`; empty story and task keys for an AC) is called on every run of the node, after the commit. It is the seam for the issue, the diagnosis, and the notification, so it must be repeat-safe. The node does not build `EscalationFlow` itself: that flow needs a runner for its diagnosis session, and it expects a task.
9. **Jira tracking.** With `track_jira` (the default), the node calls `JiraProgress.for_run(config, run_id).imported(plan)`, so every story and task is To Do.
10. **`StageUpdate`** (the node return type) gains optional `status`, `stories`, `tasks`, and `escalations`, so real stage nodes type-check without casts.

## Consequences

- The smoke harness's stage 3 is now this node, so `test_e2e_smoke.py`, the Jira-tracking smoke test, and the fault tests run it.
- No owner-facing GitHub issue is opened for a drift escalation until a run wires `on_escalation`. The real run wiring (later E3 tasks) must pass it, and must not start a task whose state is `escalated`.
- A drifted task is Blocked in Jira only once an issue exists. The tracker's `rpi_task_escalated` mapping needs an issue link, so the import does not emit that event.
- How an owner's answer to a drift escalation releases the task (or the AC) is not built. `resume_task` resumes an RPI chain, and a drifted task has none yet.
