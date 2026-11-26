# 0090 · The evidence pack: collected from tool output, summary through a seam

- Date: 2026-11-27
- Status: Accepted (the owner chose the summary seam; Claude chose the details, flag if wrong)
- Task: E4-S3-T1
- Brief sections: 7.12, 7.13, 10
- Changes: none to the pack, the brief, or an earlier decision; the plan's `collect_evidence(run_id, db_session)` gains `config` (below)

## Context

Brief §7.12: "Build `evidence/` from tool output only: commit SHA, image digest, test and scan reports, staging and rollback logs, a traceability table linking each requirement to its AC, code, test, and result, plus decision and escalation history. An AI-written summary on top must be labeled as such." §7.13: the app repository holds `evidence/`.

The AI-written summary is a model call, which the plan did not define (role, tier, cost). The owner was asked and chose **a seam now, a real session later**, over a new summarizer role with a migration in this task, or reusing the diagnosis role.

## Decision

### `release/evidence.py`

- `collect_evidence(config, run_id, db_session, *, index=None, scenario_label=None)` → `Evidence(run_id, facts, files)`. *Claude: `config` is added to the plan's signature, since every path comes from it. Flag if wrong.*
- **Required** (missing → `EvidenceError`, with `problems` naming every missing one at once):
  - the `runs` row;
  - `plan/plan.json`;
  - `reports/staging/current.json`, plus its `deploy-<n>.json` and `.log`;
  - one hidden-scenario report, `reports/hidden-scenarios/<label>.json`;
  - each plan story's `github/prs/<story>.json`, merged, with its merge `gate`.
- **Optional** (copied when present):
  - `verifier/<run>/hs_to_ac_map.json`;
  - every earlier `deploy-<n>.json`/`.log`;
  - each task's merge test log `logs/<story>/<task>.merge-<head12>.log` (listed in `test_logs` with `found`);
  - any other file under `reports/` (cost, scan, and later rollback reports).
- *Claude: a missing merge log is listed, not fatal. The merge gate's saved `tests` and `traceability` are the test report, and a scripted run may not leave the log. Flag if wrong.*
- *Claude: with several hidden-scenario reports and no `scenario_label`, the pack refuses rather than guessing. A rebuilt story leaves a failed report and a passed one, and the caller knows which label it ran. Flag if wrong.*
- **Facts** (plain JSON, `factory-evidence/1`):
  - `commit` and `image_digest`, from the current staging deploy;
  - `pack_sha`;
  - `verdicts`: staging status, hidden scenarios passed, stories merged, merge gates ok, tests passed, traceability ok, every requirement passing, and the open escalation count;
  - `staging` (the current deploy plus every deploy's summary);
  - `hidden_scenarios` (the report);
  - `stories` (merge commit, head, review round, gate tests, traceability report);
  - `test_logs`, `traceability`, `decisions`, `escalations` (the run's rows, with story and task keys);
  - `files` (each copy's path, source, and SHA-256).
  The verdicts only restate tool results. The release gate (E4-S4) decides.
- **Traceability table** (`traceability_table`): one row per (BR, AC). The AC's BRs are the BR IDs its own text names in the spec index. Each row has the stories and tasks that list the AC, the commits and test files from each story's traceability report, the gate's tests tagged `@AC-xxx` or `@AC-xxx:<slice>`, and the HS IDs mapped to it with their result. The result is the first that applies:
  1. `not planned`: no task lists the AC.
  2. `fail`: a test failed.
  3. `missing`: no tagged test.
  4. `pass`: every story found the AC passing.
  5. `not passing`: otherwise.

  A BR that no AC names gets one row, with `ac: null` and `no AC`. ACs in the plan but not the index are listed too. *Claude: requirement = BR, from the AC's own text, not from the tasks' `br_ids`, because those are per task, not per AC. Flag if wrong.*
- **Summary** (`summarize_evidence(evidence, summarize=None)`):
  - `Summarizer` = a callable taking the facts (without a summary) and returning text. The factory adds `AI-written summary (not evidence):` (`SUMMARY_LABEL`, once, via `label_summary`).
  - No callable, or empty text → `not available`.
  - An exception → `not available`, plus `evidence_summary_failed` naming only the error's class. The pack is still written.
  - Stage 8's node (E4-S4) will wire a real session.
- **Write** (`write_evidence`):
  - `pack.json` (`summary` first, then the facts and `facts_hash`), `evidence.md` (the labelled summary under the title, then tables), and `files/` (byte copies) go to `runs/<run>/reports/evidence/`.
  - The same tree goes to `evidence/<run-id>/` in the app clone. It is committed alone (`commit_paths`, subject `evidence: run <run-id>`) on `app_default_branch`; the clone must be on that branch.
  - Event `evidence_written`.
- *Claude, flag if wrong:*
  - Nothing is pushed, as for `plan/plan.md` (decision 0060); a live push is E4-S4's or E4-S5's.
  - The folder is per run, so packs of different runs do not overwrite each other.
  - Logs are copied as they are: staging logs are scrubbed when written, and test runs get no secrets.
- **Rerun** (`build_evidence`): a saved `pack.json` with the same `facts_hash` (and the app copy present) is returned `reused`. There is no summarizer call and no commit, only event `evidence_reused`. New facts, such as a new escalation, give a new pack and a new commit. The app clone's own `HEAD` is not a fact, or the pack's own commit would change it on every rerun.

## Consequences

- E4-S4's release issue can read `pack.json`'s `verdicts` and `summary`, and link `evidence.md`.
- The evidence commit lands on `main` after the staging deploy. The pack names the deployed commit (`commit`), an ancestor of the evidence commit, not the evidence commit itself.
- Rollback logs and scan reports are picked up from `reports/` once E4-S5 or a scan writes them there.
