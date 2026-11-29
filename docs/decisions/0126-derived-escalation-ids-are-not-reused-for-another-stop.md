# 0126 · A derived escalation ID is not reused for a different stop

- Date: 2026-11-29
- Status: Accepted. Claude's fix for a bug that Claude's #33/#39 repair exposed (flag if wrong).
- Task: E4-S4-T2
- Brief sections: 7.10
- Changes:
  - `escalation/stop_codes.py` (`EscalationCodeLookup`, `database_escalation_code_lookup`);
  - `rpi/nodes.py` (`RpiContext.escalation_code`; `escalate` skips a derived ID whose recorded stop code differs);
  - `tests/fault_injection/conftest.py`, `tests/fault_injection/test_ft01_input_pack.py` (they pass the database lookup);
  - tests: `test_escalation_ids.py` (new, 3).

## Context

A task's escalation ID is `escalation_id(run, task, n)`, where `n` is the chain's escalation number. A rerun replays the chain, reaches the same stop with the same `n`, and so finds the recorded answer. Here is how that went wrong in FT-01 run 8 (`698bb84e-…`):

- **Two stops on a path that is now gone.** TLDR-19 twice stopped at the test-lock check, because of the 0125 bugs. Those stops were `n` = 1 (#33, `c54a49d0`) and `n` = 2 (#39, `d427f319`). Both were resolved as factory bugs, and after the fixes that path no longer happens.
- **The numbers were reused.** On the next replay, the researcher's question (#40) took `n` = 1. The critic's third `revise` (`STUCK-RETRY-LIMIT`) then took `n` = 2, which gave the ID `d427f319`.
- **The wrong answer was used.** The harness found that row resolved and resumed the chain with #39's answer ("factory bug, nothing to fix"). TLDR-19 went back to plan, and the critic's stop never reached the owner. Claude stopped the run during the next plan session, so nothing of it was saved.

## Decision

- **The rule.** When `escalate` derives an ID that already has an escalation recorded with a different stop code, that ID belongs to a stop on a path the chain no longer takes. `escalate` tries `n + 1`, `n + 2`, … until the ID is free or has the same stop code.
  - A real replay has the same code, so it keeps its ID and its answer.
  - The state's `escalations` count is the number used.
- **The seam.** `RpiContext.escalation_code` is the lookup; `database_escalation_code_lookup` reads the `escalations` row. Without a lookup, nothing changes.
- **The limit (flag if wrong).** Two different stops with the same stop code on two different paths still share an ID. The row does not record the step. Telling them apart needs a new column.
- **Run 8 repair:**
  - the `d427f319` diagnosis file, which the wrong run had rewritten for the critic's stop, was moved to `rpi/TLDR-18/TLDR-19/superseded/3/`;
  - the decision record `a472561` on TLDR-18's branch records #39's own answer under #39's ID, so it is accurate and was kept;
  - on the replay, the critic's stop takes `n` = 3, opens its own issue, and goes to the owner.
