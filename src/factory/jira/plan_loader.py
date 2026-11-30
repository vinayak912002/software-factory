"""Load the Jira plan from Jira Cloud REST v3 responses (§7.4, §7.14, decisions 0010, 0011).

:func:`load_plan` makes the same requests a live client would, through any
:class:`~factory.jira.transport.JiraTransport`:

1. ``GET /rest/api/3/field``: find the factory's custom fields by the names in
   ``jira.custom_fields``. Layer and risk must be select fields; the rest labels fields.
2. ``GET /rest/api/3/issueLinkType``: the ``Blocks`` link type must exist.
3. ``GET /rest/api/3/search/jql``, following ``nextPageToken`` until ``isLast``.

Issues map to levels by ``issuetype.hierarchyLevel``, never by name: 1 epic, 0 story,
-1 task. A task's checklist is the ``bulletList`` items under its description's
"Checklist" heading. A task depends on every issue it holds as ``inwardIssue`` of a
``Blocks`` link ("is blocked by").

This module checks the plan's *structure*. Every problem is collected and raised together
as one :class:`JiraPlanError`. The content rules of §7.4 (files, coverage, cycles, risk
values, and so on) are the plan checks of E0-S7-T2. All text, including ADF, is data.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from pydantic import TypeAdapter, ValidationError

from factory.config import JiraConfig
from factory.jira.api_models import (
    FieldDetails,
    Issue,
    IssueLinkTypes,
    SearchJqlPage,
)
from factory.jira.transport import JiraTransport, JiraTransportError, ReplayTransport

FIELD_PATH = "/rest/api/3/field"
LINK_TYPE_PATH = "/rest/api/3/issueLinkType"
SEARCH_PATH = "/rest/api/3/search/jql"
PAGE_SIZE = 50
BLOCKS_LINK = "Blocks"
CHECKLIST_HEADING = "Checklist"

#: System fields requested on every search, before the custom field IDs.
SYSTEM_FIELDS: tuple[str, ...] = (
    "summary",
    "issuetype",
    "parent",
    "description",
    "issuelinks",
    "status",
    "priority",
)
#: ``jira.custom_fields`` attributes, in the order their IDs are requested.
SELECT_ATTRS: tuple[str, ...] = ("layer", "risk")
LABELS_ATTRS: tuple[str, ...] = ("files", "ac_ids", "br_ids", "test_ids")
CUSTOM_ATTRS: tuple[str, ...] = SELECT_ATTRS + LABELS_ATTRS

LEVEL_EPIC, LEVEL_STORY, LEVEL_TASK = 1, 0, -1
_LEVEL_NAMES = {LEVEL_EPIC: "an Epic", LEVEL_STORY: "a Story", LEVEL_TASK: "a Sub-task"}

_AC_ID = re.compile(r"AC-\d+")
_BR_ID = re.compile(r"BR-\d+")
_TEST_ID = re.compile(r"@(AC-\d+)(?::([a-z0-9-]+))?")

_FIELD_LIST = TypeAdapter(list[FieldDetails])


class JiraPlanError(Exception):
    """The Jira plan cannot be loaded. ``problems`` lists every problem found."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = problems
        super().__init__("Invalid Jira plan:\n" + "\n".join(f"- {p}" for p in problems))


@dataclass(frozen=True)
class TestId:
    """A test tag: ``@AC-xxx`` (every test for the AC) or ``@AC-xxx:<slice>`` (decision 0011)."""

    __test__ = False  # not a pytest test class

    ac_id: str
    slice: str | None = None

    def __str__(self) -> str:
        return f"@{self.ac_id}" + (f":{self.slice}" if self.slice else "")


@dataclass(frozen=True)
class ChecklistItem:
    """One subtask: an item of the "Checklist" bullet list in a sub-task's description."""

    text: str


@dataclass(frozen=True)
class Epic:
    key: str
    id: str
    summary: str


@dataclass(frozen=True)
class Story:
    key: str
    id: str
    summary: str
    epic_key: str


@dataclass(frozen=True)
class Task:
    """A Jira sub-task: one RPI run (§7.4). Empty labels fields (``null``) are empty tuples."""

    key: str
    id: str
    summary: str
    story_key: str
    layer: str | None
    risk: str | None
    files: tuple[str, ...]
    ac_ids: tuple[str, ...]
    br_ids: tuple[str, ...]
    test_ids: tuple[TestId, ...]
    #: Keys of the issues this task is blocked by, in link order.
    depends_on: tuple[str, ...]
    checklist: tuple[ChecklistItem, ...]


