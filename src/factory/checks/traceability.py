"""The traceability check: every code change maps to a story, every AC has a passing test.

Stage 6 runs it on a story branch before the merge (brief §3, §7.4; decision 0070). It is
code, not an agent, and reads only git and test-run output:

1. **Commits.** Every commit in ``base..head`` that changes a file must name a story of
   the plan in its subject. The subject's first word is a Jira key: the story's own key
   (the test writer's ``<story>: tests ...`` and each fix's ``<story> fix round ...``) or
   the key of one of its tasks (``<task> <task-id>: ...``, decision 0067). With
   ``story_key`` set, the key must belong to that story. A commit that names no key, an
   unknown key, or another story's key is an :class:`UnlinkedCommit`. A commit that
   changes no file is skipped. A commit with no leading key that only adds owner
   decision records (``docs/decisions/<escalation-id>.md``) belongs to the story those
   records name (:func:`decision_record_story`, decision 0118).
2. **ACs.** For every AC that the plan's tasks list (only the story's tasks when
   ``story_key`` is set), some test file at ``head`` carries its ``@AC-xxx`` tag (a slice
   tag ``@AC-xxx:<slice>`` counts), and at least one of the AC's test IDs passed in the
   given test results. An AC with no tagged test file is ``missing``; one with tagged
   tests but no passing result is ``not_passing``.

:func:`check_traceability` returns a :class:`TraceabilityReport`; ``report.ok`` is the
verdict. Test files are read from the ``head`` commit, not the working tree, so the check
judges what would be merged.

Script: ``python -m factory.checks.traceability --repo <worktree> --base <ref>
--plan <runs/<run>/plan/plan.json> [--story KEY] [--results tests-x.json ...]`` prints
the report and exits 0 when it passes, 1 when it does not, 2 on a usage or input error.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Final, Literal

from factory.agents.guard_checks import DEFAULT_TEST_PATHS, matches_entries
from factory.jira.plan_loader import JiraPlan, Task

#: A Jira issue key at the start of a commit subject, e.g. ``SMOKE-3`` in ``SMOKE-3 T1: x``,
#: or a rebuild round's fix task, ``SMOKE-2-R1`` (decision 0137; in the plan only when it is
#: given ``RunPlan.full_plan()``).
_LEADING_KEY: Final = re.compile(r"([A-Z][A-Z0-9_]*-[0-9]+(?:-R[1-9][0-9]*)?)(?![A-Za-z0-9_-])")
#: An owner decision record, ``docs/decisions/<escalation-id>.md`` (decision 0057).
_DECISION_FILE: Final = re.compile(
    r"docs/decisions/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.md"
)
#: The story line of a decision record.
_DECISION_STORY: Final = re.compile(r"^- Story: ([A-Z][A-Z0-9_]*-[0-9]+)\s*$", re.MULTILINE)

AcStatus = Literal["passing", "not_passing", "missing"]
TestResult = Literal["pass", "fail"]


class TraceabilityError(Exception):
    """The check cannot run: git fails, a ref does not exist, or the story is unknown."""


# --- the report ------------------------------------------------------------------------


@dataclass(frozen=True)
class UnlinkedCommit:
    """A commit that changes files but names no story of the plan (or the wrong one)."""

    sha: str
    subject: str
    files: tuple[str, ...]
    reason: str

    def to_json(self) -> dict[str, Any]:
        return {
            "sha": self.sha,
            "subject": self.subject,
            "files": list(self.files),
            "reason": self.reason,
        }


@dataclass(frozen=True)
class AcTrace:
    """One AC: the test files tagged for it, its passing test IDs, and its commits.

    ``commits`` are the linked commits whose key is a task listing this AC, oldest first.
    """

    ac_id: str
    status: AcStatus
    test_files: tuple[str, ...]
    passing_tests: tuple[str, ...]
    commits: tuple[str, ...]

    def to_json(self) -> dict[str, Any]:
        return {
            "ac": self.ac_id,
            "status": self.status,
            "test_files": list(self.test_files),
            "passing_tests": list(self.passing_tests),
            "commits": list(self.commits),
        }


@dataclass(frozen=True)
class TraceabilityReport:
    """What :func:`check_traceability` found. ``ok`` when nothing is unlinked or missing."""

    story_key: str | None
    base: str
    head: str
    acs: tuple[AcTrace, ...]
    unlinked_commits: tuple[UnlinkedCommit, ...]
    linked_commits: tuple[str, ...] = field(default=())

    @property
    def passing_acs(self) -> tuple[str, ...]:
        return tuple(a.ac_id for a in self.acs if a.status == "passing")

    @property
    def missing_acs(self) -> tuple[str, ...]:
        """ACs that no test file at ``head`` carries a tag for."""
        return tuple(a.ac_id for a in self.acs if a.status == "missing")

    @property
    def not_passing_acs(self) -> tuple[str, ...]:
        """ACs with tagged tests, none of which passed in the results."""
        return tuple(a.ac_id for a in self.acs if a.status == "not_passing")

    @property
    def ok(self) -> bool:
        return not self.unlinked_commits and all(a.status == "passing" for a in self.acs)

    def problems(self) -> list[str]:
        """One line per failure, in a stable order: commits, then ACs."""
        out = [f"commit {c.sha[:12]} {c.subject!r}: {c.reason}" for c in self.unlinked_commits]
        for ac in self.acs:
            if ac.status == "missing":
                out.append(f"{ac.ac_id}: no test file carries @{ac.ac_id}")
            elif ac.status == "not_passing":
                out.append(f"{ac.ac_id}: no test for it passed")
        return out

    def to_json(self) -> dict[str, Any]:
        return {
            "story": self.story_key,
            "base": self.base,
            "head": self.head,
            "ok": self.ok,
            "passing_acs": list(self.passing_acs),
            "missing_acs": list(self.missing_acs),
            "not_passing_acs": list(self.not_passing_acs),
            "unlinked_commits": [c.to_json() for c in self.unlinked_commits],
            "linked_commits": list(self.linked_commits),
            "acs": [a.to_json() for a in self.acs],
        }


# --- git -------------------------------------------------------------------------------


def _git(repo: Path, *args: str) -> str:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=repo,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError as error:
        raise TraceabilityError(f"cannot run git in {repo}: {error}") from None
    if result.returncode != 0:
        raise TraceabilityError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def _resolve(repo: Path, ref: str) -> str:
    return _git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").strip()


@dataclass(frozen=True)
class Commit:
    """A commit's SHA, subject line, and the paths it changes (against its first parent)."""

    sha: str
    subject: str
    files: tuple[str, ...]
    #: The story a decision-record commit names in its files (decision 0118), else ``None``.
    record_story: str | None = None


