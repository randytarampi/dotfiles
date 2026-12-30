"""Alias-first local resolution and runtime fallback contracts.

These tests pin the December 2026 local changes: oMLX serves *aliases*, the
canonical checkpoint ids keep resolving, curated modality preferences replace
their predecessors, local presets carry ordered fallback chains, and an
explicit local override that cannot be served degrades to the ranked winner
instead of becoming a broken primary.
"""

import pytest

import ai_models
import litellm_config
import local_engines
import omlx
import tier_registry
import tier_resolve

STATUS_PAYLOAD = {
    "data": [
        {
            "id": "Qwen4-35B-A3B-4bit",
            "model_alias": "qwen4",
            "model_type": "llm",
            "model_path": "/models/qwen4",
        },
        {
            "id": "Cohere-Transcribe-1.5B",
            "model_alias": "cohere-transcribe",
            "model_type": "audio_stt",
        },
        {
            "id": "Qwen3-ASR-1.7B-8bit",
            "model_alias": "qwen3-asr",
            "model_type": "audio_stt",
        },
    ]
}


@pytest.fixture
def served_status(monkeypatch):
    """Serve a deterministic /v1/models/status payload to the module."""

    def _get_json(path, params=None):
        if path.rstrip("/").endswith("/models/status"):
            return STATUS_PAYLOAD
        # ``/v1/models`` serves the visible ids only: aliases where the model is
        # aliased, canonical ids otherwise.
        return {
            "data": [
                {"id": "qwen4", "object": "model"},
                {"id": "cohere-transcribe", "object": "model"},
                {"id": "qwen3-asr", "object": "model"},
            ]
        }

    omlx._STATUS_CACHE.clear()
    monkeypatch.setattr(omlx, "_get_json", _get_json)
    yield STATUS_PAYLOAD
    omlx._STATUS_CACHE.clear()


@pytest.fixture
def status_unavailable(monkeypatch):
    """Make the status endpoint unreachable, as when oMLX is down."""

    def _get_json(path, params=None):
        raise RuntimeError("status down")

    omlx._STATUS_CACHE.clear()
    monkeypatch.setattr(omlx, "_get_json", _get_json)
    yield
    omlx._STATUS_CACHE.clear()


def test_canonical_names_resolve_to_served_aliases(served_status):
    assert omlx.served_alias_for("Qwen4-35B-A3B-4bit") == "qwen4"
    assert omlx.served_alias_for("cohere-transcribe") == "cohere-transcribe"
    assert omlx.resolve_served_alias("omlx/Qwen3-ASR-1.7B-8bit") == "omlx/qwen3-asr"
    assert omlx.canonical_model_id("qwen4") == "Qwen4-35B-A3B-4bit"
    assert omlx.served_alias_index()["Cohere-Transcribe-1.5B"] == "cohere-transcribe"


def test_model_settings_aliases_map_canonical_to_served_alias(
    tmp_path, monkeypatch, status_unavailable
):
    path = tmp_path / "model_settings.json"
    path.write_text(
        '{"models": {"Qwen4-35B-A3B-oQ4h-mtp": '
        '{"additional_aliases": ["qwen4", "qwen4-35b-a3b"]}}}',
        encoding="utf-8",
    )
    monkeypatch.setenv("OMLX_MODEL_SETTINGS_PATH", str(path))
    assert omlx.served_alias_for("Qwen4-35B-A3B-oQ4h-mtp") == "qwen4"
    assert omlx.canonical_model_id("qwen4") == "Qwen4-35B-A3B-oQ4h-mtp"
    assert omlx.served_alias_for("qwen4") == "qwen4"


def test_unknown_names_pass_through_unchanged(status_unavailable):
    assert omlx.resolve_served_alias("omlx/mystery") == "omlx/mystery"
    assert omlx.served_alias_for("mystery") == "mystery"
    assert omlx.is_served_omlx_model("qwen4") is False


def test_discovery_records_alias_and_canonical_identity(served_status):
    models = omlx.list_omlx_models()
    record = models[0]
    assert record["name"] == "qwen4"
    assert record["model_alias"] == "qwen4"
    assert record["canonical_model"] == "Qwen4-35B-A3B-4bit"
    assert record["discovery_source"] == "omlx"


