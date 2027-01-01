"""Optional inference boundaries: account binding, strict-free scope and aliases."""

import importlib.util
import json
import os
import re
import subprocess
import sys
import textwrap
from unittest.mock import patch
from pathlib import Path

import pytest

import litellm_config
from provider_endpoints import (
    OPTIONAL_INFERENCE_PROVIDERS,
    provider_base_url,
    provider_models,
    selected_optional_providers,
)

ROOT = Path(__file__).resolve().parents[3]


def test_optional_providers_absent_without_opt_in():
    assert selected_optional_providers({}) == {}
    for provider in OPTIONAL_INFERENCE_PROVIDERS:
        assert provider_models(provider)
    # A generic preset does not implicitly expose Mistral; first-class Mistral
    # presets include the route when selected.
    assert selected_optional_providers({"MISTRAL_API_KEY": "synthetic"}) == {}
    assert selected_optional_providers(
        {"MISTRAL_API_KEY": "synthetic"}, preset="mistral"
    ) == {"mistral": "https://api.mistral.ai/v1"}


def test_optional_providers_ignore_missing_credentials_without_poisoning_others():
    selected = selected_optional_providers(
        {
            "DOTFILES_OPTIONAL_INFERENCE_PROVIDERS": "groq,mistral",
            "GROQ_API_KEY": "synthetic",
        }
    )
    assert selected == {"groq": "https://api.groq.com/openai/v1"}


@pytest.mark.parametrize(
    "selector",
    ("unknown", "groq,groq", "groq,", ",mistral"),
)
def test_optional_provider_gate_rejects_ambiguous_selectors(selector):
    with pytest.raises(ValueError):
        selected_optional_providers({"DOTFILES_OPTIONAL_INFERENCE_PROVIDERS": selector})


def test_cloudflare_endpoint_is_account_bound_and_constant_origin():
    account = "a" * 32
    env = {
        "DOTFILES_OPTIONAL_INFERENCE_PROVIDERS": "cloudflare",
        "CLOUDFLARE_API_TOKEN": "synthetic",
        "CLOUDFLARE_ACCOUNT_ID": account,
    }
    assert selected_optional_providers(env) == {
        "cloudflare": (
            "https://api.cloudflare.com/client/v4/accounts/" f"{account}/ai/v1"
        )
    }
    assert provider_base_url("cloudflare", env).startswith(
        "https://api.cloudflare.com/"
    )


@pytest.mark.parametrize("account", ("invalid", "a" * 31, "a" * 33, "a" * 32 + "/"))
def test_cloudflare_account_path_injection_is_rejected(account):
    with pytest.raises(ValueError):
        selected_optional_providers(
            {
                "DOTFILES_OPTIONAL_INFERENCE_PROVIDERS": "cloudflare",
                "CLOUDFLARE_API_TOKEN": "synthetic",
                "CLOUDFLARE_ACCOUNT_ID": account,
            }
        )


def test_full_scope_produces_qualified_aliases_without_key_disclosure(monkeypatch):
    monkeypatch.setattr(litellm_config, "active_engines", lambda: [])
    env = {
        "DOTFILES_OPTIONAL_INFERENCE_PROVIDERS": "groq,mistral,cloudflare,nvidia-nim",
        "DOTFILES_LITELLM_CATALOGUE_SCOPE": "full",
        "GROQ_API_KEY": "synthetic-groq",
        "MISTRAL_API_KEY": "synthetic-mistral",
        "CLOUDFLARE_API_TOKEN": "synthetic-cloudflare",
        "CLOUDFLARE_ACCOUNT_ID": "a" * 32,
        "NVIDIA_NIM_API_KEY": "synthetic-nvidia",
    }
    aliases = {
        row["model_name"]: row["litellm_params"]
        for row in litellm_config.compute_model_list(env)
    }
    for provider in OPTIONAL_INFERENCE_PROVIDERS:
        for model in provider_models(provider):
            alias = f"{provider}/{model}"
            assert alias in aliases
            params = aliases[alias]
            assert params["api_key"] == (
                f"os.environ/{litellm_config.PROVIDER_ENDPOINTS[provider]['apiKeyEnv']}"
            )
    assert (
        aliases["nvidia-nim/openai/gpt-oss-20b"]["model"]
        == "nvidia_nim/openai/gpt-oss-20b"
    )
    assert (
        aliases["cloudflare/@cf/meta/llama-3.1-8b-instruct-fp8"]["model"]
        == "cloudflare/@cf/meta/llama-3.1-8b-instruct-fp8"
    )
    assert "synthetic-" not in json.dumps(aliases)


