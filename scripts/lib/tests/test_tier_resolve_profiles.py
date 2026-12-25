from unittest.mock import patch

import pytest

import ai_models
import tier_registry
import tier_resolve

FLEET = [
    {"name": "mellum:6b", "provider": "ollama", "param_count": 6},
    {"name": "ornith:35b", "provider": "ollama", "param_count": 35, "is_moe": True},
    {"name": "gemma4:12b", "provider": "ollama", "param_count": 12},
    {"name": "qwen3:32b", "provider": "ollama", "param_count": 32},
]
DETAILS = {
    "mellum:6b": {
        "param_count": 6,
        "capabilities": ["thinking", "completion", "tools"],
        "is_moe": False,
    },
    "ornith:35b": {
        "param_count": 35,
        "capabilities": ["thinking", "completion", "tools"],
        "is_moe": True,
    },
    "gemma4:12b": {
        "param_count": 12,
        "capabilities": ["thinking", "completion", "tools", "vision"],
        "is_moe": False,
    },
    "qwen3:32b": {
        "param_count": 32,
        "capabilities": ["thinking", "completion", "tools"],
        "is_moe": False,
    },
}


def resolve(models, profile=None):
    with patch.object(
        tier_resolve,
        "get_model_details",
        side_effect=lambda name, provider="ollama": DETAILS[name],
    ):
        return tier_resolve.resolve_roles_from_list(models, profile=profile)


def test_profile_policy_decisive_fleet_selections():
    quiet = resolve(FLEET, "quiet")
    balanced = resolve(FLEET, "balanced")
    loud = resolve(FLEET, "loud")
    assert quiet["code-gen"] == "ollama/mellum:6b"
    assert quiet["reasoning"] == "ollama/mellum:6b"
    assert balanced["code-gen"] == resolve(FLEET)["code-gen"]
    assert loud["code-gen"] == "ollama/ornith:35b"
    assert loud["reasoning"] == "ollama/qwen3:32b"
    assert loud["vision"] == "ollama/gemma4:12b"


def test_thinking_code_gen_requires_proven_thinking():
    models = [
        {"name": "mellum:6b", "provider": "ollama", "param_count": 6},
        {"name": "mellum:6b-instruct", "provider": "ollama", "param_count": 6},
        {"name": "coder:7b", "provider": "ollama", "param_count": 7},
    ]
    details = {
        "mellum:6b": {
            "param_count": 6,
            "capabilities": ["thinking", "completion", "tools"],
            "is_moe": False,
        },
        "mellum:6b-instruct": {
            "param_count": 6,
            "capabilities": ["completion", "tools"],
            "is_moe": False,
        },
        "coder:7b": {
            "param_count": 7,
            "capabilities": ["completion", "tools"],
            "is_moe": False,
        },
    }
    with patch.object(
        tier_resolve,
        "get_model_details",
        side_effect=lambda name, provider="ollama": details[name],
    ):
        balanced = tier_resolve.resolve_roles_from_list(models)
        quiet = tier_resolve.resolve_roles_from_list(models, profile="quiet")
    assert balanced["thinking-code-gen"] == "ollama/mellum:6b"
    assert balanced["code-gen"] in {"ollama/mellum:6b", "ollama/coder:7b"}
    assert quiet["thinking-code-gen"] == "ollama/mellum:6b"


def test_mellum_only_quiet_and_balanced_keep_code_gen():
    models = [FLEET[0]]
    quiet = resolve(models, "quiet")
    balanced = resolve(models, "balanced")
    assert quiet == balanced
    assert quiet["code-gen"] == "ollama/mellum:6b"


def test_balanced_is_strict_no_profile_equality():
    assert resolve(FLEET, "balanced") == resolve(FLEET)


def test_loud_council_gamma_uses_second_codegen_candidate():
    models = [
        {"name": "coder-one:7b", "provider": "ollama", "param_count": 7},
        {"name": "ornith:35b", "provider": "ollama", "param_count": 35, "is_moe": True},
        {"name": "mellum:12b", "provider": "ollama", "param_count": 12},
    ]
    details = {
        model["name"]: {
            "param_count": model["param_count"],
            "capabilities": ["thinking", "completion", "tools"],
            "is_moe": model.get("is_moe", False),
        }
        for model in models
    }
    import json
    from pathlib import Path

    slim = json.loads(
        (
            Path(__file__).parents[3] / "configs/opencode/oh-my-opencode-slim.json"
        ).read_text()
    )
    gamma_placeholder = slim["_tiers"]["local-loud"]["council"]["presets"][
        "local-loud"
    ]["gamma"]["model"]
    assert gamma_placeholder == "_local:code-gen_2"
    with patch.object(
        tier_resolve,
        "get_model_details",
        side_effect=lambda name, provider="ollama": details[name],
    ):
        resolved = tier_resolve.resolve_roles_from_list(models, profile="loud")
    gamma = resolved[gamma_placeholder.removeprefix("_local:")]
    assert gamma == "ollama/mellum:12b"
    assert gamma != resolved["code-gen"]


