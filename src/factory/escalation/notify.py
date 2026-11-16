"""Notifications when the factory opens an issue (brief §7.10 step 3, decision 0053).

:func:`send_notification` posts ``{"text": <message>}`` as JSON to a webhook, the shape
Slack-style incoming webhooks accept. :func:`notify_owner` sends to ``NOTIFY_WEBHOOK_URL``
and does nothing when it is not set. :func:`issue_message` builds the text from an
issue's local file (:mod:`factory.escalation.github_issues`), which exists in both dry-run
and live mode; a live issue's message carries its GitHub URL.

The webhook URL is a secret (it holds the hook's token), so no error message names it.
Which caller sends, and when, is the escalation flow's (E2-S4-T4, decision 0051).
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from pydantic import SecretStr

from factory.config import FactoryConfig

#: Seconds to wait for the webhook.
NOTIFY_TIMEOUT_SECONDS = 10.0


class NotificationError(Exception):
    """The webhook refused the message or could not be reached. Never names the URL."""


def _url(webhook_url: str | SecretStr) -> str:
    url = webhook_url.get_secret_value() if isinstance(webhook_url, SecretStr) else webhook_url
    parts = urlsplit(url.strip())
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        raise NotificationError("the notification webhook URL must be http(s)://host/...")
    return url.strip()


def send_notification(
    webhook_url: str | SecretStr,
    message: str,
    *,
    timeout: float = NOTIFY_TIMEOUT_SECONDS,
) -> None:
    """POST ``{"text": message}`` to the webhook; raise :class:`NotificationError` on failure.

    Any 2xx answer is success. There is no retry: a caller that must not lose the message
    records that it was not sent.
    """
    if not message.strip():
        raise NotificationError("a notification needs a message")
    url = _url(webhook_url)
    data = json.dumps({"text": message}, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = response.status
    except urllib.error.HTTPError as exc:
        raise NotificationError(f"the notification webhook answered HTTP {exc.code}") from None
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        name = type(reason).__name__ if isinstance(reason, BaseException) else type(exc).__name__
        raise NotificationError(f"the notification webhook could not be reached: {name}") from None
    if not 200 <= status < 300:
        raise NotificationError(f"the notification webhook answered HTTP {status}")


def notify_owner(config: FactoryConfig, message: str) -> bool:
    """Send ``message`` to ``NOTIFY_WEBHOOK_URL``; ``False`` (nothing sent) when it is unset."""
    webhook = config.env.notify_webhook_url
    if webhook is None or not webhook.get_secret_value().strip():
        return False
    send_notification(webhook, message)
    return True


def issue_message(issue_path: Path) -> str:
    """The notification text for an issue, read from its local file.

    Names the issue's label, title, and who must answer, then the GitHub URL in live mode
    or the file's path in dry-run mode.
    """
    data: dict[str, Any] = json.loads(issue_path.read_text(encoding="utf-8"))
    github = data.get("github")
    where = github["url"] if isinstance(github, dict) else f"dry-run file {issue_path}"
    labels = ", ".join(data["labels"])
    assignees = ", ".join(data["assignees"])
    return f"[{labels}] {data['title']}\nAnswer needed from {assignees}: {where}"


__all__ = [
    "NOTIFY_TIMEOUT_SECONDS",
    "NotificationError",
    "issue_message",
    "notify_owner",
    "send_notification",
]