def test_merge_never_keeps_an_alias_and_its_canonical_together():
    pools = [
        (
            "omlx",
            [
                {
                    "name": "qwen4",
                    "provider": "omlx",
                    "model_alias": "qwen4",
                    "canonical_model": "Qwen4-35B-A3B-4bit",
                },
                {
                    "name": "Qwen4-35B-A3B-4bit",
                    "provider": "omlx",
                    "model_alias": "qwen4",
                    "canonical_model": "Qwen4-35B-A3B-4bit",
                },
            ],
        )
    ]
    merged = local_engines.merge_local_pools([], pools)
    assert [model["name"] for model in merged] == ["qwen4"]


def test_merge_matches_an_alias_through_its_canonical_id():
    """lfm3-omni must replace lfm3-omni:2b-mxfp8, not sit beside it.

    The alias carries no size token, so its own identity is (lfm3, 0, {omni})
    and never matches the Ollama tag; the canonical id normalizes to
    (lfm3, 2, {omni}) and does.
    """
    pools = [
        (
            "omlx",
            [
                {
                    "name": "lfm3-omni",
                    "provider": "omlx",
                    "model_alias": "lfm3-omni",
                    "canonical_model": "LFM3-Omni-2B-MLX-8bit",
                }
            ],
        )
    ]
    merged = local_engines.merge_local_pools(
        [{"name": "lfm3-omni:2b-mxfp8", "size_gb": 2.0, "provider": "ollama"}], pools
    )
    assert [model["name"] for model in merged] == ["lfm3-omni"]
    assert merged[0]["provider"] == "omlx"
    assert merged[0]["equivalent_ollama_names"] == ["lfm3-omni:2b-mxfp8"]


def test_merge_records_every_ollama_spelling_replaced_by_one_omlx_alias():
    pools = [
        (
            "omlx",
            [
                {
                    "name": "lfm3-omni",
                    "provider": "omlx",
                    "model_alias": "lfm3-omni",
                    "canonical_model": "LFM3-Omni-2B-MLX-8bit",
                }
            ],
        )
    ]
    merged = local_engines.merge_local_pools(
        [
            {"name": "lfm3-omni:2b-mxfp8", "size_gb": 2.0, "provider": "ollama"},
            {"name": "lfm3-omni:2b-mlx", "size_gb": 2.0, "provider": "ollama"},
        ],
        pools,
    )
    assert [model["name"] for model in merged] == ["lfm3-omni"]
    assert merged[0]["equivalent_ollama_names"] == [
        "lfm3-omni:2b-mlx",
        "lfm3-omni:2b-mxfp8",
    ]


def test_merge_matches_the_d1_omni_alias_through_its_canonical_id():
    pools = [
        (
            "omlx",
            [
                {
                    "name": "d1-omni",
                    "provider": "omlx",
                    "model_alias": "d1-omni",
                    "canonical_model": "d1-Omni-2B-MLX-8bit",
                }
            ],
        )
    ]
    merged = local_engines.merge_local_pools(
        [{"name": "d1-omni:2b-mxfp8", "size_gb": 2.0, "provider": "ollama"}], pools
    )
    assert [model["name"] for model in merged] == ["d1-omni"]
    assert merged[0]["equivalent_ollama_names"] == ["d1-omni:2b-mxfp8"]


def test_merge_does_not_merge_distinct_models_by_canonical_id():
    pools = [
        (
            "omlx",
            [
                {
                    "name": "qwen4",
                    "provider": "omlx",
                    "model_alias": "qwen4",
                    "canonical_model": "Qwen4-35B-A3B-4bit",
                }
            ],
        )
    ]
    merged = local_engines.merge_local_pools(
        [
            {"name": "qwen3:7b", "size_gb": 4.0, "provider": "ollama"},
            {"name": "lfm3-omni:2b-mxfp8", "size_gb": 2.0, "provider": "ollama"},
        ],
        pools,
    )
    assert sorted(model["name"] for model in merged) == [
        "lfm3-omni:2b-mxfp8",
        "qwen3:7b",
        "qwen4",
    ]
    assert "equivalent_ollama_names" not in merged[-1] or not merged[-1].get(
        "equivalent_ollama_names"
    )


