# 0056 · Claude decides small design gaps; the owner decides big or sensitive ones

- Date: 2026-11-16
- Status: Accepted (owner)
- Brief sections: 1 (rule 3, "Do not guess")
- Refines: brief §1 rule 3

## Context

Brief §1 rule 3 says to ask the owner about anything the brief does not cover that affects behavior, data, security, or cost. In practice, many tasks have hit small gaps: file shapes, helper APIs, event names. Claude settled those itself and marked them "flag if wrong". After E2-S4-T3 the owner set the rule out explicitly: "make small architectural decisions that are not mentioned in the design of the application to the agent and any big, sensitive decisions to the human".

## Decision

**Claude decides**, without asking, small architectural choices that the brief, the plan, and the decisions do not settle. Examples:

- internal module structure, function signatures, test seams, and helper types;
- file names and layouts under `<workspace_root>` that only the factory reads;
- event names, internal JSON shapes, and log text;
- how to make a step repeat-safe, and how to order steps the brief leaves unordered;
- reading an ambiguous sentence of the brief when one reading is clearly the most consistent.

Each such choice is recorded in that task's decision file, marked **(flag if wrong)**, and listed in the progress entry, so the owner can overturn it later.

**The owner decides** anything big or sensitive. Claude stops and asks before building it:

- security, secrets, tokens, permissions, and container or network isolation;
- cost: budgets, limits, model tiers, and anything that adds model calls;
- data that could be lost or overwritten, and anything destructive or irreversible;
- outward effects: what is posted to GitHub, Slack, Jira, or production, and to whom;
- how a person must act: answer formats, approval and release gates, who may approve;
- a change to the approved input pack, to a rule in the brief, or to an earlier owner decision;
- a new dependency or service (already brief §1 rule 5);
- anything that changes what "done" or "safe to release" means.

When unsure which side a choice falls on, Claude treats it as the owner's.

## Effect

- `CLAUDE.md` Conventions holds this rule.
- Claude's memory holds it too, for sessions outside this repository.
- Applied to the open "flag if wrong" items of decision 0055 (E2-S4-T3), each tagged with its side:
  - Dry-run answer shape `{author, body}` plus `state: "closed"`: **small**. It is internal to dry-run mode, which is for local testing. It stands.
  - Plan-approval issues also send a Slack notification once: **small**. It follows the existing escalation notification in kind and audience. It stands.
  - Closing the issue is required for plan approvals and for the release go or no-go: **owner's**. It changes how a person approves a plan and a production release. The owner was asked and answered "do what it says" (2026-11-16): follow brief §7.10's "works the same way", so a comment counts only once the issue is closed after it, for all three kinds. This is what was built; no code changed.
