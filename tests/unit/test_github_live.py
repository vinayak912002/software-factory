"""Live GitHub issues and notifications (E2-S4-T2), against local stand-ins.

The real PyGithub client talks to ``fake_github`` over HTTP, so the requests checked here
are the ones PyGithub sends to GitHub.
"""

from __future__ import annotations

import json
import socket
from pathlib import Path
from typing import Any

import pytest
import yaml
from fake_github import REPO, TOKEN, FakeGithubState, fake_github, fake_webhook
from github.Repository import Repository
from pydantic import SecretStr
from test_github_dry_run import ENV, NOW, RUN, approval_spec, release_spec, retry_spec

from factory.config import FactoryConfig, load_config
from factory.db.models import StopCode
from factory.escalation.github_issues import (
    ESCALATION_LABEL,
    LABELS,
    PLAN_APPROVAL_LABEL,
    RELEASE_LABEL,
    GithubUnavailableError,
    create_escalation_issue,
    create_plan_approval_issue,
    create_release_issue,
    escalation_body,
    escalation_title,
    github_retry,
    open_repo,
    plan_approval_title,
    release_title,
    repo_full_name,
)
from factory.escalation.notify import (
    NotificationError,
    issue_message,
    notify_owner,
    send_notification,
)
from factory.escalation.stop_codes import from_error

TEMPLATE = Path(__file__).resolve().parents[2] / "factory.yaml.example"


def make_config(
    tmp_path: Path,
    *,
    dry_run: bool = False,
    app_repo: str = REPO,
    env: dict[str, str] | None = None,
) -> FactoryConfig:
    data = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))
    data["workspace_root"] = str(tmp_path / "ws")
    data["pack_path"] = str(tmp_path / "pack")
    data["app_repo"] = app_repo
    data["escalation"]["owner"] = "owner-gh"
    data["escalation"]["release_approver"] = "approver-gh"
    data["github"] = {"dry_run": dry_run}
    path = tmp_path / "factory.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return load_config(path, environ={**ENV, "GITHUB_TOKEN": TOKEN} if env is None else env)


@pytest.fixture
def config(tmp_path: Path) -> FactoryConfig:
    return make_config(tmp_path)


@pytest.fixture
def gh() -> Any:
    with fake_github() as state:
        yield state


def repo_for(config: FactoryConfig, gh: FakeGithubState, retry: Any = 0) -> Repository:
    return open_repo(config, base_url=gh.base_url, retry=retry, throttle=False)


