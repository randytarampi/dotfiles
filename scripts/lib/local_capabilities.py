"""Owner-gated capability qualifications for local model engines.

The metadata-only strict admission path intentionally treats missing tool or
thinking evidence as unknown. This module stores an explicit, exact-match
qualification produced by an on-demand probe so a known capability gap can be
bridged without weakening the global rule.

Safety properties:

- a cache entry is valid only for the exact provider, endpoint origin, model id
    and observed status fingerprint that was probed;
- entries expire;
- negative results are stored for diagnosis but never admitted;
- explicit engine denial always wins over cached positive evidence;
- removing the cache returns every consumer to metadata-only admission.

Checkpoint revision and several effective serving settings are not exposed by
oMLX 0.8.5. They are deliberately not invented; a same-id/size model replacement
with identical exposed metadata requires manual requalification.
"""

import contextlib
import datetime
import hashlib
import json
import os
import stat
import tempfile
from pathlib import Path

try:  # pragma: no cover - platform branch.
    import fcntl as _fcntl
except ImportError:  # pragma: no cover - Windows.
    _fcntl = None
    try:
        import msvcrt as _msvcrt
    except ImportError:  # pragma: no cover - no portable lock backend.
        _msvcrt = None

CACHE_VERSION = 1
FINGERPRINT_VERSION = 4
PROBE_VERSION = 1
DEFAULT_TTL_DAYS = 7
CACHE_PATH = Path.home() / ".local/share/dotfiles/local-capabilities/cache.json"
MEDIA_CACHE_PATH = Path.home() / ".local/share/dotfiles/local-capabilities/media.json"
FINGERPRINT_FIELDS = (
    "id",
    "model_path",
    "source_path",
    "source_type",
    "model_format",
    "engine_type",
    "model_type",
    "config_model_type",
    "estimated_size",
    "model_context_length",
    "max_context_window",
    "max_tokens",
    "thinking_default",
    "enable_thinking",
    "preserve_thinking_default",
    "reasoning_efforts",
    "reasoning_levels",
    "supports_tools",
    "tool_support",
    "distributed",
    "cluster",
)
TOOL_CAPABILITIES = {"completion", "thinking", "tools"}


def _utcnow():
    return datetime.datetime.now(datetime.timezone.utc)


def _iso(value):
    return value.astimezone(datetime.timezone.utc).replace(microsecond=0).isoformat()


