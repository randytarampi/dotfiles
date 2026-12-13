"""Hermetic tests for the ordered speech-route decision (#451)."""

import pytest

from speech_routes import (
    GATE,
    choose_route,
    gate_enabled,
    ledger_audio_aliases,
    served_audio_aliases,
)


def test_proxy_off_uses_the_direct_engine_without_the_gate():
    decision = choose_route(
        "stt",
        proxy_mode=False,
        gate_on=False,
        local_ids=("asr",),
        direct_endpoint="http://127.0.0.1:11427/v1",
        direct_key_reference="OMLX_API_KEY",
    )
    assert decision.stage == "direct"
    assert decision.endpoint == "http://127.0.0.1:11427/v1"
    assert decision.key_reference == "OMLX_API_KEY"


def test_proxy_off_unreachable_engine_is_not_absent():
    decision = choose_route(
        "stt", proxy_mode=False, gate_on=True, local_ids=(), direct_reachable=False
    )
    assert decision.stage == "refused"
    assert "unreachable" in decision.reason


def test_gateway_speech_wins_over_the_direct_engine():
    decision = choose_route(
        "stt",
        proxy_mode=True,
        gate_on=True,
        gateway_speech=("omlx/asr",),
        gateway_config_audio=("omlx/asr",),
        local_ids=("asr",),
        direct_endpoint="http://127.0.0.1:11427/v1",
        direct_key_reference="OMLX_API_KEY",
    )
    assert decision.stage == "gateway"
    assert decision.endpoint is None


def test_unknown_inventory_never_authorises_a_fallback():
    decision = choose_route(
        "stt",
        proxy_mode=True,
        gate_on=True,
        gateway_speech=None,
        gateway_config_audio=None,
        local_ids=("asr",),
        direct_endpoint="http://127.0.0.1:11427/v1",
        direct_key_reference="OMLX_API_KEY",
    )
    assert decision.stage == "refused"
    assert "inventory unavailable" in decision.reason


@pytest.mark.parametrize(
    "gateway_speech, gateway_config_audio",
    [
        ((), None),
        (None, ()),
    ],
)
def test_missing_generated_config_is_unknown_evidence(
    gateway_speech, gateway_config_audio
):
    decision = choose_route(
        "stt",
        proxy_mode=True,
        gate_on=True,
        gateway_speech=gateway_speech,
        gateway_config_audio=gateway_config_audio,
        local_ids=("asr",),
        direct_endpoint="http://127.0.0.1:11427/v1",
        direct_key_reference="OMLX_API_KEY",
    )
    assert decision.stage == "refused"


def test_incomplete_generated_config_blocks_a_fallback():
    decision = choose_route(
        "stt",
        proxy_mode=True,
        gate_on=True,
        gateway_speech=(),
        gateway_config_audio=("omlx/asr",),
        local_ids=("asr",),
        direct_endpoint="http://127.0.0.1:11427/v1",
        direct_key_reference="OMLX_API_KEY",
    )
    assert decision.stage == "gateway"


def test_gate_off_refuses_and_names_the_gate():
    decision = choose_route(
        "tts",
        proxy_mode=True,
        gate_on=False,
        gateway_speech=(),
        gateway_config_audio=(),
        local_ids=("voice",),
        direct_endpoint="http://127.0.0.1:11427/v1",
        direct_key_reference="OMLX_API_KEY",
    )
    assert decision.stage == "refused"
    assert GATE in decision.reason


def test_gate_on_falls_back_to_the_direct_engine_with_its_own_reference():
    decision = choose_route(
        "tts",
        proxy_mode=True,
        gate_on=True,
        gateway_speech=(),
        gateway_config_audio=(),
        local_ids=("voice",),
        direct_endpoint="http://127.0.0.1:11427/v1",
        direct_key_reference="OMLX_API_KEY",
    )
    assert decision.stage == "direct"
    assert decision.endpoint == "http://127.0.0.1:11427/v1"
    assert decision.key_reference == "OMLX_API_KEY"
    assert decision.key_reference != "LITELLM_PASEO_KEY"


