"""The planner session of the RPI chain (brief §7.6, §7.15 step 3; decision 0065).

The plan node of ``factory.rpi.nodes`` runs the session, saves it, and retries it; the
``plan_structure_check`` node runs :func:`check_plan` on its output. This module holds
what is the planner's own:

- **Model.** The session runs on the tier ``factory.yaml`` gives the ``planner`` role
  (``moderate`` in the template, §7.16), through ``ModelSpec.for_role``.
- **Read only.** The planner reads the spec and the worktree and writes only its plan,
  which is its structured output. It gets the read-only file tools
  :data:`PLAN_TOOL_NAMES` (:func:`plan_tools`) plus the spec MCP tools, and the guard
  policy :func:`plan_policy`, which makes nothing editable. Any file the session changed
  stops the task with ``STUCK-POLICY`` (``factory.rpi.research.write_violation``).
- **The plan.** :func:`check_plan` validates the output as an
  :class:`~factory.rpi.schemas.ImplementationPlan` and runs
  :func:`check_plan_structure`: the plan's files are task files and never test files,
  its test IDs are the task's, each step's files and test IDs are the plan's, and every
  step cites IDs that resolve. A failure counts as a ``revise`` and never reaches the
  critic (§7.15 step 3).
- **Input.** The plan bundle is ``BundleBuilder.plan``: the base bundle (with the latest
  test log), the research note with its IDs and sections resolved to exact text, and on
  a revision the previous plan with the findings it must answer (the critic's, the
  structure check's, the owner's, or a repeated test failure's).
- **Prompt.** ``factory/agents/prompts/planner.md``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from factory.agents.guard_checks import DEFAULT_TEST_PATHS, GuardPolicy, matches_entries
from factory.agents.guards import policy_for_role
from factory.config import FactoryConfig
from factory.db.models import Role
from factory.escalation.diagnosis import READ_ONLY_TOOL_NAMES
from factory.jira.plan_loader import Task
from factory.rpi.research import research_tools
from factory.rpi.schemas import ImplementationPlan
from factory.spec import SpecIndex, SpecLookupError

if TYPE_CHECKING:
    from openhands.sdk import Tool

ROLE = Role.PLANNER
#: The only file tools a planner session gets: the researcher's read-only set. The spec
#: tools come through the MCP config.
PLAN_TOOL_NAMES: tuple[str, ...] = READ_ONLY_TOOL_NAMES


class PlanError(Exception):
    """The planner session's setup would give it write access."""


def check_plan_tools(tool_names: Sequence[str]) -> None:
    """Raise :class:`PlanError` unless every name is in :data:`PLAN_TOOL_NAMES`."""
    extra = sorted(set(tool_names) - set(PLAN_TOOL_NAMES))
    if extra:
        raise PlanError(f"planner sessions are read-only; tools not allowed: {extra}")


def plan_tools() -> list[Tool]:
    """The planner's tool specs, for ``InProcessExecutor(tools_for_role=...)``."""
    tools = research_tools()
    check_plan_tools([tool.name for tool in tools])
    return tools


def plan_policy(config: FactoryConfig) -> GuardPolicy:
    """The builder guards' policy for a planner session: nothing is editable."""
    policy = policy_for_role(config, ROLE)
    if policy.editable:
        raise PlanError(f"planner policy allows edits: {list(policy.editable)}")
    return policy


# --- the plan -----------------------------------------------------------------------------


def check_plan_structure(
    plan: ImplementationPlan,
    task: Task,
    index: SpecIndex,
    *,
    test_paths: Sequence[str] = DEFAULT_TEST_PATHS,
    baseline_passed: bool | None = None,
    rebuild: bool = False,
) -> list[str]:
    """§7.15 step 3: files, test IDs, and cited IDs stay inside the task.

    A plan file under ``test_paths`` is refused even when the task lists it: the story's
    tests are locked before any task runs (decision 0063), so a plan never changes them.

    An ``already_satisfied`` plan (decision 0143) needs a baseline test run that passed
    (``baseline_passed``) and is refused for a rebuild task, which must change code
    (decision 0137).
    """
    problems: list[str] = []
    if plan.already_satisfied:
        if rebuild:
            problems.append(
                "already_satisfied is not allowed for a rebuild task: an independent check "
                "failed on the current code, so the task must change it"
            )
        elif baseline_passed is not True:
            problems.append(
                "already_satisfied needs the task's tests to pass at the baseline, and they "
                "did not (see test_log): plan the change that makes them pass"
            )
    task_files = set(task.files)
    task_tests = {str(t) for t in task.test_ids}
    task_ids = set(task.ac_ids) | set(task.br_ids)
    for path in plan.files:
        if path not in task_files:
            problems.append(f"plan file {path} is not one of the task's files")
        elif matches_entries(path, test_paths):
            problems.append(f"plan file {path} is a test file; plans never change tests")
    for test_id in plan.test_ids:
        if test_id not in task_tests:
            problems.append(f"plan test ID {test_id} is not one of the task's test IDs")
    for number, step in enumerate(plan.steps, 1):
        for path in step.files:
            if path not in plan.files:
                problems.append(f"step {number}: file {path} is not in the plan's files")
        for test_id in step.test_ids:
            if test_id not in plan.test_ids:
                problems.append(f"step {number}: test ID {test_id} is not in the plan's test IDs")
        for ident in step.cited_ids:
            if ident in task_ids:
                continue
            try:
                index.get_by_id(ident)
            except SpecLookupError:
                problems.append(f"step {number}: cited ID {ident} is not in the spec index")
    return problems


@dataclass(frozen=True)
class PlanCheck:
    """The outcome of the code checks on one planner session's output.

    ``plan`` is set only when there are no ``problems``.
    """

    plan: ImplementationPlan | None
    problems: tuple[str, ...]

    @property
    def accepted(self) -> bool:
        return self.plan is not None


def check_plan(
    output: Mapping[str, Any] | None,
    *,
    task: Task,
    index: SpecIndex,
    test_paths: Sequence[str] = DEFAULT_TEST_PATHS,
    baseline_passed: bool | None = None,
    rebuild: bool = False,
) -> PlanCheck:
    """Validate ``output`` as an :class:`ImplementationPlan` and run the structure checks."""
    if output is None:
        return PlanCheck(None, ("session returned no plan",))
    try:
        plan = ImplementationPlan.model_validate(output)
    except ValidationError as error:
        problems = tuple(
            f"plan {'.'.join(str(p) for p in e['loc']) or 'output'}: {e['msg']}"
            for e in error.errors()
        )
        return PlanCheck(None, problems)
    found = check_plan_structure(
        plan,
        task,
        index,
        test_paths=test_paths,
        baseline_passed=baseline_passed,
        rebuild=rebuild,
    )
    if found:
        return PlanCheck(None, tuple(found))
    return PlanCheck(plan, ())


__all__ = [
    "PLAN_TOOL_NAMES",
    "ROLE",
    "PlanCheck",
    "PlanError",
    "check_plan",
    "check_plan_structure",
    "check_plan_tools",
    "plan_policy",
    "plan_tools",
]
