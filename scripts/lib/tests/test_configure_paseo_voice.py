import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / "configure-paseo-voice.py"
SPEC = importlib.util.spec_from_file_location("configure_paseo_voice", SCRIPT)
voice = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(voice)


@pytest.mark.parametrize(
    "override, value",
    [
        ("OMLX_BASE_URL", "https://external.example"),
        ("OMLX_HOST", "external.example"),
        ("OMLX_BASE_URL", "ftp://127.0.0.1:8000"),
        ("OMLX_BASE_URL", "http://127.0.0.1"),
        ("OMLX_BASE_URL", "http://user:pass@127.0.0.1:8000"),
        ("OMLX_BASE_URL", "http://127.0.0.1:8000/#fragment"),
        ("OMLX_BASE_URL", "http://8.8.8.8:8000"),
    ],
)
def test_probe_refuses_nonlocal_origin_before_network(monkeypatch, override, value):
    for name in ("OMLX_BASE_URL", "OMLX_HOST", "OMLX_PORT", "OMLX_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(voice.GATE, "1")
    monkeypatch.setenv("OMLX_API_KEY", "synthetic-test-key")
    monkeypatch.setenv(override, value)
    calls = []
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: calls.append(a))
    monkeypatch.setattr(
        voice, "list_omlx_models", lambda **kwargs: calls.append(kwargs)
    )

    assert voice.main(["--probe-routes"]) == 1
    assert calls == []


