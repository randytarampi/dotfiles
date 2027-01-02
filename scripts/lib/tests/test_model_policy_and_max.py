"""Generic nonstandard-policy gating and the explicit max preset."""

import argparse
import importlib.util
import json
import os
from pathlib import Path

import cli_helpers
import provider_endpoints
import provider_readiness
import tier_registry

ROOT = Path(__file__).resolve().parents[3]
SLIM = json.loads(
    (ROOT / "configs/opencode/oh-my-opencode-slim.json").read_text(encoding="utf-8")
)
FLAG = provider_endpoints.NONSTANDARD_DATA_POLICY_ENV


def _configure_opencode():
    spec = importlib.util.spec_from_file_location(
        "configure_opencode_policy_test", ROOT / "scripts/configure-opencode.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_preview_models_excluded_by_default_and_region_gated():
    assert provider_endpoints.provider_models("mistral", {}) == [
        "mistral-large-4",
        "mistral-small-latest",
    ]
    global_models = provider_endpoints.provider_models(
        "mistral", {FLAG: "1", "DOTFILES_MISTRAL_REGION": "global"}
    )
    assert global_models == [
        "mistral-5-0-flash",
        "mistral-5-0-nano",
        "mistral-large-4",
        "mistral-small-latest",
    ]
    eu_models = provider_endpoints.provider_models(
        "mistral", {FLAG: "true", "DOTFILES_MISTRAL_REGION": "eu"}
    )
    assert eu_models == global_models
    assert provider_endpoints.provider_models(
        "mistral", {FLAG: "1", "DOTFILES_MISTRAL_REGION": "us"}
    ) == ["mistral-small-latest"]


def test_policy_metadata_is_provider_agnostic_and_fail_closed():
    assert provider_endpoints.model_policy_allowed({"data_policy": "standard"}, {})
    assert not provider_endpoints.model_policy_allowed(
        {"data_policy": "nonstandard"}, {}
    )
    assert provider_endpoints.model_policy_allowed(
        {"data_policy": "nonstandard"}, {FLAG: "1"}
    )
    assert not provider_endpoints.model_policy_allowed(
        {"data_policy": "future_policy"}, {"ACME_ALLOW_FUTURE_POLICY": "1"}
    )
    original = provider_endpoints.DATA_POLICY_ENV_FLAGS
    provider_endpoints.DATA_POLICY_ENV_FLAGS = {
        **original,
        "future_policy": "ACME_ALLOW_FUTURE_POLICY",
    }
    try:
        assert provider_endpoints.model_policy_allowed(
            {"data_policy": "future_policy"}, {"ACME_ALLOW_FUTURE_POLICY": "1"}
        )
        assert not provider_endpoints.model_policy_allowed(
            {"data_policy": "future_policy"}, {}
        )
    finally:
        provider_endpoints.DATA_POLICY_ENV_FLAGS = original


def test_policy_replacements_and_balance_for_pro_and_max():
    assert provider_endpoints.policy_model_replacements({}) == {}
    on = {FLAG: "1"}
    replacements = provider_endpoints.policy_model_replacements(on)
    assert (
        replacements["mistral/mistral-large-4"]["model"] == "mistral/mistral-5-0-flash"
    )
    assert replacements["mistral/mistral-large-4"]["variant_map"] == {"medium": "high"}
    assert (
        replacements["mistral/mistral-small-latest"]["model"]
        == "mistral/mistral-5-0-nano"
    )
    assert (
        provider_endpoints.policy_model_replacements(
            {FLAG: "1", "DOTFILES_MISTRAL_REGION": "us"}
        )
        == {}
    )
    unchanged = provider_endpoints.apply_policy_preset_balance(SLIM, {})
    assert unchanged is SLIM
    balanced = provider_endpoints.apply_policy_preset_balance(SLIM, on)
    for preset_name in ("pro", "max"):
        preset = balanced["presets"][preset_name]
        assert preset["explorer"]["model"] == "mistral/mistral-5-0-flash"
        assert preset["explorer"]["variant"] == "high"
        assert preset["observer"]["model"] == "mistral/mistral-5-0-nano"
        tier = balanced["_tiers"][preset_name]
        assert tier["council"]["presets"][preset_name]["gamma"]["model"] == (
            "mistral/mistral-5-0-flash"
        )
        assert tier["fallback"]["librarian"] == ["mistral/mistral-5-0-nano"]
        assert "mistral-5-0-flash" in json.dumps(preset)
        assert "mistral-5-0-nano" in json.dumps(preset)
        assert "mistral-5-0-" not in json.dumps(SLIM["presets"][preset_name])
    assert (
        balanced["presets"]["pro"]["designer"]["model"] == "mistral/mistral-5-0-flash"
    )
    assert (
        balanced["presets"]["max"]["designer"]["model"] == "anthropic/claude-sonnet-5-6"
    )


def test_max_preset_contract_and_readiness_never_auto_selected():
    preset = SLIM["presets"]["max"]
    assert preset["orchestrator"]["model"] == "anthropic/claude-sonnet-5-6"
    assert preset["oracle"]["model"] == "openai/gpt-6.2-sol"
    assert preset["librarian"]["model"] == "ollama-cloud/deepseek-v4.1-flash"
    assert preset["explorer"]["model"] == "mistral/mistral-large-4"
    assert preset["designer"]["model"] == "anthropic/claude-sonnet-5-6"
    assert preset["fixer"]["model"] == "openai/gpt-6.2-sol"
    assert preset["observer"]["model"] == "mistral/mistral-small-latest"
    assert preset["council"]["model"] == "ollama-cloud/kimi-k3.1-pro"
    assert preset["marketplace"]["agents"]
    tier = SLIM["_tiers"]["max"]
    assert tier["council"]["default_preset"] == "max"
    seats = tier["council"]["presets"]["max"]
    assert seats["alpha"]["model"] == "anthropic/claude-sonnet-5-6"
    assert seats["beta"]["model"] == "openai/gpt-6.2-sol"
    assert seats["gamma"]["model"] == "mistral/mistral-large-4"
    env = {
        "OLLAMA_API_KEY": "x",
        "OPENAI_API_KEY": "x",
        "ANTHROPIC_API_KEY": "x",
        "MISTRAL_API_KEY": "x",
    }
    assert provider_readiness.is_preset_ready("max", env) is True
    assert (
        provider_readiness.is_preset_ready(
            "max", {**env, "DOTFILES_MISTRAL_REGION": "us"}
        )
        is False
    )
    assert provider_readiness.get_tier_recommendation(env) != "max"


def test_max_and_provider_isolation_in_configure_opencode():
    configure = _configure_opencode()
    assert tier_registry.is_max_mixed_preset("max")
    assert tier_registry.excludes_local_ollama("max")
    config = {
        "providers": {
            "mistral": {},
            "ollama-cloud": {},
            "openai": {},
            "anthropic": {},
            "google": {},
            "groq": {},
            "ollama": {},
        },
        "disabled_providers": [],
    }
    result = configure.isolate_mistral_preset_providers(config, "max", {})
    assert set(result["providers"]) == {
        "mistral",
        "ollama-cloud",
        "openai",
        "anthropic",
    }
    assert set(result["disabled_providers"]) == {"google", "groq", "ollama"}
    pro = {"providers": {"mistral": {}, "ollama-cloud": {}, "openai": {}, "google": {}}}
    result = configure.isolate_mistral_preset_providers(pro, "pro", {})
    assert set(result["providers"]) == {"mistral", "ollama-cloud", "openai"}


def test_data_policy_cli_helper_sets_env_and_forwards():
    parser = argparse.ArgumentParser()
    cli_helpers.add_data_policy_args(parser)
    args = parser.parse_args(["--allow-nonstandard-data-policy-models"])
    original = os.environ.pop(FLAG, None)
    try:
        cli_helpers.enable_data_policy_cli(args)
        assert os.environ[FLAG] == "1"
        assert cli_helpers.forward_data_policy_args(args) == [
            "--allow-nonstandard-data-policy-models"
        ]
        default = parser.parse_args([])
        os.environ.pop(FLAG, None)
        cli_helpers.enable_data_policy_cli(default)
        assert FLAG not in os.environ
        assert cli_helpers.forward_data_policy_args(default) == []
    finally:
        if original is None:
            os.environ.pop(FLAG, None)
        else:
            os.environ[FLAG] = original


def test_gateway_ref_filtering_and_policy_ref_helpers():
    refs = {
        "mistral/mistral-large-4": "mistral/mistral-large-4",
        "mistral/mistral-small-latest": "mistral/mistral-small-latest",
        "mistral/mistral-5-0-flash": "mistral/mistral-5-0-flash",
        "mistral/mistral-5-0-nano": "mistral/mistral-5-0-nano",
        "openai/gpt-6.2-sol": "openai/gpt-6.2-sol",
    }
    assert set(provider_endpoints.filter_allowed_model_refs(refs, {})) == {
        "mistral/mistral-large-4",
        "mistral/mistral-small-latest",
        "openai/gpt-6.2-sol",
    }
    assert provider_endpoints.model_ref_policy_allowed(
        "mistral/mistral-5-0-flash", {FLAG: "1"}
    )
    assert not provider_endpoints.model_ref_policy_allowed(
        "mistral/mistral-5-0-flash", {FLAG: "1", "DOTFILES_MISTRAL_REGION": "us"}
    )
    assert provider_endpoints.model_ref_is_nonstandard("mistral/mistral-5-0-flash")
    assert not provider_endpoints.model_ref_is_nonstandard("mistral/mistral-large-4")


def test_direct_opencode_skip_tier_keeps_dormant_policy_presets_standard(
    tmp_path, monkeypatch
):
    configure = _configure_opencode()
    config_dir = tmp_path / "opencode"
    config_dir.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("OPENCODE_DIR", str(config_dir))
    monkeypatch.setenv("DOTFILES_USE_LITELLM_PROXY", "0")
    monkeypatch.setenv("DOTFILES_RUN_LITELLM_SETUP", "0")
    monkeypatch.setenv("DOTFILES_ALLOW_NONSTANDARD_DATA_POLICY_MODELS", "1")
    monkeypatch.setenv("DOTFILES_MISTRAL_REGION", "global")
    monkeypatch.setenv("OLLAMA_API_KEY", "test-key")
    for name in (
        "DOTFILES_OPENCODE_TIER",
        "DOTFILES_LOCAL_FALLBACK_PRESET",
        "DOTFILES_OPTIONAL_INFERENCE_PROVIDERS",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "MISTRAL_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(configure, "load_env", lambda *args: False)
    monkeypatch.setattr(configure, "list_local_ollama_models", lambda: [])
    monkeypatch.setattr(configure, "fetch_models_dev", lambda: {})
    monkeypatch.setattr(configure, "build_opencode_server_config", lambda: None)
    monkeypatch.setattr(
        configure, "active_plugin_specs", lambda: ["@plannotator/opencode@test"]
    )
    monkeypatch.setattr(
        configure, "plugin_specs", lambda: ["@plannotator/opencode@test"]
    )
    monkeypatch.setattr(
        configure, "get_preset_providers", lambda *args: {"ollama-cloud"}
    )
    monkeypatch.setattr(configure, "get_litellm_proxy_mode", lambda: False)
    monkeypatch.setattr(
        configure,
        "is_meridian_configured",
        lambda: False,
        raising=False,
    )
    monkeypatch.setattr(
        configure.sys,
        "argv",
        [
            "configure-opencode.py",
            "--mode",
            "global",
            "--preset",
            "ollama",
            "--skip",
            "mcps,acp-agents,tier,voice,dcp,marketplace",
            "--allow-nonstandard-data-policy-models",
        ],
    )
    configure.main.__wrapped__()
    written = json.loads(
        (config_dir / "oh-my-opencode-slim.json").read_text(encoding="utf-8")
    )
    opencode = json.loads((config_dir / "opencode.json").read_text(encoding="utf-8"))
    assert set(opencode.get("providers", {})) == {"ollama-cloud"}
    assert "mistral-5-0-flash" not in json.dumps(written)
    assert "mistral-5-0-nano" not in json.dumps(written)
    assert written["presets"]["pro"]["explorer"]["model"] == "mistral/mistral-large-4"
    assert written["presets"]["max"]["explorer"]["model"] == "mistral/mistral-large-4"


def test_direct_opencode_skip_tier_refuses_unroutable_requested_preview(
    tmp_path, monkeypatch
):
    configure = _configure_opencode()
    config_dir = tmp_path / "opencode"
    config_dir.mkdir()
    prior_slim = '{"preset": "ollama", "presets": {"ollama": {}}}\n'
    prior_opencode = '{"model": "prior/model"}\n'
    (config_dir / "oh-my-opencode-slim.json").write_text(prior_slim, encoding="utf-8")
    (config_dir / "opencode.json").write_text(prior_opencode, encoding="utf-8")
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("OPENCODE_DIR", str(config_dir))
    monkeypatch.setenv("DOTFILES_USE_LITELLM_PROXY", "0")
    monkeypatch.setenv("DOTFILES_RUN_LITELLM_SETUP", "0")
    monkeypatch.setenv("DOTFILES_ALLOW_NONSTANDARD_DATA_POLICY_MODELS", "1")
    monkeypatch.setenv("DOTFILES_MISTRAL_REGION", "global")
    monkeypatch.setenv("OLLAMA_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.delenv("MISTRAL_API_KEY", raising=False)
    for name in (
        "DOTFILES_OPENCODE_TIER",
        "DOTFILES_LOCAL_FALLBACK_PRESET",
        "DOTFILES_OPTIONAL_INFERENCE_PROVIDERS",
        "ANTHROPIC_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(configure, "load_env", lambda *args: False)
    monkeypatch.setattr(configure, "list_local_ollama_models", lambda: [])
    monkeypatch.setattr(configure, "fetch_models_dev", lambda: {})
    monkeypatch.setattr(configure, "build_opencode_server_config", lambda: None)
    monkeypatch.setattr(
        configure, "active_plugin_specs", lambda: ["@plannotator/opencode@test"]
    )
    monkeypatch.setattr(
        configure, "plugin_specs", lambda: ["@plannotator/opencode@test"]
    )
    monkeypatch.setattr(
        configure, "get_preset_providers", lambda *args: {"ollama-cloud", "openai"}
    )
    monkeypatch.setattr(configure, "get_litellm_proxy_mode", lambda: False)
    monkeypatch.setattr(
        configure, "is_meridian_configured", lambda: False, raising=False
    )
    monkeypatch.setattr(
        configure.sys,
        "argv",
        [
            "configure-opencode.py",
            "--mode",
            "global",
            "--preset",
            "pro",
            "--skip",
            "mcps,acp-agents,tier,voice,dcp,marketplace",
            "--allow-nonstandard-data-policy-models",
        ],
    )
    try:
        configure.main.__wrapped__()
    except SystemExit as error:
        assert error.code == 1
    else:
        raise AssertionError("unroutable requested preview was installed")
    assert (config_dir / "oh-my-opencode-slim.json").read_text(
        encoding="utf-8"
    ) == prior_slim
    assert (config_dir / "opencode.json").read_text(encoding="utf-8") == prior_opencode