@dataclass(frozen=True)
class JiraPlan:
    """Epics, stories, and tasks, each in the order the search returned them."""

    epics: tuple[Epic, ...]
    stories: tuple[Story, ...]
    tasks: tuple[Task, ...]

    def stories_of(self, epic_key: str) -> tuple[Story, ...]:
        return tuple(s for s in self.stories if s.epic_key == epic_key)

    def tasks_of(self, story_key: str) -> tuple[Task, ...]:
        return tuple(t for t in self.tasks if t.story_key == story_key)


#: A rebuild round's fix task (decision 0137): ``<story>-R<n>``, such as ``TLDR-25-R1``.
#: It has no Jira issue; no Jira key has this form.
REBUILD_TASK_KEY = re.compile(r"(?P<story>[A-Z][A-Z0-9_]*-[0-9]+)-R(?P<round>[1-9][0-9]*)")


def parse_rebuild_task_key(key: str) -> tuple[str, int] | None:
    """``(story key, round)`` for a rebuild task's key, else ``None``."""
    match = REBUILD_TASK_KEY.fullmatch(key)
    return (match["story"], int(match["round"])) if match else None


def search_query(
    project_key: str, field_ids: Iterable[str], next_page_token: str | None = None
) -> dict[str, str]:
    """The query of one ``GET /rest/api/3/search/jql`` page request (decoded values)."""
    query = {
        "jql": f"project = {project_key} ORDER BY key ASC",
        "fields": ",".join((*SYSTEM_FIELDS, *field_ids)),
        "expand": "names",
        "maxResults": str(PAGE_SIZE),
    }
    if next_page_token is not None:
        query["nextPageToken"] = next_page_token
    return query


def load_plan_from_recording(jira: JiraConfig) -> JiraPlan:
    """Load the plan by replaying the recording in ``jira.recording_dir``."""
    try:
        transport = ReplayTransport(jira.recording_dir)
    except JiraTransportError as exc:
        raise JiraPlanError([str(exc)]) from exc
    return load_plan(transport, jira)


def load_plan(transport: JiraTransport, jira: JiraConfig) -> JiraPlan:
    """Fetch, validate, and map the Jira plan. Raises :class:`JiraPlanError`."""
    problems: list[str] = []
    try:
        field_ids = _resolve_custom_fields(transport, jira, problems)
        if field_ids is None:
            raise JiraPlanError(problems)
        _check_link_types(transport, problems)
        issues, seen_keys = _fetch_issues(transport, jira.project_key, field_ids, problems)
    except JiraTransportError as exc:
        raise JiraPlanError([*problems, str(exc)]) from exc
    plan = _build_plan(issues, seen_keys, jira, field_ids, problems)
    if problems:
        raise JiraPlanError(problems)
    return plan


# --- requests -------------------------------------------------------------------------


def _validation_problems(where: str, exc: ValidationError) -> list[str]:
    out = []
    for err in exc.errors():
        loc = ".".join(str(p) for p in err["loc"])
        out.append(f"{where}: {loc + ': ' if loc else ''}{err['msg']}")
    return out


def _resolve_custom_fields(
    transport: JiraTransport, jira: JiraConfig, problems: list[str]
) -> dict[str, str] | None:
    """Map each ``jira.custom_fields`` attribute to its ``customfield_<id>``, or ``None``."""
    raw = transport.request("GET", FIELD_PATH, {})
    try:
        fields = _FIELD_LIST.validate_python(raw)
    except ValidationError as exc:
        problems.extend(_validation_problems(f"GET {FIELD_PATH}", exc))
        return None
    names = jira.custom_fields.model_dump()
    resolved: dict[str, str] = {}
    for attr in CUSTOM_ATTRS:
        name = names[attr]
        matches = [f for f in fields if f.custom and f.name == name]
        if not matches:
            problems.append(f"custom field {name!r} ({attr}) is not in GET {FIELD_PATH}")
            continue
        if len(matches) > 1:
            ids = ", ".join(f.id for f in matches)
            problems.append(f"custom field name {name!r} ({attr}) is ambiguous: {ids}")
            continue
        field = matches[0]
        schema = field.field_schema
        if attr in SELECT_ATTRS:
            ok = schema is not None and schema.type == "option"
            kind = "a select field (schema.type 'option')"
        else:
            ok = schema is not None and schema.type == "array" and schema.items == "string"
            kind = "a labels field (schema.type 'array' of 'string')"
        if not ok:
            problems.append(f"custom field {name!r} ({field.id}) is not {kind}")
            continue
        resolved[attr] = field.id
    return resolved if len(resolved) == len(CUSTOM_ATTRS) else None


