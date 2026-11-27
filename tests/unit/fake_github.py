"""Local stand-ins for the GitHub REST API and a notification webhook (E2-S4-T2, E2-S4-T3).

``fake_github()`` serves the issue, comment, label, and pull request endpoints (E3-S7-T2)
PyGithub calls for one repository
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
    #: Pull requests share the issue numbers, as on GitHub.
    pulls: list[dict[str, Any]] = field(default_factory=list)
    #: Called with the pull request on a merge; returns the merge commit's SHA.
    on_merge: Callable[[dict[str, Any]], str] | None = None
    #: Branch names ``GET /branches/<name>`` finds (decision 0096); empty = a new repo.
    branches: set[str] = field(default_factory=lambda: {"main"})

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

    def add_pull(
        self, title: str, *, head: str, base: str, body: str = "", state: str = "open"
    ) -> dict[str, Any]:
        """A pull request from ``head`` into ``base`` (also listed as an issue)."""
        issue = self.add_issue(title, state=state, pull_request=True)
        number = issue["number"]
        pull: dict[str, Any] = {
            "id": 3000 + number,
            "number": number,
            "title": title,
            "body": body,
            "state": state,
            "merged": False,
            "merge_commit_sha": None,
            "url": f"{self.base_url}/repos/{REPO}/pulls/{number}",
            "html_url": f"https://github.com/{REPO}/pull/{number}",
            "head": {"ref": head, "label": f"{REPO.split('/')[0]}:{head}"},
            "base": {"ref": base},
        }
        self.pulls.append(pull)
        return pull

    def pull(self, number: int) -> dict[str, Any] | None:
        return next((p for p in self.pulls if p["number"] == number), None)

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

        def do_PUT(self) -> None:
            handle(self, "PUT")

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
        elif method == "GET" and path.startswith(f"{base}/branches/"):
            name = path.removeprefix(f"{base}/branches/")
            if name in state.branches:
                _reply(handler, 200, {"name": name, "commit": {"sha": "0" * 40}})
            else:
                _reply(handler, 404, {"message": "Branch not found"})
        elif (method, path) == ("GET", f"{base}/pulls"):
            wanted_state = request.query.get("state", ["open"])[0]
            head = request.query.get("head", [""])[0]
            wanted_base = request.query.get("base", [""])[0]
            found = [
                p
                for p in state.pulls
                if (wanted_state == "all" or p["state"] == wanted_state)
                and (not head or p["head"]["label"] == head)
                and (not wanted_base or p["base"]["ref"] == wanted_base)
            ]
            _reply(handler, 200, found)
        elif (method, path) == ("POST", f"{base}/pulls"):
            body = request.body
            created = state.add_pull(
                body["title"], head=body["head"], base=body["base"], body=body.get("body", "")
            )
            _reply(handler, 201, created)
        elif (number := _pull_number(path, base)) is not None and state.pull(number):
            pull = state.pull(number)
            assert pull is not None
            if method == "GET" and not path.endswith("/merge"):
                _reply(handler, 200, pull)
            elif method == "PUT" and path.endswith("/merge"):
                if pull["merged"]:
                    _reply(handler, 405, {"message": "Pull Request is not mergeable"})
                    return
                sha = state.on_merge(pull) if state.on_merge else "f" * 40
                pull.update(merged=True, state="closed", merge_commit_sha=sha)
                state.issues[number - 1]["state"] = "closed"
                _reply(handler, 200, {"sha": sha, "merged": True, "message": "merged"})
            else:
                _reply(handler, 404, {"message": "Not Found"})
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


def _pull_number(path: str, base: str) -> int | None:
    """``n`` from ``{base}/pulls/n`` or ``{base}/pulls/n/merge``."""
    rest = path.removeprefix(f"{base}/pulls/").removesuffix("/merge")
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
