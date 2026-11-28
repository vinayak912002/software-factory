# 0113 · Smaller bundles: a cut test log, no empty handoff records

- Date: 2026-11-28
- Status: Accepted. The owner chose both trims. Claude chose the details below; flag if wrong.
- Task: E4-S4-T2
- Brief sections: 7.5, 7.8
- Changes:
  - `spec/bundles.py` (`trim_test_log`, `LOG_SECTION_TAIL`, `has_handoff_content`, `BUNDLE_KEY_ORDER`, `ordered_bundle`; `BundleBuilder.base` and `_write` use them);
  - `tests/unit/test_bundles.py` (+3, 1 changed).

  No change to the pack or the brief.

## Context

In FT-01 run `b19a1ff6-…`, TLDR-8's research bundle was 108.9 KB:
- **Test log: 65 KB.** The baseline test log was copied whole. Its 7 failing `cargo test` sections each recompile and print the same warnings again.
- **Handoff records: 23 KB.** There were 54 of them. Most were stopped or failed critic and researcher sessions with no notes, no commit, and no tests.

The researcher reads that bundle first. It used about 35 000 of the about 52 000 tokens it may use before its context stop (decision 0048).
- Five sessions in a row stopped at the context limit (0110 lifts the cap).
- Each one read the bundle again and was left with little room for new reading.
- The summaries show no progress from one session to the next.

## Decision

- **Test log** (`trim_test_log`; every bundle that carries `test_log`). A section is its opening `=== <kind> <name>: <command>` line, the output, and its closing `=== <kind> <name>: <result> (...)` line.
  - A section whose result is `pass` keeps only its two headers.
  - A failing section keeps its last 30 output lines (`LOG_SECTION_TAIL`). That is where cargo and pytest print the failures and the result.
  - **Claude's addition:** from the cut part, each line starting with `error` is kept, with the `-->` location line after it. A compile error is printed near the top, and the implementer's retry needs it.
  - Each cut says how many lines it left out. Lines outside sections are kept. The log file itself is unchanged.
- **Handoff records** (`has_handoff_content`). A record with no agent notes, no `verified.commit`, and no `verified.tests` is left out of the bundle. Every record is still checked as plain JSON first, so an invalid one is still refused.

- **Key order** (`BUNDLE_KEY_ORDER`, `ordered_bundle`; *Claude's choice, flag if wrong*). Every RPI bundle now starts with what the step works from, then answers, then reference text and logs:
  1. `schema`, `step`, `run_id`, `task`;
  2. `previous_session`, `revision`, `critic_findings`, `previous_note_problems`;
  3. `research_note`, `plan`, `approved_plan`;
  4. `decisions`, `questions`;
  5. `spec`, `design_sections`, `engineering_rules`, `handoff_records`, `test_log`.

  Before, keys came in build order, so the step's own input was written last.
  - After the two trims, TLDR-8's planner stopped at its context limit four times in a row (0.04 USD).
  - Each session read the 56 KB bundle from the top and ran out before `research_note`, the last key. Its summaries list that key as "left" every time.

## Result

On run 6's TLDR-8 research bundle:

| Part | Before | After |
|---|---|---|
| Whole bundle | 108.9 KB | 32.1 KB |
| Test log | 65 KB | 7.5 KB |
| Handoff records | 54 | 8 |

Each failing section still shows the failing test's name, its panic message, and `test result`.

## Not changed

- The stage-4 test writer and reviewer bundles, and the code-review bundles, are built in their own modules. They do not copy the RPI test log.
- A committed implementer's handoff record is still checked against the session's own diff, not the commit. So TLDR-7's `implementer/2` was saved `failed`, because its notes named files that only the commit had. It is left for a later decision.
