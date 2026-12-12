"""Owner-gated local capability cache: exact match, expiry and safety."""

import datetime
import json
import os

import pytest

import local_capabilities

ENDPOINT = "http://omlx"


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
    first = local_capabilities.fingerprint(status, ENDPOINT)
    assert first == local_capabilities.fingerprint(dict(status), ENDPOINT)
    changed = dict(status, estimated_size=status["estimated_size"] + 1)
    assert local_capabilities.fingerprint(changed, ENDPOINT) != first
    assert local_capabilities.fingerprint({}, ENDPOINT) is None
    assert local_capabilities.fingerprint(status, None) is None


def test_record_and_read_exact_qualified_capabilities(tmp_path, status):
    cache = tmp_path / "capabilities.json"
    local_capabilities.record_result(
        "omlx",
        status,
        True,
        ["completion", "tools", "thinking"],
        endpoint=ENDPOINT,
        cache_path=cache,
    )
    assert cache.exists()
    assert oct(cache.stat().st_mode & 0o777) == "0o600"
    assert local_capabilities.qualified_capabilities(
        "omlx", status, endpoint=ENDPOINT, cache_path=cache
    ) == {"completion", "tools", "thinking"}


def test_effective_context_cap_does_not_invalidate_capabilities(tmp_path, status):
    cache = tmp_path / "capabilities.json"
    local_capabilities.record_result(
        "omlx",
        status,
        True,
        ["completion", "tools", "thinking"],
        endpoint=ENDPOINT,
        cache_path=cache,
    )
    unloaded = dict(status, max_context_window=1010000)
    assert local_capabilities.qualified_capabilities(
        "omlx", unloaded, endpoint=ENDPOINT, cache_path=cache
    ) == {"completion", "tools", "thinking"}
    without_cap = {
        key: value for key, value in status.items() if key != "max_context_window"
    }
    assert local_capabilities.qualified_capabilities(
        "omlx", without_cap, endpoint=ENDPOINT, cache_path=cache
    ) == {"completion", "tools", "thinking"}
    changed_native = dict(
        status, model_context_length=524288, max_context_window=524288
    )
    assert not local_capabilities.qualified_capabilities(
        "omlx", changed_native, endpoint=ENDPOINT, cache_path=cache
    )


def test_missing_context_field_transitions_match(tmp_path, status):
    cache = tmp_path / "capabilities.json"
    max_only = {
        key: value for key, value in status.items() if key != "model_context_length"
    }
    local_capabilities.record_result(
        "omlx",
        max_only,
        True,
        ["completion", "tools", "thinking"],
        endpoint=ENDPOINT,
        cache_path=cache,
    )
    native_only = {
        key: value for key, value in status.items() if key != "max_context_window"
    }
    assert local_capabilities.qualified_capabilities(
        "omlx", native_only, endpoint=ENDPOINT, cache_path=cache
    ) == {"completion", "tools", "thinking"}

    reverse_cache = tmp_path / "reverse.json"
    local_capabilities.record_result(
        "omlx",
        native_only,
        True,
        ["completion", "tools", "thinking"],
        endpoint=ENDPOINT,
        cache_path=reverse_cache,
    )
    assert local_capabilities.qualified_capabilities(
        "omlx", max_only, endpoint=ENDPOINT, cache_path=reverse_cache
    ) == {"completion", "tools", "thinking"}


def test_wrong_provider_model_or_fingerprint_is_ignored(tmp_path, status):
    cache = tmp_path / "capabilities.json"
    local_capabilities.record_result(
        "omlx",
        status,
        True,
        ["completion", "tools"],
        endpoint=ENDPOINT,
        cache_path=cache,
    )
    assert not local_capabilities.qualified_capabilities(
        "ollama", status, endpoint=ENDPOINT, cache_path=cache
    )
    changed = dict(status, estimated_size=1)
    assert not local_capabilities.qualified_capabilities(
        "omlx", changed, endpoint=ENDPOINT, cache_path=cache
    )
    other = dict(status, id="other-model")
    assert not local_capabilities.qualified_capabilities(
        "omlx", other, endpoint=ENDPOINT, cache_path=cache
    )
    assert not local_capabilities.qualified_capabilities(
        "omlx", status, endpoint="http://elsewhere", cache_path=cache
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
        endpoint=ENDPOINT,
        cache_path=cache,
        now=now,
    )
    assert local_capabilities.qualified_capabilities(
        "omlx", status, now=now, endpoint=ENDPOINT, cache_path=cache
    )
    assert not local_capabilities.qualified_capabilities(
        "omlx",
        status,
        now=now + datetime.timedelta(days=2),
        endpoint=ENDPOINT,
        cache_path=cache,
    )
    negative = dict(status, id="negative-model")
    local_capabilities.record_result(
        "omlx",
        negative,
        False,
        [],
        reason="no tool call",
        endpoint=ENDPOINT,
        cache_path=cache,
    )
    assert not local_capabilities.qualified_capabilities(
        "omlx", negative, endpoint=ENDPOINT, cache_path=cache
    )