def decision_record_story(repo: Path, commit: Commit) -> str | None:
    """The story a commit that only adds owner decision records belongs to, or ``None``.

    Such a commit changes only ``docs/decisions/<escalation-id>.md`` files, and each file
    (read at that commit) names the same story on its ``- Story: <key>`` line, as
    :func:`factory.escalation.resume.render_decision` writes it. Runs before decision
    0118 committed these records without a leading key.
    """
    if not commit.files or not all(_DECISION_FILE.fullmatch(f) for f in commit.files):
        return None
    stories: set[str] = set()
    for rel in commit.files:
        try:
            text = _git(repo, "show", f"{commit.sha}:{rel}")
        except TraceabilityError:
            return None
        found = _DECISION_STORY.search(text)
        if found is None:
            return None
        stories.add(found.group(1))
    return stories.pop() if len(stories) == 1 else None


def read_commits(repo: Path, base: str, head: str = "HEAD") -> list[Commit]:
    """Each commit in ``base..head``, oldest first, with the files it changes.

    A merge commit's files are its changes against its first parent.
    """
    out = _git(repo, "log", "--reverse", "--format=%H%x00%s%x00", f"{base}..{head}")
    parts = out.split("\0")
    commits: list[Commit] = []
    for i in range(0, len(parts) - 1, 2):
        sha = parts[i].strip()
        if not sha:
            continue
        listed = _git(
            repo,
            "diff-tree",
            "--root",
            "-r",
            "-m",
            "--first-parent",
            "--no-commit-id",
            "--no-renames",
            "--name-only",
            "-z",
            sha,
        )
        files = tuple(dict.fromkeys(p for p in listed.split("\0") if p))
        commits.append(Commit(sha, parts[i + 1], files))
    return commits


