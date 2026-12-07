import importlib.util
import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LIB = ROOT / "lib"

sys.path.insert(0, str(LIB))
from opencode_config import (  # noqa: E402 -- scripts/lib bootstrap ordering.
    get_available_tiers,
)  # noqa: E402 -- scripts/lib bootstrap ordering.


def load_script():
    spec = importlib.util.spec_from_file_location(
        "configure_opencode_voice", ROOT / "configure-opencode-voice.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def served_inventory(monkeypatch, tmp_path):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps(
                {
                    "data": [
                        {"id": "ollama/llama3.2:3b"},
                        {"id": "opencode/deepseek-ai/model-x"},
                        {"id": "opencode/muse-spark-1.3-contributor-free"},
                        {"id": "opencode/big-pickle"},
                        {"id": "omlx/Qwen3-ASR-1.7B-8bit"},
                    ]
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            # Intentionally silent: the fixture server must not spam stderr with per-request logs.
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("LITELLM_OPENCODE_KEY", "test-key")
    yield server.server_port
    server.shutdown()
    thread.join()
    server.server_close()


@pytest.mark.parametrize(
    "model, expected",
    [
        ("ollama/llama3.2:3b", "ollama/llama3.2:3b"),
        ("llama3.2:3b", "ollama/llama3.2:3b"),
        ("deepseek-ai/model-x", "opencode/deepseek-ai/model-x"),
    ],
)
def test_both_tier_locators_normalize_once_against_real_gateway(
    monkeypatch, served_inventory, model, expected
):
    voice = load_script()
    monkeypatch.setattr(voice, "_configured_litellm_port", lambda: served_inventory)
    assert voice._gateway_alias("ollama", "llama3.2:3b") == "ollama/llama3.2:3b"

    # Exercise an upstream namespace containing an interior slash without
    # stripping it as though it were an additional provider prefix.
    provider = "opencode" if model.startswith("deepseek-ai/") else "ollama"
    voice_config, locators = {}, {}
    voice._configure_tier_remote(
        voice_config,
        locators,
        provider,
        model,
        "https://direct.example/v1",
        "API_KEY",
        True,
    )
    assert voice_config["model"] == expected

    locator = voice._tier_config_only_locator(
        voice.Operation.CLEANUP_LLM,
        provider,
        model,
        "https://direct.example/v1",
        "API_KEY",
        True,
    )
    assert locator.route.wire_model == expected


def test_free_tier_consumes_real_gateway_alias_and_omits_on_unauthorized(
    monkeypatch, served_inventory
):
    voice = load_script()
    monkeypatch.setattr(voice, "_configured_litellm_port", lambda: served_inventory)
    monkeypatch.setenv("DOTFILES_USE_LITELLM_PROXY", "1")
    monkeypatch.setenv("LITELLM_OPENCODE_KEY", "test-key")
    monkeypatch.setattr(voice, "check_ollama_daemon", lambda: (False, False))
    assert "free" in get_available_tiers()
    config = voice.get_voice_config("free")
    expected = "opencode/big-pickle"
    assert config["model"] == expected
    assert config["model"].count("opencode/") == 1
    assert config["model"] != "opencode/opencode/muse-spark-1.3-contributor-free"

    class Unauthorized(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_error(401)

        def log_message(self, format, *args):
            # Intentionally silent: keep the unauthorized-response test output clean.
            pass

    server = HTTPServer(("127.0.0.1", 0), Unauthorized)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setattr(voice, "check_ollama_daemon", lambda: (False, False))
        monkeypatch.setattr(
            voice, "_configured_litellm_port", lambda: server.server_port
        )
        # Distinct 401 status reasons arrive with #75 (effd6ba); this branch
        # asserts fail-closed omission and retains the attempted-route reason.
        omitted = voice.get_voice_config("free")
        assert "model" not in omitted
        assert "endpoint" not in omitted
        recorded = omitted["_voice_state"]["selections"][
            voice.Operation.CLEANUP_LLM.value
        ]
        assert recorded["transport"] == "unavailable"
        assert recorded["reason"]
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def test_free_tier_direct_preserves_interior_slash_and_strict_gateway_has_no_direct_route(
    monkeypatch, served_inventory
):
    voice = load_script()
    monkeypatch.setattr(voice, "check_ollama_daemon", lambda: (False, False))
    monkeypatch.setenv("DOTFILES_USE_LITELLM_PROXY", "0")
    monkeypatch.delenv("LITELLM_OPENCODE_KEY", raising=False)
    direct = voice.get_voice_config("free")
    assert direct["model"] == "big-pickle"
    monkeypatch.setenv("DOTFILES_USE_LITELLM_PROXY", "1")
    strict = voice.get_voice_config("free")
    assert "endpoint" not in strict


def _ok_probe(endpoint, model, key_reference, key_value=None, **kwargs):
    return type("Result", (), {"status": "ok", "notes": ("HTTP 200",)})()


def _install_gateway_stt(
    monkeypatch, voice, served_inventory, *, alias=None, probe=None
):
    monkeypatch.setattr(voice, "_configured_litellm_port", lambda: served_inventory)
    monkeypatch.setenv("DOTFILES_USE_LITELLM_PROXY", "1")
    monkeypatch.setenv("LITELLM_OPENCODE_KEY", "test-key")
    monkeypatch.setattr(voice, "check_ollama_daemon", lambda: (False, False))
    monkeypatch.setattr(voice, "active_engines", lambda: ["omlx"])
    monkeypatch.setattr(voice, "resolve_engine", lambda _: {"audio_opt_out_env": None})
    monkeypatch.setattr(
        voice,
        "audio_models",
        lambda _: [{"name": "Qwen3-ASR-1.7B-8bit", "model_type": "audio_stt"}],
    )
    monkeypatch.setattr(
        voice,
        "local_endpoint_for",
        lambda *_: ("http://127.0.0.1:11427/v1", "OMLX_API_KEY"),
    )
    if alias is not None:
        monkeypatch.setattr(voice, "_gateway_alias", lambda *_: alias)
    import route_probes

    monkeypatch.setattr(route_probes, "probe_stt", probe or _ok_probe)


def test_stt_prefers_gateway_served_omlx_asr(monkeypatch, served_inventory):
    voice = load_script()
    _install_gateway_stt(monkeypatch, voice, served_inventory)
    config = voice.get_voice_config("pro", options={"probe_routes": True})
    assert config["sttEndpoint"] == f"http://127.0.0.1:{served_inventory}/v1"
    assert config["sttModel"] == "omlx/Qwen3-ASR-1.7B-8bit"
    assert config["sttApiKeyEnv"] == "LITELLM_OPENCODE_KEY"


def test_stt_falls_back_to_direct_omlx_when_gateway_lacks_asr(
    monkeypatch, served_inventory
):
    voice = load_script()

    def probe(endpoint, *args, **kwargs):
        status = "ok" if "11427" in endpoint else "not_found"
        return type("Result", (), {"status": status, "notes": (status,)})()

    _install_gateway_stt(monkeypatch, voice, served_inventory, alias=None, probe=probe)
    monkeypatch.setattr(voice, "_gateway_alias", lambda *_: None)
    config = voice.get_voice_config("pro", options={"probe_routes": True})
    assert config["sttEndpoint"] == "http://127.0.0.1:11427/v1"
    assert config["sttModel"] == "Qwen3-ASR-1.7B-8bit"
    assert config["sttApiKeyEnv"] == "OMLX_API_KEY"


def test_gateway_missing_key_never_installs_direct_stt_via_local_preference(
    monkeypatch, served_inventory
):
    voice = load_script()
    _install_gateway_stt(monkeypatch, voice, served_inventory)
    monkeypatch.delenv("LITELLM_OPENCODE_KEY", raising=False)
    config = voice.get_voice_config(
        "pro", options={"probe_routes": True, "stt_transport": "local"}
    )
    assert "sttEndpoint" not in config
    assert "sttModel" not in config


def test_unserved_alias_never_routes_to_unqualified_bare_gateway_model(
    monkeypatch, served_inventory
):
    voice = load_script()
    _install_gateway_stt(monkeypatch, voice, served_inventory, alias="unused")
    monkeypatch.setattr(voice, "_gateway_alias", lambda *_: None)
    config = voice.get_voice_config("pro", options={"probe_routes": True})
    assert config["sttEndpoint"] == "http://127.0.0.1:11427/v1"
    assert config["sttModel"] == "Qwen3-ASR-1.7B-8bit"


def test_cleanup_llm_local_override_uses_served_gateway_alias(
    monkeypatch, served_inventory
):
    voice = load_script()
    monkeypatch.setenv("DOTFILES_USE_LITELLM_PROXY", "1")
    monkeypatch.setenv("DOTFILES_USE_LOCAL_OLLAMA", "true")
    monkeypatch.setenv("LITELLM_OPENCODE_KEY", "test-key")
    monkeypatch.setattr(voice, "_configured_litellm_port", lambda: served_inventory)
    monkeypatch.setattr(voice, "check_ollama_daemon", lambda: (False, False))
    monkeypatch.setattr(voice, "list_local_ollama_models", lambda: ["gemma4:12b-mxfp8"])
    monkeypatch.setattr(voice, "resolve_roles_from_list", lambda *_a, **_kw: {})
    monkeypatch.setattr(
        voice.tier_registry, "apply_placeholder_overrides", lambda *_a: None
    )
    monkeypatch.setattr(
        voice.tier_registry,
        "materialize_role_models",
        lambda *_a, **_kw: {"librarian": "ollama/gemma4:12b-mxfp8"},
    )
    monkeypatch.setattr(
        voice,
        "_gateway_alias",
        lambda provider, model, key=None: f"{provider}/{model.split('/', 1)[-1]}",
    )
    monkeypatch.setattr(
        voice, "local_endpoint_for", lambda *_: ("http://127.0.0.1:11434/v1", None)
    )
    monkeypatch.setattr(voice, "active_engines", lambda: [])
    monkeypatch.setattr(voice, "audio_models", lambda _: [])
    config = voice.get_voice_config("plus")
    assert config["endpoint"] == f"http://127.0.0.1:{served_inventory}/v1"
    assert config["model"] == "ollama/gemma4:12b-mxfp8"
    assert config["apiKeyEnv"] == "LITELLM_OPENCODE_KEY"
    assert config["_voice_state"]["selections"]["cleanup_llm"]["transport"] == "gateway"


def test_cleanup_llm_does_not_claim_runtime_key_from_gateway_inventory(
    monkeypatch, served_inventory
):
    voice = load_script()
    monkeypatch.setenv("DOTFILES_USE_LITELLM_PROXY", "1")
    monkeypatch.setenv("DOTFILES_USE_LOCAL_OLLAMA", "true")
    monkeypatch.setenv("LITELLM_OPENCODE_KEY", "")
    monkeypatch.setattr(voice, "check_ollama_daemon", lambda: (False, False))
    monkeypatch.setattr(voice, "list_local_ollama_models", lambda: ["gemma4:12b-mxfp8"])
    monkeypatch.setattr(voice, "resolve_roles_from_list", lambda *_a, **_kw: {})
    monkeypatch.setattr(
        voice.tier_registry, "apply_placeholder_overrides", lambda *_a: None
    )
    monkeypatch.setattr(
        voice.tier_registry,
        "materialize_role_models",
        lambda *_a, **_kw: {"librarian": "ollama/gemma4:12b-mxfp8"},
    )
    monkeypatch.setattr(voice, "_gateway_alias", lambda *_: "ollama/gemma4:12b-mxfp8")
    monkeypatch.setattr(
        voice, "local_endpoint_for", lambda *_: ("http://127.0.0.1:11434/v1", None)
    )
    monkeypatch.setattr(voice, "active_engines", lambda: [])
    monkeypatch.setattr(voice, "audio_models", lambda _: [])
    config = voice.get_voice_config("plus")
    assert "model" not in config
    assert "endpoint" not in config

def test_gateway_auth_rejection_cannot_trigger_direct_audio_fallback(
    monkeypatch, served_inventory
):
    voice = load_script()
    _install_gateway_stt(monkeypatch, voice, served_inventory)

    def rejected(*_args):
        rejected.last_error = "gateway unauthorized"
        return None

    monkeypatch.setattr(voice, "_gateway_alias", rejected)
    config = voice.get_voice_config(
        "pro", options={"probe_routes": True, "stt_transport": "local"}
    )
    assert "sttEndpoint" not in config
    assert "sttModel" not in config


def test_gateway_stt_probe_auth_rejection_does_not_fall_back(
    monkeypatch, served_inventory
):
    voice = load_script()

    def rejected_probe(endpoint, *_args, **_kwargs):
        return type(
            "Result",
            (),
            {
                "status": "unknown",
                "notes": ("authentication rejected",),
                "auth_failure": "unauthorized",
            },
        )()

    _install_gateway_stt(
        monkeypatch, voice, served_inventory, probe=rejected_probe
    )
    config = voice.get_voice_config(
        "pro", options={"probe_routes": True, "stt_transport": "local"}
    )
    assert "sttEndpoint" not in config


def test_file_only_client_key_never_admits_gateway_stt_in_voice_plugin(
    monkeypatch, served_inventory, tmp_path
):
    voice = load_script()
    _install_gateway_stt(monkeypatch, voice, served_inventory)
    key = tmp_path / ".local/share/litellm/clients/opencode.key"
    key.parent.mkdir(parents=True, exist_ok=True)
    key.write_text("test-key", encoding="utf-8")
    monkeypatch.delenv("LITELLM_OPENCODE_KEY", raising=False)
    assert voice.resolve_client_auth("LITELLM_OPENCODE_KEY").authorized
    for transport in ("local", "auto"):
        config = voice.get_voice_config(
            "pro", options={"probe_routes": True, "stt_transport": transport}
        )
        assert "sttEndpoint" not in config
        assert "sttModel" not in config
        assert "sttApiKeyEnv" not in config

def test_unknown_gateway_inventory_is_not_an_absent_audio_alias(
    monkeypatch, served_inventory
):
    voice = load_script()
    _install_gateway_stt(monkeypatch, voice, served_inventory)

    def unknown(*_args):
        unknown.last_error = "gateway unavailable"
        return None

    monkeypatch.setattr(voice, "_gateway_alias", unknown)
    config = voice.get_voice_config(
        "pro", options={"probe_routes": True, "stt_transport": "local"}
    )
    assert "sttEndpoint" not in config


def test_gateway_audio_rate_limit_does_not_trigger_direct_fallback(
    monkeypatch, served_inventory
):
    voice = load_script()

    def rate_limited(*_args, **_kwargs):
        return type(
            "Result",
            (),
            {
                "status": "unavailable",
                "notes": ("rate limited",),
                "http_status": 429,
                "auth_failure": None,
            },
        )()

    _install_gateway_stt(monkeypatch, voice, served_inventory, probe=rate_limited)
    config = voice.get_voice_config(
        "pro", options={"probe_routes": True, "stt_transport": "local"}
    )
    assert "sttEndpoint" not in config
