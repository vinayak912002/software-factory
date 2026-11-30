"""One pull request per story: create, merge after the definition of done, clean up (§7.13).

Decision 0075. Stage 6 ends a story here, after its code review came back ``clean``:

1. :func:`create_story_pr` opens the story's pull request from ``story/<id>-<slug>``
   against ``app_default_branch``. Its body names the story, its AC IDs, and each task's
   summary. With ``github.dry_run: true`` the pull request is the JSON file
   ``<workspace_root>/runs/<run-id>/github/prs/<story>.json``; with ``false`` the branch
   is pushed and the pull request opened through PyGithub (an open or merged one for the
   same head and base is reused), and the same file records it under ``github``.
2. :func:`merge_pr` merges it only when :func:`check_merge_gate` passes:

   - **review approval**: the story's latest code-review round is ``clean`` and reviewed
     an ancestor of ``HEAD``; commits after it change only the story's progress file;
   - **tests**: at least one test-run result for ``HEAD``, and every test and check in
     them passed;
   - **traceability**: :func:`~factory.checks.traceability.check_traceability` on the
     story branch from its merge base, scoped to the story, is ``ok``.

   Dry run: the orchestrator merges ``HEAD`` into ``app_default_branch`` in the app clone
   with ``--no-ff``, nothing pushed. Live: the pull request is merged on GitHub at that
   ``HEAD``, then the app clone's default branch is fast-forwarded from ``origin``. A
   merge conflict aborts the merge and raises :class:`MergeConflictError`
   (``STUCK-CONFLICT``).
3. :func:`cleanup_worktree` removes ``<workspace_root>/worktrees/<run>/<story>/`` once its
   branch is merged; the branch itself is kept.

Every step is repeat-safe (§7.1): an existing pull request file is reused, a merged pull
request merges nothing, and a removed worktree is a no-op.
"""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal

from github import GithubException
from github.Repository import Repository

from factory.config import FactoryConfig
from factory.db.models import StopCode
from factory.escalation.github_issues import (
    GithubUnavailableError,
    github_dir,
    open_repo,
)
from factory.graph.worktree import (
    WorkspaceError,
    changed_between,
    head_commit,
    merge_base,
)
from factory.records.render import story_progress_path

#: Pull request files' folder under ``runs/<run-id>/github/``.
PRS_DIR: Final = "prs"
PR_FORMAT: Final = "factory-pull-request/1"

#: Stop codes of a story whose merge cannot go ahead.
GATE_STOP: Final = StopCode.POLICY
CONFLICT_STOP: Final = StopCode.CONFLICT

_STORY_KEY = re.compile(r"[A-Z][A-Z0-9_]*-[0-9]+")
#: A pull request's ID: the story's key, or ``<story>-r<n>`` for rebuild round ``n``.
_PR_ID = re.compile(r"(?P<story>[A-Z][A-Z0-9_]*-[0-9]+)(?:-r(?P<round>[1-9][0-9]*))?")
_ROUND_FILE = re.compile(r"round-([1-9][0-9]*)\.json")

PrState = Literal["open", "closed"]


class PrError(Exception):
    """A pull request step cannot run (no PR file, a bad story key, a dirty clone)."""


class MergeConflictError(PrError):
    """The story branch does not merge cleanly into ``app_default_branch``."""

    stop_code: Final = CONFLICT_STOP


# --- the pull request ------------------------------------------------------------------


@dataclass(frozen=True)
class PrTask:
    key: str
    summary: str
    ac_ids: tuple[str, ...]


