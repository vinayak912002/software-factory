"""The critic session and critique gate of the RPI chain (brief §7.6, §7.15 step 4).

The critique node of ``factory.rpi.nodes`` runs the session, saves it, retries it, and
applies the gate (decision 0066). This module holds what is the critic's own:

- **Model.** The session runs on the tier ``factory.yaml`` gives the ``critic`` role
  (``strong`` in the template, §7.16), through ``ModelSpec.for_role``.
- **Fresh and read only.** Every critique is a new session whose bundle is
  ``BundleBuilder.critique``: the base bundle, the plan, and the engineering rules;
  never the research note, the questions, the planner's revision, or any chat. The
  session gets the read-only file tools :data:`CRITIQUE_TOOL_NAMES`
  (:func:`critique_tools`) plus the spec MCP tools, and the guard policy
  :func:`critique_policy`, which makes nothing editable. Any file the session changed
  stops the task with ``STUCK-POLICY`` (``factory.rpi.research.write_violation``).
- **The verdict.** :func:`check_critique` validates the output as a
  :class:`~factory.rpi.schemas.CritiqueVerdict` (a ``block`` must name a stop code from
  ``CRITIC_BLOCK_CODES`` and give a reason; a ``revise`` needs findings) and checks that
  every finding cites a spec ID or an engineering rule (:func:`known_rule_cites`). An
  invalid verdict writes no ``plan_reviews`` row; the step runs again in a fresh session,
  up to ``limits.attempts_per_check`` tries.
- **The gate.** In the node: ``pass`` continues (to the owner's approval when high
  risk), ``revise`` returns to the planner with the findings, ``block`` escalates with
  the stop code the critic named. Each valid verdict goes to ``plan_reviews`` through
  ``RpiContext.on_verdict`` (``factory.rpi.reviews.database_verdict_sink``).
- **Prompt.** ``factory/agents/prompts/critic.md``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from factory.agents.guard_checks import GuardPolicy
from factory.agents.guards import policy_for_role
from factory.config import FactoryConfig
from factory.db.models import Role
from factory.escalation.diagnosis import READ_ONLY_TOOL_NAMES
from factory.rpi.research import research_tools
from factory.rpi.schemas import CritiqueVerdict
from factory.spec import SpecIndex, SpecLookupError
from factory.spec.parser import normalize_heading

if TYPE_CHECKING:
    from openhands.sdk import Tool

ROLE = Role.CRITIC
#: The only file tools a critic session gets: the researcher's read-only set. The spec
#: tools come through the MCP config.
CRITIQUE_TOOL_NAMES: tuple[str, ...] = READ_ONLY_TOOL_NAMES


class CritiqueError(Exception):
    """The critic session's setup would give it write access."""


def check_critique_tools(tool_names: Sequence[str]) -> None:
    """Raise :class:`CritiqueError` unless every name is in :data:`CRITIQUE_TOOL_NAMES`."""
    extra = sorted(set(tool_names) - set(CRITIQUE_TOOL_NAMES))
    if extra:
        raise CritiqueError(f"critic sessions are read-only; tools not allowed: {extra}")


def critique_tools() -> list[Tool]:
    """The critic's tool specs, for ``InProcessExecutor(tools_for_role=...)``."""
    tools = research_tools()
    check_critique_tools([tool.name for tool in tools])
    return tools


def critique_policy(config: FactoryConfig) -> GuardPolicy:
    """The builder guards' policy for a critic session: nothing is editable."""
    policy = policy_for_role(config, ROLE)
    if policy.editable:
        raise CritiqueError(f"critic policy allows edits: {list(policy.editable)}")
    return policy


# --- the verdict --------------------------------------------------------------------------


def _rule_key(cite: str) -> tuple[str, str] | None:
    file, sep, heading = cite.strip().partition("#")
    if not sep or not file.strip() or not heading.strip():
        return None
    return file.strip(), normalize_heading(heading)


def known_rule_cites(config: FactoryConfig) -> frozenset[str]:
    """The engineering rules a finding may cite, as ``<file>#<heading>``.

    The same form the critique bundle gives each ``engineering_rules`` entry (``file``,
    then ``heading``); a cite matches when its heading normalizes to the rule's.
    """
    return frozenset(
        f"{file}#{normalize_heading(heading)}" for file, heading in config.bundles.rule_sections()
    )


def cites_known(cite: str, index: SpecIndex, rules: frozenset[str]) -> bool:
    """Whether ``cite`` is a spec ID in ``index`` or one of ``rules`` (``<file>#<heading>``)."""
    ident = cite.strip()
    key = _rule_key(ident)
    if key is not None:
        return f"{key[0]}#{key[1]}" in rules
    try:
        index.get_by_id(ident)
    except SpecLookupError:
        return False
    return True


@dataclass(frozen=True)
class CritiqueCheck:
    """The outcome of the code checks on one critic session's output.

    ``verdict`` is set only when there are no ``problems``.
    """

    verdict: CritiqueVerdict | None
    problems: tuple[str, ...]

    @property
    def accepted(self) -> bool:
        return self.verdict is not None


def check_critique(
    output: Mapping[str, Any] | None, *, index: SpecIndex, config: FactoryConfig
) -> CritiqueCheck:
    """Validate ``output`` as a :class:`CritiqueVerdict` whose findings all cite.

    A finding cites a spec ID (``AC-001``, ``BR-01``) or an engineering rule from
    ``bundles.engineering_rules`` (``10-autonomy-policy.md#Rules``).
    """
    if output is None:
        return CritiqueCheck(None, ("session returned no verdict",))
    try:
        verdict = CritiqueVerdict.model_validate(output)
    except ValidationError as error:
        problems = tuple(
            f"verdict {'.'.join(str(p) for p in e['loc']) or 'output'}: {e['msg']}"
            for e in error.errors()
        )
        return CritiqueCheck(None, problems)
    rules = known_rule_cites(config)
    found = tuple(
        f"finding {n} cites {f.cites!r}, which is not a spec ID or an engineering rule"
        for n, f in enumerate(verdict.findings, start=1)
        if not cites_known(f.cites, index, rules)
    )
    if found:
        return CritiqueCheck(None, found)
    return CritiqueCheck(verdict, ())


__all__ = [
    "CRITIQUE_TOOL_NAMES",
    "ROLE",
    "CritiqueCheck",
    "CritiqueError",
    "check_critique",
    "check_critique_tools",
    "cites_known",
    "critique_policy",
    "critique_tools",
    "known_rule_cites",
]
