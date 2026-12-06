"""Owner-gated local capability cache: exact match, expiry and safety."""

import datetime
import json
import os

import pytest

import local_capabilities


@pytest.fixture
def status():
    return {
        "id": "Qwen4-35B-A3B-oQ4e-mtp",
        "engine_type": "vlm",
        "model_type": "vlm",
        "config_model_type": "qwen4_moe",
        "estimated_size": 36976251365,
        "resident_estimated_size": 36976251365,
        "model_context_length": 1048576,
        "max_context_window": 1048576,
        "max_tokens": 262144,
        "thinking_default": None,
        "supports_tools": None,
        "tool_support": None,
    }


def test_fingerprint_is_stable_and_changes_with_serving_metadata(status):
    first = local_capabilities.fingerprint(status)
    assert first == local_capabilities.fingerprint(dict(status))
    changed = dict(status, estimated_size=status["estimated_size"] + 1)
    assert local_capabilities.fingerprint(changed) != first
    assert local_capabilities.fingerprint({}) is None


def test_record_and_read_exact_qualified_capabilities(tmp_path, status):
    cache = tmp_path / "capabilities.json"
    local_capabilities.record_result(
        "omlx",
        status,
        True,
        ["completion", "tools", "thinking"],
        cache_path=cache,
    )
    assert cache.exists()
    assert oct(cache.stat().st_mode & 0o777) == "0o600"
    assert local_capabilities.qualified_capabilities(
        "omlx", status, cache_path=cache
    ) == {"completion", "tools", "thinking"}


def test_wrong_provider_model_or_fingerprint_is_ignored(tmp_path, status):
    cache = tmp_path / "capabilities.json"
    local_capabilities.record_result(
        "omlx", status, True, ["completion", "tools"], cache_path=cache
    )
    assert not local_capabilities.qualified_capabilities(
        "ollama", status, cache_path=cache
    )
    changed = dict(status, estimated_size=1)
    assert not local_capabilities.qualified_capabilities(
        "omlx", changed, cache_path=cache
    )
    other = dict(status, id="other-model")
    assert not local_capabilities.qualified_capabilities(
        "omlx", other, cache_path=cache
    )


def test_expired_and_negative_entries_are_ignored(tmp_path, status):
    cache = tmp_path / "capabilities.json"
    now = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)
    local_capabilities.record_result(
        "omlx",
        status,
        True,
        ["completion", "tools"],
        ttl_days=1,
        cache_path=cache,
        now=now,
    )
    assert local_capabilities.qualified_capabilities(
        "omlx", status, now=now, cache_path=cache
    )
    assert not local_capabilities.qualified_capabilities(
        "omlx",
        status,
        now=now + datetime.timedelta(days=2),
        cache_path=cache,
    )
    negative = dict(status, id="negative-model")
    local_capabilities.record_result(
        "omlx", negative, False, [], reason="no tool call", cache_path=cache
    )
    assert not local_capabilities.qualified_capabilities(
        "omlx", negative, cache_path=cache
    )


def test_corrupt_cache_degrades_to_empty(tmp_path, status):
    cache = tmp_path / "capabilities.json"
    cache.write_text("{not json", encoding="utf-8")
    assert local_capabilities.load_cache(cache)["models"] == {}
    assert not local_capabilities.qualified_capabilities(
        "omlx", status, cache_path=cache
    )


def test_record_preserves_other_entries(tmp_path, status):
    cache = tmp_path / "capabilities.json"
    local_capabilities.record_result(
        "omlx", status, True, ["completion", "tools"], cache_path=cache
    )
    other = dict(status, id="other-model")
    local_capabilities.record_result(
        "omlx", other, True, ["completion"], cache_path=cache
    )
    data = json.loads(cache.read_text(encoding="utf-8"))
    assert set(data["models"]) == {
        "omlx/Qwen4-35B-A3B-oQ4e-mtp",
        "omlx/other-model",
    }
