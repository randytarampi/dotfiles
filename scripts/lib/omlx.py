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
    if not entry:
        return name
    canonical = entry.get("id")
    return canonical if isinstance(canonical, str) and canonical else name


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


def served_alias_index():
    """Return ``{canonical id: served alias}`` for every aliased served model."""
    mapping = {}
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
        models = []
        for entry in entries:
            if not isinstance(entry, dict) or not entry.get("id"):
                continue
            model_type = entry.get("model_type")
            status = status_by_id.get(entry["id"], {})
            effective_type = model_type or status.get("model_type")
            if not effective_type:
                effective_type = "llm" if status else "unknown"
            merged = {**entry, **status, "model_type": effective_type}
            models.append(
                {
                    "name": entry["id"],
                    "size_gb": round((merged.get("estimated_size") or 0) / 1e9, 2),
                    "provider": "omlx",
                    # Alias-first identity: the served id IS the alias when the
                    # model is aliased, while ``canonical_model`` keeps the
                    # upstream checkpoint reachable for dedupe and legacy
                    # references. ``discovery_source`` records where the record
                    # came from without colliding with unrelated "source" keys.
                    "model_alias": (
                        merged.get("model_alias")
                        if isinstance(merged.get("model_alias"), str)
                        and merged.get("model_alias")
                        else entry["id"]
                    ),
                    "canonical_model": merged.get("id") or entry["id"],
                    "model_path": merged.get("model_path"),
                    "discovery_source": "omlx",
                    "model_type": merged.get("model_type") or model_type,
                    # Sorted list (not set): model dicts cross process
                    # boundaries as JSON (configure-jetbrains-ai.py wrapper)
                    # and sets are not JSON-serializable.
                    "capabilities": sorted(map_omlx_capabilities(merged)),
                    "primary_category": effective_type,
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
