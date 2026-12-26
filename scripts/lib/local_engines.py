"""Contracts for engines contributing to the unified local model pool."""

import os
import re
import urllib.parse
from dataclasses import dataclass

import local_capabilities
import logger
from constants import (
    OPENCODE_V2_COMPATIBLE_PROVIDER_PACKAGE,
    OMLX_DEFAULT_PORT,
    check_omlx_daemon,
    get_omlx_base_url,
    get_ollama_local_base_url,
)

LOCAL_ENGINES = {
    "ollama": {
        "gate_env": None,
        "api": "ollama-openai",
        "base_url": get_ollama_local_base_url,
        # Local Ollama is unauthenticated by design; OLLAMA_API_KEY belongs to
        # Ollama Cloud and must NOT be wired into local provider blocks.
        "api_key_env": None,
        "anthropic_support": False,
        "gemini_support": True,
        "profile_provider": "ollama",
        "provider_config": False,
        "health_check": None,
        "display_name": "Ollama",
        "npm": OPENCODE_V2_COMPATIBLE_PROVIDER_PACKAGE,
        "resolve_model": True,
        "context_fallback": None,
        "default_port": "11434",
        "chat_model_types": None,
        "gate_required": False,
        "drift_check": False,
        "details_provider_arg": False,
        "caddy_path": "/ollama/*",
        "port_env": "OLLAMA_LOCAL_PORT",
        "caddy_route": None,
    },
    "omlx": {
        "gate_env": "DOTFILES_RUN_OMLX_SETUP",
        "api": "openai+anthropic",
        "base_url": get_omlx_base_url,
        "api_key_env": "OMLX_API_KEY",
        "api_key_optional": True,
        "anthropic_support": True,
        "gemini_support": False,
        "profile_provider": "omlx",
        "provider_config": True,
        "health_check": check_omlx_daemon,
        "display_name": "oMLX",
        "npm": OPENCODE_V2_COMPATIBLE_PROVIDER_PACKAGE,
        "resolve_model": False,
        "context_fallback": 32768,
        "default_port": str(OMLX_DEFAULT_PORT),
        "chat_model_types": {"llm", "vlm"},
        "gate_required": True,
        "drift_check": True,
        "details_provider_arg": True,
        "caddy_path": "/omlx/*",
        "port_env": "OMLX_PORT",
        "caddy_route": {
            "blocked": "/admin* /v1/mcp/* /v1/config* /v1/delete* /v1/push*",
            "allowed": "/v1/chat/completions /v1/completions /v1/responses /v1/messages /v1/embeddings /v1/rerank /v1/models /v1/models/status /v1/audio/* /health",
        },
    },
}

# Shared local capability vocabulary. Chat models may carry ``completion``,
# ``thinking``, ``tools``, ``vision`` and ``audio``. ``audio`` means the model
# accepts audio input in a chat completion and can be asked about it; it never
# denotes a speech service. Speech services carry ``stt`` (audio to text) or
# ``tts`` (text to audio) and never enter chat role pools. Engine metadata is
# discovery only; behavioural qualification is the proof (see media_probe).
CHAT_CAPABILITIES = frozenset({"completion", "thinking", "tools", "vision", "audio"})
SPEECH_CAPABILITIES = frozenset({"stt", "tts"})
SPEECH_MODEL_TYPES = frozenset({"audio_stt", "audio_tts", "audio_sts"})

# oMLX source, ``omlx/model_discovery.py`` (``ModelType`` and
# ``AUDIO_STS_ARCHITECTURES``, verified 2026-12-08): audio_stt is
# speech-to-text, audio_tts is text-to-speech, and audio_sts is
# speech-to-speech (mlx-audio LFM STS: audio in, speech out).
SPEECH_CAPABILITIES_BY_MODEL_TYPE = {
    "audio_stt": frozenset({"stt"}),
    "audio_tts": frozenset({"tts"}),
    # Speech-to-speech is discovered by its model type but has no routed
    # consumer yet. Advertise no chat capability: `audio` means hearing in a
    # chat completion and must not be reused for a speech service.
    "audio_sts": frozenset(),
}


def speech_capabilities_for_model_type(model_type):
    """Return speech-service capabilities for a typed local model entry."""
    return SPEECH_CAPABILITIES_BY_MODEL_TYPE.get(
        str(model_type or "").lower(), frozenset()
    )


@dataclass(frozen=True)
class DiscoveryResult:
    """Ephemeral outcome of one engine discovery attempt."""

    status: str
    records: tuple
    reason: str = ""

    def __post_init__(self):
        if self.status not in {"ok_empty", "ok_models", "unknown_error"}:
            raise ValueError(f"Invalid discovery status: {self.status}")
        if self.status == "unknown_error" and self.records:
            raise ValueError("Unknown discovery results cannot contain records")


def engine_gate_active(provider):
    """Return whether an engine's configured opt-in gate is active."""
    engine = LOCAL_ENGINES.get(provider)
    if engine is None:
        return False
    gate_env = engine.get("gate_env")
    return gate_env is None or os.environ.get(gate_env, "0") == "1"


