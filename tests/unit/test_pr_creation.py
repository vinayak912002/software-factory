"""Stage 6's pull request, merge, and worktree cleanup (E3-S7-T2, decision 0075).

The story is built as the code reviewer's tests build it (the real stage-3 import, a test
commit, one commit per task, every task done), then reviewed ``clean`` by the real review
node with a scripted :class:`FakeAgentRunner`. The test runs the merge gate reads are
scripted ``TestRunResult.to_json()`` values. Live mode runs the real PyGithub client
against ``fake_github``; pushes go to the local origin.
"""

# ruff: noqa: F811  (test parameters name the fixtures imported from the writer's tests)

from __future__ import annotations

import json
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fake_github import REPO, TOKEN, FakeGithubState, fake_github
from github import Auth, Github
from github.Repository import Repository
from pydantic import SecretStr
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker
from test_review_code_node import (
    AUDIT_FILE,
    CONVERT_FILE,
    MINOR,
    Stage6,
    built,
    commit,
    escalation_rows,
    review,
    story_row,
)
from test_write_tests_node import (  # noqa: F401  (pytest fixtures used by name)
    AUDIT,
    CONVERT,
    STORY,
    TESTS,
    _git,
    config,
    engine,
    index,
    pack,
    run_id,
    session_factory,
    worktree_of,
)

from factory.config import FactoryConfig, GithubConfig
from factory.db.models import EscalationStatus, Role, StopCode, StoryStatus
from factory.graph.nodes import (
    MERGE_ESCALATED_EVENT,
    make_merge_node,
    make_verify_merge_node,
    merge_escalation_id,
)
from factory.graph.state import RunState, validate_run_state
from factory.graph.worktree import head_commit
from factory.jira.importer import read_run_plan
from factory.jira.tracker import STORY_MERGED_EVENT, STORY_PR_OPENED_EVENT
from factory.records.render import story_progress_path
from factory.release.pr import (
    PR_FORMAT,
    MergeConflictError,
    PrError,
    PrSpec,
    check_merge_gate,
    cleanup_worktree,
    create_story_pr,
    merge_pr,
    pr_path,
    read_pr,
    run_line,
)
from factory.spec import SpecIndex

BRANCH_PREFIX = f"story/{STORY}-"


def passing_runs(acs: dict[str, str] = TESTS) -> list[dict[str, Any]]:
    """One test run with every AC's tag passing and the checks green."""
    return [
        {
            "log": "runs/x/logs/merge.log",
            "passed": True,
            "tests": [{"id": f"@{ac}", "result": "pass"} for ac in acs],
            "checks": {"lint": "pass"},
            "failures": [],
        }
    ]


