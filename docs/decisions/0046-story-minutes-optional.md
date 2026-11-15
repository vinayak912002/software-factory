# 0046 · `story_minutes` is optional, on by default

- Date: 2026-11-15
- Status: Accepted (owner)
- Brief sections: 6, 7.10
- Amends: decision 0045 (the story time limit), brief §6 template, §7.10 stop-code table

## Context

After E2-S2-T1 the owner asked whether the factory needs time limits. The analysis:

- The **session timeout** and the **stall watchdog** catch hangs that spend nothing (a stuck tool call or container), which no budget can see. They stay.
- **`run_hours`** stays. The pack's autonomy policy sets it, and the readiness check compares it.
- **`story_minutes`** mostly repeats other limits. A stuck task in a story is already stopped by the retry limits, the 3-revise limit, the $2 task budget, and the stall watchdog. The real pack's policy does not set it.

## Decision

- `limits.story_minutes` is **optional and on by default**:
  - Left out of `factory.yaml`: it is 120 (`config.STORY_MINUTES_DEFAULT`).
  - A positive integer: that limit.
  - `null`: no story time limit.
  - `0` or a negative number is still a config error.
- With the limit off, `StoryTimer` still keeps story and task times. Task times feed the `task_over_target` warning (decision 0012). `StoryTimer.limit_reached` never fires.
- Readiness: with `story_minutes: null`, a pack whose autonomy policy sets `story_minutes` fails with `STUCK-CONFLICT: <doc> sets limit story_minutes = <n>, but factory.yaml limits.story_minutes is null (off)`. A pack that does not set it is unaffected.
- `factory.yaml.example`, the smoke config, and brief §6 keep `story_minutes: 120`, with a comment on the two other forms. The owner's local `factory.yaml` needs no change.

## Effect

- Code: `src/factory/config.py`, `src/factory/checks/limits.py`, `src/factory/checks/readiness.py`.
- Tests: `tests/unit/test_config.py` (default, `null`, non-positive), `tests/unit/test_readiness.py` (off with and without a pack setting), `tests/unit/test_limits.py` (off never stops but times and the warning stay; a 6-hour story finishes in the chain).
- Brief §6 template comment; §7.10 row "Story over its time limit" notes the `null` form.