def test_merge_does_not_key_equivalence_on_a_sizeless_alias_alone():
    # No canonical id and no size token: nothing proves checkpoint equivalence,
    # so both entries stay. A substring match would wrongly merge them.
    pools = [("omlx", [{"name": "flint", "provider": "omlx"}])]
    merged = local_engines.merge_local_pools(
        [{"name": "flint-9b", "size_gb": 9.0, "provider": "ollama"}], pools
    )
    assert sorted(model["name"] for model in merged) == ["flint", "flint-9b"]


def test_engine_equivalent_names_reports_replaced_ollama_copies():
    pools = [
        (
            "omlx",
            [
                {
                    "name": "lfm3-omni",
                    "provider": "omlx",
                    "model_alias": "lfm3-omni",
                    "canonical_model": "LFM3-Omni-2B-MLX-8bit",
                }
            ],
        ),
        (
            "ollama",
            [{"name": "lfm3-omni:2b-mxfp8", "provider": "ollama"}],
        ),
    ]
    assert local_engines.engine_equivalent_names(pools) == {"lfm3-omni:2b-mxfp8"}
    assert local_engines.engine_equivalent_names(pools[:1]) == set()


def test_merge_still_prefers_omlx_on_an_exact_name_collision():
    pools = [("omlx", [{"name": "qwen4", "provider": "omlx"}])]
    merged = local_engines.merge_local_pools(
        [{"name": "qwen4", "size_gb": 1.0, "provider": "ollama"}], pools
    )
    assert [model["provider"] for model in merged] == ["omlx"]


def test_stt_preference_ranks_cohere_transcribe_first():
    ordered = ai_models.ordered_by_modality_preference(
        [
            {"name": name}
            for name in ("qwen3-asr", "whisper-large", "cohere-transcribe")
        ],
        "audio_stt",
    )
    assert [model["name"] for model in ordered] == [
        "cohere-transcribe",
        "qwen3-asr",
        "whisper-large",
    ]


def test_exact_served_alias_outranks_its_canonical_checkpoint():
    ordered = ai_models.ordered_by_modality_preference(
        [
            {"name": "Qwen3-TTS-12Hz-1.7B-CustomVoice-8bit"},
            {"name": "chatterbox"},
            {"name": "qwen3-tts"},
        ],
        "audio_tts",
    )
    assert [model["name"] for model in ordered] == [
        "qwen3-tts",
        "Qwen3-TTS-12Hz-1.7B-CustomVoice-8bit",
        "chatterbox",
    ]


def test_specific_reranker_alias_outranks_its_shared_prefix():
    assert ai_models.modality_preference_rank("jina-reranker", "reranker") == 0
    assert ai_models.modality_preference_rank("jina-reranker-v3-mlx", "reranker") == 1
    # Unknown names rank after every curated slot, never before one.
    assert ai_models.modality_preference_rank("unknown-reranker", "reranker") == len(
        ai_models.modality_preference("reranker")
    )


def test_service_summary_puts_tts_alias_first():
    models = [
        {"name": "Qwen3-TTS-12Hz-1.7B-CustomVoice-8bit", "model_type": "audio_tts"},
        {"name": "chatterbox", "model_type": "audio_tts"},
        {"name": "qwen3-tts", "model_type": "audio_tts"},
    ]
    summary = tier_registry.service_assignment_summary(
        models, speech_services={"tts": [f"omlx/{m['name']}" for m in models]}
    )
    assert summary["tts"][0] == "omlx/qwen3-tts"


def test_specialized_guards_cover_the_alias_vocabulary():
    for name in ("cohere-transcribe", "jina-reranker", "clef-2", "d1-omni"):
        assert ai_models.is_specialized_model_name(name), name
    assert not ai_models.is_specialized_model_name("qwen4")