def reviewed(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> RunState:
    """Built, then reviewed ``clean`` by the real review node."""
    state = built(config, session_factory, index, run_id)
    stage6 = Stage6({(STORY, Role.CODE_REVIEWER, 1): review(MINOR)})
    final = stage6.run(config, session_factory, index, state)
    assert final["stories"][STORY]["review_status"] == "clean"
    return final


def spec_for(config: FactoryConfig, run_id: str, worktree: Path) -> PrSpec:
    run_plan = read_run_plan(config, run_id)
    assert run_plan is not None
    branch = _git(worktree, "rev-parse", "--abbrev-ref", "HEAD")
    return PrSpec.from_plan(
        run_plan.plan, STORY, run_id=run_id, branch=branch, base=config.app_default_branch
    )


def plan_of(config: FactoryConfig, run_id: str) -> Any:
    run_plan = read_run_plan(config, run_id)
    assert run_plan is not None
    return run_plan.plan


def app_main(config: FactoryConfig) -> str:
    return _git(config.app_dir(), "rev-parse", config.app_default_branch)


class Merger:
    """The merge node's seams: scripted test runs and recorded events and escalations."""

    def __init__(self, runs: list[dict[str, Any]] | None = None) -> None:
        self.runs = passing_runs() if runs is None else runs
        self.events: list[tuple[str, str, dict[str, Any]]] = []
        self.escalations: list[Any] = []
        self.test_calls: list[str] = []
        self.update: Any = None

    def test_runs(self, run_id: str, story_key: str, worktree: Path) -> list[dict[str, Any]]:
        self.test_calls.append(head_commit(worktree))
        return self.runs

    def on_event(self, story_key: str) -> Any:
        def sink(kind: str, message: str, data: dict[str, Any]) -> None:
            self.events.append((story_key, kind, data))

        return sink

    def run(
        self,
        config: FactoryConfig,
        session_factory: sessionmaker[Session],
        state: RunState,
        **extra: Any,
    ) -> RunState:
        node = make_merge_node(
            config,
            session_factory,
            test_runs=self.test_runs,
            on_event=self.on_event,
            on_escalation=self.escalations.append,
            **extra,
        )
        update = node(state)
        assert update["stage"] == "verify_merge"
        self.update = update
        return validate_run_state(
            {
                **state,
                **update,
                "stories": {**state["stories"], **update.get("stories", {})},
                "escalations": {**state["escalations"], **update.get("escalations", {})},
            }
        )

    def kinds(self) -> list[str]:
        return [k for _s, k, _d in self.events]


# --- create_story_pr ---------------------------------------------------------------------


def test_dry_run_pr_is_written_under_the_runs_github_prs_folder(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> None:
    reviewed(config, session_factory, index, run_id)
    worktree = worktree_of(config, run_id)
    spec = spec_for(config, run_id, worktree)
    path, opened = create_story_pr(spec, config, worktree=worktree)

    assert opened
    assert path == config.workspace_root / "runs" / run_id / "github" / "prs" / f"{STORY}.json"
    assert path == pr_path(config, run_id, STORY)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert b"\r\n" not in path.read_bytes()
    assert data["format"] == PR_FORMAT
    assert data["base"] == "main" == config.app_default_branch
    assert data["head"].startswith(BRANCH_PREFIX)
    assert data["head_sha"] == head_commit(worktree)
    assert data["state"] == "open" and data["merged"] is False
    assert "github" not in data
    assert data["title"].startswith(f"{STORY} ")
    body = data["body"]
    assert f"Story: {STORY}" in body
    assert "Acceptance criteria: " in body
    for ac in spec.ac_ids:
        assert ac in body
    for task in plan_of(config, run_id).tasks_of(STORY):
        assert f"- {task.key}: {task.summary}" in body
    assert story_progress_path(STORY) in body


def test_creating_again_reuses_the_file(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> None:
    reviewed(config, session_factory, index, run_id)
    worktree = worktree_of(config, run_id)
    spec = spec_for(config, run_id, worktree)
    path, _ = create_story_pr(spec, config, worktree=worktree)
    before = path.read_bytes()
    commit(worktree, {"notes.txt": "x\n"}, f"{STORY}: later")
    again, opened = create_story_pr(spec, config, worktree=worktree)
    assert again == path and not opened
    assert path.read_bytes() == before


def test_pr_must_target_the_default_branch(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> None:
    reviewed(config, session_factory, index, run_id)
    worktree = worktree_of(config, run_id)
    spec = spec_for(config, run_id, worktree)
    other = PrSpec(**{**spec.__dict__, "base": "develop"})
    with pytest.raises(PrError, match="targets main"):
        create_story_pr(other, config, worktree=worktree)
    with pytest.raises(PrError, match="Jira key"):
        PrSpec(**{**spec.__dict__, "story_key": "../x"})


# --- the merge gate ----------------------------------------------------------------------


def _gate(config: FactoryConfig, run_id: str, runs: list[dict[str, Any]]) -> Any:
    return check_merge_gate(
        config,
        run_id=run_id,
        story_key=STORY,
        plan=plan_of(config, run_id),
        worktree=worktree_of(config, run_id),
        test_runs=runs,
    )


def test_gate_passes_on_a_clean_review_passing_tests_and_traceability(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> None:
    reviewed(config, session_factory, index, run_id)
    gate = _gate(config, run_id, passing_runs())
    assert gate.ok, gate.problems
    assert gate.review_round == 1
    assert gate.traceability is not None and gate.traceability["ok"] is True


def test_gate_blocks_without_a_review(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> None:
    built(config, session_factory, index, run_id)
    gate = _gate(config, run_id, passing_runs())
    assert gate.problems == ("review: the story has no code review round",)


def test_gate_blocks_a_review_asking_for_changes(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> None:
    state = built(config, session_factory, index, run_id)
    important = {**MINOR, "severity": "important"}
    Stage6({(STORY, Role.CODE_REVIEWER, 1): review(important)}).run(
        config, session_factory, index, state
    )
    gate = _gate(config, run_id, passing_runs())
    assert gate.problems == ("review: round 1 is changes_requested, not clean",)


def test_gate_blocks_code_changed_after_the_review(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> None:
    reviewed(config, session_factory, index, run_id)
    worktree = worktree_of(config, run_id)
    commit(worktree, {CONVERT_FILE: "def convert(v):\n    return v\n"}, f"{CONVERT} 10003: more")
    gate = _gate(config, run_id, passing_runs())
    assert gate.problems == (f"review: changed after round 1's review: {CONVERT_FILE}",)

    # The progress file is the one file allowed after the review.
    reviewed_head = json.loads(
        (config.code_review_dir(run_id, STORY) / "round-1.json").read_text(encoding="utf-8")
    )["head"]
    _git(worktree, "reset", "-q", "--hard", reviewed_head)
    commit(worktree, {story_progress_path(STORY): "# p\n"}, f"{STORY}: handoff records")
    assert _gate(config, run_id, passing_runs()).ok


def test_gate_blocks_failing_or_missing_test_runs(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> None:
    reviewed(config, session_factory, index, run_id)
    assert _gate(config, run_id, []).problems[0] == "tests: no test run for HEAD"

    runs = passing_runs()
    runs[0]["tests"][0]["result"] = "fail"
    runs[0]["checks"]["typecheck"] = "fail"
    problems = _gate(config, run_id, runs).problems
    assert "tests: @AC-001 fail (runs/x/logs/merge.log)" in problems
    assert "tests: check typecheck fail (runs/x/logs/merge.log)" in problems
    assert any(p.startswith("traceability: ") and "AC-001" in p for p in problems)


def test_gate_blocks_an_unlinked_commit(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> None:
    state = built(config, session_factory, index, run_id)
    commit(worktree_of(config, run_id), {AUDIT_FILE: "LOG = [1]\n"}, "tidy the audit log")
    Stage6({(STORY, Role.CODE_REVIEWER, 1): review()}).run(config, session_factory, index, state)
    problems = _gate(config, run_id, passing_runs()).problems
    assert any(p.startswith("traceability: ") and "tidy the audit log" in p for p in problems), (
        problems
    )


# --- merge_pr ----------------------------------------------------------------------------


def _merge(config: FactoryConfig, run_id: str, runs: list[dict[str, Any]] | None = None) -> Any:
    return merge_pr(
        STORY,
        config,
        run_id=run_id,
        plan=plan_of(config, run_id),
        worktree=worktree_of(config, run_id),
        test_runs=passing_runs() if runs is None else runs,
    )


def test_merge_needs_the_pr_file(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> None:
    reviewed(config, session_factory, index, run_id)
    with pytest.raises(PrError, match="create_story_pr first"):
        _merge(config, run_id)


def test_merge_is_blocked_without_the_definition_of_done(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> None:
    reviewed(config, session_factory, index, run_id)
    worktree = worktree_of(config, run_id)
    create_story_pr(spec_for(config, run_id, worktree), config, worktree=worktree)
    main_before = app_main(config)

    result = _merge(config, run_id, runs=[])
    assert result.status == "blocked"
    assert result.merge_commit is None
    assert "tests: no test run for HEAD" in result.problems
    assert app_main(config) == main_before
    data = read_pr(config, run_id, STORY)
    assert data is not None and data["merged"] is False and data["state"] == "open"
    assert data["gate"]["ok"] is False


def test_merge_merges_the_story_into_main_once(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> None:
    reviewed(config, session_factory, index, run_id)
    worktree = worktree_of(config, run_id)
    create_story_pr(spec_for(config, run_id, worktree), config, worktree=worktree)
    head = head_commit(worktree)

    result = _merge(config, run_id)
    assert result.status == "merged" and result.newly_merged
    main = app_main(config)
    assert result.merge_commit == main
    app = config.app_dir()
    assert _git(app, "merge-base", "--is-ancestor", head, "main") == ""
    assert _git(app, "log", "-1", "--format=%s", "main").startswith(
        f"{STORY}: merge {BRANCH_PREFIX}"
    )
    assert _git(app, "rev-list", "--parents", "-n", "1", "main").count(" ") == 2  # --no-ff
    data = read_pr(config, run_id, STORY)
    assert data is not None
    assert data["merged"] is True and data["state"] == "closed"
    assert data["merge_commit"] == main and data["head_sha"] == head
    assert data["gate"]["ok"] is True

    # Idempotent: merging again checks nothing and merges nothing.
    again = _merge(config, run_id, runs=[])
    assert again.status == "merged" and not again.newly_merged and again.gate is None
    assert again.merge_commit == main
    assert app_main(config) == main


def test_a_conflicting_branch_is_not_merged(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> None:
    reviewed(config, session_factory, index, run_id)
    worktree = worktree_of(config, run_id)
    create_story_pr(spec_for(config, run_id, worktree), config, worktree=worktree)
    app = config.app_dir()
    commit(app, {CONVERT_FILE: "CONFLICT = True\n"}, "SMOKE-9: other story")
    main_before = app_main(config)

    with pytest.raises(MergeConflictError) as caught:
        _merge(config, run_id)
    assert caught.value.stop_code == StopCode.CONFLICT
    assert app_main(config) == main_before
    assert _git(app, "status", "--porcelain") == ""


# --- cleanup_worktree --------------------------------------------------------------------


def test_cleanup_refuses_an_unmerged_worktree_then_removes_it_once(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> None:
    reviewed(config, session_factory, index, run_id)
    worktree = worktree_of(config, run_id)
    create_story_pr(spec_for(config, run_id, worktree), config, worktree=worktree)
    with pytest.raises(PrError, match="not merged"):
        cleanup_worktree(run_id, STORY, config)
    assert worktree.is_dir()

    _merge(config, run_id)
    (worktree / "scratch.log").write_text("untracked\n", encoding="utf-8")
    branch = _git(worktree, "rev-parse", "--abbrev-ref", "HEAD")
    assert cleanup_worktree(run_id, STORY, config) is True
    assert not worktree.exists()
    assert str(worktree.resolve()) not in _git(config.app_dir(), "worktree", "list")
    assert _git(config.app_dir(), "branch", "--list", branch).strip().endswith(branch)

    assert cleanup_worktree(run_id, STORY, config) is False


def test_cleanup_refuses_uncommitted_changes(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> None:
    reviewed(config, session_factory, index, run_id)
    worktree = worktree_of(config, run_id)
    create_story_pr(spec_for(config, run_id, worktree), config, worktree=worktree)
    _merge(config, run_id)
    (worktree / CONVERT_FILE).write_text("changed\n", encoding="utf-8")
    with pytest.raises(PrError, match="uncommitted"):
        cleanup_worktree(run_id, STORY, config)
    assert worktree.is_dir()


# --- the merge node ----------------------------------------------------------------------


def test_node_renders_records_opens_the_pr_merges_and_cleans_up(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
) -> None:
    state = reviewed(config, session_factory, index, run_id)
    worktree = worktree_of(config, run_id)
    merger = Merger()
    final = merger.run(config, session_factory, state)

    story = final["stories"][STORY]
    assert story["status"] == "done"
    assert story["pr_url"] == f"runs/{run_id}/github/prs/{STORY}.json"
    assert story_row(engine).status == StoryStatus.DONE
    assert merger.kinds() == [STORY_PR_OPENED_EVENT, STORY_MERGED_EVENT]
    assert merger.events[0][2]["pull_request"] == story["pr_url"]
    assert not worktree.exists()

    # The progress file is on main, committed alone by the orchestrator, with the
    # code reviewer's record in it.
    app = config.app_dir()
    progress = _git(app, "show", f"main:{story_progress_path(STORY)}")
    assert progress.startswith(f"# {STORY}: ")
    assert "### code_reviewer attempt 1: done" in progress
    subject_files = _git(
        app, "log", "-1", "--format=%s", "--name-only", "main^2", "--", story_progress_path(STORY)
    )
    assert [line for line in subject_files.splitlines() if line] == [
        f"{STORY}: handoff records",
        story_progress_path(STORY),
    ]
    data = read_pr(config, run_id, STORY)
    assert data is not None and data["merged"] is True
    assert merger.test_calls == [data["head_sha"]]
    assert merger.escalations == [] and escalation_rows(engine) == []

    # Repeat-safe: the done story is not touched again.
    rerun = Merger()
    assert rerun.run(config, session_factory, final)["stories"][STORY] == story
    assert rerun.events == [] and rerun.test_calls == []


def test_a_rerun_after_the_merge_finishes_the_story_without_merging_again(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> None:
    state = reviewed(config, session_factory, index, run_id)
    worktree = worktree_of(config, run_id)
    create_story_pr(spec_for(config, run_id, worktree), config, worktree=worktree)
    _merge(config, run_id)  # the crash: merged, but the node never returned
    main = app_main(config)

    merger = Merger()
    final = merger.run(config, session_factory, state)
    assert final["stories"][STORY]["status"] == "done"
    assert merger.kinds() == [STORY_MERGED_EVENT]
    assert merger.test_calls == []
    assert app_main(config) == main
    assert not worktree.exists()


def test_a_failed_gate_escalates_the_story_once_per_head(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
) -> None:
    state = reviewed(config, session_factory, index, run_id)
    worktree = worktree_of(config, run_id)
    runs = passing_runs()
    runs[0]["tests"][0]["result"] = "fail"
    merger = Merger(runs)
    final = merger.run(config, session_factory, state)

    story = final["stories"][STORY]
    assert story["status"] == "escalated"
    head = head_commit(worktree)
    expected = merge_escalation_id(run_id, STORY, head)
    assert list(final["escalations"]) == [expected]
    assert final["escalations"][expected]["stop_code"] == "STUCK-POLICY"
    [request] = merger.escalations
    assert request.code == StopCode.POLICY and request.step == "merge"
    assert request.reason.startswith("definition of done not met: tests: @AC-001 fail")
    assert "tests: @AC-001 fail (runs/x/logs/merge.log)" in request.details["problems"]
    [row] = escalation_rows(engine)
    assert str(row.id) == expected and row.status == EscalationStatus.OPEN
    assert row.task_id is None and row.stop_code == StopCode.POLICY
    assert story_row(engine).status == StoryStatus.ESCALATED
    assert merger.kinds() == [STORY_PR_OPENED_EVENT, MERGE_ESCALATED_EVENT]
    assert worktree.is_dir()
    data = read_pr(config, run_id, STORY)
    assert data is not None and data["merged"] is False

    # The same head again (the state not yet saved): the same row, no new event.
    again = Merger(runs)
    again.run(config, session_factory, state)
    assert again.kinds() == [STORY_PR_OPENED_EVENT]
    assert len(escalation_rows(engine)) == 1
    assert [r.escalation_id for r in again.escalations] == [expected]


def test_a_conflict_escalates_with_stuck_conflict(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
) -> None:
    state = reviewed(config, session_factory, index, run_id)
    commit(config.app_dir(), {CONVERT_FILE: "CONFLICT = True\n"}, "SMOKE-9: other story")
    merger = Merger()
    final = merger.run(config, session_factory, state)
    assert final["stories"][STORY]["status"] == "escalated"
    [request] = merger.escalations
    assert request.code == StopCode.CONFLICT
    assert "does not merge cleanly" in request.reason
    assert [r.stop_code for r in escalation_rows(engine)] == [StopCode.CONFLICT]


def test_stories_not_reviewed_clean_are_skipped(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> None:
    state = built(config, session_factory, index, run_id)
    merger = Merger()
    final = merger.run(config, session_factory, state)
    assert merger.update.get("stories") == {}
    assert final["stories"] == state["stories"]
    assert merger.events == [] and merger.test_calls == []
    assert read_pr(config, run_id, STORY) is None


def test_verify_merge_node_reviews_then_merges(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> None:
    state = built(config, session_factory, index, run_id)
    stage6 = Stage6({(STORY, Role.CODE_REVIEWER, 1): review(MINOR)})
    merger = Merger()
    node = make_verify_merge_node(
        config,
        session_factory,
        stage6.runner_for,
        index=index,
        on_event=merger.on_event,
        test_runs=merger.test_runs,
    )
    final = validate_run_state({**state, **node(state)})
    story = final["stories"][STORY]
    assert story["review_status"] == "clean" and story["status"] == "done"
    assert STORY_MERGED_EVENT in merger.kinds()


# --- live mode ---------------------------------------------------------------------------


@pytest.fixture
def github() -> Iterator[FakeGithubState]:
    with fake_github() as state:
        yield state


def live(config: FactoryConfig) -> FactoryConfig:
    env = config.env.model_copy(update={"github_token": SecretStr(TOKEN)})
    return config.model_copy(update={"github": GithubConfig(dry_run=False), "env": env})


def fake_repo(github: FakeGithubState) -> Repository:
    client = Github(
        auth=Auth.Token(TOKEN),
        base_url=github.base_url,
        retry=0,
        seconds_between_requests=0,
        seconds_between_writes=0,
    )
    return client.get_repo(REPO)


class Pushes:
    """The push seam: pushes the worktree's HEAD to the (local) origin, and records it."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def __call__(self, worktree: Path, branch: str) -> None:
        self.calls.append((head_commit(worktree), branch))
        subprocess.run(
            ["git", "push", "-q", "origin", f"HEAD:refs/heads/{branch}"],
            cwd=worktree,
            check=True,
            capture_output=True,
        )


def test_live_pr_is_pushed_opened_and_recorded(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    github: FakeGithubState,
) -> None:
    reviewed(config, session_factory, index, run_id)
    cfg = live(config)
    worktree = worktree_of(cfg, run_id)
    spec = spec_for(cfg, run_id, worktree)
    pushes = Pushes()
    path, opened = create_story_pr(
        spec, cfg, worktree=worktree, repo=fake_repo(github), push=pushes
    )
    assert opened
    [post] = github.calls("POST", f"/repos/{REPO}/pulls")
    assert post.body["base"] == "main" and post.body["head"] == spec.branch
    assert post.body["title"] == spec.title and post.body["body"] == spec.body()
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["github"] == {
        "repo": REPO,
        "number": 1,
        "url": f"https://github.com/{REPO}/pull/1",
    }
    assert pushes.calls == [(head_commit(worktree), spec.branch)]
    source = Path(cfg.app_repo)
    assert _git(source, "rev-parse", spec.branch) == head_commit(worktree)

    # The file is the record: creating again calls nothing.
    repo = fake_repo(github)
    before = len(github.requests)
    assert create_story_pr(spec, cfg, worktree=worktree, repo=repo, push=pushes)[1] is False
    assert len(github.requests) == before and len(pushes.calls) == 1


def test_live_pr_reuses_an_open_pull_request_for_the_branch(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    github: FakeGithubState,
) -> None:
    reviewed(config, session_factory, index, run_id)
    cfg = live(config)
    worktree = worktree_of(cfg, run_id)
    spec = spec_for(cfg, run_id, worktree)
    github.add_pull(spec.title, head=spec.branch, base="main", body=spec.body())
    path, _ = create_story_pr(spec, cfg, worktree=worktree, repo=fake_repo(github), push=Pushes())
    assert github.calls("POST", f"/repos/{REPO}/pulls") == []
    assert json.loads(path.read_text(encoding="utf-8"))["github"]["number"] == 1


def test_live_pr_never_reuses_another_runs_pull_request(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    github: FakeGithubState,
) -> None:
    """Decision 0116: run 7 took run 6's merged pull request on the same branch name."""
    reviewed(config, session_factory, index, run_id)
    cfg = live(config)
    worktree = worktree_of(cfg, run_id)
    spec = spec_for(cfg, run_id, worktree)
    assert run_line(run_id) in spec.body().splitlines()
    other = spec.body().replace(run_line(run_id), run_line("an-earlier-run"))
    old = github.add_pull(spec.title, head=spec.branch, base="main", body=other, state="closed")
    old["merged"] = True
    path, _ = create_story_pr(spec, cfg, worktree=worktree, repo=fake_repo(github), push=Pushes())
    assert len(github.calls("POST", f"/repos/{REPO}/pulls")) == 1
    assert json.loads(path.read_text(encoding="utf-8"))["github"]["number"] != old["number"]


def test_live_merge_merges_on_github_and_fast_forwards_the_clone(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    github: FakeGithubState,
) -> None:
    reviewed(config, session_factory, index, run_id)
    cfg = live(config)
    worktree = worktree_of(cfg, run_id)
    spec = spec_for(cfg, run_id, worktree)
    source = Path(cfg.app_repo)

    def merge_on_origin(pull: dict[str, Any]) -> str:
        _git(source, "merge", "--no-ff", "-q", "-m", "merged on GitHub", pull["head"]["ref"])
        return _git(source, "rev-parse", "main")

    github.on_merge = merge_on_origin
    pushes = Pushes()
    create_story_pr(spec, cfg, worktree=worktree, repo=fake_repo(github), push=pushes)
    result = merge_pr(
        STORY,
        cfg,
        run_id=run_id,
        plan=plan_of(cfg, run_id),
        worktree=worktree,
        test_runs=passing_runs(),
        repo=fake_repo(github),
        push=pushes,
    )
    assert result.status == "merged"
    [put] = github.calls("PUT", f"/repos/{REPO}/pulls/1/merge")
    assert put.body["sha"] == head_commit(worktree) and put.body["merge_method"] == "merge"
    assert result.merge_commit == _git(source, "rev-parse", "main") == app_main(cfg)

    # Already merged on GitHub: a lost local record merges nothing again.
    data = read_pr(cfg, run_id, STORY)
    assert data is not None
    data["merged"] = False
    pr_path(cfg, run_id, STORY).write_text(json.dumps(data), encoding="utf-8")
    again = merge_pr(
        STORY,
        cfg,
        run_id=run_id,
        plan=plan_of(cfg, run_id),
        worktree=worktree,
        test_runs=passing_runs(),
        repo=fake_repo(github),
        push=pushes,
    )
    assert again.status == "merged"
    assert len(github.calls("PUT", f"/repos/{REPO}/pulls/1/merge")) == 1


def test_live_pr_on_an_empty_repo_pushes_the_base_branch_first(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    github: FakeGithubState,
) -> None:
    """Decision 0096: a new repository has no main yet; the local one is pushed once."""
    reviewed(config, session_factory, index, run_id)
    cfg = live(config)
    worktree = worktree_of(cfg, run_id)
    spec = spec_for(cfg, run_id, worktree)
    github.branches.clear()
    order: list[str] = []
    bases: list[str] = []

    def push_base(tree: Path, branch: str) -> None:
        order.append("base")
        bases.append(branch)

    class Story(Pushes):
        def __call__(self, tree: Path, branch: str) -> None:
            order.append("story")
            super().__call__(tree, branch)

    create_story_pr(
        spec, cfg, worktree=worktree, repo=fake_repo(github), push=Story(), push_base=push_base
    )
    assert order == ["base", "story"] and bases == ["main"]


def test_live_pr_never_pushes_an_existing_base(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    github: FakeGithubState,
) -> None:
    reviewed(config, session_factory, index, run_id)
    cfg = live(config)
    worktree = worktree_of(cfg, run_id)
    spec = spec_for(cfg, run_id, worktree)

    def push_base(tree: Path, branch: str) -> None:
        raise AssertionError("main exists on GitHub; it must not be pushed")

    create_story_pr(
        spec, cfg, worktree=worktree, repo=fake_repo(github), push=Pushes(), push_base=push_base
    )
    assert github.calls("GET", f"/repos/{REPO}/branches/main")


def test_token_push_pushes_the_given_source(
    config: FactoryConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import factory.release.pr as pr_module

    calls: list[list[str]] = []

    def fake_git(tree: Path, *args: str, env: dict[str, str] | None = None) -> Any:
        calls.append(list(args))
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(pr_module, "_git", fake_git)
    cfg = live(config)
    pr_module.token_push(cfg, "refs/heads/main")(tmp_path, "main")
    pr_module.token_push(cfg)(tmp_path, "story/x")
    assert calls == [
        ["push", "--quiet", "origin", "refs/heads/main:refs/heads/main"],
        ["push", "--quiet", "origin", "HEAD:refs/heads/story/x"],
    ]
