"""Stage 6's questions and owner answers (decision 0142).

The fix and code-review sessions' questions stop their round under the question's own ID,
as at stage 4 (decision 0135), and ``answer_code_review`` records the owner's answer: a
``dismiss:`` answer writes the next review round itself; any other answer reaches the next
review and fix sessions as ``owner_answers``.
"""

# ruff: noqa: F811  (test parameters name the fixtures imported from the writer's tests)

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker
from test_fix_rounds import Stage6, _changes_requested, convert_v, fixed, report, step
from test_review_code_node import IMPORTANT, MINOR, built, escalation_rows, review, story_row
from test_write_tests_node import (  # noqa: F401  (pytest fixtures used by name)
    STORY,
    _git,
    config,
    engine,
    index,
    pack,
    run_id,
    session_factory,
    worktree_of,
)

from factory.agents.code_reviewer import (
    CodeAnswerError,
    answer_code_review,
    code_answer_path,
    code_escalation_ids,
    dismissed_findings,
    read_round,
)
from factory.agents.code_reviewer import bundle_path as review_bundle_path
from factory.agents.fake_runner import FakeAgentRunner, FakeSession
from factory.agents.fixer import bundle_path as fix_bundle_path
from factory.agents.fixer import fix_escalation_id, read_fix
from factory.agents.runner import SessionResult
from factory.agents.test_reviewer import story_questions_dir
from factory.config import FactoryConfig
from factory.db.models import EscalationStatus, Role, StopCode, StoryStatus
from factory.escalation.questions import Question, write_question_file
from factory.escalation.resume import decision_doc_path
from factory.graph.state import RunState
from factory.graph.worktree import head_commit
from factory.release.pr import _review_problems
from factory.spec import SpecIndex

ASKED = Question(
    StopCode.CONFLICT,
    ("BR-03", "AC-003"),
    "R1-F1 looks wrong: the value is already checked. Drop it?",
    ("drop it", "add a second check"),
)


class AskingRunner(FakeAgentRunner):
    """A fake runner whose ``(role, attempt)`` session also raises ``question``."""

    def __init__(
        self,
        scripts: Mapping[tuple[str, Role, int], SessionResult | FakeSession],
        workdir: Path,
        folder: Path,
        when: tuple[Role, int],
        raised: list[uuid.UUID],
    ) -> None:
        super().__init__(scripts, workdir=workdir)
        self.folder, self.when, self.raised = folder, when, raised

    def run_session(self, role: Role, *args: Any, **kwargs: Any) -> SessionResult:
        result = super().run_session(role, *args, **kwargs)
        if (Role(role), self.calls[-1].attempt) == self.when:
            self.raised.append(write_question_file(self.folder, ASKED).escalation_id)
        return result


class AskingStage6(Stage6):
    def __init__(
        self,
        scripts: Mapping[tuple[str, Role, int], SessionResult | FakeSession],
        folder: Path,
        when: tuple[Role, int],
    ) -> None:
        super().__init__(scripts)
        self.folder, self.when = folder, when
        self.raised: list[uuid.UUID] = []

    def runner_for(self, story_key: str, worktree: Path) -> FakeAgentRunner:
        if story_key not in self.runners:
            self.runners[story_key] = AskingRunner(
                self.scripts, worktree, self.folder, self.when, self.raised
            )
        return self.runners[story_key]


def answer(
    config: FactoryConfig,
    sf: sessionmaker[Session],
    run_id: str,
    escalation_id: str,
    text: str,
) -> Path:
    return answer_code_review(
        config,
        sf,
        run_id,
        STORY,
        escalation_id,
        text,
        author="owner",
        worktree=worktree_of(config, run_id),
    )


def _fix_escalated(
    config: FactoryConfig, sf: sessionmaker[Session], index: SpecIndex, run_id: str
) -> tuple[RunState, Stage6]:
    """Review round 1 asks for R1-F1 and R1-F2; three fix sessions change nothing."""
    state = _changes_requested(config, sf, index, run_id)
    both = report(("R1-F1", ["AC-003"]), ("R1-F2", ["AC-003"]))
    stage6 = Stage6({(STORY, Role.FIX, n): fixed(both) for n in (1, 2, 3)})
    final = step(stage6.fix(config, sf, index), state)
    assert final["stories"][STORY]["status"] == "escalated"
    return final, stage6


# --- questions ---------------------------------------------------------------------------