def _parse_iso(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return parsed


def _endpoint(value):
    return str(value).rstrip("/") if isinstance(value, str) and value.strip() else None


def model_identity(status):
    """Return the exact model id from an engine status entry."""
    if not isinstance(status, dict):
        return None
    model_id = status.get("id")
    return str(model_id) if model_id else None


def fingerprint(status, endpoint=None):
    """Hash the observed identity, endpoint and serving-configuration fields.

    This is an observed-status fingerprint, not a checkpoint digest. Fields that
    oMLX does not expose are absent and therefore explicitly unobservable.
    """
    if not isinstance(status, dict):
        return None
    origin = _endpoint(endpoint)
    if model_identity(status) is None or not status.get("model_type") or origin is None:
        return None
    payload = {
        "endpoint": origin,
        "fingerprint_version": FINGERPRINT_VERSION,
        **{key: status.get(key) for key in FINGERPRINT_FIELDS if key in status},
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def fingerprint_candidates(status, endpoint=None):
    """Return the fingerprints that describe one serving configuration.

    oMLX reports ``max_context_window`` as the effective cap while a model is
    loaded and as the native ``model_context_length`` when it is unloaded.
    Tool and thinking capability do not depend on that cap, so an entry
    recorded with either spelling (or without the field) is still an exact
    match for the same model and serving configuration.
    """
    candidates = []
    native = status.get("model_context_length") if isinstance(status, dict) else None
    max_window = status.get("max_context_window") if isinstance(status, dict) else None
    variants = [status]
    if isinstance(status, dict):
        if native is not None:
            with_native_cap = {**status, "max_context_window": native}
            variants.append(with_native_cap)
            variants.append(
                {
                    key: value
                    for key, value in with_native_cap.items()
                    if key != "model_context_length"
                }
            )
        elif max_window is not None:
            with_native_field = {**status, "model_context_length": max_window}
            variants.append(with_native_field)
            variants.append(
                {
                    key: value
                    for key, value in with_native_field.items()
                    if key != "max_context_window"
                }
            )
        if "max_context_window" in status:
            variants.append(
                {
                    key: value
                    for key, value in status.items()
                    if key != "max_context_window"
                }
            )
    for variant in variants:
        candidate = fingerprint(variant, endpoint)
        if candidate and candidate not in candidates:
            candidates.append(candidate)
    return candidates


def entry_key(provider, model_id):
    return f"{provider}/{model_id}"


def _parent_is_private(parent):
    try:
        info = parent.lstat()
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        return False
    if os.name != "nt":
        if info.st_uid != os.getuid():
            return False
        if stat.S_IMODE(info.st_mode) & 0o077:
            return False
    return True


def _cache_file_is_trusted(path):
    try:
        info = path.lstat()
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        return False
    if os.name != "nt":
        if info.st_uid != os.getuid():
            return False
        mode = stat.S_IMODE(info.st_mode)
        if mode & 0o077:
            return False
        if not mode & 0o400:
            return False
    return True


def _empty_cache():
    return {"version": CACHE_VERSION, "models": {}}


def _cache_path_is_trusted(path, strict):
    if not _cache_file_is_trusted(path) or not _parent_is_private(path.parent):
        if strict:
            raise ValueError(f"cache path is not owner-private: {path}")
        return False
    return True


def _parse_cache(raw, path, strict):
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as error:
        if strict:
            raise ValueError(f"cache is not valid JSON: {path}") from error
        return _empty_cache()
    if not isinstance(data, dict) or not isinstance(data.get("models"), dict):
        if strict:
            raise ValueError(f"cache has unexpected shape: {path}")
        return _empty_cache()
    return data


def load_cache(cache_path=None, *, strict=False):
    """Load the qualification cache, degrading reads to an empty cache.

    ``strict=True`` is for writers: an existing corrupt, symlinked, foreign or
    insecure cache is refused rather than silently overwritten. Reads also
    fail closed when the cache file or its parent is not owner-private.
    """
    path = Path(cache_path) if cache_path is not None else CACHE_PATH
    if not path.exists() and not path.is_symlink():
        return _empty_cache()
    if not _cache_path_is_trusted(path, strict):
        return _empty_cache()
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        if strict:
            raise
        return _empty_cache()
    return _parse_cache(raw, path, strict)


def entry_is_fresh(entry, now=None):
    if not isinstance(entry, dict) or not entry.get("qualified"):
        return False
    expires_at = _parse_iso(entry.get("expires_at"))
    if expires_at is None:
        return False
    return expires_at > (now or _utcnow())


def qualified_capabilities(provider, status, endpoint=None, now=None, cache_path=None):
    """Return cached capabilities for an exact, fresh, qualified model."""
    model_id = model_identity(status)
    origin = _endpoint(endpoint)
    expected = fingerprint_candidates(status, origin)
    if model_id is None or not expected:
        return set()
    entry = load_cache(cache_path)["models"].get(entry_key(provider, model_id))
    if not entry_is_fresh(entry, now=now):
        return set()
    if entry.get("provider") != provider or entry.get("model") != model_id:
        return set()
    if entry.get("endpoint") != origin:
        return set()
    if entry.get("fingerprint_version") != FINGERPRINT_VERSION:
        return set()
    if entry.get("fingerprint") not in expected:
        return set()
    capabilities = entry.get("capabilities")
    if not isinstance(capabilities, list):
        return set()
    result = {
        cap
        for cap in capabilities
        if isinstance(cap, str) and cap in {"completion", "thinking", "tools", "vision"}
    }
    if any(status.get(key) is False for key in ("supports_tools", "tool_support")):
        result.discard("tools")
    return result


def _private_parent(path):
    parent = path.parent
    if parent.is_symlink():
        raise ValueError(f"cache parent is a symlink: {parent}")
    if not parent.exists():
        parent.mkdir(parents=True, mode=0o700)
    info = parent.lstat()
    if stat.S_ISLNK(info.st_mode):
        raise ValueError(f"cache parent is a symlink: {parent}")
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError(f"cache parent is not a directory: {parent}")
    if os.name != "nt":
        if info.st_uid != os.getuid():
            raise ValueError(f"cache parent is not owned by the current user: {parent}")
        if stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError(f"cache parent is not private (expected 0700): {parent}")
    return parent


@contextlib.contextmanager
def _cache_lock(path):
    lock_path = path.with_name(path.name + ".lock")
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(lock_path, flags, 0o600)
    try:
        if _fcntl is not None:
            _fcntl.flock(descriptor, _fcntl.LOCK_EX)
        elif _msvcrt is not None:
            _msvcrt.locking(descriptor, _msvcrt.LK_LOCK, 1)
        yield
    finally:
        try:
            if _fcntl is not None:
                _fcntl.flock(descriptor, _fcntl.LOCK_UN)
            elif _msvcrt is not None:
                _msvcrt.locking(descriptor, _msvcrt.LK_UNLCK, 1)
        finally:
            os.close(descriptor)


def record_result(
    provider,
    status,
    qualified,
    capabilities,
    *,
    endpoint=None,
    reason="",
    ttl_days=DEFAULT_TTL_DAYS,
    worker_qualified=None,
    cache_path=None,
    now=None,
):
    """Write one qualification entry atomically with owner-only permissions."""
    model_id = model_identity(status)
    origin = _endpoint(endpoint)
    if model_id is None:
        raise ValueError("status has no model id")
    expected = fingerprint(status, origin)
    if expected is None:
        raise ValueError("status or endpoint is insufficient for a fingerprint")
    checked = now or _utcnow()
    expires = checked + datetime.timedelta(days=max(1, int(ttl_days)))
    path = Path(cache_path) if cache_path is not None else CACHE_PATH
    if path.is_symlink():
        raise ValueError(f"cache path is a symlink: {path}")
    parent = _private_parent(path)
    capabilities = sorted(set(capabilities or [])) if qualified else []
    if worker_qualified is None:
        worker_qualified = qualified and TOOL_CAPABILITIES.issubset(capabilities)
    with _cache_lock(path):
        data = load_cache(path, strict=True)
        data["version"] = CACHE_VERSION
        models = data.setdefault("models", {})
        models[entry_key(provider, model_id)] = {
            "provider": provider,
            "model": model_id,
            "endpoint": origin,
            "fingerprint": expected,
            "fingerprint_version": FINGERPRINT_VERSION,
            "qualified": bool(qualified),
            "worker_qualified": bool(worker_qualified),
            "capabilities": capabilities,
            "checked_at": _iso(checked),
            "expires_at": _iso(expires),
            "probe_version": PROBE_VERSION,
            "reason": str(reason or ""),
        }
        payload = json.dumps(data, indent=2, sort_keys=True) + "\n"
        descriptor, temporary = tempfile.mkstemp(
            dir=parent, prefix=".cache-", suffix=".json"
        )
        try:
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        except Exception:
            with contextlib.suppress(OSError):
                os.unlink(temporary)
            raise
    return path
