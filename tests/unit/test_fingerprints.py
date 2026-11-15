"""Error fingerprints and attempt counts (brief §7.10; E2-S1-T1, decision 0043)."""

from __future__ import annotations

import hashlib
import random
import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, create_engine, event, select
from sqlalchemy.orm import Session

from factory.checks.fingerprints import (
    AttemptError,
    attempt_count,
    error_fingerprint,
    fingerprint,
    normalize_error,
    record_attempt,
)
from factory.db import metadata
from factory.db.models import Attempt, Risk, Run, Story, Task

# --- normalize_error -------------------------------------------------------------------

#: Pairs of one error seen twice: they differ only in paths, line numbers, timestamps,
#: hex IDs, or other numbers, so each pair must give one fingerprint.
SAME_ERROR: list[tuple[str, str]] = [
    (  # Python traceback, Windows path with a space, different line
        'Traceback (most recent call last):\n  File "D:\\repos\\my app\\src\\cache.py", '
        "line 42, in get\nKeyError: 'user'",
        'Traceback (most recent call last):\n  File "/home/ci/work/src/lru.py", '
        "line 7, in get\nKeyError: 'user'",
    ),
    (  # pytest summary: path, line, duration
        "FAILED tests/test_cache.py::test_ac_007__unit__get - AssertionError: 3 != 4\n"
        "1 failed, 12 passed in 0.42s",
        "FAILED tests/unit/test_lru.py::test_ac_007__unit__get - AssertionError: 5 != 9\n"
        "1 failed, 30 passed in 11.07s",
    ),
    (  # mypy
        "src/factory/cache.py:12: error: Incompatible return value type",
        "src/factory/store/lru.py:130: error: Incompatible return value type",
    ),
    (  # cargo / rustc
        "error[E0308]: mismatched types\n --> src/cache.rs:12:5\n   |\n12 |     x",
        "error[E0308]: mismatched types\n --> src/store/lru.rs:140:17\n    |\n140 |     x",
    ),
    (  # Rust panic with a thread ID and an address
        "thread 'main' panicked at src/main.rs:3:9: boom (0x7ffd5e8c1a20)",
        "thread 'main' panicked at src/lib.rs:88:1: boom (0x55aa01)",
    ),
    (  # log line with an ISO timestamp and a UUID
        "2026-11-15T14:20:01.123Z ERROR run 0b5e1a3c-58f3-4f0e-9a6b-2d7c3e4f5a6b: "
        "database at /var/run/pg.sock unavailable",
        "2026-11-16 09:03:59+01:00 ERROR run 9a1f0000-1111-4222-8333-444455556666: "
        "database at /tmp/other/pg.sock unavailable",
    ),
    (  # clock time and a git SHA
        "[14:20:01] HEAD is now at 3f9c2ab1 merge failed",
        "[09:05:59.5] HEAD is now at c606258e merge failed",
    ),
    (  # ANSI colours and spacing
        "\x1b[31mE   assert   1 == 2\x1b[0m\r\n",
        "E assert 7 == 8\n\n",
    ),
]

#: Pairs of different errors: they must keep different fingerprints.
DIFFERENT_ERRORS: list[tuple[str, str]] = [
    ("src/a.py:1:1: E501 line too long", "src/a.py:1:1: F401 unused import"),
    ("KeyError: 'user'", "KeyError: 'group'"),
    ("FAILED test_ac_007__unit__get", "FAILED test_ac_008__unit__get"),
    ("error[E0308]: mismatched types", "error[E0382]: borrow of moved value"),
    ("python3.12 not found", "python3.13 not found"),
    ("cannot open a/b", "cannot open a/c"),
    ("expected list, got dict", "expected dict, got list"),
]


@pytest.mark.parametrize(("first", "second"), SAME_ERROR)
def test_varying_parts_give_the_same_fingerprint(first: str, second: str) -> None:
    assert normalize_error(first) == normalize_error(second)
    assert error_fingerprint(first) == error_fingerprint(second)


@pytest.mark.parametrize(("first", "second"), DIFFERENT_ERRORS)
def test_different_errors_keep_different_fingerprints(first: str, second: str) -> None:
    assert error_fingerprint(first) != error_fingerprint(second)


