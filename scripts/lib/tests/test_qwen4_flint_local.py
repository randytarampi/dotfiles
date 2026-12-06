"""Read-only local Qwen4 and Flint 1.1 qualification contracts.

Passing mocks do not establish native oMLX tool/vision support or host fitness.
"""

from unittest.mock import patch

import pytest

import tier_resolve

QWEN = "Qwen4-35B-A3B-oQ4e-mtp"
FLINT = "RecursiveSI/flint-v1.1-int4"


def fixture_model(name, *, model_type):
    return {"name": name, "provider": "omlx", "model_type": model_type}


def resolve(models, details, *, profile=None, observer=None):
    with patch.object(
        tier_resolve,
        "get_model_details",
        side_effect=lambda name, provider="ollama": details[name],
    ):
        return tier_resolve.resolve_roles_from_list(
            models, profile=profile, category_observer=observer
        )


def test_qualified_qwen4_and_flint_enter_code_gen_without_forced_winner():
    models = [
        fixture_model(QWEN, model_type="vlm"),
        fixture_model(FLINT, model_type="llm"),
    ]
    details = {
        QWEN: {
            "param_count": 35,
            "is_moe": True,
            "capabilities": ["completion", "tools", "thinking", "vision"],
        },
        FLINT: {
            "param_count": 39.8,
            "is_moe": True,
            "capabilities": ["completion", "tools", "thinking"],
        },
    }
    categories = []
    selected = resolve(models, details, profile="loud", observer=categories.append)
    candidates = {m["name"] for m in categories[0]["code-gen"]}
    assert candidates == {QWEN, FLINT}
    assert selected["solo"] == "omlx/" + QWEN
    assert selected["code-gen"] in {"omlx/" + QWEN, "omlx/" + FLINT}
    assert selected["code-gen_2"] != selected["code-gen"]
    assert selected["reasoning"] in {"omlx/" + QWEN, "omlx/" + FLINT}


@pytest.mark.parametrize(
    "capabilities",
    [
        [],
        ["completion", "thinking"],
        ["completion", "thinking", "vision"],
        ["completion", "tools"],
    ],
)
def test_missing_new_model_capabilities_do_not_create_chat_or_solo_routes(
    capabilities,
):
    models = [fixture_model(QWEN, model_type="vlm")]
    details = {
        QWEN: {
            "param_count": 35,
            "is_moe": True,
            "capabilities": capabilities,
        }
    }
    categories = []
    selected = resolve(models, details, observer=categories.append)
    if {"completion", "thinking", "tools"}.issubset(set(capabilities)):
        assert selected["code-gen"] == "omlx/" + QWEN
    else:
        assert selected.get("code-gen") != "omlx/" + QWEN
    # The legacy resolver may degrade _local:solo to code-gen, but it
    # cannot advertise this candidate as a four-capability solo model.
    assert categories[0]["solo"] == []


def test_flint11_never_inherits_qwen4_vision_or_a_stale_older_model():
    models = [fixture_model(FLINT, model_type="llm")]
    details = {
        FLINT: {
            "param_count": 39.8,
            "is_moe": True,
            "capabilities": ["completion", "thinking", "tools"],
        }
    }
    categories = []
    selected = resolve(models, details, observer=categories.append)
    assert selected["code-gen"] == "omlx/" + FLINT
    assert categories[0]["solo"] == []
    assert all(
        "ornith" not in name.lower() and "qwen3" not in name.lower()
        for name in selected.values()
        if isinstance(name, str)
    )
