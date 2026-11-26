"""FT-01 on the smoke pack: no faults, the run reaches the go or no-go gate (E4-S4-T1).

Pack definition (``factory-tests/FT-01.md`` of the input pack): run the factory on an
unmodified copy of the pack. It builds and tests without escalating, every AC passes,
and the run reaches the go or no-go gate. ``STUCK-CONFLICT``, ``STUCK-MISSING-INFO``,
and ``STUCK-RETRY-LIMIT`` must not appear.

Here on the smoke pack (decision 0091; the input pack's run is the separate plan-change
task), the whole stage graph runs:

- stages 0 to 6: the full smoke build with scripted agents that write working code
  (``test_hidden_scenarios.SCRIPTS``), merged into ``main``;
- stage 7 (test-side, as no staging node exists yet): :func:`deploy_to_staging` through a
  stand-in executor whose ``deploy`` step starts the local staging app on the checkout,
  then the scripted holdout writer and :func:`verify_hidden_scenarios`;
- stage 8: the real ``evidence_gate`` node, with the evidence summary from
  :class:`SessionSummarizer` (scripted session).

The run stops at the gate with only the release round open. The release approver's
``go`` then takes the run to ``production``.

``test_ft01_real_summary_session`` (opt-in, ``FACTORY_TEST_REAL_AGENTS=1``, one real model
call) runs the same build with the summary written by a real ``release_summarizer``
session in the builder container (image rebuilt, ``llm-proxy`` healthy, ``builder-net``
present).
"""

# ruff: noqa: F811  (test parameters name the fixtures imported from the other tests)

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import pytest
import yaml
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker
from test_e2e_smoke import (  # noqa: F401  (pytest fixtures used by name)
    AUDIT,
    CONVERT,
    ENV,
    STORY,
    SmokeExecutor,
    done,
    engine,
    no_model_calls,
    no_network,
    smoke_config,
    stage_thread,
)
from test_hidden_scenarios import (  # noqa: F401  (pytest fixture used by name)
    HOLDOUT_TESTS,
    REPORT,
    SCRIPTS,
    LocalExecutor,
    servers,
    start_staging,
    with_staging_url,
)
from test_smoke_full_build import FullBuildFactory, git, pre_answer_plan_approvals

from factory.agents.fake_runner import FakeAgentRunner, FakeSession
from factory.agents.runner import AgentRunner
from factory.checks.limits import BudgetTracker, database_cost_sink
from factory.config import FactoryConfig, load_config
from factory.db.models import Cost, Decision, Escalation, EscalationKind, EscalationStatus
from factory.graph.builder import build_graph
from factory.graph.nodes import Node
from factory.graph.state import RunState, Stage, new_run_state, validate_run_state
from factory.graph.worktree import snapshot_holdout, snapshot_pack
from factory.jira.plan_loader import load_plan_from_recording
from factory.observability.events import EventContext, database_event_sink
from factory.release.evidence import SUMMARY_LABEL, evidence_dir
from factory.release.gate import (
    make_evidence_gate_node,
    read_decision,
    release_escalation_id,
)
from factory.release.pr import read_pr
from factory.release.staging import deploy_to_staging
from factory.release.summary import ROLE, SUMMARY_TASK, SessionSummarizer, summary_policy
from factory.release.verifier import (
    HOLDOUT_TASK,
    holdout_tests_dir,
    run_holdout_writer,
    verify_hidden_scenarios,
)
from factory.release.verifier import ROLE as HOLDOUT_ROLE
from factory.rpi.test_runner import ContainerCommand, ContainerOutput

REAL = os.environ.get("FACTORY_TEST_REAL_AGENTS") == "1"
DIGEST_COMMAND = "git rev-parse HEAD"
FORBIDDEN = {"STUCK-CONFLICT", "STUCK-MISSING-INFO", "STUCK-RETRY-LIMIT"}
SUMMARY = "SMOKE-2 is built and merged; all four ACs and both hidden scenarios pass."


