"""Offline regression contracts for the November 2026 model refresh.

Run with PYTHONPATH=scripts/lib pytest scripts/lib/tests/test_model_refresh_contract.py -q.
Live endpoint and installed-client inference remain owner-only acceptance checks.
"""

import json
from math import isclose
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def load(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def test_paid_cloud_orchestration_promotes_deepseek_without_changing_specialists():
    slim = load("configs/opencode/oh-my-opencode-slim.json")
    candidate = "ollama-cloud/deepseek-v4.1-flash"
    allowlist = load("configs/opencode/ollama-cloud-models.json")["models"]
    assert "deepseek-v4.1-flash" in allowlist
    for tier in ("pro", "ollama-chatgpt"):
        orchestrator = slim["presets"][tier]["orchestrator"]
        assert orchestrator["model"] == candidate
        assert orchestrator["variant"] == "max"
        assert candidate not in slim["_tiers"][tier]["fallback"]["orchestrator"]
        council = slim["council"]["presets"][tier]
        nested_council = slim["_tiers"][tier]["council"]["presets"][tier]
        assert council["alpha"]["model"] == candidate
        assert nested_council["alpha"]["model"] == candidate
    assert slim["presets"]["pro"]["designer"]["model"] == "mistral/mistral-large-4"
    assert slim["presets"]["pro"]["oracle"]["model"] == "openai/gpt-6.2-sol"
    assert slim["presets"]["ollama"]["designer"]["model"] == "ollama-cloud/glm-5.4"
    assert slim["presets"]["ollama-chatgpt"]["designer"]["model"] == "openai/gpt-6-luna"
    assert slim["_tiers"]["pro"]["fallback"]["orchestrator"] == ["ollama-cloud/glm-5.4"]
    assert slim["_tiers"]["ollama-chatgpt"]["fallback"]["orchestrator"] == [
        "openai/gpt-6.2-sol"
    ]


def test_terra_and_upstream_translations():
    slim = load("configs/opencode/oh-my-opencode-slim.json")
    p = slim["presets"]
    assert p["chatgpt"]["orchestrator"]["model"] == "openai/gpt-6.1-terra"
    assert p["chatgpt"]["orchestrator"]["variant"] == "high"
    assert p["chatgpt-anthropic"]["orchestrator"]["variant"] == "high"
    assert p["chatgpt"]["oracle"]["model"] == "openai/gpt-6.2-sol"
    assert p["omo-slim-openai"]["orchestrator"]["variant"] == "medium"
    assert p["omo-slim-openai"]["fixer"]["model"] == "openai/gpt-6.2-sol"
    assert p["omo-slim-openai"]["fixer"]["variant"] == "low"
    assert p["omo-slim-thirty-dollars"]["oracle"]["model"] == "openai/gpt-6.3-astra"
    forty = p["omo-slim-forty-dollars"]
    assert forty["orchestrator"]["model"] == "anthropic/claude-opus-5-6"
    assert forty["oracle"]["model"] == "openai/gpt-6.3-astra"
    assert forty["fixer"]["model"] == "openai/gpt-6.2-sol"
    assert forty["explorer"]["variant"] == "xhigh"
    assert forty["fixer"]["variant"] == "xhigh"
    assert (
        p["omo-slim-thirty-dollars"]["designer"]["model"]
        == "github-copilot/gemini-3.5-flash"
    )
    assert set(p) == set(slim["_tiers"])
    for name in p:
        nested = slim["_tiers"][name]["council"]["presets"][name]
        assert p[name]["council"]["model"] == nested["council"]["model"]


def test_junie_candidates_and_allowlists():
    groups = load("configs/junie/model-groups.json")["groups"]
    assert groups["openai"]["primaryModel"] == "gpt-6.1-terra"
    assert groups["ollama-cloud-mimo"]["primaryModel"] == "mimo-v2.6-pro"
    assert groups["ollama-cloud-mimo"]["fasterModel"] == "mimo-v2.6-flash"
    assert groups["ollama-cloud-kimi"]["primaryModel"] == "kimi-k3.1-pro"
    assert groups["ollama-cloud-kimi"]["fasterModel"] == "kimi-k3.2-flash"
    for provider, models in {
        "openai": ("gpt-6.1-terra",),
        "ollama-cloud": (
            "mimo-v2.6-pro",
            "mimo-v2.6-flash",
            "kimi-k3.1-pro",
            "kimi-k3.2-flash",
        ),
        "opencode": (
            "glm-5.3-flash-free",
            "deepseek-v4.1-flash-free",
            "nemotron-3.5-super-vl-free",
        ),
    }.items():
        assert set(models) <= set(
            load(f"configs/opencode/{provider}-models.json")["models"]
        )


def test_free_candidates_remain_fail_closed():
    slim = load("configs/opencode/oh-my-opencode-slim.json")
    assert (
        slim["presets"]["omo-slim-opencode-zen-free"]["observer"]["model"]
        == "opencode/nemotron-3.5-super-vl-free"
    )
    assert all(
        not chain
        for chain in slim["_tiers"]["omo-slim-opencode-zen-free"]["fallback"].values()
    )


def test_kimi_pro_replaces_only_paid_kimi_seats():
    slim = load("configs/opencode/oh-my-opencode-slim.json")
    pro_model = "ollama-cloud/kimi-k3.1-pro"
    assert slim["presets"]["pro"]["oracle"]["model"] == "openai/gpt-6.2-sol"
    assert slim["presets"]["pro"]["council"]["model"] == pro_model
    assert slim["presets"]["ollama"]["oracle"]["model"] == pro_model
    assert (
        slim["_tiers"]["pro"]["council"]["presets"]["pro"]["council"]["model"]
        == pro_model
    )
    assert (
        slim["_tiers"]["ollama"]["council"]["presets"]["ollama"]["gamma"]["model"]
        == pro_model
    )
    assert "kimi-k3" in load("configs/opencode/ollama-cloud-models.json")["models"]
    assert (
        "kimi-k3.2-flash" in load("configs/opencode/ollama-cloud-models.json")["models"]
    )
    assert slim["_tiers"]["ollama"]["fallback"]["fixer"] == [
        "ollama-cloud/kimi-k3.2-flash"
    ]
    # Paid Ollama Cloud models must never enter the strict-free configurations.
    for name in ("free", "omo-slim-opencode-zen-free"):
        assert "kimi-k3.1-pro" not in json.dumps(slim["presets"][name])
        assert "kimi-k3.1-pro" not in json.dumps(slim["_tiers"][name])
        assert "kimi-k3.2-flash" not in json.dumps(slim["presets"][name])
        assert "kimi-k3.2-flash" not in json.dumps(slim["_tiers"][name])


def test_gpt62_one_for_one_registry_migration_and_pricing():
    for path in (
        "configs/opencode/openai-models.json",
        "configs/opencode/oh-my-opencode-slim.json",
    ):
        content = (ROOT / path).read_text(encoding="utf-8")
        assert "gpt-6.1-sol" not in content
        assert "gpt-6-astra" not in content
        assert "gpt-6.2-sol" in content
        assert "gpt-6.3-astra" in content
    # The previous Astra generation stays selectable in the curated catalogue
    # as the documented rollback id, but no tier seat selects it any more.
    assert "gpt-6.2-astra" in (ROOT / "configs/opencode/openai-models.json").read_text(
        encoding="utf-8"
    )
    assert "gpt-6.2-astra" not in (
        ROOT / "configs/opencode/oh-my-opencode-slim.json"
    ).read_text(encoding="utf-8")
    # Junie compatibility aliases are profile names, not model selections:
    # check the assignments so a permanent alias can never mask a retired ID.
    groups = load("configs/junie/model-groups.json")
    retired = {"gpt-6.1-sol", "gpt-6-astra"}
    for name, group in groups["groups"].items():
        selected = {group.get("primaryModel"), group.get("fasterModel")} & retired
        assert not selected, f"{name} still selects a retired model: {selected}"
    assert groups["groups"]["openai-sol"]["primaryModel"] == "gpt-6.2-sol"
    assert groups["groups"]["openai-astra"]["primaryModel"] == "gpt-6.3-astra"
    assert groups["compatibility"]["openai-gpt-6.1-sol"] == "openai-sol"
    assert groups["compatibility"]["openai-gpt-6.2-sol"] == "openai-sol"
    rates = load("configs/litellm/model-rates.json")["models"]
    assert isclose(rates["gpt-6.2-sol"]["input_cost_per_token"], 2e-6)
    assert isclose(rates["gpt-6.2-sol"]["output_cost_per_token"], 1e-5)
    assert isclose(rates["gpt-6.2-astra"]["input_cost_per_token"], 8e-6)
    assert isclose(rates["gpt-6.2-astra"]["cache_read_input_token_cost"], 4e-7)
    assert isclose(rates["gpt-6.2-astra"]["output_cost_per_token"], 4e-5)
    assert isclose(rates["gpt-6.2-astra"]["cache_creation_input_token_cost"], 1e-5)
    assert isclose(
        rates["gpt-6.2-astra"]["input_cost_per_token_above_272k_tokens"], 1.6e-5
    )
    assert isclose(rates["gpt-6.2-sol"]["cache_creation_input_token_cost"], 2.5e-6)
    assert "cache_creation_input_token_cost_above_1hr" not in rates["gpt-6.2-astra"]
    # 25 December 2026: the new generations publish the same rates as the
    # generation they replace, so every row is a verbatim copy of its
    # predecessor apart from the key.
    for name in ("gpt-6.3-astra", "gpt-6.3-astra-flex", "gpt-6.3-astra-fast"):
        assert rates[name] == rates[name.replace("6.3", "6.2")]
    for name in ("claude-opus-5-6", "claude-sonnet-5-6"):
        assert rates[name] == rates[name.replace("-5-6", "-5-5")]
    assert isclose(rates["gpt-6.3-astra"]["input_cost_per_token"], 8e-6)
    assert isclose(rates["gpt-6.3-astra"]["output_cost_per_token"], 4e-5)
    assert isclose(rates["gpt-6.3-astra"]["cache_read_input_token_cost"], 4e-7)
    assert isclose(rates["claude-opus-5-6"]["input_cost_per_token"], 4e-6)
    assert isclose(rates["claude-sonnet-5-6"]["input_cost_per_token"], 2e-6)


def test_webui_and_litellm_upgrade_pins_are_coherent():
    webui = (ROOT / ".chezmoiscripts/run_onchange_30-openwebui.sh.tmpl").read_text()
    litellm = (ROOT / ".chezmoiscripts/run_onchange_15-litellm.sh.tmpl").read_text()
    caddy = (ROOT / ".chezmoiscripts/run_onchange_24-install-caddy.sh.tmpl").read_text()
    template = (ROOT / "dot_dotfiles/shell/.env.example").read_text()
    assert "DOTFILES_OPENWEBUI_VERSION:-0.14.3" in webui
    assert "DOTFILES_OPENWEBUI_TERMINAL_VERSION:-0.19.4" in webui
    assert "DOTFILES_OPENWEBUI_COMPUTER_VERSION:-0.9.21" in webui
    assert "DOTFILES_LITELLM_VERSION:-1.108.35" in litellm
    assert 'DOTFILES_OPENWEBUI_VERSION" | default "0.14.3"' in caddy
    for version in ("0.14.3", "0.19.4", "0.9.21", "1.108.35"):
        assert version in template
    assert "ENABLE_TOOL_SERVERS" in template
    assert "ENABLE_TOOL_PERMISSIONS_AUTO" in template


def test_paid_glm_refresh_is_complete_but_legacy_models_remain_selectable():
    registry = load("configs/opencode/oh-my-opencode-slim.json")
    groups = load("configs/junie/model-groups.json")["groups"]
    catalogue = load("configs/opencode/ollama-cloud-models.json")["models"]
    assert groups["ollama-cloud-glm"] == {
        "provider": "ollama-cloud",
        "primaryModel": "glm-5.4",
        "fasterModel": "glm-5.3-flash",
        "fasterProvider": "ollama-cloud",
    }
    assert "ollama-cloud-glm54" not in groups
    assert groups["ollama-cloud-ergo"]["primaryModel"] == "ergo"
    assert groups["ollama-cloud-hy4"]["primaryModel"] == "hy4"
    assert {"ergo", "glm-5.4", "hy4", "glm-5.3", "glm-5.3-flash"} <= set(catalogue)
    active = json.dumps(registry)
    for old in ("ollama-cloud/glm-5.3", "ollama-cloud/glm-5.3-flash"):
        assert old not in active
    assert "ollama-cloud/glm-5.4" in active
    for tier in ("ollama-chatgpt", "ollama-chatgpt-anthropic"):
        assert registry["presets"][tier]["council"]["model"] == ("ollama-cloud/glm-5.4")
        assert registry["presets"][tier]["council"]["variant"] == "high"
        assert (
            registry["_tiers"][tier]["council"]["presets"][tier]["council"]["model"]
            == "ollama-cloud/glm-5.4"
        )
        assert (
            registry["_tiers"][tier]["council"]["presets"][tier]["council"]["variant"]
            == "high"
        )
    assert registry["presets"]["pro"]["designer"]["model"] == "mistral/mistral-large-4"
    assert registry["presets"]["pro"]["designer"]["variant"] == "high"
    assert (
        registry["presets"]["pro"]["council"]["model"] == "ollama-cloud/kimi-k3.1-pro"
    )
    assert registry["presets"]["ollama"]["designer"]["model"] == "ollama-cloud/glm-5.4"
    assert registry["presets"]["ollama"]["designer"]["variant"] == "medium"
    assert registry["council"]["presets"]["pro"]["beta"] == {
        "model": "openai/gpt-6.2-sol",
        "variant": "high",
    }
    assert (
        registry["_tiers"]["pro"]["council"]["presets"]["pro"]["beta"]["variant"]
        == "high"
    )
    assert "glm-5.4" in json.dumps(registry)
    assert '"variant": "max"' not in json.dumps(
        {
            "presets": {
                tier: registry["presets"][tier]["council"]
                for tier in ("ollama-chatgpt", "ollama-chatgpt-anthropic")
            }
        }
    )
    assert (
        registry["presets"]["omo-slim-opencode-zen-free"]["orchestrator"]["model"]
        == "opencode/mimo-v2.6-flash-free"
    )


def test_fable_52_replaces_active_seats_without_discarding_legacy_option():
    registry = load("configs/opencode/oh-my-opencode-slim.json")
    groups = load("configs/junie/model-groups.json")["groups"]
    catalogue = load("configs/opencode/anthropic-models.json")["models"]
    rates = load("configs/litellm/model-rates.json")["models"]
    assert {"claude-fable-5-1", "claude-fable-5-2"} <= set(catalogue)
    assert "claude-mythos-5-2" not in catalogue
    assert groups["anthropic-fable"]["primaryModel"] == "claude-fable-5-2"
    assert "anthropic/claude-fable-5-1" not in json.dumps(registry)
    assert "anthropic/claude-fable-5-2" in json.dumps(registry)
    for tier in ("anthropic", "chatgpt-anthropic", "ollama-chatgpt-anthropic"):
        assert registry["presets"][tier]["oracle"]["model"] == (
            "anthropic/claude-fable-5-2"
        )
    for tier in ("anthropic", "chatgpt-anthropic"):
        assert registry["council"]["presets"][tier]["alpha"]["model"] == (
            "anthropic/claude-fable-5-2"
        )
        assert (
            registry["_tiers"][tier]["council"]["presets"][tier]["alpha"]["model"]
            == "anthropic/claude-fable-5-2"
        )
    assert isclose(rates["claude-fable-5-2"]["input_cost_per_token"], 8e-6)
    assert isclose(rates["claude-fable-5-2"]["output_cost_per_token"], 4e-5)
    assert isclose(rates["claude-fable-5-2"]["cache_read_input_token_cost"], 2e-7)
    assert isclose(rates["claude-fable-5-2"]["cache_creation_input_token_cost"], 1e-5)
    assert isclose(
        rates["claude-fable-5-2"]["cache_creation_input_token_cost_above_1hr"],
        1.6e-5,
    )


def test_ollama_cloud_decision_models_stay_out_of_chat_catalogue_and_rates():
    """Clef is a System One decision model; it is never a chat seat or rate row."""
    rates = load("configs/litellm/model-rates.json")["models"]
    catalogue = load("configs/opencode/ollama-cloud-models.json")["models"]
    assert not any(name.startswith("clef") for name in catalogue)
    assert not any(name.startswith("clef") for name in rates)
    slim = load("configs/opencode/oh-my-opencode-slim.json")
    assert "clef" not in json.dumps(slim["presets"])
    assert "clef" not in json.dumps(slim["_tiers"])
