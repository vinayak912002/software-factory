"""Unit tests for factory.config (brief §6, §7.13, §7.16; decisions 0008, 0013)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from factory import config as config_module
from factory.config import ConfigError, FactoryConfig, get_config, load_config

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = REPO_ROOT / "factory.yaml.example"

ENV: dict[str, str] = {
    "LLM_PROXY_URL": "http://localhost:4000",
    "LLM_PROXY_ADMIN_KEY": "admin-key",
    "DATABASE_URL": "postgresql+psycopg://factory:factory@localhost:5432/factory",
}


def _template_data() -> dict[str, Any]:
    data = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _write(tmp_path: Path, data: dict[str, Any]) -> Path:
    path = tmp_path / "factory.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def _load(tmp_path: Path, data: dict[str, Any], env: dict[str, str] | None = None) -> FactoryConfig:
    return load_config(_write(tmp_path, data), environ=ENV if env is None else env)


# --- valid config ------------------------------------------------------------------


def test_template_loads_with_decision_0013_values() -> None:
    config = load_config(TEMPLATE, environ=ENV)
    assert config.escalation.reminder_hours == 0.5
    assert config.limits.task_budget_usd == 2.00
    assert {name: t.max_turns for name, t in config.models.tiers.items()} == {
        "strong": 20,
        "moderate": 40,
        "cheap": 60,
    }
    assert config.runtime.orchestrator == "host"
    assert config.github.dry_run is True
    assert config.env.llm_proxy_url == "http://localhost:4000"
    assert config.env.llm_proxy_admin_key.get_secret_value() == "admin-key"
    assert "admin-key" not in repr(config)


def test_runtime_defaults_to_host(tmp_path: Path) -> None:
    data = _template_data()
    del data["runtime"]
    assert _load(tmp_path, data).runtime.orchestrator == "host"


def test_runtime_container_accepted(tmp_path: Path) -> None:
    data = _template_data()
    data["runtime"] = {"orchestrator": "container"}
    assert _load(tmp_path, data).runtime.orchestrator == "container"


def test_runtime_other_value_rejected(tmp_path: Path) -> None:
    data = _template_data()
    data["runtime"] = {"orchestrator": "kubernetes"}
    with pytest.raises(ConfigError, match=r"runtime\.orchestrator"):
        _load(tmp_path, data)


# --- environment variables ---------------------------------------------------------


@pytest.mark.parametrize("missing", ["LLM_PROXY_URL", "LLM_PROXY_ADMIN_KEY", "DATABASE_URL"])
def test_missing_required_env_var(tmp_path: Path, missing: str) -> None:
    env = {k: v for k, v in ENV.items() if k != missing}
    with pytest.raises(ConfigError, match=missing):
        _load(tmp_path, _template_data(), env)


def test_blank_env_var_counts_as_missing(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="LLM_PROXY_ADMIN_KEY"):
        _load(tmp_path, _template_data(), {**ENV, "LLM_PROXY_ADMIN_KEY": "  "})


def test_all_problems_collected(tmp_path: Path) -> None:
    data = _template_data()
    data["escalation"]["reminder_hours"] = 0
    with pytest.raises(ConfigError) as info:
        _load(tmp_path, data, env={})
    text = str(info.value)
    for expected in ("LLM_PROXY_URL", "LLM_PROXY_ADMIN_KEY", "DATABASE_URL", "reminder_hours"):
        assert expected in text
    assert len(info.value.problems) == 4


def test_anthropic_api_key_never_required_or_read(tmp_path: Path) -> None:
    config = _load(tmp_path, _template_data(), {**ENV, "ANTHROPIC_API_KEY": "sk-provider"})
    assert "sk-provider" not in config.model_dump_json()
    assert "anthropic" not in " ".join(type(config.env).model_fields).lower()


def test_github_token_required_only_without_dry_run(tmp_path: Path) -> None:
    data = _template_data()
    data["github"] = {"dry_run": False}
    with pytest.raises(ConfigError, match="GITHUB_TOKEN"):
        _load(tmp_path, data)
    config = _load(tmp_path, data, {**ENV, "GITHUB_TOKEN": "ghp_x"})
    assert config.env.github_token is not None


def test_env_section_in_file_rejected(tmp_path: Path) -> None:
    data = _template_data()
    data["env"] = {"llm_proxy_url": "http://x"}
    with pytest.raises(ConfigError, match="environment variables"):
        _load(tmp_path, data)


# --- bad files ---------------------------------------------------------------------


def test_bad_yaml(tmp_path: Path) -> None:
    path = tmp_path / "factory.yaml"
    path.write_text("limits: [unclosed\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="not valid YAML"):
        load_config(path, environ=ENV)


def test_non_mapping_yaml(tmp_path: Path) -> None:
    path = tmp_path / "factory.yaml"
    path.write_text("- a\n- b\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="mapping"):
        load_config(path, environ=ENV)


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read"):
        load_config(tmp_path / "nope.yaml", environ=ENV)


def test_unknown_key_rejected(tmp_path: Path) -> None:
    data = _template_data()
    data["limits"]["budget_usd_typo"] = 1
    with pytest.raises(ConfigError, match="budget_usd_typo"):
        _load(tmp_path, data)


def test_missing_section_reported(tmp_path: Path) -> None:
    data = _template_data()
    del data["llm_proxy"]
    with pytest.raises(ConfigError, match="llm_proxy"):
        _load(tmp_path, data)


# --- reminder_hours (decision 0013) ------------------------------------------------


@pytest.mark.parametrize("hours", [0.25, 0.5, 1.5, 2])
def test_fractional_reminder_hours_accepted(tmp_path: Path, hours: float) -> None:
    data = _template_data()
    data["escalation"]["reminder_hours"] = hours
    assert _load(tmp_path, data).escalation.reminder_hours == hours


@pytest.mark.parametrize("hours", [0, -1, -0.5])
def test_zero_or_negative_reminder_hours_rejected(tmp_path: Path, hours: float) -> None:
    data = _template_data()
    data["escalation"]["reminder_hours"] = hours
    with pytest.raises(ConfigError, match="reminder_hours"):
        _load(tmp_path, data)


# --- model tiers (§7.16) -----------------------------------------------------------


def test_model_for_critic_is_strong_tier() -> None:
    config = load_config(TEMPLATE, environ=ENV)
    tier = config.model_for("critic")
    assert tier == config.models.tiers["strong"]
    assert tier.model == "claude-opus-5-5"
    assert tier.effort == "high"
    assert tier.max_turns == 20
    assert tier.price_per_mtok.input == 4.00
    assert tier.price_per_mtok.output == 20.00


def test_model_for_implementer_replan() -> None:
    config = load_config(TEMPLATE, environ=ENV)
    assert config.model_for("implementer") == config.models.tiers["cheap"]
    assert config.model_for("implementer", replan=True) == config.models.tiers["moderate"]
    assert config.model_for("fix", replan=True) == config.models.tiers["cheap"]


def test_model_for_unknown_role() -> None:
    config = load_config(TEMPLATE, environ=ENV)
    with pytest.raises(ConfigError, match="unknown role"):
        config.model_for("wizard")


def test_role_mapped_to_unknown_tier(tmp_path: Path) -> None:
    data = _template_data()
    data["models"]["roles"]["critic"] = "legendary"
    with pytest.raises(ConfigError, match="unknown tier 'legendary'"):
        _load(tmp_path, data)


def test_replan_tier_must_exist(tmp_path: Path) -> None:
    data = _template_data()
    data["models"]["implementer_replan_tier"] = "legendary"
    with pytest.raises(ConfigError, match="implementer_replan_tier"):
        _load(tmp_path, data)


def test_every_role_must_be_mapped(tmp_path: Path) -> None:
    data = _template_data()
    del data["models"]["roles"]["retro"]
    with pytest.raises(ConfigError, match="roles missing: retro"):
        _load(tmp_path, data)


def test_unknown_role_in_file_rejected(tmp_path: Path) -> None:
    data = _template_data()
    data["models"]["roles"]["wizard"] = "cheap"
    with pytest.raises(ConfigError, match="unknown roles: wizard"):
        _load(tmp_path, data)


# --- workspace paths (§7.13) -------------------------------------------------------


def test_workspace_root_resolves_against_config_folder(tmp_path: Path) -> None:
    config = _load(tmp_path, _template_data())
    assert config.workspace_root == (tmp_path / ".factory-workspace").resolve()
    assert config.workspace_root.is_absolute()


def test_workspace_root_defaults_when_omitted(tmp_path: Path) -> None:
    data = _template_data()
    del data["workspace_root"]
    config = _load(tmp_path, data)
    assert config.workspace_root == (tmp_path / ".factory-workspace").resolve()


def test_absolute_workspace_root_kept(tmp_path: Path) -> None:
    data = _template_data()
    data["workspace_root"] = str(tmp_path / "ws")
    assert _load(tmp_path, data).workspace_root == tmp_path / "ws"


def test_other_relative_paths_resolve_against_config_folder(tmp_path: Path) -> None:
    config = _load(tmp_path, _template_data())
    assert config.pack_path.is_absolute()
    assert config.pack_path.is_relative_to(tmp_path.resolve())
    assert config.jira.recording_dir.is_relative_to(tmp_path.resolve())


def test_workspace_path_helpers(tmp_path: Path) -> None:
    data = _template_data()
    data["workspace_root"] = str(tmp_path / "ws")
    config = _load(tmp_path, data)
    root = tmp_path / "ws"
    assert config.runs_dir("r1") == root / "runs" / "r1"
    assert config.worktrees_dir("r1") == root / "worktrees" / "r1"
    assert config.bundles_dir("r1", "S1") == root / "runs" / "r1" / "bundles" / "S1"
    assert config.rpi_dir("r1", "S1", "T1") == root / "runs" / "r1" / "rpi" / "S1" / "T1"
    assert config.jira_dir("r1") == root / "runs" / "r1" / "jira"
    assert config.holdout_dir() == root / "holdout"
    assert config.verifier_dir("r1") == root / "verifier" / "r1"


@pytest.mark.parametrize("bad", ["", ".", "..", "../x", "a/b", "a\\b"])
def test_path_helpers_reject_unsafe_ids(tmp_path: Path, bad: str) -> None:
    config = _load(tmp_path, _template_data())
    with pytest.raises(ValueError, match="safe path segment"):
        config.runs_dir(bad)
    with pytest.raises(ValueError, match="safe path segment"):
        config.rpi_dir("r1", "S1", bad)


# --- get_config --------------------------------------------------------------------


def test_get_config_uses_env_path_and_caches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path, _template_data())
    for key, value in ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv(config_module.CONFIG_ENV_VAR, str(path))
    get_config.cache_clear()
    try:
        first = get_config()
        assert first is get_config()
        assert first.workspace_root == (tmp_path / ".factory-workspace").resolve()
    finally:
        get_config.cache_clear()


# --- guards (decision 0032) --------------------------------------------------------


def test_guards_default_to_pypi_npm_and_crates_registries(tmp_path: Path) -> None:
    data = _template_data()
    del data["guards"]
    config = _load(tmp_path, data)
    assert config.guards.package_registries == list(config_module.DEFAULT_PACKAGE_REGISTRIES)
    assert "pypi.org" in config.guards.package_registries
    assert "registry.npmjs.org" in config.guards.package_registries
    assert "index.crates.io" in config.guards.package_registries


def test_template_lists_the_default_registries() -> None:
    config = load_config(TEMPLATE, environ=ENV)
    assert config.guards.package_registries == list(config_module.DEFAULT_PACKAGE_REGISTRIES)


@pytest.mark.parametrize("host", ["https://pypi.org", "PyPI.org", "pypi.org:443", "", " x"])
def test_guards_registry_must_be_a_bare_hostname(tmp_path: Path, host: str) -> None:
    data = _template_data()
    data["guards"] = {"package_registries": [host]}
    with pytest.raises(ConfigError, match="package_registries"):
        _load(tmp_path, data)


# --- story_minutes: optional, on by default (decision 0046) ----------------------------


def test_story_minutes_left_out_defaults_to_120(tmp_path: Path) -> None:
    data = _template_data()
    del data["limits"]["story_minutes"]
    assert _load(tmp_path, data).limits.story_minutes == 120


def test_story_minutes_null_turns_the_limit_off(tmp_path: Path) -> None:
    data = _template_data()
    data["limits"]["story_minutes"] = None
    assert _load(tmp_path, data).limits.story_minutes is None


@pytest.mark.parametrize("value", [0, -5])
def test_story_minutes_must_be_positive_when_set(tmp_path: Path, value: int) -> None:
    data = _template_data()
    data["limits"]["story_minutes"] = value
    with pytest.raises(ConfigError, match="story_minutes"):
        _load(tmp_path, data)
