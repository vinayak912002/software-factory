# 0140 · FT-01's final check reads ACs, not the "no AC" BR rows

- Date: 2026-11-30
- Status: Accepted. Item 4 of the order agreed with the owner on 2026-11-30 ("the traceability row with no AC"). The fix is Claude's (flag if wrong).
- Task: E4-S4-T2 (follow-up: "fix what the run finds")
- Brief sections: 7.13
- Changes:
  - `tests/fault_injection/test_ft01_input_pack.py`: `ac_results(rows)`, used by the final check;
  - tests: new `tests/fault_injection/test_ft01_input_checks.py` (2).

## Context

The evidence pack's traceability table (decision 0090) has one row per (BR, AC). A BR that no AC names gets its own row with `ac: None` and result `no AC`. That row is a fact the owner should see at the gate.

In run 8 the FT-01 harness built `{row["ac"]: row["result"]}` from every row. The `None` key made `set(results) == acs` fail, even if every AC had passed. In the current pack, the only such BR is **BR-27**, the zip bundle base URL (`TLDR_DOWNLOAD_CACHE_LOCATION`).

## Decision

- **The table stays as it is.** The "no AC" row is correct evidence.
- **The harness reads ACs only.** `ac_results(rows)` returns `{AC: result}` from the rows that have an AC, plus the list of BRs with no AC.
  - FT-01's done-when ("all of the pack's ACs pass") is checked on the first. An AC that names two BRs has two rows; they must agree.
  - The BRs with no AC are printed, not failed.
- **Pack observation for the owner:** BR-27 has no AC, so no test is required to check `TLDR_DOWNLOAD_CACHE_LOCATION`. Adding an AC would change the pack, so it is the owner's call.
