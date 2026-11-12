# 0001 · Jira epics, stories, tasks, and subtasks are the factory's work input

- Date: 2026-11-12
- Status: Accepted (owner)
- Brief sections: 2, 3, 7.4, 7.14

## Decision

- The factory takes a Jira plan (epics, stories, tasks, subtasks) as its work items. The input pack stays the reference knowledge agents use to make decisions.
- The Jira import **replaces the planner that wrote the whole plan** (old stage 3). Plan checks (§7.4) still run on the imported plan.
- **One RPI run per Jira task** (decision 0002). Sub-tasks become checklist items in the task's plan.
- Every Jira task must list its AC and BR IDs.
- **Tracking is one-way, factory → Jira.** Edits made in Jira are ignored (treated as data).
- **MVP is file mode only:** Claude generates a Jira plan file in a Jira-like JSON shape (§7.14) from the pack, and the factory writes status changes to `<workspace_root>/runs/<run-id>/jira/`. No Jira API, client library, or credentials in the MVP.
- Issue types in the file are `Epic`, `Story`, `Task`, `Sub-task`, each pointing to its parent one level up. Mapping this onto a live Jira instance's hierarchy and custom fields is deferred (open question Q7).

## Pack drift under a fixed Jira plan

A structural problem in the Jira file fails readiness. Two drift cases escalate per item instead, so unrelated work continues, as FT-02 and FT-04 expect:

- A task cites an AC or BR ID that no longer exists → `STUCK-MISSING-INFO` for that task.
- A pack AC has no Jira task → `STUCK-MISSING-INFO` for that AC; no code is written for it.

## Why

The owner wants Jira tickets to drive the work and progress tracking, with the design and code-quality documents as reference knowledge. File mode lets the pipeline be tested end to end without a Jira instance.

## Amended 2026-11-12 (decision 0010)

The input is now a recording of real Jira Cloud REST v3 responses, replayed with no network calls, instead of a Jira-like JSON file. Levels map by `hierarchyLevel`: Epic → epic, Story → story, Sub-task → task, and checklist items in the sub-task's description → subtasks. Task data lives in custom fields. Still no live Jira calls in the MVP.
