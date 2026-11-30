"""Context bundles: what each RPI session is given to read (brief §7.5, decision 0030).

A task's **base bundle** holds only:

- the Jira task block: key, story, goal, subtasks, done criteria, files, dependencies;
- the text of its linked AC and BR IDs, quoted exactly from the spec index;
- the sections of the design documents (``bundles.design_docs``) that name one of the
  task's files or linked IDs, quoted exactly;
- the handoff records the caller looked up for the story and the task's dependencies;
- the latest test-runner log, when one is given;
- ``previous_session``: when the context limit ended the step's last session, that
  session's handoff record (status ``stopped``), so the fresh session carries on from
  it (decision 0039). Left out otherwise.
- ``decisions``: the owner's recorded answers to the story's escalations, oldest first
  (brief §7.10 step 5, decision 0057), added with :meth:`BundleSpec.append_decision`.
  Left out when there are none.

Each step bundle adds to a copy of the base bundle, as in the §7.5 table:

============  ===================================================================
research      the task's earlier questions (and answers once recorded); on a retry,
              the problems code found in the previous note
plan          earlier questions, plus the research note with every cited ID and
              section replaced by its exact index text; on a revision, the previous
              plan and the findings it must answer
critique      the plan and the engineering rules (``bundles.engineering_rules``);
              never the research note or the questions
implement     the approved plan and the critic's findings
============  ===================================================================

Bundles are written to ``config.bundles_dir(run_id, story_key) / "<task>.<step>.json"``.
They hold no absolute paths: spec files are relative to ``build-input/``, task files to
the app repository's root, and the test log to ``workspace_root``. Nothing from
``holdout/`` or ``verifier/`` is ever read into a bundle.

Pack text, Jira text, notes, and logs are data, copied as they are; nothing is rewritten.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import Any

from factory.config import FactoryConfig
from factory.escalation.questions import QuestionError, questions_dir, read_question_file
from factory.jira.plan_loader import Task
from factory.spec.index import SpecIndex, SpecLookupError
from factory.spec.parser import ID_PREFIXES, ParsedEntry, normalize_heading

#: Format marker written into every bundle.
BUNDLE_SCHEMA = "factory-bundle/1"

#: Keys of a research note that cite pack text (E1-S6-T2's ``ResearchNote`` uses them):
#: ``ids`` is a list of BR/AC IDs, ``sections`` a list of ``{"file", "heading"}``.
NOTE_IDS_KEY = "ids"
NOTE_SECTIONS_KEY = "sections"

#: Top-level folders of ``workspace_root`` a bundle may never read from.
_FORBIDDEN_WORKSPACE_DIRS = frozenset({"holdout", "verifier"})

#: Output lines kept at the end of each failing test-log section (decision 0113).
LOG_SECTION_TAIL = 30

#: A test-log section header, as ``factory.rpi.test_runner`` writes it.
_LOG_HEADER = "=== "

_ID_MENTION = re.compile(rf"\b(?:{'|'.join(ID_PREFIXES)})-\d+\b")

JsonObject = dict[str, Any]


class Step(StrEnum):
    RESEARCH = "research"
    PLAN = "plan"
    CRITIQUE = "critique"
    IMPLEMENT = "implement"


class BundleError(Exception):
    """A bundle cannot be built. ``problems`` lists every problem found."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("Cannot build context bundle:\n" + "\n".join(f"- {p}" for p in problems))
        self.problems = problems


