# Jira mock tools

These scripts build and check the mock Jira input: a recording of Jira Cloud REST v3 responses (decision 0010), used for developing and testing the factory. They use only the Python standard library.

They are **interim tools**. The factory's own loader and plan checks (E0-S7-T1, E0-S7-T2) replace `check_recording.py` and `plan_rules.py`. After that, `factory check` is the authority.

| File | Role |
|---|---|
| `check_recording.py` | Replays the recording the way the loader will (follows `nextPageToken`, resolves custom fields by name, maps `hierarchyLevel`), checks API-level consistency, then runs `plan_rules.py`. |
| `plan_rules.py` | The §7.4 plan rules and the decision 0011 rules, applied to the replayed plan. Set `ALLOWED_ROOT` to match your `factory.yaml`'s `plan_checks.allowed_root_files`. |

## Commands

Run from the repository root. Use `-I` (isolated mode) because the pack is input data.

```sh
# Check a recording against a pack; prints READY or NOT READY and exits 0 or 1
python -I tools/jira_mock/check_recording.py <pack-dir> <recording-dir>
```

## Rules

- Never read the pack's `holdout/` folder.
- Fix the plan data, never the pack, when a check fails.
- `plan_rules.py` holds the root-file allow-list (`ALLOWED_ROOT`). In the factory itself that list lives in `factory.yaml` as `plan_checks.allowed_root_files`. Keep them in sync.