def url_is_loopback(url):
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return False
    if parsed.username or parsed.password:
        return False
    host = parsed.hostname or ""
    return host.lower() in {"localhost", "127.0.0.1", "::1"}


def _url_is_loopback(url):
    return url_is_loopback(url)


def active_engines():
    """Return active registered engines in deterministic Ollama-first order."""
    return sorted(
        (provider for provider in LOCAL_ENGINES if engine_gate_active(provider)),
        key=lambda provider: (provider != "ollama", provider),
    )


def _list_ollama_models(include_cloud=False):
    from discover_models import _list_local_ollama_models

    return _list_local_ollama_models(include_cloud)


def _list_omlx_models(include_cloud=False):
    from omlx import list_omlx_models

    return list_omlx_models()


def _list_omlx_models_strict(include_cloud=False):
    from omlx import list_omlx_models

    return list_omlx_models(strict=True)


def _omlx_metadata(model_name):
    from omlx import get_omlx_model_status

    return get_omlx_model_status(model_name)


def _audio_models(provider):
    """Return speech-SERVICE models; never audio-input chat models.

    ``stt``/``tts`` are service capabilities. ``audio`` is a chat capability and
    must not select a speech endpoint, so it is deliberately not consulted.
    """
    return [
        model
        for model in LOCAL_ENGINES[provider]["list_models"]()
        if model.get("model_type") in SPEECH_MODEL_TYPES
        or SPEECH_CAPABILITIES & set(model.get("capabilities", []) or [])
    ]


def _omlx_capabilities(metadata):
    from omlx import map_omlx_capabilities

    capabilities = set(map_omlx_capabilities(metadata) or [])
    endpoint = local_endpoint_for("omlx", "openai")
    cached = local_capabilities.qualified_capabilities(
        "omlx", metadata, endpoint=endpoint[0] if endpoint else None
    )
    if cached:
        logger.debug(
            "Applied owner-qualified local capabilities for %s: %s",
            local_capabilities.model_identity(metadata),
            sorted(cached),
        )
        capabilities |= cached
    return sorted(capabilities)


def _ollama_capabilities(metadata):
    """Map Ollama show capability words to the shared model typing contract."""
    words = {str(word).strip().lower() for word in metadata.get("capabilities", [])}
    architecture = str(metadata.get("architecture") or "").lower()
    model_type = None
    # Ollama may advertise vision/audio on embedding models, and its show
    # embedding_length can differ from measured /api/embed output dimensions.
    if words & {"embedding", "embeddings"} or "embedding" in architecture:
        model_type = "embedding"
    elif words & {"rerank", "reranking", "reranker"}:
        model_type = "reranker"
    if model_type is None:
        return {}
    return {"model_type": model_type, "primary_category": model_type}


def _ollama_parameter_count(model_info, details):
    """Normalize Ollama's raw or formatted parameter count to billions."""
    param_count_raw = model_info.get("general.parameter_count")
    parameter_size = details.get("parameter_size")
    parameter_match = re.fullmatch(
        r"([\d.]+)\s*([BMK])", str(parameter_size or ""), re.I
    )
    if isinstance(param_count_raw, (int, float)) and param_count_raw > 0:
        return int(param_count_raw / 1_000_000_000)
    if not parameter_match:
        return None
    value = float(parameter_match.group(1))
    unit = parameter_match.group(2).upper()
    if unit == "B":
        return int(value)
    if unit == "M":
        return int(value / 1000)
    return int(value / 1_000_000)


def _validated_ollama_show_url(host):
    import urllib.parse

    # B310: only explicitly permitted schemes may be opened here; the
    # daemon's configured host (localhost/127.0.0.1/LAN per the user's
    # constants) is accepted as-is.
    parsed = urllib.parse.urlsplit(host)
    if parsed.scheme != "http":
        raise ValueError("Ollama show URL must use an HTTP origin")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Ollama show URL must not contain credentials or query data")
    return f"{host.rstrip('/')}/api/show"


