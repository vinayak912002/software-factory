"""One story at a time, end to end (decisions 0071, 0072, 0093).

Until parallel stories (E5-S5-T1), the factory takes one story through stages 4, 5, and
6 before it starts the next. A story's tasks may be blocked by tasks of other stories (a
crate scaffold before the modules that use it), so a story starts only when every task
it waits on outside the story is ``done``, which means that story was merged into the
default branch. Its worktree, made at stage 4, then branches from a default branch that
already has that code.

These are pure functions of the run state, so the stage nodes and the graph's router
agree on which story is active without storing it.
"""

from __future__ import annotations

from collections.abc import Mapping

from factory.graph.state import RunState, StoryState

#: Stories no stage works on until the owner acts.
_FINISHED = frozenset({"done", "escalated"})


def story_blockers(state: RunState, story_key: str) -> list[str]:
    """Keys of the tasks outside the story that the story's tasks wait on, in order."""
    own = set(state["stories"][story_key]["task_keys"])
    blockers: list[str] = []
    for key in state["stories"][story_key]["task_keys"]:
        task = state["tasks"].get(key)
        if task is None:
            continue
        for dep in task["depends_on"]:
            if dep not in own and dep not in blockers:
                blockers.append(dep)
    return blockers


def story_started(story: StoryState) -> bool:
    """Whether stage 4 has run for the story (its tests have a status)."""
    return "tests_status" in story


def story_ready(state: RunState, story_key: str) -> bool:
    """Not ``done`` or ``escalated``, and every outside task it waits on is merged.

    A blocking task counts once it is ``done`` and its own story is ``done``, which is
    when its code is on the default branch. A done task of a story still waiting at the
    merge gate is not enough (decision 0119).
    """
    story = state["stories"][story_key]
    if story["status"] in _FINISHED:
        return False
    return all(_merged(state, key) for key in story_blockers(state, story_key))


def _merged(state: RunState, task_key: str) -> bool:
    tasks: Mapping[str, object] = state["tasks"]
    if task_key not in tasks:
        return False
    task = state["tasks"][task_key]
    if task["status"] != "done":
        return False
    owner = state["stories"].get(task["story_key"])
    return owner is None or owner["status"] == "done"


def active_story(state: RunState) -> str | None:
    """The story stages 4 to 6 work on now, or ``None`` when no story can go on.

    A story already started (stage 4 ran) and not ``done`` stays active, so a story that
    waits for the owner is never overtaken: an ``escalated`` one too, whose stages wait
    for the answer (decision 0125; before, the next ready story started without the
    escalated one's code). A ``needs_rebuild`` story from a rebuild round (decision 0137)
    was started before, so it is active too, and stage 4 rewrites its reopened tests.
    Otherwise it is the first ready story in plan order (the order of
    ``RunState.stories``).
    """
    stories = state["stories"]
    for key, story in stories.items():
        if story["status"] != "done" and story_started(story):
            return key
    for key in stories:
        if story_ready(state, key):
            return key
    return None


def all_stories_done(state: RunState) -> bool:
    return all(story["status"] == "done" for story in state["stories"].values())


__all__ = [
    "active_story",
    "all_stories_done",
    "story_blockers",
    "story_ready",
    "story_started",
]
