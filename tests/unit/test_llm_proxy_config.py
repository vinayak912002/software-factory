"""The LLM proxy allows exactly the models named in ``models.tiers`` (brief §7.17)."""

from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]

# Backends outside Anthropic the owner approved, each with its only allowed base URL.
EXTERNAL_BACKENDS = {
    "openai/deepseek-v4-flash-0731:free": "https://crowllm.com/v1",  # decisions 0074, 0082
}


def _load(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_proxy_model_list_matches_tier_models() -> None:
    proxy = _load(ROOT / "containers" / "llm-proxy" / "config.yaml")
    factory = _load(ROOT / "factory.yaml.example")

    proxy_models = {entry["model_name"] for entry in proxy["model_list"]}
    tier_models = {tier["model"] for tier in factory["models"]["tiers"].values()}

    assert proxy_models == tier_models


def test_proxy_has_no_wildcard_and_reads_key_from_env() -> None:
    proxy = _load(ROOT / "containers" / "llm-proxy" / "config.yaml")
    factory = _load(ROOT / "factory.yaml.example")
    tier_backends = {f"anthropic/{tier['model']}" for tier in factory["models"]["tiers"].values()}

    for entry in proxy["model_list"]:
        assert "*" not in entry["model_name"]
        params = entry["litellm_params"]
        # Any tier model may serve any tier name, but never a model outside the tiers or the
        # owner-approved external backends (decision 0074 routes all to crowllm for now).
        if params["model"] in EXTERNAL_BACKENDS:
            assert params.get("api_base") == EXTERNAL_BACKENDS[params["model"]]
        else:
            assert params["model"] in tier_backends
            assert "api_base" not in params
        assert params["api_key"] == "os.environ/ANTHROPIC_API_KEY"


def test_haiku_prompts_stay_below_the_100k_price_step() -> None:
    # Claude Haiku 5.5 costs 5x more for prompts above 100K tokens (decision 0083).
    proxy = _load(ROOT / "containers" / "llm-proxy" / "config.yaml")

    assert proxy["router_settings"]["enable_pre_call_checks"] is True
    for entry in proxy["model_list"]:
        if entry["litellm_params"]["model"] == "anthropic/claude-haiku-5-5":
            assert entry["model_info"]["max_input_tokens"] < 100_000