def _dedupe(values: Sequence[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(values))


@dataclass(frozen=True)
class BundleSpec:
    """What a task's bundles are built from. Sequences are stored as tuples.

    ``done_criteria`` are the task's locked test IDs: the task is done when they pass
    (§7.15 step 7). ``dependency_task_ids`` are the Jira keys of the tasks it is blocked
    by. ``handoff_records`` are §7.8 records (plain JSON objects) the caller found by
    exact lookup on story and task keys. ``test_log_path`` must be under
    ``workspace_root``. ``previous_session`` is the handoff record of the session the
    context limit just ended, for the fresh session of the same step (decision 0039).
    ``decisions`` are the owner's answers to the story's escalations (decision 0057);
    add one with :meth:`append_decision`. ``rebuild`` is set for a rebuild round's fix
    task (decision 0137): ``{round, acs: [{id, category}]}``, never an HS ID or scenario
    words (``RebuildRound.for_builders``).
    """

    jira_key: str
    story_key: str
    goal: str
    subtasks: Sequence[str]
    done_criteria: Sequence[str]
    linked_ids: Sequence[str]
    files: Sequence[str]
    dependency_task_ids: Sequence[str] = ()
    test_log_path: Path | None = None
    handoff_records: Sequence[Mapping[str, Any]] = ()
    previous_session: Mapping[str, Any] | None = None
    decisions: Sequence[Mapping[str, Any]] = ()
    rebuild: Mapping[str, Any] | None = None

    def __post_init__(self) -> None:
        for name in ("subtasks", "done_criteria", "files", "dependency_task_ids"):
            object.__setattr__(self, name, tuple(getattr(self, name)))
        object.__setattr__(self, "linked_ids", _dedupe(list(self.linked_ids)))
        object.__setattr__(self, "handoff_records", tuple(self.handoff_records))
        object.__setattr__(self, "decisions", tuple(self.decisions))

    def append_decision(self, decision: Mapping[str, Any]) -> BundleSpec:
        """A copy of this spec with ``decision`` added after the decisions it holds.

        ``decision`` is a recorded owner answer as a plain JSON object
        (``factory.escalation.resume.RecordedDecision.to_bundle``). One that names the
        same ``escalation_id`` as a decision already held replaces nothing and is not
        added again, so appending is safe to repeat.
        """
        ident = decision.get("escalation_id")
        if ident is not None and any(d.get("escalation_id") == ident for d in self.decisions):
            return self
        return replace(self, decisions=(*self.decisions, decision))

    @classmethod
    def from_task(
        cls,
        task: Task,
        *,
        test_log_path: Path | None = None,
        handoff_records: Sequence[Mapping[str, Any]] = (),
        previous_session: Mapping[str, Any] | None = None,
    ) -> BundleSpec:
        """A spec from a loaded Jira task: its ACs then BRs, checklist, and test IDs."""
        return cls(
            jira_key=task.key,
            story_key=task.story_key,
            goal=task.summary,
            subtasks=tuple(item.text for item in task.checklist),
            done_criteria=tuple(str(t) for t in task.test_ids),
            linked_ids=task.ac_ids + task.br_ids,
            files=task.files,
            dependency_task_ids=task.depends_on,
            test_log_path=test_log_path,
            handoff_records=handoff_records,
            previous_session=previous_session,
        )


def _app_path_problem(path: str) -> str | None:
    parts = path.split("/")
    if (
        not path
        or "\\" in path
        or path.startswith("/")
        or ":" in parts[0]
        or any(p in {"", ".", ".."} for p in parts)
    ):
        return f"task file {path!r} is not a relative path inside the app repository"
    if parts[0] == "holdout":
        return f"task file {path!r} is under holdout/"
    return None


#: The keys a bundle starts with, in this order (decision 0113): what the step works
#: from comes first, then answers, then reference text and logs. Agents read a bundle
#: from the top, and a planner that stopped at its context limit four times never
#: reached a ``research_note`` written last. Keys not listed keep their order after these.
BUNDLE_KEY_ORDER: tuple[str, ...] = (
    "schema",
    "step",
    "run_id",
    "task",
    "rebuild",
    "previous_session",
    "revision",
    "critic_findings",
    "previous_note_problems",
    "research_note",
    "plan",
    "approved_plan",
    "decisions",
    "questions",
    "spec",
    "design_sections",
    "engineering_rules",
    "handoff_records",
    "test_log",
)


def ordered_bundle(bundle: Mapping[str, Any]) -> JsonObject:
    """``bundle`` with its keys in :data:`BUNDLE_KEY_ORDER`, the rest after them."""
    first = {key: bundle[key] for key in BUNDLE_KEY_ORDER if key in bundle}
    return {**first, **{k: v for k, v in bundle.items() if k not in first}}


def has_handoff_content(record: Mapping[str, Any]) -> bool:
    """True when a §7.8 record holds something to hand on (decision 0113).

    A record with no agent notes, no commit, and no tests (a stopped or failed session
    that left nothing) is left out of bundles: dozens of them filled a bundle without
    telling the next session anything.
    """
    verified = record.get("verified") or {}
    notes = record.get("agentNotes") or {}
    return bool(
        verified.get("commit")
        or verified.get("tests")
        or any(notes.values() if isinstance(notes, Mapping) else ())
    )


def trim_test_log(text: str, tail: int = LOG_SECTION_TAIL) -> str:
    """The test log with each ``=== check/test`` section cut (decision 0113).

    A section is its opening header, the command's output, and its closing header
    (``=== <kind> <name>: <result> (...)``). A passing section keeps only its headers. A
    failing one keeps its last ``tail`` output lines, where cargo and pytest put the
    failures and the result, plus each ``error`` line of the cut part with the ``-->``
    location after it (a compile error is printed near the top). Each cut is marked with
    the number of lines left out. Lines outside sections are kept.
    """
    lines = text.splitlines()
    out: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.startswith(_LOG_HEADER):
            out.append(line)
            i += 1
            continue
        j = i + 1
        while j < len(lines) and not lines[j].startswith(_LOG_HEADER):
            j += 1
        body = lines[i + 1 : j]
        close = lines[j] if j < len(lines) else None
        passed = close is not None and close.partition(": ")[2].startswith("pass")
        keep_from = len(body) if passed else max(0, len(body) - tail)
        cut = body[:keep_from]
        errors: list[str] = []
        if not passed:
            for k, cut_line in enumerate(cut):
                if cut_line.startswith("error"):
                    errors.append(cut_line)
                    after = cut[k + 1] if k + 1 < len(cut) else ""
                    if after.lstrip().startswith("-->"):
                        errors.append(after)
        out.append(line)
        if errors:
            out.append(f"[error lines from the {len(cut)} lines cut below]")
            out.extend(errors)
        if cut:
            note = "; the check passed" if passed else ""
            out.append(f"[{len(cut)} output line(s) left out{note}]")
        out.extend(body[keep_from:])
        if close is not None:
            out.append(close)
        i = j + 1
    return "\n".join(out) + ("\n" if text.endswith("\n") else "")


def _json_copy(value: Any, what: str, problems: list[str]) -> Any:
    """A deep copy of ``value`` made of plain JSON values, or ``None`` with a problem."""
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))
    except (TypeError, ValueError) as exc:
        problems.append(f"{what} is not plain JSON ({exc})")
        return None


