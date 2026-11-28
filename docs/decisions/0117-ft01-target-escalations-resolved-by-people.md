# 0117 · E4-S4-T2's target: reach the gate with escalations resolved by people

- Date: 2026-11-28
- Status: Accepted (owner's decision, plan change)
- Task: E4-S4-T2
- Brief sections: 7.10, 11
- Changes: `docs/build-plan.md` (E4-S4-T2's goal and done-when, and two rows of the done-criteria table). The pack and the brief are unchanged.

## Context

E4-S4-T2's done-when copied the pack's `factory-tests/FT-01.md`:
- the factory builds the binary "without escalating";
- `STUCK-CONFLICT`, `STUCK-MISSING-INFO`, and `STUCK-RETRY-LIMIT` must not appear.

Claude had treated every escalation as a reason to fix and start again: decision 0116's "a fresh run 8", and the "can no longer be" in 0114. The owner said: *"I do not want a factory without escalations, I want it to make it to the end with the escalations resolved by humans."*

## Decision

- **New target for E4-S4-T2:**
  - One real-agent run on the unmodified input pack, from an app repo no other run has built in (decision 0116), reaches the go or no-go gate.
  - Every escalation on the way is answered by the owner on its issue, and the run continues from that answer.
  - All the pack's ACs pass.
  - The progress log lists each escalation with its answer, and the run's cost.
- **An escalation is not a failure of the run.** The factory is not to be tuned to avoid escalations. A defect found through one is still fixed, in its own decision, when it is the factory's. A run is restarted only when it cannot continue: a changed Jira plan (`JiraPlanChangedError`), or an app repo another run built in.
- **The pack is left as it is** (owner's choice). Its stricter FT-01 (no escalation) stays the test that "FT-01 to FT-15 all pass" (E5-S1-T2) judges. The done-criteria table says so.