def test_modality_predecessor_is_suppressed_only_while_replacement_is_served():
    entries = [
        {"model_name": "omlx/cohere-transcribe"},
        {"model_name": "omlx/qwen3-asr"},
        {"model_name": "omlx/Qwen3-ASR-1.7B-8bit"},
        {"model_name": "omlx/jina-reranker-v3-mlx"},
    ]
    kept = [
        item["model_name"]
        for item in litellm_config._suppress_modality_predecessors(entries)
    ]
    # cohere-transcribe is served, so the canonical ASR spelling is dropped;
    # the distinct qwen3-asr checkpoint stays as the STT fallback. jina-reranker
    # is not served here, so its predecessor legitimately stays published.
    assert kept == [
        "omlx/cohere-transcribe",
        "omlx/qwen3-asr",
        "omlx/jina-reranker-v3-mlx",
    ]


def test_cohere_keeps_canonical_qwen_asr_when_alias_is_absent():
    entries = [
        {"model_name": "omlx/cohere-transcribe"},
        {"model_name": "omlx/Qwen3-ASR-1.7B-8bit"},
    ]
    kept = [
        item["model_name"]
        for item in litellm_config._suppress_modality_predecessors(entries)
    ]
    assert kept == ["omlx/cohere-transcribe", "omlx/Qwen3-ASR-1.7B-8bit"]


def test_modality_predecessor_suppression_keeps_the_last_resort():
    entries = [{"model_name": "omlx/jina-reranker-v3-mlx"}]
    kept = [
        item["model_name"]
        for item in litellm_config._suppress_modality_predecessors(entries)
    ]
    assert kept == ["omlx/jina-reranker-v3-mlx"]


REGISTRY = {
    "presets": {
        "local": {
            "orchestrator": {"model": "_local:code-gen"},
            "oracle": {"model": "_local:reasoning"},
            "librarian": {"model": "_local:lightweight"},
        }
    }
}
CATEGORY_MODELS = {
    "code-gen": "omlx/flint",
    "reasoning": "omlx/qwen4",
    "lightweight": "omlx/inkling-2-mini",
}
CATEGORY_POOLS = {
    "code-gen": [
        "omlx/flint",
        "omlx/qwen4",
        "omlx/inkling-2-mini",
        "omlx/mistral-5-nano",
    ],
    "reasoning": ["omlx/qwen4"],
    "lightweight": ["omlx/inkling-2-mini"],
}
SERVABLE = {
    "omlx/flint",
    "omlx/qwen4",
    "omlx/inkling-2-mini",
    "omlx/mistral-5-nano",
}


def test_chains_are_ordered_bounded_and_best_first():
    chains = tier_registry.build_role_model_chains(
        REGISTRY, "local", CATEGORY_POOLS, CATEGORY_MODELS, servable_routes=SERVABLE
    )
    assert chains["orchestrator"] == [
        "omlx/flint",
        "omlx/qwen4",
        "omlx/inkling-2-mini",
    ]
    # A single servable candidate keeps the historical plain string: an array
    # of one cannot advance at runtime.
    assert chains["oracle"] == "omlx/qwen4"
    assert chains["librarian"] == "omlx/inkling-2-mini"


def test_local_override_anchors_every_qualified_category():
    registry = {
        "presets": {
            "local": {
                "orchestrator": {"model": "_local:code-gen"},
                "oracle": {"model": "_local:reasoning"},
                "designer": {"model": "_local:code-gen"},
                "observer": {"model": "_local:vision"},
            }
        }
    }
    categories = {
        "code-gen": "omlx/mellum-2-instruct",
        "reasoning": "omlx/mellum-2-thinking",
        "vision": "omlx/lfm3-omni",
    }
    roles = tier_registry.materialize_role_models(
        registry,
        "local",
        categories,
        ["observer=omlx/qwen4"],
        servable_routes={
            "omlx/qwen4",
            "omlx/mellum-2-instruct",
            "omlx/mellum-2-thinking",
            "omlx/lfm3-omni",
        },
        qualified_categories={"omlx/qwen4": ["code-gen", "reasoning", "vision"]},
        reuse_local_overrides=True,
    )
    assert roles == {
        "orchestrator": "omlx/qwen4",
        "oracle": "omlx/qwen4",
        "designer": "omlx/qwen4",
        "observer": "omlx/qwen4",
    }
    protected = tier_registry.materialize_role_models(
        registry,
        "local",
        categories,
        ["observer=omlx/qwen4"],
        servable_routes={
            "omlx/qwen4",
            "omlx/mellum-2-instruct",
            "omlx/mellum-2-thinking",
            "omlx/lfm3-omni",
        },
        qualified_categories={"omlx/qwen4": ["code-gen", "reasoning", "vision"]},
        protected_categories={"reasoning"},
        reuse_local_overrides=True,
    )
    assert protected["oracle"] == "omlx/mellum-2-thinking"
    assert protected["orchestrator"] == "omlx/qwen4"
    unanchored = tier_registry.materialize_role_models(
        registry,
        "local",
        categories,
        ["observer=omlx/qwen4"],
        servable_routes={
            "omlx/qwen4",
            "omlx/mellum-2-instruct",
            "omlx/mellum-2-thinking",
            "omlx/lfm3-omni",
        },
        qualified_categories={"omlx/qwen4": ["code-gen", "reasoning", "vision"]},
        reuse_local_overrides=False,
    )
    assert unanchored["orchestrator"] == "omlx/mellum-2-instruct"
    assert unanchored["observer"] == "omlx/qwen4"


