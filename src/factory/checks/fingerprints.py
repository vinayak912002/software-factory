"""Error fingerprints and attempt counts (brief §7.10; decision 0043).

A check that fails the same way three times for one task is ``STUCK-RETRY-LIMIT``. Two
failures count as "the same" when their **fingerprints** match:

- :func:`normalize_error` removes what changes between runs of one error: paths, then
  timestamps, then UUIDs and hex IDs, then numbers (line numbers included). Each is
  replaced with a placeholder (``<path>``, ``<time>``, ``<uuid>``, ``<hex>``, ``<n>``)
  that no rule matches again, so normalizing twice changes nothing. ANSI colour codes
  and trailing spaces are removed, runs of spaces become one, and blank lines go.
- :func:`fingerprint` is the SHA-256 hex digest of the text it is given.
  :func:`error_fingerprint` normalizes and then hashes; it is the test runner's
  ``Fingerprinter``.
- :func:`record_attempt` writes one ``attempts`` row per failed check of one attempt,
  and :func:`attempt_count` counts the rows for one task, check, and fingerprint. Both
  take an open SQLAlchemy ``Session`` and only flush; the caller commits. The attempt is
  named by ``source`` (such as the test run ``attempt-2``), so recording it again, as a
  rerun graph node does, adds nothing (decision 0044).
- :func:`reset_attempts` sets a task's counts back to 0 once the owner answers its
  escalation: the rows stay, marked ``reset_by`` that escalation, and are no longer
  counted (decision 0057).
"""

from __future__ import annotations

import hashlib
import re
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from factory.db.models import Attempt, Task

#: Longest ``attempts.check_name``.
CHECK_NAME_MAX = 64
#: Longest ``attempts.source``.
SOURCE_MAX = 128

_FINGERPRINT = re.compile(r"[0-9a-f]{64}")
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

# Paths. A quoted path may hold spaces ("D:\repos\my app\x.py"), so it is matched first,
# whole; it must start like a path, so a quoted message such as "a/b" is kept.
_QUOTED_PATH = re.compile(r"""(["'])(?:[A-Za-z]:[\\/]|\\\\|/|\.{1,2}[\\/]|~[\\/])[^"'\n]*\1""")
_WINDOWS_PATH = re.compile(r"""(?<![\w])(?:[A-Za-z]:[\\/]|\\\\)[^\s"'<>|:,;()\[\]]*""")
_POSIX_PATH = re.compile(r"""(?<![\w.:/~-])~?/[\w.+@~-]+(?:/[\w.+@~-]*)*""")
# A relative path needs a separator and a file extension: "src/app/x.py", "tests\t.rs".
# "and/or" and a module name such as "foo.bar" are kept.
_RELATIVE_PATH = re.compile(r"""(?<![\w./:\\-])(?:[\w.+@-]+[\\/])+[\w+@-][\w.+@-]*\.[A-Za-z]\w*""")

_ISO_TIME = re.compile(
    r"\d{4}-\d{2}-\d{2}(?:[T ]\d{1,2}:\d{2}(?::\d{2}(?:[.,]\d+)?)?)?"
    r"(?:Z|[+-]\d{2}:?\d{2}\b)?"
)
_CLOCK_TIME = re.compile(r"(?<![\w:.])\d{1,2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2}\b)?")
_UUID = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_HEX_PREFIXED = re.compile(r"\b0[xX][0-9a-fA-F]+\b")
# A bare hex ID (a git SHA, an object address) has 7 or more hex digits, at least one of
# them a number, so words such as "effaced" are kept.
_HEX_ID = re.compile(r"\b(?=[0-9a-fA-F]*\d)(?=[0-9a-fA-F]*[a-fA-F])[0-9a-fA-F]{7,}\b")
# A number not inside a name: "E501", "py312", and "ac_007__" are kept; the number in
# "line 42", ":42:", "0.12s", and "-3" goes.
_NUMBER = re.compile(r"(?<![\w.])\d+(?:\.\d+)*(?![\w.]*\d)")
_SPACES = re.compile(r"[ \t\f\v]+")


class AttemptError(LookupError):
    """The attempt cannot be recorded: no such task, or a bad check name or fingerprint."""


def normalize_error(text: str) -> str:
    """The error with the parts that vary between runs replaced (§7.10).

    The result is stable: ``normalize_error(normalize_error(t)) == normalize_error(t)``.
    One pass can expose a new match (a placeholder now sits where a name character
    stood), so passes repeat until nothing changes. This ends: every pattern replacement
    removes at least one digit, ``/``, ``\\``, ``-``, or escape character and adds none,
    and the line-ending and spacing steps change nothing on a second pass.
    """
    previous = None
    while text != previous:
        previous, text = text, _normalize_once(text)
    return text


