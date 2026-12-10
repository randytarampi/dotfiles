import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def load_script():
    spec = importlib.util.spec_from_file_location(
        "voice_cleanup_selection", ROOT / "configure-opencode-voice.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def record(name, provider="ollama", **values):
    return {
        "name": name,
        "provider": provider,
        "capabilities": ["completion"],
        **values,
    }


def configure(monkeypatch, voice, ollama, omlx=(), categories=None, librarian=None):
    monkeypatch.setenv("DOTFILES_USE_LITELLM_PROXY", "false")
    monkeypatch.setenv("DOTFILES_USE_LOCAL_OMLX", "true")
    monkeypatch.setattr(
        voice,
        "iter_engine_discovery",
        lambda provider: type(
            "Discovery",
            (),
            {
                "status": "ok_models",
                "records": tuple(ollama if provider == "ollama" else omlx),
                "reason": "",
            },
        )(),
    )
    monkeypatch.setattr(
        voice, "engine_gate_active", lambda provider: provider == "omlx"
    )
    monkeypatch.setattr(
        voice, "resolve_roles_from_list", lambda *_a, **_kw: categories or {}
    )
    monkeypatch.setattr(
        voice.tier_registry, "apply_placeholder_overrides", lambda *_a: None
    )
    monkeypatch.setattr(
        voice.tier_registry,
        "materialize_role_models",
        lambda *_a, **_kw: {"librarian": librarian} if librarian else {},
    )
    monkeypatch.setattr(voice, "_voice_llm_capable", lambda _ref: True)
    monkeypatch.setattr(
        voice, "local_endpoint_for", lambda *_: ("http://127.0.0.1:11434/v1", None)
    )
    monkeypatch.setattr(
        voice, "_render_locator", lambda locator: {"model": locator.selection.model}
    )


def resolve(voice, preset="local"):
    return voice._resolve_local_voice_model({}, preset, {}, {}, 0)[0]


def test_resident_omlx_is_selected_before_cold_ollama(monkeypatch):
    voice = load_script()
    configure(
        monkeypatch,
        voice,
        [record("large-cold", param_count=70)],
        [record("small-resident", "omlx", loaded=True)],
        categories={"lightweight": "ollama/large-cold"},
    )
    assert resolve(voice) == "omlx/small-resident"


def test_audio_speech_category_is_never_selected(monkeypatch):
    voice = load_script()
    configure(
        monkeypatch,
        voice,
        [record("speech-service", model_type="audio_stt")],
        categories={"audio": "ollama/speech-service", "lightweight": "ollama/text"},
    )
    assert resolve(voice) == "ollama/text"


@pytest.mark.parametrize("flag", ["loaded", "pinned"])
def test_loaded_or_pinned_omlx_is_resident(monkeypatch, flag):
    voice = load_script()
    configure(
        monkeypatch,
        voice,
        [record("cold")],
        [record("resident", "omlx", **{flag: True})],
        categories={"lightweight": "ollama/cold"},
    )
    assert resolve(voice) == "omlx/resident"


def test_local_solo_still_prefers_solo(monkeypatch):
    voice = load_script()
    configure(
        monkeypatch,
        voice,
        [record("cold")],
        [record("resident", "omlx", loaded=True)],
        categories={"solo": "ollama/solo", "lightweight": "ollama/cold"},
    )
    assert resolve(voice, "local-solo") == "ollama/solo"


def test_local_solo_falls_back_to_lightweight_without_a_solo_model(monkeypatch):
    voice = load_script()
    configure(
        monkeypatch,
        voice,
        [record("cold")],
        categories={"lightweight": "ollama/cold"},
    )
    assert resolve(voice, "local-solo") == "ollama/cold"


def test_speech_service_category_override_is_never_selected(monkeypatch):
    voice = load_script()
    configure(
        monkeypatch,
        voice,
        [record("speech", model_type="audio_stt")],
        categories={"lightweight": "ollama/speech"},
        librarian="ollama/text",
    )
    assert resolve(voice) == "ollama/text"


def test_omlx_opt_out_uses_lightweight_before_librarian(monkeypatch):
    voice = load_script()
    configure(
        monkeypatch,
        voice,
        [record("small"), record("role")],
        [record("resident", "omlx", loaded=True)],
        categories={"lightweight": "ollama/small"},
        librarian="ollama/role",
    )
    monkeypatch.setenv("DOTFILES_USE_LOCAL_OMLX", "false")
    assert resolve(voice) == "ollama/small"


def test_ollama_unknown_does_not_hide_enabled_omlx_voice(monkeypatch):
    voice = load_script()
    monkeypatch.setenv("DOTFILES_USE_LITELLM_PROXY", "false")
    monkeypatch.setenv("DOTFILES_USE_LOCAL_OMLX", "true")
    monkeypatch.setattr(
        voice,
        "iter_engine_discovery",
        lambda provider: type(
            "Discovery",
            (),
            {
                "status": "unknown_error" if provider == "ollama" else "ok_models",
                "records": (
                    ()
                    if provider == "ollama"
                    else (record("resident", "omlx", loaded=True),)
                ),
                "reason": "test",
            },
        )(),
    )
    monkeypatch.setattr(
        voice, "engine_gate_active", lambda provider: provider == "omlx"
    )
    monkeypatch.setattr(voice, "resolve_roles_from_list", lambda *_a, **_kw: {})
    monkeypatch.setattr(
        voice.tier_registry, "apply_placeholder_overrides", lambda *_a: None
    )
    monkeypatch.setattr(
        voice.tier_registry,
        "materialize_role_models",
        lambda *_a, **_kw: {},
    )
    monkeypatch.setattr(voice, "_voice_llm_capable", lambda _ref: True)
    monkeypatch.setattr(
        voice, "local_endpoint_for", lambda *_: ("http://127.0.0.1:11434/v1", None)
    )
    monkeypatch.setattr(
        voice, "_render_locator", lambda locator: {"model": locator.selection.model}
    )
    selected = voice._resolve_local_voice_model({}, "local", {}, {}, 0)
    assert selected[0] == "omlx/resident"