def read(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


# --- creating the issue ---------------------------------------------------------------


def test_live_escalation_issue_is_created_labeled_and_assigned(
    config: FactoryConfig, gh: FakeGithubState
) -> None:
    spec = retry_spec()
    path = create_escalation_issue(spec, config, now=NOW, repo=repo_for(config, gh))

    posts = gh.calls("POST", f"/repos/{REPO}/issues")
    assert len(posts) == 1
    sent = posts[0].body
    assert sent["title"] == escalation_title(spec)
    assert sent["body"] == escalation_body(spec, "owner-gh")
    assert sent["labels"] == [ESCALATION_LABEL] == ["factory-escalation"]
    assert sent["assignees"] == ["owner-gh"]
    assert posts[0].headers["Authorization"] == f"token {TOKEN}"
    # Search, label check, label create, issue create; the lazy repo is never fetched.
    assert [(r.method, r.path.removeprefix(f"/repos/{REPO}")) for r in gh.requests] == [
        ("GET", "/issues"),
        ("GET", "/labels"),
        ("POST", "/labels"),
        ("POST", "/issues"),
    ]

    # The local file records the live issue; issue_ref is this path in both modes.
    assert path == config.runs_dir(RUN) / "github" / "issues" / f"{spec.escalation_id}.json"
    data = read(path)
    assert data["github"] == {
        "repo": REPO,
        "number": 1,
        "url": f"https://github.com/{REPO}/issues/1",
    }
    assert data["kind"] == "escalation"
    assert data["labels"] == ["factory-escalation"]
    assert data["assignees"] == ["owner-gh"]
    assert data["state"] == "open"
    assert data["spec"]["stop_code"] == "STUCK-RETRY-LIMIT"
    assert TOKEN not in path.read_text(encoding="utf-8")


def test_missing_label_is_created_once_with_colour_and_description(
    config: FactoryConfig, gh: FakeGithubState
) -> None:
    create_escalation_issue(retry_spec(), config, now=NOW, repo=repo_for(config, gh))
    made = gh.calls("POST", f"/repos/{REPO}/labels")
    assert [r.body for r in made] == [
        {
            "name": "factory-escalation",
            "color": "d93f0b",
            "description": "The software factory stopped and needs the owner's answer",
        }
    ]
    # The label is made before the issue that carries it.
    order = [(r.method, r.path.rsplit("/", 1)[-1]) for r in gh.requests]
    assert order.index(("POST", "labels")) < order.index(("POST", "issues"))


def test_existing_label_is_not_created_again(config: FactoryConfig, gh: FakeGithubState) -> None:
    gh.labels.append({"name": "factory-escalation", "color": "000000"})
    create_escalation_issue(retry_spec(), config, now=NOW, repo=repo_for(config, gh))
    assert gh.calls("POST", "/labels") == []
    assert len(gh.calls("POST", "/issues")) == 1


def test_three_labels_are_defined() -> None:
    assert set(LABELS) == {"factory-escalation", "factory-plan-approval", "factory-release"}
    for color, description in LABELS.values():
        assert len(color) == 6 and int(color, 16) >= 0
        assert description


def test_plan_approval_issue_live(config: FactoryConfig, gh: FakeGithubState) -> None:
    spec = approval_spec()
    path = create_plan_approval_issue(spec, config, now=NOW, repo=repo_for(config, gh))
    sent = gh.calls("POST", "/issues")[0].body
    assert sent["title"] == plan_approval_title(spec)
    assert sent["labels"] == [PLAN_APPROVAL_LABEL] == ["factory-plan-approval"]
    assert sent["assignees"] == ["owner-gh"]
    assert path.name == "PROJ-3.plan-1.json"
    assert read(path)["github"]["number"] == 1


def test_release_issue_live_goes_to_release_approver(
    config: FactoryConfig, gh: FakeGithubState
) -> None:
    spec = release_spec()
    path = create_release_issue(spec, config, now=NOW, repo=repo_for(config, gh))
    sent = gh.calls("POST", "/issues")[0].body
    assert sent["title"] == release_title(spec)
    assert sent["labels"] == [RELEASE_LABEL] == ["factory-release"]
    assert sent["assignees"] == ["approver-gh"]
    assert read(path)["github"]["url"] == f"https://github.com/{REPO}/issues/1"


# --- idempotency ----------------------------------------------------------------------


def test_second_call_opens_nothing_and_calls_nothing(
    config: FactoryConfig, gh: FakeGithubState
) -> None:
    repo = repo_for(config, gh)
    first = create_escalation_issue(retry_spec(), config, now=NOW, repo=repo)
    before = first.read_bytes()
    count = len(gh.requests)
    second = create_escalation_issue(retry_spec(), config, now=NOW, repo=repo)
    assert second == first
    assert second.read_bytes() == before
    assert len(gh.requests) == count
    assert len(gh.issues) == 1


def test_open_issue_with_same_title_is_reused(config: FactoryConfig, gh: FakeGithubState) -> None:
    """No local file (e.g. a crash after creation): the search by title finds the issue."""
    spec = retry_spec()
    gh.add_issue("unrelated", labels=[ESCALATION_LABEL])
    gh.add_issue(escalation_title(spec), labels=[ESCALATION_LABEL])
    path = create_escalation_issue(spec, config, now=NOW, repo=repo_for(config, gh))

    # One request only: the search. No per-issue GET (PyGithub's lazy completion).
    assert [(r.method, r.path) for r in gh.requests] == [("GET", f"/repos/{REPO}/issues")]
    search = gh.calls("GET", f"/repos/{REPO}/issues")
    assert search[0].query["state"] == ["open"]
    assert search[0].query["labels"] == ["factory-escalation"]
    assert read(path)["github"]["number"] == 2


def test_pull_request_or_closed_issue_with_same_title_is_not_reused(
    config: FactoryConfig, gh: FakeGithubState
) -> None:
    spec = retry_spec()
    gh.add_issue(escalation_title(spec), labels=[ESCALATION_LABEL], pull_request=True)
    gh.add_issue(escalation_title(spec), labels=[ESCALATION_LABEL], state="closed")
    path = create_escalation_issue(spec, config, now=NOW, repo=repo_for(config, gh))
    assert len(gh.calls("POST", "/issues")) == 1
    assert read(path)["github"]["number"] == 3


def test_two_escalations_open_two_issues(config: FactoryConfig, gh: FakeGithubState) -> None:
    repo = repo_for(config, gh)
    one = retry_spec()
    two = one.model_copy(update={"escalation_id": "00000000-0000-4000-8000-000000000002"})
    paths = {create_escalation_issue(s, config, now=NOW, repo=repo) for s in (one, two)}
    assert len(paths) == 2
    assert len(gh.calls("POST", "/issues")) == 2


def test_dry_run_never_calls_github(tmp_path: Path, gh: FakeGithubState) -> None:
    dry = make_config(tmp_path, dry_run=True)
    (tmp_path / "x").mkdir()
    live_repo = open_repo(
        make_config(tmp_path / "x"), base_url=gh.base_url, retry=0, throttle=False
    )
    path = create_escalation_issue(retry_spec(), dry, now=NOW, repo=live_repo)
    assert gh.requests == []
    assert "github" not in read(path)


# --- failures -------------------------------------------------------------------------


def test_bad_token_is_stuck_permission_and_writes_nothing(tmp_path: Path) -> None:
    config = make_config(tmp_path, env={**ENV, "GITHUB_TOKEN": "wrong-token"})
    with fake_github() as gh:
        repo = open_repo(config, base_url=gh.base_url, retry=0, throttle=False)
        with pytest.raises(GithubUnavailableError, match="HTTP 401") as caught:
            create_escalation_issue(retry_spec(), config, now=NOW, repo=repo)
    assert "wrong-token" not in str(caught.value)
    assert caught.value.stop_code is StopCode.PERMISSION
    signal = from_error(caught.value)
    assert signal is not None and signal.code is StopCode.PERMISSION
    assert not (config.runs_dir(RUN) / "github").exists()


def test_failed_create_writes_no_file_and_a_rerun_creates_it(
    config: FactoryConfig, gh: FakeGithubState
) -> None:
    gh.fail.append(("POST", "/issues", 502))
    repo = repo_for(config, gh)
    with pytest.raises(GithubUnavailableError, match="HTTP 502"):
        create_escalation_issue(retry_spec(), config, now=NOW, repo=repo)
    assert not (config.runs_dir(RUN) / "github").exists()
    path = create_escalation_issue(retry_spec(), config, now=NOW, repo=repo)
    assert read(path)["github"]["number"] == 1
    assert len(gh.issues) == 1


def test_post_is_never_retried_but_get_is(config: FactoryConfig, gh: FakeGithubState) -> None:
    retry = github_retry()
    methods = retry.allowed_methods
    assert methods is not None
    assert "POST" not in methods
    assert "GET" in methods
    assert retry.total == 3
    fast = retry.new(backoff_factor=0)
    gh.fail.append(("GET", "/issues", 503))
    gh.fail.append(("POST", "/issues", 502))
    repo = repo_for(config, gh, retry=fast)
    with pytest.raises(GithubUnavailableError, match="HTTP 502"):
        create_escalation_issue(retry_spec(), config, now=NOW, repo=repo)
    assert len(gh.calls("GET", f"/repos/{REPO}/issues")) == 2  # retried after the 503
    assert len(gh.calls("POST", "/issues")) == 1  # not retried: no second issue
    assert gh.issues == []


def test_unreachable_github_is_stuck_permission(config: FactoryConfig) -> None:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    repo = open_repo(config, base_url=f"http://127.0.0.1:{port}", retry=0)
    with pytest.raises(GithubUnavailableError, match="failed") as caught:
        create_escalation_issue(retry_spec(), config, now=NOW, repo=repo)
    assert TOKEN not in str(caught.value)


def test_live_mode_needs_a_token(tmp_path: Path) -> None:
    # load_config requires GITHUB_TOKEN in live mode; a config built another way is refused too.
    config = make_config(tmp_path)
    no_token = config.model_copy(
        update={"env": config.env.model_copy(update={"github_token": SecretStr("")})}
    )
    with pytest.raises(GithubUnavailableError, match="GITHUB_TOKEN"):
        create_escalation_issue(retry_spec(), no_token, now=NOW)
    assert not (config.runs_dir(RUN) / "github").exists()


@pytest.mark.parametrize(
    ("app_repo", "name"),
    [
        ("acme/app", "acme/app"),
        ("  acme/app.rs ", "acme/app.rs"),
        ("https://github.com/acme/app", "acme/app"),
        ("https://github.com/acme/app.git", "acme/app"),
        ("git@github.com:acme/app.git", "acme/app"),
    ],
)
def test_repo_full_name(app_repo: str, name: str) -> None:
    assert repo_full_name(app_repo) == name


@pytest.mark.parametrize(
    "app_repo",
    [
        "D:/repos/app",
        "/srv/app",
        "https://gitlab.com/acme/app",
        "acme",
        "acme/app/extra",
        "acme/..",
        "-acme/app",
    ],
)
def test_repo_full_name_refuses_non_github(app_repo: str) -> None:
    with pytest.raises(GithubUnavailableError, match="not a GitHub repository"):
        repo_full_name(app_repo)


def test_open_repo_uses_the_app_repo(config: FactoryConfig) -> None:
    assert open_repo(config).full_name == REPO


# --- notifications --------------------------------------------------------------------


def test_send_notification_posts_json() -> None:
    with fake_webhook() as hook:
        send_notification(hook.url, "factory stopped: ünïcode ok")
        send_notification(SecretStr(hook.url), "second")
    assert len(hook.requests) == 2
    first = hook.requests[0]
    assert first.method == "POST"
    assert first.path == "/hooks/T000/B000/secret-hook-token"
    assert first.headers["Content-Type"].startswith("application/json")
    assert first.body == {"text": "factory stopped: ünïcode ok"}
    assert hook.requests[1].body == {"text": "second"}


@pytest.mark.parametrize("status", [400, 404, 500])
def test_webhook_error_raises_without_the_url(status: int) -> None:
    with fake_webhook() as hook:
        hook.status = status
        with pytest.raises(NotificationError, match=f"HTTP {status}") as caught:
            send_notification(hook.url, "hello")
    assert "secret-hook-token" not in str(caught.value)
    assert caught.value.__cause__ is None and caught.value.__suppress_context__


def test_unreachable_webhook_raises_without_the_url() -> None:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}/hooks/secret-hook-token"
    with pytest.raises(NotificationError, match="could not be reached") as caught:
        send_notification(url, "hello", timeout=2)
    assert "secret-hook-token" not in str(caught.value)


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://host/x", "not a url", ""])
def test_webhook_url_must_be_http(url: str) -> None:
    with pytest.raises(NotificationError, match="http"):
        send_notification(url, "hello")


