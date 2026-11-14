# 00 — Manifest

Smoke pack for the factory's own end-to-end tests (brief §11). It has the format of a full pack but describes a tiny library. It is not a real project.

## Project

| Field | Value |
|---|---|
| `project_type` | `new_development` |
| `project_name` | tempconv |
| `target_language` | Python 3.12 |

## Documents in build-input/

| File | Purpose |
|---|---|
| `00-manifest.md` | This file |
| `01-project-overview.md` | Goals, scope, and non-goals |
| `02-business-rules.md` | Behavioural rules (BR-01 – BR-03) |
| `03-acceptance-criteria.md` | Testable criteria (AC-001 – AC-004) |
| `04-technical-design.md` | Module layout and interfaces |
| `05-test-plan.md` | Test plan |
| `06-release-plan.md` | Release steps |
| `07-autonomy-policy.md` | Autonomy limits and stop codes |

## Target codebase root

```
src/
tests/
pyproject.toml
```

All files must live under `src/` or `tests/`, or be `pyproject.toml`.