def test_free_scope_does_not_advertise_unqualified_optional_models(monkeypatch):
    monkeypatch.setattr(litellm_config, "active_engines", lambda: [])
    entries = litellm_config.compute_model_list(
        {
            "DOTFILES_OPTIONAL_INFERENCE_PROVIDERS": "groq",
            "DOTFILES_LITELLM_CATALOGUE_SCOPE": "free",
            "GROQ_API_KEY": "synthetic",
        }
    )
    assert not any(row["model_name"].startswith("groq/") for row in entries)


def test_review_action_keeps_trusted_model_selection_and_no_push_guards():
    workflow = (ROOT / ".github/workflows/agentic-review.yml").read_text(
        encoding="utf-8"
    )
    assert 'default: "free"' in workflow
    assert "steps.review_model.outputs.model" in workflow
    assert "--pool=" in workflow
    assert "CLOUDFLARE_ACCOUNT_ID: ${{ vars.CLOUDFLARE_ACCOUNT_ID }}" in workflow
    assert "HAS_MISTRAL_KEY" in workflow
    assert "HAS_GROQ_KEY" in workflow
    assert "TRUSTED_DOTFILES" in workflow
    assert 'config["permissions"] = readonly' in workflow
    assert "opencode run --standalone --archived --format json" in workflow
    assert "opencode_publish:" in workflow
    assert "NVIDIA NIM review requires explicit development-use approval" in workflow


