"""The new ollama preset must be the behavioural twin of the old pro preset."""

import argparse
import copy
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location(
    "configure_opencode_provider_isolation", ROOT / "scripts/configure-opencode.py"
)
assert SPEC and SPEC.loader
configure = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(configure)


def _cloud_models():
    return {"ollama-cloud/glm": {"name": "glm"}}


def _local_ollama():
    return {
        "name": "Ollama",
        "models": {"local-only": {"name": "local-only"}},
        "settings": {"baseURL": "http://localhost:11434/v1"},
    }


def _generated(preset, monkeypatch):
    monkeypatch.setenv("OLLAMA_API_KEY", "test-key")
    cloud = _cloud_models()
    local = _local_ollama()
    combined, direct = configure._build_ollama_cloud_model_maps(
        cloud, {}, local, preset
    )
    config = {"providers": {}, "disabled_providers": []}
    configure._register_ollama_cloud_routes(config, combined, direct, local, preset)
    if configure.is_ollama_cloud_only_preset(preset):
        config["providers"].pop("openai", None)
        config["providers"].pop("anthropic", None)
        config["disabled_providers"].extend(["openai", "anthropic", "ollama"])
    return combined, direct, config


@pytest.mark.parametrize("preset", ["ollama"])
def test_ollama_cloud_only_presets_registry_identical_routes(monkeypatch, preset):
    combined, direct, config = _generated(preset, monkeypatch)
    assert combined == {}
    assert set(direct) == {"ollama-cloud/glm"}
    assert "ollama" not in config["providers"]
    assert "ollama-cloud" in config["providers"]
    assert "openai" in config["disabled_providers"]
    assert "anthropic" in config["disabled_providers"]
    assert "ollama" in config["disabled_providers"]


def test_ollama_stays_cloud_only_while_pro_is_mixed(monkeypatch):
    _, _, ollama_config = _generated("ollama", monkeypatch)
    assert "ollama" not in ollama_config["providers"]
    combined, direct, pro_config = _generated("pro", monkeypatch)
    assert combined == {}
    assert set(direct) == {"ollama-cloud/glm"}
    assert "ollama" not in pro_config["providers"]
    assert "ollama-cloud" in pro_config["providers"]
    pro_config["providers"]["anthropic"] = {}
    pro_config["providers"]["ollama"] = _local_ollama()
    configure.isolate_mistral_preset_providers(pro_config, "pro", {})
    assert "anthropic" in pro_config["disabled_providers"]
    assert "ollama" in pro_config["disabled_providers"]


def test_voice_resolution_treats_ollama_and_pro_identically(monkeypatch):
    voice_spec = importlib.util.spec_from_file_location(
        "configure_opencode_voice_isolation_isolation",
        ROOT / "scripts/configure-opencode-voice.py",
    )
    assert voice_spec and voice_spec.loader
    voice = importlib.util.module_from_spec(voice_spec)
    voice_spec.loader.exec_module(voice)
    monkeypatch.setattr(voice, "load_env", lambda *args: False)
    monkeypatch.setattr(voice, "check_ollama_daemon", lambda: (False, False))
    monkeypatch.setattr(voice, "active_engines", lambda: [])
    monkeypatch.setattr(voice, "audio_models", lambda *_: [])
    monkeypatch.setattr(voice, "list_local_ollama_models", lambda: [])
    monkeypatch.setenv("DOTFILES_USE_LOCAL_OLLAMA", "0")
    monkeypatch.setenv("DOTFILES_USE_LITELLM_PROXY", "0")
    monkeypatch.setenv("OLLAMA_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(
        voice.tier_registry,
        "load_registry",
        lambda: {"presets": {"pro": {}, "ollama": {}}, "_tiers": {}},
    )
    pro = voice.get_voice_config("pro", state={})
    ollama = voice.get_voice_config("ollama", state={})
    assert pro == ollama


def test_mistral_presets_keep_their_declared_provider_sets():
    base = {
        "providers": {
            "openai": {},
            "anthropic": {},
            "ollama-cloud": {},
            "ollama": {},
            "github-copilot": {},
            "omlx": {},
            "mistral": {},
        },
        "disabled_providers": [],
    }
    base["providers"]["groq"] = {}
    base["providers"]["cloudflare"] = {}
    mistral = configure.isolate_mistral_preset_providers(
        copy.deepcopy(base), "mistral", {"omlx": {}}
    )
    assert set(mistral["providers"]) == {"mistral"}
    assert "openai" in mistral["disabled_providers"]
    assert "ollama-cloud" in mistral["disabled_providers"]
    assert "groq" in mistral["disabled_providers"]

    ollama_mistral = configure.isolate_mistral_preset_providers(
        copy.deepcopy(base), "ollama-mistral", {"omlx": {}}
    )
    assert set(ollama_mistral["providers"]) == {"ollama-cloud", "mistral"}
    assert "openai" in ollama_mistral["disabled_providers"]
    assert "anthropic" in ollama_mistral["disabled_providers"]
    assert "ollama" in ollama_mistral["disabled_providers"]
    assert "cloudflare" in ollama_mistral["disabled_providers"]
    pro = configure.isolate_mistral_preset_providers(
        copy.deepcopy(base), "pro", {"omlx": {}}
    )
    assert set(pro["providers"]) == {"ollama-cloud", "openai", "mistral"}
    assert "anthropic" in pro["disabled_providers"]
    assert "ollama" in pro["disabled_providers"]
    assert "github-copilot" in pro["disabled_providers"]

    ollama = configure.isolate_mistral_preset_providers(
        copy.deepcopy(base), "ollama", {"omlx": {}}
    )
    assert set(ollama["providers"]) == {"ollama-cloud"}
    assert "mistral" in ollama["disabled_providers"]
    assert "openai" in ollama["disabled_providers"]
    assert "anthropic" in ollama["disabled_providers"]
    assert "groq" in ollama["disabled_providers"]


