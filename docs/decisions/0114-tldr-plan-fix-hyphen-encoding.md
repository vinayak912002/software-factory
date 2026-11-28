# 0114 · The tldr Jira plan's lookup task gets the page fetcher, for the hyphen fix

- Date: 2026-11-28
- Status: Accepted (owner's choice)
- Task: E4-S4-T2
- Brief sections: 7.4, 7.10
- Changes:
  - the git-ignored Jira recording and its generator (`examples/tldr-py-to-rust-jira*`);
  - decision 0022 gains a second plan-change section with the new hashes.

  The pack's `build-input/` and the brief are unchanged.

## Context

FT-01 run `b19a1ff6-…` (run 6) stopped at issue #16 (`STUCK-CONFLICT`, escalation `c2c0f800-…`).
- The pages TLDR-8 asks for are named after commands joined with hyphens.
- But TLDR-7's `build_page_url` percent-encodes the command with the `percent-encoding` crate's `NON_ALPHANUMERIC` set, which also encodes `-`. AC-002's `tldr git commit` therefore fetches `git%2Dcommit.md`. The locked AC-002 test's mock for `/linux/git-commit.md` gets no request.
- The fix belongs in `src/fetch.rs`, which is not one of TLDR-8's files. The plan check refuses a plan file outside the task's files. There is no way to widen a task's files by answer, or to reopen a task that is done.

The defect starts in the input:
- `07-source-stack.md` says the `NON_ALPHANUMERIC` set "matches Python's `urllib.parse.quote` with no `safe` characters". That is wrong: `quote` never encodes `-`, `.`, `_`, or `~`. `04-source-codebase.md` (`get_page_url`) shows the original uses `quote(command)`.
- The Jira plan's TLDR-7 checklist repeats the `NON_ALPHANUMERIC` line, and TLDR-7's tests (AC-035, AC-037) use no hyphenated command, so TLDR-7 passed with the bug.

The owner chose to fix the Jira plan and start a fresh run, over building a way to add files by answer or stopping for the day.

## Decision

- In the generator, the task "Look up a page and print it" (TLDR-8):
  - gains `src/fetch.rs`;
  - gains one checklist item: keep `-`, `.`, `_`, and `~` unencoded in `build_page_url`, as Python's `quote` does, citing 04-source-codebase, AC-002's URL, and this decision.
- *Claude: TLDR-7's checklist line ("percent-encode the command with NON_ALPHANUMERIC") is left as it is.* The owner approved only the TLDR-8 change. In a fresh run, TLDR-7 is expected to write the same encoder, and TLDR-8 to correct it. Changing TLDR-7's line instead would fix it at the source, but its wording contradicts 07-source-stack and needs the owner's choice. Flag if it should change.
- Run 6 (`b19a1ff6-…`) ends here. Issue #16 stays open as the record of the defect. Run 7 starts on the corrected plan with today's fixes (decisions 0112 and 0113).
- *Superseded reason:* this said FT-01's done-when needs a run with no escalation. Decision 0117 (the owner, same day) replaced that target. Run 6 still had to end, because a changed Jira plan cannot be resumed (`JiraPlanChangedError`).

## Pack observation (not fixed; the pack is input)

`07-source-stack.md:42` is wrong about `NON_ALPHANUMERIC` matching `urllib.parse.quote`. It is listed for the owner, who owns the pack.
