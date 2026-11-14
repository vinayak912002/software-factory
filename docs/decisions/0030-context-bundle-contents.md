# 0030 · Context bundle contents: design documents and engineering rules from `factory.yaml`

- Date: 2026-11-14
- Status: Accepted (owner decision on items 1 and 2; items 3 to 9 are choices made inside the task, flag if wrong)
- Brief sections: 6, 7.5, 7.13, 7.15
- Task: E1-S4-T1

## Context

§7.5 puts "the needed sections of the API, data, and backend design documents" in every base bundle, and "the pack's engineering rules" in the critique bundle. §2 lets packs have any document set, and no pack names documents of those kinds. The tldr pack has `06-technical-design.md` and `07-source-stack.md`, and its nearest rules are `10-autonomy-policy.md` "Rules", `05-equivalence-criteria.md` "Allowed deviations", and `06-technical-design.md` "Code structure". The code has no way to tell which documents these are. The owner was asked and chose the recommended options.

## Decision

1. **Source (owner).** A new optional `factory.yaml` block, set per pack:

   ```yaml
   bundles:
     design_docs: [06-technical-design.md, 07-source-stack.md]
     engineering_rules: ["10-autonomy-policy.md#Rules", "05-equivalence-criteria.md#Allowed deviations"]
   ```

   Both default to `[]`. Entries are files relative to `build-input/` (no absolute paths, `..`, or `\`). A rule is `<file>#<heading>`, with the heading normalised as `get_section` does. The config rejects malformed entries. The bundle builder raises `BundleError` when a listed document has no sections in the index, or a rule section is unknown or ambiguous. The pack format is unchanged.
2. **Selection (owner).** A design section goes into a task's base bundle only if it names one of the task's files or one of its linked AC/BR IDs. Agents can fetch anything else with `get_section`.
3. **Own text.** Index sections include their subsections, so a document's level-1 section contains every match in it. A section is therefore matched on its **own text**, the part before its first subsection. A matched section is quoted **whole**, exactly as `get_section` returns it. A section inside one already quoted is skipped. File names match only as whole paths: `src/cache.rs` matches, and `cache.rs` does not match `src/cache.rs`.
4. **Step bundles** (§7.5 table, plus decision 0029):
   - research: the base, plus `questions`.
   - plan: the base, plus `questions`, plus `research_note`.
   - critique: the base, plus `plan` and `engineering_rules`. It never includes the research note or the questions, which are research-session output.
   - implement: the base, plus `approved_plan` and `critic_findings`.
5. **Research-note citations.** The research note cites pack text in two keys, `ids` (a list of IDs) and `sections` (a list of `{file, heading}`). E1-S6-T2's `ResearchNote` must use these names (`NOTE_IDS_KEY`, `NOTE_SECTIONS_KEY`). The plan bundle replaces each cited ID with `{id, file, heading, text}` and each section with `{file, heading, text}`, all exact index text. Other keys are copied as they are. An unknown citation is a `BundleError`, although research validation in E1-S6-T2 should catch it first.
6. **Done criteria** are the task's locked test IDs (`@AC-001:unit`). §7.15 makes a task done when they pass. Subtasks are the Jira checklist items.
7. **Handoff records and interfaces.** The caller passes the records it found by exact lookup (E1-S7). The bundle copies them as plain JSON. The interfaces a task calls come from those records' `agentNotes.interfaces`, because Jira has no interface field.
8. **Paths.** Bundles hold no absolute paths. Spec files are relative to `build-input/`, task files to the app root, and the test log to `workspace_root`. A task file that is absolute, contains `..` or `\`, or starts with `holdout/` is a `BundleError`. A test log outside `workspace_root`, or under its `holdout/` or `verifier/` folders, is a `BundleError`. Question files that are symlinks or invalid are skipped. `import_questions` reports them.
9. **Files.** Each bundle is written to `config.bundles_dir(run_id, story_key) / f"{task_key}.{step}.json"`, under a temporary name first and then renamed. Run, story, and task IDs are Jira keys, as in `RunState`. Each bundle starts with `"schema": "factory-bundle/1"` and `"step"`.

## Consequences

- The local `factory.yaml` for the tldr pack sets the five entries above, plus `06-technical-design.md#Code structure` as a rule. `factory.yaml.example` and the brief's §6 template have the empty block.
- `factory check` does not check the `bundles` entries yet. A wrong entry fails at the first bundle. A later readiness task could check them earlier.
- The revise-loop additions to the plan bundle (critic findings, test log) are left to E1 RPI tasks. The test log is already in every base bundle when given.