@dataclass(frozen=True)
class PrSpec:
    """What the story's pull request says (title and body are built from it)."""

    run_id: str
    story_key: str
    summary: str
    branch: str
    base: str
    ac_ids: tuple[str, ...]
    tasks: tuple[PrTask, ...]
    rebuild_round: int | None = None
    """Set for a rebuild round's pull request (``<story>-r<n>``, decision 0137)."""

    def __post_init__(self) -> None:
        if not _STORY_KEY.fullmatch(self.story_key):
            raise PrError(f"story key {self.story_key!r} is not a Jira key")

    @classmethod
    def from_plan(
        cls,
        plan: Any,
        story_key: str,
        *,
        run_id: str,
        branch: str,
        base: str,
        rebuild_round: int | None = None,
    ) -> PrSpec:
        """The spec of ``story_key`` in ``plan`` (a :class:`~factory.jira.JiraPlan`).

        A rebuild round's pull request lists only the round's fix task, ``<story>-R<n>``,
        which must be in ``plan`` (``RunPlan.full_plan()``).
        """
        story = next((s for s in plan.stories if s.key == story_key), None)
        if story is None:
            raise PrError(f"the plan has no story {story_key}")
        own = plan.tasks_of(story_key)
        if rebuild_round is not None:
            key = f"{story_key}-R{rebuild_round}"
            own = tuple(t for t in own if t.key == key)
            if not own:
                raise PrError(f"the plan has no rebuild task {key}")
        tasks = tuple(PrTask(t.key, t.summary, tuple(t.ac_ids)) for t in own)
        acs: list[str] = []
        for task in tasks:
            acs += [ac for ac in task.ac_ids if ac not in acs]
        return cls(run_id, story_key, story.summary, branch, base, tuple(acs), tasks, rebuild_round)

    @property
    def pr_id(self) -> str:
        """``<story>``, or ``<story>-r<n>`` for a rebuild round."""
        return pr_id(self.story_key, self.rebuild_round)

    @property
    def title(self) -> str:
        title = f"{self.story_key} {' '.join(self.summary.split())}"
        if self.rebuild_round is not None:
            title += f" (rebuild round {self.rebuild_round})"
        return title

    def body(self) -> str:
        acs = ", ".join(self.ac_ids) if self.ac_ids else "none"
        lines = [
            f"Story: {self.story_key}",
            run_line(self.run_id),
            f"Acceptance criteria: {acs}",
            "",
            "Tasks:",
            *(
                f"- {t.key}: {' '.join(t.summary.split())} ({', '.join(t.ac_ids) or 'no AC'})"
                for t in self.tasks
            ),
            "",
            f"Handoff records: `{story_progress_path(self.story_key)}`.",
            "",
            "Opened by the software factory. It merges this pull request only after the"
            " code review is clean, every test passes, and the traceability check passes.",
        ]
        return "\n".join(lines) + "\n"

    def to_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "run_id": self.run_id,
            "story_key": self.story_key,
            "summary": self.summary,
            "branch": self.branch,
            "base": self.base,
            "ac_ids": list(self.ac_ids),
            "tasks": [
                {"key": t.key, "summary": t.summary, "ac_ids": list(t.ac_ids)} for t in self.tasks
            ],
        }
        if self.rebuild_round is not None:
            data["rebuild_round"] = self.rebuild_round
        return data


def pr_id(story_key: str, rebuild_round: int | None = None) -> str:
    """A pull request's ID: ``<story>``, or ``<story>-r<n>`` for rebuild round ``n``."""
    return story_key if rebuild_round is None else f"{story_key}-r{rebuild_round}"


def pr_path(config: FactoryConfig, run_id: str, ident: str) -> Path:
    """``<workspace_root>/runs/<run-id>/github/prs/<id>.json``; ``ident`` is :func:`pr_id`."""
    if not _PR_ID.fullmatch(ident):
        raise PrError(f"pull request ID {ident!r} is not a Jira key or <key>-r<n>")
    return github_dir(config, run_id) / PRS_DIR / f"{ident}.json"


def read_pr(config: FactoryConfig, run_id: str, ident: str) -> dict[str, Any] | None:
    """The pull request file of ``ident`` (a story key or :func:`pr_id`), or ``None``."""
    path = pr_path(config, run_id, ident)
    if not path.is_file():
        return None
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    if data.get("format") != PR_FORMAT:
        raise PrError(f"{path} is not a {PR_FORMAT} file")
    return data


def latest_pr(config: FactoryConfig, run_id: str, story_key: str) -> dict[str, Any] | None:
    """The story's newest pull request file: its highest rebuild round's, else its first.

    Evidence reads this one (decision 0137): a rebuilt story's code is the round's merge.
    """
    folder = github_dir(config, run_id) / PRS_DIR
    rounds: list[int] = []
    if folder.is_dir():
        for path in folder.glob(f"{story_key}-r*.json"):
            match = _PR_ID.fullmatch(path.stem)
            if match and match["story"] == story_key and match["round"]:
                rounds.append(int(match["round"]))
    for number in sorted(rounds, reverse=True):
        found = read_pr(config, run_id, pr_id(story_key, number))
        if found is not None:
            return found
    return read_pr(config, run_id, story_key)


