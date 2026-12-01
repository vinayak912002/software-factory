"""Write ``.env`` from ``.env.example`` with every generated secret filled in (docs/setup.md).

Usage: ``uv run python scripts/make_env.py [--anthropic-key KEY] [--github-token TOKEN]``

- Generates the proxy admin key (``sk-...``), the LiteLLM salt, and every Langfuse secret
  and project key. These never leave this machine.
- Leaves ``ANTHROPIC_API_KEY`` and ``GITHUB_TOKEN`` empty unless given: the person
  testing fills them in. Neither is needed for the scripted (free) runs.
- Never overwrites an existing ``.env``: delete or rename it first. LiteLLM's salt key must
  not change once its database holds credentials.
"""

from __future__ import annotations

import argparse
import secrets
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

GENERATED = {
    "LLM_PROXY_ADMIN_KEY": lambda: "sk-" + secrets.token_hex(24),
    "LITELLM_SALT_KEY": lambda: "sk-" + secrets.token_hex(24),
    "LANGFUSE_PUBLIC_KEY": lambda: f"pk-lf-{uuid.uuid4()}",
    "LANGFUSE_SECRET_KEY": lambda: f"sk-lf-{uuid.uuid4()}",
    "LANGFUSE_NEXTAUTH_SECRET": lambda: secrets.token_hex(32),
    "LANGFUSE_SALT": lambda: secrets.token_hex(32),
    "LANGFUSE_ENCRYPTION_KEY": lambda: secrets.token_hex(32),  # 64 hex characters
    "LANGFUSE_CLICKHOUSE_PASSWORD": lambda: secrets.token_hex(16),
    "LANGFUSE_REDIS_AUTH": lambda: secrets.token_hex(16),
    "LANGFUSE_MINIO_PASSWORD": lambda: secrets.token_hex(16),
    "LANGFUSE_INIT_USER_PASSWORD": lambda: secrets.token_urlsafe(12),
}


def render(example: str, given: dict[str, str]) -> str:
    """``example`` with each empty generated or given ``KEY=`` line filled in."""
    out = []
    for line in example.splitlines():
        key, sep, value = line.partition("=")
        if sep and not line.lstrip().startswith("#") and value == "":
            if given.get(key):
                line = f"{key}={given[key]}"
            elif key in GENERATED:
                line = f"{key}={GENERATED[key]()}"
        out.append(line)
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--anthropic-key", default="")
    parser.add_argument("--github-token", default="")
    args = parser.parse_args(argv)
    target = ROOT / ".env"
    if target.exists():
        print(f"{target} already exists; nothing written. Delete or rename it to start over.")
        return 1
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    given = {"ANTHROPIC_API_KEY": args.anthropic_key, "GITHUB_TOKEN": args.github_token}
    with target.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(render(example, given))
    missing = [k for k, v in given.items() if not v]
    print(f"wrote {target}")
    if missing:
        print("still empty (fill in by hand when needed): " + ", ".join(missing))
    return 0


if __name__ == "__main__":
    sys.exit(main())
