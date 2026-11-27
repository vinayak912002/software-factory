# 0093 · One story at a time, end to end

- Date: 2026-11-27
- Status: Accepted (the owner chose the graph loop; Claude chose the details, flag if wrong)
- Task: E4-S4-T2
- Brief sections: 3, 7.1
- Changes: `graph/builder.py` routing after `verify_merge`, a new `graph/story_order.py`, and the stage-4 node's story choice. Decisions 0071 and 0072 said stories run one at a time until E5-S5-T1; this decision builds that. No change to the pack or the brief.

## Context

The stage graph ran stage 4 for every story, then stage 5, then stage 6, and went on to staging. Every story's worktree was made at stage 4, from the first `main`. In the tldr plan, almost every story's tasks are blocked by tasks of earlier stories (TLDR-8 by TLDR-3, and so on: one chain through all ten stories). Those stories could not build on code that was not merged yet. The test-side stage 5 also looked blockers up only inside the story (`KeyError` across stories).

The owner chose a production graph loop over a loop in the FT-01 test only.

## Decision

- `graph/story_order.py`, pure functions of the run state:
  - `story_blockers(state, story)`: the tasks outside the story that its tasks wait on.
  - `story_ready`: the story is not `done` or `escalated`, and every one of those tasks is `done` (merged).
  - `story_started`: stage 4 ran (`tests_status` set).
  - `active_story(state)`: a started story that is not finished stays active, so a story waiting for the owner is never overtaken. Otherwise it is the first ready story in plan order (the order of `RunState.stories`). `None` when no story can go on.
- Stage 4 (`_StorySetup.stories`, used by both stage-4 node factories) works only on the active story. Its worktree then branches from a `main` that already has its blockers' merges.
- Stage 6 needs no change: only the active story can have all its tasks done.
- The test-side stage 5 (`SmokeFactory.build`) works on the active story, and a blocker outside the story counts when it is `done`.
- Routing after `verify_merge`:
  - Active story not started, and some story already `done` → `tests` (the next story).
  - No active story: all stories `done` (or none) → `staging`; otherwise → END (the rest are blocked by an escalated story).
  - Active story started and not done (a task awaits plan approval or an answer) → END, with the run still `running`. The caller resumes with `Command(goto="build")` once the owner answered.
- *Claude: the loop back to stage 4 needs a finished story, so a stage 4 that did not start the active story (a stub, or a story with no required tests) ends the graph instead of looping for ever. Flag if wrong.*
- *Claude: a run whose stories are not all `done` no longer reaches staging. Before, stub stages ran a half-built run on to `close`, and three unit tests asserted that. They now assert the pause. Flag if wrong.*

## Consequences

- A multi-story pack's stories merge in dependency order, and each one's tests and code start from the merged work of the stories before it.
- Staging only ever sees a run whose stories are all merged.
- E5-S5-T1 (parallel stories) replaces `active_story` with a slot manager over the same `story_ready` rule.
