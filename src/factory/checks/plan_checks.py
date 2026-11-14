"""Plan checks on a loaded Jira plan (brief §7.4, decision 0011).

:func:`check_plan` applies the §7.4 content rules to a :class:`~factory.jira.JiraPlan`
that the loader (E0-S7-T1) has already checked for structure. It returns a
:class:`PlanCheckResult` with two separate lists:

- ``problems``: faults in the Jira plan itself. Any problem makes readiness fail.
- ``findings``: pack drift, meaning the pack changed under a fixed plan. Each finding is a
  ``STUCK-MISSING-INFO`` escalation for one task or one AC. Unrelated work continues.

Readiness rules:

- every AC belongs to exactly one story, worked out from its tasks' AC IDs;
- every task has a layer, 1 to 8 files, at least one test ID, and a risk of ``low``,
  ``medium`` or ``high``, and depends only on tasks;
- a task's BR IDs include every BR its ACs cite in the pack, and every pack BR is
  cited by at least one task (decision 0011, Q12);
- each test ID tags one of the task's ACs, and for every AC of a story some task in that
  story lists the plain ``@AC-xxx`` tag (Q10);
- every file is under a codebase root declared in the pack's manifest, or matches a
  ``plan_checks.allowed_root_files`` glob. No file is under a test folder (Q11);
- dependencies have no cycles, found by topological sort.

Drift findings come from a task that cites an AC or BR the pack does not define, or a
pack AC that no task cites.

:func:`check_jira_plan` parses the pack, loads the recording, and runs :func:`check_plan`.
Pack and plan text are data. They are only matched against fixed patterns.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path

from factory.config import JiraConfig, PlanChecksConfig
from factory.jira import JiraPlan, JiraPlanError, Task, load_plan_from_recording
from factory.spec import (
    PackParseError,
    ParsedDoc,
    SpecIndex,
    SpecIndexError,
    parse_pack,
)

STUCK_MISSING_INFO = "STUCK-MISSING-INFO"
RISKS: tuple[str, ...] = ("low", "medium", "high")
MAX_FILES = 8
#: Folders the test writer owns (decision 0011). No task may list a file under them.
TEST_FOLDERS: tuple[str, ...] = ("tests/",)
MANIFEST = "00-manifest.md"
#: A manifest section declares a codebase root when its heading contains this text.
ROOT_HEADING = "codebase root"

_FENCE = re.compile(r"^(```|~~~)")


@dataclass(frozen=True)
class DriftFinding:
    """One escalation caused by pack drift. ``subject`` is a task key or an AC ID."""

    stop_code: str
    subject: str
    message: str

    def __str__(self) -> str:
        return f"{self.stop_code} {self.subject}: {self.message}"


@dataclass(frozen=True)
class PlanCheckResult:
    """``problems`` fail readiness. ``findings`` escalate per item."""

    problems: tuple[str, ...]
    findings: tuple[DriftFinding, ...]

    @property
    def ready(self) -> bool:
        return not self.problems


# --- codebase roots ------------------------------------------------------------------


def codebase_roots(docs: Iterable[ParsedDoc]) -> tuple[str, ...]:
    """Folder roots from the manifest's "... codebase root" sections.

    Each such section's fenced code blocks list one entry per line. Entries ending in
    ``/`` are folder roots. Other entries are root files, which a plan may use only through
    ``plan_checks.allowed_root_files`` (decision 0011, Q11). A source root with no fenced
    list (the source is not checked out) adds nothing.
    """
    roots: dict[str, None] = {}
    for doc in docs:
        if doc.file != MANIFEST:
            continue
        for section in doc.sections:
            heading = section.section_heading or ""
            if ROOT_HEADING not in heading.casefold():
                continue
            in_fence = False
            for line in section.text.splitlines():
                stripped = line.strip()
                if _FENCE.match(stripped):
                    in_fence = not in_fence
                    continue
                if in_fence and stripped.endswith("/"):
                    root = stripped.removeprefix("./")
                    if _safe_path(root.rstrip("/")):
                        roots[root] = None
    return tuple(roots)


def _safe_path(path: str) -> bool:
    """A relative POSIX path with no empty, ``.`` or ``..`` parts."""
    if not path or path.startswith("/") or "\\" in path or ":" in path:
        return False
    return all(part not in ("", ".", "..") for part in path.split("/"))


def _glob_match(path: str, pattern: str) -> bool:
    """Match part by part, so ``*`` never crosses a ``/`` (``a/*.yml`` misses ``a/b/c.yml``)."""
    parts, wanted = path.split("/"), pattern.split("/")
    return len(parts) == len(wanted) and all(map(fnmatchcase, parts, wanted))


# --- the checks ----------------------------------------------------------------------


def _file_problems(
    task: Task, roots: Sequence[str], allowed_root_files: Sequence[str]
) -> list[str]:
    problems: list[str] = []
    key = task.key
    if not task.files:
        problems.append(f"{key}: lists no files")
    elif len(task.files) > MAX_FILES:
        problems.append(f"{key}: lists {len(task.files)} files (at most {MAX_FILES})")
    seen: set[str] = set()
    for path in task.files:
        if path in seen:
            problems.append(f"{key}: lists file {path!r} more than once")
            continue
        seen.add(path)
        if not _safe_path(path):
            problems.append(f"{key}: file {path!r} is not a relative path inside the codebase")
        elif any(path.startswith(folder) for folder in TEST_FOLDERS):
            problems.append(
                f"{key}: file {path} is under a test folder, which the test writer owns"
            )
        elif not any(path.startswith(root) for root in roots) and not any(
            _glob_match(path, pattern) for pattern in allowed_root_files
        ):
            problems.append(
                f"{key}: file {path} is outside the pack's codebase roots "
                f"({', '.join(roots) or 'none declared'}) and matches no "
                "plan_checks.allowed_root_files glob"
            )
    return problems


def _cycles(deps: dict[str, list[str]]) -> list[list[str]]:
    """Cycles left after a topological sort (Kahn). Each is listed from its smallest key."""
    remaining = set(deps)
    cycles: list[list[str]] = []
    while True:
        # Kahn: repeatedly remove tasks whose remaining dependencies are all removed.
        changed = True
        while changed:
            changed = False
            for key in sorted(remaining):
                if not any(d in remaining for d in deps[key]):
                    remaining.discard(key)
                    changed = True
        if not remaining:
            return cycles
        # Every remaining task depends on another remaining one, so this walk loops.
        path: list[str] = []
        key = min(remaining, key=_key_order)
        while key not in path:
            path.append(key)
            key = min((d for d in deps[key] if d in remaining), key=_key_order)
        cycle = path[path.index(key) :]
        start = cycle.index(min(cycle, key=_key_order))
        cycle = cycle[start:] + cycle[:start]
        cycles.append([*cycle, cycle[0]])
        remaining.difference_update(cycle)


def _key_order(key: str) -> tuple[str, int, str]:
    project, _, number = key.rpartition("-")
    return (project, int(number), key) if number.isdigit() else (key, -1, key)


def check_plan(
    plan: JiraPlan,
    index: SpecIndex,
    roots: Sequence[str],
    allowed_root_files: Sequence[str] = (),
) -> PlanCheckResult:
    """Run the §7.4 plan checks. ``roots`` are the pack's codebase folder roots."""
    problems: list[str] = []
    findings: list[DriftFinding] = []

    pack_ids = index.all_ids()
    pack_acs = [i for i in pack_ids if i.startswith("AC-")]
    pack_brs = [i for i in pack_ids if i.startswith("BR-")]
    known_acs, known_brs = set(pack_acs), set(pack_brs)
    if not roots:
        problems.append(f"{MANIFEST} declares no codebase root folder")

    task_keys = {task.key for task in plan.tasks}
    ac_stories: dict[str, list[str]] = {}
    story_acs: dict[str, dict[str, None]] = {}
    story_plain_tags: dict[str, set[str]] = {}
    cited_brs: set[str] = set()
    deps: dict[str, list[str]] = {}

    for task in plan.tasks:
        key = task.key
        if not task.layer:
            problems.append(f"{key}: has no layer")
        if task.risk is None:
            problems.append(f"{key}: has no risk (must be low, medium, or high)")
        elif task.risk not in RISKS:
            problems.append(f"{key}: risk {task.risk!r} is not low, medium, or high")
        problems.extend(_file_problems(task, roots, allowed_root_files))

        for ac in task.ac_ids:
            if ac not in known_acs:
                findings.append(
                    DriftFinding(
                        STUCK_MISSING_INFO, key, f"cites {ac}, which the pack does not define"
                    )
                )
                continue
            stories = ac_stories.setdefault(ac, [])
            if task.story_key not in stories:
                stories.append(task.story_key)
            story_acs.setdefault(task.story_key, {})[ac] = None

        for br in task.br_ids:
            if br not in known_brs:
                findings.append(
                    DriftFinding(
                        STUCK_MISSING_INFO, key, f"cites {br}, which the pack does not define"
                    )
                )
        cited_brs.update(task.br_ids)
        needed = {
            link
            for ac in task.ac_ids
            if ac in known_acs
            for link in index.get_by_id(ac).linked_ids
            if link.startswith("BR-")
        }
        for br in sorted(needed - set(task.br_ids), key=pack_brs.index):
            problems.append(f"{key}: BR IDs miss {br}, which its ACs cite in the pack")

        if not task.test_ids:
            problems.append(f"{key}: lists no test IDs")
        for test_id in task.test_ids:
            if test_id.ac_id not in task.ac_ids:
                problems.append(f"{key}: test ID {test_id} does not tag one of the task's ACs")
        plain = story_plain_tags.setdefault(task.story_key, set())
        plain.update(t.ac_id for t in task.test_ids if t.slice is None)

        deps[key] = []
        for blocker in task.depends_on:
            if blocker in task_keys:
                deps[key].append(blocker)
            else:
                problems.append(f"{key}: depends on {blocker}, which is not a task")

    for ac in pack_acs:
        stories = ac_stories.get(ac, [])
        if not stories:
            findings.append(DriftFinding(STUCK_MISSING_INFO, ac, "no task in the plan covers it"))
        elif len(stories) > 1:
            problems.append(f"{ac} belongs to {len(stories)} stories ({', '.join(stories)})")

    for story in plan.stories:
        tags = story_plain_tags.get(story.key, set())
        for ac in story_acs.get(story.key, {}):
            if ac not in tags:
                problems.append(f"{story.key}: no task in the story lists the plain tag @{ac}")

    for br in pack_brs:
        if br not in cited_brs:
            problems.append(f"{br} is cited by no task")

    for cycle in _cycles(deps):
        problems.append("Dependency cycle: " + " -> ".join(cycle))

    return PlanCheckResult(tuple(problems), tuple(findings))


def check_jira_plan(
    pack_path: Path | str, jira: JiraConfig, plan_checks: PlanChecksConfig
) -> PlanCheckResult:
    """Load the recording in ``jira.recording_dir`` and check it against the pack.

    A pack that cannot be indexed, or a plan that cannot be loaded, is reported as
    problems. The plan checks need both, so they do not run in that case.
    """
    problems: list[str] = []
    docs: list[ParsedDoc] = []
    index: SpecIndex | None = None
    try:
        docs = parse_pack(pack_path)
        index = SpecIndex.from_docs(docs)
    except PackParseError as error:
        problems.append(f"Cannot index the pack for the plan checks: {error}")
    except SpecIndexError as error:
        problems.extend(f"Cannot index the pack for the plan checks: {p}" for p in error.problems)

    plan: JiraPlan | None = None
    try:
        plan = load_plan_from_recording(jira)
    except JiraPlanError as error:
        problems.extend(f"Jira plan: {p}" for p in error.problems)

    if index is None or plan is None:
        return PlanCheckResult(tuple(problems), ())
    return check_plan(plan, index, codebase_roots(docs), plan_checks.allowed_root_files)
