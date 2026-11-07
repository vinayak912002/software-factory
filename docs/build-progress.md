# Build progress

| Epic | Status | Tasks done |
|---|---|---|
| E0 | Not started | 0 of 9 |
| E1 | Not started | 0 of 11 |
| E2 | Not started | 0 of 10 |
| E3 | Not started | 0 of 11 |
| E4 | Not started | 0 of 9 |
| E5 | Not started | 0 of 6 |

Next task: E0-S1-T1

---

## 2026-11-07 · Brief update §7.13 Directories · Plan change

- Commit: (pending)
- Files changed: docs/factory-brief.md, docs/build-plan.md
- Checks: n/a — plan-only session
- Decisions: none
- Issues found: none
- Open questions: none
- Notes for the next task: §7.13 adds `workspace_root`, `app_default_branch`, and three builder container mount points (`/workspace`, `/pack`, `/bundle`). E0-S2-T1 must include `workspace_root` path helpers. E0-S1-T1 must add `runs/` and `.factory-workspace/` to `.gitignore`.
- Summary of changes:
  - `docs/factory-brief.md` §6: added `app_default_branch` and `workspace_root` to factory.yaml template
  - `docs/factory-brief.md` §7.10: dry-run path updated to `<workspace_root>/runs/<run-id>/github/`
  - `docs/factory-brief.md` §7.13: new section added (directories, mount rules, cleanup, local-dev override)
  - `docs/build-plan.md` — 13 tasks updated (no new tasks added):
    - **E0-S1-T1**: `.gitignore` now covers `runs/` and `.factory-workspace/`; `factory.yaml.example` includes new fields; brief sections +7.13
    - **E0-S2-T1**: `FactoryConfig` includes `app_default_branch` and `workspace_root`; exposes workspace path helpers; brief sections +7.13
    - **E1-S4-T1**: bundle path uses `config.bundles_dir()`; brief sections +7.13; depends on E0-S2-T1 added
    - **E1-S5-T1**: three mount points declared; WORKDIR documented as app repo root; brief sections +7.13
    - **E1-S5-T2**: path checking uses `/workspace` with symlink resolution; brief sections +7.13
    - **E1-S6-T1**: worktree at `<workspace_root>/worktrees/<run-id>/<story-id>/`; added app clone and pack snapshot subtasks; brief sections +7.13
    - **E2-S4-T1**: dry-run path uses `<workspace_root>/runs/<run-id>/github/issues/`; brief sections +7.13
    - **E2-S4-T3**: dry-run file watch uses workspace path; brief sections +7.13
    - **E3-S6-T2** (renamed to "PR creation, merging, and worktree cleanup"): cleanup subtask added; dry-run PR path uses workspace_root; brief sections +7.13
    - **E4-S1-T1**: staging results stored under workspace `reports/`; brief sections +7.13
    - **E4-S2-T1**: verifier mounts `holdout/<pack-sha>/` and `verifier/<run-id>/`; no worktree mount; brief sections +7.13
    - **E4-S3-T1**: evidence paths use workspace helpers; also written to app repo `evidence/`; brief sections +7.13
    - **E4-S4-T1**: dry-run release issue path uses workspace_root; brief sections +7.13
    - **E4-S6-T1**: retro file and pack change PRs use workspace paths; brief sections +7.13

## 2026-11-07 · Planning session · Plan drafted · Plan change

- Commit: 5bc4063
- Files changed: docs/factory-brief.md, CLAUDE.md, .claude/settings.json, scripts/session_start.py, docs/build-plan.md, docs/build-progress.md
- Checks: n/a — planning session only, no code written
- Decisions: none yet
- Issues found: none
- Open questions (require answers before the listed epic):
  - Q1: Does waiting for a human (escalation, go/no-go) count toward `run_hours`? (needed before E2)
  - Q2: What should `reminder_hours` default to? (needed before E2)
  - Q3: Is `examples/leaveflow-input-pack/leaveflow-input-pack/` the correct (double-nested) pack path? (needed before E0-S5)
  - Q4: Is `task_target_minutes: 45` a hard limit or a planning guideline only? (needed before E0-S2)
  - Q5: Does `claude-agent-sdk` 0.2 shell out to the `claude` CLI, or use the Anthropic API directly? (needed before E1-S2)
- Notes for the next task: E0-S1-T1 creates pyproject.toml and the directory skeleton. The pack path is likely `examples/leaveflow-input-pack/leaveflow-input-pack/` based on the actual filesystem layout — confirm Q3 before E0-S5.
