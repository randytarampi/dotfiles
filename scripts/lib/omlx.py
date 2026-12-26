"""HTTP discovery and metadata helpers for the local oMLX server.

``get_omlx_base_url()`` returns the server origin without ``/v1``;
``check_omlx_daemon()`` returns ``(reachable, info)``. Both are defined in
``constants.py`` and used here to keep endpoint handling consistent.
"""

import json
import os
from pathlib import Path
import urllib.error
import urllib.parse
import urllib.request

import logger
from constants import get_omlx_base_url
import paseo_http

_STATUS_CACHE = {}
_MODEL_ALIAS_CACHE = {"stamp": None, "mapping": {}, "aliases": {}}


def _choose_primary_alias(aliases):
    """Prefer the curated modality alias; otherwise the owner's first alias.

    oMLX stores ``additional_aliases`` in admin order, which is not always the
    curated contract (for example ``jina-reranker-v3`` precedes the preferred
    ``jina-reranker``). Modality preferences win when they name one of the
    configured aliases; chat models keep the first owner-defined alias.
    """
    from ai_models import LOCAL_ALIAS_PREFERENCES, LOCAL_MODALITY_PREFERENCES

    for preference in LOCAL_MODALITY_PREFERENCES.values():
        for candidate in preference:
            if candidate in aliases:
                return candidate
    for candidate in LOCAL_ALIAS_PREFERENCES:
        if candidate in aliases:
            return candidate
    return aliases[0]


def _parse_model_alias_records(models):
    """Parse canonical -> primary alias and canonical -> all aliases."""
    mapping = {}
    aliases_by_canonical = {}
    if not isinstance(models, dict):
        return mapping, aliases_by_canonical
    for canonical, settings in models.items():
        if not isinstance(canonical, str) or not isinstance(settings, dict):
            continue
        aliases = settings.get("additional_aliases")
        if not isinstance(aliases, list):
            continue
        valid = tuple(
            item
            for item in aliases
            if isinstance(item, str) and item and item != canonical
        )
        if valid:
            mapping[canonical] = _choose_primary_alias(valid)
            aliases_by_canonical[canonical] = valid
    return mapping, aliases_by_canonical


def _model_settings_alias_index():
    """Read oMLX's per-model ``additional_aliases`` as canonical->alias.

    ``/v1/models/status`` reports canonical ids and may omit the alias field;
    the admin-configured aliases live in ``model_settings.json``. This keeps
    canonical overrides (and Pi/Junie) on the served alias instead of leaking
    a canonical spelling the gateway does not advertise.
    """
    import json
    from pathlib import Path

    path = Path(
        os.environ.get("OMLX_MODEL_SETTINGS_PATH", "~/.omlx/model_settings.json")
    ).expanduser()
    try:
        stat = path.stat()
        stamp = (str(path), stat.st_mtime_ns, stat.st_size)
        if _MODEL_ALIAS_CACHE["stamp"] == stamp:
            return _MODEL_ALIAS_CACHE["mapping"]
        data = json.loads(path.read_text(encoding="utf-8"))
        models = data.get("models") if isinstance(data, dict) else None
        mapping, aliases_by_canonical = _parse_model_alias_records(models)
        _MODEL_ALIAS_CACHE["stamp"] = stamp
        _MODEL_ALIAS_CACHE["mapping"] = mapping
        _MODEL_ALIAS_CACHE["aliases"] = aliases_by_canonical
        return mapping
    except (OSError, TypeError, ValueError):
        _MODEL_ALIAS_CACHE["stamp"] = None
        _MODEL_ALIAS_CACHE["mapping"] = {}
        _MODEL_ALIAS_CACHE["aliases"] = {}
        return {}


def _model_settings_alias_entries():
    """Return canonical->all configured aliases (first alias remains primary)."""
    _model_settings_alias_index()
    return _MODEL_ALIAS_CACHE.get("aliases") or {}


_MAX_RESPONSE_BYTES = 5 * 1024 * 1024
_MOE_EXPERT_COUNT_KEYS = ("num_experts", "n_routed_experts", "num_local_experts")