def _check_link_types(transport: JiraTransport, problems: list[str]) -> None:
    raw = transport.request("GET", LINK_TYPE_PATH, {})
    try:
        types = IssueLinkTypes.model_validate(raw)
    except ValidationError as exc:
        problems.extend(_validation_problems(f"GET {LINK_TYPE_PATH}", exc))
        return
    if not any(t.name == BLOCKS_LINK for t in types.issue_link_types):
        problems.append(f"GET {LINK_TYPE_PATH} has no {BLOCKS_LINK!r} link type")


def _fetch_issues(
    transport: JiraTransport, project_key: str, field_ids: dict[str, str], problems: list[str]
) -> tuple[list[Issue], set[str]]:
    """Every valid issue on every page, plus the keys of all issues seen (valid or not)."""
    ordered_ids = [field_ids[a] for a in CUSTOM_ATTRS]
    issues: list[Issue] = []
    seen_keys: set[str] = set()
    token: str | None = None
    used_tokens: set[str] = set()
    page_no = 0
    while True:
        page_no += 1
        where = f"search page {page_no}"
        raw = transport.request("GET", SEARCH_PATH, search_query(project_key, ordered_ids, token))
        raw_issues = raw.get("issues") if isinstance(raw, dict) else None
        if isinstance(raw, dict) and isinstance(raw_issues, list):
            shell_input: Any = {**raw, "issues": []}
        else:
            shell_input = raw
        try:
            page = SearchJqlPage.model_validate(shell_input)
        except ValidationError as exc:
            problems.extend(_validation_problems(where, exc))
            break
        assert isinstance(raw_issues, list)
        for n, item in enumerate(raw_issues):
            key = item.get("key") if isinstance(item, dict) else None
            label = f"{where} issue {key}" if isinstance(key, str) else f"{where} issue #{n + 1}"
            if isinstance(key, str):
                seen_keys.add(key)
            try:
                issues.append(Issue.model_validate(item))
            except ValidationError as exc:
                problems.extend(_validation_problems(label, exc))
        if page.is_last:
            break
        if not page.next_page_token:
            problems.append(f"{where}: isLast is false but there is no nextPageToken")
            break
        if page.next_page_token in used_tokens:
            problems.append(f"{where}: nextPageToken repeats an earlier page's token")
            break
        used_tokens.add(page.next_page_token)
        token = page.next_page_token
    return issues, seen_keys


# --- mapping --------------------------------------------------------------------------


def _build_plan(
    issues: list[Issue],
    seen_keys: set[str],
    jira: JiraConfig,
    field_ids: dict[str, str],
    problems: list[str],
) -> JiraPlan:
    by_key: dict[str, Issue] = {}
    for issue in issues:
        if issue.key in by_key:
            problems.append(f"{issue.key}: returned more than once")
            continue
        by_key[issue.key] = issue
        if not issue.key.startswith(f"{jira.project_key}-"):
            problems.append(f"{issue.key}: not in project {jira.project_key}")

    epics: list[Epic] = []
    stories: list[Story] = []
    tasks: list[Task] = []
    link_sides: dict[str, list[tuple[str, str, str]]] = {}
    for issue in by_key.values():
        key, f = issue.key, issue.fields
        level = f.issuetype.hierarchy_level
        if level not in _LEVEL_NAMES:
            problems.append(
                f"{key}: issue type {f.issuetype.name!r} has unsupported hierarchyLevel {level}"
                " (supported: 1 epic, 0 story, -1 task)"
            )
            continue
        if f.issuetype.subtask != (level == LEVEL_TASK):
            problems.append(f"{key}: issuetype.subtask does not match hierarchyLevel {level}")
        parent_key = _check_parent(issue, by_key, seen_keys, problems)
        depends_on = _collect_links(issue, by_key, seen_keys, link_sides, problems)
        if level == LEVEL_TASK:
            task = _build_task(issue, parent_key, depends_on, field_ids, jira, problems)
            if task is not None:
                tasks.append(task)
            continue
        for attr in CUSTOM_ATTRS:
            if f.custom(field_ids[attr])[1] is not None:
                problems.append(f"{key}: factory field {attr} is set on {_LEVEL_NAMES[level]}")
        if level == LEVEL_EPIC:
            epics.append(Epic(key=key, id=issue.id, summary=f.summary))
        elif parent_key is not None:
            stories.append(Story(key=key, id=issue.id, summary=f.summary, epic_key=parent_key))

    _check_link_symmetry(link_sides, problems)
    return JiraPlan(epics=tuple(epics), stories=tuple(stories), tasks=tuple(tasks))