def test_unrelated_preset_does_not_implicitly_expose_mistral_route():
    from provider_endpoints import selected_optional_providers

    env = {
        "MISTRAL_API_KEY": "synthetic",
        "GROQ_API_KEY": "synthetic",
        "DOTFILES_OPTIONAL_INFERENCE_PROVIDERS": "groq",
    }
    assert selected_optional_providers(env) == {
        "groq": "https://api.groq.com/openai/v1"
    }
    assert selected_optional_providers(env, preset="local") == {
        "groq": "https://api.groq.com/openai/v1"
    }


def test_explicit_local_role_override_preserves_its_provider():
    base = {
        "providers": {
            "openai": {},
            "anthropic": {},
            "ollama-cloud": {},
            "ollama": {},
            "github-copilot": {},
            "omlx": {},
            "mistral": {},
        },
        "disabled_providers": [],
    }
    pro = configure.isolate_mistral_preset_providers(
        copy.deepcopy(base), "pro", {"omlx": {}}, {"omlx": {"qwen4"}}
    )
    assert set(pro["providers"]) == {"ollama-cloud", "openai", "mistral", "omlx"}
    assert "omlx" not in pro["disabled_providers"]
    args = argparse.Namespace(
        role_models=["observer@local*=omlx/qwen4"],
        category_models=[],
    )
    assert configure._selected_model_providers(args, "pro", {"omlx/qwen4"}) == {}
    assert configure._selected_model_providers(args, "local", {"omlx/qwen4"}) == {
        "omlx": {"qwen4"}
    }
    missing = argparse.Namespace(
        role_models=["observer@pro=omlx/missing"],
        category_models=[],
    )
    assert configure._selected_model_providers(missing, "pro", {"omlx/qwen4"}) == {}
    superseded = argparse.Namespace(
        role_models=[
            "observer=ollama/qwen3",
            "observer@pro=mistral/mistral-small-latest",
        ],
        category_models=[],
    )
    assert (
        configure._selected_model_providers(
            superseded, "pro", {"omlx/qwen4", "ollama/qwen3"}
        )
        == {}
    )


def test_unavailable_local_override_keeps_prior_selection_and_provider():
    import tier_registry

    overrides = [
        "observer=ollama/qwen3",
        "observer@pro=omlx/missing",
    ]
    registry = {
        "presets": {
            "pro": {"observer": {"model": "mistral/mistral-small-latest"}},
        }
    }
    base = {
        "providers": {"openai": {}, "ollama-cloud": {}, "mistral": {}},
        "disabled_providers": ["ollama"],
    }
    local_ollama = {
        "name": "Ollama",
        "models": {"qwen3": {"name": "qwen3"}},
        "settings": {"baseURL": "http://localhost:11434/v1"},
    }
    for routes, local_engine_providers in (
        ({"ollama/qwen3", "omlx/qwen4"}, {"omlx": {}}),
        ({"ollama/qwen3"}, {}),
    ):
        resolved = tier_registry.materialize_role_models(
            registry, "pro", {}, overrides, servable_routes=routes
        )
        assert resolved == {"observer": "ollama/qwen3"}
        args = argparse.Namespace(role_models=overrides, category_models=[])
        selected = configure._selected_model_providers(args, "pro", routes)
        assert selected == {"ollama": {"qwen3"}}
        result = configure.isolate_mistral_preset_providers(
            copy.deepcopy(base),
            "pro",
            local_engine_providers,
            selected,
            local_ollama=local_ollama,
        )
        assert "ollama" in result["providers"]
        assert "ollama" not in result["disabled_providers"]


def test_explicit_ollama_override_preserves_available_local_provider():
    base = {
        "providers": {"openai": {}, "ollama-cloud": {}, "mistral": {}},
        "disabled_providers": ["ollama"],
    }
    local_ollama = {
        "name": "Ollama",
        "models": {"qwen3": {"name": "qwen3"}},
        "settings": {"baseURL": "http://localhost:11434/v1"},
    }
    pro = configure.isolate_mistral_preset_providers(
        copy.deepcopy(base),
        "pro",
        {"omlx": {}},
        {"ollama": {"qwen3"}},
        local_ollama=local_ollama,
    )
    assert "ollama" in pro["providers"]
    assert "ollama" not in pro["disabled_providers"]

    unavailable = configure.isolate_mistral_preset_providers(
        copy.deepcopy(base),
        "pro",
        {"omlx": {}},
        {"ollama": {"missing"}},
        local_ollama=local_ollama,
    )
    assert "ollama" not in unavailable["providers"]
    assert "ollama" in unavailable["disabled_providers"]