def read_test_files(
    repo: Path, head: str = "HEAD", test_paths: Sequence[str] = DEFAULT_TEST_PATHS
) -> dict[str, str]:
    """Path → text of every file under ``test_paths`` in the ``head`` commit."""
    listed = _git(repo, "ls-tree", "-r", "-z", "--name-only", head)
    out: dict[str, str] = {}
    for rel in sorted(p for p in listed.split("\0") if p):
        if matches_entries(rel, test_paths):
            out[rel] = _git(repo, "show", f"{head}:{rel}")
    return out


# --- test results ----------------------------------------------------------------------


def results_from_runs(runs: Iterable[Mapping[str, Any]]) -> dict[str, TestResult]:
    """Test ID → result from test-run JSON (``TestRunResult.to_json()``), later runs win.

    Each run's ``tests`` is a list of ``{"id", "result"}`` (or a mapping ID → result).
    """
    merged: dict[str, TestResult] = {}
    for run in runs:
        tests = run.get("tests", [])
        pairs: Iterable[tuple[Any, Any]]
        if isinstance(tests, Mapping):
            pairs = tests.items()
        else:
            pairs = ((t.get("id"), t.get("result")) for t in tests if isinstance(t, Mapping))
        for test_id, result in pairs:
            if isinstance(test_id, str) and result in ("pass", "fail"):
                merged[test_id] = result
    return merged


# --- the check -------------------------------------------------------------------------


def _tag(ac_id: str) -> re.Pattern[str]:
    # ``@AC-001`` and ``@AC-001:unit``, never ``@AC-0012``.
    return re.compile(re.escape(f"@{ac_id}") + r"(?!\d)")


def _test_ac(test_id: str) -> str | None:
    if not test_id.startswith("@"):
        return None
    return test_id[1:].split(":", 1)[0] or None


def _leading_key(subject: str) -> str | None:
    match = _LEADING_KEY.match(subject.strip())
    return match.group(1) if match else None


def _scope(plan: JiraPlan, story_key: str | None) -> tuple[Task, ...]:
    if story_key is None:
        return plan.tasks
    if story_key not in {s.key for s in plan.stories}:
        raise TraceabilityError(f"story {story_key} is not in the plan")
    return plan.tasks_of(story_key)


def link_commits(
    commits: Sequence[Commit], plan: JiraPlan, story_key: str | None = None
) -> tuple[list[tuple[Commit, str]], list[UnlinkedCommit]]:
    """Split ``commits`` into ``(commit, key)`` pairs that name a story and unlinked ones."""
    story_of = {s.key: s.key for s in plan.stories}
    story_of.update({t.key: t.story_key for t in plan.tasks})
    linked: list[tuple[Commit, str]] = []
    unlinked: list[UnlinkedCommit] = []
    for commit in commits:
        if not commit.files:
            continue
        key = _leading_key(commit.subject) or commit.record_story
        reason: str | None = None
        if key is None:
            reason = "the subject does not start with a Jira story or task key"
        elif key not in story_of:
            reason = f"{key} is not a story or task of the plan"
        elif story_key is not None and story_of[key] != story_key:
            reason = f"{key} belongs to story {story_of[key]}, not {story_key}"
        if reason is None and key is not None:
            linked.append((commit, key))
        else:
            unlinked.append(UnlinkedCommit(commit.sha, commit.subject, commit.files, reason or ""))
    return linked, unlinked


