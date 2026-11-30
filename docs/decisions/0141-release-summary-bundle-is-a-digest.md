# 0141 · The release summary session reads a digest of the facts

- Date: 2026-11-30
- Status: Accepted. Item 6 of the order agreed with the owner on 2026-11-30 ("trim the release summarizer's bundle"). What the digest keeps is Claude's (flag if wrong).
- Task: E4-S4-T2 (follow-up: "fix what the run finds")
- Brief sections: 7.13
- Changes:
  - `src/factory/release/summary.py`: `summary_facts(facts)`, used by `summary_bundle`; `TEXT_CHARS` = 300, `CUT_MARK` = ` [cut]`;
  - `src/factory/agents/prompts/release_summarizer.md`: describes the digest;
  - tests: `tests/unit/test_release_gate.py` (1 new).

## Context

In run 8 the summary bundle held the evidence pack's whole facts: 148 575 bytes, 3 166 lines of indented JSON. The cheap session read it through `read_file` 1 000 lines at a time and hit the context limit on all three tries (`session-1..3.json`: `stopped`). The release issue's summary said `not available`.

Most of the size was data the summary does not use: every AC's commit list (in the table and again in each story's traceability), 36 file hashes, 20 test log paths, each escalation's full local issue path, and the owner's answers twice (escalations and decisions).

## Decision

- `summary_bundle` puts `summary_facts(facts)` under `facts`. The evidence pack, its `facts_hash`, and `evidence.md` are unchanged; only what the session reads changes.
- What the digest keeps:
  - unchanged: the scalars (`run_id`, `commit`, `image_digest`, `pack_sha`, `format`), `verdicts`, `rebuild_rounds`, and any key it does not know;
  - `staging`: the current deploy's number, status, commit, and steps not passing; every deploy's number, status, commit, failed step, and failed check;
  - `hidden_scenarios`: everything except that each scenario keeps only `hs_id` and `passed` (the failures keep expected and actual);
  - `stories`: key, summary, merged, merge commit, review round, gate, passing test count, test tags not passing, and traceability `ok`, counts, missing and not-passing ACs;
  - `traceability`: the row count, the count per result, and only the rows whose result is not `pass` or that have a failed hidden scenario (requirement, AC, result, stories, failed HS IDs);
  - `escalations`: ID, kind, stop code, status, story, task, IDs, and question and answer cut to 300 characters plus ` [cut]` (no issue path, no times);
  - `decisions`: only those whose escalation is not listed (title and answer, cut the same way);
  - `files` and `test_logs`: counts only (and how many logs were missing).
- On run 8's facts the bundle is 31 352 bytes, 760 lines (escalations are 20 KB of it).

## Not changed

- The session still has `read_file` only, and it still fails after `attempts_per_check` tries. It is not continued after a context stop (decision 0121's scope); the smaller bundle is the fix.
