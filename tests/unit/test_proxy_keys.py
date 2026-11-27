"""Unit tests for proxy session keys (brief §7.17, decisions 0017, 0026).

The proxy admin API is mocked by a local HTTP server (``fake_proxy``), so the real HTTP
code runs. Runner-level tests check that each session's key carries the right spend limit
and model allow-list and is revoked on success, failure, and timeout.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fake_proxy import (
    ADMIN_KEY,
    Budget,
    FakeProxyState,
    ScriptedExecutor,
    fake_proxy,
    make_runner,
)
from pydantic import BaseModel, SecretStr

from factory.agents.openhands_runner import (
    BudgetExhaustedError,
    ExecutionOutcome,
)
from factory.agents.proxy_keys import (
    ProxyAdminClient,
    ProxyError,
    ProxyUnavailableError,
    SessionKey,
)
from factory.agents.runner import ModelSpec
from factory.config import FactoryConfig
from factory.db.models import Role, SessionStatus, StopCode

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = REPO_ROOT / "factory.yaml.example"


@pytest.fixture
def proxy() -> Iterator[tuple[str, FakeProxyState]]:
    with fake_proxy() as served:
        yield served


def _client(url: str, attempts: int = 3, sleeps: list[float] | None = None) -> ProxyAdminClient:
    recorded = sleeps if sleeps is not None else []
    return ProxyAdminClient(
        url, SecretStr(ADMIN_KEY), attempts=attempts, timeout_seconds=5, sleep=recorded.append
    )


# --- issue ------------------------------------------------------------------------


def test_issue_sends_spend_limit_models_ttl_and_alias(proxy: tuple[str, FakeProxyState]) -> None:
    url, state = proxy
    key = _client(url).issue_session_key(
        "factory/run1/T1/planner/1", 1.25, ["claude-sonnet-5-5"], 180, {"role": "planner"}
    )

    (call,) = state.calls("/key/generate")
    assert call.method == "POST"
    assert call.authorization == f"Bearer {ADMIN_KEY}"
    assert call.body == {
        "key_alias": "factory/run1/T1/planner/1",
        "models": ["claude-sonnet-5-5"],
        "max_budget": 1.25,
        "duration": "180m",
        "metadata": {"factory_session": "factory/run1/T1/planner/1", "role": "planner"},
    }
    assert key.key.get_secret_value() == "sk-session-1"
    assert key.budget_usd == 1.25
    assert key.models == ("claude-sonnet-5-5",)


def test_key_never_appears_in_repr(proxy: tuple[str, FakeProxyState]) -> None:
    url, _ = proxy
    client = _client(url)
    key = client.issue_session_key("s", 1.0, ["claude-haiku-5-5"], 10)
    assert "sk-session-1" not in repr(key)
    assert ADMIN_KEY not in repr(client)


@pytest.mark.parametrize(
    ("budget", "models", "ttl", "alias"),
    [
        (0.0, ["m"], 10, "s"),
        (-1.0, ["m"], 10, "s"),
        (1.0, [], 10, "s"),  # an empty list would allow every model
        (1.0, ["m"], 0, "s"),
        (1.0, ["m"], 10, ""),
        (1.0, ["m"], 10, "x" * 256),
    ],
)
def test_issue_rejects_bad_arguments_without_calling_the_proxy(
    proxy: tuple[str, FakeProxyState], budget: float, models: list[str], ttl: int, alias: str
) -> None:
    url, state = proxy
    with pytest.raises(ValueError):
        _client(url).issue_session_key(alias, budget, models, ttl)
    assert state.requests == []


# --- revoke and spend -------------------------------------------------------------


def test_revoke_deletes_the_key(proxy: tuple[str, FakeProxyState]) -> None:
    url, state = proxy
    client = _client(url)
    key = client.issue_session_key("s", 1.0, ["claude-haiku-5-5"], 10)
    client.revoke_session_key(key)
    (call,) = state.calls("/key/delete")
    assert call.body == {"keys": ["sk-session-1"]}
    assert state.live_keys == {}


def test_spend_is_looked_up_by_hash_not_raw_key(proxy: tuple[str, FakeProxyState]) -> None:
    url, state = proxy
    client = _client(url)
    key = client.issue_session_key("s", 1.0, ["claude-haiku-5-5"], 10)
    state.spend["sk-session-1"] = 0.0421
    assert client.key_spend(key) == pytest.approx(0.0421)
    (call,) = state.calls("/key/info")
    assert call.query == {"key": [hashlib.sha256(b"sk-session-1").hexdigest()]}
    assert all("sk-session-1" not in r.path for r in state.requests)


# --- proxy failures ---------------------------------------------------------------


def test_retries_5xx_with_backoff_then_succeeds(proxy: tuple[str, FakeProxyState]) -> None:
    url, state = proxy
    state.fail_next = 2
    sleeps: list[float] = []
    key = _client(url, attempts=3, sleeps=sleeps).issue_session_key("s", 1.0, ["m"], 10)
    assert key.key.get_secret_value() == "sk-session-1"
    assert len(state.calls("/key/generate")) == 3
    assert sleeps == [1.0, 2.0]


def test_gives_up_after_bounded_retries_with_stuck_permission(
    proxy: tuple[str, FakeProxyState],
) -> None:
    url, state = proxy
    state.fail_next = 10
    with pytest.raises(ProxyUnavailableError) as info:
        _client(url, attempts=3).issue_session_key("s", 1.0, ["m"], 10)
    assert info.value.stop_code == StopCode.PERMISSION
    assert len(state.calls("/key/generate")) == 3


def test_unreachable_proxy_raises_unavailable() -> None:
    with fake_proxy() as (url, _):
        pass  # server stopped: nothing listens on the port now
    with pytest.raises(ProxyUnavailableError):
        _client(url, attempts=1).issue_session_key("s", 1.0, ["m"], 10)


def test_client_error_is_not_retried(proxy: tuple[str, FakeProxyState]) -> None:
    url, state = proxy
    bad = ProxyAdminClient(url, SecretStr("sk-wrong"), attempts=3, sleep=lambda _: None)
    with pytest.raises(ProxyError) as info:
        bad.issue_session_key("s", 1.0, ["m"], 10)
    assert not isinstance(info.value, ProxyUnavailableError)
    assert len(state.calls("/key/generate")) == 1


# --- session_key context manager --------------------------------------------------


def test_context_manager_revokes_on_success(proxy: tuple[str, FakeProxyState]) -> None:
    url, state = proxy
    with _client(url).session_key("s", 1.0, ["m"], 10) as key:
        assert key.key.get_secret_value() in state.live_keys
    assert state.deleted_keys == ["sk-session-1"]


def test_context_manager_revokes_on_exception(proxy: tuple[str, FakeProxyState]) -> None:
    url, state = proxy
    with pytest.raises(RuntimeError, match="boom"), _client(url).session_key("s", 1.0, ["m"], 10):
        raise RuntimeError("boom")
    assert state.deleted_keys == ["sk-session-1"]


def test_failed_revoke_is_reported_not_raised_over_the_block_error(
    proxy: tuple[str, FakeProxyState],
) -> None:
    url, state = proxy
    reported: list[tuple[SessionKey, ProxyError]] = []
    client = _client(url, attempts=1)
    with (
        pytest.raises(RuntimeError, match="boom"),
        client.session_key(
            "s", 1.0, ["m"], 10, on_revoke_error=lambda k, e: reported.append((k, e))
        ),
    ):
        state.fail_next = 5  # the revoke will now fail
        raise RuntimeError("boom")
    assert len(reported) == 1
    assert reported[0][0].alias == "s"


# --- runner: one key per session --------------------------------------------------


@pytest.fixture
def prompts(tmp_path: Path) -> Path:
    for role in Role:
        (tmp_path / f"{role.value}.md").write_text(f"You are the {role.value}.", encoding="utf-8")
    return tmp_path


def _spec(config: FactoryConfig, role: Role) -> ModelSpec:
    return ModelSpec.for_role(config, role)


class Plan(BaseModel):
    steps: list[str]


def test_session_key_limits_spend_and_models_and_is_revoked_on_success(
    proxy: tuple[str, FakeProxyState], prompts: Path
) -> None:
    url, state = proxy
    executor = ScriptedExecutor(url)
    executor.state = state
    runner = make_runner(url, executor, prompts, Budget(task=1.5, run=100.0))
    spec = _spec(runner.config, Role.PLANNER)

    result = runner.run_session(Role.PLANNER, Path("b/T1.json"), "T1", spec, Plan)

    (generate,) = state.calls("/key/generate")
    assert generate.body["max_budget"] == 1.5
    assert generate.body["models"] == [spec.model] == ["claude-sonnet-5-5"]
    assert generate.body["duration"] == "180m"
    assert generate.body["key_alias"] == "factory/run1/T1/planner/1"
    assert executor.live_during_run == [True]
    assert state.deleted_keys == ["sk-session-1"]
    assert state.live_keys == {}
    assert result.status == SessionStatus.DONE


def test_spend_limit_is_capped_by_the_run_budget(
    proxy: tuple[str, FakeProxyState], prompts: Path
) -> None:
    url, state = proxy
    runner = make_runner(url, ScriptedExecutor(url), prompts, Budget(task=2.0, run=0.4))
    runner.run_session(
        Role.CRITIC, Path("b/T1.json"), "T1", _spec(runner.config, Role.CRITIC), None
    )
    (generate,) = state.calls("/key/generate")
    assert generate.body["max_budget"] == 0.4
    assert generate.body["models"] == ["claude-opus-5-5"]
    assert runner.executor.requests[0].max_budget_usd == 0.4  # type: ignore[attr-defined]


def test_no_budget_left_issues_no_key(proxy: tuple[str, FakeProxyState], prompts: Path) -> None:
    url, state = proxy
    runner = make_runner(url, ScriptedExecutor(url), prompts, Budget(task=0.0, run=50.0))
    with pytest.raises(BudgetExhaustedError) as info:
        runner.run_session(
            Role.IMPLEMENTER, Path("b/T1.json"), "T1", _spec(runner.config, Role.IMPLEMENTER), None
        )
    assert info.value.stop_code == StopCode.LIMIT
    assert state.requests == []


def test_key_revoked_on_failed_session(proxy: tuple[str, FakeProxyState], prompts: Path) -> None:
    url, state = proxy
    executor = ScriptedExecutor(
        url, ExecutionOutcome(status=SessionStatus.FAILED, error_code="LLMBadRequestError")
    )
    runner = make_runner(url, executor, prompts)
    result = runner.run_session(
        Role.RESEARCHER, Path("b/T1.json"), "T1", _spec(runner.config, Role.RESEARCHER), None
    )
    assert result.status == SessionStatus.FAILED
    assert state.deleted_keys == ["sk-session-1"]


def test_key_revoked_when_the_executor_raises(
    proxy: tuple[str, FakeProxyState], prompts: Path
) -> None:
    url, state = proxy
    runner = make_runner(url, ScriptedExecutor(url, error=RuntimeError("container died")), prompts)
    with pytest.raises(RuntimeError, match="container died"):
        runner.run_session(Role.FIX, Path("b/T1.json"), "T1", _spec(runner.config, Role.FIX), None)
    assert state.deleted_keys == ["sk-session-1"]


def test_key_revoked_on_timeout(proxy: tuple[str, FakeProxyState], prompts: Path) -> None:
    url, state = proxy
    executor = ScriptedExecutor(url, block=True)
    events: list[tuple[str, str, dict[str, Any]]] = []
    runner = make_runner(url, executor, prompts, events=events, timeout=0.3)
    state.spend["sk-session-1"] = 0.07
    try:
        result = runner.run_session(
            Role.IMPLEMENTER, Path("b/T1.json"), "T1", _spec(runner.config, Role.IMPLEMENTER), None
        )
    finally:
        executor.release.set()
    assert result.status == SessionStatus.STOPPED
    assert result.cost_usd == pytest.approx(0.07)  # the proxy's spend, the only number left
    assert result.proxy_cost_usd == pytest.approx(0.07)
    assert state.deleted_keys == ["sk-session-1"]
    assert [kind for kind, _, _ in events] == ["session_timeout"]


def test_each_attempt_gets_a_new_key(proxy: tuple[str, FakeProxyState], prompts: Path) -> None:
    url, state = proxy
    runner = make_runner(url, ScriptedExecutor(url), prompts)
    spec = _spec(runner.config, Role.IMPLEMENTER)
    for _ in range(2):
        runner.run_session(Role.IMPLEMENTER, Path("b/T1.json"), "T1", spec, None)
    aliases = [c.body["key_alias"] for c in state.calls("/key/generate")]
    assert aliases == ["factory/run1/T1/implementer/1", "factory/run1/T1/implementer/2"]
    assert state.deleted_keys == ["sk-session-1", "sk-session-2"]


def test_a_stale_alias_from_a_killed_session_is_deleted_and_reissued(
    proxy: tuple[str, FakeProxyState],
) -> None:
    """Decision 0097: a session killed before it revoked its key left the alias behind."""
    url, state = proxy
    client = _client(url)
    alias = "factory/run-1/S-1/T-1/critic/1"
    stale = client.issue_session_key(alias, 1.0, ["claude-haiku-5-5"], 30)
    fresh = client.issue_session_key(alias, 1.0, ["claude-haiku-5-5"], 30)
    assert fresh.key.get_secret_value() != stale.key.get_secret_value()
    assert state.deleted_keys == [stale.key.get_secret_value()]
    [delete] = state.calls("/key/delete")
    assert delete.body == {"key_aliases": [alias]}
    assert list(state.live_keys) == [fresh.key.get_secret_value()]


def test_other_client_errors_still_raise(proxy: tuple[str, FakeProxyState]) -> None:
    url, _state = proxy
    bad = ProxyAdminClient(url, SecretStr("sk-wrong"), attempts=1)
    with pytest.raises(ProxyError, match="401"):
        bad.issue_session_key("factory/x", 1.0, ["claude-haiku-5-5"], 30)
