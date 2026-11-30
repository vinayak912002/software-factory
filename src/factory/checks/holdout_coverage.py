"""The holdout-to-spec coverage check (decision 0134).

Before a run, one model call reads the pack's hidden scenarios (``holdout/``) and every
business rule and acceptance criterion of ``build-input/``, and reports for each scenario
the BR and AC IDs that state its behaviour, or what the spec leaves unsaid. A scenario
the spec does not cover cannot pass, because the builders never see the holdout (FT-01
run 8: five such scenarios failed at the end of a 2.43 USD run; decision 0133).

The report is for the owner only. It names scenario behaviour, so it must not reach any
builder session: it is printed by ``factory check --holdout-coverage`` and saved under
``<workspace_root>/reports/holdout-coverage/``, outside every run's bundles. Covering a
reported gap in the spec turns that scenario into a check that the spec is followed; it
is then no longer an independent finding.

The model call goes through the LLM proxy (``/v1/chat/completions``, the admin key), on
``models.tiers[tier]``; ``complete=`` is the test seam. An answer that is not valid JSON,
or names an unknown ID, is asked again, up to ``MAX_TRIES``.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from factory.config import FactoryConfig

COVERAGE_FORMAT = "factory-holdout-coverage/1"
MAX_TRIES = 3
#: The longest ``missing`` text kept per scenario.
MISSING_MAX_CHARS = 300

Status = Literal["covered", "partial", "missing"]
STATUSES: tuple[Status, ...] = ("covered", "partial", "missing")

#: ``(model, messages) -> (reply text, usage)``; usage has ``prompt_tokens`` and
#: ``completion_tokens`` when the proxy reports them.
Completer = Callable[[str, list[dict[str, str]]], tuple[str, Mapping[str, Any]]]

SYSTEM = (
    "You check a software specification against hidden acceptance scenarios. For each "
    "scenario, decide whether the specification's business rules (BR-*) and acceptance "
    "criteria (AC-*) state the behaviour the scenario expects, so that a team building "
    "only from the specification would build it. Answer with JSON only, no prose: "
    '{"scenarios": [{"id": "HS-01", "status": "covered" | "partial" | "missing", '
    '"covered_by": ["BR-..", "AC-.."], "missing": "what the specification does not say"}]}. '
    "List every scenario exactly once. covered_by holds only IDs from the specification. "
    '"missing" is empty for a covered scenario, and otherwise names the unstated behaviour '
    "in at most one sentence."
)


class CoverageError(Exception):
    """The check could not run or got no valid answer (the reason is in the message)."""


@dataclass(frozen=True)
class ScenarioCoverage:
    hs_id: str
    status: Status
    covered_by: tuple[str, ...]
    missing: str

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.hs_id,
            "status": self.status,
            "covered_by": list(self.covered_by),
            "missing": self.missing,
        }


@dataclass(frozen=True)
class CoverageReport:
    pack_sha: str
    model: str
    scenarios: tuple[ScenarioCoverage, ...]
    cost_usd: float
    tries: int
    path: Path | None = None
    problems: tuple[str, ...] = field(default_factory=tuple)

    @property
    def gaps(self) -> tuple[ScenarioCoverage, ...]:
        """The scenarios the spec does not fully state."""
        return tuple(s for s in self.scenarios if s.status != "covered")

    def to_json(self) -> dict[str, Any]:
        return {
            "format": COVERAGE_FORMAT,
            "pack_sha": self.pack_sha,
            "model": self.model,
            "tries": self.tries,
            "cost_usd": round(self.cost_usd, 6),
            "scenarios": [s.to_json() for s in self.scenarios],
        }


def spec_entries(pack: Path) -> list[dict[str, str]]:
    """Every BR and AC of the pack's ``build-input/``, as ``{id, text}``, in ID order."""
    from factory.spec import build_spec_index

    index = build_spec_index(pack)
    ids = sorted(i for i in index.all_ids() if i.startswith(("BR-", "AC-")))
    return [{"id": i, "text": index.get_by_id(i).text} for i in ids]


def coverage_messages(
    scenarios: Mapping[str, str], spec: Sequence[Mapping[str, str]], problems: Sequence[str] = ()
) -> list[dict[str, str]]:
    """The call's messages; ``problems`` are the last answer's faults, for a retry."""
    body: dict[str, Any] = {
        "scenarios": [{"id": k, "text": v} for k, v in scenarios.items()],
        "specification": list(spec),
    }
    if problems:
        body["your_last_answer_was_refused_because"] = list(problems)
    return [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": json.dumps(body, ensure_ascii=False)},
    ]