def test_a_fix_sessions_question_escalates_under_its_own_id(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
) -> None:
    state = _changes_requested(config, session_factory, index, run_id)
    folder = story_questions_dir(config, run_id, STORY)
    both = report(("R1-F1", ["AC-003"]), ("R1-F2", ["AC-003"]))
    stage6 = AskingStage6({(STORY, Role.FIX, 1): fixed(both, convert_v(1))}, folder, (Role.FIX, 1))
    head = head_commit(worktree_of(config, run_id))
    final = step(stage6.fix(config, session_factory, index), state)

    assert stage6.calls() == [(Role.FIX, 1)]  # a question is not retried
    [asked] = stage6.raised
    fix = read_fix(config, run_id, STORY, 1)
    assert fix is not None and fix.status == "escalated" and fix.commit is None
    assert fix.stop is not None and fix.stop["question_id"] == str(asked)
    assert head_commit(worktree_of(config, run_id)) == head  # nothing committed
    [request] = stage6.escalations
    assert request.escalation_id == request.question_id == str(asked)
    assert request.code == StopCode.CONFLICT
    assert request.reason.startswith("fix session 1 raised a question: R1-F1 looks wrong")
    [row] = escalation_rows(engine)
    assert row.id == asked and row.task_id is None and row.options == list(ASKED.options)
    assert final["stories"][STORY]["status"] == "escalated"
    assert str(asked) in code_escalation_ids(config, run_id, STORY)
    # The check is saved once, next to the session file.
    saved = config.code_review_dir(run_id, STORY) / "fix-session-1.questions.json"
    assert json.loads(saved.read_text(encoding="utf-8"))["signal"]["question_id"] == str(asked)


