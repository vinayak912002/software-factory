"""Builder image paths and the in-container spec server config (E1-S5-T1)."""

from __future__ import annotations

from pathlib import Path

from factory.agents import builder_image

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = REPO_ROOT / "containers" / "builder" / "Dockerfile"


def test_spec_server_config_uses_container_paths() -> None:
    assert builder_image.spec_server_config() == {
        "spec": {
            "command": "/opt/factory/.venv/bin/python",
            "args": [
                "-m",
                "factory.spec.mcp_server",
                "--pack",
                "/pack",
                "--questions-dir",
                "/questions",
            ],
        }
    }


def test_paths_stay_linux_paths() -> None:
    # Never pathlib on the host: on Windows, Path("/pack") would print as \pack.
    for value in (
        builder_image.WORKSPACE,
        builder_image.PACK,
        builder_image.BUNDLE,
        builder_image.QUESTIONS,
        builder_image.PYTHON,
        builder_image.HOOKS,
    ):
        assert isinstance(value, str)
        assert value.startswith("/")
        assert "\\" not in value


def test_dockerfile_creates_the_paths_and_user() -> None:
    text = DOCKERFILE.read_text(encoding="utf-8")

    assert "USER builder" in text
    assert "WORKDIR /workspace" in text
    instructions = [line.split()[0] for line in text.splitlines() if line and line[0].isalpha()]
    assert "VOLUME" not in instructions  # a forgotten mount must not become an empty volume
    for path in (builder_image.PACK, builder_image.BUNDLE):
        assert path in text
    assert "-o builder -g builder /workspace /questions" in text


def test_uid_and_home_match_the_dockerfile() -> None:
    # The test runner's tmpfs HOME is owned by this uid and gid (decision 0033).
    text = DOCKERFILE.read_text(encoding="utf-8")
    assert f"useradd --create-home --uid {builder_image.UID} --user-group" in text
    assert builder_image.GID == builder_image.UID  # --user-group gives the same id
    assert f"/home/{builder_image.USER}" == builder_image.HOME