def test_index_three_placeholders_degrade_to_existing_model():
    one_model = [FLEET[0]]
    resolved = resolve(one_model, "loud")
    assert resolved["code-gen_3"] == resolved["code-gen"]
    assert resolved["lightweight_3"] == resolved["lightweight"]

    two_codegen = FLEET[:2]
    resolved = resolve(two_codegen, "loud")
    assert resolved["code-gen_3"] in {resolved["code-gen"], resolved["code-gen_2"]}


def test_indexed_seats_deduplicate_fallback_candidates():
    models = [
        {"name": "flint:7b", "provider": "ollama", "param_count": 7},
        {"name": "tiny:1b", "provider": "ollama", "param_count": 1},
    ]
    details = {
        "flint:7b": {
            "param_count": 7,
            "capabilities": ["thinking", "completion", "tools"],
            "is_moe": False,
        },
        "tiny:1b": {
            "param_count": 1,
            "capabilities": ["thinking", "completion", "tools"],
            "is_moe": False,
        },
    }
    with patch.object(
        tier_resolve,
        "get_model_details",
        side_effect=lambda name, provider="ollama": details[name],
    ):
        resolved = tier_resolve.resolve_roles_from_list(models)

    # flint is promoted into reasoning as well as code-gen, so a naive
    # cross-category scan would return flint again for index 1.
    assert resolved["code-gen"] == "ollama/flint:7b"
    assert resolved["code-gen_2"] == "ollama/tiny:1b"
    # The lightweight seat is tiny, so its secondary seat must use the
    # distinct fallback rather than repeating tiny.
    assert resolved["lightweight"] == "ollama/tiny:1b"
    assert resolved["lightweight_2"] == "ollama/flint:7b"


def test_secondary_seat_checks_other_categories_before_resident_reuse():
    models = [
        {"name": "mellum:6b", "provider": "ollama", "param_count": 6},
        {"name": "tiny:1b", "provider": "ollama", "param_count": 1},
    ]
    details = {
        "mellum:6b": {
            "param_count": 6,
            "capabilities": ["completion", "tools"],
            "is_moe": False,
        },
        "tiny:1b": {
            "param_count": 1,
            "capabilities": ["completion", "tools"],
            "is_moe": False,
        },
    }
    with patch.object(
        tier_resolve,
        "get_model_details",
        side_effect=lambda name, provider="ollama": details[name],
    ):
        resolved = tier_resolve.resolve_roles_from_list(models)

    # reasoning is empty, so code-gen_2 must not reuse code-gen before finding
    # the distinct lightweight resident.
    assert resolved["code-gen"] == "ollama/mellum:6b"
    assert resolved["code-gen_2"] == "ollama/tiny:1b"
    assert resolved["lightweight"] == "ollama/tiny:1b"
    assert resolved["lightweight_2"] == "ollama/mellum:6b"


def test_moe_codegen_reuse_keeps_lightweight_seats_distinct():
    models = [
        {"name": "qwen3-coder:30b", "provider": "ollama", "param_count": 30},
        {"name": "coder-b:7b", "provider": "ollama", "param_count": 7},
        {"name": "phi:3b", "provider": "ollama", "param_count": 3},
    ]
    details = {
        "qwen3-coder:30b": {
            "param_count": 30,
            "capabilities": ["completion", "thinking", "tools", "vision"],
            "is_moe": True,
        },
        "coder-b:7b": {
            "param_count": 7,
            "capabilities": ["completion", "thinking", "tools"],
            "is_moe": False,
        },
        "phi:3b": {
            "param_count": 3,
            "capabilities": ["completion", "tools"],
            "is_moe": False,
        },
    }
    with patch.object(
        tier_resolve,
        "get_model_details",
        side_effect=lambda name, provider="ollama": details[name],
    ):
        resolved = tier_resolve.resolve_roles_from_list(models, moe_codegen_reuse=True)

    assert resolved["lightweight"] == "ollama/qwen3-coder:30b"
    assert resolved["lightweight_2"] == "ollama/coder-b:7b"
    assert resolved["lightweight_3"] == "ollama/phi:3b"
    assert (
        len(
            {
                resolved["lightweight"],
                resolved["lightweight_2"],
                resolved["lightweight_3"],
            }
        )
        == 3
    )


