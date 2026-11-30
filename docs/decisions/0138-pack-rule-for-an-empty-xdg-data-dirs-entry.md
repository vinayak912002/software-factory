# 0138 · An empty `XDG_DATA_DIRS` entry is skipped

- Date: 2026-11-30
- Status: Accepted. The owner chose option (a), "skipped", over (b), "the current directory". This is a change to the pack and the Jira plan, both the owner's.
- Task: E4-S4-T2 (follow-up to decision 0136's coverage run)
- Brief sections: 4, 7.4, 7.9
- Changes, all in ignored local files, so their hashes are recorded below and in decision 0022:
  - `…/build-input/02-business-rules.md`: one sentence added to BR-07;
  - `…/03-acceptance-criteria.md`: AC-056 added;
  - `…/08-test-plan.md`: one `src/cache.rs` unit row and one integration row;
  - `examples/tldr-py-to-rust-jira.gen.py`: T15 (TLDR-26) and T16 (TLDR-27) carry AC-056 and its tests, and T15 gets one checklist item;
  - `examples/tldr-py-to-rust-jira/search-jql-page-1.json`: regenerated.

## Context

The coverage check found HS-07 `partial`: nothing says how an empty `XDG_DATA_DIRS` entry is handled. The source description says only "first `XDG_DATA_DIRS` entry with a `tldr/` subdir". Two readings fit it:
- **(a)** the XDG spec, where empty and relative entries are invalid and ignored;
- **(b)** a literal port of Python, where `Path('') / 'tldr'` is `./tldr`.

Claude may not open `holdout/`, so the owner chose.

## Decision

- **BR-07 (added sentence):** "An empty or relative entry of `XDG_DATA_DIRS` is skipped: it never refers to the current directory."
- **AC-056:** with `XDG_DATA_DIRS` holding an empty entry (for example `:/opt/share`) and a `tldr` directory in the current directory, `tldr ls` does not use the current directory's `tldr`. It uses `/opt/share/tldr` when that exists. *(BR-07)*
- **Tests:**
  - unit `@AC-056:unit`: `system_cache` skips empty and relative entries and returns the first absolute entry with a `tldr` directory;
  - integration: `XDG_DATA_DIRS=:<dir>` with a `./tldr` folder takes the system cache from `<dir>` → AC-056.

## Checks

- `factory check` → `READY`.
- `validate_pack.py` → `READY`.
- `--holdout-coverage`: all 12 scenarios covered; HS-07 is covered by BR-07 and AC-056 (0.0016 USD). This is one call, and answers vary between calls (0136), so the three-call check before run 9 still applies.
- Only TLDR-26 and TLDR-27 changed in the recording.

## Independence

HS-07 now checks that the spec is followed. The scenarios not named in decisions 0133, 0136, and 0138 stay independent: HS-02, HS-04, HS-06, HS-08, and HS-10.

## Hashes

| File | SHA-256 |
|---|---|
| `build-input/02-business-rules.md` | `f661025620b1f0bd6a34f74365281f32b4f0847f3660595a1ad07aff7584373f` |
| `build-input/03-acceptance-criteria.md` | `d4520c6c427790ac6ca609a051720fbab21a3dd2a0e3ac4b39fae2d482d4bd01` |
| `build-input/08-test-plan.md` | `c40e2e1405bc776ca128cb9015152303bb67212d4585d2992515c3c24d7c82ef` |
| generator `tldr-py-to-rust-jira.gen.py` | `b85d06360e4ed00f58c9021022301b2237547554b9cc6f7bebceb4fb88656acf` |
| `search-jql-page-1.json` | `3bd4da38240e88de31cab5181ae87e2164bde8af807de1da15193c8ff254ee03` |