def test_explicit_denial_removes_cached_tools(tmp_path, status):
    cache = tmp_path / "capabilities.json"
    denied = dict(status, supports_tools=False)
    local_capabilities.record_result(
        "omlx",
        denied,
        True,
        ["completion", "tools", "thinking"],
        endpoint=ENDPOINT,
        cache_path=cache,
    )
    assert local_capabilities.qualified_capabilities(
        "omlx", denied, endpoint=ENDPOINT, cache_path=cache
    ) == {"completion", "thinking"}


def test_corrupt_cache_degrades_to_empty(tmp_path, status):
    cache = tmp_path / "capabilities.json"
    cache.write_text("{not json", encoding="utf-8")
    assert local_capabilities.load_cache(cache)["models"] == {}
    assert not local_capabilities.qualified_capabilities(
        "omlx", status, endpoint=ENDPOINT, cache_path=cache
    )
    with pytest.raises(ValueError):
        local_capabilities.record_result(
            "omlx",
            status,
            True,
            ["completion"],
            endpoint=ENDPOINT,
            cache_path=cache,
        )
    assert cache.read_text(encoding="utf-8") == "{not json"


def test_symlink_destination_is_refused(tmp_path, status):
    victim = tmp_path / "victim.json"
    victim.write_text("sentinel", encoding="utf-8")
    cache = tmp_path / "capabilities.json"
    cache.symlink_to(victim)
    with pytest.raises(ValueError):
        local_capabilities.record_result(
            "omlx",
            status,
            True,
            ["completion"],
            endpoint=ENDPOINT,
            cache_path=cache,
        )
    assert victim.read_text(encoding="utf-8") == "sentinel"


def test_record_preserves_other_entries(tmp_path, status):
    cache = tmp_path / "capabilities.json"
    local_capabilities.record_result(
        "omlx",
        status,
        True,
        ["completion", "tools"],
        endpoint=ENDPOINT,
        cache_path=cache,
    )
    other = dict(status, id="other-model")
    local_capabilities.record_result(
        "omlx",
        other,
        True,
        ["completion"],
        endpoint=ENDPOINT,
        cache_path=cache,
    )
    data = json.loads(cache.read_text(encoding="utf-8"))
    assert set(data["models"]) == {
        "omlx/Qwen4-35B-A3B-oQ4e-mtp",
        "omlx/other-model",
    }


def test_first_run_creates_private_directory_under_umask_022(tmp_path, status):
    old_umask = os.umask(0o022)
    try:
        cache = tmp_path / "fresh" / "local-capabilities" / "cache.json"
        local_capabilities.record_result(
            "omlx",
            status,
            True,
            ["completion"],
            endpoint=ENDPOINT,
            cache_path=cache,
        )
    finally:
        os.umask(old_umask)
    assert oct(cache.parent.stat().st_mode & 0o777) == "0o700"


def test_existing_insecure_parent_is_refused_without_chmod(tmp_path, status):
    insecure = tmp_path / "insecure"
    old_umask = os.umask(0o022)
    try:
        insecure.mkdir(mode=0o755)
    finally:
        os.umask(old_umask)
    before = insecure.stat().st_mode & 0o777
    with pytest.raises(ValueError):
        local_capabilities.record_result(
            "omlx",
            status,
            True,
            ["completion"],
            endpoint=ENDPOINT,
            cache_path=insecure / "cache.json",
        )
    assert insecure.stat().st_mode & 0o777 == before


def test_changed_enable_thinking_invalidates(tmp_path, status):
    cache = tmp_path / "capabilities.json"
    qualified = dict(status, enable_thinking=True)
    local_capabilities.record_result(
        "omlx",
        qualified,
        True,
        ["completion", "tools", "thinking"],
        endpoint=ENDPOINT,
        cache_path=cache,
    )
    changed = dict(qualified, enable_thinking=False)
    assert not local_capabilities.qualified_capabilities(
        "omlx", changed, endpoint=ENDPOINT, cache_path=cache
    )


def test_read_rejects_world_readable_cache_file(tmp_path, status):
    cache = tmp_path / "capabilities.json"
    local_capabilities.record_result(
        "omlx", status, True, ["completion"], endpoint=ENDPOINT, cache_path=cache
    )
    cache.chmod(0o644)
    assert local_capabilities.load_cache(cache)["models"] == {}
    assert not local_capabilities.qualified_capabilities(
        "omlx", status, endpoint=ENDPOINT, cache_path=cache
    )


def test_read_rejects_insecure_parent(tmp_path, status):
    parent = tmp_path / "local-capabilities"
    parent.mkdir(mode=0o700)
    cache = parent / "cache.json"
    local_capabilities.record_result(
        "omlx", status, True, ["completion"], endpoint=ENDPOINT, cache_path=cache
    )
    parent.chmod(0o755)
    assert local_capabilities.load_cache(cache)["models"] == {}
    assert not local_capabilities.qualified_capabilities(
        "omlx", status, endpoint=ENDPOINT, cache_path=cache
    )


def test_read_rejects_symlinked_or_non_regular_cache(tmp_path, status):
    cache = tmp_path / "capabilities.json"
    local_capabilities.record_result(
        "omlx", status, True, ["completion"], endpoint=ENDPOINT, cache_path=cache
    )
    link = tmp_path / "link.json"
    link.symlink_to(cache)
    assert local_capabilities.load_cache(link)["models"] == {}
    directory = tmp_path / "directory.json"
    directory.mkdir()
    assert local_capabilities.load_cache(directory)["models"] == {}
