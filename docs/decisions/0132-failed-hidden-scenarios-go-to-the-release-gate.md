# 0132 · Failed hidden scenarios go to the release gate; the owner reopens stories there

- Date: 2026-11-29
- Status: Accepted (owner chose "go to the gate now").
- Task: E4-S4-T2
- Brief sections: 7.9, 7.14
- Changes:
  - `release/verifier.py` (`verify_hidden_scenarios(reopen=)`; `False` reopens nothing);
  - `tests/fault_injection/test_ft01_input_pack.py` (stage 7 passes `reopen=False` and returns no reopened stories);
  - tests: `test_verifier.py` (+1).

## Context

In FT-01 run 8 (`698bb84e-…`), all 10 stories merged, staging deployed, and the isolated holdout writer wrote tests for the 12 hidden scenarios (0131). 7 passed and 5 failed. All 5 are real differences from the expected behaviour:

| Scenario | Expected | The build |
|---|---|---|
| HS-03 | an empty or bad-UTF-8 cache entry is fetched again | serves it |
| HS-09 | an invalid `TLDR_CACHE_MAX_AGE` (`-1`, `soon`) uses the default | exits 1 with an error |
| HS-11 | a CRLF page renders with no `\r` | keeps 7 `\r` |
| HS-01 | `--update` reports a missing language bundle (404) and skips it | exits 1 |
| HS-12 | unsafe zip entries are not extracted, and the update goes on | rejects the whole bundle and exits 1 (TLDR-29's plan, passed on #54) |

`verify_hidden_scenarios` reopened TLDR-18, TLDR-25, and TLDR-28 (ACs 006, 007, 014, 033) as `needs_rebuild`. Then the run looped:
- the graph sent the run back to `build`, which skips done tasks;
- staging and the saved scenario report were reused;
- the same stories were reopened.

The loop ran 19 times in seconds, with no session and no cost, until Claude stopped it. The factory has no path yet that turns a failed scenario into build work, since the builders may see only AC IDs.

## Decision

- **Until such a path exists, failed scenarios go to the release gate.** Stage 7 calls `verify_hidden_scenarios(..., reopen=False)`: the report is saved and the failures are evidence, but no story is reopened.
- **The owner decides at the gate.**
  - A `no-go` that names stories reopens them, as decision 0091 does already. With no rebuild path, that ends the run's work for now.
  - A `go` releases with the failures on record.
- **Unchanged:** `reopen=True` stays the default, and the smoke fault tests still reopen.
- **Follow-up (for the owner to plan):** a rebuild path. Each failed scenario's ACs become a fix task in its story, carrying AC IDs and the failure kind only, never the scenario text; the story is then rebuilt and verified again. A guard on the reopen loop belongs with it.
- **Run 8 repair (owner OK'd):**
  - TLDR-18, TLDR-25, and TLDR-28 were set back to `done`;
  - the saved report `reports/hidden-scenarios/8762960e18d7.json` keeps the reopened list it was written with, as the record;
  - the restart goes from staging (reused) to the evidence gate.