@pytest.mark.parametrize(
    "origin", ["http://127.0.0.1:8000", "http://localhost:8000", "http://[::1]:8000"]
)
def test_loopback_origin_reaches_discovery(monkeypatch, origin):
    for name in ("OMLX_BASE_URL", "OMLX_HOST", "OMLX_PORT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(voice.GATE, "1")
    monkeypatch.setenv("OMLX_BASE_URL", origin)
    calls = []
    monkeypatch.setattr(
        voice, "list_omlx_models", lambda **kwargs: calls.append(kwargs) or []
    )

    assert voice.main(["--probe-routes"]) == 1
    assert calls == [{"strict": True}]


def test_native_local_vad_preserves_exact_direct_omlx_stt_tts_routes(tmp_path):
    models_dir = tmp_path.resolve() / "models"
    selection = {
        "stt": {"wire_model": "Qwen3-ASR-1.7B-8bit"},
        "tts": {"wire_model": "Qwen3-TTS-12Hz-1.7B-CustomVoice-8bit"},
    }
    rendered = voice.render(
        selection,
        "http://127.0.0.1:11427/v1",
        "omlx-local",
        "serena",
        str(models_dir),
    )
    fields = dict(line.split("=", 1) for line in rendered.splitlines()[1:])

    assert fields["PASEO_VOICE_TURN_DETECTION_PROVIDER"] == "local"
    assert fields["PASEO_LOCAL_MODELS_DIR"] == str(models_dir)
    assert fields["PASEO_DICTATION_STT_PROVIDER"] == "openai"
    assert fields["PASEO_VOICE_STT_PROVIDER"] == "openai"
    assert fields["PASEO_VOICE_TTS_PROVIDER"] == "openai"
    assert fields["OPENAI_STT_BASE_URL"] == "http://127.0.0.1:11427/v1"
    assert fields["OPENAI_TTS_BASE_URL"] == "http://127.0.0.1:11427/v1"
    assert fields["STT_MODEL"] == "Qwen3-ASR-1.7B-8bit"
    assert fields["TTS_MODEL"] == "Qwen3-TTS-12Hz-1.7B-CustomVoice-8bit"
    assert fields["TTS_VOICE"] == "serena"
    assert fields["OPENAI_STT_API_KEY"] == "omlx-local"
    assert fields["OPENAI_TTS_API_KEY"] == "omlx-local"
    assert "PASEO_VOICE_TURN_DETECTION_PROVIDER='openai'" not in rendered


def test_existing_private_adapter_is_replaced_with_backup(tmp_path):
    path = tmp_path / "dotfiles-voice.env"
    original = "# Managed Paseo speech adapter (owner-only)\n"
    path.write_text(original, encoding="utf-8")
    path.chmod(0o600)
    updated = (
        "# Managed Paseo speech adapter (owner-only)\n"
        "PASEO_VOICE_TURN_DETECTION_PROVIDER=local\n"
    )
    voice.write_new(path, updated)
    assert path.read_text(encoding="utf-8") == updated
    assert path.stat().st_mode & 0o777 == 0o600
    backup = path.with_suffix(path.suffix + ".bak")
    assert backup.read_text(encoding="utf-8") == original
    assert backup.stat().st_mode & 0o777 == 0o600


def test_existing_private_adapter_can_skip_backup(tmp_path):
    path = tmp_path / "dotfiles-voice.env"
    original = "# Managed Paseo speech adapter (owner-only)\n"
    path.write_text(original, encoding="utf-8")
    path.chmod(0o600)
    updated = original + "PASEO_VOICE_TURN_DETECTION_PROVIDER=local\n"
    voice.write_new(path, updated, no_backup=True)
    assert path.read_text(encoding="utf-8") == updated
    assert not path.with_suffix(path.suffix + ".bak").exists()


@pytest.mark.parametrize(
    "value",
    [None, "", "relative/path", "https://example.org/models", "/tmp/models\nBAD=1"],
)
def test_local_vad_worker_requires_explicit_safe_absolute_models_dir(value):
    with pytest.raises(ValueError, match="local VAD models directory"):
        voice.validate_local_vad_models_dir(value)


def test_local_vad_worker_refuses_symlinked_models_path(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "redirect"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError, match="non-symlinked"):
        voice.validate_local_vad_models_dir(str(link / "models"))


def test_local_vad_worker_can_reuse_explicit_private_paseo_models_dir(tmp_path):
    home = tmp_path.resolve() / "paseo"
    models = home / "models" / "local-speech"
    assert voice.validate_local_vad_models_dir(str(models)) == str(models)
    assert not models.exists()


def _paseo_route_env(monkeypatch, tmp_path, *, gate):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv(voice.GATE, "1")
    monkeypatch.setenv("OMLX_BASE_URL", "http://127.0.0.1:11427")
    for name in ("OMLX_HOST", "OMLX_PORT", "OMLX_API_KEY", "PASEO_LOCAL_MODELS_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DOTFILES_USE_DIRECT_MEDIA_FALLBACK", "1" if gate else "0")
    models = [
        {"name": "Qwen3-ASR-1.7B-8bit", "model_type": "audio_stt"},
        {"name": "Qwen3-TTS-12Hz-1.7B-CustomVoice-8bit", "model_type": "audio_tts"},
    ]
    monkeypatch.setattr(voice, "list_omlx_models", lambda **_: models)
    monkeypatch.setattr(voice, "get_litellm_proxy_mode", lambda: True)
    monkeypatch.setattr(voice, "read_key", lambda _path: "scoped-gateway-key")
    monkeypatch.setattr(
        voice,
        "fetch_gateway_models",
        lambda *_: ["Qwen4-35B-A3B-oQ4e-mtp", "chat"],
    )
    monkeypatch.setattr(
        voice.speech_routes, "read_ledger_audio_aliases", lambda _ids, **_kwargs: ()
    )
    monkeypatch.setattr(
        voice,
        "local_endpoint_for",
        lambda *_: ("http://127.0.0.1:11427/v1", "OMLX_API_KEY"),
    )
    return models


def test_gateway_without_speech_route_uses_gated_direct_paseo_route(
    monkeypatch, tmp_path
):
    _paseo_route_env(monkeypatch, tmp_path, gate=True)
    calls = []

    def choose(
        operation,
        models,
        endpoint,
        key,
        served,
        preferred,
        previous,
        *,
        key_reference=None,
        voice="serena",
        probe_timeout=120,
    ):
        calls.append((operation, endpoint, key, served, key_reference))
        return {"name": "chosen", "wire_model": "chosen", "endpoint": endpoint}

    monkeypatch.setattr(voice, "choose", choose)

    assert voice.main(["--probe-routes"]) == 0
    assert calls == [
        (
            "stt",
            "http://127.0.0.1:11427/v1",
            "omlx-local",
            None,
            "OMLX_API_KEY",
        ),
        (
            "tts",
            "http://127.0.0.1:11427/v1",
            "omlx-local",
            None,
            "OMLX_API_KEY",
        ),
    ]


def test_gate_off_refuses_direct_paseo_fallback_and_names_the_gate(
    monkeypatch, tmp_path, capsys
):
    _paseo_route_env(monkeypatch, tmp_path, gate=False)
    called = []
    monkeypatch.setattr(
        voice,
        "choose",
        lambda *args, **kwargs: called.append(1)
        or {"name": "x", "wire_model": "x", "endpoint": "x"},
    )

    assert voice.main(["--probe-routes"]) == 1
    assert called == []
    assert "DOTFILES_USE_DIRECT_MEDIA_FALLBACK" in capsys.readouterr().err


def test_empty_gateway_inventory_refuses_paseo_route(monkeypatch, tmp_path, capsys):
    _paseo_route_env(monkeypatch, tmp_path, gate=True)
    monkeypatch.setattr(voice, "fetch_gateway_models", lambda *_: [])

    assert voice.main(["--probe-routes"]) == 1
    assert "unavailable or empty" in capsys.readouterr().err


def test_gateway_with_ledger_proof_uses_the_gateway_route(monkeypatch, tmp_path):
    _paseo_route_env(monkeypatch, tmp_path, gate=True)
    alias = "omlx/Qwen3-ASR-1.7B-8bit"
    monkeypatch.setattr(voice, "fetch_gateway_models", lambda *_: [alias, "chat"])
    monkeypatch.setattr(
        voice.speech_routes,
        "read_ledger_audio_aliases",
        lambda *a, **k: (alias,),
    )
    calls = []

    def choose(
        operation,
        models,
        endpoint,
        key,
        served,
        preferred,
        previous,
        *,
        key_reference=None,
        voice="serena",
        probe_timeout=120,
    ):
        calls.append((operation, endpoint, key, served, key_reference))
        return {"name": "chosen", "wire_model": "chosen", "endpoint": endpoint}

    monkeypatch.setattr(voice, "choose", choose)

    assert voice.main(["--probe-routes"]) == 0
    assert calls[0] == (
        "stt",
        "http://127.0.0.1:4000/v1",
        "scoped-gateway-key",
        [alias],
        "LITELLM_PASEO_KEY",
    )