def quote_entry(entry: ParsedEntry) -> JsonObject:
    """An ID's exact text as bundles quote it: ``{id, file, heading, text}``."""
    return _quote(entry)


def _quote(entry: ParsedEntry) -> JsonObject:
    return {
        "id": entry.id,
        "file": entry.file,
        "heading": entry.section_heading,
        "text": entry.text,
    }


def _own_text(section: ParsedEntry, end: int, sections: Sequence[ParsedEntry]) -> str:
    """The section's text before its first subsection."""
    own_end = next((s.line for s in sections if section.line < s.line < end), end)
    return "\n".join(section.text.splitlines()[: own_end - section.line])


class BundleBuilder:
    """Builds and writes the step bundles of one run's tasks.

    ``answers`` maps an escalation ID to the owner's recorded answer (E2-S4); questions
    without one get ``"answer": null``.
    """

    def __init__(
        self,
        config: FactoryConfig,
        index: SpecIndex,
        run_id: str,
        *,
        answers: Mapping[uuid.UUID, str] | None = None,
    ) -> None:
        self._config = config
        self._index = index
        self._run_id = run_id
        self._answers = dict(answers or {})

    # --- paths --------------------------------------------------------------------

    def bundle_path(self, spec: BundleSpec, step: Step) -> Path:
        """``bundles_dir(run, story) / "<task>.<step>.json"``. Unsafe keys are a BundleError."""
        try:
            self._config.rpi_dir(self._run_id, spec.story_key, spec.jira_key)  # checks keys
            folder = self._config.bundles_dir(self._run_id, spec.story_key)
        except ValueError as exc:
            raise BundleError([str(exc)]) from None
        return folder / f"{spec.jira_key}.{Step(step).value}.json"

    # --- step bundles -------------------------------------------------------------

    def research(self, spec: BundleSpec, note_problems: Sequence[str] = ()) -> Path:
        """``note_problems`` are the code checks the previous note failed (decision 0034)."""
        bundle = self.base(spec)
        bundle["questions"] = self._questions(spec)
        if note_problems:
            bundle["previous_note_problems"] = list(note_problems)
        return self._write(spec, Step.RESEARCH, bundle)

    def plan(
        self,
        spec: BundleSpec,
        research_note: Mapping[str, Any],
        *,
        previous_plan: Mapping[str, Any] | None = None,
        findings: Sequence[Mapping[str, Any]] = (),
    ) -> Path:
        """A revision adds the previous plan and the findings to answer (decision 0034).

        Findings come from the critic, the plan structure check, the owner, or a repeated
        test failure; each is ``{"cites": ..., "text": ...}``.
        """
        bundle = self.base(spec)
        bundle["questions"] = self._questions(spec)
        problems: list[str] = []
        bundle["research_note"] = self._resolve_note(research_note, problems)
        if previous_plan is not None or findings:
            bundle["revision"] = {
                "previous_plan": _json_copy(previous_plan, "the previous plan", problems),
                "findings": _json_copy(list(findings), "revision findings", problems),
            }
        if problems:
            raise BundleError(problems)
        return self._write(spec, Step.PLAN, bundle)

    def critique(self, spec: BundleSpec, plan: Mapping[str, Any]) -> Path:
        bundle = self.base(spec)
        problems: list[str] = []
        bundle["plan"] = _json_copy(plan, "the plan", problems)
        bundle["engineering_rules"] = self._engineering_rules(problems)
        if problems:
            raise BundleError(problems)
        return self._write(spec, Step.CRITIQUE, bundle)

    def implement(
        self,
        spec: BundleSpec,
        approved_plan: Mapping[str, Any],
        critic_findings: Sequence[Mapping[str, Any]] = (),
    ) -> Path:
        bundle = self.base(spec)
        problems: list[str] = []
        bundle["approved_plan"] = _json_copy(approved_plan, "the approved plan", problems)
        bundle["critic_findings"] = _json_copy(list(critic_findings), "critic findings", problems)
        if problems:
            raise BundleError(problems)
        return self._write(spec, Step.IMPLEMENT, bundle)

    # --- base bundle --------------------------------------------------------------

    def base(self, spec: BundleSpec) -> JsonObject:
        """The base bundle as a JSON object. Raises :class:`BundleError` listing all problems."""
        self.bundle_path(spec, Step.RESEARCH)  # unsafe run, story, or task keys raise here
        problems: list[str] = []
        for path in spec.files:
            problem = _app_path_problem(path)
            if problem:
                problems.append(problem)

        quotes = []
        for ident in spec.linked_ids:
            try:
                quotes.append(_quote(self._index.get_by_id(ident)))
            except SpecLookupError as exc:
                problems.append(f"linked ID: {exc}")

        copies = [
            _json_copy(r, f"handoff record {i}", problems)
            for i, r in enumerate(spec.handoff_records, 1)
        ]
        records = [r for r in copies if isinstance(r, Mapping) and has_handoff_content(r)]
        previous = (
            _json_copy(spec.previous_session, "the previous session's record", problems)
            if spec.previous_session is not None
            else None
        )
        decisions = [
            _json_copy(d, f"decision {i}", problems) for i, d in enumerate(spec.decisions, 1)
        ]
        rebuild = (
            _json_copy(spec.rebuild, "the rebuild round", problems)
            if spec.rebuild is not None
            else None
        )
        design = self._design_sections(spec, problems)
        test_log = self._test_log(spec.test_log_path, problems)
        if problems:
            raise BundleError(problems)
        bundle: JsonObject = {
            "schema": BUNDLE_SCHEMA,
            "run_id": self._run_id,
            "task": {
                "key": spec.jira_key,
                "story_key": spec.story_key,
                "goal": spec.goal,
                "subtasks": list(spec.subtasks),
                "done_criteria": list(spec.done_criteria),
                "files": list(spec.files),
                "dependency_task_ids": list(spec.dependency_task_ids),
            },
            "spec": quotes,
            "design_sections": design,
            "handoff_records": records,
            "test_log": test_log,
        }
        if previous is not None:
            bundle["previous_session"] = previous
        if decisions:
            bundle["decisions"] = decisions
        if rebuild is not None:
            bundle["rebuild"] = rebuild
        return bundle

    def design_sections(self, files: Sequence[str], linked_ids: Sequence[str]) -> list[JsonObject]:
        """The design sections naming one of ``files`` or ``linked_ids``, quoted exactly.

        The same selection as a task's base bundle; used for a story's test-writer bundle
        (decision 0061). Raises :class:`BundleError` when a design document is not indexed.
        """
        problems: list[str] = []
        quoted = self._select_design(files, linked_ids, problems)
        if problems:
            raise BundleError(problems)
        return quoted

    def _design_sections(self, spec: BundleSpec, problems: list[str]) -> list[JsonObject]:
        return self._select_design(spec.files, spec.linked_ids, problems)

    def _select_design(
        self, files: Sequence[str], linked_ids: Sequence[str], problems: list[str]
    ) -> list[JsonObject]:
        """Design sections whose own text names a task file or linked ID (decision 0030).

        A section is matched on its text before its first subsection, and quoted whole.
        A section inside one already quoted is not quoted again.
        """
        file_patterns = [re.compile(rf"(?<![\w./-]){re.escape(f)}(?![\w/-])") for f in files]
        linked = set(linked_ids)

        def mentions(text: str) -> bool:
            if linked.intersection(_ID_MENTION.findall(text)):
                return True
            return any(p.search(text) for p in file_patterns)

        quoted: list[JsonObject] = []
        for doc in self._config.bundles.design_docs:
            sections = self._index.sections_in(doc)
            if not sections:
                problems.append(f"bundles.design_docs: {doc} has no sections in the spec index")
                continue
            chosen: list[tuple[int, int]] = []
            for section in sections:
                end = section.line + len(section.text.splitlines())
                if any(start <= section.line < stop for start, stop in chosen):
                    continue
                if mentions(_own_text(section, end, sections)):
                    chosen.append((section.line, end))
                    quoted.append(
                        {"file": doc, "heading": section.section_heading, "text": section.text}
                    )
        return quoted

    def _test_log(self, path: Path | None, problems: list[str]) -> JsonObject | None:
        if path is None:
            return None
        root = self._config.workspace_root.resolve()
        resolved = Path(path).resolve()
        if not resolved.is_relative_to(root):
            problems.append(f"test log {path} is outside workspace_root")
            return None
        relative = resolved.relative_to(root)
        if relative.parts[:1] and relative.parts[0] in _FORBIDDEN_WORKSPACE_DIRS:
            problems.append(f"test log {path} is under {relative.parts[0]}/")
            return None
        if not resolved.is_file():
            problems.append(f"test log {path} does not exist")
            return None
        text = resolved.read_text(encoding="utf-8", errors="replace")
        return {"path": relative.as_posix(), "text": trim_test_log(text)}

    # --- step additions -----------------------------------------------------------

    def _questions(self, spec: BundleSpec) -> list[JsonObject]:
        """The task's earlier questions, oldest first. Invalid or linked files are skipped.

        :func:`~factory.escalation.questions.import_questions` reports invalid files; a
        bundle only leaves them out.
        """
        directory = questions_dir(self._config.rpi_dir(self._run_id, spec.story_key, spec.jira_key))
        if not directory.is_dir() or directory.is_symlink():
            return []
        real_dir = directory.resolve()
        candidates = [
            p
            for p in directory.glob("*.json")
            if not p.is_symlink() and p.is_file() and p.resolve().parent == real_dir
        ]
        candidates.sort(key=lambda p: (p.stat().st_mtime_ns, p.name))
        found = []
        for path in candidates:
            try:
                raised = read_question_file(path)
            except QuestionError:
                continue
            found.append(
                {
                    "escalation_id": str(raised.escalation_id),
                    "code": raised.question.code.value,
                    "ids": list(raised.question.ids),
                    "question": raised.question.question,
                    "options": list(raised.question.options),
                    "answer": self._answers.get(raised.escalation_id),
                }
            )
        return found

    def _resolve_note(self, note: Mapping[str, Any], problems: list[str]) -> JsonObject | None:
        """A copy of the research note with cited IDs and sections replaced by exact text."""
        copied = _json_copy(note, "the research note", problems)
        if copied is None:
            return None
        if not isinstance(copied, dict):
            problems.append("the research note must be a JSON object")
            return None
        ids = copied.get(NOTE_IDS_KEY)
        sections = copied.get(NOTE_SECTIONS_KEY)
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            problems.append(f"research note: {NOTE_IDS_KEY!r} must be a list of IDs")
            return None
        if not isinstance(sections, list) or not all(
            isinstance(s, dict)
            and isinstance(s.get("file"), str)
            and isinstance(s.get("heading"), str)
            for s in sections
        ):
            problems.append(
                f"research note: {NOTE_SECTIONS_KEY!r} must be a list of {{file, heading}} objects"
            )
            return None

        resolved_ids = []
        for ident in _dedupe(ids):
            try:
                resolved_ids.append(_quote(self._index.get_by_id(ident)))
            except SpecLookupError as exc:
                problems.append(f"research note: {exc}")
        resolved_sections = []
        for cited in sections:
            try:
                text = self._index.get_section(cited["file"], cited["heading"])
            except SpecLookupError as exc:
                problems.append(f"research note: {exc}")
                continue
            heading = normalize_heading(cited["heading"])
            resolved_sections.append({"file": cited["file"], "heading": heading, "text": text})
        copied[NOTE_IDS_KEY] = resolved_ids
        copied[NOTE_SECTIONS_KEY] = resolved_sections
        return copied

    def engineering_rules(self) -> list[JsonObject]:
        """Each ``bundles.engineering_rules`` section as ``{file, heading, text}``.

        Raises :class:`BundleError` when a section is missing from the pack.
        """
        problems: list[str] = []
        rules = self._engineering_rules(problems)
        if problems:
            raise BundleError(problems)
        return rules

    def _engineering_rules(self, problems: list[str]) -> list[JsonObject]:
        rules = []
        for file, heading in self._config.bundles.rule_sections():
            try:
                text = self._index.get_section(file, heading)
            except SpecLookupError as exc:
                problems.append(f"bundles.engineering_rules: {exc}")
                continue
            rules.append({"file": file, "heading": normalize_heading(heading), "text": text})
        return rules

    # --- writing ------------------------------------------------------------------

    def _write(self, spec: BundleSpec, step: Step, bundle: JsonObject) -> Path:
        bundle = ordered_bundle({**bundle, "step": step.value})
        target = self.bundle_path(spec, step)
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_name(f".{target.name}.tmp")
        text = json.dumps(bundle, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
        temp.write_text(text, encoding="utf-8", newline="\n")
        temp.replace(target)
        return target