def _check_parent(
    issue: Issue, by_key: Mapping[str, Issue], seen_keys: set[str], problems: list[str]
) -> str | None:
    """The parent's key if the parent is valid, else ``None`` (with a problem recorded)."""
    key, f = issue.key, issue.fields
    level = f.issuetype.hierarchy_level
    parent = f.parent
    if level == LEVEL_EPIC:
        if parent is not None:
            problems.append(f"{key}: an Epic must not have a parent (has {parent.key})")
        return None
    expected = _LEVEL_NAMES[level + 1]
    if parent is None:
        problems.append(f"{key}: {_LEVEL_NAMES[level]} must have {expected} as parent")
        return None
    target = by_key.get(parent.key)
    if target is None:
        if parent.key not in seen_keys:
            problems.append(f"{key}: parent {parent.key} is not in the plan")
        return None
    if target.id != parent.id:
        problems.append(f"{key}: parent {parent.key} has id {parent.id}, expected {target.id}")
        return None
    parent_level = target.fields.issuetype.hierarchy_level
    if parent_level != level + 1:
        actual = _LEVEL_NAMES.get(parent_level, f"hierarchyLevel {parent_level}")
        problems.append(
            f"{key}: parent {parent.key} is {actual}; {_LEVEL_NAMES[level]} needs {expected}"
        )
        return None
    return parent.key


def _collect_links(
    issue: Issue,
    by_key: Mapping[str, Issue],
    seen_keys: set[str],
    link_sides: dict[str, list[tuple[str, str, str]]],
    problems: list[str],
) -> tuple[str, ...]:
    """Record each ``Blocks`` link's side and return the keys this issue is blocked by."""
    blocked_by: list[str] = []
    for link in issue.fields.issuelinks:
        if link.type.name != BLOCKS_LINK:
            continue
        inward = link.inward_issue is not None
        other = link.inward_issue if inward else link.outward_issue
        assert other is not None
        target = by_key.get(other.key)
        if target is None:
            if other.key not in seen_keys:
                problems.append(f"{issue.key}: link {link.id} points to {other.key}, not in plan")
            continue
        if target.id != other.id:
            problems.append(
                f"{issue.key}: link {link.id} gives {other.key} id {other.id}, expected {target.id}"
            )
            continue
        link_sides.setdefault(link.id, []).append(
            (issue.key, "inward" if inward else "outward", other.key)
        )
        if inward and other.key not in blocked_by:
            blocked_by.append(other.key)
    return tuple(blocked_by)


def _check_link_symmetry(
    link_sides: Mapping[str, list[tuple[str, str, str]]], problems: list[str]
) -> None:
    """Jira stores each link on both issues: inward on one, outward on the other."""
    for link_id, sides in sorted(link_sides.items()):
        if len(sides) == 2:
            (a, a_dir, a_other), (b, b_dir, b_other) = sides
            if {a_dir, b_dir} == {"inward", "outward"} and a_other == b and b_other == a:
                continue
        desc = "; ".join(f"on {k} as {d}Issue {o}" for k, d, o in sides)
        problems.append(f"{BLOCKS_LINK} link {link_id} is not stored on both issues ({desc})")