def test_service_assignment_summary_covers_non_chat_families():
    summary = tier_registry.service_assignment_summary(
        [
            {"name": "embeddinggemma-2", "provider": "omlx", "model_type": "embedding"},
            {"name": "jina-reranker", "provider": "omlx", "model_type": "reranker"},
            {"name": "d1-omni", "provider": "omlx", "model_type": "decision"},
            {"name": "qwen4", "provider": "omlx", "model_type": "vlm"},
        ],
        candidate_pools={"audio": ["omlx/lfm3-omni"]},
        speech_services={"stt": ["omlx/cohere-transcribe"], "tts": ["omlx/chatterbox"]},
    )
    assert summary == {
        "audio_input": ["omlx/lfm3-omni"],
        "stt": ["omlx/cohere-transcribe"],
        "tts": ["omlx/chatterbox"],
        "embedding": ["omlx/embeddinggemma-2"],
        "reranker": ["omlx/jina-reranker"],
        "decision": ["omlx/d1-omni"],
    }


def test_unservable_local_override_degrades_to_the_ranked_winner():
    chains = tier_registry.build_role_model_chains(
        REGISTRY,
        "local",
        CATEGORY_POOLS,
        CATEGORY_MODELS,
        ["orchestrator=omlx/removed-model"],
        servable_routes=SERVABLE,
    )
    assert chains["orchestrator"][0] == "omlx/flint"


def test_remote_override_keeps_explicit_cloud_model_in_local_preset():
    chains = tier_registry.build_role_model_chains(
        REGISTRY,
        "local",
        CATEGORY_POOLS,
        CATEGORY_MODELS,
        ["orchestrator=openai/gpt-6.3-astra"],
        servable_routes=SERVABLE,
    )
    assert chains["orchestrator"][0] == "openai/gpt-6.3-astra"


def test_canonical_override_promotes_through_the_alias(served_status):
    hint = tier_resolve.resolve_local_hint(
        "omlx/Qwen4-35B-A3B-4bit", SERVABLE | {"omlx/qwen4"}
    )
    assert hint == "omlx/qwen4"
    chains = tier_registry.build_role_model_chains(
        REGISTRY,
        "local",
        CATEGORY_POOLS,
        CATEGORY_MODELS,
        ["orchestrator=omlx/Qwen4-35B-A3B-4bit"],
        servable_routes=SERVABLE,
    )
    assert chains["orchestrator"][0] == "omlx/qwen4"


def test_resolve_local_hint_uses_advertised_alias_with_provider_prefix(monkeypatch):
    import omlx

    monkeypatch.setattr(omlx, "advertised_alias_for", lambda _name: "qwen4-custom")
    hint = tier_resolve.resolve_local_hint(
        "omlx/Qwen4-35B-A3B-4bit", {"omlx/qwen4-custom"}
    )
    assert hint == "omlx/qwen4-custom"