def test_classification_report_exposes_candidate_pools_and_speech_services():
    models = [
        {
            "name": "Qwen4-35B-A3B-oQ4e-mtp",
            "provider": "omlx",
            "model_type": "vlm",
            "size_gb": 37.0,
        },
        {
            "name": "Inkling-2-Mini-oQ4e-mtp",
            "provider": "omlx",
            "model_type": "vlm",
            "size_gb": 18.0,
        },
        {
            "name": "Qwen3-ASR-1.7B-8bit",
            "provider": "omlx",
            "model_type": "audio_stt",
            "capabilities": ["stt"],
            "size_gb": 2.6,
        },
        {
            "name": "Qwen3-TTS-12Hz-1.7B-CustomVoice-8bit",
            "provider": "omlx",
            "model_type": "audio_tts",
            "capabilities": ["tts"],
            "size_gb": 2.5,
        },
        {
            "name": "LFM-STS-1.6B-8bit",
            "provider": "omlx",
            "model_type": "audio_sts",
            "size_gb": 1.6,
        },
    ]
    details = {
        "Qwen4-35B-A3B-oQ4e-mtp": {
            "param_count": 35,
            "capabilities": ["completion", "thinking", "tools", "vision"],
            "is_moe": True,
        },
        "Inkling-2-Mini-oQ4e-mtp": {
            "param_count": 26,
            "capabilities": ["completion", "tools", "vision"],
            "is_moe": True,
        },
    }
    report = {}
    with patch.object(
        tier_resolve,
        "get_model_details",
        side_effect=lambda name, provider="ollama": details.get(
            name, {"capabilities": [], "param_count": None}
        ),
    ):
        tier_resolve.resolve_roles_from_list(models, classification_report=report)

    assert "omlx/Inkling-2-Mini-oQ4e-mtp" in report["candidate_pools"]["vision"]
    for routes in report["candidate_pools"].values():
        assert len(routes) == len(set(routes))
    assert report["speech_services"] == {
        "stt": ["omlx/Qwen3-ASR-1.7B-8bit"],
        "tts": ["omlx/Qwen3-TTS-12Hz-1.7B-CustomVoice-8bit"],
        "sts": ["omlx/LFM-STS-1.6B-8bit"],
    }
    assert "omlx/LFM-STS-1.6B-8bit" not in report["speech_services"]["stt"]
    assert "omlx/LFM-STS-1.6B-8bit" not in report["speech_services"]["tts"]


def test_solo_prefers_larger_moe_when_config_marks_both_moe():
    models = [
        {
            "name": "Inkling-2-Mini-oQ4h-mtp",
            "provider": "omlx",
            "model_type": "vlm",
            "size_gb": 18.0,
        },
        {
            "name": "Qwen4-35B-A3B-oQ4h-mtp",
            "provider": "omlx",
            "model_type": "vlm",
            "size_gb": 37.0,
        },
    ]
    details = {
        "Inkling-2-Mini-oQ4h-mtp": {
            "param_count": 26,
            "capabilities": ["completion", "thinking", "tools", "vision"],
            "is_moe": True,
        },
        "Qwen4-35B-A3B-oQ4h-mtp": {
            "param_count": 35,
            "capabilities": ["completion", "thinking", "tools", "vision"],
            "is_moe": True,
        },
    }
    with patch.object(
        tier_resolve,
        "get_model_details",
        side_effect=lambda name, provider="omlx": details[name],
    ):
        resolved = tier_resolve.resolve_roles_from_list(models)

    assert resolved["solo"] == "omlx/Qwen4-35B-A3B-oQ4h-mtp"


def test_loud_council_gamma_resolves_on_small_fleets():
    models = [{"name": "smol-coder:4b", "provider": "ollama", "param_count": 4}]
    details = {
        "smol-coder:4b": {
            "param_count": 4,
            "capabilities": ["completion", "tools"],
            "is_moe": False,
        }
    }
    with patch.object(
        tier_resolve,
        "get_model_details",
        side_effect=lambda name, provider="ollama": details[name],
    ):
        resolved = tier_resolve.resolve_roles_from_list(models, profile="loud")

    assert resolved["code-gen_2"] == resolved["code-gen"]
    assert resolved["code-gen_2"] == "ollama/smol-coder:4b"


def test_category_override_supremacy_for_each_profile():
    registry = {"presets": {"local": {"orchestrator": {"model": "_local:code-gen"}}}}
    for profile in ("quiet", "balanced", "loud"):
        classified = tier_registry.classify_models_for_preset(
            FLEET, registry, "local", profile=profile
        )
        tier_registry.apply_placeholder_overrides(
            classified, ["code-gen=ollama/explicit"]
        )
        assert classified["code-gen"] == "ollama/explicit"