def _build_task(
    issue: Issue,
    story_key: str | None,
    depends_on: tuple[str, ...],
    field_ids: dict[str, str],
    jira: JiraConfig,
    problems: list[str],
) -> Task | None:
    key, f = issue.key, issue.fields
    names = jira.custom_fields.model_dump()
    start = len(problems)

    def label(attr: str) -> str:
        return f"{names[attr]!r} ({field_ids[attr]})"

    selects: dict[str, str | None] = {}
    for attr in SELECT_ATTRS:
        present, value = f.custom(field_ids[attr])
        selects[attr] = None
        if not present:
            problems.append(f"{key}: field {label(attr)} is missing")
        elif value is None:
            pass
        elif isinstance(value, dict) and isinstance(value.get("value"), str):
            selects[attr] = value["value"]
        else:
            problems.append(f"{key}: field {label(attr)} is not a select option")

    labels: dict[str, tuple[str, ...]] = {}
    for attr in LABELS_ATTRS:
        present, value = f.custom(field_ids[attr])
        labels[attr] = ()
        if not present:
            problems.append(f"{key}: field {label(attr)} is missing")
        elif value is None:
            pass
        elif isinstance(value, list) and all(isinstance(v, str) for v in value):
            labels[attr] = tuple(value)
        else:
            problems.append(f"{key}: field {label(attr)} is not a list of labels")

    if not labels["ac_ids"] and f.custom(field_ids["ac_ids"])[0]:
        problems.append(f"{key}: field {label('ac_ids')} lists no AC IDs")
    for ac in labels["ac_ids"]:
        if not _AC_ID.fullmatch(ac):
            problems.append(f"{key}: {ac!r} in {label('ac_ids')} is not an AC ID (AC-xxx)")
    for br in labels["br_ids"]:
        if not _BR_ID.fullmatch(br):
            problems.append(f"{key}: {br!r} in {label('br_ids')} is not a BR ID (BR-xx)")
    test_ids: list[TestId] = []
    for tag in labels["test_ids"]:
        m = _TEST_ID.fullmatch(tag)
        if m is None:
            problems.append(
                f"{key}: test ID {tag!r} is not @AC-xxx or @AC-xxx:<slice>"
                " (slice: lowercase letters, digits, hyphens)"
            )
        else:
            test_ids.append(TestId(ac_id=m.group(1), slice=m.group(2)))

    checklist = _checklist(key, f.description, problems)
    if story_key is None or len(problems) > start:
        return None
    return Task(
        key=key,
        id=issue.id,
        summary=f.summary,
        story_key=story_key,
        layer=selects["layer"],
        risk=selects["risk"],
        files=labels["files"],
        ac_ids=labels["ac_ids"],
        br_ids=labels["br_ids"],
        test_ids=tuple(test_ids),
        depends_on=depends_on,
        checklist=tuple(checklist),
    )


# --- ADF ------------------------------------------------------------------------------


def _inline_text(nodes: Any, where: str, problems: list[str]) -> str | None:
    """Plain text of ADF inline nodes (``text``, ``hardBreak``); ``None`` on anything else."""
    if not isinstance(nodes, list):
        return "" if nodes is None else None
    parts: list[str] = []
    for node in nodes:
        kind = node.get("type") if isinstance(node, dict) else None
        if kind == "text" and isinstance(node.get("text"), str):
            parts.append(node["text"])
        elif kind == "hardBreak":
            parts.append(" ")
        else:
            problems.append(f"{where}: unsupported inline node {kind!r}")
            return None
    return "".join(parts)


def _checklist(key: str, description: Any, problems: list[str]) -> list[ChecklistItem]:
    if description is None:
        problems.append(f"{key}: has no description, so no {CHECKLIST_HEADING!r} list")
        return []
    content = description.get("content")
    if (
        description.get("type") != "doc"
        or description.get("version") != 1
        or not isinstance(content, list)
        or not all(isinstance(b, dict) for b in content)
    ):
        problems.append(f"{key}: description is not an ADF doc (version 1)")
        return []
    heading_at = [
        n
        for n, block in enumerate(content)
        if block.get("type") == "heading"
        and (_inline_text(block.get("content"), f"{key}: heading", []) or "").strip()
        == CHECKLIST_HEADING
    ]
    if len(heading_at) != 1:
        found = "no" if not heading_at else "more than one"
        problems.append(f"{key}: description has {found} {CHECKLIST_HEADING!r} heading")
        return []
    items: list[ChecklistItem] = []
    before = len(problems)
    for block in content[heading_at[0] + 1 :]:
        if block.get("type") == "heading":
            break
        if block.get("type") != "bulletList":
            continue
        list_items = block.get("content")
        for li in list_items if isinstance(list_items, list) else []:
            where = f"{key}: {CHECKLIST_HEADING} item {len(items) + 1}"
            text = _list_item_text(li, where, problems)
            if text is None:
                continue
            if not text:
                problems.append(f"{where} is empty")
                continue
            items.append(ChecklistItem(text=text))
    if not items and len(problems) == before:
        problems.append(f"{key}: {CHECKLIST_HEADING!r} heading has no bulletList items under it")
    return items


def _list_item_text(li: Any, where: str, problems: list[str]) -> str | None:
    if not isinstance(li, dict) or li.get("type") != "listItem":
        problems.append(f"{where}: not a listItem")
        return None
    paragraphs = li.get("content")
    if not isinstance(paragraphs, list):
        problems.append(f"{where}: listItem has no content")
        return None
    texts: list[str] = []
    for para in paragraphs:
        kind = para.get("type") if isinstance(para, dict) else None
        if kind != "paragraph":
            problems.append(f"{where}: unsupported node {kind!r} (only paragraphs)")
            return None
        text = _inline_text(para.get("content"), where, problems)
        if text is None:
            return None
        texts.append(text.strip())
    return " ".join(t for t in texts if t)
