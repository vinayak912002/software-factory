"""Local stand-ins for the GitHub REST API and a notification webhook (E2-S4-T2, E2-S4-T3).

``fake_github()`` serves the issue, comment, and label endpoints PyGithub calls for one repository
on ``127.0.0.1`` with a random port, so the tests drive the real PyGithub client against
it. ``fake_webhook()`` records each POST. Both record every request.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

REPO = "acme/app"
TOKEN = "github_pat_test_0123456789"
#: The login comments posted through the API are written as (the token's account).
BOT = "factory-bot"


@dataclass
class Request:
    method: str
    path: str
    query: dict[str, list[str]]
    headers: dict[str, str]
    body: Any


@dataclass
class FakeGithubState:
    base_url: str = ""
    requests: list[Request] = field(default_factory=list)
    issues: list[dict[str, Any]] = field(default_factory=list)
    labels: list[dict[str, Any]] = field(default_factory=list)
    comments: dict[int, list[dict[str, Any]]] = field(default_factory=dict)
    #: ``created_at`` of comments posted through the API (GitHub's clock).
    clock: str = "2026-11-16T12:00:00Z"
    #: Answer the next request matching (method, path suffix) with this status, once each.
    fail: list[tuple[str, str, int]] = field(default_factory=list)

    def calls(self, method: str, suffix: str) -> list[Request]:
        return [r for r in self.requests if r.method == method and r.path.endswith(suffix)]

    def add_issue(
        self,
        title: str,
        *,
        state: str = "open",
        labels: list[str] | None = None,
        pull_request: bool = False,
    ) -> dict[str, Any]:
        number = len(self.issues) + 1
        issue: dict[str, Any] = {
            "id": 1000 + number,
            "number": number,
            "title": title,
            "body": "",
            "state": state,
            "url": f"{self.base_url}/repos/{REPO}/issues/{number}",
            "html_url": f"https://github.com/{REPO}/issues/{number}",
            "labels": [{"name": name} for name in (labels or [])],
            "assignees": [],
            "closed_at": None,
        }
        if pull_request:  # as GitHub lists a pull request among issues
            issue["pull_request"] = {"url": f"{self.base_url}/repos/{REPO}/pulls/{number}"}
            issue["html_url"] = f"https://github.com/{REPO}/pull/{number}"
        self.issues.append(issue)
        return issue

    def add_comment(self, number: int, author: str, body: str, created_at: str) -> dict[str, Any]:
        """A comment on issue ``number``; ``created_at`` as GitHub writes it (``...Z``)."""
        thread = self.comments.setdefault(number, [])
        comment = {
            "id": 5000 + sum(len(c) for c in self.comments.values()),
            "body": body,
            "user": {"login": author},
            "created_at": created_at,
            "url": f"{self.base_url}/repos/{REPO}/issues/comments/{len(thread)}",
        }
        thread.append(comment)
        return comment

    def close(self, number: int, closed_at: str) -> None:
        issue = self.issues[number - 1]
        issue["state"] = "closed"
        issue["closed_at"] = closed_at


def _server(handle: Callable[[BaseHTTPRequestHandler, str], None]) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # silence test output
            pass

        def do_GET(self) -> None:
            handle(self, "GET")

        def do_POST(self) -> None:
            handle(self, "POST")

    return ThreadingHTTPServer(("127.0.0.1", 0), Handler)


def _reply(handler: BaseHTTPRequestHandler, status: int, body: Any) -> None:
    raw = json.dumps(body).encode()
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(raw)))
    handler.end_headers()
    handler.wfile.write(raw)


def _read(handler: BaseHTTPRequestHandler, method: str) -> Request:
    parts = urlsplit(handler.path)
    length = int(handler.headers.get("Content-Length") or 0)
    raw = handler.rfile.read(length) if length else b""
    body: Any = json.loads(raw) if raw else None
    return Request(
        method, parts.path, parse_qs(parts.query), {k: v for k, v in handler.headers.items()}, body
    )


@contextmanager
def _serving(server: ThreadingHTTPServer) -> Iterator[str]:
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
    )
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


@contextmanager
def fake_github() -> Iterator[FakeGithubState]:
    """Start the fake GitHub API for :data:`REPO`; yields its state (``base_url`` set)."""
    state = FakeGithubState()
    base = f"/repos/{REPO}"

    def handle(handler: BaseHTTPRequestHandler, method: str) -> None:
        request = _read(handler, method)
        state.requests.append(request)
        for n, (m, suffix, status) in enumerate(state.fail):
            if m == method and request.path.endswith(suffix):
                del state.fail[n]
                _reply(handler, status, {"message": "failure"})
                return
        if request.headers.get("Authorization") != f"token {TOKEN}":
            _reply(handler, 401, {"message": "Bad credentials"})
            return
        path = request.path
        if (method, path) == ("GET", base):
            _reply(
                handler,
                200,
                {"id": 1, "name": "app", "full_name": REPO, "url": state.base_url + base},
            )
        elif (method, path) == ("GET", f"{base}/labels"):
            _reply(handler, 200, state.labels)
        elif (method, path) == ("POST", f"{base}/labels"):
            label = {**request.body, "url": f"{state.base_url}{base}/labels/{request.body['name']}"}
            state.labels.append(label)
            _reply(handler, 201, label)
        elif (method, path) == ("GET", f"{base}/issues"):
            wanted_state = request.query.get("state", ["open"])[0]
            wanted = set(request.query.get("labels", [""])[0].split(",")) - {""}
            found = [
                i
                for i in state.issues
                if (wanted_state == "all" or i["state"] == wanted_state)
                and wanted <= {label["name"] for label in i["labels"]}
            ]
            _reply(handler, 200, found)
        elif (method, path) == ("POST", f"{base}/issues"):
            body = request.body
            issue = state.add_issue(body["title"], labels=body.get("labels", []))
            issue["body"] = body.get("body", "")
            issue["assignees"] = [{"login": a} for a in body.get("assignees", [])]
            _reply(handler, 201, issue)
        elif (number := _issue_number(path, base)) is not None and number <= len(state.issues):
            if method == "GET" and not path.endswith("/comments"):
                _reply(handler, 200, state.issues[number - 1])
            elif method == "GET":
                _reply(handler, 200, state.comments.get(number, []))
            else:
                posted = state.add_comment(number, BOT, request.body["body"], state.clock)
                _reply(handler, 201, posted)
        else:
            _reply(handler, 404, {"message": "Not Found"})

    server = _server(handle)
    with _serving(server) as url:
        state.base_url = url
        yield state


def _issue_number(path: str, base: str) -> int | None:
    """``n`` from ``{base}/issues/n`` or ``{base}/issues/n/comments``."""
    rest = path.removeprefix(f"{base}/issues/").removesuffix("/comments")
    return int(rest) if rest != path and rest.isdigit() else None


@dataclass
class FakeWebhookState:
    url: str = ""
    requests: list[Request] = field(default_factory=list)
    status: int = 200


@contextmanager
def fake_webhook() -> Iterator[FakeWebhookState]:
    """Start a webhook that records POSTs; ``url`` carries a secret-looking path."""
    state = FakeWebhookState()

    def handle(handler: BaseHTTPRequestHandler, method: str) -> None:
        state.requests.append(_read(handler, method))
        _reply(handler, state.status, {"ok": state.status < 300})

    server = _server(handle)
    with _serving(server) as url:
        state.url = f"{url}/hooks/T000/B000/secret-hook-token"
        yield state
