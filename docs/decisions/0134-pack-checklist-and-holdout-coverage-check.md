# 0134 · `factory check` warns about unstated behaviour and can check holdout coverage

- Date: 2026-11-29
- Status: Accepted. The owner chose these two checks, after Claude suggested four ways to find spec gaps before a run. Claude chose the details (flag if wrong).
- Task: E4-S4-T2 follow-up (new work, not in the build plan: a plan change for the owner to place)
- Brief sections: 2, 7.4, 7.9
- Changes:
  - `checks/pack_checklist.py` (new);
  - `checks/holdout_coverage.py` (new);
  - `cli.py` (the checklist after the verdict; `--holdout-coverage`);
  - `docs/user-manual.md` §6 and the command table;
  - tests: `test_pack_checks_0134.py` (new, 10).

## Context

FT-01 run 8 cost 2.43 USD and many hours. Its last stage found five hidden scenarios the spec never described (decision 0133). Run 8 showed that such gaps could have been found from the pack alone, for cents and before any build tokens were spent.

## Decision

### The pack checklist

`factory check` prints its warnings after the verdict. It makes no model call and never fails readiness. Each check looks at the business rules:

| Code | The rule… |
|---|---|
| `env-invalid` | names a backticked `UPPER_CASE` variable with no invalid-value word |
| `network-errors` | downloads or fetches with no word for a 404, timeout, or failure |
| `archive-paths` | extracts an archive with no word for unsafe paths |
| `file-content` | reads a stored file with no word for an empty, missing, or unreadable file |
| `line-endings` | renders text with no word for CRLF |

- **Another rule can answer.** A rule passes when it, or another rule that shares one of its trigger words or the same variable, has an answer word. For the two topic checks (`archive-paths`, `line-endings`), any rule on the topic can answer, and the warning is given once, naming every rule.
- **A default is not an answer.** It says what an unset value does, not an invalid one.
- **Measured on the tldr pack:**
  - *Before decision 0133*, the checklist flags all five of run 8's gaps: `BR-06` env-invalid (HS-09), `BR-08` network (HS-01), archive (HS-12), `BR-09` file-content (HS-03), and line-endings (HS-11). It also gives other hints.
  - *After 0133*, the network, file, archive, and line-ending hints for those gaps are gone. Two broad network hints and some `env-invalid` hints remain.

### The holdout coverage check

`factory check --holdout-coverage` makes one model call through the LLM proxy (`/v1/chat/completions`, the admin key, tier `moderate`). The call is given the hidden scenarios and every BR and AC.

- **The answer.** It returns JSON: per scenario a status (`covered`, `partial`, or `missing`), the IDs that state it, and what is missing.
- **Checking the answer.** It is checked: every scenario once, known IDs only. A refused answer is asked again with its faults, up to 3 tries; then `not available`.
- **Output.** It is printed, with the cost, and saved as `<workspace_root>/reports/holdout-coverage/<pack-sha12>.json`.
- **It is for the owner only.** The output names scenario behaviour, so nothing feeds it to a builder session, and the user manual says not to copy it into the pack word for word.
- **It never fails readiness,** and it runs only when asked.

### Not yet run against the real proxy

Docker was stopped when this was built, so the coverage check has been tested only with a fake model. Run it once with `llm-proxy` up, on the pack before and after 0133: the pre-0133 copy is in Claude's scratchpad for this session, or can be rebuilt from 0133's list.

### Not done

- The spec gap review against the source description (Claude's suggestion 2).
- Hidden scenarios after each story merges (suggestion 4).