def _get_json(path, params=None):
    url = f"{get_omlx_base_url().rstrip('/')}/{path.lstrip('/')}"
    if params:
        url = f"{url}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(url, method="GET")
    api_key = os.environ.get("OMLX_API_KEY", "").strip()
    if api_key:
        request.add_header("Authorization", f"Bearer {api_key}")
    with paseo_http.open_credentialed(request, timeout=3) as response:
        payload = response.read(_MAX_RESPONSE_BYTES + 1)
        if len(payload) > _MAX_RESPONSE_BYTES:
            raise ValueError("oMLX response exceeds 5 MB limit")
        return json.loads(payload.decode("utf-8"))


def _config_reports_moe(config):
    """Return True when an oMLX model config declares routed experts.

    Current oMLX versions do not expose ``is_moe`` in the status response for
    every model. The model's own ``config.json`` is the authoritative local
    metadata source; different model families spell the expert count
    differently (``num_experts``, ``n_routed_experts`` or
    ``num_local_experts``), and conditional-generation configs nest the text
    configuration under ``text_config``.
    """
    if not isinstance(config, dict):
        return False
    for key in _MOE_EXPERT_COUNT_KEYS:
        value = config.get(key)
        if isinstance(value, int) and value > 1:
            return True
    text_config = config.get("text_config")
    return isinstance(text_config, dict) and _config_reports_moe(text_config)


def _infer_is_moe(entry):
    """Infer MoE status from the model config when the status omits it.

    Explicit engine metadata (``is_moe`` or ``is_moe_model``) always wins.
    Only a positive config declaration is returned; an absent or unreadable
    config remains unknown so the caller's name-marker fallback still applies.
    """
    if isinstance(entry.get("is_moe"), bool):
        return entry["is_moe"]
    if entry.get("is_moe_model") is not None:
        return bool(entry["is_moe_model"])
    model_path = entry.get("model_path")
    if not isinstance(model_path, str) or not model_path:
        return None
    config_path = Path(model_path) / "config.json"
    try:
        if not config_path.is_file():
            return None
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return True if _config_reports_moe(config) else None


def _status_index():
    """Fetch and index the all-model status response once per endpoint."""
    base_url = get_omlx_base_url().rstrip("/")
    if base_url in _STATUS_CACHE:
        return _STATUS_CACHE[base_url]
    try:
        payload = _get_json("/v1/models/status")
        entries = payload.get("data") or payload.get("models", [])
        index = {}
        for entry in entries if isinstance(entries, list) else []:
            if not isinstance(entry, dict):
                continue
            inferred_moe = _infer_is_moe(entry)
            if inferred_moe is True:
                entry = {**entry, "is_moe": True}
            for key in (entry.get("id"), entry.get("model_alias")):
                if key:
                    index[key] = entry
        # Configured aliases are not always returned by /v1/models/status.
        # Index every additional alias against its canonical status entry so
        # an owner override naming a secondary alias still resolves.
        for canonical, aliases in _model_settings_alias_entries().items():
            entry = index.get(canonical)
            if not entry:
                continue
            for alias in aliases:
                index.setdefault(alias, entry)
        _STATUS_CACHE[base_url] = index
        return index
    except Exception as err:
        logger.info(f"oMLX model status unavailable: {err}")
        return {}


def get_omlx_model_status(name):
    """Return richer status metadata for one model, or an empty dict.

    The all-model status response is cached so callers do not issue one HTTP
    request per model during a discovery pass.
    """
    return _status_index().get(name, {})


def _split_provider(model_ref):
    """Split ``provider/name`` while leaving bare names alone."""
    if "/" in model_ref:
        provider, name = model_ref.split("/", 1)
        return provider, name
    return "", model_ref


def served_alias_for(name):
    """Return the served alias for a model id or alias, or the input unchanged.

    oMLX serves aliases only (``/v1/models`` lists ``qwen4``, ``flint``,
    ``cohere-transcribe`` …), while ``/v1/models/status`` also reports the
    canonical ``id``. This maps a canonical checkpoint id to the alias a
    client must actually request. Unknown names are returned unchanged so the
    caller keeps its existing fail-open behaviour.
    """
    if not isinstance(name, str) or not name:
        return name
    configured_alias = _model_settings_alias_index().get(name)
    if configured_alias:
        return configured_alias
    entry = _status_index().get(name)
    if not entry:
        return name
    alias = entry.get("model_alias")
    if isinstance(alias, str) and alias:
        return alias
    return name


