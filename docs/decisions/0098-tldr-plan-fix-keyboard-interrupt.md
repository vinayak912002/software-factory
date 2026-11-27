# 0098 · The tldr Jira plan's keyboard-interrupt task moves into the lookup task

- Date: 2026-11-27
- Status: Accepted (owner's choice)
- Task: E4-S4-T2
- Brief sections: 7.4, 7.10
- Changes: the git-ignored Jira recording and its generator (`examples/tldr-py-to-rust-jira*`); decision 0022 gains a plan-change section with the new hashes. The pack's `build-input/` and the brief are unchanged.

## Context

FT-01 run `659086a5-…` found two defects in the input. The factory handled both as designed:

1. `06-technical-design.md` has `main.rs` install a `ctrlc` handler, but its dependency list leaves `ctrlc` out, and autonomy rule 3 needs the owner's approval. The researcher raised `STUCK-MISSING-INFO`, and the owner approved `ctrlc` (escalation `709b84c1-…`, decision 0096).
2. The Jira plan gave AC-044 (SIGINT during a page lookup prints a notice and exits 0) to TLDR-5, the first story's last task. The page lookup is built two tasks later, by a task that depended on TLDR-5. The locked AC-044 test rightly needs a lookup to interrupt ("tldr never started the page request"), so the implementer failed and then made no change three more times. The task escalated `STUCK-RETRY-LIMIT` (`c14183af-…`, issue #1 on `vinayak912002/factory-test`). The implementer could not build the lookup either: `fetch.rs` is not among TLDR-5's files.

FT-01 therefore cannot pass on the unmodified input. The owner chose to fix the Jira plan and start a fresh run (over stopping as Blocked, or answering the escalation).

## Decision

- The generator folds the keyboard-interrupt task into "Look up a page and print it" (decision 0022's plan-change section has the new keys, counts, and hashes). That task:
  - gains `src/main.rs`, `Cargo.toml`, `Cargo.lock`, AC-044, and `@AC-044`;
  - gains a checklist item that records the owner's `ctrlc` approval under autonomy rule 3;
  - depends on the argument task instead of the removed one.
- Run `659086a5-…` is abandoned. Its open escalation (issue #1) stays as the record of the defect. A fresh FT-01 run starts on the corrected plan.
- *Claude: the approval goes into the Jira checklist, because a fresh run has no earlier `decisions` row to carry it. Flag if wrong.*
