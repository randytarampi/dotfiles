"""Hermetic tests for the shared capability cache storage primitives."""

import json
import stat
import threading
import types

import pytest

import capability_store
import local_capabilities
import media_probe


def _payload(models):
    return json.dumps({"version": 1, "models": models}, indent=2, sort_keys=True) + "\n"


def test_atomic_write_is_owner_private(tmp_path):
    target = tmp_path / "private" / "cache.json"

    capability_store.private_parent(target)
    capability_store.atomic_write(target, _payload({"ollama/a": {"ok": True}}))

    assert json.loads(target.read_text())["models"] == {"ollama/a": {"ok": True}}
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert stat.S_IMODE(target.parent.stat().st_mode) == 0o700


def test_path_is_trusted_refuses_symlink_and_loose_modes(tmp_path):
    parent = tmp_path / "private"
    parent.mkdir(mode=0o700)
    target = parent / "cache.json"
    capability_store.atomic_write(target, _payload({}))
    assert capability_store.path_is_trusted(target, strict=True)

    link = parent / "link.json"
    link.symlink_to(target)
    with pytest.raises(ValueError):
        capability_store.path_is_trusted(link, strict=True)
    assert capability_store.path_is_trusted(link, strict=False) is False

    target.chmod(0o644)
    with pytest.raises(ValueError):
        capability_store.path_is_trusted(target, strict=True)


def test_private_parent_refuses_a_symlinked_parent(tmp_path):
    real = tmp_path / "real"
    real.mkdir(mode=0o700)
    link = tmp_path / "link"
    link.symlink_to(real)

    with pytest.raises(ValueError):
        capability_store.private_parent(link / "cache.json")


def test_atomic_write_refuses_a_symlinked_target(tmp_path):
    parent = tmp_path / "private"
    parent.mkdir(mode=0o700)
    referent = parent / "real.json"
    original = _payload({"keep": 1})
    referent.write_text(original)
    referent.chmod(0o600)
    link = parent / "cache.json"
    link.symlink_to(referent)

    with pytest.raises(ValueError):
        capability_store.atomic_write(link, _payload({"new": 2}))

    assert link.is_symlink()
    assert link.readlink() == referent
    assert referent.read_text() == original


def test_media_write_refuses_a_symlinked_cache(tmp_path):
    parent = tmp_path / "private"
    parent.mkdir(mode=0o700)
    referent = parent / "real.json"
    original = _payload({"keep": {}})
    referent.write_text(original)
    referent.chmod(0o600)
    link = parent / "media.json"
    link.symlink_to(referent)

    with pytest.raises(ValueError):
        media_probe.record_media_results(
            "ollama",
            "m",
            endpoint="http://127.0.0.1:11434/v1",
            identity={"identity_complete": True},
            vision=types.SimpleNamespace(passed=True, reason="ok", evidence="e"),
            cache_path=link,
        )

    assert link.is_symlink()
    assert link.readlink() == referent
    assert referent.read_text() == original


def test_written_cache_remains_readable_by_both_consumers(tmp_path):
    target = tmp_path / "media.json"
    capability_store.private_parent(target)
    capability_store.atomic_write(target, _payload({"ollama/keep": {"results": {}}}))

    media = media_probe._cache_read(target)
    assert set(media["models"]) == {"ollama/keep"}

    capability = local_capabilities.load_cache(target)
    assert set(capability["models"]) == {"ollama/keep"}


def test_unrelated_records_survive_a_read_modify_write(tmp_path):
    target = tmp_path / "cache.json"
    capability_store.private_parent(target)
    capability_store.atomic_write(target, _payload({"keep": {"a": 1}}))

    with capability_store.cache_lock(target):
        data = json.loads(target.read_text())
        data["models"]["new"] = {"b": 2}
        capability_store.atomic_write(
            target, json.dumps(data, indent=2, sort_keys=True) + "\n", prefix=".cache-"
        )

    models = json.loads(target.read_text())["models"]
    assert models == {"keep": {"a": 1}, "new": {"b": 2}}


def test_concurrent_read_modify_write_is_serialised(tmp_path):
    target = tmp_path / "cache.json"
    capability_store.private_parent(target)
    capability_store.atomic_write(target, _payload({"count": 0}))
    failures = []
    first_in = threading.Event()
    second_in = threading.Event()

    def increment(second):
        try:
            if second:
                # Start only after the first writer holds the lock, so the two
                # attempts genuinely contend even under an unpredictable
                # scheduler.
                if not first_in.wait(1):
                    raise AssertionError("first writer never entered the lock")
            with capability_store.cache_lock(target):
                data = json.loads(target.read_text())
                value = data["models"]["count"]
                if not second:
                    first_in.set()
                    if second_in.wait(0.5):
                        raise AssertionError("second writer entered the held lock")
                else:
                    second_in.set()
                data["models"]["count"] = value + 1
                capability_store.atomic_write(
                    target,
                    json.dumps(data, indent=2, sort_keys=True) + "\n",
                )
        except Exception as error:  # pragma: no cover - diagnostic path
            failures.append(error)

    second = threading.Thread(target=increment, args=(True,))
    first = threading.Thread(target=increment, args=(False,))
    second.start()
    first.start()
    first.join(timeout=3)
    second.join(timeout=3)

    assert not first.is_alive()
    assert not second.is_alive()
    assert failures == []
    assert json.loads(target.read_text())["models"]["count"] == 2


def test_failed_write_leaves_original_byte_identical(tmp_path, monkeypatch):
    target = tmp_path / "cache.json"
    capability_store.private_parent(target)
    original = _payload({"keep": {"a": 1}})
    target.write_text(original)
    target.chmod(0o600)

    def fail_replace(source, destination):
        raise OSError("disk full")

    monkeypatch.setattr(capability_store.os, "replace", fail_replace)
    with pytest.raises(OSError):
        capability_store.atomic_write(target, _payload({"new": {"b": 2}}))

    assert target.read_bytes() == original.encode()
    leftovers = [path.name for path in target.parent.iterdir() if path != target]
    assert leftovers == []


def test_private_parent_refuses_a_symlinked_ancestor(tmp_path):
    real = tmp_path / "real"
    real.mkdir(mode=0o700)
    link = tmp_path / "link"
    link.symlink_to(real)

    with pytest.raises(ValueError):
        capability_store.private_parent(link / "nested" / "cache.json")

    assert not (real / "nested").exists()


def test_read_trust_refuses_a_symlinked_ancestor(tmp_path):
    real = tmp_path / "real"
    real.mkdir(mode=0o700)
    cache = real / "cache.json"
    cache.write_text("{}")
    cache.chmod(0o600)
    link = tmp_path / "link"
    link.symlink_to(real)

    assert capability_store.path_is_trusted(link / "cache.json", strict=False) is False
    with pytest.raises(ValueError):
        capability_store.path_is_trusted(link / "cache.json", strict=True)