@pytest.mark.parametrize(
    "inventory", ["ollama", "omlx", "mixed", "absent", "unknown", "untyped"]
)
def test_specialized_inventory_never_fills_chat_seats(inventory):
    names = [
        "ornith-1.5:35b-a3b",
        "mellum2:12b-a2.5b",
        "gemma4:12b-mxfp8",
        "whisper-2",
        "qwen3-asr:1.7b",
        "qwen3-tts",
        "chatterbox-tts",
        "nomic-embed-text",
        "markitdown",
        "strands-decider:2b",
    ]
    specialized = {
        "whisper-2": "audio_stt",
        "qwen3-asr:1.7b": "audio_stt",
        "qwen3-tts": "audio_tts",
        "chatterbox-tts": "audio_tts",
        "nomic-embed-text": "embedding",
        "markitdown": "conversion",
        "strands-decider:2b": "decision",
    }
    provider = "omlx" if inventory == "omlx" else "ollama"
    models = (
        [
            {
                "name": name,
                "provider": provider,
                "model_type": specialized.get(name, "llm"),
            }
            for name in names
        ]
        if inventory != "absent"
        else []
    )
    # Real discovery shape: Ollama discovery emits only name/size/provider —
    # no model_type — and the healthy `ollama show` lookup supplies no
    # model_type either. The name-level exclusion must still fire.
    untyped = inventory == "untyped"
    if untyped:
        models = [
            {"name": name, "provider": provider, "size_gb": 8.0} for name in names
        ]
    if inventory == "mixed":
        models.extend({**model, "provider": "omlx"} for model in models[:3])
    details = {
        name: {
            "param_count": 12,
            "capabilities": [],
            "model_type": specialized.get(name, "llm"),
        }
        for name in names
    }
    if untyped:
        # Healthy-path details carry no model_type; nothing is typed here.
        details = {name: {"param_count": 12, "capabilities": []} for name in names}
    with patch.object(
        tier_resolve,
        "get_model_details",
        side_effect=lambda name, provider="ollama": details.get(name, {}),
    ):
        selected = tier_resolve.resolve_roles_from_list(models)
    chat_seats = {role: ref for role, ref in selected.items() if role != "audio"}
    # Normalized comparison: selected refs are provider-qualified, so bare
    # names would intersect nothing and the assertion would pass vacuously.
    forbidden = {ai_models.strip_provider_prefix(ref) for ref in chat_seats.values()}
    chat_violations = forbidden & set(specialized)
    assert (
        not chat_violations
    ), f"specialized models on chat seats ({inventory}): {chat_violations}"
    if inventory != "absent":
        # A real chat model must survive selection: containment must not be
        # achieved by emptying the chat pool.
        assert chat_seats.get("code-gen"), f"no chat seat filled ({inventory})"
        assert chat_seats["code-gen"].endswith("ornith-1.5:35b-a3b")
    if untyped:
        # Untyped specialized audio cannot be identified, so it must resolve
        # no seat at all — the conservative outcome (voice keeps its typed
        # oMLX path); it must never leak into a chat seat instead.
        assert selected.get("audio") is None


def test_untyped_gemma4audio_never_reaches_any_seat():
    # gemma4audio:12b normalizes through the same family-prefix identity as
    # gemma4:12b (local_engines._model_identity discards family-prefix
    # tokens), so name-level admission is the guard that matters — the
    # untyped audio model must hold no seat, chat or audio.
    models = [
        {"name": "strands-decider:2b", "provider": "ollama", "size_gb": 2.0},
        {"name": "gemma4audio:12b", "provider": "ollama", "size_gb": 8.0},
        {"name": "ornith-1.5:35b-a3b", "provider": "ollama", "size_gb": 24.0},
    ]
    with patch.object(
        tier_resolve, "get_model_details", side_effect=lambda *a, **k: {}
    ):
        selected = tier_resolve.resolve_roles_from_list(models)
    refs = {ai_models.strip_provider_prefix(ref) for ref in selected.values() if ref}
    assert not refs & {"strands-decider:2b", "gemma4audio:12b"}
    assert selected.get("audio") is None
    assert selected.get("code-gen") == "ollama/ornith-1.5:35b-a3b"


def test_ollama_metadata_type_excludes_decider_and_name_qualified_candidates_need_caps():
    models = [
        {"name": "strands-decider:2b", "provider": "ollama"},
        {"name": "ornith-1.5:35b-a3b", "provider": "ollama"},
    ]
    details = {
        "strands-decider:2b": {
            "param_count": 2,
            "model_type": "decision",
            "capabilities": [],
        },
        "ornith-1.5:35b-a3b": {
            "param_count": 35,
            "model_type": "llm",
            "capabilities": [],
        },
    }
    with patch.object(
        tier_resolve,
        "get_model_details",
        side_effect=lambda name, provider="ollama": details[name],
    ):
        selected = tier_resolve.resolve_roles_from_list(models)
    assert all("strands-decider" not in value for value in selected.values() if value)
    assert selected["code-gen"] == "ollama/ornith-1.5:35b-a3b"
    assert selected["code-gen_2"] == selected["code-gen"]


def resolve_reasoning_admission(gemma_capabilities, gemma_embedding):
    models = [
        {"name": "mellum:6b", "provider": "ollama", "param_count": 6},
        {"name": "gemma4:12b", "provider": "ollama", "param_count": 12},
    ]
    details = {
        "mellum:6b": {
            "param_count": 6,
            "capabilities": ["thinking", "completion", "tools"],
            "embedding_length": 4096,
            "is_moe": False,
        },
        "gemma4:12b": {
            "param_count": 12,
            "capabilities": gemma_capabilities,
            "embedding_length": gemma_embedding,
            "is_moe": False,
        },
    }
    with patch.object(
        tier_resolve,
        "get_model_details",
        side_effect=lambda name, provider="ollama": details[name],
    ):
        return tier_resolve.resolve_roles_from_list(
            models, min_reasoning_embedding=4096, profile="quiet"
        )


def test_quiet_keeps_reasoning_candidate_when_gemma_lacks_thinking():
    resolved = resolve_reasoning_admission(["completion", "tools"], 2048)

    assert resolved["reasoning"] == "ollama/mellum:6b"


def test_quiet_keeps_reasoning_candidate_when_gemma_embedding_is_too_small():
    resolved = resolve_reasoning_admission(["thinking", "tools"], 2048)

    assert resolved["reasoning"] == "ollama/mellum:6b"


def test_quiet_picks_the_smallest_qualified_reasoning_candidate():
    resolved = resolve_reasoning_admission(["thinking", "tools"], 4096)

    assert resolved["reasoning"] == "ollama/mellum:6b"


