"""Check that this machine is set up to run the factory (docs/setup.md).

Usage: ``uv run python scripts/doctor.py [--skip-pack-check]``

Prints one line per check, ``OK``, ``WARN`` or ``FAIL``, with how to fix a problem, and
exits 1 when any check fails. ``WARN`` items are only needed for some runs (a real model
call, live GitHub, tracing). Safe to run at any time: it changes nothing.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RESULTS: list[tuple[str, str]] = []


def report(level: str, what: str, fix: str = "") -> None:
    RESULTS.append((level, what))
    line = f"{level:<4} {what}"
    if fix and level != "OK":
        line += f"\n       -> {fix}"
    print(line, flush=True)


def run(*args: str, timeout: int = 60) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(args), capture_output=True, text=True, timeout=timeout, cwd=ROOT, check=False
    )


def read_env() -> dict[str, str]:
    path = ROOT / ".env"
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.partition("=")
        if sep and not line.lstrip().startswith("#"):
            values[key.strip()] = value.strip()
    return values


# --- checks -------------------------------------------------------------------------------


def check_tools() -> None:
    ok = sys.version_info >= (3, 12)
    report("OK" if ok else "FAIL", f"Python {sys.version.split()[0]}", "install Python 3.12+")
    for tool, fix in (
        ("uv", "install uv: https://docs.astral.sh/uv/"),
        ("git", "install Git (Git for Windows includes Git Bash)"),
        ("docker", "install Docker Desktop and start it"),
    ):
        report("OK" if shutil.which(tool) else "FAIL", f"{tool} on PATH", fix)
    if shutil.which("git"):
        name = run("git", "config", "user.name").stdout.strip()
        email = run("git", "config", "user.email").stdout.strip()
        report(
            "OK" if name and email else "FAIL",
            "git user.name and user.email set",
            'git config --global user.name "Your Name"; '
            "git config --global user.email you@example.com",
        )


def check_docker() -> bool:
    if not shutil.which("docker"):
        return False
    info = run("docker", "info", "--format", "{{.ServerVersion}}")
    up = info.returncode == 0
    report("OK" if up else "FAIL", "Docker daemon running", "start Docker Desktop and wait")
    if not up:
        return False
    compose = run("docker", "compose", "version", "--short")
    report(
        "OK" if compose.returncode == 0 else "FAIL",
        "docker compose available",
        "update Docker Desktop",
    )
    return True


def check_env(env: dict[str, str]) -> None:
    if not env:
        report("FAIL", ".env present", "uv run python scripts/make_env.py")
        return
    report("OK", ".env present")
    required = [
        "LLM_PROXY_ADMIN_KEY",
        "LITELLM_SALT_KEY",
        "LITELLM_DATABASE_URL",
        "DATABASE_URL",
        "LANGFUSE_DATABASE_URL",
        "LANGFUSE_NEXTAUTH_SECRET",
        "LANGFUSE_SALT",
        "LANGFUSE_ENCRYPTION_KEY",
        "LANGFUSE_CLICKHOUSE_PASSWORD",
        "LANGFUSE_REDIS_AUTH",
        "LANGFUSE_MINIO_PASSWORD",
        "LANGFUSE_PUBLIC_KEY",
        "LANGFUSE_SECRET_KEY",
    ]
    empty = [k for k in required if not env.get(k)]
    report(
        "FAIL" if empty else "OK",
        "generated secrets in .env" + (f" (empty: {', '.join(empty)})" if empty else ""),
        "move .env aside and run: uv run python scripts/make_env.py",
    )
    admin = env.get("LLM_PROXY_ADMIN_KEY", "")
    if admin and not admin.startswith("sk-"):
        report("FAIL", "LLM_PROXY_ADMIN_KEY starts with sk-", "regenerate it with make_env.py")
    report(
        "OK" if env.get("ANTHROPIC_API_KEY") else "WARN",
        "ANTHROPIC_API_KEY set (needed only for real-agent runs)",
        "put your Anthropic API key in .env, then: docker compose up -d llm-proxy",
    )


def check_config() -> dict[str, object]:
    path = ROOT / "factory.yaml"
    if not path.is_file():
        report(
            "FAIL",
            "factory.yaml present",
            "cp factory.tldr.yaml.example factory.yaml (then fill in the <placeholders>)",
        )
        return {}
    text = path.read_text(encoding="utf-8")
    left = [line.strip() for line in text.splitlines() if "<" in line.split("#")[0]]
    if left:
        report("FAIL", "factory.yaml has no <placeholders> left", f"fill in: {left}")
    try:
        sys.path.insert(0, str(ROOT / "src"))
        from factory.config import load_config

        config = load_config(path, environ={**os.environ, **read_env()})
    except Exception as error:  # report any config problem as one line
        report("FAIL", "factory.yaml loads", f"{type(error).__name__}: {str(error)[:400]}")
        return {}
    report("OK", "factory.yaml loads")
    pack = Path(config.pack_path)
    pack = pack if pack.is_absolute() else ROOT / pack
    report("OK" if pack.is_dir() else "FAIL", f"pack at {config.pack_path}", "unzip examples/")
    rec = Path(config.jira.recording_dir)
    rec = rec if rec.is_absolute() else ROOT / rec
    report("OK" if rec.is_dir() else "FAIL", f"Jira recording at {config.jira.recording_dir}")
    return {"builder_image": config.builder.image}


def check_database(env: dict[str, str]) -> None:
    url = env.get("DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not url:
        report("FAIL", "DATABASE_URL set", "uv run python scripts/make_env.py")
        return
    try:
        from sqlalchemy import create_engine, text

        with create_engine(url).connect() as conn:
            conn.execute(text("select 1"))
    except Exception as error:
        report(
            "FAIL",
            "factory database reachable",
            "start PostgreSQL: docker compose --profile localdb up -d postgres "
            f"(or your own server, user manual 3.3). Error: {str(error).splitlines()[0][:200]}",
        )
        return
    report("OK", "factory database reachable")
    ini = "src/factory/db/alembic.ini"
    current = run(sys.executable, "-m", "alembic", "-c", ini, "current")
    heads = run(sys.executable, "-m", "alembic", "-c", ini, "heads")
    at_head = current.returncode == 0 and "(head)" in current.stdout
    report(
        "OK" if at_head else "FAIL",
        "database tables at the latest migration",
        f"uv run alembic -c {ini} upgrade head ({(current.stderr or heads.stderr).strip()[:200]})",
    )


def check_services(env: dict[str, str]) -> None:
    try:
        with urllib.request.urlopen("http://localhost:4000/health/readiness", timeout=5) as r:
            ready = r.status == 200
    except OSError:
        ready = False
    report(
        "OK" if ready else "FAIL",
        "LLM proxy ready at localhost:4000",
        "docker compose up -d langfuse llm-proxy, then wait for docker compose ps (healthy)",
    )
    try:
        with urllib.request.urlopen("http://localhost:3000/api/public/health", timeout=5) as r:
            langfuse = r.status == 200
    except OSError:
        langfuse = False
    report(
        "OK" if langfuse else "WARN",
        "Langfuse up at localhost:3000 (tracing only)",
        "docker compose up -d langfuse",
    )


def newest_source_change() -> float:
    newest = 0.0
    for folder in ("src", "hooks"):
        for path in (ROOT / folder).rglob("*"):
            if path.is_file() and "__pycache__" not in path.parts:
                newest = max(newest, path.stat().st_mtime)
    return max(newest, (ROOT / "uv.lock").stat().st_mtime)


def check_images(config: dict[str, object]) -> None:
    networks = run("docker", "network", "ls", "--format", "{{.Name}}").stdout.split()
    report(
        "OK" if "builder-net" in networks else "FAIL",
        "network builder-net",
        "docker compose up -d llm-proxy (Compose creates it)",
    )
    report(
        "OK" if "staging-net" in networks else "FAIL",
        "network staging-net",
        "docker network create staging-net",
    )
    images = ["factory-builder", "factory-verifier"]
    extra = str(config.get("builder_image") or "")
    if extra and extra not in images:
        images.append(extra)
    newest = newest_source_change()
    for image in images:
        out = run("docker", "image", "inspect", image, "--format", "{{json .Created}}")
        if out.returncode != 0:
            report("FAIL", f"image {image}", "build the images: docs/setup.md, step 8")
            continue
        from datetime import datetime

        created = datetime.fromisoformat(json.loads(out.stdout).replace("Z", "+00:00"))
        stale = created.timestamp() < newest
        report(
            "WARN" if stale else "OK",
            f"image {image}" + (" (older than src/, hooks/, or uv.lock)" if stale else ""),
            "rebuild the images: docs/setup.md, step 8",
        )


def check_pack() -> None:
    out = run("uv", "run", "--env-file", ".env", "factory", "check", timeout=600)
    ready = out.returncode == 0 and out.stdout.lstrip().startswith("READY")
    first = (out.stdout or out.stderr).strip().splitlines()[:3]
    report("OK" if ready else "FAIL", "factory check prints READY", " | ".join(first))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--skip-pack-check", action="store_true", help="skip `factory check`")
    args = parser.parse_args(argv)
    env = read_env()
    check_tools()
    docker = check_docker()
    check_env(env)
    config = check_config()
    if env:
        check_database(env)
    if docker:
        check_services(env)
        check_images(config)
    if config and not args.skip_pack_check:
        check_pack()
    fails = [w for level, w in RESULTS if level == "FAIL"]
    warns = [w for level, w in RESULTS if level == "WARN"]
    print(f"\n{len(RESULTS) - len(fails) - len(warns)} OK, {len(warns)} WARN, {len(fails)} FAIL")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