def test_servable_local_routes_carry_only_served_names(served_status):
    routes = tier_resolve.servable_local_routes(omlx.list_omlx_models())
    assert {"omlx/qwen4", "omlx/cohere-transcribe"} <= routes
    # A canonical checkpoint id is not a route the engine answers to; it must
    # resolve *through* the alias instead of being advertised as servable.
    assert "omlx/Qwen4-35B-A3B-4bit" not in routes
    assert (
        tier_resolve.resolve_local_hint("omlx/Qwen4-35B-A3B-4bit", routes)
        == "omlx/qwen4"
    )


def test_gateway_embedding_alias_prefers_the_omlx_alias():
    import openwebui

    alias = openwebui._gateway_embedding_alias(
        fetch=lambda endpoint, key: {
            "ollama/embeddinggemma-2:740m-mxfp8",
            "omlx/embeddinggemma-2",
        },
        endpoint="http://127.0.0.1:4000/v1",
        key_value="key",
    )
    assert alias == "omlx/embeddinggemma-2"


def test_gateway_embedding_alias_falls_back_to_the_ollama_alias():
    import openwebui

    alias = openwebui._gateway_embedding_alias(
        fetch=lambda endpoint, key: {"ollama/embeddinggemma-2:740m-mxfp8"},
        endpoint="http://127.0.0.1:4000/v1",
        key_value="key",
    )
    assert alias == "ollama/embeddinggemma-2:740m-mxfp8"
    assert alias in openwebui.EMBEDDING_ROUTE_ALIASES


def test_embedding_route_key_reads_the_engine_environment(monkeypatch):
    import openwebui

    monkeypatch.setenv("OMLX_API_KEY", "engine-key")
    assert openwebui._embedding_route_key("OMLX_API_KEY") == "engine-key"
    monkeypatch.delenv("OMLX_API_KEY")
    assert openwebui._embedding_route_key("OMLX_API_KEY") is None


def test_keyless_direct_omlx_embedding_route_uses_the_placeholder(monkeypatch):
    import openwebui

    monkeypatch.delenv("OMLX_API_KEY", raising=False)
    # oMLX with skip_api_key_verification=true is a supported keyless loopback
    # deployment: the route is credential-optional, so Open WebUI's openai
    # engine gets the same ``none`` placeholder the modality catalogue uses and
    # oMLX ignores it.
    assert openwebui._embedding_route_credential(
        "OMLX_API_KEY", credential_required=False
    ) == ("none", True)


def test_direct_omlx_route_declares_an_optional_credential(monkeypatch):
    import openwebui

    # The rendered settings must declare the route credential-optional,
    # otherwise the reconciler refuses a keyless host before it can adopt.
    monkeypatch.delenv("OMLX_API_KEY", raising=False)
    monkeypatch.setattr(openwebui, "_disabled", lambda: set())
    monkeypatch.setattr(openwebui, "active_engines", lambda: {"omlx"})
    monkeypatch.setattr(
        openwebui,
        "local_endpoint_for",
        lambda provider, protocol: ("http://127.0.0.1:11427/v1", "OMLX_API_KEY"),
    )
    monkeypatch.setattr(
        openwebui, "iter_engine_models", lambda provider: [{"name": "embeddinggemma-2"}]
    )

    def _qualify(candidates, operation, endpoint, key_reference, probe, **options):
        # A direct transport needs a probed qualification, exactly as a real
        # embed probe supplies it (and as the measured width above implies).
        selected = [
            (provider, model, openwebui.Qualification.PROTOCOL_PROBED)
            for provider, model, _ in candidates
        ]
        return selected, {
            ("omlx", "embeddinggemma-2"): {
                "output_dims": openwebui.EMBEDDING_OUTPUT_DIMS,
                "reason": "probe served 768",
            }
        }

    monkeypatch.setattr(openwebui, "_qualify_candidates", _qualify)
    settings = openwebui._direct_omlx_embedding_settings(True, {})
    assert settings["RAG_EMBEDDING_ENGINE"] == "openai"
    assert settings["RAG_EMBEDDING_MODEL"] == "embeddinggemma-2"
    assert settings["openai_config"]["url"] == "http://127.0.0.1:11427/v1"
    assert settings["_credential_required"] is False
    assert settings["_key_reference"] == "OMLX_API_KEY"
    assert settings["_served_dims"] == openwebui.EMBEDDING_OUTPUT_DIMS