def test_a_reviewers_question_beats_its_findings(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    state = built(config, session_factory, index, run_id)
    folder = story_questions_dir(config, run_id, STORY)
    stage6 = AskingStage6(
        {(STORY, Role.CODE_REVIEWER, 1): review(IMPORTANT)}, folder, (Role.CODE_REVIEWER, 1)
    )
    final = step(stage6.review(config, session_factory, index), state)
    [asked] = stage6.raised
    round_1 = read_round(config, run_id, STORY, 1)
    assert round_1 is not None and round_1.status == "escalated" and round_1.findings == ()
    assert round_1.stop is not None and round_1.stop["question_id"] == str(asked)
    [request] = stage6.escalations
    assert request.escalation_id == str(asked)
    assert final["stories"][STORY]["status"] == "escalated"


# --- a dismiss: answer -------------------------------------------------------------------


def test_dismissing_every_important_finding_writes_a_clean_round(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
) -> None:
    state, _ = _fix_escalated(config, session_factory, index, run_id)
    ident = fix_escalation_id(run_id, STORY, 1)
    assert ident in code_escalation_ids(config, run_id, STORY)
    worktree = worktree_of(config, run_id)
    reviewed = head_commit(worktree)

    path = answer(
        config, session_factory, run_id, ident, "dismiss: R1-F1, R1-F2 - already checked."
    )

    # Recorded like any answer: the decision file is the only new commit.
    assert (worktree / decision_doc_path(ident)).is_file()
    assert _git(worktree, "status", "--porcelain").strip() == ""
    head = head_commit(worktree)
    assert head != reviewed
    [row] = escalation_rows(engine)
    assert row.status == EscalationStatus.RESOLVED
    assert story_row(engine).status == StoryStatus.READY
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["dismissed"] == ["R1-F1", "R1-F2"] and saved["review_round"] == 2
    # Round 2 reviews the new HEAD: the same findings, both dismissed, so it is clean.
    round_2 = read_round(config, run_id, STORY, 2)
    assert round_2 is not None and round_2.head == head and round_2.status == "clean"
    assert round_2.sessions == () and round_2.important == ()
    assert [f.get("dismissed") for f in round_2.findings] == [ident, ident]
    # The merge gate's review check passes on it.
    assert _review_problems(config, run_id, STORY, worktree, head) == (2, [])

    # The review loop reuses round 2: no session, the story goes to merge.
    ready: RunState = {
        **state,
        "stories": {STORY: {**state["stories"][STORY], "status": "ready"}},
    }
    again = Stage6({})
    final = step(again.verify(config, session_factory, index), ready)
    assert again.calls() == []
    assert final["stories"][STORY]["review_status"] == "clean"
    assert final["stories"][STORY]["review_round"] == 2

    # Repeat-safe; a different answer is refused.
    assert (
        answer(config, session_factory, run_id, ident, "dismiss: R1-F1, R1-F2 - already checked.")
        == path
    )
    with pytest.raises(CodeAnswerError, match="another answer"):
        answer(config, session_factory, run_id, ident, "dismiss: R1-F1")


def test_dismissing_some_findings_leaves_the_others_to_fix(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    _fix_escalated(config, session_factory, index, run_id)
    ident = fix_escalation_id(run_id, STORY, 1)
    answer(config, session_factory, run_id, ident, "dismiss: R1-F2")
    round_2 = read_round(config, run_id, STORY, 2)
    assert round_2 is not None and round_2.status == "changes_requested"
    assert [f["id"] for f in round_2.important] == ["R1-F1"]


@pytest.mark.parametrize(
    ("text", "error"),
    [
        ("dismiss: R1-F9", "not an open important finding"),
        ("dismiss: nothing named", "must name findings"),
    ],
)
def test_a_bad_dismissal_is_refused_before_anything_is_recorded(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    engine: Engine,
    text: str,
    error: str,
) -> None:
    _fix_escalated(config, session_factory, index, run_id)
    head = head_commit(worktree_of(config, run_id))
    with pytest.raises(CodeAnswerError, match=error):
        answer(config, session_factory, run_id, fix_escalation_id(run_id, STORY, 1), text)
    assert head_commit(worktree_of(config, run_id)) == head
    [row] = escalation_rows(engine)
    assert row.status == EscalationStatus.OPEN


def test_only_a_stage_6_escalation_takes_a_stage_6_answer(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    _fix_escalated(config, session_factory, index, run_id)
    with pytest.raises(CodeAnswerError, match="not a stage-6 escalation"):
        answer(config, session_factory, run_id, str(uuid.uuid4()), "Go on.")


def test_dismissed_findings_parses_ids() -> None:
    assert dismissed_findings("dismiss: R1-F1 and R2-F3, R1-F1 again") == ["R1-F1", "R2-F3"]
    assert dismissed_findings("Dismiss: R1-F1") == ["R1-F1"]
    assert dismissed_findings("Fix R1-F1 by checking twice.") is None


# --- any other answer --------------------------------------------------------------------


def test_another_answer_reaches_the_next_review_and_fix_bundles(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
) -> None:
    state, _ = _fix_escalated(config, session_factory, index, run_id)
    ident = fix_escalation_id(run_id, STORY, 1)
    text = "Keep R1-F1: check the value again in convert()."
    path = answer(config, session_factory, run_id, ident, text)
    assert "dismissed" not in json.loads(path.read_text(encoding="utf-8"))
    assert path == code_answer_path(config, run_id, STORY, 1)
    assert read_round(config, run_id, STORY, 2) is None  # left to a fresh review session

    ready: RunState = {
        **state,
        "stories": {STORY: {**state["stories"][STORY], "status": "ready"}},
    }
    stage6 = Stage6(
        {
            (STORY, Role.CODE_REVIEWER, 1): review(IMPORTANT),
            (STORY, Role.FIX, 1): fixed(report(("R2-F1", ["AC-003"])), convert_v(2)),
            (STORY, Role.CODE_REVIEWER, 2): review(MINOR),
        }
    )
    final = step(stage6.verify(config, session_factory, index), ready)
    assert final["stories"][STORY]["review_status"] == "clean"
    entry = {"escalation": ident, "question": "3 fix session(s) gave no usable fix", "answer": text}
    review_bundle = json.loads(
        review_bundle_path(config, run_id, STORY, 2).read_text(encoding="utf-8")
    )
    assert review_bundle["owner_answers"] == [entry]
    fix_bundle = json.loads(fix_bundle_path(config, run_id, STORY, 2).read_text(encoding="utf-8"))
    assert fix_bundle["owner_answers"] == [entry]


def test_prompts_explain_owner_answers() -> None:
    prompts = Path(__file__).resolve().parents[2] / "src/factory/agents/prompts"
    reviewer = (prompts / "code_reviewer.md").read_text(encoding="utf-8")
    fixer = (prompts / "fix.md").read_text(encoding="utf-8")
    assert "owner_answers" in reviewer and "dismissed" in reviewer
    assert "owner_answers" in fixer