def pr_link(config: FactoryConfig, data: Mapping[str, Any]) -> str:
    """The pull request's URL in live mode, else its file relative to ``workspace_root``."""
    live = data.get("github")
    if isinstance(live, Mapping) and isinstance(live.get("url"), str):
        return str(live["url"])
    path = pr_path(config, str(data["spec"]["run_id"]), str(data["id"]))
    return path.resolve().relative_to(config.workspace_root.resolve()).as_posix()


def _now() -> datetime:
    return datetime.now(UTC)


def _write(path: Path, data: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    text = json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    temp.write_bytes(text.encode("utf-8"))
    temp.replace(path)


# --- git -------------------------------------------------------------------------------


def _git(
    cwd: Path, *args: str, env: Mapping[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    from factory.graph.worktree import GIT_USER_EMAIL, GIT_USER_NAME

    return subprocess.run(
        ["git", "-c", f"user.name={GIT_USER_NAME}", "-c", f"user.email={GIT_USER_EMAIL}", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0", **(env or {})},
    )


def _git_ok(cwd: Path, *args: str) -> str:
    result = _git(cwd, *args)
    if result.returncode != 0:
        raise WorkspaceError(
            f"git {' '.join(args)} failed (exit {result.returncode}): "
            f"{(result.stderr or result.stdout).strip()}"
        )
    return result.stdout.strip()


def _is_ancestor(repo: Path, older: str, newer: str) -> bool:
    return _git(repo, "merge-base", "--is-ancestor", older, newer).returncode == 0


Pusher = Callable[[Path, str], None]
"""Push ``branch`` from a worktree to ``origin`` (live mode)."""


def token_push(config: FactoryConfig, source: str = "HEAD") -> Pusher:
    """Push with ``GITHUB_TOKEN`` as an HTTP header given through git's environment
    config (``GIT_CONFIG_*``), so the token is never on a command line or in a file.

    ``source`` is what is pushed to ``refs/heads/<branch>``: the worktree's ``HEAD`` (a
    story branch), or a local ref such as ``refs/heads/main`` (decision 0096)."""

    def push(worktree: Path, branch: str) -> None:
        token = config.env.github_token
        if token is None or not token.get_secret_value():
            raise GithubUnavailableError("GITHUB_TOKEN is not set; a live push needs it")
        basic = base64.b64encode(f"x-access-token:{token.get_secret_value()}".encode()).decode()
        env = {
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
            "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {basic}",
        }
        refspec = f"{source}:refs/heads/{branch}"
        result = _git(worktree, "push", "--quiet", "origin", refspec, env=env)
        if result.returncode != 0:
            raise GithubUnavailableError(f"git push of {branch} failed (exit {result.returncode})")

    return push


def _has_branch(repo: Repository, branch: str) -> bool:
    try:
        repo.get_branch(branch)
    except GithubException as exc:
        if exc.status == 404:
            return False
        raise
    return True


# --- create ----------------------------------------------------------------------------


def run_line(run_id: str) -> str:
    """The pull request body line that names the run that opened it (decision 0116)."""
    return f"Run: {run_id}"


def _find_pull(repo: Repository, branch: str, base: str, run_id: str) -> tuple[int, str] | None:
    """This run's open or merged pull request for ``branch``, or ``None``.

    Another run's pull request on the same branch name is never reused (decision 0116):
    FT-01 run 7 took run 6's merged pull request as its own merge.
    """
    owner = repo.full_name.split("/")[0]
    for pull in repo.get_pulls(state="all", head=f"{owner}:{branch}", base=base):
        ours = run_line(run_id) in (pull.body or "").splitlines()
        if ours and (pull.state == "open" or pull.merged):
            return pull.number, pull.html_url
    return None


def create_story_pr(
    spec: PrSpec,
    config: FactoryConfig,
    *,
    worktree: Path,
    now: datetime | None = None,
    repo: Repository | None = None,
    push: Pusher | None = None,
    push_base: Pusher | None = None,
) -> tuple[Path, bool]:
    """Open the story's pull request; returns its file and whether this call opened it.

    An existing file is returned as it is. ``repo`` and ``push`` replace
    :func:`~factory.escalation.github_issues.open_repo` and :func:`token_push` (tests).

    Live, on a repository that has no ``base`` branch yet (a new, empty one), the local
    ``base`` branch is pushed first (``push_base``, default ``token_push`` of
    ``refs/heads/<base>``), so the pull request has a branch to target (decision 0096).
    An existing remote ``base`` is never pushed to: merges reach it only through the API.
    """
    path = pr_path(config, spec.run_id, spec.pr_id)
    if path.exists():
        return path, False
    if spec.base != config.app_default_branch:
        raise PrError(
            f"a story's pull request targets {config.app_default_branch}, not {spec.base}"
        )
    data: dict[str, Any] = {
        "format": PR_FORMAT,
        "kind": "pull_request",
        "id": spec.pr_id,
        "title": spec.title,
        "body": spec.body(),
        "base": spec.base,
        "head": spec.branch,
        "head_sha": head_commit(worktree),
        "state": "open",
        "merged": False,
        "created_at": (now or _now()).astimezone(UTC).isoformat(),
        "spec": spec.to_json(),
    }
    if not config.github.dry_run:
        live = repo if repo is not None else open_repo(config)
        try:
            missing_base = not _has_branch(live, spec.base)
        except (GithubException, OSError) as exc:
            raise _unavailable(live, exc) from exc
        if missing_base:
            (push_base or token_push(config, f"refs/heads/{spec.base}"))(worktree, spec.base)
        (push or token_push(config))(worktree, spec.branch)
        try:
            found = _find_pull(live, spec.branch, spec.base, spec.run_id)
            if found is None:
                pull = live.create_pull(
                    base=spec.base, head=spec.branch, title=data["title"], body=data["body"]
                )
                found = (pull.number, pull.html_url)
        except (GithubException, OSError) as exc:
            raise _unavailable(live, exc) from exc
        data["github"] = {"repo": live.full_name, "number": found[0], "url": found[1]}
    _write(path, data)
    return path, True


def _unavailable(repo: Repository, exc: Exception) -> GithubUnavailableError:
    status = exc.status if isinstance(exc, GithubException) else None
    what = f"HTTP {status}" if status is not None else type(exc).__name__
    return GithubUnavailableError(f"GitHub pull request call on {repo.full_name} failed: {what}")


# --- the definition of done ------------------------------------------------------------


def latest_review_round(config: FactoryConfig, run_id: str, story_key: str) -> int | None:
    """The story's highest saved code-review round number, or ``None``."""
    folder = config.code_review_dir(run_id, story_key)
    if not folder.is_dir():
        return None
    numbers = [int(m.group(1)) for p in folder.iterdir() if (m := _ROUND_FILE.fullmatch(p.name))]
    return max(numbers) if numbers else None


@dataclass(frozen=True)
class MergeGate:
    """:func:`check_merge_gate`'s verdict for one ``head``."""

    head: str
    base: str
    problems: tuple[str, ...]
    review_round: int | None
    traceability: Mapping[str, Any] | None = None
    tests: Mapping[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.problems

    def to_json(self) -> dict[str, Any]:
        return {
            "head": self.head,
            "base": self.base,
            "ok": self.ok,
            "problems": list(self.problems),
            "review_round": self.review_round,
            "traceability": None if self.traceability is None else dict(self.traceability),
            "tests": dict(self.tests),
        }


def _review_problems(
    config: FactoryConfig, run_id: str, story_key: str, worktree: Path, head: str
) -> tuple[int | None, list[str]]:
    from factory.agents.code_reviewer import read_round

    number = latest_review_round(config, run_id, story_key)
    review = None if number is None else read_round(config, run_id, story_key, number)
    if review is None:
        return number, ["review: the story has no code review round"]
    if review.status != "clean":
        return number, [f"review: round {number} is {review.status}, not clean"]
    if not _is_ancestor(worktree, review.head, head):
        return number, [
            f"review: round {number} reviewed {review.head[:12]}, not an ancestor of HEAD"
        ]
    allowed = {story_progress_path(story_key)}
    later = [p for p in changed_between(worktree, review.head, head) if p not in allowed]
    if later:
        return number, [f"review: changed after round {number}'s review: {', '.join(later)}"]
    return number, []


def _test_problems(runs: Sequence[Mapping[str, Any]]) -> list[str]:
    if not runs:
        return ["tests: no test run for HEAD"]
    problems: list[str] = []
    for run in runs:
        log = run.get("log", "?")
        for test in run.get("tests", []):
            if test.get("result") != "pass":
                problems.append(f"tests: {test.get('id')} {test.get('result')} ({log})")
        for name, result in sorted(dict(run.get("checks", {})).items()):
            if result != "pass":
                problems.append(f"tests: check {name} {result} ({log})")
        if not run.get("tests") and not run.get("checks"):
            problems.append(f"tests: the run in {log} ran nothing")
    return problems


def check_merge_gate(
    config: FactoryConfig,
    *,
    run_id: str,
    story_key: str,
    plan: Any,
    worktree: Path,
    test_runs: Sequence[Mapping[str, Any]],
    test_paths: Sequence[str] | None = None,
) -> MergeGate:
    """The definition of done for merging ``story_key``'s branch at the worktree's ``HEAD``.

    ``test_runs`` are ``TestRunResult.to_json()`` values run on ``HEAD``. ``plan`` is the
    run's :class:`~factory.jira.JiraPlan`.
    """
    from factory.agents.guard_checks import DEFAULT_TEST_PATHS
    from factory.checks.traceability import check_traceability, results_from_runs

    head = head_commit(worktree)
    base = merge_base(worktree, config.app_default_branch)
    round_no, problems = _review_problems(config, run_id, story_key, worktree, head)
    problems += _test_problems(test_runs)
    results = results_from_runs(test_runs)
    report = check_traceability(
        worktree,
        plan,
        results,
        base=base,
        head=head,
        story_key=story_key,
        test_paths=DEFAULT_TEST_PATHS if test_paths is None else test_paths,
    )
    problems += [f"traceability: {p}" for p in report.problems()]
    return MergeGate(head, base, tuple(problems), round_no, report.to_json(), dict(results))


# --- merge -----------------------------------------------------------------------------


MergeStatus = Literal["merged", "blocked"]


@dataclass(frozen=True)
class MergeResult:
    status: MergeStatus
    path: Path
    merge_commit: str | None
    gate: MergeGate | None
    """``None`` when the pull request was already merged (nothing was checked again)."""
    newly_merged: bool = False

    @property
    def problems(self) -> tuple[str, ...]:
        return () if self.gate is None else self.gate.problems


def _merge_local(config: FactoryConfig, story_key: str, branch: str, head: str) -> str:
    app = config.app_dir()
    default = config.app_default_branch
    on = _git_ok(app, "rev-parse", "--abbrev-ref", "HEAD")
    if on != default:
        raise PrError(f"the app clone is on {on}, not {default}")
    if _git_ok(app, "status", "--porcelain", "--untracked-files=no"):
        raise PrError(f"the app clone {app} has uncommitted changes")
    if _is_ancestor(app, head, default):
        return _git_ok(app, "rev-parse", default)
    message = f"{story_key}: merge {branch}"
    result = _git(app, "merge", "--no-ff", "--quiet", "-m", message, head)
    if result.returncode != 0:
        _git(app, "merge", "--abort")
        raise MergeConflictError(
            f"{branch} does not merge cleanly into {default}: "
            f"{(result.stdout or result.stderr).strip()[:500]}"
        )
    return _git_ok(app, "rev-parse", "HEAD")


def _merge_live(
    config: FactoryConfig,
    data: Mapping[str, Any],
    worktree: Path,
    head: str,
    repo: Repository | None,
    push: Pusher | None,
) -> str:
    live = repo if repo is not None else open_repo(config)
    number = int(data["github"]["number"])
    (push or token_push(config))(worktree, str(data["head"]))
    try:
        pull = live.get_pull(number)
        if not pull.merged:
            status = pull.merge(
                merge_method="merge", sha=head, commit_title=f"{data['id']}: merge {data['head']}"
            )
            if not status.merged:
                raise MergeConflictError(
                    f"GitHub did not merge pull request #{number}: {status.message}"
                )
            sha = status.sha
        else:
            sha = pull.merge_commit_sha
    except (GithubException, OSError) as exc:
        if isinstance(exc, GithubException) and exc.status in (405, 409):
            raise MergeConflictError(f"GitHub refused to merge pull request #{number}") from exc
        raise _unavailable(live, exc) from exc
    app = config.app_dir()
    default = config.app_default_branch
    _git_ok(app, "fetch", "--quiet", "origin", default)
    _git_ok(app, "merge", "--ff-only", "--quiet", f"origin/{default}")
    return str(sha)


def merge_pr(
    story_key: str,
    config: FactoryConfig,
    *,
    run_id: str,
    plan: Any,
    worktree: Path,
    test_runs: Sequence[Mapping[str, Any]],
    now: datetime | None = None,
    repo: Repository | None = None,
    push: Pusher | None = None,
    test_paths: Sequence[str] | None = None,
    rebuild_round: int | None = None,
) -> MergeResult:
    """Merge the story's pull request if :func:`check_merge_gate` passes.

    A merged pull request returns ``merged`` and checks nothing again. A failed gate
    returns ``blocked`` and merges nothing; the gate is saved in the file either way.
    ``rebuild_round`` picks the round's pull request (``<story>-r<n>``).
    """
    ident = pr_id(story_key, rebuild_round)
    path = pr_path(config, run_id, ident)
    data = read_pr(config, run_id, ident)
    if data is None:
        raise PrError(f"{ident} has no pull request; create_story_pr first")
    if data.get("merged") is True:
        return MergeResult("merged", path, data.get("merge_commit"), None)
    gate = check_merge_gate(
        config,
        run_id=run_id,
        story_key=story_key,
        plan=plan,
        worktree=worktree,
        test_runs=test_runs,
        test_paths=test_paths,
    )
    data["gate"] = gate.to_json()
    if not gate.ok:
        _write(path, data)
        return MergeResult("blocked", path, None, gate)
    if config.github.dry_run:
        sha = _merge_local(config, story_key, str(data["head"]), gate.head)
    else:
        sha = _merge_live(config, data, worktree, gate.head, repo, push)
    data.update(
        {
            "head_sha": gate.head,
            "state": "closed",
            "merged": True,
            "merged_at": (now or _now()).astimezone(UTC).isoformat(),
            "merge_commit": sha,
        }
    )
    _write(path, data)
    return MergeResult("merged", path, sha, gate, newly_merged=True)


# --- cleanup ---------------------------------------------------------------------------


def cleanup_worktree(run_id: str, story_id: str, config: FactoryConfig) -> bool:
    """Remove the story's worktree after its merge (§7.13); keeps the branch.

    Returns ``False`` when there is no worktree (already removed). Refuses with
    :class:`PrError` when the worktree has uncommitted changes to tracked files, or its
    ``HEAD`` is not merged into ``app_default_branch`` in the app clone.
    """
    from factory.graph.worktree import _rmtree, _worktrees

    app = config.app_dir()
    path = config.worktrees_dir(run_id) / story_id
    if not (app / ".git").exists():
        return False
    _git_ok(app, "worktree", "prune")
    registered = _worktrees(app)
    if path.resolve() not in registered:
        if path.exists():
            raise PrError(f"{path} exists but is not a worktree of {app}")
        return False
    if _git_ok(path, "status", "--porcelain", "--untracked-files=no"):
        raise PrError(f"worktree {path} has uncommitted changes; not removed")
    head = head_commit(path)
    if not _is_ancestor(app, head, config.app_default_branch):
        raise PrError(f"worktree {path} HEAD {head[:12]} is not merged; not removed")
    result = _git(app, "worktree", "remove", "--force", str(path))
    if result.returncode != 0 and path.exists():
        _rmtree(path)
    _git_ok(app, "worktree", "prune")
    return True


__all__ = [
    "CONFLICT_STOP",
    "GATE_STOP",
    "PRS_DIR",
    "PR_FORMAT",
    "MergeConflictError",
    "MergeGate",
    "MergeResult",
    "PrError",
    "PrSpec",
    "PrTask",
    "Pusher",
    "check_merge_gate",
    "cleanup_worktree",
    "create_story_pr",
    "latest_pr",
    "latest_review_round",
    "merge_pr",
    "pr_id",
    "pr_link",
    "pr_path",
    "read_pr",
    "token_push",
]