def test_quiet_reasoning_searches_all_qualified_candidates_for_the_smallest():
    models = [
        {"name": "gemma4:31b", "provider": "ollama", "param_count": 31},
        {"name": "gemma4:12b", "provider": "ollama", "param_count": 12},
        {"name": "gemma4:8b", "provider": "ollama", "param_count": 8},
    ]
    details = {
        name: {
            "param_count": params,
            "capabilities": ["thinking", "completion", "tools", "vision"],
            "embedding_length": 4096,
            "is_moe": False,
        }
        for name, params in (
            ("gemma4:31b", 31),
            ("gemma4:12b", 12),
            ("gemma4:8b", 8),
        )
    }
    with patch.object(
        tier_resolve,
        "get_model_details",
        side_effect=lambda name, provider="ollama": details[name],
    ):
        resolved = tier_resolve.resolve_roles_from_list(
            models, min_reasoning_embedding=4096, profile="quiet"
        )

    assert resolved["reasoning"] == "ollama/gemma4:8b"


def test_omlx_status_moe_metadata_beats_name_pattern():
    engine = {
        "metadata_lookup": lambda name: {"is_moe": True},
        "metadata_capabilities": lambda status: [],
    }
    with patch.object(tier_resolve, "resolve_engine", return_value=engine):
        details = tier_resolve.get_model_details(
            "dense-named-model-9b", provider="omlx"
        )

    assert details["is_moe"] is True


def test_loud_ranking_preserves_source_moe_metadata():
    models = [
        {"name": "moe-coder:9b", "provider": "omlx", "is_moe": True, "param_count": 9},
        {
            "name": "dense-coder:30b",
            "provider": "omlx",
            "is_moe": False,
            "param_count": 30,
        },
    ]
    failing_details = {
        "param_count": None,
        "capabilities": [],
        "architecture": None,
        "embedding_length": None,
        "context_length": None,
        "quantization": None,
        "is_moe": False,
    }
    with patch.object(tier_resolve, "get_model_details", return_value=failing_details):
        resolved = tier_resolve.resolve_roles_from_list(models, profile="loud")

    assert resolved["code-gen"] == "omlx/moe-coder:9b"


def test_promoted_reasoning_entry_carries_source_moe_metadata():
    models = [
        {
            "name": "moe-coder:90b",
            "provider": "omlx",
            "is_moe": True,
            "param_count": 90,
        },
        {
            "name": "dense-coder:30b",
            "provider": "omlx",
            "is_moe": False,
            "param_count": 30,
        },
    ]
    details = {
        # Detail lookup succeeds on capabilities (so the MoE model is
        # promoted to reasoning) but cannot establish MoE status.
        "moe-coder:90b": {
            "param_count": None,
            "capabilities": ["thinking", "completion", "tools"],
            "is_moe": False,
        },
        "dense-coder:30b": {
            "param_count": None,
            "capabilities": ["thinking", "completion", "tools"],
            "is_moe": False,
        },
    }
    with patch.object(
        tier_resolve,
        "get_model_details",
        side_effect=lambda name, provider="ollama": details[name],
    ):
        resolved = tier_resolve.resolve_roles_from_list(models, profile="balanced")

    # The promoted MoE entry must not masquerade as dense in the density
    # sort merely because the detail lookup missed its MoE status.
    assert resolved["reasoning"] == "omlx/dense-coder:30b"


def test_quiet_sizes_by_name_when_details_omit_counts():
    models = [
        {"name": "gemma4-14b-noshow", "provider": "ollama", "param_count": None},
        {"name": "gemma4:8b", "provider": "ollama", "param_count": 8},
        {"name": "gemma4:31b", "provider": "ollama", "param_count": 31},
    ]
    details = {
        "gemma4-14b-noshow": {
            "param_count": None,
            "capabilities": ["thinking", "completion", "tools"],
            "is_moe": False,
        },
        "gemma4:8b": {
            "param_count": 8,
            "capabilities": ["thinking", "completion", "tools"],
            "is_moe": False,
        },
        "gemma4:31b": {
            "param_count": 31,
            "capabilities": ["thinking", "completion", "tools"],
            "is_moe": False,
        },
    }
    with patch.object(
        tier_resolve,
        "get_model_details",
        side_effect=lambda name, provider="ollama": details[name],
    ):
        resolved = tier_resolve.resolve_roles_from_list(
            models, min_reasoning_embedding=0, profile="quiet"
        )

    # Size must come from the name tag when the detail lookup omits the
    # count - an unknown-size Gemma must not outrank a known smaller one.
    assert resolved["reasoning"] == "ollama/gemma4:8b"


