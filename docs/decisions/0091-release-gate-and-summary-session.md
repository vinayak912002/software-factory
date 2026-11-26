# 0091 · The go or no-go gate, and the evidence summary session

- Date: 2026-11-27
- Status: Accepted (the owner chose the summary session, the no-go rule, and FT-01's scope; Claude chose the details, flag if wrong)
- Task: E4-S4-T1
- Brief sections: 7.10, 7.12, 7.13
- Changes: a new session role (`release_summarizer`, migration 0008); `docs/build-plan.md` gains a task for FT-01 on the input pack (plan change, below). No change to the pack, the brief, or an earlier decision.

## Context

Brief §7.10: "The production go or no-go works the same way: an issue labeled `factory-release`, answered only by the release approver with `go` or `no-go: <reason>`." §7.12: an AI-written summary on top of the evidence pack must be labeled. Decision 0090 left the summary as a seam and named its role, tier, and cost as the owner's choice. The build plan says a no-go "reopens named stories or ends the run" without saying how a story is named. FT-01 "on the input pack" means a full real-agent build of the Rust pack (49 ACs), and the local config has no `staging` or `verifier` section for that pack.

The owner was asked and chose:

1. **Summary:** a new cheap, read-only role, `release_summarizer` (over the moderate tier, or no session yet).
2. **No-go:** story keys in the reason reopen those stories. A no-go that names none ends the run (over an explicit `reopen` syntax, or a no-go that always ends the run).
3. **FT-01:** on the smoke pack now, plus an opt-in real-agent variant. The input pack's FT-01 run becomes its own task, after its staging and verifier config exist.

## Decision

### The summary session (`release/summary.py`)

- `Role.RELEASE_SUMMARIZER` = `release_summarizer`, in `config.ROLES`, mapped to `cheap` in `factory.yaml.example`, the smoke config, and the local `factory.yaml`. Migration 0008 replaces the `session_role` and `cost_role` CHECK constraints. Its downgrade deletes that role's rows.
- `SessionSummarizer(config, run_id, runner, on_cost=, on_event=)` is a `Summarizer`. Each call runs sessions up to `limits.attempts_per_check`:
  - bundle: `runs/<run>/release/summary/bundle-<n>.json` = `{role, run_id, attempt, max_chars, previous_problems, facts}`;
  - task ID: `RELEASE`;
  - output schema: `ReleaseSummary {summary}` (1 to 1500 characters);
  - each session leaves `session-<n>.json`;
  - cost: `run_session_name` (`<run>/-/-/release_summarizer/<n>`, story and task `NULL`), under the run budget.
- A try fails when the session is not `done`, its output is not valid, or the text starts with "AI-written" (the factory adds the label). The next try's bundle names the problems. After the last try, `SummaryError` is raised, and `summarize_evidence` writes `not available`.
- Tools: only the SDK's `read_file` (`summary_tools`, registered in `ROLE_TOOLS`). Guard policy: nothing editable (`summary_policy`). Prompt: `prompts/release_summarizer.md`.
- *Claude: a guard block ends the call at once with a `release_summary_blocked` event (with its stop code), and the summary says `not available`. It is not escalated, because the session only reads its own bundle of tool output and has no other tool. Flag if wrong.*
- *Claude: a session numbering continues across calls (a new pack's summary starts after the saved sessions), so cost rows never collide. Flag if wrong.*
- No handoff record, as for other run-level sessions (decision 0038).

### The gate (`release/gate.py`)

- `create_release_gate(run_id, evidence_path, config, *, session_factory, now=, repo=, notify=, on_event=)` → `ReleaseGate`. *Claude: `session_factory` and the seams are added to the plan's signature. Flag if wrong.*
  - It reads `pack.json`: format, labeled summary, `facts_hash`, commit, digest, and that the pack is this run's.
  - It opens round `release-<n>`: dry run `runs/<run>/github/releases/release-<n>.json` (live: the issue on `app_repo`, decision 0053).
  - The issue holds: commit, digest, `evidence/<run>/evidence.md`, the staging result, the verdicts, the open escalations, the summary, and the story keys.
  - `ReleaseSpec` gains `verdicts`, `evidence_hash`, and `story_keys`. The body states the no-go rule when keys are given.
- Each round is an `escalations` row: kind `release`, no stop code, ID `uuid5(ESCALATION_NAMESPACE, "<run>/release/<release-id>")`.
- The release approver is notified once through `NOTIFY_WEBHOOK_URL`. The marker is `github/notifications/release-<n>.json`, and an unsent notice is tried again on the next call. The notify-once code moved from `PlanApprovalGate` to `poll.notify_once`, which both now use.
- Rounds:
  - A round for the same `facts_hash` is reused.
  - A new pack while the newest round is unanswered raises `ReleaseGateError`.
  - After an answer, a new pack opens round `n + 1`.
  - *Claude: one round is answered before the next opens. Flag if wrong.*
- `check_release(gate, ...)` looks once through `poll.check_issue`. Only `go` or `no-go: <reason>` from `release_approver`, with the issue closed after it, counts. Release issues get no reminders (decision 0013's `REMINDED_KINDS`).
- `record_release_answer` writes, in this order (each part is repeat-safe):
  1. one transaction: the escalation row `resolved` with the answer, one `decisions` row (unique by escalation ID), and stories or run updated;
  2. `docs/decisions/<escalation-id>.md`, committed alone on `app_default_branch` in the app clone, not pushed;
  3. the outcome file `runs/<run>/release/release-<n>.json` (`factory-release-gate/1`).
- *Claude: `go` is also written to `decisions` and `docs/decisions/`, like every owner answer (§7.10 step 5). Flag if wrong.*
- **Outcomes:**
  - `go`: `ReleaseDecision` carries the pack's `commit_sha` and `image_digest` for production (the app clone's `HEAD` is then the evidence and decision commits, not the deployed commit). Event `release_go`.
  - `no-go`, keys named: run story keys in the reason (exact match, `\b[A-Z][A-Z0-9_]*-[0-9]+\b`, in order) become `needs_rebuild`. Keys with a run story's project prefix that are not run stories (a task key, say) become `ignored_keys`. Requirement IDs (`AC-…`, `BR-…`, `HS-…`) are neither. A named story that is `escalated` is `skipped`. Events `release_no_go` and `story_reopened` (one per story).
  - `no-go`, nothing reopened (no key named, or all skipped): `runs.status` `stopped`, `finished_at` set.

### The stage node (`make_evidence_gate_node`)

- `make_evidence_gate_node(config, session_factory, *, summarizer=, scenario_label=, index=, repo=, notify=, now=, on_event=)` → the `evidence_gate` node. `summarizer(run_id)` gives the `Summarizer`, and `scenario_label(state)` gives the hidden-scenario report label.
- The newest round is read from its files **first**. Evidence facts include every `escalations` and `decisions` row, so rebuilding the pack while the round is open would change its hash and open a second round.
- New round (`build_evidence`, then `create_release_gate`) when there is none yet, or after a `reopen` whose stories are all `done` again in the run state.
- Then one look:
  - no answer: `status: stopped` with the round as an open `release` escalation ref; the run resumes at the stage with `Command(goto="evidence_gate")`;
  - `go`: `running`, `reopened: []` → the router goes to `production`;
  - `reopen`: `running`, `reopened` = the stories, their state `needs_rebuild` → the router goes back to `build`;
  - `end`: `stopped`.
- `StageUpdate` gains `reopened`. The routing itself is decision 0023's, unchanged.
- *Claude: no staging stage node exists yet, so nothing in `src/` wires stage 7 to stage 8. FT-01 wires them test-side. Flag if wrong.*

### FT-01 (`tests/fault_injection/test_ft01.py`)

- The whole stage graph runs on the smoke pack with scripted agents that write working code:
  - stages 0 to 6: build, review, and merge;
  - stage 7, test-side: `deploy_to_staging` through a stand-in executor whose `deploy` step starts the local staging app, then the scripted holdout writer and `verify_hidden_scenarios`;
  - stage 8: the real node, with a scripted `SessionSummarizer`.
- The run must stop at the gate with only the release round open: no other escalation, none of FT-01's forbidden stop codes. It checks:
  - the issue is at `runs/<run>/github/releases/release-1.json`;
  - all four ACs `pass` and every verdict holds;
  - staging deployed the merge commit, and the evidence commit is alone on top of it on `main`.
- The approver's `go` then takes the run through `production` to `close`, and the decision carries the pack's commit and digest.
- `test_ft01_real_summary_session` (opt-in, `FACTORY_TEST_REAL_AGENTS=1`) is the same build, with the summary written by a real `release_summarizer` session in the builder container. Its `/workspace` is an empty `runs/<run>/release/summary/workspace/`, its story key is `RELEASE`, and its policy is `summary_policy`.
  - *Claude: only the summary session is real. The rest of a real-agent build is the existing smoke test (E3-S7-T2) and the input pack's FT-01 task. Flag if wrong.*

### Plan change

New task **E4-S4-T2 · FT-01 on the input pack**, after E4-S4-T1. It sets up the Rust pack's `staging` and `verifier` config (the owner's values), then runs the real-agent build to the gate. The done criterion "FT-01 on the input pack reaches go or no-go" moves to it.

## Confirmed

- `poll.check_issue`, `find_answer`, and `parse_answer("release", ...)` already accept exactly `go` and `no-go: <reason>` from `release_approver` (decision 0055). Nothing there changed except moving out the notify-once code.
- `openhands.tools.gemini.ReadFileTool.name == "read_file"` (the installed SDK, as decision 0049's `read_only_tools` uses it).
- LangGraph `Command(goto=..., update=...)` resumes an ended thread at the named node (tested in `test_release_gate.py` and FT-01).