def _normalize_once(text: str) -> str:
    text = _ANSI.sub("", text).replace("\r\n", "\n").replace("\r", "\n")
    text = _QUOTED_PATH.sub(r"\1<path>\1", text)
    text = _WINDOWS_PATH.sub("<path>", text)
    text = _POSIX_PATH.sub("<path>", text)
    text = _RELATIVE_PATH.sub("<path>", text)
    text = _ISO_TIME.sub("<time>", text)
    text = _CLOCK_TIME.sub("<time>", text)
    text = _UUID.sub("<uuid>", text)
    text = _HEX_PREFIXED.sub("<hex>", text)
    text = _HEX_ID.sub("<hex>", text)
    text = _NUMBER.sub("<n>", text)
    lines = (_SPACES.sub(" ", line).strip() for line in text.split("\n"))
    return "\n".join(line for line in lines if line)


def fingerprint(normalized: str) -> str:
    """SHA-256 hex digest of ``normalized`` (UTF-8), exactly as given."""
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def error_fingerprint(text: str) -> str:
    """``fingerprint(normalize_error(text))``: the test runner's ``Fingerprinter``."""
    return fingerprint(normalize_error(text))


def _check(task_id: uuid.UUID, check_name: str, fp: str) -> None:
    if not isinstance(task_id, uuid.UUID):
        raise AttemptError(f"task_id must be a UUID, got {task_id!r}")
    if not check_name or len(check_name) > CHECK_NAME_MAX:
        raise AttemptError(f"check_name must be 1 to {CHECK_NAME_MAX} characters: {check_name!r}")
    if not _FINGERPRINT.fullmatch(fp):
        raise AttemptError(f"fingerprint must be 64 lowercase hex digits: {fp!r}")


def record_attempt(
    task_id: uuid.UUID,
    check_name: str,
    fingerprint: str,
    db_session: Session,
    *,
    source: str,
) -> int:
    """Record that attempt ``source`` failed ``check_name`` with ``fingerprint``.

    Returns the count for this task, check, and fingerprint. The row is written once per
    ``source``: recording the same attempt again writes nothing and returns the same
    count, so a rerun node never counts a failure twice (decision 0044).

    ``task_id`` is ``tasks.id``. Raises :class:`AttemptError` when no such task exists or
    an argument is malformed. Only flushes.
    """
    _check(task_id, check_name, fingerprint)
    if not isinstance(source, str) or not source or len(source) > SOURCE_MAX:
        raise AttemptError(f"source must be 1 to {SOURCE_MAX} characters: {source!r}")
    if db_session.get(Task, task_id) is None:
        raise AttemptError(f"no task {task_id}")
    seen = select(Attempt.id).where(
        Attempt.task_id == task_id,
        Attempt.check_name == check_name,
        Attempt.fingerprint == fingerprint,
        Attempt.source == source,
    )
    if db_session.scalar(seen) is None:
        db_session.add(
            Attempt(task_id=task_id, check_name=check_name, fingerprint=fingerprint, source=source)
        )
        db_session.flush()
    return attempt_count(task_id, check_name, fingerprint, db_session)


def attempt_count(
    task_id: uuid.UUID, check_name: str, fingerprint: str, db_session: Session
) -> int:
    """How many attempts of ``task_id`` failed ``check_name`` with this exact fingerprint.

    Only rows no answer has reset are counted (``attempts.reset_by``, decision 0057).
    """
    _check(task_id, check_name, fingerprint)
    query = select(func.count()).where(
        Attempt.task_id == task_id,
        Attempt.check_name == check_name,
        Attempt.fingerprint == fingerprint,
        Attempt.reset_by.is_(None),
    )
    return db_session.scalar(query) or 0


def reset_attempts(task_id: uuid.UUID, escalation_id: uuid.UUID, db_session: Session) -> int:
    """Reset every count of ``task_id`` to 0, marking its rows ``reset_by`` the escalation.

    The owner answered ``escalation_id`` (brief §7.10 step 5). Returns how many rows were
    reset now; rows reset before keep their first ``reset_by``, so a rerun resets none.
    Only flushes.
    """
    if not isinstance(task_id, uuid.UUID) or not isinstance(escalation_id, uuid.UUID):
        raise AttemptError(
            f"task_id and escalation_id must be UUIDs: {task_id!r}, {escalation_id!r}"
        )
    rows = db_session.scalars(
        select(Attempt).where(Attempt.task_id == task_id, Attempt.reset_by.is_(None))
    ).all()
    for row in rows:
        row.reset_by = escalation_id
    db_session.flush()
    return len(rows)