@pytest.mark.parametrize("duplicate_position", [None, "first", "last"])
def test_solo_only_model_keeps_its_engine_route(duplicate_position):
    """Real quiet policy and excluded duplicates must preserve the solo route."""
    qwen = "Qwen3.8-27B-4bit"
    fleet = [
        FLEET[0],
        FLEET[2],
        {"name": qwen, "provider": "omlx", "param_count": 27},
    ]
    details = {
        **DETAILS,
        qwen: {
            "param_count": 27,
            "capabilities": ["thinking", "completion", "tools", "vision"],
            "is_moe": False,
        },
    }
    excluded = {
        "name": qwen,
        "provider": "ollama",
        "model_type": "embedding",
        "param_count": 27,
    }
    if duplicate_position == "first":
        fleet.insert(0, excluded)
    elif duplicate_position == "last":
        fleet.append(excluded)

    def metadata(name, provider="ollama"):
        assert (name, provider) != (qwen, "ollama")
        return details[name]

    with patch.object(tier_resolve, "get_model_details", side_effect=metadata):
        resolved = tier_resolve.resolve_roles_from_list(fleet, profile="quiet")
    assert resolved["code-gen"] == "ollama/mellum:6b"
    assert resolved["reasoning"] == "ollama/mellum:6b"
    assert resolved["vision"] == "ollama/gemma4:12b"
    assert resolved["lightweight"] == "ollama/gemma4:12b"
    assert resolved["solo"] == f"omlx/{qwen}"


@pytest.mark.parametrize(
    "family,model_type",
    (
        ("Qwen4", "vlm"),
        ("Flint", "llm"),
        ("Flint-v1.1", "llm"),
        ("Inkling", "vlm"),
        ("ERNIE", "llm"),
        ("DeepSeek", "vlm"),
        ("Hy4", "vlm"),
        ("Hy4-flash", "vlm"),
        ("GLM", "vlm"),
        ("Qwen3", "vlm"),
        ("Qwen3.8-Flash-Next", "vlm"),
        ("Agents", "llm"),
        ("Glimmer", "llm"),
        ("Hy3", "vlm"),
        ("North", "llm"),
    ),
)
def test_curated_local_family_supports_namespaced_discovery(family, model_type):
    model_id = f"example-org/{family}-sample"
    details = {
        "param_count": 35,
        "is_moe": True,
        "capabilities": ["completion", "thinking", "tools"],
    }
    if model_type == "vlm":
        details["capabilities"].append("vision")
    seen = []
    with patch.object(tier_resolve, "get_model_details", return_value=details):
        selected = tier_resolve.resolve_roles_from_list(
            [{"name": model_id, "provider": "omlx", "model_type": model_type}],
            category_observer=seen.append,
        )
    assert [entry["name"] for entry in seen[0]["code-gen"]] == [model_id]
    assert selected["code-gen"] == "omlx/" + model_id
    if model_type == "vlm":
        assert [m["name"] for m in seen[0]["solo"]] == [model_id]
        assert selected["vision"] == "omlx/" + model_id
    else:
        assert not seen[0]["solo"]
        assert not selected.get("vision")


@pytest.mark.parametrize(
    "capabilities",
    (
        [],
        ["completion", "tools"],
        ["completion", "thinking"],
        ["thinking", "tools"],
    ),
)
def test_curated_local_models_need_all_reported_chat_capabilities(capabilities):
    model_id = "example-org/Inkling-sample"
    seen = []
    details = {"param_count": 20, "capabilities": capabilities, "is_moe": False}
    with patch.object(tier_resolve, "get_model_details", return_value=details):
        selected = tier_resolve.resolve_roles_from_list(
            [{"name": model_id, "provider": "omlx", "model_type": "vlm"}],
            category_observer=seen.append,
        )
    assert not seen[0]["code-gen"]
    assert not seen[0]["solo"]
    assert selected.get("code-gen") != "omlx/" + model_id


@pytest.mark.parametrize(
    "wire_id",
    (
        "example-org/Inkling-sample",
        "omlx/example-org/Hy4-sample",
    ),
)
def test_omlx_metadata_lookup_preserves_huggingface_namespaced_ids(wire_id):
    seen = []
    engine = {
        "metadata_lookup": lambda model: (
            seen.append(model)
            or {
                "model_type": "vlm",
                "param_count": 35,
                "capabilities": ["vision", "thinking"],
                "supports_tools": True,
            }
        ),
        "metadata_capabilities": lambda details: {"tools", "completion"},
    }
    with patch.object(tier_resolve, "resolve_engine", return_value=engine):
        details = tier_resolve.get_model_details(wire_id, provider="omlx")
    expected = wire_id.removeprefix("omlx/")
    assert seen == [expected]
    assert {"vision", "thinking", "tools", "completion"} <= set(details["capabilities"])


@pytest.mark.parametrize("profile", [None, "quiet", "balanced", "loud"])
@pytest.mark.parametrize("reuse", [False, True])
def test_curated_visual_model_without_thinking_is_observer_only(profile, reuse):
    model_id = "example-org/Inkling-sample"
    details = {
        "param_count": 20,
        "is_moe": False,
        "capabilities": ["completion", "tools", "vision"],
    }
    categories = []
    with patch.object(tier_resolve, "get_model_details", return_value=details):
        selected = tier_resolve.resolve_roles_from_list(
            [{"name": model_id, "provider": "omlx", "model_type": "vlm"}],
            category_observer=categories.append,
            profile=profile,
            moe_codegen_reuse=reuse,
        )
    assert selected == {"vision": "omlx/" + model_id}
    assert not any(categories[0].values())