def with_staging(tmp_path: Path, environ: dict[str, str]) -> FactoryConfig:
    """The smoke config plus a ``staging`` section: one ``deploy`` step."""
    path = tmp_path / "factory.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["staging"] = {
        "digest_command": DIGEST_COMMAND,
        "steps": [{"name": "deploy", "command": "serve tempconv"}],
        "timeout_seconds": 60,
    }
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return load_config(path, environ=environ)


@dataclass
class StagingStandIn:
    """Plays the staging containers: the digest is the checkout's commit, hashed; the
    ``deploy`` step starts the local staging app on the checkout's ``src/``."""

    tmp_path: Path
    servers: list[subprocess.Popen[str]]
    url: str | None = None

    def run(self, command: ContainerCommand) -> ContainerOutput:
        checkout = command.mounts[0].source
        if command.script == DIGEST_COMMAND:
            commit = git(checkout, "rev-parse", "HEAD")
            return ContainerOutput(0, f"sha256:{hashlib.sha256(commit.encode()).hexdigest()}\n")
        self.url = start_staging(self.tmp_path, checkout / "src", self.servers)
        return ContainerOutput(0, f"serving on {self.url}\n")


@dataclass
class ReleaseFactory(FullBuildFactory):
    """The full smoke build plus stage 7 (test-side) and the real stage-8 node."""

    tmp_path: Path = Path()
    servers: list[subprocess.Popen[str]] = field(default_factory=list)
    summary_runner: Callable[[str], AgentRunner] | None = None
    labels: dict[str, str] = field(default_factory=dict)

    def nodes(self) -> dict[Stage, Node]:
        out = dict(super().nodes())

        def staging(state: RunState) -> Any:
            return {**self.staging(state), "stage": "staging"}

        staging.__name__ = "staging"
        out["staging"] = cast(Node, staging)
        out["evidence_gate"] = make_evidence_gate_node(
            self.config,
            self.session_factory,
            summarizer=self.summarizer,
            scenario_label=lambda state: self.labels.get(state["run_id"]),
            notify=lambda _config, _message: False,
            on_event=None,
        )
        return out

    def summarizer(self, run_id: str) -> SessionSummarizer:
        runner = (
            self.summary_runner(run_id)
            if self.summary_runner is not None
            else FakeAgentRunner({(SUMMARY_TASK, ROLE, 1): done({"summary": SUMMARY})})
        )
        run_uuid = uuid.UUID(run_id)
        return SessionSummarizer(
            self.config,
            run_id,
            runner,
            on_cost=database_cost_sink(self.session_factory, run_uuid),
            on_event=database_event_sink(self.session_factory, EventContext(run_uuid, None)),
        )

    def staging(self, state: RunState) -> dict[str, Any]:
        run_id = state["run_id"]
        run_uuid = uuid.UUID(run_id)
        sink = database_event_sink(self.session_factory, EventContext(run_uuid, None))
        stand_in = StagingStandIn(self.tmp_path, self.servers)
        deployed = deploy_to_staging(
            self.config, run_id=run_id, executor=stand_in, environ=ENV, on_event=sink
        )
        assert deployed.status == "deployed" and stand_in.url is not None
        verifier_config = with_staging_url(self.tmp_path, stand_in.url)
        pack = self.config.pack_path
        sha = snapshot_pack(pack, self.config).name
        snapshot_holdout(pack, self.config)
        writer = FakeAgentRunner(
            {(HOLDOUT_TASK, HOLDOUT_ROLE, 1): FakeSession(done(REPORT), edits=HOLDOUT_TESTS)},
            workdir=holdout_tests_dir(verifier_config, run_id),
        )
        written = run_holdout_writer(run_id, sha, verifier_config, runner=writer)
        assert written.status == "ok", written.problems
        label = deployed.commit[:12]
        self.labels[run_id] = label
        report = verify_hidden_scenarios(
            verifier_config,
            run_id,
            sha,
            load_plan_from_recording(self.config.jira),
            self.session_factory,
            label=label,
            executor=LocalExecutor(),
            on_event=sink,
        )
        return {"reopened": list(report.reopened.stories)}