def test_blank_message_is_refused() -> None:
    with fake_webhook() as hook, pytest.raises(NotificationError, match="message"):
        send_notification(hook.url, "  ")
    assert hook.requests == []


def test_notify_owner_without_webhook_sends_nothing(config: FactoryConfig) -> None:
    assert config.env.notify_webhook_url is None
    assert notify_owner(config, "hello") is False


def test_issue_created_then_owner_notified_once(tmp_path: Path, gh: FakeGithubState) -> None:
    with fake_webhook() as hook:
        config = make_config(
            tmp_path, env={**ENV, "GITHUB_TOKEN": TOKEN, "NOTIFY_WEBHOOK_URL": hook.url}
        )
        spec = retry_spec()
        path = create_escalation_issue(spec, config, now=NOW, repo=repo_for(config, gh))
        assert notify_owner(config, issue_message(path)) is True
    assert len(hook.requests) == 1
    text = hook.requests[0].body["text"]
    assert text == (
        f"[factory-escalation] {escalation_title(spec)}\n"
        f"Answer needed from owner-gh: https://github.com/{REPO}/issues/1"
    )


def test_issue_message_in_dry_run_names_the_file(tmp_path: Path) -> None:
    config = make_config(tmp_path, dry_run=True)
    path = create_release_issue(release_spec(), config, now=NOW)
    text = issue_message(path)
    assert text.startswith(f"[factory-release] {release_title(release_spec())}\n")
    assert text.endswith(f"Answer needed from approver-gh: dry-run file {path}")
