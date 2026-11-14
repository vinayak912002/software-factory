"""The LLM proxy allows exactly the models named in ``models.tiers`` (brief §7.17)."""

from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]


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
        # Any tier model may serve any tier name (decision 0019 routes all to Haiku for now),
        # but never a model outside the tiers.
        assert params["model"] in tier_backends
        assert params["api_key"] == "os.environ/ANTHROPIC_API_KEY"
