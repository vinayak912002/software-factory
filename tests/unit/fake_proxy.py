"""Test doubles for agent sessions, including a stand-in for the proxy key API (decision 0017).

It serves ``POST /key/generate``, ``POST /key/delete`` and ``GET /key/info`` on
``127.0.0.1`` with a random port, checks the admin key, and records every request.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from pydantic import SecretStr

from factory.agents.openhands_runner import (
    ExecutionOutcome,
    ExecutionRequest,
    OpenHandsAgentRunner,
)
from factory.agents.proxy_keys import ProxyAdminClient
from factory.config import FactoryConfig, load_config
from factory.db.models import SessionStatus

TEMPLATE = Path(__file__).resolve().parents[2] / "factory.yaml.example"

ADMIN_KEY = "sk-admin-test"


@dataclass
class Recorded:
    method: str
    path: str
    query: dict[str, list[str]]
    authorization: str
    body: Any


@dataclass
class FakeProxyState:
    requests: list[Recorded] = field(default_factory=list)
    live_keys: dict[str, dict[str, Any]] = field(default_factory=dict)
    deleted_keys: list[str] = field(default_factory=list)
    #: Spend to report per raw key.
    spend: dict[str, float] = field(default_factory=dict)
    #: Answer this many requests with 503 before behaving normally.
    fail_next: int = 0
    issued: int = 0

    def calls(self, path: str) -> list[Recorded]:
        return [r for r in self.requests if r.path == path]


def _handler(state: FakeProxyState) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # silence test output
            pass

        def _reply(self, status: int, body: Any) -> None:
            raw = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _handle(self, method: str) -> None:
            parts = urlsplit(self.path)
            length = int(self.headers.get("Content-Length") or 0)
            body: Any = json.loads(self.rfile.read(length)) if length else {}
            state.requests.append(
                Recorded(
                    method,
                    parts.path,
                    parse_qs(parts.query),
                    self.headers.get("Authorization", ""),
                    body,
                )
            )
            if state.fail_next > 0:
                state.fail_next -= 1
                self._reply(503, {"error": "unavailable"})
                return
            if self.headers.get("Authorization") != f"Bearer {ADMIN_KEY}":
                self._reply(401, {"error": "bad admin key"})
                return
            if (method, parts.path) == ("POST", "/key/generate"):
                alias = body.get("key_alias")
                if alias and any(b.get("key_alias") == alias for b in state.live_keys.values()):
                    # LiteLLM's unique-alias rule (decision 0097).
                    message = f"Key with alias '{alias}' already exists."
                    self._reply(
                        400, {"error": {"message": message, "param": "key_alias", "code": "400"}}
                    )
                    return
                state.issued += 1
                key = f"sk-session-{state.issued}"
                state.live_keys[key] = body
                self._reply(200, {"key": key, "key_alias": alias})
            elif (method, parts.path) == ("POST", "/key/delete"):
                gone = list(body.get("keys", []))
                for alias in body.get("key_aliases", []):
                    gone += [k for k, b in state.live_keys.items() if b.get("key_alias") == alias]
                for key in gone:
                    state.live_keys.pop(key, None)
                    state.deleted_keys.append(key)
                self._reply(200, {"deleted_keys": gone})
            elif (method, parts.path) == ("GET", "/key/info"):
                wanted = parse_qs(parts.query).get("key", [""])[0]
                for key, spend in state.spend.items():
                    if hashlib.sha256(key.encode()).hexdigest() == wanted:
                        self._reply(200, {"key": wanted, "info": {"spend": spend}})
                        return
                self._reply(200, {"key": wanted, "info": {"spend": 0.0}})
            elif parts.path == "/v1/model/info":
                self._reply(200, {"data": []})
            else:
                self._reply(404, {"error": "not found"})

        def do_GET(self) -> None:
            self._handle("GET")

        def do_POST(self) -> None:
            self._handle("POST")

    return Handler


@contextmanager
def fake_proxy() -> Iterator[tuple[str, FakeProxyState]]:
    """Start the fake proxy; yields its base URL and its recorded state."""
    state = FakeProxyState()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(state))
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
    )
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", state
    finally:
        server.shutdown()
        server.server_close()


# --- runner doubles ---------------------------------------------------------------


class Budget:
    def __init__(self, task: float, run: float) -> None:
        self.task, self.run = task, run

    def task_remaining_usd(self, task_id: str) -> float:
        return self.task

    def run_remaining_usd(self) -> float:
        return self.run


class ScriptedExecutor:
    """Records requests; returns ``outcome``, raises ``error``, or blocks until released."""

    def __init__(
        self,
        proxy_base_url: str,
        outcome: ExecutionOutcome | None = None,
        error: Exception | None = None,
        block: bool = False,
    ) -> None:
        self.proxy_base_url = proxy_base_url
        self.outcome = outcome or ExecutionOutcome(status=SessionStatus.DONE)
        self.error = error
        self.release = threading.Event()
        self.block = block
        self.requests: list[ExecutionRequest] = []
        self.live_during_run: list[bool] = []
        self.state: FakeProxyState | None = None

    def bundle_path_for_agent(self, bundle_path: Path) -> str:
        return f"/bundle/{bundle_path.name}"

    def execute(self, request: ExecutionRequest) -> ExecutionOutcome:
        self.requests.append(request)
        if self.state is not None:
            self.live_during_run.append(
                request.llm.api_key.get_secret_value() in self.state.live_keys
            )
        if self.block:
            self.release.wait(10)
        if self.error is not None:
            raise self.error
        return self.outcome


def make_config(proxy_url: str) -> FactoryConfig:
    env = {
        "LLM_PROXY_URL": proxy_url,
        "LLM_PROXY_ADMIN_KEY": ADMIN_KEY,
        "DATABASE_URL": "postgresql+psycopg://factory:factory@localhost:5432/factory",
    }
    return load_config(TEMPLATE, environ=env)


def make_runner(
    url: str,
    executor: ScriptedExecutor,
    prompts: Path,
    budget: Budget | None = None,
    events: list[tuple[str, str, dict[str, Any]]] | None = None,
    timeout: float | None = None,
) -> OpenHandsAgentRunner:
    config = make_config(url)
    sink = events.append if events is not None else None
    return OpenHandsAgentRunner(
        config,
        "run1",
        ProxyAdminClient(url, SecretStr(ADMIN_KEY), attempts=1, sleep=lambda _: None),
        executor,
        budget or Budget(task=1.5, run=100.0),
        on_event=(lambda k, m, d: sink((k, m, d))) if sink else None,
        prompts_dir=prompts,
        timeout_seconds=timeout,
    )
