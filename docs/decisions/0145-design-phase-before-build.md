# 0145 · Two phases: Phase A makes the middle layer, Phase B builds only from it

- Date: 2026-12-06
- Status: Accepted (direction and the choices below are the owner's; the mechanics are Claude's, flag if wrong). Plan change: new epic E6.
- Task: plan change (no task; next task stays E4-S4-T2)
- Brief sections: 2, 3, 7.3, 7.4, 7.5, 7.6, 7.10, 7.12, 7.13, 7.14
- Picture: `factory-flow.html` in the repository root (not committed) shows the target: inputs → middle layer → outputs.

## Context

Today the build reads the pack and the Jira plan directly: the spec index and context bundles cut BR/AC text and design sections out of `build-input/` for each session, and the run plan comes from a Jira recording. The owner wants a middle layer between the documents and the build. In the owner's words: "these intermediate files should act as the input to the factory … there should be two parts: the first part will take the documents and make the middle layer; after everything in the middle layer is approved by humans the building part will start, in which the RPI cycle will run", and "the phase 2 should take the phase 1 output as its input".

## Decision

The owner chose:

1. **Two phases.** Phase A (design) turns the inputs into the middle layer. Phase B (build: tests, RPI, verify, staging, evidence, release) starts only after a person approves the whole middle layer, and **its only input is that approved layer** (plus `factory.yaml`, `.env`, and owner answers given during Phase B). The hidden scenarios stay outside both phases' build agents: only the isolated verifier reads them, as today (§7.9).
2. **The code knowledge graph is model-written** (no parser dependency). Because a model can invent facts, code checks every claim it can: every file exists, every named symbol appears in its file's text, every edge joins two known nodes.
3. **Use cases, data model, architecture, and the work plan are written by agent sessions and checked by code**, then reviewed by a fresh read-only reviewer session (approve or reject with cited findings, like stage 4). Rewrites are capped like `limits.test_rewrites`; past the cap the artifact escalates `STUCK-RETRY-LIMIT`.
4. **Format: JSON is the source of truth, Mermaid is rendered from it by code** for people. No new dependency; GitHub renders Mermaid.

The code checks and the reviewer make each artifact fit to show; the owner's approval makes the layer fit to build from. One approval issue covers the whole layer.

## The middle layer

| Artifact | Made by | IDs | Replaces in Phase B |
|---|---|---|---|
| Requirements catalogue | Code, verbatim: every BR, AC, D row, the test plan, the engineering-rule sections, the technical-design sections, the release plan's definition of done | BR/AC/D (unchanged) | the pack (`/pack`, `parse_pack` on `build-input/`) |
| Code knowledge graph | Writer session, checked by code | `CG-<n>` | grepping the source |
| Use cases | Writer session | `UC-xx` | — |
| Data model | Writer session | `EN-xx` | — |
| Architecture | Writer session | `CMP-xx` | the manifest's codebase roots as the only structure |
| Work plan (epics, stories, tasks: ACs, BRs, files, test IDs, risk, blocks, checklist) | Planner session, checked by the existing plan checks (§7.4) and the architecture | Jira-style keys | the Jira recording |
| Design decisions | Writers, where the inputs are silent | `DD-xx` | — |

Each is `runs/<run>/design/<artifact>.json` plus `<artifact>.md` (Mermaid where it has a diagram).

## Mechanics (Claude's, flag if wrong)

- **Stages.** `trigger → readiness → spec_index → design → design_approval → plan_import → tests → …`. `readiness` checks the pack; a Jira recording becomes optional. `design` runs the writers in order (catalogue, code graph, use cases, data model, architecture, work plan); the work planner gets an existing Jira recording as a starting point when `jira.recording_dir` is set. `plan_import` builds the run plan from the approved work plan only, and `JiraProgress` writes the plan's issues and their statuses (file mode now; live Jira stays Q7).
- **Approval.** One GitHub issue, label `factory-design`: the `DD-xx` decisions first, then each artifact's diagram or table and its reviewer verdict. Answers: `pass` · `revise: <artifact>: <feedback>` (that artifact's writer, then its reviewer, then every later artifact that depends on it, then a new approval round) · `block: <reason>` (run stopped).
- **Phase B sees only the approved snapshot.** On `pass` the layer is frozen as `<workspace_root>/design/<design-sha>/` (read-only, like `snapshot_pack`) and committed to the app repo under `docs/design/`. Builder containers mount it as `/design` instead of `/pack`; the spec index, the MCP server, every bundle, the test writer's test plan, and the critic's engineering rules are built from it. A changed pack after approval changes nothing in Phase B; a new run (or a `revise`) is the only way in.
- **Phase B reads design.** Bundles carry the slice for their work (use cases of the task's ACs, the components owning its files, their entities, code-graph neighbours); the MCP server adds `get_use_case`, `get_entity`, `get_component`, `query_code_graph`; critic and code reviewer may cite design IDs. A plan that needs to change the approved architecture raises a question instead of deviating.
- **Living design.** After each story merges, the code graph is refreshed for the changed files (same writer and checks, scoped); the refresh is recorded but does not reopen approval. The evidence pack carries the approved snapshot and every refresh.

## Consequences

- Brief §2 (the Jira plan is no longer a required input), §3 (two phases, new stages), §7.3 (design IDs), §7.4 (plan checks run on the work plan), §7.5 (bundles from the snapshot), §7.6 (roles `code_graph_writer`, `design_writer`, `work_planner`, `design_reviewer`), §7.12 (design in the evidence pack), §7.13 (`design/` folders), §7.14 (Jira becomes an output). Updated in E6-S1-T1.
- About 10 more sessions per run (5 writers, 5 reviewers; cheap and moderate tiers); measured in E6-S5-T1.
- One more human gate per run, before any code is written.
- The factory's existing Jira-recording path (`import_plan`, `factory check --jira`) stays for the readiness check and as the work planner's optional seed.
- Answers Q13 (the work plan moves into Phase A). Q14 (E6 before or after E5) stays open.