def trace_acs(
    tasks: Sequence[Task],
    test_files: Mapping[str, str],
    results: Mapping[str, str],
    linked: Sequence[tuple[Commit, str]] = (),
) -> tuple[AcTrace, ...]:
    """One :class:`AcTrace` per AC the tasks list, in plan order."""
    ac_ids = list(dict.fromkeys(ac for t in tasks for ac in t.ac_ids))
    tasks_by_key = {t.key: t for t in tasks}
    traces: list[AcTrace] = []
    for ac_id in ac_ids:
        tag = _tag(ac_id)
        files = tuple(rel for rel, text in test_files.items() if tag.search(text))
        passing = tuple(
            sorted(tid for tid, res in results.items() if res == "pass" and _test_ac(tid) == ac_id)
        )
        commits = tuple(
            c.sha for c, key in linked if key in tasks_by_key and ac_id in tasks_by_key[key].ac_ids
        )
        status: AcStatus = "missing" if not files else "passing" if passing else "not_passing"
        traces.append(AcTrace(ac_id, status, files, passing, commits))
    return tuple(traces)


def check_traceability(
    repo: Path,
    plan: JiraPlan,
    results: Mapping[str, str],
    *,
    base: str,
    head: str = "HEAD",
    story_key: str | None = None,
    test_paths: Sequence[str] = DEFAULT_TEST_PATHS,
) -> TraceabilityReport:
    """Check ``base..head`` of ``repo`` against ``plan`` and the test ``results``.

    ``results`` maps test IDs (``@AC-001``, ``@AC-001:unit``) to ``pass`` or ``fail``,
    e.g. from :func:`results_from_runs`.
    """
    tasks = _scope(plan, story_key)
    base_sha, head_sha = _resolve(repo, base), _resolve(repo, head)
    if not base_sha or not head_sha:
        missing = base if not base_sha else head
        raise TraceabilityError(f"{missing} is not a commit in {repo}")
    commits = [
        c if _leading_key(c.subject) else replace(c, record_story=decision_record_story(repo, c))
        for c in read_commits(repo, base_sha, head_sha)
    ]
    linked, unlinked = link_commits(commits, plan, story_key)
    test_files = read_test_files(repo, head_sha, test_paths)
    return TraceabilityReport(
        story_key=story_key,
        base=base_sha,
        head=head_sha,
        acs=trace_acs(tasks, test_files, results, linked),
        unlinked_commits=tuple(unlinked),
        linked_commits=tuple(c.sha for c, _ in linked),
    )


# --- the script ------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m factory.checks.traceability",
        description="Check that every commit names a story and every AC has a passing test.",
    )
    parser.add_argument("--repo", type=Path, required=True, help="the story's worktree")
    parser.add_argument("--base", required=True, help="the commit the branch starts from")
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--plan", type=Path, required=True, help="the run's plan.json")
    parser.add_argument("--story", default=None, help="only this story's commits and ACs")
    parser.add_argument(
        "--results", type=Path, nargs="*", default=[], help="test-run JSON files, oldest first"
    )
    parser.add_argument(
        "--test-path", action="append", default=None, help="test path entry (repeatable)"
    )
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)

    # The run plan lives in the importer, which imports factory.checks: import it here.
    from factory.jira.importer import RunPlan

    try:
        plan = RunPlan.from_json(json.loads(args.plan.read_text(encoding="utf-8"))).plan
        runs = [json.loads(p.read_text(encoding="utf-8")) for p in args.results]
        report = check_traceability(
            args.repo,
            plan,
            results_from_runs(runs),
            base=args.base,
            head=args.head,
            story_key=args.story,
            test_paths=tuple(args.test_path or DEFAULT_TEST_PATHS),
        )
    except (OSError, ValueError, KeyError, TraceabilityError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report.to_json(), indent=2))
    else:
        print("TRACEABLE" if report.ok else "NOT TRACEABLE")
        for line in report.problems():
            print(f"  {line}")
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