def parse_coverage(
    reply: str, scenarios: Mapping[str, str], known_ids: set[str]
) -> tuple[list[ScenarioCoverage], list[str]]:
    """The answer's per-scenario coverage, and its faults (empty when it is valid)."""
    text = reply.strip()
    fenced = re.search(r"\{.*\}", text, re.DOTALL)
    try:
        data = json.loads(fenced.group(0) if fenced else text)
    except json.JSONDecodeError as error:
        return [], [f"the answer is not JSON: {error}"]
    rows = data.get("scenarios") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return [], ['the answer has no "scenarios" list']
    problems: list[str] = []
    found: dict[str, ScenarioCoverage] = {}
    for row in rows:
        if not isinstance(row, dict):
            problems.append("a scenario entry is not an object")
            continue
        hs_id, status = str(row.get("id", "")), row.get("status")
        if hs_id not in scenarios:
            problems.append(f"{hs_id!r} is not one of the scenarios")
            continue
        if hs_id in found:
            problems.append(f"{hs_id} is listed twice")
            continue
        if status not in STATUSES:
            problems.append(f"{hs_id}: status {status!r} is not one of {', '.join(STATUSES)}")
            continue
        cited = [str(c) for c in row.get("covered_by") or []]
        unknown = [c for c in cited if c not in known_ids]
        if unknown:
            problems.append(f"{hs_id}: {', '.join(unknown)} are not in the specification")
        missing = str(row.get("missing") or "").strip()[:MISSING_MAX_CHARS]
        found[hs_id] = ScenarioCoverage(
            hs_id, status, tuple(c for c in cited if c in known_ids), missing
        )
    absent = [k for k in scenarios if k not in found]
    if absent:
        problems.append(f"the answer leaves out {', '.join(absent)}")
    return [found[k] for k in scenarios if k in found], problems


def proxy_completer(config: FactoryConfig, *, timeout_seconds: int = 300) -> Completer:
    """A :data:`Completer` through the LLM proxy's chat API, with the admin key."""
    url = config.env.llm_proxy_url.rstrip("/") + "/v1/chat/completions"
    key = config.env.llm_proxy_admin_key.get_secret_value()

    def complete(model: str, messages: list[dict[str, str]]) -> tuple[str, Mapping[str, Any]]:
        # No ``temperature``: Haiku 5.5 (every tier, decision 0083) accepts only the
        # default, and the proxy refuses any other value with HTTP 400 (decision 0134).
        payload = {"model": model, "messages": messages, "max_tokens": 4000}
        request = urllib.request.Request(
            url,
            json.dumps(payload).encode("utf-8"),
            {"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
                data: dict[str, Any] = json.load(response)
        except urllib.error.HTTPError as error:
            raise CoverageError(f"the LLM proxy answered HTTP {error.code}") from error
        except (urllib.error.URLError, TimeoutError) as error:
            raise CoverageError(f"the LLM proxy is not reachable: {error}") from error
        choice = (data.get("choices") or [{}])[0]
        content = str((choice.get("message") or {}).get("content") or "")
        return content, data.get("usage") or {}

    return complete


def check_holdout_coverage(
    config: FactoryConfig,
    pack: Path,
    *,
    tier: str = "moderate",
    complete: Completer | None = None,
    save: bool = True,
) -> CoverageReport:
    """Ask once (up to :data:`MAX_TRIES`) which spec IDs state each hidden scenario.

    Raises :class:`CoverageError` when the pack has no holdout, the tier is unknown, the
    proxy fails, or no try gives a valid answer.
    """
    from factory.graph.worktree import pack_sha
    from factory.release.verifier import SCENARIOS_FILE, HoldoutError, read_scenarios

    holdout = pack / "holdout" / SCENARIOS_FILE
    if not holdout.is_file():
        raise CoverageError(f"no hidden scenarios at {holdout}")
    try:
        scenarios = read_scenarios(holdout)
    except HoldoutError as error:
        raise CoverageError(str(error)) from error
    if tier not in config.models.tiers:
        raise CoverageError(f"models.tiers has no tier {tier!r}")
    model_tier = config.models.tiers[tier]
    spec = spec_entries(pack)
    known = {e["id"] for e in spec}
    complete = complete or proxy_completer(config)
    prices = model_tier.price_per_mtok
    cost = 0.0
    problems: list[str] = []
    rows: list[ScenarioCoverage] = []
    tries = 0
    while tries < MAX_TRIES:
        tries += 1
        reply, usage = complete(model_tier.model, coverage_messages(scenarios, spec, problems))
        cost += (
            float(usage.get("prompt_tokens", 0)) * prices.input
            + float(usage.get("completion_tokens", 0)) * prices.output
        ) / 1_000_000
        rows, problems = parse_coverage(reply, scenarios, known)
        if not problems:
            break
    if problems:
        raise CoverageError(f"no valid answer in {tries} tries: " + "; ".join(problems))
    sha = pack_sha(pack)
    report = CoverageReport(sha, model_tier.model, tuple(rows), cost, tries)
    if save:
        target = config.workspace_root / "reports" / "holdout-coverage" / f"{sha[:12]}.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((json.dumps(report.to_json(), indent=2) + "\n").encode("utf-8"))
        report = CoverageReport(sha, report.model, report.scenarios, cost, tries, path=target)
    return report


__all__ = [
    "COVERAGE_FORMAT",
    "MAX_TRIES",
    "Completer",
    "CoverageError",
    "CoverageReport",
    "ScenarioCoverage",
    "check_holdout_coverage",
    "coverage_messages",
    "parse_coverage",
    "proxy_completer",
    "spec_entries",
]