def test_path_line_and_timestamp_only_differ() -> None:
    """The done-when case: one error, differing only in a path, a line, and a timestamp."""
    first = '2026-11-15 14:20:01 File "C:\\work\\src\\cache.py", line 42: ValueError: empty key'
    second = '2026-12-01 03:07:44 File "/srv/build/app/store.py", line 7: ValueError: empty key'
    assert error_fingerprint(first) == error_fingerprint(second)
    assert normalize_error(first) == '<time> File "<path>", line <n>: ValueError: empty key'


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("at C:\\Users\\ci\\x.py:12", "at <path>:<n>"),
        ("at D:/repos/app/x.py", "at <path>"),
        ("at /usr/lib/python3/x.py:3", "at <path>:<n>"),
        ("see ~/notes.md", "see <path>"),
        ("see ./build/out.log and ../x.txt", "see <path> and <path>"),
        ("in src\\app\\x.rs", "in <path>"),
        ("open '/tmp/my file.txt' failed", "open '<path>' failed"),
        ("and/or 1/2", "and/or <n>/<n>"),
        ("module foo.bar has no attribute", "module foo.bar has no attribute"),
        ("id 0xDEADBEEF and deadbeef1", "id <hex> and <hex>"),
        ("effaced decade", "effaced decade"),
        ("took 12ms, 3.5s, v1.2.3", "took <n>ms, <n>s, v1.2.3"),
        ("E501 py312 ac_007__unit__ utf8", "E501 py312 ac_007__unit__ utf8"),
        ("offset -3", "offset -<n>"),
        ("2026-11-15", "<time>"),
        ("  a  \t b  \n\n\n c ", "a b\nc"),
    ],
)
def test_normalize_error_examples(text: str, expected: str) -> None:
    assert normalize_error(text) == expected


CORPUS = [text for pair in SAME_ERROR + DIFFERENT_ERRORS for text in pair] + [
    "",
    "<path> <n> <time> <uuid> <hex>",
    '"<path>":<n>:<n>',
    "C:\\a\\b.py:1:2: 2026-01-01T00:00:00Z 0x1f abcdef12 1.2.3",
    "/a/b/c:12:34:56 12:34:56 1:2",
]


@pytest.mark.parametrize("text", CORPUS)
def test_normalization_is_idempotent(text: str) -> None:
    once = normalize_error(text)
    assert normalize_error(once) == once


#: Tokens that interact when run together: a placeholder can stand where a name
#: character stood and expose a new match, which one pass alone would miss.
FUZZ_TOKENS = [
    r"C:\a b\x.py", r'"C:\a b\x.py"', "/x/y.z", ":12:3", "0x1F", "abc1234",
    "2026-01-02T03:04:05Z", "12:34:56.7", "v1.2", "E501", "-3", " ", "\n", "\r\n", "'",
    '"', "a/b.c", "~/q", "<n>", "<path>", "1.5s", "py3", r"\\srv\share\f.txt", "./x.y",
    "=", "deadbeef9", "+01:00", "x", ",", ":", "\x1b[31m",
]  # fmt: skip


def test_normalization_is_idempotent_on_run_together_tokens() -> None:
    rng = random.Random(7)
    for _ in range(5000):
        text = "".join(rng.choice(FUZZ_TOKENS) for _ in range(rng.randint(1, 14)))
        once = normalize_error(text)
        assert normalize_error(once) == once, repr(text)


# --- fingerprint -----------------------------------------------------------------------


def test_fingerprint_is_sha256_hex_of_the_text_as_given() -> None:
    assert fingerprint("") == hashlib.sha256(b"").hexdigest()
    assert fingerprint("abc") == (
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    )
    assert fingerprint("KeyError: é") == hashlib.sha256("KeyError: é".encode()).hexdigest()
    # It hashes exactly what it is given; normalizing is error_fingerprint's job.
    assert fingerprint("line 1") != fingerprint("line 2")


def test_error_fingerprint_is_fingerprint_of_normalized() -> None:
    text = "src/x.py:9: error"
    assert error_fingerprint(text) == fingerprint(normalize_error(text))
    assert len(error_fingerprint(text)) == 64


# --- attempts --------------------------------------------------------------------------

RUN = uuid.UUID("abcdef11-2222-4333-8444-888888888888")
FP_A = error_fingerprint("src/a.py:1: KeyError: 'user'")
FP_B = error_fingerprint("src/a.py:1: KeyError: 'group'")


@pytest.fixture
def engine() -> Iterator[Engine]:
    eng = create_engine("sqlite://")

    @event.listens_for(eng, "connect")
    def _fk_on(dbapi_conn, _record):  # type: ignore[no-untyped-def]
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    with Session(engine) as session:
        story = Story(run=Run(id=RUN), jira_key="SMOKE-2", title="Store")
        story.tasks = [
            Task(jira_key="SMOKE-3", title="Put", risk=Risk.LOW),
            Task(jira_key="SMOKE-4", title="Get", risk=Risk.HIGH),
        ]
        session.add(story)
        session.commit()
        yield session


def _task(db: Session, key: str = "SMOKE-3") -> uuid.UUID:
    return db.scalars(select(Task.id).where(Task.jira_key == key)).one()


def test_count_increments_for_the_same_task_check_and_fingerprint(db: Session) -> None:
    task = _task(db)
    assert attempt_count(task, "test @AC-001:unit", FP_A, db) == 0
    assert record_attempt(task, "test @AC-001:unit", FP_A, db, source="attempt-1") == 1
    assert record_attempt(task, "test @AC-001:unit", FP_A, db, source="attempt-2") == 2
    assert record_attempt(task, "test @AC-001:unit", FP_A, db, source="attempt-3") == 3
    assert attempt_count(task, "test @AC-001:unit", FP_A, db) == 3
    db.commit()
    rows = db.scalars(select(Attempt)).all()
    assert [(r.task_id, r.check_name, r.fingerprint) for r in rows] == [
        (task, "test @AC-001:unit", FP_A)
    ] * 3