def test_unreachable_direct_engine_after_missing_gateway_route_refuses():
    decision = choose_route(
        "stt",
        proxy_mode=True,
        gate_on=True,
        gateway_speech=(),
        gateway_config_audio=(),
        local_ids=("asr",),
        direct_endpoint="http://127.0.0.1:11427/v1",
        direct_key_reference="OMLX_API_KEY",
        direct_reachable=False,
    )
    assert decision.stage == "refused"
    assert "unreachable" in decision.reason


def test_no_local_model_refuses_and_only_gated_hosted_is_allowed():
    common = dict(
        proxy_mode=True,
        gateway_speech=(),
        gateway_config_audio=(),
        local_ids=(),
    )
    refused = choose_route("stt", gate_on=False, **common)
    assert refused.stage == "refused"
    assert GATE in refused.reason

    hosted = choose_route(
        "stt",
        gate_on=True,
        allow_hosted=True,
        hosted_available=True,
        hosted_endpoint="https://api.example/v1",
        hosted_key_reference="OPENAI_API_KEY",
        **common,
    )
    assert hosted.stage == "hosted"
    assert hosted.key_reference == "OPENAI_API_KEY"


def test_gate_enabled_reads_the_documented_name():
    assert gate_enabled({GATE: "1"}) is True
    assert gate_enabled({GATE: "0"}) is False
    assert gate_enabled({}) is False


def test_alias_filters_match_bare_and_qualified_names_only():
    served = ("asr", "omlx/asr", "other/asr-turbo", "chat")
    assert served_audio_aliases(served, ("asr",)) == ("asr", "omlx/asr")
    assert served_audio_aliases(None, ("asr",)) is None

    entries = [
        {"model_name": "omlx/asr", "litellm_params": {"model": "openai/asr"}},
        {"model_name": "asr", "litellm_params": {"model": "openai/asr"}},
        {"model_name": "asr-turbo", "litellm_params": {"model": "openai/asr-turbo"}},
        {"model_name": "chat", "litellm_params": {"model": "openai/chat"}},
    ]
    assert ledger_audio_aliases(entries, ("asr",)) == ("asr",)
    assert ledger_audio_aliases(None, ("asr",)) is None


def test_malformed_or_missing_ledger_is_unknown_not_empty(tmp_path):
    from speech_routes import read_ledger_audio_aliases

    config = tmp_path / "config.yaml"
    ledger = tmp_path / "config.models.json"
    assert read_ledger_audio_aliases(("asr",), config) is None

    ledger.write_text("{not json")
    assert read_ledger_audio_aliases(("asr",), config) is None

    ledger.write_text('{"model_list": []}')
    assert read_ledger_audio_aliases(("asr",), config) is None

    ledger.write_text('["not-an-entry"]')
    assert read_ledger_audio_aliases(("asr",), config) is None

    config.write_text("model_list: []\n")
    ledger.write_text(
        '[{"model_name": "omlx/asr", "litellm_params": {"model": "openai/asr"}}, '
        '{"model_name": "chat", "litellm_params": {"model": "openai/chat"}}]'
    )
    assert read_ledger_audio_aliases(("asr",), config, providers=("omlx",)) == (
        "omlx/asr",
    )


def test_ledger_aliases_require_alias_and_local_transport_proof():
    local_base = "http://127.0.0.1:11427/v1"
    entries = [
        {
            "model_name": "omlx/asr",
            "litellm_params": {"model": "openai/asr", "api_base": local_base},
        },
        {
            "model_name": "asr",
            "litellm_params": {"model": "openai/asr", "api_base": local_base},
        },
        {
            "model_name": "custom",
            "litellm_params": {"model": "openai/asr", "api_base": local_base},
        },
        {
            "model_name": "openai/asr",
            "litellm_params": {
                "model": "openai/asr",
                "api_base": "https://api.openai.com/v1",
            },
        },
        {"model_name": "chat", "litellm_params": {"model": "openai/chat"}},
    ]
    assert ledger_audio_aliases(
        entries,
        ("asr",),
        providers=("omlx",),
        local_api_bases=(local_base,),
    ) == ("asr", "omlx/asr")
    assert ledger_audio_aliases(entries, ("asr",)) == ("asr",)


