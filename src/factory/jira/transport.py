"""Jira transports: how the factory gets Jira Cloud REST v3 responses (§7.14, decision 0010).

The MVP has only :class:`ReplayTransport`, which serves a recording
(``factory-jira-recording/1``). A live HTTP transport would implement the same
:class:`JiraTransport` interface, so the parsing code in ``plan_loader`` does not change.

A recording folder holds ``recording.json`` and one file per response body::

    {
      "format": "factory-jira-recording/1",
      "baseUrl": "https://example.atlassian.net", "apiVersion": "3",
      "exchanges": [
        {"method": "GET", "path": "/rest/api/3/field", "query": {},
         "status": 200, "body": "field.json"}
      ]
    }

The replay transport answers only a request whose method, path, and query (decoded
values, compared as a whole) match one recorded exchange exactly. Anything else fails.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

RECORDING_FORMAT = "factory-jira-recording/1"
RECORDING_INDEX = "recording.json"


class JiraTransportError(Exception):
    """A request could not be served: no matching exchange, a bad recording, or a non-2xx."""


class JiraTransport(Protocol):
    """Sends one Jira REST request and returns the parsed JSON body."""

    def request(self, method: str, path: str, query: Mapping[str, str]) -> Any:
        """Return the JSON body of a 2xx response. Raise :class:`JiraTransportError` otherwise."""
        ...


class RecordedExchange(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    method: str = Field(min_length=1)
    path: str = Field(min_length=1)
    query: dict[str, str] = Field(default_factory=dict)
    status: int
    body: str = Field(min_length=1)


class Recording(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    format: str
    exchanges: list[RecordedExchange]


def _describe(method: str, path: str, query: Mapping[str, str]) -> str:
    q = "&".join(f"{k}={v}" for k, v in query.items())
    return f"{method} {path}" + (f"?{q}" if q else "")


class ReplayTransport:
    """Serves the exchanges recorded in ``<recording_dir>/recording.json``.

    The index is read and checked when the transport is created. A body file is read only
    when its exchange is requested.
    """

    def __init__(self, recording_dir: Path) -> None:
        self.recording_dir = Path(recording_dir)
        index_path = self.recording_dir / RECORDING_INDEX
        try:
            raw = json.loads(index_path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise JiraTransportError(f"No {RECORDING_INDEX} in {self.recording_dir}") from exc
        except (OSError, json.JSONDecodeError) as exc:
            raise JiraTransportError(f"Cannot read {index_path}: {exc}") from exc
        try:
            recording = Recording.model_validate(raw)
        except ValidationError as exc:
            raise JiraTransportError(f"Invalid {index_path}: {exc}") from exc
        if recording.format != RECORDING_FORMAT:
            raise JiraTransportError(
                f"{index_path}: format is {recording.format!r}, expected {RECORDING_FORMAT!r}"
            )
        problems: list[str] = []
        self._exchanges: dict[tuple[str, str, frozenset[tuple[str, str]]], RecordedExchange] = {}
        for ex in recording.exchanges:
            key = (ex.method.upper(), ex.path, frozenset(ex.query.items()))
            if key in self._exchanges:
                problems.append(
                    f"exchange recorded twice: {_describe(ex.method, ex.path, ex.query)}"
                )
            body = PurePosixPath(ex.body)
            if body.is_absolute() or ".." in body.parts or "\\" in ex.body or ":" in ex.body:
                problems.append(f"body file {ex.body!r} is not a plain path inside the recording")
            self._exchanges[key] = ex
        if problems:
            raise JiraTransportError(f"Invalid {index_path}: " + "; ".join(problems))

    def request(self, method: str, path: str, query: Mapping[str, str]) -> Any:
        key = (method.upper(), path, frozenset(query.items()))
        ex = self._exchanges.get(key)
        if ex is None:
            raise JiraTransportError(
                f"No recorded exchange for {_describe(method, path, query)} "
                f"in {self.recording_dir / RECORDING_INDEX}"
            )
        if not 200 <= ex.status < 300:
            raise JiraTransportError(
                f"{_describe(method, path, query)} returned status {ex.status} (recorded)"
            )
        body_path = self.recording_dir / ex.body
        try:
            return json.loads(body_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise JiraTransportError(f"Cannot read body {body_path}: {exc}") from exc
