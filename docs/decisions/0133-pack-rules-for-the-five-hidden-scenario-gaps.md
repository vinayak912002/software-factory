# 0133 · The pack states the five behaviours the hidden scenarios found missing

- Date: 2026-11-29
- Status: Accepted. The owner approved the wording Claude drafted. This is a change to the pack and the Jira plan, both the owner's.
- Task: E4-S4-T2 (follow-up to run 8's no-go)
- Brief sections: 4, 7.4, 7.9
- Changes, all in ignored local files, so their hashes are recorded below and in decision 0022:
  - `examples/tldr-py-to-rust/tldr-py-to-rust/build-input/02-business-rules.md`: BR-06 edited; BR-32, BR-33, BR-34, and BR-35 added;
  - `…/03-acceptance-criteria.md`: AC-050 to AC-054 added;
  - `…/08-test-plan.md`: unit rows (a new `src/config.rs` table, plus `cache.rs`, `render.rs`, and `fetch.rs`) and five integration rows;
  - `examples/tldr-py-to-rust-jira.gen.py`: tasks T4, T5, T7, T8, T15, T16, T17, and T19 carry the new ACs, rules, tests, and checklist items. T17's checklist now *skips* unsafe zip entries instead of rejecting the bundle;
  - `examples/tldr-py-to-rust-jira/search-jql-page-1.json`: regenerated.

## Context

In FT-01 run 8 (`698bb84e-…`), 5 of the 12 hidden scenarios failed. Each one tests a behaviour that `build-input/` did not describe, so the builders had nothing to follow:

| Scenario | Missing behaviour |
|---|---|
| HS-09 | an invalid `TLDR_CACHE_MAX_AGE` |
| HS-03 | an empty or non-UTF-8 cached page |
| HS-11 | CRLF pages |
| HS-01 | a missing language bundle during `--update` |
| HS-12 | unsafe zip entries during `--update` |

For HS-12, Claude had also called TLDR-29's whole-bundle reject a "security improvement" on #54. It should have flagged that this differs from the Python client. The owner answered no-go (#58, decision 0132).

## Decision

### New and changed rules

- **BR-06 (changed):** a `TLDR_CACHE_MAX_AGE` that is not a whole number of 0 or more falls back to 168, with no error.
- **BR-32:** an empty or non-UTF-8 cached page is treated as missing: it is fetched again and replaced.
- **BR-33:** CRLF pages render like LF pages, with no carriage return in the rendered output. `--markdown` stays raw.
- **BR-34:** `--update` warns about a language whose bundle is missing (404), skips it, and goes on. The exit status is unchanged.
- **BR-35:** `--update` skips an absolute, `..`, or backslash bundle entry and stores the bundle's other pages.

### New ACs and their tasks

| AC | Unit test (task) | Integration test (task) |
|---|---|---|
| AC-050 | T4 / TLDR-7 | T5 / TLDR-8 |
| AC-051 | T15 / TLDR-26 | T16 / TLDR-27 |
| AC-052 | T7 / TLDR-19 | T8 / TLDR-20 |
| AC-053 | T17 / TLDR-29 | T19 / TLDR-31 |
| AC-054 | T17 / TLDR-29 | T19 / TLDR-31 |

Each story has the plain tag (`factory check`'s rule) and each task its unit slice.

### Checks

- `factory check` → `READY`.
- The pack's `factory-tests/validate_pack.py` → `READY`.

### Independence

These rules were written from run 8's hidden-scenario results: their IDs, expected and actual values, and test names. They were not taken from the holdout file's text.
- In run 9, HS-01, HS-03, HS-09, HS-11, and HS-12 therefore check that the spec is followed. They are no longer independent findings.
- The other seven scenarios stay independent.

### Hashes

| File | SHA-256 |
|---|---|
| `build-input/02-business-rules.md` | `d51de1cbb974b3dde20f02bf08f0c21b59dda8f1de16bad0d9bd8ab2618af094` |
| `build-input/03-acceptance-criteria.md` | `09fa8d316169d520d3a1065dd4bee60d4a9588c80901ca313351cd8e07beaa63` |
| `build-input/08-test-plan.md` | `25f39cbb9bcd9be336673953c0c53079fbca5882cea184bb4a0a3eab06e01a95` |
| generator `tldr-py-to-rust-jira.gen.py` | `6f39493cad9a10500c401eab90760083fa2dd7c51affb04658a8ccd7a08bd60c` |
| `search-jql-page-1.json` | `e0877c7441c9da33a40b0ceaf37638c16b5da88339aabdb4d696ac3930211b29` |

`recording.json`, `field.json`, and `issueLinkType.json` are unchanged.

### No run started

The owner said run 9 waits for the next session. Run 9 must be a fresh run: the plan changed, so run 8 cannot resume (`JiraPlanChangedError`).
