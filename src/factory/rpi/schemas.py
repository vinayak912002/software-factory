"""Structured outputs of the RPI sessions (brief §7.6, §7.15; decision 0034).

The researcher returns a :class:`ResearchNote`, the planner an
:class:`ImplementationPlan`, and the critic a :class:`CritiqueVerdict`. The agent runner
validates each session's output against its schema; the RPI nodes then run the checks
that need the spec index, the worktree, or the task (``factory.rpi.nodes``).

Every model forbids extra keys, so an agent cannot smuggle fields past the schema.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from factory.db.models import StopCode

#: The stop codes a critic may name with ``block`` (§7.15: only a decision a person must
#: make). The same set as the ``plan_reviews`` check constraint.
CRITIC_BLOCK_CODES: frozenset[StopCode] = frozenset(
    {StopCode.MISSING_INFO, StopCode.CONFLICT, StopCode.POLICY, StopCode.SAFETY}
)

_Text = Field(min_length=1)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CitedSection(_Strict):
    """A pack section cited by file (relative to ``build-input/``) and heading."""

    file: str = _Text
    heading: str = _Text


class ResearchNote(_Strict):
    """What the researcher found (§7.15 step 2).

    ``ids`` and ``sections`` are the keys the plan bundle resolves to exact text
    (``factory.spec.bundles.NOTE_IDS_KEY`` and ``NOTE_SECTIONS_KEY``). ``code_files``
    are paths relative to the worktree root.
    """

    ids: list[str] = Field(default_factory=list)
    sections: list[CitedSection] = Field(default_factory=list)
    code_files: list[str] = Field(default_factory=list)
    interfaces: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list)


class PlanStep(_Strict):
    """One ordered step: what to do, which files, which test IDs it serves, which IDs."""

    description: str = _Text
    files: list[str] = Field(default_factory=list)
    test_ids: list[str] = Field(default_factory=list)
    cited_ids: list[str] = Field(min_length=1)


class ImplementationPlan(_Strict):
    """The planner's plan (§7.15 step 3). ``files`` must be a subset of the task's files.

    ``already_satisfied`` (decision 0143): the planner found that the code already meets
    the task and its tests passed at the baseline. The steps then say how the existing
    code meets each part, no implementation session runs, and the task's tests run once
    more to close it with no commit.
    """

    steps: list[PlanStep] = Field(min_length=1)
    files: list[str] = Field(min_length=1)
    interfaces: list[str] = Field(default_factory=list)
    test_ids: list[str] = Field(min_length=1)
    #: Left out of a dump when ``false``, so an ordinary plan reads as before.
    already_satisfied: bool = Field(default=False, exclude_if=lambda value: value is False)


class Finding(_Strict):
    """One critic finding. ``cites`` names an ID (``AC-007``) or a rule it rests on."""

    cites: str = _Text
    text: str = _Text


class CritiqueVerdict(_Strict):
    """The critic's verdict (§7.15 step 4).

    ``revise`` needs at least one finding. ``block`` needs a ``reason`` and a
    ``stop_code`` from :data:`CRITIC_BLOCK_CODES`; other verdicts carry no stop code.
    """

    verdict: Literal["pass", "revise", "block"]
    findings: list[Finding] = Field(default_factory=list)
    reason: str | None = None
    stop_code: StopCode | None = None

    @model_validator(mode="after")
    def _check_verdict(self) -> CritiqueVerdict:
        if self.verdict == "block":
            if self.stop_code is None or self.stop_code not in CRITIC_BLOCK_CODES:
                allowed = sorted(c.value for c in CRITIC_BLOCK_CODES)
                raise ValueError(f"block needs a stop_code from {allowed}")
            if not self.reason or not self.reason.strip():
                raise ValueError("block needs a reason")
        elif self.stop_code is not None:
            raise ValueError("only block may name a stop_code")
        if self.verdict == "revise" and not self.findings:
            raise ValueError("revise needs at least one finding")
        return self


__all__ = [
    "CRITIC_BLOCK_CODES",
    "CitedSection",
    "CritiqueVerdict",
    "Finding",
    "ImplementationPlan",
    "PlanStep",
    "ResearchNote",
]