def canonical_model_id(name):
    """Return the canonical checkpoint id behind a served alias (or the input)."""
    if not isinstance(name, str) or not name:
        return name
    entry = _status_index().get(name)
    if entry:
        canonical = entry.get("id")
        if isinstance(canonical, str) and canonical:
            return canonical
    for canonical, aliases in _model_settings_alias_entries().items():
        if name == canonical or name in aliases:
            return canonical
    return name


def advertised_alias_for(name):
    """Return the served alias advertised by /v1/models for a checkpoint.

    ``model_settings.json`` can list aliases the running server has not
    published. Generated configs and explicit canonical probes must use an
    advertised spelling instead.
    """
    canonical = canonical_model_id(name)
    for model in list_omlx_models():
        if model.get("canonical_model") == canonical:
            alias = model.get("name")
            if isinstance(alias, str) and alias:
                return alias
    return None


def resolve_served_alias(model_ref):
    """Map a canonical or aliased model reference to the served alias.

    The provider prefix (``omlx/``) is preserved so callers can compare the
    result against gateway and preset references without re-qualifying it.
    """
    if not isinstance(model_ref, str) or not model_ref:
        return model_ref
    provider, name = _split_provider(model_ref)
    alias = served_alias_for(name)
    return f"{provider}/{alias}" if provider else alias


def is_served_omlx_model(name):
    """True when the model id or alias currently appears in the status index."""
    if not isinstance(name, str) or not name:
        return False
    return _split_provider(name)[1] in _status_index()


def is_served_alias_of(name, canonical):
    """True when ``name`` is ``canonical`` or one of its configured aliases."""
    if not isinstance(name, str) or not name or not isinstance(canonical, str):
        return False
    if name == canonical:
        return True
    return name in _model_settings_alias_entries().get(canonical, ())


def served_alias_index():
    """Return ``{canonical id: served alias}`` for every aliased served model."""
    mapping = dict(_model_settings_alias_index())
    for entry in _status_index().values():
        if not isinstance(entry, dict):
            continue
        canonical = entry.get("id")
        alias = entry.get("model_alias")
        if (
            isinstance(canonical, str)
            and isinstance(alias, str)
            and canonical
            and alias
        ):
            mapping[canonical] = alias
    return mapping


def map_omlx_capabilities(model_entry):
    """Map oMLX metadata to the repository's capability vocabulary.

    oMLX does not expose Ollama's capabilities array. Tool support is therefore
    optimistic for llm/vlm entries because those model types are served through
    the tool-capable OpenAI/Anthropic endpoints; explicit tool/template fields
    still take precedence when present. Upstream status does not currently
    expose reliable override fields, so this carries a documented false-positive risk.
    Unknown model types receive no capabilities and are excluded downstream
    rather than being assumed to be language models.

    Speech-service types carry ``stt`` or ``tts`` (never ``audio``, which means
    audio input in a chat completion). See ``local_engines`` for the vocabulary
    and the oMLX source evidence behind the ``audio_sts`` mapping.
    """
    from local_engines import speech_capabilities_for_model_type

    model_type = model_entry.get("model_type", "")
    capabilities = set()
    if model_type in {"llm", "vlm"}:
        capabilities.add("completion")
        capabilities.add("tools")
    if model_entry.get("enable_thinking") or model_entry.get("thinking_default"):
        capabilities.add("thinking")
    if model_type == "vlm":
        capabilities.add("vision")
    if model_entry.get("realtime_voice") is True:
        # Audio-input candidate hint. The acoustic probe must pass before the
        # hearing seat is considered qualified; a failed probe demotes it in
        # tier resolution. ``realtime_voice`` alone is not proof.
        capabilities.add("audio")
    capabilities |= speech_capabilities_for_model_type(model_type)
    if (
        model_entry.get("supports_tools") is False
        or model_entry.get("tool_support") is False
    ):
        capabilities.discard("tools")
    elif (
        model_entry.get("supports_tools") is True
        or model_entry.get("tool_support") is True
    ):
        capabilities.add("tools")
    return capabilities


def prefer_pinned_omlx_audio(models):
    """Order qualified-candidate tie breakers: pinned, favourite, then discovery.

    Only ranks: qualification and the consumer's explicit/prior selection still
    win in selected_service.select. Missing flags preserve discovery ordering.
    Only call for speech models, not embedding or inference tier assignments.
    """
    return sorted(
        models,
        key=lambda item: (
            item.get("pinned") is not True,
            item.get("is_favorite") is not True,
        ),
    )


