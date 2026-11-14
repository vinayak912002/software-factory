# 0021 · Plan checks: how the §7.4 rules are applied

- Date: 2026-11-14
- Status: Accepted (interpretations; the owner may overturn any of them)
- Brief sections: 7.4, 7.14
- Builds on: decisions 0010, 0011, 0020
- Task: E0-S7-T2

## Context

`src/factory/checks/plan_checks.py` applies the §7.4 content rules to a plan loaded by E0-S7-T1. The brief and decision 0011 leave a few details open. This record states how each one is handled.

## Decisions

1. **Codebase roots come from the manifest.** A codebase root is declared by any section of `00-manifest.md` whose heading contains "codebase root" (for example "Target codebase root" or "Source codebase root"). Only entries ending in `/` inside that section's fenced code blocks count as folder roots. Root files listed there (for example `Cargo.toml`) are allowed only through `plan_checks.allowed_root_files`, as decision 0011 Q11 says. A source root with no fenced list (the source is not checked out) adds nothing. If the manifest declares no root folder, readiness fails. Other documents, such as the technical design's "Code structure" section, are not read for roots. For the real pack, both places list `src/` and `tests/`.
2. **The test folder is `tests/`.** This is the folder named in decision 0011 and brief §7.5. A file under it fails, even though `tests/` is also a codebase root.
3. **`allowed_root_files` globs match one path part at a time.** `*` never crosses a `/`. So `.github/workflows/*.yml` matches `.github/workflows/ci.yml` but not `.github/workflows/a/b.yml`, and `**` is not supported. Matching is case-sensitive (`fnmatchcase`).
4. **File rules.** A task lists 1 to 8 files with no duplicates. Each file must be a relative POSIX path, with no `..`, `.`, empty parts, `\` or `:`.
5. **Dependencies.** A task may depend only on tasks. A `Blocks` link from a task to a story or epic fails, which closes the gap decision 0020 left open. Cycles are found with Kahn's topological sort. Each separate cycle is reported once, starting from its lowest key, for example `PROJ-3 -> PROJ-4 -> PROJ-3`.
6. **What is a readiness problem and what is a drift finding:**
   - These are drift findings (`STUCK-MISSING-INFO`), one per item, and they do not fail readiness: an AC or BR on a task that the pack does not define (finding for that task), and a pack AC that no task cites (finding for that AC).
   - "Every AC belongs to exactly one story" fails readiness only when an AC is in more than one story. An AC in no story is the drift finding above.
   - The rules about the ACs a task cites (BR coverage from AC citations, AC ownership, the plain-tag rule) use only the ACs the pack defines. An unknown AC is reported once, as drift.
   - A pack BR cited by no task fails readiness (decision 0011 Q12).
7. **`factory check` output.** The output starts with `READY` or `NOT READY` and its problems. Drift findings follow under the line `Drift findings (each escalates on its own; the run still starts):`, as `- STUCK-MISSING-INFO <task or AC>: <message>`. With no findings, a ready plan prints only `READY`. Findings do not change the exit code.
8. **The pack and the plan are checked together.** `factory check` reports pack problems and plan problems in one list. Plan checks are skipped only when the pack folder does not exist. If the pack cannot be indexed, or the recording cannot be loaded, those errors are reported and the content rules are not run.
9. **No file-conflict rule.** The interim checker also failed when two tasks in different stories listed the same file with no dependency between them. §7.4 and the E0-S7-T2 plan do not list this rule, so it is not implemented here. Story scheduling (E3) is the place for it if the owner wants it.

## Fixtures

- `tests/fixtures/ready-pack/build-input/00-manifest.md` now declares a target codebase root (`src/`, `tests/`).
- `tests/fixtures/jira/ready-recording/` is a copy of `valid-recording` with BR-03 on PROJ-6, so it matches `ready-pack`. `valid-recording` is unchanged because the loader tests rely on its `null` Business rules field.
- `tests/fixtures/jira/broken-recording/` is a copy of `ready-recording` with five faults:
  - PROJ-3 lists 9 files, one of them `lib/extra.py`, which is outside the roots.
  - PROJ-6 has no risk.
  - PROJ-6 also cites AC-001, so AC-001 is in two stories.
  - A `Blocks` link 20002, stored on both issues, makes PROJ-3 blocked by PROJ-4, which forms a cycle.
