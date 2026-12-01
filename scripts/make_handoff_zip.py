"""Build a clean zip of the factory to hand to someone else for testing (docs/setup.md).

Usage: ``uv run python scripts/make_handoff_zip.py [--out FILE] [--no-pack]``

The zip holds:

- every file git tracks, as it is in the working tree (commit first: the script refuses
  uncommitted changes to tracked files, so the zip matches a commit);
- the git-ignored tldr input pack and its Jira recording under ``examples/`` (left out with
  ``--no-pack``), without anything named like a secret.

It never holds ``.env``, ``factory.yaml``, run output (``.factory-workspace/``, ``runs/``),
virtual environments, caches, or ``.git``. Every file is checked against the secrets in
the local ``.env``: a file holding one of them stops the script.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import zipfile
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACK_PATHS = (
    "examples/tldr-py-to-rust",
    "examples/tldr-py-to-rust-jira",
    "examples/tldr-py-to-rust-jira.gen.py",
)
NEVER = {".env", "factory.yaml"}
SKIP_PARTS = {"__pycache__", ".mypy_cache", ".ruff_cache", ".pytest_cache", ".venv", ".git"}


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout


def tracked_files() -> list[str]:
    return [p for p in git("ls-files", "-z").split("\0") if p]


def pack_files() -> list[str]:
    files: list[str] = []
    for rel in PACK_PATHS:
        path = ROOT / rel
        if path.is_file():
            files.append(rel)
        elif path.is_dir():
            files += [
                p.relative_to(ROOT).as_posix()
                for p in sorted(path.rglob("*"))
                if p.is_file() and not SKIP_PARTS.intersection(p.parts)
            ]
        else:
            raise SystemExit(f"missing {rel}: the pack is not here (use --no-pack)")
    return files


def _values(path: Path) -> set[str]:
    if not path.is_file():
        return set()
    found = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        _key, sep, value = line.partition("=")
        if sep and not line.lstrip().startswith("#"):
            found.add(value.strip())
    return found


def local_secrets() -> list[str]:
    """Non-trivial values of the local ``.env``; none may appear in the zip.

    Values ``.env.example`` itself ships (public defaults such as a URL or an e-mail
    placeholder) are not secrets.
    """
    public = _values(ROOT / ".env.example")
    return sorted(
        value
        for value in _values(ROOT / ".env")
        if len(value) >= 12
        and value not in public
        and not value.startswith(("http://", "https://", "postgresql"))
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    stamp = datetime.now(UTC).strftime("%Y%m%d")
    parser.add_argument("--out", type=Path, default=ROOT.parent / f"software-factory-{stamp}.zip")
    parser.add_argument("--no-pack", action="store_true", help="leave out the tldr pack")
    args = parser.parse_args(argv)

    dirty = git("status", "--porcelain", "--untracked-files=no").strip()
    if dirty:
        print("uncommitted changes to tracked files; commit them first:\n" + dirty)
        return 1
    files = tracked_files() + ([] if args.no_pack else pack_files())
    files = [
        f for f in files if Path(f).name not in NEVER and not SKIP_PARTS.intersection(Path(f).parts)
    ]
    secrets = local_secrets()
    leaks = []
    for rel in files:
        data = (ROOT / rel).read_bytes()
        if any(s.encode() in data for s in secrets):
            leaks.append(rel)
    if leaks:
        print("these files hold a value from your .env; nothing written:\n  " + "\n  ".join(leaks))
        return 1
    commit = git("rev-parse", "--short", "HEAD").strip()
    top = f"software-factory-{commit}"
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(args.out, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel in files:
            zf.write(ROOT / rel, f"{top}/{rel}")
    size = args.out.stat().st_size / 1e6
    print(f"wrote {args.out} ({len(files)} files, {size:.1f} MB, commit {commit})")
    print(f"unzip it and open the {top}/ folder; start with docs/setup.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