def _ollama_metadata_cached(host, model_name):
    """Fetch Ollama's read-only /api/show metadata for one installed model.

    Only successful, non-empty lookups are cached — mirroring the oMLX
    status-cache contract: failures stay uncached so a transient 404 never
    permanently untypes a model in a long-lived process.
    """
    import json
    import urllib.request

    request = urllib.request.Request(
        _validated_ollama_show_url(host),
        data=json.dumps({"model": model_name}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        # nosec B310 -- scheme allowlist enforced by _validated_ollama_show_url above.
        with urllib.request.urlopen(request, timeout=3) as response:  # nosec B310
            payload = json.loads(response.read().decode("utf-8"))
        if not isinstance(payload, dict):
            return {}
        model_info = payload.get("model_info") or {}
        capabilities = payload.get("capabilities") or []
        if not capabilities:
            return {}
        architecture = model_info.get("general.architecture")
        # Prefer Ollama's numeric parameter count (raw units); fall back to
        # details.parameter_size ("27.0B"/"524.3M"). Both normalize to the
        # established billions-unit int convention (extract_param_count/parity).
        details = payload.get("details") or {}
        param_count = _ollama_parameter_count(model_info, details)
        return {
            "capabilities": capabilities,
            "model_type": "llm" if "completion" in capabilities else None,
            "architecture": architecture,
            "param_count": param_count,
            "context_length": (
                model_info.get(f"{architecture}.context_length")
                if architecture
                else None
            ),
            "embedding_length": (
                model_info.get(f"{architecture}.embedding_length")
                if architecture
                else None
            ),
            "quantization": details.get("quantization_level"),
            "is_moe": bool(architecture and "moe" in architecture.lower()),
        }
    except (TimeoutError, ValueError, OSError) as error:
        logger.info("Ollama show metadata unavailable for %s: %s", model_name, error)
        return {}


_OLLAMA_SHOW_CACHE = {}


def _show_host():
    """Daemon root for /api/show (strip the /v1 OpenAI-compat suffix)."""
    base = get_ollama_local_base_url().rstrip("/")
    return base[:-3] if base.endswith("/v1") else base


def _ollama_metadata(model_name):
    """Look up ollama show metadata with a non-empty-results-only cache.

    The returned status carries the shared-typing contract's model_type
    (embedding/reranker when the words evidence it) so consumers reading
    status["model_type"] mirror the oMLX lookup's typed payload.
    """
    host = _show_host()
    cached = _OLLAMA_SHOW_CACHE.get((host, model_name))
    if cached is not None:
        return cached
    result = _ollama_metadata_cached(host, model_name)
    if result:
        typed = _ollama_capabilities(result)
        if typed:
            result["model_type"] = typed["model_type"]
        _OLLAMA_SHOW_CACHE[(host, model_name)] = result
    return result


LOCAL_ENGINES["ollama"]["list_models"] = _list_ollama_models
LOCAL_ENGINES["omlx"]["list_models"] = _list_omlx_models
LOCAL_ENGINES["omlx"]["list_models_strict"] = _list_omlx_models_strict
LOCAL_ENGINES["omlx"]["metadata_lookup"] = _omlx_metadata
LOCAL_ENGINES["omlx"]["metadata_capabilities"] = _omlx_capabilities
LOCAL_ENGINES["ollama"]["metadata_lookup"] = _ollama_metadata
LOCAL_ENGINES["ollama"]["metadata_capabilities"] = _ollama_capabilities
LOCAL_ENGINES["ollama"]["audio_discovery"] = lambda: _audio_models("ollama")
LOCAL_ENGINES["omlx"]["audio_discovery"] = lambda: _audio_models("omlx")
LOCAL_ENGINES["omlx"]["audio_opt_out_env"] = "DOTFILES_USE_LOCAL_OMLX"


def iter_engine_models(provider, include_cloud=False):
    """Return models from one engine; failures retain the legacy [] contract."""
    if not engine_gate_active(provider):
        return []
    engine = resolve_engine(provider)
    if engine is None:
        return []
    health_check = engine.get("health_check")
    if health_check and not health_check()[0]:
        return []
    try:
        return engine["list_models"](include_cloud)
    except Exception as err:
        logger.info("Local engine %s listing failed: %s", provider, err)
        return []


def iter_engine_discovery(provider, include_cloud=False):
    """Return a typed outcome so callers can distinguish empty from unavailable."""
    if not engine_gate_active(provider):
        return DiscoveryResult("unknown_error", (), "engine inactive")
    engine = resolve_engine(provider)
    if engine is None:
        return DiscoveryResult("unknown_error", (), "unknown provider")
    try:
        health_check = engine.get("health_check")
        if health_check:
            healthy, reason = health_check()
            if not healthy:
                return DiscoveryResult("unknown_error", (), str(reason))
        from discover_models import _list_local_ollama_discovery

        if provider == "ollama":
            return _list_local_ollama_discovery(include_cloud)
        from omlx import list_omlx_discovery

        if provider == "omlx":
            return list_omlx_discovery()
        records = engine["list_models"](include_cloud)
        return DiscoveryResult("ok_models" if records else "ok_empty", tuple(records))
    except Exception as err:
        reason = f"{type(err).__name__}: {err}"
        logger.info("Local engine %s listing failed: %s", provider, reason)
        return DiscoveryResult("unknown_error", (), reason)


def iter_engine_models_strict(provider, include_cloud=False):
    """Return models, or None when an active engine is unavailable/error.

    Uses the typed discovery outcome so an Ollama outage is not mistaken for
    a confirmed empty inventory. An inactive gate still means "not selected",
    which is an empty pool rather than a failure.
    """
    if not engine_gate_active(provider):
        return []
    engine = resolve_engine(provider)
    if engine is None:
        return []
    outcome = iter_engine_discovery(provider, include_cloud)
    if outcome.status == "ok_models":
        return list(outcome.records)
    if outcome.status == "ok_empty":
        return []
    return None


def active_engine_pools(include_cloud=False):
    return {
        provider: iter_engine_models(provider, include_cloud)
        for provider in active_engines()
    }


def _model_identity(model_name):
    """Return a normalized ``(family, params, markers)`` identity for a name.

    ``family`` is the leading alpha run plus any immediately following
    version digits, lowercased and separator-folded (``gemma-4`` →
    ``gemma4``, ``qwen2.5`` → ``qwen2.5``); ``params`` is the first size
    token via :func:`tier_resolve.extract_param_count` (``gemma-4-12B-it-
    MLX-8bit`` → 12, ``qwen3.8:27b-mlx`` → 27); ``markers`` is the set of
    remaining distinguishing tokens (``coder``, ``vl``, ``it`` …) after
    removing the family, any family-prefixed token, sizes, and
    engine/quantization tokens.

    Two models are engine-equivalent only when family, params, and markers
    all match — ``qwen3.8:27b-mlx`` ↔ ``Qwen3.8-27B-MLX-4bit`` merge, while
    ``Qwen4-7B`` never removes ``qwen2.5-coder:7b`` or ``qwen3:7b``.
    """
    from tier_resolve import extract_param_count

    lowered = model_name.lower()
    match = re.match(r"([a-z]+)(?:[-.]?(\d+(?:\.\d+)?))?", lowered)
    base_family = match.group(1) if match else ""
    version = match.group(2) if match and match.group(2) else ""
    family = base_family + (version or "")
    params = extract_param_count(model_name)
    engine_quant_tokens = {"mlx", "mxfp8", "4bit", "8bit", "gguf", "cloud"}
    # "it" (instruct) is not distinguishing across engines: Ollama tags
    # drop it (gemma4:12b-mxfp8) while upstream oMLX names keep it
    # (gemma-4-12B-it-…). True fine-tune markers (coder/vl/audio/math)
    # remain.
    engine_quant_tokens.add("it")
    excluded_prefixes = {base_family, family} if base_family else {family}
    markers = frozenset(
        token
        for token in re.split(r"[-_:./]+", lowered)
        if token
        and token not in engine_quant_tokens
        and token not in excluded_prefixes
        and not any(token.startswith(prefix) for prefix in excluded_prefixes)
        and not re.fullmatch(r"\d+(?:\.\d+)?[bmt]?", token)
    )
    return family, params, markers


def _record_dedupe_keys(model):
    """Return the served/canonical alias keys that identify one record.

    oMLX serves aliases only, while ``/v1/models/status`` also reports the
    canonical checkpoint id. A pool must never carry both an alias and its
    canonical form, so the merge compares these keys in addition to
    :func:`_model_identity` (which cannot match an alias: ``qwen4`` has no size
    token and no ``a3b`` marker, while ``Qwen4-35B-A3B-4bit`` has both).
    """
    keys = set()
    for field, prefix in (
        ("name", "name"),
        ("canonical_model", "canonical"),
        ("model_alias", "alias"),
    ):
        value = model.get(field)
        if isinstance(value, str) and value:
            keys.add((prefix, value.lower()))
    return keys


def _record_equivalence_identities(model):
    """Return the comparable identities of one engine record.

    Equivalence follows the checkpoint, not the served spelling. An alias such
    as ``lfm3-omni`` carries no size token, so its own identity is
    ``("lfm3", 0, {"omni"})`` and can never match ``lfm3-omni:2b-mxfp8`` or the
    canonical ``LFM3-Omni-2B-MLX-8bit`` — both of which normalize to
    ``("lfm3", 2, {"omni"})``. The record's ``canonical_model`` (and
    ``model_alias``, when the engine reports one distinct from the served
    name) therefore participates too.

    Only identities with a size token are returned: a nameless-size identity
    is not evidence of checkpoint equivalence, and matching on it would merge
    distinct models.
    """
    identities = set()
    for field in ("name", "canonical_model", "model_alias"):
        value = model.get(field)
        if not isinstance(value, str) or not value:
            continue
        identity = _model_identity(value)
        if identity[1]:
            identities.add(identity)
    return identities


def engine_equivalent_names(provider_pools):
    """Return lower-priority model names that a higher-priority engine replaces.

    The returned names are the ``equivalent_ollama_names`` recorded by
    :func:`merge_local_pools`. Consumers that enumerate engines independently
    (the LiteLLM catalogue) use this to publish the oMLX checkpoint only, so
    removing the local Ollama copy leaves no dead gateway alias behind.
    """

    # Copy the records: merge_local_pools annotates candidates with
    # ``equivalent_ollama_names``, and a caller must not receive that mutation
    # (nor should a stale annotation from an earlier merge influence this one).
    def _record(model, provider):
        if isinstance(model, dict):
            return {
                key: value
                for key, value in model.items()
                if key != "equivalent_ollama_names"
            }
        if isinstance(model, str):
            return {"name": model, "provider": provider}
        return None

    pools = [
        (
            provider,
            [
                record
                for model in models
                if (record := _record(model, provider)) is not None
            ],
        )
        for provider, models in provider_pools
    ]
    ollama_models = next(
        (models for provider, models in pools if provider == "ollama"), []
    )
    other_pools = [
        (provider, models) for provider, models in pools if provider != "ollama"
    ]
    merged = merge_local_pools(ollama_models, other_pools)
    return {
        name
        for model in merged
        for name in (model.get("equivalent_ollama_names") or [])
        if isinstance(name, str) and name
    }


def merge_local_pools(ollama_models, provider_pools):
    """Merge already-captured engine pools with oMLX-first equivalence.

    ``provider_pools`` is an iterable of ``(provider, engine_models)``. The
    default discovery path lives in :func:`merged_local_pool`; onboarding
    captures typed discovery once and reuses this identical merge so the
    observed pool and the production pool cannot diverge.

    A record is engine-equivalent to an Ollama entry when an exact served name
    collides **or** any of its checkpoint identities matches (see
    :func:`_record_equivalence_identities`). The oMLX entry replaces the Ollama
    one and records the dropped Ollama name in ``equivalent_ollama_names`` so
    capability enrichment can still consult Ollama-only metadata.
    """
    models = list(ollama_models)
    ollama_identities = {
        _model_identity(model["name"]): model["name"] for model in models
    }
    ollama_names = set(ollama_identities.values())
    seen_keys = set()
    for provider, engine_models in provider_pools:
        for model in engine_models:
            # Only alias/canonical keys dedupe here: an exact name collision
            # with an Ollama entry is the engine-equivalence case handled
            # below, where the oMLX entry deliberately replaces it.
            record_keys = {
                key for key in _record_dedupe_keys(model) if key[0] != "name"
            }
            if record_keys & seen_keys:
                logger.info(
                    "Local model duplicate for %s; keeping the earlier %s entry",
                    model.get("name"),
                    provider,
                )
                continue
            identities = _record_equivalence_identities(model)
            matched = identities & set(ollama_identities)
            name_collides = model.get("name") in ollama_names
            if name_collides or matched:
                ollama_match = next(
                    (
                        item
                        for item in models
                        if item.get("name") in ollama_names
                        and (
                            item.get("name") == model.get("name")
                            or _model_identity(item.get("name", "")) in matched
                        )
                    ),
                    None,
                )
                if ollama_match is not None:
                    equivalent_name = ollama_match["name"]
                elif name_collides:
                    equivalent_name = model["name"]
                else:
                    equivalent_name = next(
                        (
                            ollama_identities[identity]
                            for identity in sorted(matched, key=str)
                        ),
                        None,
                    )
                # Drop every Ollama entry this record replaces: the exact
                # served name, plus each matched checkpoint identity. Keep
                # every dropped spelling on the kept record so the LiteLLM
                # suppression set can remove all of them.
                replaced = set(matched) | {_model_identity(model.get("name", ""))}
                replaced_names = {
                    item.get("name")
                    for item in models
                    if item.get("name")
                    and (
                        item.get("name") == model.get("name")
                        or _model_identity(item.get("name", "")) in replaced
                    )
                }
                models[:] = [
                    item
                    for item in models
                    if _model_identity(item.get("name", "")) not in replaced
                    and item.get("name") != model.get("name")
                ]
                if replaced_names:
                    equivalents = model.setdefault("equivalent_ollama_names", [])
                    for replaced_name in sorted(replaced_names):
                        if replaced_name not in equivalents:
                            equivalents.append(replaced_name)
                models.append(model)
                logger.info(
                    "Local model equivalent for %s; keeping %s entry (ollama equivalent: %s)",
                    model["name"],
                    provider,
                    equivalent_name or model["name"],
                )
            else:
                models.append(model)
            seen_keys |= record_keys
    return models


def merged_local_pool(include_cloud=False, local_only=False):
    """Merge active engine pools with oMLX-first equivalence preference.

    When an oMLX model is equivalent to an Ollama model — same normalized
    (family, params) identity, or the exact same name — the oMLX entry
    replaces the Ollama entry (oMLX serves MLX-quantized weights natively
    on Apple Silicon). Distinct models are all kept. The dropped Ollama
    name is recorded on the kept entry as ``equivalent_ollama_names`` so
    classification (tier_resolve) can union capability metadata that only
    Ollama reports (e.g. ``audio`` via ``ollama show``); engine pool
    entries themselves carry no capabilities at merge time.

    ``local_only`` refuses to contact an engine whose configured endpoint is
    not loopback, so media inspection cannot leak a provider credential to a
    remote host during discovery.
    """
    providers = active_engines()
    if local_only:
        local = []
        for provider in providers:
            endpoint = local_endpoint_for(provider, "openai")
            if endpoint and url_is_loopback(endpoint[0]):
                local.append(provider)
        providers = local
    models = (
        iter_engine_models("ollama", include_cloud) if "ollama" in providers else []
    )
    pools = []
    for provider in providers:
        if provider == "ollama":
            continue
        try:
            pools.append((provider, iter_engine_models(provider, include_cloud)))
        except Exception as err:
            logger.info("Local engine %s discovery failed: %s", provider, err)
    return merge_local_pools(models, pools)


def audio_models(provider):
    engine = resolve_engine(provider)
    if engine is None or not engine_gate_active(provider):
        return []
    discovery = engine.get("audio_discovery")
    return discovery() if discovery else []


def resolve_engine(provider):
    """Return the registered engine contract, or None for unknown providers.

    Cloud providers (ollama-cloud, openai, meridian, ...) are not local
    engines and legitimately resolve to None — silent by design so callers
    that probe mixed provider namespaces stay log-clean.
    """
    return LOCAL_ENGINES.get(provider)


def is_local_provider_ref(model_ref):
    """True when a model reference names a configured local engine.

    Used to decide whether an explicit operator override is subject to local
    alias resolution: ``omlx/qwen4`` and ``ollama/gemma4:12b`` are local,
    ``openai/gpt-6-luna`` is not.
    """
    if not isinstance(model_ref, str) or "/" not in model_ref:
        return False
    provider = model_ref.split("/", 1)[0].strip().lower()
    return resolve_engine(provider) is not None


def local_endpoint_for(provider, protocol):
    """Return ``(base_url, api_key_env)`` for a supported local protocol."""
    if protocol not in {"openai", "anthropic"}:
        return None
    engine = resolve_engine(provider)
    if engine is None or not engine_gate_active(provider):
        return None
    support_key = f"{protocol}_support"
    supports = engine.get(support_key, protocol == "openai")
    if protocol == "anthropic":
        supports = engine.get("anthropic_support", False)
    if not supports:
        return None
    base_url = engine["base_url"]().rstrip("/")
    if not base_url.endswith("/v1"):
        base_url += "/v1"
    return base_url, engine.get("api_key_env") or None


def probe_engine_model(provider, model, operation, key_value=None, timeout=5):
    """Explicitly probe a discovered model; discovery itself stays status-only."""
    endpoint = local_endpoint_for(provider, "openai")
    if endpoint is None:
        return None
    from route_probes import probe_embeddings, probe_stt, probe_tts

    base_url, key_reference = endpoint
    probes = {
        "stt": probe_stt,
        "tts": probe_tts,
        "embedding": probe_embeddings,
        "embeddings": probe_embeddings,
    }
    probe = probes.get(operation)
    if probe is None:
        raise ValueError("unsupported probe operation")
    return probe(base_url, model, key_reference, key_value=key_value, timeout=timeout)


def local_provider_block(provider, models, *, check_health=True):
    """Build the shared OpenCode-style local provider block for an engine."""
    engine = resolve_engine(provider)
    endpoint = local_endpoint_for(provider, "openai") if engine else None
    if engine is None or endpoint is None:
        return None
    health_check = engine.get("health_check")
    if check_health and health_check and not health_check()[0]:
        return None
    base_url, api_key_env = endpoint
    block = {
        "models": models,
        "name": engine["display_name"],
        "package": engine["npm"],
        "settings": {"baseURL": base_url},
    }
    if api_key_env and os.environ.get(api_key_env, "").strip():
        block["settings"]["apiKey"] = f"{{env:{api_key_env}}}"
    return block


def resolve_local_winner(models, protocol="openai"):
    """Resolve a validated pool winner, retrying deterministically with Ollama."""
    from tier_resolve import resolve_roles_from_list

    resolved = resolve_roles_from_list(models) if models else {}
    winner = resolved.get("solo") or resolved.get("code-gen")
    provider = winner.split("/", 1)[0] if winner and "/" in winner else "ollama"
    if winner and local_endpoint_for(provider, protocol):
        return winner
    if winner:
        logger.info(
            "Local winner %s cannot serve %s; retrying with Ollama-only pool",
            winner,
            protocol,
        )
    ollama_models = [
        model
        for model in models
        if not isinstance(model, dict) or model.get("provider", "ollama") == "ollama"
    ]
    fallback = resolve_roles_from_list(ollama_models) if ollama_models else {}
    fallback_winner = fallback.get("solo") or fallback.get("code-gen")
    if fallback_winner and protocol == "openai":
        return fallback_winner
    if fallback_winner and protocol == "anthropic":
        logger.info(
            "Ollama fallback winner cannot serve %s; no local winner available",
            protocol,
        )
    return None


def local_caddy_target(provider):
    """Return the registered local engine's Caddy path and loopback target."""
    engine = resolve_engine(provider)
    if engine is None:
        return None
    # Resolve the port the same way configure-caddy.py does so the proxy
    # target matches the live service (OMLX_PORT overrides default_port).
    port = (
        os.environ.get(engine["port_env"], engine["default_port"]).strip()
        or engine["default_port"]
    )
    return engine["caddy_path"], f"127.0.0.1:{port}"


def merge_omlx_settings(existing, environ=None):
    """Merge the managed oMLX settings schema, including cache controls.

    Managed keys override the on-disk file only when their environment
    variable is set; unset env preserves the file value (admin-UI tuning
    such as port or cache sizes wins), falling back to upstream defaults
    only on first run when the file has no value yet.
    """
    # Falsy-empty environ must NOT fall back to os.environ — tests and
    # callers pass {} to mean "no environment overrides at all".
    environ = os.environ if environ is None else environ
    import copy

    def _env(env_name):
        value = environ.get(env_name)
        return value.strip() if isinstance(value, str) and value.strip() else None

    def _bool(value):
        return str(value).strip().lower() not in {"0", "false", "no", "off"}

    def _bool_strict(value):
        return str(value).strip().lower() in {"1", "true", "yes", "on"}

    def _int(value):
        return int(str(value).strip())

    def _max_audio_upload_size(value):
        """Validate oMLX's audio upload limit for a write.

        oMLX interprets a unitless value as BYTES (the round-1 incident:
        '128' meant 128 bytes and audio uploads failed with 413). We do not
        reinterpret the user's intent: a unitless value is refused with an
        actionable error so the file keeps its documented meaning.
        """
        raw = str(value).strip()
        if re.fullmatch(r"\d+(?:\.\d+)?(?:KB|MB|GB)", raw, re.IGNORECASE):
            return raw
        logger.warning(
            "Invalid server.max_audio_upload_size=%r; preserving existing setting "
            "(use an explicit unit such as 128MB)",
            value,
        )
        return None

    settings = copy.deepcopy(existing) if isinstance(existing, dict) else {}

    def _section(name):
        section = settings.setdefault(name, {})
        if not isinstance(section, dict):
            section = {}
            settings[name] = section
        return section

    def _override(section, key, env_name, cast, default):
        """Env-set → cast and write; unset → keep existing, else default."""
        raw = _env(env_name)
        if raw:
            section[key] = cast(raw)
        elif key not in section:
            section[key] = cast(default)

    server = _section("server")
    _override(server, "host", "OMLX_HOST", str, "127.0.0.1")
    configured_port = _env("OMLX_PORT")
    if configured_port:
        server["port"] = _int(configured_port)
    elif "port" not in server:
        server["port"] = OMLX_DEFAULT_PORT
    elif int(server["port"]) != OMLX_DEFAULT_PORT:
        logger.warning(
            "Persisted oMLX server.port %s differs from default %s; set OMLX_PORT=%s in ~/.env or migrate the server config",
            server["port"],
            OMLX_DEFAULT_PORT,
            OMLX_DEFAULT_PORT,
        )
    _override(server, "log_level", "OMLX_LOG_LEVEL", str, "info")
    audio_upload_env = _env("OMLX_MAX_AUDIO_UPLOAD_SIZE")
    audio_upload_value = audio_upload_env or server.get("max_audio_upload_size")
    if audio_upload_value is not None:
        validated_audio_upload = _max_audio_upload_size(audio_upload_value)
        if validated_audio_upload is not None:
            server["max_audio_upload_size"] = validated_audio_upload

    model = _section("model")
    model_dir_env = _env("OMLX_MODEL_DIR")
    if model_dir_env:
        # Ensure the managed root is present without deleting the ordered
        # external roots an owner added in the admin UI. Existing order wins;
        # a missing managed root is appended.
        dirs = model.get("model_dirs")
        if not isinstance(dirs, list):
            dirs = []
        dirs = [
            os.path.expanduser(str(value))
            for value in dirs
            if isinstance(value, str) and value.strip()
        ]
        wanted = os.path.expanduser(model_dir_env)
        if wanted not in dirs:
            dirs.append(wanted)
        model["model_dirs"] = dirs
    elif "model_dirs" not in model:
        model["model_dirs"] = [os.path.expanduser("~/.omlx/models")]

    memory = _section("memory")
    guard = _env("OMLX_MEMORY_GUARD")
    if guard not in {None, "off", "safe", "balanced", "aggressive"}:
        logger.warning(
            "Invalid OMLX_MEMORY_GUARD=%r; preserving existing setting", guard
        )
        guard = None
    if guard:
        if guard == "off":
            memory.pop("memory_guard_tier", None)
            memory["prefill_memory_guard"] = False
        else:
            memory["memory_guard_tier"] = guard
            memory["prefill_memory_guard"] = True
    elif "memory_guard_tier" not in memory:
        # Fresh file without admin-UI tuning: upstream default tier.
        memory["memory_guard_tier"] = "balanced"
        memory["prefill_memory_guard"] = True
    # Env unset + existing tier → preserve both values as-is.

    scheduler = _section("scheduler")
    _override(
        scheduler, "max_concurrent_requests", "OMLX_MAX_CONCURRENT_REQUESTS", _int, "8"
    )

    cache = _section("cache")
    _override(cache, "enabled", "OMLX_CACHE_ENABLED", _bool, "true")
    _override(
        cache,
        "ssd_cache_dir",
        "OMLX_SSD_CACHE_DIR",
        os.path.expanduser,
        "~/.omlx/cache",
    )
    _override(cache, "ssd_cache_max_size", "OMLX_SSD_CACHE_MAX_SIZE", str, "auto")
    _override(cache, "hot_cache_max_size", "OMLX_HOT_CACHE_MAX_SIZE", str, "0")
    _override(
        cache,
        "hot_cache_write_through",
        "OMLX_HOT_CACHE_WRITE_THROUGH",
        _bool_strict,
        "false",
    )
    _override(cache, "initial_cache_blocks", "OMLX_INITIAL_CACHE_BLOCKS", _int, "256")

    for section_name, key, env_name in (
        ("auth", "api_key", "OMLX_API_KEY"),
        ("huggingface", "endpoint", "OMLX_HF_ENDPOINT"),
    ):
        value = _env(env_name)
        if value:
            _section(section_name)[key] = value
        elif section_name == "auth":
            # Dropped key: never persist a stale oMLX API key (only when present).
            auth_section = settings.get("auth")
            if isinstance(auth_section, dict):
                auth_section.pop("api_key", None)
        # huggingface.endpoint: preserve the admin-UI value when unset.

    # When no OMLX_API_KEY is configured, oMLX runs behind Caddy (which owns
    # external exposure via basic_auth) or on loopback only, so it must not
    # require its own API key and must not bind external server aliases
    # (which would let the admin UI / API be reached directly, bypassing Caddy).
    # With a key present, all three stay admin-UI-managed.
    server_section = settings.setdefault("server", {})
    if not isinstance(server_section, dict):
        server_section = {}
        settings["server"] = server_section
    if _env("OMLX_API_KEY"):
        server_section.pop("skip_api_key_verification", None)
        server_section.pop("server_aliases", None)
        server_section.pop("cors_origins", None)
    else:
        server_section["skip_api_key_verification"] = True
        server_section["server_aliases"] = ["127.0.0.1", "localhost"]
        server_section["cors_origins"] = []
        # Flip the auth-side flag too so the daemon itself accepts no-key
        # requests on loopback (otherwise it 401s even with no api_key). Only
        # touch an existing auth section; never synthesize one.
        auth_section = settings.get("auth")
        if isinstance(auth_section, dict):
            auth_section["skip_api_key_verification"] = True

    # MCP: fleet consumers (OpenCode, Codex, ACP, Junie…) run their own MCP
    # clients, so backend tool merge into API completions must stay off
    # (upstream default expose_tools=true would silently duplicate tools for
    # every caller). The dashboard Chat UI is unaffected — it calls
    # /v1/mcp/* directly and does not depend on the expose toggle. Pinned
    # unconditionally (not preserve-on-unset) because the upstream default
    # is true: a first-run file or an admin flip must converge back to off
    # unless OMLX_MCP_EXPOSE_TOOLS explicitly enables it. config_path stays
    # admin-UI-managed (no managed env var).
    mcp = _section("mcp")
    expose_raw = _env("OMLX_MCP_EXPOSE_TOOLS")
    mcp["expose_tools"] = _bool_strict(expose_raw) if expose_raw else False

    return settings


def sync_turboquant_kv(model_settings_path, environ=None):
    """Apply OLLAMA_KV_CACHE_TYPE to oMLX per-model TurboQuant KV settings.

    oMLX has no global KV-type knob — TurboQuant is per-model
    (model_settings.json, engine-construction field, reload to apply).
    This keeps ONE canonical env name for "KV cache type" across both
    daemons: OLLAMA_KV_CACHE_TYPE.

      q8_0 → TurboQuant 8-bit enabled
      q4_0 → TurboQuant 4-bit enabled
      f16 / unset / anything else → per-model settings untouched
      (admin-UI tuning wins; disabling happens in the admin UI)

    The per-model files keep every unmanaged key. Returns the number of
    models whose TurboQuant entries changed.
    """
    if environ is None:
        environ = os.environ
    kv_type = (environ.get("OLLAMA_KV_CACHE_TYPE") or "").strip().lower()
    bit_map = {"q8_0": 8, "q4_0": 4}
    if kv_type not in bit_map:
        return 0

    import json
    import tempfile
    from pathlib import Path

    path = Path(model_settings_path)
    try:
        document = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, json.JSONDecodeError):
        document = {}
    if not isinstance(document, dict):
        document = {}
    models = document.setdefault("models", {})
    if not isinstance(models, dict):
        models = {}
        document["models"] = models

    # Discovery failures are distinguishable from an empty catalogue so we do
    # not seed settings from an unavailable daemon.
    discovered = iter_engine_models_strict("omlx")
    if discovered is None:
        discovered = []
    discovered_ids = {
        model["name"]
        for model in discovered
        if isinstance(model, dict) and isinstance(model.get("name"), str)
    }
    for model_id in discovered_ids:
        models.setdefault(model_id, {})

    bits = bit_map[kv_type]
    changed = 0
    for model_id, profile in list(models.items()):
        if not isinstance(profile, dict):
            continue
        wanted = (
            True,
            bits,
            profile.get("turboquant_skip_last", True),
        )
        current = (
            profile.get("turboquant_kv_enabled", False),
            profile.get("turboquant_kv_bits", 4),
            profile.get("turboquant_skip_last", True),
        )
        if current != wanted:
            profile["turboquant_kv_enabled"] = wanted[0]
            profile["turboquant_kv_bits"] = wanted[1]
            profile["turboquant_skip_last"] = wanted[2]
            changed += 1

    if not changed:
        return 0

    rendered = json.dumps(document, indent=2) + "\n"
    fd, temp_name = tempfile.mkstemp(
        dir=path.parent, prefix=".modelsettings.", text=True
    )
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(rendered)
    os.replace(temp_name, path)
    return changed