def compile_release_graph(factory: ReleaseFactory) -> Any:
    return build_graph(factory.nodes()).compile(checkpointer=factory.checkpointer)


def run_to_gate(factory: ReleaseFactory, engine: Engine) -> tuple[Any, str, RunState]:
    graph = compile_release_graph(factory)
    run_id = str(uuid.uuid4())
    pre_answer_plan_approvals(factory.config, run_id, AUDIT)
    with factory.run_span(run_id):
        graph.invoke(new_run_state(run_id), stage_thread(run_id))
    state = validate_run_state(dict(graph.get_state(stage_thread(run_id)).values))
    return graph, run_id, state


def assert_at_gate_without_escalations(
    factory: ReleaseFactory, engine: Engine, state: RunState, run_id: str
) -> dict[str, Any]:
    config = factory.config
    assert state["stage"] == "evidence_gate" and state["status"] == "stopped"
    assert state["stories"][STORY]["status"] == "done"
    assert {k: t["status"] for k, t in state["tasks"].items()} == {CONVERT: "done", AUDIT: "done"}
    pr = read_pr(config, run_id, STORY)
    assert pr is not None and pr["merged"] is True and pr["gate"]["ok"] is True
    release = str(release_escalation_id(run_id, "release-1"))
    assert state["escalations"] == {release: {"id": release, "kind": "release", "status": "open"}}
    with Session(engine) as db:
        rows = list(db.scalars(select(Escalation)))
    assert [(r.kind, r.status) for r in rows] == [(EscalationKind.RELEASE, EscalationStatus.OPEN)]
    assert not {r.stop_code.value for r in rows if r.stop_code} & FORBIDDEN

    # The release issue, at the workspace path the brief sets (dry run).
    issue_path = config.workspace_root / "runs" / run_id / "github" / "releases" / "release-1.json"
    issue = json.loads(issue_path.read_text(encoding="utf-8"))
    assert issue["labels"] == ["factory-release"] and issue["state"] == "open"
    assert issue["assignees"] == [config.escalation.release_approver]

    # Every AC passes, and every verdict holds.
    pack = json.loads((evidence_dir(config, run_id) / "pack.json").read_text(encoding="utf-8"))
    assert {r["ac"] for r in pack["traceability"]} == {"AC-001", "AC-002", "AC-003", "AC-004"}
    assert {r["result"] for r in pack["traceability"]} == {"pass"}
    verdicts = pack["verdicts"]
    assert verdicts.pop("open_escalations") == 0
    assert all(verdicts.values()), verdicts
    # Staging deployed the merge; the evidence commit sits alone on top of it on main.
    app = config.app_dir()
    assert pack["commit"] == pr["merge_commit"]
    assert git(app, "rev-parse", f"{config.app_default_branch}~1") == pr["merge_commit"]
    subject = git(app, "log", "-1", "--format=%s", config.app_default_branch)
    assert subject == f"evidence: run {run_id}"
    assert pack["summary"]["text"].startswith(SUMMARY_LABEL)
    assert pack["summary"]["text"] in issue["body"]
    out: dict[str, Any] = pack
    return out


def approve(config: FactoryConfig, run_id: str, body: str = "go") -> None:
    path = config.runs_dir(run_id) / "github" / "releases" / "release-1.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["answer"] = {"author": config.escalation.release_approver, "body": body}
    data["state"] = "closed"
    path.write_bytes(json.dumps(data, indent=2).encode("utf-8"))