def test_path_varying_failures_count_as_one(db: Session) -> None:
    task = _task(db)
    for n, text in enumerate(SAME_ERROR[1], 1):
        fp = error_fingerprint(text)
        record_attempt(task, "test @AC-007:unit", fp, db, source=f"attempt-{n}")
    assert attempt_count(task, "test @AC-007:unit", error_fingerprint(SAME_ERROR[1][0]), db) == 2


def test_counts_are_kept_per_task_per_check_and_per_fingerprint(db: Session) -> None:
    put, get = _task(db, "SMOKE-3"), _task(db, "SMOKE-4")
    record_attempt(put, "lint", FP_A, db, source="attempt-1")
    record_attempt(put, "lint", FP_A, db, source="attempt-2")
    record_attempt(put, "typecheck", FP_A, db, source="attempt-3")
    record_attempt(put, "lint", FP_B, db, source="attempt-4")
    record_attempt(get, "lint", FP_A, db, source="attempt-5")
    assert attempt_count(put, "lint", FP_A, db) == 2
    assert attempt_count(put, "typecheck", FP_A, db) == 1
    assert attempt_count(put, "lint", FP_B, db) == 1
    assert attempt_count(get, "lint", FP_A, db) == 1
    assert attempt_count(get, "lint", FP_B, db) == 0


def test_record_attempt_only_flushes(db: Session) -> None:
    task = _task(db)
    record_attempt(task, "build", FP_A, db, source="attempt-1")
    db.rollback()
    assert attempt_count(task, "build", FP_A, db) == 0


def test_count_is_right_without_autoflush(db: Session) -> None:
    """``record_attempt`` flushes itself, so a caller with autoflush off still counts."""
    task = _task(db)
    with db.no_autoflush:
        assert record_attempt(task, "build", FP_A, db, source="attempt-1") == 1
        assert record_attempt(task, "build", FP_A, db, source="attempt-2") == 2


def test_unknown_task_is_refused(db: Session) -> None:
    with pytest.raises(AttemptError, match="no task"):
        record_attempt(uuid.uuid4(), "lint", FP_A, db, source="attempt-1")
    assert db.scalars(select(Attempt)).all() == []


@pytest.mark.parametrize(
    ("check_name", "fp", "message"),
    [
        ("", FP_A, "check_name"),
        ("x" * 65, FP_A, "check_name"),
        ("lint", "not-a-hash", "fingerprint"),
        ("lint", FP_A.upper(), "fingerprint"),
        ("lint", FP_A[:-1], "fingerprint"),
    ],
)
def test_malformed_arguments_are_refused(
    db: Session, check_name: str, fp: str, message: str
) -> None:
    task = _task(db)
    with pytest.raises(AttemptError, match=message):
        record_attempt(task, check_name, fp, db, source="attempt-1")
    with pytest.raises(AttemptError, match=message):
        attempt_count(task, check_name, fp, db)


def test_task_id_must_be_a_uuid(db: Session) -> None:
    with pytest.raises(AttemptError, match="UUID"):
        record_attempt("SMOKE-3", "lint", FP_A, db, source="attempt-1")  # type: ignore[arg-type]


def test_recording_the_same_attempt_again_adds_nothing(db: Session) -> None:
    """A rerun node records its attempt again; the count stays the same (decision 0044)."""
    task = _task(db)
    assert record_attempt(task, "check lint", FP_A, db, source="attempt-1") == 1
    assert record_attempt(task, "check lint", FP_A, db, source="attempt-1") == 1
    assert record_attempt(task, "check lint", FP_A, db, source="attempt-2") == 2
    assert record_attempt(task, "check lint", FP_A, db, source="attempt-2") == 2
    db.commit()
    rows = db.scalars(select(Attempt).order_by(Attempt.source)).all()
    assert [r.source for r in rows] == ["attempt-1", "attempt-2"]


def test_one_attempt_may_fail_several_checks(db: Session) -> None:
    task = _task(db)
    assert record_attempt(task, "check lint", FP_A, db, source="attempt-1") == 1
    assert record_attempt(task, "check build", FP_A, db, source="attempt-1") == 1
    assert record_attempt(task, "check lint", FP_B, db, source="attempt-1") == 1
    assert len(db.scalars(select(Attempt)).all()) == 3


@pytest.mark.parametrize("source", ["", "x" * 129, None])
def test_malformed_source_is_refused(db: Session, source: object) -> None:
    with pytest.raises(AttemptError, match="source"):
        record_attempt(_task(db), "lint", FP_A, db, source=source)  # type: ignore[arg-type]
