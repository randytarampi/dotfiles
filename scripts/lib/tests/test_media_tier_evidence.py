from unittest.mock import patch

import pytest

import media_probe
import tier_resolve


@pytest.fixture(autouse=True)
def _media_cache_present(monkeypatch):
    monkeypatch.setattr(tier_resolve, "_media_cache_exists", lambda: True)
    monkeypatch.setattr(
        tier_resolve,
        "local_endpoint_for",
        lambda provider, protocol: ("http://localhost/v1", None),
    )


def details(name, provider="ollama"):
    return {
        "param_count": 30,
        "capabilities": ["completion", "thinking", "tools", "vision"],
    }


def evidence(results):
    def lookup(provider, name, *, endpoint, cache_path=None, api_key_env=None):
        return results.get(name, {"vision": None, "audio": None, "reasons": {}})

    return lookup


def test_failed_sight_removes_vision_and_solo_candidacy(monkeypatch):
    models = [
        {"name": "flint-v1.1-int4", "provider": "omlx", "size_gb": 23.0},
        {"name": "Qwen4-35B-A3B-oQ4e-mtp", "provider": "omlx", "size_gb": 33.0},
    ]
    monkeypatch.setattr(
        media_probe,
        "cached_media_evidence",
        evidence(
            {
                "flint-v1.1-int4": {
                    "vision": False,
                    "audio": None,
                    "reasons": {"vision": "fabricated colours"},
                }
            }
        ),
    )
    seen = {}
    with patch.object(tier_resolve, "get_model_details", side_effect=details):
        resolved = tier_resolve.resolve_roles_from_list(
            models, category_observer=seen.update
        )
    assert {model["name"] for model in seen["solo"]} == {"Qwen4-35B-A3B-oQ4e-mtp"}
    assert "flint" not in (resolved.get("vision") or "")


def test_failed_sight_does_not_restore_failed_hearing(monkeypatch):
    models = [{"name": "omni", "provider": "ollama", "size_gb": 3.0}]
    monkeypatch.setattr(
        media_probe,
        "cached_media_evidence",
        evidence(
            {
                "omni": {
                    "vision": False,
                    "audio": False,
                    "reasons": {
                        "vision": "fabricated colours",
                        "audio": "fabricated silence",
                    },
                }
            }
        ),
    )
    with patch.object(
        tier_resolve,
        "get_model_details",
        return_value={
            "param_count": 2,
            "capabilities": ["completion", "tools", "vision", "audio"],
        },
    ):
        resolved = tier_resolve.resolve_roles_from_list(models)
    assert resolved.get("audio") is None


def test_cached_pass_never_adds_a_missing_capability(monkeypatch):
    models = [{"name": "plain", "provider": "omlx", "size_gb": 20.0}]
    monkeypatch.setattr(
        media_probe,
        "cached_media_evidence",
        evidence(
            {
                "plain": {
                    "vision": True,
                    "audio": True,
                    "reasons": {},
                }
            }
        ),
    )
    with patch.object(
        tier_resolve,
        "get_model_details",
        return_value={"param_count": 20, "capabilities": ["completion", "tools"]},
    ):
        resolved = tier_resolve.resolve_roles_from_list(models)
    assert resolved.get("solo") is None


def test_failed_hearing_removes_audio_candidacy(monkeypatch):
    models = [{"name": "omni", "provider": "ollama", "size_gb": 3.0}]
    monkeypatch.setattr(
        media_probe,
        "cached_media_evidence",
        evidence(
            {
                "omni": {
                    "vision": None,
                    "audio": False,
                    "reasons": {"audio": "fabricated silence"},
                }
            }
        ),
    )
    with patch.object(
        tier_resolve,
        "get_model_details",
        return_value={
            "param_count": 2,
            "capabilities": ["completion", "tools", "audio"],
        },
    ):
        resolved = tier_resolve.resolve_roles_from_list(models)
    # A failed acoustic probe removes the hearing seat; metadata alone is not
    # enough once behavioural evidence contradicts it.
    assert resolved.get("audio") is None
