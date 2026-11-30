# 0136 · The pack states what happens when a page cannot be cached

- Date: 2026-11-30
- Status: Accepted. The owner approved the wording Claude drafted ("go ahead"). This is a change to the pack and the Jira plan, both the owner's.
- Task: E4-S4-T2 (follow-up to decision 0134's first real coverage run)
- Brief sections: 4, 7.4, 7.9
- Changes, all in ignored local files, so their hashes are recorded below and in decision 0022:
  - `examples/tldr-py-to-rust/tldr-py-to-rust/build-input/02-business-rules.md`: BR-36 added after BR-32;
  - `…/03-acceptance-criteria.md`: AC-055 added;
  - `…/08-test-plan.md`: one `src/cache.rs` unit row and one integration row;
  - `examples/tldr-py-to-rust-jira.gen.py`: T15 (TLDR-26) and T16 (TLDR-27) carry AC-055, BR-36, the tests, and one checklist item each;
  - `examples/tldr-py-to-rust-jira/search-jql-page-1.json`: regenerated.

## Context

The first real run of `factory check --holdout-coverage` (decision 0134) found HS-05 `missing`, only partly stated by BR-05. Run 8 passed HS-05, but only because the builders happened to do it right. `04-source-codebase.md` already says the Python client's `store_page_to_cache` "swallows all exceptions", but no rule asked the Rust binary to do the same.

## Decision

- **BR-36:** if a fetched page cannot be written to the user cache (for example, the cache directory is read-only or the disk is full), the page is still rendered. The failure is not reported and does not change the exit status.
- **AC-055:** with a user cache directory that cannot be written to, `tldr ls` fetches the page, renders it to stdout, prints no error about the cache, and exits 0. *(BR-36, BR-05)*
- **Tests:**
  - unit `@AC-055:unit` in `src/cache.rs`: `store_page` into a read-only cache directory returns normally (no panic) and writes nothing;
  - integration: "Read-only user cache: `tldr ls` renders the page and exits 0" → AC-055.
- Claude wrote the rule from the source description's behaviour, not from the coverage output's words (user manual, decision 0134).

## Checks

- `factory check` → `READY`, with no checklist warning about BR-36.
- `validate_pack.py` → `READY`.
- `--holdout-coverage`: HS-05 is covered by BR-36 and AC-055 (0.0016 USD).
- Only TLDR-26 and TLDR-27 changed in the recording.

## A finding about the coverage check

On the same call, HS-07 came back `partial` (an empty `XDG_DATA_DIRS` entry). The run before had it `covered` by BR-07, and BR-07 did not change. Since 0134's addendum the request sends no `temperature`, so answers vary between calls. A single `covered` is not proof. Run the check more than once, or read each `partial` as a lead for the owner to judge. Whether HS-07 needs a rule is the owner's call; it is not changed here.

## Independence

HS-05 now checks that the spec is followed; it is no longer an independent finding. The scenarios not named in decisions 0133 and 0136 stay independent.

## Hashes

| File | SHA-256 |
|---|---|
| `build-input/02-business-rules.md` | `7d18b210a5876e8d93979e65ae089f36c94f5b038520dedde69d64b265467643` |
| `build-input/03-acceptance-criteria.md` | `a8bcc2eb9a227f5ce23ac88c02ee1edb0749f53a86b032e48e72347ed6b6dcfd` |
| `build-input/08-test-plan.md` | `9d0f9bdf68fd34ed93f139c7ff1f531b4f91d322325f5c0cd72d8012b317fb6e` |
| generator `tldr-py-to-rust-jira.gen.py` | `481c0f901803aacdc0431b8de3d2781cfa4eadb8f33c1ad9139faa2c795f7d14` |
| `search-jql-page-1.json` | `7af6aca11c78e785549edc35a4182d153bd272bb6d126838a135b15965f8d2dd` |
