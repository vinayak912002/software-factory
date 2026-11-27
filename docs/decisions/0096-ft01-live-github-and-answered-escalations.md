# 0096 · FT-01 resumes after an answered escalation, on live GitHub

- Date: 2026-11-27
- Status: Accepted (the owner chose to answer the pack's ctrlc conflict and resume, and to switch to live GitHub on the public `vinayak912002/factory-test`; Claude chose the details, flag if wrong)
- Task: E4-S4-T2
- Brief sections: 7.10
- Changes: `release/pr.py` pushes a missing base branch before the first live pull request; the FT-01 harness resumes answered escalations and reads answers through `check_issue`; the local `factory.yaml` sets `github.dry_run: false`. No change to the pack or an earlier decision.

## Context

- FT-01 run `659086a5-…` built TLDR-3 and TLDR-4. Then TLDR-5's researcher raised `STUCK-MISSING-INFO`, a real defect in the pack:
  - `06-technical-design.md` has `main.rs` install a `ctrlc` handler (AC-044, BR-02);
  - its dependency list leaves `ctrlc` out;
  - autonomy rule 3 needs the owner's approval for an unlisted crate.

  So FT-01 on the unmodified pack always escalates once. The owner chose to answer it and resume; the strict "no escalation" check then fails on this one known item.
- The owner answered ("Answer: Approve adding ctrlc …"), and the resumed task went on. The owner then asked to pause the run and continue on real GitHub.
- The app repository is public. The owner confirmed that issues, plan approvals, pull requests, and code may be published there.

## Decision

- **Resume after an answer (FT-01 harness).** A pause with an open task escalation goes as follows:
  - the harness prints the issue (its URL when live, else the file and its fields);
  - it polls `check_issue` (reminders included) until a valid owner answer closes the issue;
  - it runs `resume_task` on the task's chain (decision 0057), which records the decision, resumes the chain, and marks the row resolved;
  - it re-enters the stage graph at `build`, with that story and task active again in the stage state.

  Plan approvals are also read through `check_issue`, so answers on GitHub count.
- **FT-01's report.** The strict asserts (no escalation but the release round, no forbidden stop code) moved to the end of the test, after the gate, story, task, AC, and verdict checks, so those are reported whatever the strict part says.
- **An empty repository.** In live mode `create_story_pr` asks GitHub for the base branch first. When it is missing (a new, empty repository), the local base branch (`refs/heads/main`: the initial commit and the plan commit) is pushed once (`token_push(config, source)`), then the story branch. An existing remote base is never pushed to; merges reach it only through the API (decision 0075).
- **Mixed mode.** Issue files written in dry run (TLDR-5's answered escalation) stay local records; `_create` reuses an existing file. Only issues and pull requests created after the switch go to GitHub.
- *Claude: the run's earlier dry-run issue is not copied to GitHub. Flag if wrong.*

## Consequences

- From TLDR-5 on, every escalation, plan approval, pull request, merge, and the release issue of run `659086a5-…` are on `vinayak912002/factory-test`. The owner answers by commenting there (`Answer: …`, `pass`/`revise: …`/`block: …`, `go`/`no-go: …`) and closing the issue.