def test_missing_gateway_embedding_key_is_still_unresolved(monkeypatch):
    import openwebui

    monkeypatch.setattr(openwebui, "_litellm_key_value", lambda: None)
    # The gateway route requires the scoped LiteLLM key; the optional-route
    # placeholder must never weaken it.
    assert openwebui._embedding_route_credential(
        openwebui.LITELLM_OPENWEBUI_KEY_PATH
    ) == (None, False)
    assert openwebui._embedding_route_credential(
        openwebui.LITELLM_OPENWEBUI_KEY_PATH, credential_required=True
    ) == (None, False)


def test_engine_key_present_resolves_for_either_route(monkeypatch):
    import openwebui

    monkeypatch.setenv("OMLX_API_KEY", "engine-key")
    assert openwebui._embedding_route_credential(
        "OMLX_API_KEY", credential_required=False
    ) == ("engine-key", True)


CLOUD_REGISTRY = {
    "presets": {
        "ollama-chatgpt": {
            "orchestrator": {"model": "openai/gpt-6.3-astra"},
            "oracle": {"model": "openai/gpt-6.3-astra"},
            "observer": {"model": "openai/gpt-6.3-astra", "variant": "high"},
        }
    }
}


def test_canonical_local_override_on_a_cloud_role_resolves_to_the_alias(served_status):
    routes = tier_resolve.servable_local_routes(omlx.list_omlx_models())
    models = tier_registry.materialize_role_models(
        CLOUD_REGISTRY,
        "ollama-chatgpt",
        {},
        ["observer=omlx/Qwen4-35B-A3B-4bit"],
        servable_routes=routes,
    )
    assert models["observer"] == "omlx/qwen4"
    # Untouched roles keep their source model.
    assert models["orchestrator"] == "openai/gpt-6.3-astra"


def test_unservable_local_override_on_a_cloud_role_keeps_the_source_model():
    models = tier_registry.materialize_role_models(
        CLOUD_REGISTRY,
        "ollama-chatgpt",
        {},
        ["observer=omlx/removed-drive-model"],
        servable_routes={"omlx/qwen4"},
    )
    # A broken local primary is never emitted; the cloud source model stays.
    assert models["observer"] == "openai/gpt-6.3-astra"


def test_cloud_override_without_a_pool_stays_a_blind_override():
    models = tier_registry.materialize_role_models(
        CLOUD_REGISTRY, "ollama-chatgpt", {}, ["observer=openai/gpt-6.2-astra"]
    )
    assert models["observer"] == "openai/gpt-6.2-astra"


def test_cloud_override_with_a_pool_is_not_local_resolved(served_status):
    models = tier_registry.materialize_role_models(
        CLOUD_REGISTRY,
        "ollama-chatgpt",
        {},
        ["observer=openai/gpt-6.2-astra"],
        servable_routes=tier_resolve.servable_local_routes(omlx.list_omlx_models()),
    )
    assert models["observer"] == "openai/gpt-6.2-astra"


def test_ollama_local_override_still_resolves_on_a_cloud_role():
    models = tier_registry.materialize_role_models(
        CLOUD_REGISTRY,
        "ollama-chatgpt",
        {},
        ["observer=ollama/lfm3-omni:2b-mxfp8"],
        servable_routes={"ollama/lfm3-omni:2b-mxfp8", "omlx/lfm3-omni"},
    )
    assert models["observer"] == "ollama/lfm3-omni:2b-mxfp8"


def test_omlx_wins_an_engine_identity_tie_for_a_bare_placeholder_override():
    # A bare name that both engines serve is a tie; oMLX wins it, mirroring
    # merge_local_pools. The role is a placeholder, so the hint applies.
    models = tier_registry.materialize_role_models(
        REGISTRY,
        "local",
        CATEGORY_MODELS,
        ["orchestrator=lfm3-omni:2b-mxfp8"],
        servable_routes={"ollama/lfm3-omni:2b-mxfp8", "omlx/lfm3-omni:2b-mxfp8"},
    )
    assert models["orchestrator"] == "omlx/lfm3-omni:2b-mxfp8"