def test_curated_model_without_vision_never_fills_observer():
    model_id = "example-org/Hy4-flash-sample"
    details = {
        "param_count": 20,
        "is_moe": False,
        "capabilities": ["completion", "thinking", "tools"],
    }
    with patch.object(tier_resolve, "get_model_details", return_value=details):
        selected = tier_resolve.resolve_roles_from_list(
            [{"name": model_id, "provider": "omlx", "model_type": "llm"}]
        )
    assert selected.get("vision") != "omlx/" + model_id


@pytest.mark.parametrize("profile", [None, "quiet", "balanced", "loud"])
@pytest.mark.parametrize("reuse", [False, True])
def test_observer_only_cannot_take_worker_or_council_seats(profile, reuse):
    visual = "example-org/Inkling-sample"
    worker = "mellum:6b"
    details = {
        visual: {
            "param_count": 20,
            "capabilities": ["completion", "tools", "vision"],
        },
        worker: {
            "param_count": 6,
            "capabilities": ["completion", "thinking", "tools"],
        },
    }
    with patch.object(
        tier_resolve,
        "get_model_details",
        side_effect=lambda name, provider="ollama": details[name],
    ):
        selected = tier_resolve.resolve_roles_from_list(
            [{"name": visual, "provider": "omlx", "model_type": "vlm"}, worker],
            profile=profile,
            moe_codegen_reuse=reuse,
        )
    assert selected["vision"] == f"omlx/{visual}"
    assert all(
        ref == f"ollama/{worker}" for role, ref in selected.items() if role != "vision"
    )
    for category in ("reasoning", "code-gen", "lightweight"):
        for suffix in ("", "_2", "_3"):
            assert selected[category + suffix] == f"ollama/{worker}"


@pytest.mark.parametrize(
    "name", ["deepseek-coder:7b", "qwen3-coder:7b", "qwen3.8-coder:7b"]
)
def test_established_coder_keeps_completion_only_contract(name):
    with patch.object(
        tier_resolve,
        "get_model_details",
        return_value={"param_count": 7, "capabilities": ["completion"]},
    ):
        seen = []
        result = tier_resolve.resolve_roles_from_list(
            [name], category_observer=seen.append
        )
    assert result["code-gen"] == f"ollama/{name}"
    assert [entry["name"] for entry in seen[0]["code-gen"]] == [name]


@pytest.mark.parametrize("name", ["deepseek-r1:7b", "deepseek-reasoning:7b"])
def test_reasoning_tagged_deepseek_keeps_reasoning_primary(name):
    with patch.object(
        tier_resolve,
        "get_model_details",
        return_value={
            "param_count": 7,
            "capabilities": ["completion", "thinking", "tools"],
        },
    ):
        seen = []
        result = tier_resolve.resolve_roles_from_list(
            [name], category_observer=seen.append
        )
    assert result["reasoning"] == f"ollama/{name}"
    assert seen[0]["reasoning"][0]["name"] == name
    assert seen[0]["reasoning"][0]["primary_category"] == "reasoning"


def test_explicit_coder_name_wins_over_reasoning_tag():
    name = "deepseek-r1-coder:7b"
    with patch.object(
        tier_resolve,
        "get_model_details",
        return_value={
            "param_count": 7,
            "capabilities": ["completion", "thinking", "tools"],
        },
    ):
        seen = []
        tier_resolve.resolve_roles_from_list([name], category_observer=seen.append)
    assert seen[0]["code-gen"][0]["name"] == name
    assert seen[0]["code-gen"][0]["primary_category"] == "code-gen"


@pytest.mark.parametrize(
    "name", ["Qwen4-coder", "Flint-thinking", "Qwen3.8-Flash-Next"]
)
def test_new_family_markers_do_not_bypass_strict_admission(name):
    with patch.object(
        tier_resolve,
        "get_model_details",
        return_value={"param_count": 20, "capabilities": ["completion", "tools"]},
    ):
        assert not tier_resolve.resolve_roles_from_list([name])


@pytest.mark.parametrize(
    "name", ["Northstar-20B", "Agentship-20B", "Qwen4-100B-thinking/example-20B"]
)
def test_family_and_publisher_boundaries(name):
    assert tier_resolve.extract_param_count(name) == 20
    worker = "mellum:6b"
    seen = []
    with patch.object(
        tier_resolve,
        "get_model_details",
        return_value={
            "param_count": 20,
            "capabilities": ["completion", "thinking", "tools"],
        },
    ):
        tier_resolve.resolve_roles_from_list(
            [name, worker], category_observer=seen.append
        )
    assert [entry["name"] for entry in seen[0]["code-gen"]] == [worker]


def test_same_id_on_different_engines_keeps_selected_route():
    model = "inkling-sample"

    def details(name, provider="ollama"):
        assert name == model
        return {
            "param_count": 20,
            "capabilities": (
                ["completion", "thinking", "tools"]
                if provider == "ollama"
                else ["completion", "tools", "vision"]
            ),
        }

    with patch.object(tier_resolve, "get_model_details", side_effect=details):
        selected = tier_resolve.resolve_roles_from_list(
            [
                {"name": model, "provider": "ollama"},
                {"name": model, "provider": "omlx", "model_type": "vlm"},
            ]
        )
    assert selected["code-gen"] == f"ollama/{model}"
    assert selected["vision"] == f"omlx/{model}"
    assert selected["lightweight_2"] == f"ollama/{model}"


