# 0006 · Pack path and the `examples/` folder

- Date: 2026-11-12
- Status: Accepted (owner)
- Brief sections: 2, 6

## Decision

- The LeaveFlow pack stays at its nested path, `examples/leaveflow-input-pack/leaveflow-input-pack/`. `pack_path` in `factory.yaml` points there. This answers open question Q3.
- `examples/` is not committed to the factory repository and is listed in `.gitignore`. The generated LeaveFlow Jira recording (`examples/leaveflow-jira/`, decision 0010) lives there too; its SHA-256 and counts are recorded in a decision record when E0-S7-T3 generates it.

## Why

The owner said not to commit `examples/`. Ignoring it keeps `git status` clean, so the session-start check in §13.3 does not report a mismatch every session.

## Consequence

A fresh clone of the factory repository does not contain the pack or the Jira plan. They must be supplied locally before `factory check` or a run.
