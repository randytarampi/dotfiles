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
    assert quiet["reasoning"] == "ollama/gemma4:12b"
    assert balanced["code-gen"] == resolve(FLEET)["code-gen"]
    assert loud["code-gen"] == "ollama/ornith:35b"
    assert loud["reasoning"] == "ollama/qwen3:32b"
    assert loud["vision"] == "ollama/gemma4:12b"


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


def test_quiet_substitutes_qualified_gemma_reasoning_candidate():
    resolved = resolve_reasoning_admission(["thinking", "tools"], 4096)

    assert resolved["reasoning"] == "ollama/gemma4:12b"


def test_quiet_gemma_substitution_searches_all_qualified_candidates():
    models = [
        {"name": "mellum:6b", "provider": "ollama", "param_count": 6},
        {"name": "gemma4:31b", "provider": "ollama", "param_count": 31},
        {"name": "gemma4:12b", "provider": "ollama", "param_count": 12},
    ]
    details = {
        "mellum:6b": {
            "param_count": 6,
            "capabilities": ["thinking", "completion", "tools"],
            "embedding_length": 4096,
            "is_moe": False,
        },
        "gemma4:31b": {
            "param_count": 31,
            "capabilities": ["completion", "vision", "tools"],
            "embedding_length": 4096,
            "is_moe": False,
        },
        "gemma4:12b": {
            "param_count": 12,
            "capabilities": ["thinking", "completion", "tools", "vision"],
            "embedding_length": 4096,
            "is_moe": False,
        },
    }
    with patch.object(
        tier_resolve,
        "get_model_details",
        side_effect=lambda name, provider="ollama": details[name],
    ):
        resolved = tier_resolve.resolve_roles_from_list(
            models, min_reasoning_embedding=4096, profile="quiet"
        )

    assert resolved["reasoning"] == "ollama/gemma4:12b"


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


def test_quiet_gemma_selection_sizes_by_name_when_details_omit_counts():
    models = [
        {"name": "mellum:6b", "provider": "ollama", "param_count": 6},
        {"name": "gemma4-14b-noshow", "provider": "ollama", "param_count": None},
        {"name": "gemma4:8b", "provider": "ollama", "param_count": 8},
    ]
    details = {
        "mellum:6b": {
            "param_count": 6,
            "capabilities": ["thinking", "completion", "tools"],
            "is_moe": False,
        },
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
    # count — an unknown-size Gemma must not outrank a known smaller one.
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
    assert resolved["reasoning"] == "ollama/gemma4:12b"
    assert resolved["vision"] == "ollama/gemma4:12b"
    assert resolved["lightweight"] == "ollama/gemma4:12b"
    assert resolved["solo"] == f"omlx/{qwen}"


# Exact IDs seen in owner-selected oMLX checkpoints. Qualification is metadata-
# based; these fixture tests cannot prove a real inference/tool/image round trip.
LOCAL_DECEMBER_CHECKPOINTS = (
    ("mlx-community/Qwen4-35B-A3B-oQ4e-mtp", "vlm"),
    ("mlx-community/Inkling-2-Mini-oQ4e-mtp", "vlm"),
    ("RecursiveSI/flint-v1.1-int4", "llm"),
    ("mlx-community/flint-mixed-3-4bit", "llm"),
    ("Jundot/ERNIE-5.5-Flash-Preview-oQ2h-mtp", "llm"),
    ("Jundot/DeepSeek-V4.1-Flash-1017-oQ2.9h-mtp", "vlm"),
    ("Jundot/Hy4-oQ4h-mtp", "vlm"),
    ("Jundot/Hy4-flash-oQ4h-mtp", "vlm"),
    ("Jundot/GLM-5.3-Flash-oQ2.5e-mtp", "vlm"),
    ("Jundot/Qwen3.8-Flash-Next-oQ2.5e-fp16-mtp", "vlm"),
)


@pytest.mark.parametrize("model_id,model_type", LOCAL_DECEMBER_CHECKPOINTS)
def test_curated_local_family_supports_namespaced_discovery(model_id, model_type):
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
    model_id = "mlx-community/Inkling-2-Mini-oQ4e-mtp"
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
        "mlx-community/Inkling-2-Mini-oQ4e-mtp",
        "omlx/Jundot/Hy4-oQ4h-mtp",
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
            }
        ),
        "metadata_capabilities": lambda details: {"tools", "completion"},
    }
    with patch.object(tier_resolve, "resolve_engine", return_value=engine):
        details = tier_resolve.get_model_details(wire_id, provider="omlx")
    expected = wire_id.removeprefix("omlx/")
    assert seen == [expected]
    assert {"vision", "thinking", "tools", "completion"} <= set(details["capabilities"])


def test_curated_visual_model_without_thinking_is_observer_only():
    model_id = "mlx-community/Inkling-2-Mini-oQ4e-mtp"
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
        )
    assert selected.get("code-gen") != "omlx/" + model_id
    assert selected.get("reasoning") != "omlx/" + model_id
    assert selected.get("solo") != "omlx/" + model_id
    assert selected["vision"] == "omlx/" + model_id
    assert not categories[0]["solo"]


def test_curated_model_without_vision_never_fills_observer():
    model_id = "Jundot/Hy4-flash-oQ4h-mtp"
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
