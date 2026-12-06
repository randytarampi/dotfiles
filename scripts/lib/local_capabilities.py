"""Owner-gated capability qualifications for local model engines.

The metadata-only strict admission path intentionally treats missing tool or
thinking evidence as unknown. This module stores an explicit, exact-match
qualification produced by an on-demand probe so a known capability gap can be
bridged without weakening the global rule.

Safety properties:

- a cache entry is valid only for the exact provider, model id and status
  fingerprint that was probed;
- entries expire;
- negative results are stored for diagnosis but never admitted;
- removing the cache returns every consumer to metadata-only admission.
"""

import datetime
import hashlib
import json
import os
from pathlib import Path

CACHE_VERSION = 1
PROBE_VERSION = 1
DEFAULT_TTL_DAYS = 7
CACHE_PATH = Path.home() / ".local/share/dotfiles/local-capabilities/cache.json"
FINGERPRINT_FIELDS = (
    "id",
    "engine_type",
    "model_type",
    "config_model_type",
    "estimated_size",
    "resident_estimated_size",
    "model_context_length",
    "max_context_window",
    "max_tokens",
    "thinking_default",
    "supports_tools",
    "tool_support",
)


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


def model_identity(status):
    """Return the exact model id from an engine status entry."""
    if not isinstance(status, dict):
        return None
    model_id = status.get("id") or status.get("name")
    return str(model_id) if model_id else None


def fingerprint(status):
    """Hash the fields that identify a model and its serving configuration."""
    if not isinstance(status, dict):
        return None
    payload = {key: status.get(key) for key in FINGERPRINT_FIELDS if key in status}
    if not payload:
        return None
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def entry_key(provider, model_id):
    return f"{provider}/{model_id}"


def load_cache(cache_path=None):
    """Load the qualification cache, degrading to an empty cache."""
    path = Path(cache_path) if cache_path is not None else CACHE_PATH
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"version": CACHE_VERSION, "models": {}}
    if not isinstance(data, dict) or not isinstance(data.get("models"), dict):
        return {"version": CACHE_VERSION, "models": {}}
    return data


def entry_is_fresh(entry, now=None):
    if not isinstance(entry, dict) or not entry.get("qualified"):
        return False
    expires_at = _parse_iso(entry.get("expires_at"))
    if expires_at is None:
        return False
    return expires_at > (now or _utcnow())


def qualified_capabilities(provider, status, now=None, cache_path=None):
    """Return cached capabilities for an exact, fresh, qualified model."""
    model_id = model_identity(status)
    if model_id is None:
        return set()
    expected = fingerprint(status)
    if expected is None:
        return set()
    entry = load_cache(cache_path)["models"].get(entry_key(provider, model_id))
    if not entry_is_fresh(entry, now=now):
        return set()
    if entry.get("provider") != provider or entry.get("model") != model_id:
        return set()
    if entry.get("fingerprint") != expected:
        return set()
    capabilities = entry.get("capabilities")
    if not isinstance(capabilities, list):
        return set()
    return {
        cap
        for cap in capabilities
        if isinstance(cap, str) and cap in {"completion", "thinking", "tools", "vision"}
    }


def record_result(
    provider,
    status,
    qualified,
    capabilities,
    *,
    reason="",
    ttl_days=DEFAULT_TTL_DAYS,
    cache_path=None,
    now=None,
):
    """Write one qualification entry atomically with owner-only permissions."""
    model_id = model_identity(status)
    if model_id is None:
        raise ValueError("status has no model id")
    checked = now or _utcnow()
    expires = checked + datetime.timedelta(days=max(1, int(ttl_days)))
    path = Path(cache_path) if cache_path is not None else CACHE_PATH
    data = load_cache(path)
    data["version"] = CACHE_VERSION
    models = data.setdefault("models", {})
    models[entry_key(provider, model_id)] = {
        "provider": provider,
        "model": model_id,
        "fingerprint": fingerprint(status),
        "qualified": bool(qualified),
        "capabilities": sorted(set(capabilities or [])) if qualified else [],
        "checked_at": _iso(checked),
        "expires_at": _iso(expires),
        "probe_version": PROBE_VERSION,
        "reason": str(reason or ""),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.parent.name == "local-capabilities":
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
    payload = json.dumps(data, indent=2, sort_keys=True) + "\n"
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(payload, encoding="utf-8")
    try:
        os.chmod(temporary, 0o600)
    except OSError:
        pass
    os.replace(temporary, path)
    return path
