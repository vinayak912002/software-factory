# 0106 · The edit guard does not read a `sed -e` script as a file

- Date: 2026-11-28
- Status: Accepted. Claude chose this as a guard bug fix that keeps the policy as it is; flag if wrong.
- Task: E4-S4-T2
- Brief sections: 7.10
- Changes:
  - `agents/guard_checks.py` (`_SCRIPT_OPTIONS`, `_drop_option_values`, the `sed`/`perl` branch of `_terminal_writes`);
  - `tests/unit/test_hooks.py` (+5 cases).

  No change to the pack or the brief.

## Context

In FT-01 run `b19a1ff6-…`, TLDR-6's reopened writer round (decision 0105) ran this command:

```
sed -i -e '22s/let server/let mut server/' -e '48s/…/' … tests/lookup_cli.rs
```

`guard_edit` blocked it with this reason:

```
22s/let server/let mut server/ is not one of this session's files
```

The guard knew that `-e` meant the script was given. But `_operands` dropped only the option names, not their values, so it read each script as a file the command writes.

The writer then made the same eight edits with `file_editor`, its commit was correct, and the fresh review approved it. Even so, any guard block in stage 4 escalates `STUCK-POLICY` (decision 0062), so the run opened issue #8 (`73c1c8a4-…`).

## Decision

- For `sed -i` and `perl -i`, the argument after `-e`, `-f`, `--expression`, or `--file` (before `--`) is dropped before reading the files written.
- When no such option is given, the first operand is still the script.
- Every other operand is still checked as a file the command writes. So `sed -i -e … <plan file> src/other.py` and `sed -i -f s.sed src/other.py` are still blocked, and the policy is unchanged.

## Not changed (owner's)

- A guard block still escalates, even when the agent recovered from it.
- `perl -pi` (bundled `-i`) is not read as an in-place edit. The guard's test only matches an argument starting with `-i`. This is a looser case found while here. Tightening it is left to the owner.