def test_ft01_smoke_pack_reaches_go_or_no_go_without_escalations(
    tmp_path: Path,
    engine: Engine,
    servers: list[subprocess.Popen[str]],
    no_network: None,
    no_model_calls: None,
) -> None:
    smoke_config(tmp_path)
    config = with_staging(tmp_path, ENV)
    factory = ReleaseFactory(
        config=config,
        session_factory=sessionmaker(engine),
        executor=SmokeExecutor(),
        checkpointer=InMemorySaver(),
        scripts=SCRIPTS,
        tmp_path=tmp_path,
        servers=servers,
    )
    graph, run_id, state = run_to_gate(factory, engine)
    pack = assert_at_gate_without_escalations(factory, engine, state, run_id)
    assert pack["summary"]["text"] == f"{SUMMARY_LABEL} {SUMMARY}"
    with Session(engine) as db:
        roles = [c.role for c in db.scalars(select(Cost))]
    assert roles.count(ROLE) == 1  # one summary session, on the run's costs

    # The release approver says go: the run goes on to production.
    approve(config, run_id)
    graph.invoke(Command(goto="evidence_gate", update={"status": "running"}), stage_thread(run_id))
    final = validate_run_state(dict(graph.get_state(stage_thread(run_id)).values))
    assert final["stage"] == "close" and final["status"] == "running"
    decision = read_decision(config, run_id, "release-1")
    assert decision is not None and decision.outcome == "go"
    assert (decision.commit_sha, decision.image_digest) == (pack["commit"], pack["image_digest"])
    with Session(engine) as db:
        [record] = db.scalars(select(Decision))
    assert record.answer == "go"


@pytest.mark.skipif(not REAL, reason="set FACTORY_TEST_REAL_AGENTS=1 (one real model call)")
def test_ft01_real_summary_session(
    tmp_path: Path,
    engine: Engine,
    servers: list[subprocess.Popen[str]],
) -> None:
    from factory.agents.container_executor import BuilderContainerExecutor
    from factory.agents.openhands_runner import OpenHandsAgentRunner
    from factory.agents.proxy_keys import ProxyAdminClient

    smoke_config(tmp_path)
    environ = {**dict(os.environ), **{k: v for k, v in ENV.items() if k not in os.environ}}
    config = with_staging(tmp_path, environ)
    sf = sessionmaker(engine)

    def real_runner(run_id: str) -> AgentRunner:
        run_uuid = uuid.UUID(run_id)
        workspace = config.runs_dir(run_id) / "release" / "summary" / "workspace"
        workspace.mkdir(parents=True, exist_ok=True)
        executor = BuilderContainerExecutor(
            config,
            run_id=run_id,
            story_key=SUMMARY_TASK,
            worktree=workspace,
            pack_snapshot=snapshot_pack(config.pack_path, config),
            policy_for=lambda _request: summary_policy(config),
            timeout_seconds=600,
        )
        proxy = ProxyAdminClient(config.env.llm_proxy_url, config.env.llm_proxy_admin_key)
        return OpenHandsAgentRunner(
            config,
            run_id,
            proxy,
            executor,
            BudgetTracker(sf, run_uuid, config.limits),
            on_event=database_event_sink(sf, EventContext(run_uuid, None)),
            timeout_seconds=600,
        )

    factory = ReleaseFactory(
        config=config,
        session_factory=sf,
        executor=SmokeExecutor(),
        checkpointer=InMemorySaver(),
        scripts=SCRIPTS,
        tmp_path=tmp_path,
        servers=servers,
        summary_runner=real_runner,
    )
    _graph, run_id, state = run_to_gate(factory, engine)
    pack = assert_at_gate_without_escalations(factory, engine, state, run_id)
    with Session(engine) as db:
        costs = [(c.role, c.model, float(c.cost_usd)) for c in db.scalars(select(Cost))]
    print(json.dumps({"run_id": run_id, "summary": pack["summary"], "costs": costs}, indent=2))
    assert pack["summary"]["available"] is True, pack["summary"]
    assert [c for c in costs if c[0] == ROLE]