def _run_review_model_setup(tmp_path, **overrides):
    """Execute the exact trusted workflow's embedded selector without secrets."""
    import yaml

    workflow = yaml.safe_load(
        (ROOT / ".github/workflows/agentic-review.yml").read_text(encoding="utf-8")
    )
    step = next(
        item
        for item in workflow["jobs"]["opencode"]["steps"]
        if item.get("name") == "Configure read-only OpenCode v2 review agent"
    )
    match = re.search(
        r"^          python3 - <<'PY'\n(?P<code>.*?)^          PY$",
        step["run"],
        re.MULTILINE | re.DOTALL,
    )
    # run is dedented by YAML; execute its embedded Python script directly.
    script = step["run"].split("python3 - <<'PY'\n", 1)[1].rsplit("\nPY", 1)[0]
    root = tmp_path
    root.joinpath("configs/opencode/ci").mkdir(parents=True)
    root.joinpath("configs/opencode/ci/opencode.json").write_text(
        (ROOT / "configs/opencode/ci/opencode.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    envfile = tmp_path / "github-env"
    outfile = tmp_path / "github-output"
    env = {
        **os.environ,
        "TRUSTED_DOTFILES": str(root),
        "RUNNER_TEMP": str(tmp_path),
        "GITHUB_ENV": str(envfile),
        "GITHUB_OUTPUT": str(outfile),
        "REVIEW_INFERENCE_PROVIDER": "free",
        "REVIEW_ALLOW_NVIDIA": "false",
        "HAS_MISTRAL_KEY": "false",
        "HAS_CLOUDFLARE_KEY": "false",
        "HAS_GROQ_KEY": "false",
        "HAS_NVIDIA_NIM_KEY": "false",
        "HAS_OPENCODE_KEY": "false",
        "CLOUDFLARE_ACCOUNT_ID": "",
        **overrides,
    }
    result = subprocess.run(
        [sys.executable, "-c", script],
        text=True,
        capture_output=True,
        check=False,
        env=env,
        cwd=tmp_path,
    )
    if result.returncode:
        return result, {}, {}
    config = json.loads((tmp_path / "opencode-review-config.json").read_text())
    emitted = dict(
        line.split("=", 1) for line in outfile.read_text(encoding="utf-8").splitlines()
    )
    return result, config, emitted


def test_review_free_without_provider_keys_fails_closed(tmp_path):
    result, config, output = _run_review_model_setup(tmp_path)
    assert result.returncode != 0
    assert "No free review provider credential available" in result.stderr
    assert config == {} and output == {}


def test_review_free_prefers_direct_opencode_when_zen_key_present(tmp_path):
    result, config, output = _run_review_model_setup(
        tmp_path,
        HAS_OPENCODE_KEY="true",
        HAS_MISTRAL_KEY="true",
    )
    assert result.returncode == 0, result.stderr
    assert config["model"] == "opencode/big-pickle"
    assert output["selected_provider"] == "opencode"
    assert "review-free" not in config.get("providers", {})
    assert not (tmp_path / "review-free-litellm.json").exists()


def test_review_free_uses_credentialed_mistral_primary_without_secret_literal(tmp_path):
    result, config, output = _run_review_model_setup(
        tmp_path,
        HAS_MISTRAL_KEY="true",
    )
    assert result.returncode == 0, result.stderr
    assert config["model"] == "mistral/mistral-small-latest"
    assert output["selected_provider"] == "mistral"
    assert config["providers"]["mistral"]["settings"]["apiKey"] == (
        "{env:MISTRAL_API_KEY}"
    )


def test_review_free_uses_account_bound_cloudflare_with_key(tmp_path):
    account = "b" * 32
    result, config, output = _run_review_model_setup(
        tmp_path,
        HAS_CLOUDFLARE_KEY="true",
        CLOUDFLARE_ACCOUNT_ID=account,
    )
    assert result.returncode == 0, result.stderr
    assert output["selected_provider"] == "cloudflare"
    assert config["model"].startswith("cloudflare/")
    assert config["providers"]["cloudflare"]["settings"]["baseURL"].endswith(
        f"/accounts/{account}/ai/v1"
    )


def test_review_nim_is_rejected_without_explicit_approval(tmp_path):
    result, _, _ = _run_review_model_setup(
        tmp_path,
        REVIEW_INFERENCE_PROVIDER="nvidia-nim",
        HAS_NVIDIA_NIM_KEY="true",
    )
    assert result.returncode != 0
    assert "development-use approval" in result.stderr


def test_review_cloudflare_rejects_malformed_account(tmp_path):
    result, _, _ = _run_review_model_setup(
        tmp_path,
        REVIEW_INFERENCE_PROVIDER="cloudflare",
        HAS_CLOUDFLARE_KEY="true",
        CLOUDFLARE_ACCOUNT_ID="not-valid",
    )
    assert result.returncode != 0
    assert "Invalid Cloudflare account ID" in result.stderr


def test_review_free_prefers_direct_provider_order_without_router(tmp_path):
    result, config, output = _run_review_model_setup(
        tmp_path,
        HAS_MISTRAL_KEY="true",
        HAS_GROQ_KEY="true",
        HAS_NVIDIA_NIM_KEY="true",
        HAS_OPENCODE_KEY="true",
    )
    assert result.returncode == 0, result.stderr
    assert output["selected_provider"] == "opencode"
    assert config["model"] == "opencode/big-pickle"
    assert "review-free" not in config.get("providers", {})
    assert not (tmp_path / "review-free-litellm.json").exists()
    assert config["default_agent"] == "review"
    assert config["permissions"][0] == {
        "action": "*",
        "resource": "*",
        "effect": "deny",
    }


def test_review_free_selects_mistral_before_unused_cloudflare(tmp_path):
    account = "c" * 32
    result, config, output = _run_review_model_setup(
        tmp_path,
        HAS_MISTRAL_KEY="true",
        HAS_CLOUDFLARE_KEY="true",
        CLOUDFLARE_ACCOUNT_ID=account,
    )
    assert result.returncode == 0, result.stderr
    assert output["selected_provider"] == "mistral"
    assert config["model"] == "mistral/mistral-small-latest"
    assert not (tmp_path / "review-free-litellm.json").exists()


def test_review_free_invalid_cloudflare_account_fails_closed(tmp_path):
    result, _, _ = _run_review_model_setup(
        tmp_path,
        HAS_CLOUDFLARE_KEY="true",
        CLOUDFLARE_ACCOUNT_ID="invalid",
    )
    assert result.returncode != 0
    assert "Invalid Cloudflare account ID" in result.stderr


def test_review_workflow_uses_direct_provider_connections_only():
    workflow = (ROOT / ".github/workflows/agentic-review.yml").read_text(
        encoding="utf-8"
    )
    assert "litellm" not in workflow.lower()
    assert "review-free" not in workflow
    assert "127.0.0.1:4907" not in workflow
    assert "Execute isolated read-only OpenCode v2" in workflow
    assert "OPENCODE_CONFIG_DIR=" in workflow
    assert "selected_provider == 'opencode' && secrets.OPENCODE_API_KEY" in workflow
    assert "selected_provider == 'mistral' && secrets.MISTRAL_API_KEY" in workflow
    assert "selected_provider == 'groq' && secrets.GROQ_API_KEY" in workflow
    assert (
        "selected_provider == 'cloudflare' && secrets.CLOUDFLARE_API_TOKEN" in workflow
    )


def test_review_v2_source_and_runtime_are_v2_only(
    tmp_path,
):
    fixture = json.loads(
        (ROOT / "configs/opencode/ci/opencode.json").read_text(encoding="utf-8")
    )
    assert "provider" not in fixture
    assert fixture["providers"]["opencode"]["package"] == (
        "aisdk:@ai-sdk/openai-compatible"
    )
    for provider in fixture["providers"].values():
        assert "npm" not in provider and "options" not in provider

    for route, overrides in (
        (
            "mistral",
            {"REVIEW_INFERENCE_PROVIDER": "mistral", "HAS_MISTRAL_KEY": "true"},
        ),
        (
            "groq",
            {"REVIEW_INFERENCE_PROVIDER": "groq", "HAS_GROQ_KEY": "true"},
        ),
    ):
        target = tmp_path / route
        target.mkdir()
        result, config, output = _run_review_model_setup(target, **overrides)
        assert result.returncode == 0, result.stderr
        assert output["selected_provider"] == route
        entry = config["providers"][route]
        assert entry["package"] == "aisdk:@ai-sdk/openai-compatible"
        assert entry["settings"]["baseURL"].startswith("http")
        assert "npm" not in entry and "options" not in entry
        assert "provider" not in config
        assert "permission" not in config
        assert "agent" not in config
        assert config["default_agent"] == "review"
        assert config["mcp"] == {}
        assert config["plugins"] == []
        assert config["permissions"][0] == {
            "action": "*",
            "resource": "*",
            "effect": "deny",
        }


def test_mistral_region_defaults_to_global_and_rejects_invalid_values():
    from provider_endpoints import mistral_base_url, mistral_region

    assert mistral_region({}) == "global"
    assert mistral_region({"DOTFILES_MISTRAL_REGION": ""}) == "global"
    assert mistral_base_url({}) == "https://api.mistral.ai/v1"
    assert (
        mistral_base_url({"DOTFILES_MISTRAL_REGION": "eu"})
        == "https://api.eu.mistral.ai/v1"
    )
    assert (
        mistral_base_url({"DOTFILES_MISTRAL_REGION": "US"})
        == "https://api.us.mistral.ai/v1"
    )
    with pytest.raises(ValueError, match="DOTFILES_MISTRAL_REGION"):
        mistral_base_url({"DOTFILES_MISTRAL_REGION": "eu-west-1"})


@pytest.mark.parametrize(
    "region,expected",
    [
        ("", "https://api.mistral.ai/v1"),
        ("global", "https://api.mistral.ai/v1"),
        ("eu", "https://api.eu.mistral.ai/v1"),
        ("us", "https://api.us.mistral.ai/v1"),
    ],
)
def test_selected_mistral_route_uses_validated_region_origin(region, expected):
    env = {
        "DOTFILES_OPTIONAL_INFERENCE_PROVIDERS": "mistral",
        "MISTRAL_API_KEY": "synthetic",
    }
    if region:
        env["DOTFILES_MISTRAL_REGION"] = region
    assert selected_optional_providers(env) == {"mistral": expected}


def test_invalid_mistral_region_fails_closed_even_with_key_and_no_route():
    with pytest.raises(ValueError, match="DOTFILES_MISTRAL_REGION"):
        selected_optional_providers(
            {
                "DOTFILES_OPTIONAL_INFERENCE_PROVIDERS": "mistral",
                "MISTRAL_API_KEY": "synthetic",
                "DOTFILES_MISTRAL_REGION": "invalid",
            }
        )


def test_mistral_region_reaches_litellm_gateway_alias(monkeypatch):
    monkeypatch.setattr(litellm_config, "active_engines", lambda: [])
    env = {
        "DOTFILES_OPTIONAL_INFERENCE_PROVIDERS": "mistral",
        "DOTFILES_LITELLM_CATALOGUE_SCOPE": "full",
        "MISTRAL_API_KEY": "synthetic",
        "DOTFILES_MISTRAL_REGION": "eu",
    }
    aliases = {
        row["model_name"]: row["litellm_params"]
        for row in litellm_config.compute_model_list(env)
    }
    assert all(
        aliases[f"mistral/{model}"]["api_base"] == "https://api.eu.mistral.ai/v1"
        for model in provider_models("mistral")
    )
    with pytest.raises(ValueError, match="DOTFILES_MISTRAL_REGION"):
        litellm_config.compute_model_list({**env, "DOTFILES_MISTRAL_REGION": "invalid"})


@pytest.mark.parametrize(
    "region,expected_prefix",
    [
        ("global", "https://api.mistral.ai/"),
        ("eu", "https://api.eu.mistral.ai/"),
        ("us", "https://api.us.mistral.ai/"),
    ],
)
def test_mistral_region_reaches_junie_provider_config(
    monkeypatch, region, expected_prefix
):
    import importlib.util

    script = ROOT / "scripts" / "generate-jetbrains-profiles.py"
    spec = importlib.util.spec_from_file_location("jetbrains_profiles_region", script)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setenv("DOTFILES_OPTIONAL_INFERENCE_PROVIDERS", "mistral")
    monkeypatch.setenv("MISTRAL_API_KEY", "synthetic")
    monkeypatch.setenv("DOTFILES_MISTRAL_REGION", region)
    configs = module.build_provider_configs(
        {
            "providers": {
                "mistral": {
                    "baseUrl": "https://api.mistral.ai/v1",
                    "apiType": "OpenAICompletion",
                    "apiKeyEnv": "MISTRAL_API_KEY",
                }
            }
        }
    )
    assert configs["mistral"]["baseUrl"].startswith(expected_prefix)
    assert configs["mistral"]["baseUrl"].endswith("/v1/chat/completions")


def test_mistral_region_invalid_fails_junie_provider_config(monkeypatch):
    import importlib.util

    script = ROOT / "scripts" / "generate-jetbrains-profiles.py"
    spec = importlib.util.spec_from_file_location(
        "jetbrains_profiles_region_invalid", script
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setenv("DOTFILES_OPTIONAL_INFERENCE_PROVIDERS", "mistral")
    monkeypatch.setenv("MISTRAL_API_KEY", "synthetic")
    monkeypatch.setenv("DOTFILES_MISTRAL_REGION", "invalid")
    with pytest.raises(ValueError, match="DOTFILES_MISTRAL_REGION"):
        module.build_provider_configs(
            {
                "providers": {
                    "mistral": {
                        "baseUrl": "https://api.mistral.ai/v1",
                        "apiType": "OpenAICompletion",
                        "apiKeyEnv": "MISTRAL_API_KEY",
                    }
                }
            }
        )


def test_mistral_region_filters_models_and_rejects_us_presets():
    from provider_endpoints import (
        mistral_preset_region_error,
        provider_models as models_for_region,
    )

    for region in ("global", "eu"):
        assert "mistral-large-4" in models_for_region(
            "mistral", {"DOTFILES_MISTRAL_REGION": region}
        )
        assert (
            mistral_preset_region_error("mistral", {"DOTFILES_MISTRAL_REGION": region})
            is None
        )
    us_env = {"DOTFILES_MISTRAL_REGION": "us"}
    assert "mistral-large-4" not in models_for_region("mistral", us_env)
    assert "mistral-small-latest" in models_for_region("mistral", us_env)
    error = mistral_preset_region_error("mistral", us_env)
    assert error and "mistral-large-4" in error and "global|eu" in error
    assert mistral_preset_region_error("ollama-mistral", us_env)
    assert selected_optional_providers(
        {"MISTRAL_API_KEY": "synthetic", **us_env}, preset="mistral"
    ) == {"mistral": "https://api.us.mistral.ai/v1"}


def test_litellm_gateway_withholds_large_on_us_region(monkeypatch):
    monkeypatch.setattr(litellm_config, "active_engines", lambda: [])
    base = {
        "DOTFILES_OPTIONAL_INFERENCE_PROVIDERS": "mistral",
        "DOTFILES_LITELLM_CATALOGUE_SCOPE": "full",
        "MISTRAL_API_KEY": "synthetic",
    }
    global_aliases = {
        row["model_name"]
        for row in litellm_config.compute_model_list(
            {**base, "DOTFILES_MISTRAL_REGION": "global"}
        )
    }
    us_aliases = {
        row["model_name"]
        for row in litellm_config.compute_model_list(
            {**base, "DOTFILES_MISTRAL_REGION": "us"}
        )
    }
    assert "mistral/mistral-large-4" in global_aliases
    assert "mistral/mistral-large-4" not in us_aliases
    assert "mistral/mistral-small-latest" in us_aliases


def _load_configure_opencode():
    path = ROOT / "scripts" / "configure-opencode.py"
    spec = importlib.util.spec_from_file_location("configure_opencode_opt", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    "region,expected",
    [
        ("global", {"mistral/mistral-large-4", "mistral/mistral-small-latest"}),
        ("eu", {"mistral/mistral-large-4", "mistral/mistral-small-latest"}),
        ("us", {"mistral/mistral-small-latest"}),
    ],
)
def test_mistral_gateway_producer_needs_full_scope_and_region_filters(
    monkeypatch, region, expected
):
    monkeypatch.setattr(litellm_config, "active_engines", lambda: [])
    base = {
        "DOTFILES_OPTIONAL_INFERENCE_PROVIDERS": "mistral",
        "DOTFILES_LITELLM_CATALOGUE_SCOPE": "full",
        "MISTRAL_API_KEY": "synthetic",
        "DOTFILES_MISTRAL_REGION": region,
    }
    aliases = {
        row["model_name"]: row["litellm_params"]
        for row in litellm_config.compute_model_list(base)
    }
    assert {name for name in aliases if name.startswith("mistral/")} == expected
    expected_base = {
        "global": "https://api.mistral.ai/v1",
        "eu": "https://api.eu.mistral.ai/v1",
        "us": "https://api.us.mistral.ai/v1",
    }[region]
    for name in expected:
        assert aliases[name]["api_base"] == expected_base

    no_selector = {
        key: value
        for key, value in base.items()
        if key != "DOTFILES_OPTIONAL_INFERENCE_PROVIDERS"
    }
    assert not any(
        row["model_name"].startswith("mistral/")
        for row in litellm_config.compute_model_list(no_selector)
    )
    free_scope = {**base, "DOTFILES_LITELLM_CATALOGUE_SCOPE": "free"}
    assert not any(
        row["model_name"].startswith("mistral/")
        for row in litellm_config.compute_model_list(free_scope)
    )


@pytest.mark.parametrize(
    "region,expected",
    [
        ("global", {"mistral/mistral-large-4", "mistral/mistral-small-latest"}),
        ("us", {"mistral/mistral-small-latest"}),
    ],
)
def test_gateway_consumer_seeds_mistral_inventory_and_blocks_direct_egress(
    tmp_path, monkeypatch, region, expected
):
    configure_opencode = _load_configure_opencode()
    key = tmp_path / ".local/share/litellm/clients/opencode.key"
    key.parent.mkdir(parents=True)
    key.write_text("synthetic")
    env = {
        "HOME": str(tmp_path),
        "DOTFILES_USE_LITELLM_PROXY": "1",
        "DOTFILES_RUN_LITELLM_SETUP": "1",
        "DOTFILES_MISTRAL_REGION": region,
        "MISTRAL_API_KEY": "synthetic",
        "DOTFILES_OPTIONAL_INFERENCE_PROVIDERS": "mistral",
    }
    monkeypatch.setattr(configure_opencode, "get_models", lambda *a, **k: set(expected))
    monkeypatch.setattr(
        configure_opencode,
        "resolve_alias",
        lambda identity, *a, **k: {
            "model": identity,
            "base_url": "http://127.0.0.1:4000/v1",
            "api_key": "synthetic",
        },
    )
    config = {
        "providers": {
            "omlx": {"name": "oMLX", "models": {"local": {"name": "local"}}},
            "mistral": {"models": {"mistral-large-4": {"name": "large"}}},
            "groq": {"models": {"g": {"name": "g"}}},
        }
    }
    with patch.dict(os.environ, env, clear=False):
        configure_opencode.apply_litellm_client_gate(config)
    gateway = config["providers"]["litellm"]["models"]
    assert set(gateway) == expected
    assert "mistral" not in config["providers"]
    assert "groq" not in config["providers"]
    assert "omlx" in config["providers"]


def test_gateway_consumer_without_served_alias_fails_preset_selection(
    tmp_path, monkeypatch
):
    configure_opencode = _load_configure_opencode()
    key = tmp_path / ".local/share/litellm/clients/opencode.key"
    key.parent.mkdir(parents=True)
    key.write_text("synthetic")
    monkeypatch.setattr(
        configure_opencode, "get_models", lambda *a, **k: {"openai/gpt-x"}
    )
    monkeypatch.setattr(
        configure_opencode,
        "resolve_alias",
        lambda identity, *a, **k: {
            "model": identity,
            "base_url": "http://127.0.0.1:4000/v1",
            "api_key": "synthetic",
        },
    )
    config = {"providers": {}}
    env = {
        "HOME": str(tmp_path),
        "DOTFILES_USE_LITELLM_PROXY": "1",
        "DOTFILES_RUN_LITELLM_SETUP": "1",
        "MISTRAL_API_KEY": "synthetic",
        "DOTFILES_OPTIONAL_INFERENCE_PROVIDERS": "mistral",
    }
    with patch.dict(os.environ, env, clear=False):
        configure_opencode.apply_litellm_client_gate(config)
        assert not any(
            name.startswith("mistral/")
            for name in config["providers"]["litellm"]["models"]
        )
        with pytest.raises(RuntimeError, match="no LiteLLM gateway alias"):
            configure_opencode.apply_litellm_slim_gate(
                {
                    "preset": "mistral",
                    "presets": {
                        "mistral": {
                            "orchestrator": {"model": "mistral/mistral-large-4"}
                        }
                    },
                },
                config,
            )


def _registry_refs(registry, preset):
    refs = set()

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key in {"model", "primaryModel"} and isinstance(value, str):
                    refs.add(value)
                elif key == "fallback" and isinstance(value, dict):
                    for chain in value.values():
                        if isinstance(chain, list):
                            refs.update(item for item in chain if isinstance(item, str))
                else:
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(registry.get("presets", {}).get(preset, {}))
    tier = registry.get("_tiers", {}).get(preset, {})
    walk(tier)
    return refs


@pytest.mark.parametrize("preset", ["mistral", "ollama-mistral"])
def test_prepare_candidates_actual_registry_resolves_selected_council_default(
    tmp_path, monkeypatch, preset
):
    configure_opencode = _load_configure_opencode()
    registry = json.loads(
        (ROOT / "configs/opencode/oh-my-opencode-slim.json").read_text(encoding="utf-8")
    )
    import copy

    slim = copy.deepcopy(registry)
    refs = _registry_refs(registry, preset)
    assert refs
    key = tmp_path / ".local/share/litellm/clients/opencode.key"
    key.parent.mkdir(parents=True)
    key.write_text("synthetic")
    gateway = {alias: {"id": alias} for alias in refs}
    config = {"providers": {"litellm": {"models": gateway}}}
    env = {
        "HOME": str(tmp_path),
        "DOTFILES_USE_LITELLM_PROXY": "1",
        "DOTFILES_RUN_LITELLM_SETUP": "1",
        "DOTFILES_MISTRAL_REGION": "global",
        "MISTRAL_API_KEY": "synthetic",
        "DOTFILES_OPTIONAL_INFERENCE_PROVIDERS": "mistral",
    }
    monkeypatch.setattr(configure_opencode, "get_litellm_proxy_mode", lambda: True)
    monkeypatch.setattr(configure_opencode, "get_models", lambda *a, **k: set(refs))
    monkeypatch.setattr(
        configure_opencode,
        "resolve_alias",
        lambda identity, *a, **k: {
            "model": f"litellm/{identity}",
            "base_url": "http://127.0.0.1:4000/v1",
            "api_key": "synthetic",
        },
    )
    with patch.dict(os.environ, env, clear=False):
        config_text, slim_text = configure_opencode.prepare_config_candidates(
            config, slim, selected_preset=preset
        )
    assert slim["council"]["default_preset"] == preset
    generated_slim = json.loads(slim_text)
    assert generated_slim["council"]["default_preset"] == preset
    assert json.loads(config_text)["providers"]["litellm"]["models"]


def test_prepare_candidates_actual_registry_missing_required_mistral_alias_refuses(
    tmp_path, monkeypatch
):
    configure_opencode = _load_configure_opencode()
    registry = json.loads(
        (ROOT / "configs/opencode/oh-my-opencode-slim.json").read_text(encoding="utf-8")
    )
    import copy

    slim = copy.deepcopy(registry)
    refs = _registry_refs(registry, "mistral")
    missing = "mistral/mistral-large-4"
    assert missing in refs
    refs = refs - {missing}
    key = tmp_path / ".local/share/litellm/clients/opencode.key"
    key.parent.mkdir(parents=True)
    key.write_text("synthetic")
    config = {
        "providers": {"litellm": {"models": {alias: {"id": alias} for alias in refs}}}
    }
    env = {
        "HOME": str(tmp_path),
        "DOTFILES_USE_LITELLM_PROXY": "1",
        "DOTFILES_RUN_LITELLM_SETUP": "1",
        "DOTFILES_MISTRAL_REGION": "global",
        "MISTRAL_API_KEY": "synthetic",
        "DOTFILES_OPTIONAL_INFERENCE_PROVIDERS": "mistral",
    }
    monkeypatch.setattr(configure_opencode, "get_litellm_proxy_mode", lambda: True)
    monkeypatch.setattr(configure_opencode, "get_models", lambda *a, **k: set(refs))
    monkeypatch.setattr(
        configure_opencode,
        "resolve_alias",
        lambda identity, *a, **k: {
            "model": f"litellm/{identity}",
            "base_url": "http://127.0.0.1:4000/v1",
            "api_key": "synthetic",
        },
    )
    with patch.dict(os.environ, env, clear=False):
        with pytest.raises(RuntimeError, match="Active Slim selection unavailable"):
            configure_opencode.prepare_config_candidates(
                config, slim, selected_preset="mistral"
            )