def test_same_id_on_different_engines_keeps_qualified_solo():
    model = "inkling-sample"

    def details(name, provider="ollama"):
        assert name == model
        caps = ["completion", "thinking", "tools"]
        if provider == "omlx":
            caps.append("vision")
        return {"param_count": 20, "capabilities": caps}

    with patch.object(tier_resolve, "get_model_details", side_effect=details):
        selected = tier_resolve.resolve_roles_from_list(
            [
                {"name": model, "provider": "ollama"},
                {"name": model, "provider": "omlx", "model_type": "vlm"},
            ]
        )
    assert selected["solo"] == f"omlx/{model}"


@pytest.mark.parametrize(
    "name", ["Qwen4-Thinking", "Flint-reasoning", "deepseek-r1:7b"]
)
@pytest.mark.parametrize("caps", [[], ["thinking", "tools"], ["completion", "tools"]])
def test_strict_reasoning_requires_selected_engine_worker_capabilities(name, caps):
    with patch.object(
        tier_resolve,
        "get_model_details",
        return_value={"param_count": 20, "capabilities": caps},
    ):
        selected = tier_resolve.resolve_roles_from_list([name])
    assert selected == {}


def test_strict_reasoning_keeps_qualified_reusable_worker():
    name = "Qwen4-Thinking"
    with patch.object(
        tier_resolve,
        "get_model_details",
        return_value={
            "param_count": 20,
            "capabilities": ["completion", "thinking", "tools"],
        },
    ):
        selected = tier_resolve.resolve_roles_from_list([name])
    assert selected["reasoning"] == f"ollama/{name}"
    assert selected["code-gen"] == f"ollama/{name}"


def test_strict_reasoning_does_not_borrow_vision_from_other_engine():
    name = "Qwen4-Thinking"

    def details(_name, provider="ollama"):
        caps = ["completion", "thinking", "tools"]
        if provider == "ollama":
            caps.append("vision")
        return {"param_count": 20, "capabilities": caps}

    seen = []
    with patch.object(tier_resolve, "get_model_details", side_effect=details):
        tier_resolve.resolve_roles_from_list(
            [
                {
                    "name": name,
                    "provider": "omlx",
                    "model_type": "llm",
                    "equivalent_ollama_names": [name],
                }
            ],
            category_observer=seen.append,
        )
    assert len(seen) == 1
    assert seen[0]["solo"] == []


@pytest.mark.parametrize("name", ["Qwen4-Thinking", "Flint-reasoning"])
@pytest.mark.parametrize("profile", [None, "quiet", "balanced", "loud"])
@pytest.mark.parametrize("reuse", [False, True])
def test_strict_reasoning_visual_without_thinking_is_observer_only(
    name, profile, reuse
):
    model_id = f"example-org/{name}"
    worker = "mellum:6b"
    details = {
        model_id: {
            "param_count": 20,
            "capabilities": ["completion", "tools", "vision"],
            "is_moe": False,
        },
        worker: {
            "param_count": 6,
            "capabilities": ["completion", "thinking", "tools"],
            "is_moe": False,
        },
    }
    for fleet in (
        [{"name": model_id, "provider": "omlx", "model_type": "vlm"}],
        [{"name": model_id, "provider": "omlx", "model_type": "vlm"}, worker],
    ):
        with patch.object(
            tier_resolve,
            "get_model_details",
            side_effect=lambda n, provider="ollama": details[n],
        ):
            selected = tier_resolve.resolve_roles_from_list(
                fleet, profile=profile, moe_codegen_reuse=reuse
            )
        assert selected["vision"] == f"omlx/{model_id}"
        assert all(
            ref != f"omlx/{model_id}"
            for seat, ref in selected.items()
            if seat != "vision"
        )
        if len(fleet) == 1:
            assert selected == {"vision": f"omlx/{model_id}"}


@pytest.mark.parametrize("name", ["Qwen4-Thinking", "Flint-reasoning"])
@pytest.mark.parametrize("profile", [None, "quiet", "balanced", "loud"])
@pytest.mark.parametrize("reuse", [False, True])
def test_fully_qualified_strict_reasoning_vlm_still_gets_observer(name, profile, reuse):
    model_id = f"example-org/{name}"
    details = {
        "param_count": 20,
        "is_moe": False,
        "capabilities": ["completion", "thinking", "tools", "vision"],
    }
    seen = []
    with patch.object(tier_resolve, "get_model_details", return_value=details):
        selected = tier_resolve.resolve_roles_from_list(
            [{"name": model_id, "provider": "omlx", "model_type": "vlm"}],
            profile=profile,
            moe_codegen_reuse=reuse,
            category_observer=seen.append,
        )
    assert selected["vision"] == f"omlx/{model_id}"
    assert selected["reasoning"] == f"omlx/{model_id}"
    assert [m["name"] for m in seen[0]["solo"]] == [model_id]