def test_stale_ledger_evidence_is_unknown(tmp_path):
    from speech_routes import read_ledger_audio_aliases
    import os

    config = tmp_path / "config.yaml"
    ledger = tmp_path / "config.models.json"
    config.write_text("model_list: []\n")
    ledger.write_text(
        '[{"model_name": "omlx/asr", "litellm_params": {"model": "openai/asr"}}]'
    )
    os.utime(ledger, (2_000_000_000, 2_000_000_000))
    os.utime(config, (2_000_000_100, 2_000_000_100))
    assert read_ledger_audio_aliases(("asr",), config) is None

    os.utime(ledger, (2_000_000_200, 2_000_000_200))
    assert read_ledger_audio_aliases(("asr",), config, providers=("omlx",)) == (
        "omlx/asr",
    )


def test_served_speech_wins_even_when_the_ledger_is_unknown():
    decision = choose_route(
        "stt",
        proxy_mode=True,
        gate_on=True,
        gateway_speech=("omlx/asr",),
        gateway_config_audio=None,
        local_ids=("asr",),
        direct_endpoint="http://127.0.0.1:11427/v1",
        direct_key_reference="OMLX_API_KEY",
    )
    assert decision.stage == "gateway"


def test_known_empty_inventory_with_unknown_ledger_refuses():
    decision = choose_route(
        "stt",
        proxy_mode=True,
        gate_on=True,
        gateway_speech=(),
        gateway_config_audio=None,
        local_ids=("asr",),
        direct_endpoint="http://127.0.0.1:11427/v1",
        direct_key_reference="OMLX_API_KEY",
    )
    assert decision.stage == "refused"


def test_unknown_inventory_with_known_empty_ledger_refuses():
    decision = choose_route(
        "stt",
        proxy_mode=True,
        gate_on=True,
        gateway_speech=None,
        gateway_config_audio=(),
        local_ids=("asr",),
        direct_endpoint="http://127.0.0.1:11427/v1",
        direct_key_reference="OMLX_API_KEY",
    )
    assert decision.stage == "refused"


def test_ledger_entries_without_a_valid_binding_are_unknown(tmp_path):
    from speech_routes import read_ledger_audio_aliases

    config = tmp_path / "config.yaml"
    ledger = tmp_path / "config.models.json"
    for payload in (
        '[{"model_name": "chat"}]',
        '[{"model_name": "chat", "litellm_params": "not-a-mapping"}]',
        '[{"model_name": "chat", "litellm_params": {"model": ""}}]',
        '[{"model_name": "chat", "litellm_params": {"model": 7}}]',
    ):
        ledger.write_text(payload)
        assert read_ledger_audio_aliases(("asr",), config) is None


def test_malformed_params_do_not_crash_or_match():
    entries = [
        {"model_name": "asr", "litellm_params": ["nope"]},
        {"model_name": "chat", "litellm_params": "nope"},
    ]
    assert ledger_audio_aliases(entries, ("asr",)) == ()


def test_aliases_must_stay_in_a_local_provider_namespace():
    served = ("asr", "omlx/asr", "ollama/asr", "openai/asr", "cloud/asr")
    assert served_audio_aliases(served, ("asr",), providers=("omlx",)) == (
        "asr",
        "omlx/asr",
    )
    assert served_audio_aliases(served, ("asr",), providers=("omlx", "ollama")) == (
        "asr",
        "ollama/asr",
        "omlx/asr",
    )


def test_ledger_aliases_require_a_local_provider_namespace():
    entries = [
        {"model_name": "omlx/asr", "litellm_params": {"model": "openai/asr"}},
        {"model_name": "openai/asr", "litellm_params": {"model": "openai/asr"}},
        {"model_name": "asr", "litellm_params": {"model": "openai/asr"}},
    ]
    assert ledger_audio_aliases(entries, ("asr",), providers=("omlx",)) == (
        "asr",
        "omlx/asr",
    )


def test_ledger_behind_a_symlinked_parent_is_unknown(tmp_path):
    from speech_routes import read_ledger_audio_aliases

    real = tmp_path / "real"
    real.mkdir()
    config = real / "config.yaml"
    config.write_text("model_list: []\n")
    ledger = real / "config.models.json"
    ledger.write_text(
        '[{"model_name": "omlx/asr", "litellm_params": {"model": "openai/asr"}}]'
    )
    link = tmp_path / "link"
    link.symlink_to(real)

    assert (
        read_ledger_audio_aliases(("asr",), link / "config.yaml", providers=("omlx",))
        is None
    )