def list_omlx_models(strict=False):
    """List oMLX models in the local discovery shape.

    Embedding, reranker, and unknown-type models carry a separate
    ``primary_category`` marker; tier resolution excludes them from the LLM/VLM
    role pool.
    """
    try:
        payload = _get_json("/v1/models")
        entries = payload.get("data", []) if isinstance(payload, dict) else []
        # Fetch status once per discovery pass (outside the loop): failures are
        # intentionally not cached, so calling inside the loop would retry the
        # endpoint once per model.
        status_by_id = _status_index()
        configured_aliases = _model_settings_alias_index()
        configured_canonicals = {
            alias: canonical
            for canonical, aliases in _model_settings_alias_entries().items()
            for alias in aliases
        }
        records = []
        advertised = {}
        for entry in entries:
            if not isinstance(entry, dict) or not entry.get("id"):
                continue
            # Anthropic family aliases (``claude-opus``/``sonnet``/``haiku``)
            # are protocol compatibility names for an underlying local model,
            # not independent checkpoints. Keep them out of role discovery so
            # they neither duplicate a model nor fail capability probes when
            # /v1/models/status has no entry for the alias.
            if entry.get("anthropic_family_tier"):
                continue
            model_type = entry.get("model_type")
            status = status_by_id.get(entry["id"], {})
            effective_type = model_type or status.get("model_type")
            if not effective_type:
                effective_type = "llm" if status else "unknown"
            merged = {**entry, **status, "model_type": effective_type}
            canonical = (
                configured_canonicals.get(entry["id"])
                or status.get("id")
                or merged.get("id")
                or entry["id"]
            )
            records.append((entry, merged, canonical))
            advertised.setdefault(canonical, []).append(entry["id"])

        models = []
        seen_canonicals = set()
        for entry, merged, canonical in records:
            if canonical in seen_canonicals:
                continue
            seen_canonicals.add(canonical)
            # Prefer the owner alias only when /v1/models actually advertises
            # it for this checkpoint. Settings may list an alias that the
            # running server has not loaded or published; emitting it would
            # put a dead primary into generated configurations.
            aliases = advertised.get(canonical) or [entry["id"]]
            preferred = configured_aliases.get(canonical)
            name = preferred if preferred in aliases else aliases[0]
            models.append(
                {
                    "name": name,
                    "size_gb": round((merged.get("estimated_size") or 0) / 1e9, 2),
                    "provider": "omlx",
                    # Alias-first identity: the served id IS the alias when the
                    # model is aliased, while ``canonical_model`` keeps the
                    # upstream checkpoint reachable for dedupe and legacy
                    # references. ``discovery_source`` records where the record
                    # came from without colliding with unrelated "source" keys.
                    "model_alias": name,
                    "canonical_model": canonical,
                    "model_path": merged.get("model_path"),
                    "discovery_source": "omlx",
                    "model_type": merged.get("model_type"),
                    # Sorted list (not set): model dicts cross process
                    # boundaries as JSON (configure-jetbrains-ai.py wrapper)
                    # and sets are not JSON-serializable.
                    "capabilities": sorted(map_omlx_capabilities(merged)),
                    "primary_category": merged.get("model_type"),
                    "pinned": merged.get("pinned") is True,
                    "is_favorite": merged.get("is_favorite") is True,
                    "loaded": merged.get("loaded") is True,
                    "is_moe": merged.get("is_moe", merged.get("is_moe_model")),
                    "object": merged.get("object"),
                    "created": merged.get("created"),
                    "owned_by": merged.get("owned_by"),
                    "max_model_len": merged.get("max_model_len"),
                }
            )
        return models
    except Exception as err:
        logger.info(f"oMLX model discovery unavailable: {err}")
        if strict:
            raise
        return []


def list_omlx_discovery():
    """List models without erasing the distinction between empty and failed."""
    from local_engines import DiscoveryResult

    try:
        models = list_omlx_models(strict=True)
    except Exception as err:
        return DiscoveryResult("unknown_error", (), f"{type(err).__name__}: {err}")
    return DiscoveryResult("ok_models" if models else "ok_empty", tuple(models))
