"""Short-lived, spend-limited LLM proxy session keys (brief §7.17, decisions 0007, 0017, 0026).

The orchestrator holds ``LLM_PROXY_ADMIN_KEY`` and uses the LiteLLM proxy's admin API to
issue one key per agent session and revoke it when the session ends. API (LiteLLM
1.108.8, checked against the running image's ``/openapi.json``):

- ``POST /key/generate`` with ``models``, ``max_budget``, ``duration``, ``key_alias``,
  ``metadata``; the response's ``key`` is the new key.
- ``POST /key/delete`` with ``{"keys": [<key>]}``.
- ``GET /key/info?key=<sha256 of the key>``; ``info.spend`` is USD spent on the key.

Only the standard library is used for HTTP, so no dependency is added (brief rule 1.5).
Keys are :class:`~pydantic.SecretStr` and never appear in reprs, logs, or URLs.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pydantic import SecretStr

from factory.db.models import StopCode

#: Longest ``key_alias`` the proxy accepts (decision 0017).
MAX_ALIAS_LENGTH = 255


class ProxyError(Exception):
    """The proxy admin API refused a request or answered with something unexpected."""


class ProxyUnavailableError(ProxyError):
    """The proxy could not be reached after bounded retries (§7.17: escalate, never bypass)."""

    stop_code = StopCode.PERMISSION


@dataclass(frozen=True)
class SessionKey:
    """One issued session key. ``key`` is secret; ``alias`` is safe to log."""

    key: SecretStr = field(repr=False)
    alias: str
    budget_usd: float
    models: tuple[str, ...]
    ttl_minutes: int

    @property
    def key_hash(self) -> str:
        """SHA-256 of the key, which ``/key/info`` takes so the raw key stays out of URLs."""
        return hashlib.sha256(self.key.get_secret_value().encode()).hexdigest()


@dataclass(frozen=True)
class _Response:
    status: int
    body: Any


class ProxyAdminClient:
    """Client for the proxy's key admin API, with bounded retry on connection errors and 5xx.

    ``sleep`` is injectable so tests do not wait for backoff.
    """

    def __init__(
        self,
        base_url: str,
        admin_key: SecretStr,
        *,
        timeout_seconds: float = 10.0,
        attempts: int = 3,
        backoff_seconds: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if attempts < 1:
            raise ValueError("attempts must be at least 1")
        self.base_url = base_url.rstrip("/")
        self._admin_key = admin_key
        self._timeout = timeout_seconds
        self._attempts = attempts
        self._backoff = backoff_seconds
        self._sleep = sleep

    def __repr__(self) -> str:
        return f"ProxyAdminClient(base_url={self.base_url!r})"

    # --- HTTP -------------------------------------------------------------------------

    def _request(
        self,
        method: str,
        path: str,
        body: Mapping[str, Any] | None = None,
        query: Mapping[str, str] | None = None,
    ) -> _Response:
        url = self.base_url + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Authorization": f"Bearer {self._admin_key.get_secret_value()}"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        last_error = ""
        for attempt in range(1, self._attempts + 1):
            request = urllib.request.Request(url, data=data, headers=headers, method=method)
            try:
                with urllib.request.urlopen(request, timeout=self._timeout) as response:
                    return _Response(response.status, _parse_json(response.read()))
            except urllib.error.HTTPError as error:
                status = error.code
                payload = _parse_json(error.read())
                if status < 500:
                    raise ProxyError(f"{method} {path} returned {status}: {payload!r}") from None
                last_error = f"{method} {path} returned {status}"
            except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
                last_error = f"{method} {path} failed: {type(error).__name__}"
            if attempt < self._attempts:
                self._sleep(self._backoff * 2 ** (attempt - 1))
        raise ProxyUnavailableError(
            f"LLM proxy unavailable after {self._attempts} attempts: {last_error}"
        )

    # --- keys -------------------------------------------------------------------------

    def issue_session_key(
        self,
        session: str,
        budget_usd: float,
        models: Sequence[str],
        ttl_minutes: int,
        metadata: Mapping[str, Any] | None = None,
    ) -> SessionKey:
        """Issue a key for ``models`` only, spend-limited to ``budget_usd``, valid ``ttl_minutes``.

        ``session`` becomes the key alias, so the key can be found in the proxy's UI.
        """
        if budget_usd <= 0:
            raise ValueError(f"budget_usd must be positive, got {budget_usd}")
        if not models:
            raise ValueError("models must not be empty: a key with no models allows all")
        if ttl_minutes <= 0:
            raise ValueError(f"ttl_minutes must be positive, got {ttl_minutes}")
        if not session or len(session) > MAX_ALIAS_LENGTH:
            raise ValueError(f"session alias must be 1 to {MAX_ALIAS_LENGTH} characters")
        body = {
            "key_alias": session,
            "models": list(models),
            "max_budget": budget_usd,
            "duration": f"{ttl_minutes}m",
            "metadata": {"factory_session": session, **(metadata or {})},
        }
        try:
            response = self._request("POST", "/key/generate", body)
        except ProxyError as error:
            if "already exists" not in str(error) or "key_alias" not in str(error):
                raise
            # A session killed before it revoked its key left the alias behind (decision
            # 0097). Session names are unique, so that key's session is gone: delete it
            # and issue again, once.
            self._request("POST", "/key/delete", {"key_aliases": [session]})
            response = self._request("POST", "/key/generate", body)
        key = response.body.get("key") if isinstance(response.body, dict) else None
        if not isinstance(key, str) or not key:
            raise ProxyError("POST /key/generate returned no key")
        return SessionKey(
            key=SecretStr(key),
            alias=session,
            budget_usd=budget_usd,
            models=tuple(models),
            ttl_minutes=ttl_minutes,
        )

    def revoke_session_key(self, key: SessionKey) -> None:
        """Delete the key, so any later request with it is refused."""
        self._request("POST", "/key/delete", {"keys": [key.key.get_secret_value()]})

    def key_spend(self, key: SessionKey) -> float:
        """USD the proxy has recorded against the key (``info.spend``)."""
        response = self._request("GET", "/key/info", query={"key": key.key_hash})
        info = response.body.get("info") if isinstance(response.body, dict) else None
        spend = info.get("spend") if isinstance(info, dict) else None
        if spend is None:
            return 0.0
        if not isinstance(spend, int | float):
            raise ProxyError(f"GET /key/info returned a non-numeric spend: {spend!r}")
        return float(spend)

    @contextlib.contextmanager
    def session_key(
        self,
        session: str,
        budget_usd: float,
        models: Sequence[str],
        ttl_minutes: int,
        metadata: Mapping[str, Any] | None = None,
        on_revoke_error: Callable[[SessionKey, ProxyError], None] | None = None,
    ) -> Iterator[SessionKey]:
        """Issue a key and revoke it on exit, however the block ends.

        A failed revoke is reported to ``on_revoke_error`` and not raised, so it never
        hides the block's own exception; the key still expires after ``ttl_minutes``.
        Without ``on_revoke_error`` the revoke error is raised.
        """
        key = self.issue_session_key(session, budget_usd, models, ttl_minutes, metadata)
        try:
            yield key
        finally:
            try:
                self.revoke_session_key(key)
            except ProxyError as error:
                if on_revoke_error is None:
                    raise
                on_revoke_error(key, error)


def _parse_json(raw: bytes) -> Any:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return raw.decode(errors="replace")[:200]
