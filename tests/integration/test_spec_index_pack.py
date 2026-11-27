"""Build the spec index from the real input pack (E0-S6-T3, brief §7.3).

The pack comes from ``factory.yaml``: ``FACTORY_CONFIG`` if set, else ``./factory.yaml``.
When neither exists (``factory.yaml`` is git-ignored), the test uses ``factory.yaml.example``
with ``pack_path`` pointed at the committed example pack.

The expected IDs are found by a separate scan of ``build-input/``, not by the parser, so a
parser bug cannot hide a missing ID. ``holdout/`` is never opened or listed: every file open
and directory scan is recorded and checked.
"""

from __future__ import annotations

import builtins
import io
import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from factory.config import CONFIG_ENV_VAR, FactoryConfig, load_config
from factory.spec import SpecIndex, build_spec_index

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = REPO_ROOT / "factory.yaml.example"
EXAMPLE_PACK = REPO_ROOT / "examples" / "tldr-py-to-rust" / "tldr-py-to-rust"
PLACEHOLDER = "pack_path: examples/<pack-name>/<pack-name>"
ENV = {
    "LLM_PROXY_URL": "http://localhost:4000",
    "LLM_PROXY_ADMIN_KEY": "admin-key",
    "DATABASE_URL": "postgresql+psycopg://factory:factory@localhost:5432/factory",
}

# A definition: the ID starts a line in bold, starts a heading, or fills a table row's
# first cell. Written independently of factory.spec.parser on purpose. IDs are BR, AC, and
# (decision 0095) D, the allowed-deviation rows.
_DEFINITION = re.compile(
    r"^(?:\*\*((?:BR|AC|D)-\d+)\*\*"
    r"|#{1,6}\s+(?:\*\*)?((?:BR|AC|D)-\d+)\b"
    r"|\|\s*(?:\*\*)?((?:BR|AC|D)-\d+)(?:\*\*)?\s*\|)"
)


def _config_file(tmp_path: Path) -> Path:
    configured = os.environ.get(CONFIG_ENV_VAR)
    if configured:
        return Path(configured)
    local = REPO_ROOT / "factory.yaml"
    if local.is_file():
        return local
    text = TEMPLATE.read_text(encoding="utf-8")
    assert PLACEHOLDER in text, "factory.yaml.example no longer has the pack_path placeholder"
    config = tmp_path / "factory.yaml"
    config.write_text(
        text.replace(PLACEHOLDER, f"pack_path: {EXAMPLE_PACK.as_posix()}"), encoding="utf-8"
    )
    return config


@pytest.fixture
def config(tmp_path: Path) -> FactoryConfig:
    return load_config(_config_file(tmp_path), environ={**ENV, **os.environ})


def _declared_ids(pack: Path) -> set[str]:
    found: set[str] = set()
    for path in (pack / "build-input").rglob("*.md"):
        in_code = False
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped.startswith(("```", "~~~")):
                in_code = not in_code
                continue
            match = None if in_code else _DEFINITION.match(stripped)
            if match:
                found.add(next(g for g in match.groups() if g))
    return found


class _Recorder:
    """Records every path opened or scanned while active."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.paths: list[Path] = []
        self._monkeypatch = monkeypatch

    def _wrap(self, real: Any) -> Any:
        def wrapped(target: Any = ".", *args: Any, **kwargs: Any) -> Any:
            if isinstance(target, str | os.PathLike):
                self.paths.append(Path(os.fspath(target)).resolve())
            return real(target, *args, **kwargs)

        return wrapped

    def start(self) -> None:
        self._monkeypatch.setattr(builtins, "open", self._wrap(builtins.open))
        self._monkeypatch.setattr(io, "open", self._wrap(io.open))
        self._monkeypatch.setattr(os, "scandir", self._wrap(os.scandir))
        self._monkeypatch.setattr(os, "listdir", self._wrap(os.listdir))

    def under(self, folder: Path) -> list[Path]:
        return [p for p in self.paths if p == folder or folder in p.parents]


@pytest.fixture
def built(
    config: FactoryConfig, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[SpecIndex, _Recorder]]:
    recorder = _Recorder(monkeypatch)
    recorder.start()
    index = build_spec_index(config.pack_path)
    monkeypatch.undo()
    yield index, recorder


def test_index_has_every_declared_br_and_ac(
    config: FactoryConfig, built: tuple[SpecIndex, _Recorder]
) -> None:
    index, _ = built
    declared = _declared_ids(config.pack_path)
    assert any(i.startswith("BR-") for i in declared), "the pack declares no BR IDs"
    assert any(i.startswith("AC-") for i in declared), "the pack declares no AC IDs"
    assert set(index.all_ids()) == declared
    assert len(index.all_ids()) == len(declared)
    for ident in declared:
        entry = index.get_by_id(ident)
        assert entry.id == ident
        assert ident in entry.text


def test_every_br_cited_by_an_ac_resolves(built: tuple[SpecIndex, _Recorder]) -> None:
    index, _ = built
    known = set(index.all_ids())
    cited = 0
    for ident in index.all_ids():
        if not ident.startswith("AC-"):
            continue
        for link in index.get_by_id(ident).linked_ids:
            if link.startswith("BR-"):
                cited += 1
                assert link in known, f"{ident} cites {link}, which is not defined"
                assert index.get_by_id(link).id == link
    assert cited, "no AC cites a BR; the check proved nothing"


def test_holdout_is_never_touched(
    config: FactoryConfig, built: tuple[SpecIndex, _Recorder]
) -> None:
    _, recorder = built
    build_input = (config.pack_path / "build-input").resolve()
    holdout = (config.pack_path / "holdout").resolve()
    assert recorder.under(build_input), "the recorder saw nothing; the spy is not working"
    assert recorder.under(holdout) == []
