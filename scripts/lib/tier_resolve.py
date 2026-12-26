#!/usr/bin/env python3
"""Shared tier-resolution helpers for local Ollama model classification.

Extracted from configure-opencode-tier.py to eliminate dynamic module loading
across configure-opencode.py, configure-opencode-voice.py, and
other tier-aware configuration scripts.

Provides:
  - extract_param_count(): parse :NNb/:NNm/:NNt size tags from model names
  - get_model_details(): run `ollama show <model>` and parse params/capabilities
  - resolve_roles_from_list(): classify a list of local models into role
    categories (reasoning, code-gen, lightweight, vision, solo) and return
    a {role: "ollama/model_name"} mapping.
"""

import copy
import re
import subprocess

import local_capabilities
import logger
from ai_models import is_ollama_decision_model_name, is_specialized_model_name
from discover_models import find_ollama, list_local_ollama_models
from local_engines import (
    SPEECH_CAPABILITIES,
    SPEECH_MODEL_TYPES,
    local_endpoint_for,
    resolve_engine,
    speech_capabilities_for_model_type,
)

_WARNED_MESSAGES = set()


def _media_cache_exists():
    """True only when the on-demand media cache exists for this home."""
    path = getattr(local_capabilities, "MEDIA_CACHE_PATH", None)
    try:
        return bool(path and path.exists())
    except OSError:
        return False


# A single family classifier: new candidates require positive chat capability
# metadata; established patterns retain their previous permissive contract.
CODE_GEN_FAMILIES = (
    ("deepseek-coder", False),
    ("qwen4", True),
    ("flint", True),
    ("inkling", True),
    ("ernie", True),
    ("deepseek", True),
    ("hy4", True),
    ("glm", True),
    ("agents", True),
    ("glimmer", True),
    ("hy3", True),
    ("north", True),
    ("qwen3.8-flash-next", True),
    ("coder", False),
    ("code", False),
    ("coding", False),
    ("devstral", False),
    ("codestral", False),
    ("laguna", False),
    ("ornith", False),
    ("mellum", False),
    ("qwen3.", None),
    ("qwen3", True),
)


def _code_family_policy(model_name):
    name = model_name.rsplit("/", 1)[-1].lower()
    normalized = name.replace("_", "-").replace(" ", "-")
    for family, strict in CODE_GEN_FAMILIES:
        if strict is True:
            if re.search(rf"(?<![a-z0-9]){re.escape(family)}(?![a-z0-9])", normalized):
                return strict
        elif family in normalized:
            return strict
    return None


def _warn_once(message):
    if message not in _WARNED_MESSAGES:
        _WARNED_MESSAGES.add(message)
        logger.warning(message)


def speech_service_routes(models):
    """Return discovered speech-service routes grouped by service capability.

    STT/TTS models are services, not chat seats: ``resolve_roles_from_list``
    excludes them from role categories. This helper keeps them visible in
    deploy diagnostics without changing role resolution.
    """
    services = {"stt": [], "tts": [], "sts": []}
    for model in models or []:
        if not isinstance(model, dict):
            continue
        name = model.get("name")
        if not name:
            continue
        route = f"{model.get('provider', 'ollama')}/{name}"
        model_type = str(model.get("model_type") or "")
        service_capabilities = set(speech_capabilities_for_model_type(model_type))
        service_capabilities |= set(model.get("capabilities") or []) & {
            "stt",
            "tts",
            "sts",
        }
        if model_type == "audio_sts":
            service_capabilities.add("sts")
        for capability in services:
            if capability in service_capabilities:
                services[capability].append(route)
    return {
        capability: sorted(dict.fromkeys(routes))
        for capability, routes in services.items()
    }


def extract_param_count(model_name: str) -> int:
    """Extract parameter count from model name for size-based classification.

    Parses patterns like :27b, :480b, :1t from model tags.
    Returns 0 if no size pattern is found.
    """
    match = re.search(
        r"(?<![0-9a-zA-Z])(\d+(?:\.\d+)?)([bmt])(?![0-9a-z])",
        model_name.rsplit("/", 1)[-1],
        re.IGNORECASE,
    )
    if not match:
        return 0
    size = float(match.group(1))
    unit = match.group(2).lower()
    if unit == "t":
        return int(size * 1000)
    elif unit == "m":
        return max(1, int(size / 1000))
    else:
        return int(size)


def get_model_details(model_name: str, provider: str = "ollama") -> dict:
    """Run ollama show <model> and parse parameters, capabilities, and architecture metadata.

    Returns a dict with keys:
      - param_count (int|None): parameter count in billions
      - capabilities ([str]): capability tags from ollama show
      - architecture (str|None): model architecture (e.g. "qwen3_5", "qwen3_5_moe", "gemma4")
      - embedding_length (int|None): embedding dimension from ollama show
      - context_length (int|None): context window length
      - quantization (str|None): quantization format (e.g. "q4_K_M", "f16")
      - is_moe (bool): True if architecture name contains "moe"

    Returns defaults (param_count=None, capabilities=[], others None/False)
    if ollama show fails or no parameters found.
    """
    engine = resolve_engine(provider)
    if engine and engine.get("metadata_lookup"):
        bare_name = (
            model_name[len(provider) + 1 :]
            if model_name.startswith(provider + "/")
            else model_name
        )
        status = engine["metadata_lookup"](bare_name)
        # Real capability words from the engine's own metadata, unioned with
        # the mapper's derived sets (e.g. the audio category) — chat-model
        # verification depends on the words actually advertised, not just
        # the derived category sets.
        status_caps = list(status.get("capabilities") or []) if status else []
        derived_caps = list(engine["metadata_capabilities"](status)) if status else []
        qualified_caps = set()
        if provider == "omlx":
            endpoint = local_endpoint_for(provider, "openai")
            qualified_caps = local_capabilities.qualified_capabilities(
                provider, status, endpoint=endpoint[0] if endpoint else None
            )
        capabilities = list(
            dict.fromkeys([*status_caps, *derived_caps, *sorted(qualified_caps)])
        )
        if provider == "omlx":
            flags = (status.get("supports_tools"), status.get("tool_support"))
            denied = any(flag is False for flag in flags)
            reported = (
                "tools" in status_caps
                or any(flag is True for flag in flags)
                or "tools" in qualified_caps
            )
            if denied or (_code_family_policy(bare_name) is True and not reported):
                capabilities = [cap for cap in capabilities if cap != "tools"]
        model_type = status.get("model_type")
        context_length = (
            status.get("model_context_length")
            or status.get("max_context_window")
            or status.get("context_length")
            or status.get("max_model_len")
        )
        is_moe = status.get("is_moe")
        if is_moe is None:
            is_moe = status.get("is_moe_model")
        # Engine-supplied MoE status is authoritative; fall back to the name
        # pattern (A3B/A2.5B-style active-expert tags) only when the status
        # does not report it.
        return {
            "param_count": (
                status.get("param_count")
                if status.get("param_count") is not None
                else extract_param_count(bare_name) or None
            ),
            "capabilities": capabilities,
            "architecture": status.get("architecture"),
            "embedding_length": status.get("embedding_length"),
            "context_length": context_length,
            "max_output_tokens": status.get("max_tokens"),
            "quantization": status.get("quantization"),
            "is_moe": (
                bool(is_moe)
                if is_moe is not None
                else bool(
                    (
                        status.get("architecture")
                        and "moe" in status["architecture"].lower()
                    )
                    or re.search(
                        r"A\d+(?:\.\d+)?B",
                        bare_name.rsplit("/", 1)[-1],
                        re.IGNORECASE,
                    )
                )
            ),
            "model_type": model_type,
        }

    ollama_bin = find_ollama()
    if not ollama_bin:
        model_type = "decision" if is_ollama_decision_model_name(model_name) else None
        return {
            "param_count": None,
            "capabilities": [],
            "architecture": None,
            "embedding_length": None,
            "context_length": None,
            "quantization": None,
            "is_moe": False,
            "model_type": model_type,
        }

    try:
        result = subprocess.run(
            [ollama_bin, "show", model_name],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if result.returncode != 0:
            return {
                "param_count": None,
                "capabilities": [],
                "architecture": None,
                "embedding_length": None,
                "context_length": None,
                "quantization": None,
                "is_moe": False,
            }

        param_count = None
        capabilities = []
        architecture = None
        embedding_length = None
        context_length = None
        quantization = None
        in_capabilities = False
        # `ollama show` emits multiple sections (Model, Capabilities, Projector,
        # Adapter, etc.). Only the `Model` section holds the LLM's real metadata;
        # `Projector`/`Adapter` sections have their own architecture/parameters
        # (e.g. `clip`, 446.57M) that would overwrite the real values. Track the
        # current section and ignore attribute lines from non-Model sections.
        # Section headers and attributes may use different indentation styles.
        current_section = None
        section_indent = 0

        for line in result.stdout.splitlines():
            if not line.strip():
                in_capabilities = False
                continue

            stripped = line.strip()
            leading_whitespace = line[: len(line) - len(line.lstrip())]
            leading_indent = len(leading_whitespace)

            if in_capabilities and leading_indent > section_indent:
                capability = stripped
                if capability:
                    capabilities.append(capability)
                continue

            # A header is a single word (optionally followed by a colon), not
            # an attribute in either `key value` or `key: value` form. Track
            # every such header so attributes cannot leak across sections.
            key_value_match = re.match(r"^\S+(?::\s+|\s+)\S+", stripped)
            header_match = re.fullmatch(r"([^\s:]+):?", stripped)
            if header_match and not key_value_match:
                header = header_match.group(1).lower()
                current_section = header
                section_indent = leading_indent
                in_capabilities = header == "capabilities"
                continue

            if in_capabilities:
                continue

            # Only parse attributes from the Model section; ignore Projector etc.
            if current_section != "model":
                continue

            if "parameters" in line:
                match = re.search(
                    r"parameters\s+([\d.]+)\s*([BMK])", line, re.IGNORECASE
                )
                if match:
                    value = float(match.group(1))
                    unit = match.group(2).upper()
                    if unit == "B":
                        param_count = int(value)
                    elif unit == "M":
                        param_count = int(value / 1000.0)
                    elif unit == "K":
                        param_count = int(value / 1000000.0)
                continue

            # architecture: "qwen3_5_moe", "gemma4", etc.
            if line.strip().lower().startswith("architecture"):
                match = re.search(r"architecture\s+(\S+)", line, re.IGNORECASE)
                if match:
                    architecture = match.group(1).strip()
                continue

            # embedding length: "embedding length 2048" or "embedding_length 2048"
            if "embedding" in line.lower() and "length" in line.lower():
                match = re.search(
                    r"embedding\s*(?:_)?length\s+(\d+)", line, re.IGNORECASE
                )
                if match:
                    embedding_length = int(match.group(1))
                continue

            # context length
            if "context" in line.lower() and "length" in line.lower():
                match = re.search(
                    r"context\s*(?:_)?length\s+(\d+)", line, re.IGNORECASE
                )
                if match:
                    context_length = int(match.group(1))
                continue

            # quantization
            if line.strip().lower().startswith("quantization"):
                match = re.search(r"quantization\s+(\S+)", line, re.IGNORECASE)
                if match:
                    quantization = match.group(1).strip()
                continue

        is_moe = bool(architecture) and "moe" in architecture.lower()

        return {
            "param_count": param_count,
            "capabilities": capabilities,
            "architecture": architecture,
            "embedding_length": embedding_length,
            "context_length": context_length,
            "quantization": quantization,
            "is_moe": is_moe,
        }
    except Exception:
        return {
            "param_count": None,
            "capabilities": [],
            "architecture": None,
            "embedding_length": None,
            "context_length": None,
            "quantization": None,
            "is_moe": False,
        }


def servable_local_routes(models):
    """Return the set of routes the engines actually answer to.

    Only SERVED names belong here: the discovery name and the reported
    ``model_alias``. A canonical checkpoint id is deliberately excluded — an
    aliased model is not served under its canonical id, so advertising it would
    let a canonical override resolve to itself and leak the canonical spelling
    into generated configuration. Canonical references still work: they are
    mapped to the served alias by :func:`resolve_local_hint` through
    ``omlx.resolve_served_alias``.
    """
    routes = set()
    for model in models or []:
        if isinstance(model, dict):
            provider = model.get("provider", "ollama")
            name = model.get("name")
            alias = model.get("model_alias")
            # An aliased discovery record exposes the served alias, not the
            # canonical checkpoint id. The canonical spelling still resolves
            # through resolve_local_hint below.
            if isinstance(alias, str) and alias and alias != name:
                routes.add(f"{provider}/{alias}")
            elif isinstance(name, str) and name:
                routes.add(f"{provider}/{name}")
        elif isinstance(model, str) and model:
            routes.add(model if "/" in model else f"ollama/{model}")
    return routes


def resolve_local_hint(model_ref, servable_routes):
    """Resolve one explicit local override to a servable route, or ``None``.

    An override is a *hint*: the operator may name a canonical checkpoint that
    oMLX now serves under an alias, or a model that an unmounted drive took
    away. Canonical names resolve to their served alias; a name that is not
    servable returns ``None`` so the caller keeps the ranked category winner
    instead of emitting a broken primary.
    """
    from ai_models import strip_provider_prefix
    from omlx import advertised_alias_for, resolve_served_alias

    if not isinstance(model_ref, str):
        return None
    ref = model_ref.strip()
    if not ref or not servable_routes:
        return None
    advertised = advertised_alias_for(strip_provider_prefix(ref))
    prefix = ref.split("/", 1)[0] if "/" in ref else "omlx"
    advertised_ref = f"{prefix}/{advertised}" if advertised else None
    for candidate in (advertised_ref, resolve_served_alias(ref), ref):
        if candidate in servable_routes:
            return candidate
    bare_names = {
        strip_provider_prefix(ref),
        strip_provider_prefix(resolve_served_alias(ref)),
    }
    if advertised_ref:
        bare_names.add(strip_provider_prefix(advertised_ref))
    matches = [
        route for route in servable_routes if strip_provider_prefix(route) in bare_names
    ]
    if matches:
        # oMLX wins an engine-equivalence tie, mirroring merge_local_pools.
        matches.sort(key=lambda route: (not route.startswith("omlx/"), route))
        return matches[0]
    # Last resort: an alias and its canonical checkpoint carry the same
    # normalized family/params/markers identity.
    wanted = {_route_identity(name) for name in bare_names} - {None}
    if not wanted:
        return None
    for route in sorted(servable_routes):
        if _route_identity(strip_provider_prefix(route)) in wanted:
            return route
    return None


def _route_identity(model_name):
    from local_engines import _model_identity

    family, params, markers = _model_identity(model_name or "")
    return (family, params, markers) if params else None


def resolve_roles_from_list(
    models: list,
    min_reasoning_embedding: int = 0,
    moe_codegen_reuse: bool = False,
    profile=None,
    evidence_mode="off",
    category_observer=None,
    classification_report=None,
) -> dict:
    """Classify local Ollama models into role categories and return {role: "ollama/model_name"}.

    Args:
      models: list of model dicts ({"name": str, "size_gb": float}) or strings
      min_reasoning_embedding: if > 0, exclude models whose embedding_length is
        below this threshold from reasoning/solo roles (0 = disabled, default).
        Models with unknown embedding_length are not filtered out.
      moe_codegen_reuse: when enabled, reuse a MoE code-gen model for lightweight
        and vision roles to minimize the number of loaded local models.
      classification_report: optional dict populated in place with the
        post-qualification candidate pools and discovered speech services.
    """
    classified = {
        "reasoning": [],
        "code-gen": [],
        "lightweight": [],
        "vision": [],
        "audio": [],
        "all": [],
    }
    model_details_cache = {}

    def route(model):
        return f"{model.get('provider', 'ollama')}/{model['name']}"

    def get_cached_model_details(model_name: str, provider: str = "ollama") -> dict:
        cache_key = (provider, model_name)
        if cache_key not in model_details_cache:
            if provider == "omlx":
                model_details_cache[cache_key] = get_model_details(model_name, provider)
            else:
                model_details_cache[cache_key] = get_model_details(model_name)
        return model_details_cache[cache_key]

    for model in models:
        if isinstance(model, dict):
            model_name = model.get("name", "")
            size_gb = float(model.get("size_gb", 0.0) or 0.0)
            provider = model.get("provider", "ollama")
        else:
            model_name = str(model)
            size_gb = 0.0
            provider = "ollama"

        if not model_name:
            continue

        record_type = model.get("model_type") if isinstance(model, dict) else None
        # Known specialized models (decision, STT/TTS/STS, embedding, rerank,
        # conversion) never hold chat seats. This name-level guard is what
        # makes the exclusion real on the production Ollama path, where
        # discovery is untyped and the healthy `ollama show` lookup supplies
        # no model_type (typed metadata exists only for oMLX-engine pools or
        # injected fallbacks). Genuinely unknown legacy chat models stay
        # eligible. Typed audio records are exempt — the dedicated audio seat
        # resolves from them (voice's STT/TTS path).
        name_lower = model_name.rsplit("/", 1)[-1].lower()
        if is_specialized_model_name(name_lower) and record_type not in {
            "audio_stt",
            "audio_tts",
            "audio_sts",
        }:
            continue

        if isinstance(model, dict) and model.get("model_type") in {
            "embedding",
            "reranker",
            "unknown",
        }:
            continue

        # Probe before assigning a category so capabilities reported by
        # `ollama show` (including audio) participate in classification.
        details = get_cached_model_details(model_name, provider)
        if isinstance(model, dict):
            model = dict(model)
            if model.get("model_type") is None and details.get("model_type"):
                model["model_type"] = details["model_type"]
            model["capabilities"] = sorted(
                set(model.get("capabilities", []))
                | set(details.get("capabilities", []))
            )
            if model.get("model_type") not in (
                None,
                "llm",
                "vlm",
                "audio_stt",
                "audio_tts",
                "audio_sts",
            ):
                continue

        # Speech services are services, not chat seats. They resolve through
        # the speech-service discovery and the media routes, never through role
        # classification. `audio` on a chat model means hearing (audio input in
        # a chat completion) and is handled with the other chat capabilities.
        record_capabilities = (
            set(model.get("capabilities", []) or [])
            if isinstance(model, dict)
            else set()
        )
        effective_type = str(details.get("model_type") or record_type or "").lower()
        if effective_type in SPEECH_MODEL_TYPES or (
            SPEECH_CAPABILITIES & record_capabilities
        ):
            continue

        category = None

        code_family = _code_family_policy(model_name)
        reasoning_name = any(
            p in name_lower
            for p in ["r1", "reasoning", "deep-think", "think", "qwq", "reflection"]
        )
        coder_name = any(p in name_lower for p in ("coder", "code", "coding"))
        # A reasoning-tagged name keeps the reasoning role even when a broad
        # strict family also matches (for example DeepSeek R1). Explicit coder
        # names stay code-gen so legacy coder checkpoints do not move.
        if category is None and reasoning_name and not coder_name:
            category = "reasoning"
        elif category is None and code_family is not None:
            category = "code-gen"
        elif category is None and any(
            p in name_lower for p in ["mini", "small", "tiny", "phi", "smol", "gemma4"]
        ):
            category = "lightweight"
        elif category is None:
            # Prefer parameter count from `ollama show` over disk size — disk size
            # varies by quantization (q8_0 vs q4_K_M) and doesn't reflect the
            # model's intrinsic capability class. Fall back to disk size only
            # when ollama show is unavailable.
            details = get_cached_model_details(model_name, provider)
            param_count = details.get("param_count")
            if param_count is not None:
                category = "lightweight" if param_count <= 12 else "all"
            else:
                category = "lightweight" if size_gb <= 12 else "all"

        # Strict admission belongs to the family, not the primary category:
        # reasoning-tagged Qwen4/Flint/DeepSeek models skip code-gen filtering.
        # Only selected-engine metadata can qualify them for worker seats.
        strict_reasoning = category == "reasoning" and code_family is True
        if strict_reasoning and not {"completion", "thinking", "tools"}.issubset(
            set(details.get("capabilities") or [])
        ):
            # A reasoning-tagged VLM can be a verified observer without
            # qualifying for worker roles. Keep selected-engine provenance and
            # never let the generic fallback promote it to a worker.
            if {"completion", "tools", "vision"}.issubset(
                set(details.get("capabilities") or [])
            ):
                category = "vision"
            else:
                continue

        classified[category].append(
            {
                "name": model_name,
                "size_gb": size_gb,
                "primary_category": category,
                "provider": provider,
                "capabilities": (
                    sorted(set(model.get("capabilities") or []))
                    if isinstance(model, dict)
                    else []
                ),
                "code_name_qualified": category == "code-gen"
                and code_family is not None,
                "code_family": code_family,
                "strict_code_caps": (
                    code_family is True
                    and category in {"reasoning", "code-gen", "vision"}
                ),
                **(
                    {"equivalent_ollama_names": list(model["equivalent_ollama_names"])}
                    if isinstance(model, dict) and model.get("equivalent_ollama_names")
                    else {}
                ),
                **(
                    {"is_moe": model["is_moe"]}
                    if isinstance(model, dict) and model.get("is_moe")
                    else {}
                ),
            }
        )

    # Cross-category promotion: add capability-qualified code-gen models to
    # reasoning. A model name-heuristically routed to code-gen but with
    # `thinking` + `tools` capabilities is also a valid reasoning model.
    # Promote it into the reasoning bucket (in addition to its primary
    # category) so density-aware sort can rank it for reasoning roles.
    # Lightweight models are NOT promoted — they are small by definition
    # (name heuristic or < 12 GB) and should not serve as reasoning models
    # when larger models are available.
    # Dedup by model name to avoid double entries from the `all` fallback.
    existing_reasoning_names = {route(m) for m in classified["reasoning"]}
    for model in classified["code-gen"]:
        if route(model) in existing_reasoning_names:
            continue
        details = get_cached_model_details(
            model["name"], model.get("provider", "ollama")
        )
        caps = set(details.get("capabilities", []))
        if {"thinking", "tools"}.issubset(caps) and (
            not model["strict_code_caps"] or "completion" in caps
        ):
            promoted = dict(model)
            classified["reasoning"].append(promoted)
            existing_reasoning_names.add(route(model))

    remaining = classified["all"]
    if remaining:
        remaining_sorted = sorted(
            remaining,
            key=lambda m: extract_param_count(m["name"]),
            reverse=True,
        )
        large_models = []
        for model in remaining_sorted:
            details = get_cached_model_details(
                model["name"], model.get("provider", "ollama")
            )
            param_count = details.get("param_count")
            if param_count is None:
                large_models.append(model)
                continue
            if param_count >= 7:
                classified["reasoning"].append(model)
            else:
                classified["code-gen"].append(model)

        if large_models:
            if len(large_models) >= 2:
                half = max(1, len(large_models) // 2)
                for m in large_models[:half]:
                    classified["reasoning"].append(m)
                for m in large_models[half:]:
                    classified["code-gen"].append(m)
            else:
                classified["reasoning"].extend(large_models)

    # Sort each category by descending size to prefer the most capable model.
    def _size_sort_key(model):
        """Best-effort parameter count: name tag > ollama show > size heuristic."""
        name_count = extract_param_count(model.get("name", ""))
        if name_count > 0:
            return name_count
        show_count = model.get("param_count")
        if show_count is not None and show_count > 0:
            return float(show_count)
        return model.get("size_gb", 0.0)

    for cat in ["reasoning", "code-gen", "lightweight", "vision", "audio"]:
        # Enrich models without name-tag param counts via ollama show
        for model in classified[cat]:
            details = get_cached_model_details(
                model["name"], model.get("provider", "ollama")
            )
            param_count = details.get("param_count")
            if param_count is not None:
                model["param_count"] = param_count
            discovery_caps = set(model.get("capabilities") or [])
            details_caps = set(details.get("capabilities", []))
            # Strict code-family admission must not recover optimistic tool
            # support from the discovery record when the selected-engine
            # qualification withheld it.
            if model.get("strict_code_caps"):
                discovery_caps.discard("tools")
            capabilities = discovery_caps | details_caps
            # Weight equivalence is not transport equivalence. Retain the
            # legacy bridge only for candidates outside strict admission.
            if not model["strict_code_caps"]:
                for equivalent_name in model.get("equivalent_ollama_names", []):
                    equivalent_details = get_cached_model_details(equivalent_name)
                    capabilities |= set(equivalent_details.get("capabilities", []))
            model["capabilities"] = sorted(capabilities)
            model["architecture"] = details.get("architecture")
            model["embedding_length"] = details.get("embedding_length")
            model["context_length"] = details.get("context_length")
            model["quantization"] = details.get("quantization")
            model["is_moe"] = bool(details.get("is_moe")) or bool(model.get("is_moe"))

        classified[cat].sort(key=_size_sort_key, reverse=True)

    # Behavioural media evidence can demote a metadata-granted capability. It
    # never promotes one: a model must already claim vision to be probed, and a
    # failed sight check removes vision from the vision and solo candidates.
    # The cached answer is identity-bound and expires. Import the probe layer
    # only when a media cache exists so routine config generation pays nothing.
    media_probe = None
    if _media_cache_exists():
        import media_probe as media_probe_module

        media_probe = media_probe_module
    if media_probe is not None:
        for cat in ("reasoning", "code-gen", "lightweight", "vision", "all"):
            for model in classified[cat]:
                capabilities = model.get("capabilities") or []
                provider = model.get("provider", "ollama")
                endpoint_info = local_endpoint_for(provider, "openai")
                if endpoint_info:
                    evidence = media_probe.cached_media_evidence(
                        provider,
                        model["name"],
                        endpoint=endpoint_info[0],
                        api_key_env=endpoint_info[1],
                    )
                    if "audio" in capabilities and evidence.get("audio") is False:
                        capabilities = [
                            capability
                            for capability in capabilities
                            if capability != "audio"
                        ]
                        model["capabilities"] = capabilities
                        model["media_audio_rejected"] = (
                            evidence.get("reasons", {}).get("audio")
                            or "behavioural acoustic check failed"
                        )
                if "vision" not in capabilities:
                    continue
                if not endpoint_info:
                    continue
                if evidence.get("vision") is False:
                    capabilities = [
                        capability
                        for capability in capabilities
                        if capability != "vision"
                    ]
                    model["capabilities"] = capabilities
                    model["media_vision_rejected"] = (
                        evidence.get("reasons", {}).get("vision")
                        or "behavioural sight check failed"
                    )

    # Hearing candidates are collected after capability enrichment and before
    # the category capability filters below: a model may accept audio input
    # without being a valid tool-capable chat seat. Speech services never
    # reach this point.
    hearing_candidates = []
    seen_hearing = set()
    for cat in ("reasoning", "code-gen", "lightweight", "vision", "all"):
        for model in classified[cat]:
            key = (model.get("provider", "ollama"), model["name"])
            if key in seen_hearing:
                continue
            caps = set(model.get("capabilities") or [])
            if "audio" in caps and "completion" in caps:
                seen_hearing.add(key)
                hearing_candidates.append(model)

    # Density sorting is intentionally separate: reasoning and solo prefer
    # dense models over MoE models before considering embedding and size.
    def _density_sort_key(m):
        """Sort key for reasoning/solo roles: prefer dense > MoE, then higher
        embedding_length, then larger param count, with lightweight-origin
        models downranked to the bottom.

        Returns a tuple (non_lightweight_first, dense_first, embedding_length,
        param_count) for descending sort. Lightweight-origin models (those
        whose primary_category is "lightweight") sort last so a 9B lightweight
        model never outranks a 35B for deep reasoning. Within non-lightweight
        models, dense (is_moe=False) sorts before MoE, then higher embedding
        wins, then larger param count.
        """
        primary_cat = m.get("primary_category", "")
        non_lightweight_first = 0 if primary_cat == "lightweight" else 1
        is_moe = m.get("is_moe")
        dense_first = 1 if is_moe is False else 0
        embedding = m.get("embedding_length") or 0
        name_count = extract_param_count(m.get("name", ""))
        if name_count > 0:
            param_count = float(name_count)
        else:
            show_count = m.get("param_count")
            param_count = float(show_count) if show_count else 0.0
        return (non_lightweight_first, dense_first, embedding, param_count)

    def _has_required_capabilities(model, required_caps):
        capabilities = model.get("capabilities", [])
        if not capabilities:
            return True
        return all(cap in capabilities for cap in required_caps)

    classified["reasoning"] = [
        m
        for m in classified["reasoning"]
        if _has_required_capabilities(m, ["thinking", "tools"])
    ]

    # Optional hard filter: exclude sub-threshold embedding_length from reasoning
    if min_reasoning_embedding and min_reasoning_embedding > 0:
        before = len(classified["reasoning"])
        classified["reasoning"] = [
            m
            for m in classified["reasoning"]
            if m.get("embedding_length") is None
            or m["embedding_length"] >= min_reasoning_embedding
        ]
        dropped = before - len(classified["reasoning"])
        if dropped:
            logger.info(
                f"--min-reasoning-embedding={min_reasoning_embedding}: "
                f"dropped {dropped} reasoning model(s) with low embedding_length"
            )

    # Density-aware sort: dense > MoE, then higher embedding, then larger params
    classified["reasoning"].sort(key=_density_sort_key, reverse=True)

    def codegen_capable(model):
        caps = set(model.get("capabilities") or [])
        if model["strict_code_caps"]:
            return {"completion", "thinking", "tools"}.issubset(caps)
        if model["code_name_qualified"]:
            return not caps or "completion" in caps
        return _has_required_capabilities(model, ["thinking", "completion"])

    # Observer admission is independent of thinking and the primary seat.
    # Include strict reasoning VLMs, including observer-only candidates that
    # were withheld from reasoning because thinking could not be proven.
    curated_visuals = []
    seen_curated_visuals = set()
    for model in (
        classified["code-gen"] + classified["reasoning"] + classified["vision"]
    ):
        if not (
            model["strict_code_caps"]
            and {"completion", "tools", "vision"}.issubset(
                set(model.get("capabilities") or [])
            )
        ):
            continue
        model_route = route(model)
        if model_route in seen_curated_visuals:
            continue
        seen_curated_visuals.add(model_route)
        curated_visuals.append(model)
    classified["code-gen"] = [
        model for model in classified["code-gen"] if codegen_capable(model)
    ]
    classified["lightweight"] = [
        m for m in classified["lightweight"] if _has_required_capabilities(m, ["tools"])
    ]
    classified["vision"] = [
        m for m in classified["lightweight"] if "vision" in m.get("capabilities", [])
    ]
    existing_vision = {route(m) for m in classified["vision"]}
    classified["vision"].extend(
        model for model in curated_visuals if route(model) not in existing_vision
    )
    classified["vision"].sort(key=_size_sort_key, reverse=True)

    # Hearing bucket: chat-capable models that accept audio input. Speech
    # services never enter it (they are services, not seats). Deduplicate on
    # provider plus name so same-named models from different engines stay
    # distinct.
    classified["audio"] = list(
        {
            (m.get("provider", "ollama"), m["name"]): m for m in hearing_candidates
        }.values()
    )
    classified["audio"].sort(key=_size_sort_key, reverse=True)

    # Direct category qualifications for explicit override anchoring. This is
    # captured before the code-gen fallback and profile truncation, so a local
    # override can be recognized for every category it genuinely qualifies for
    # without re-deriving the capability rules in the generators.
    qualified_categories = {}
    for category in ("reasoning", "code-gen", "lightweight", "vision", "audio"):
        for model in classified.get(category, []):
            qualified_categories.setdefault(route(model), set()).add(category)
    for model in classified["reasoning"] + classified["code-gen"]:
        if (
            model.get("code_family") is not None
            and "completion" in set(model.get("capabilities") or ())
            and codegen_capable(model)
        ):
            qualified_categories.setdefault(route(model), set()).add("code-gen")

    if not classified["vision"]:
        logger.warning(
            "No vision-capable local models found; observer role will not have a local model"
        )
    if not classified["audio"]:
        _warn_once(
            "No hearing-capable local chat models found; the audio category will be empty"
        )

    if not classified["code-gen"] and classified["reasoning"]:
        classified["code-gen"] = classified["reasoning"][:]

    # Build solo category: models with ALL 4 capabilities (completion + thinking + tools + vision).
    # Purely capability-based — no name heuristics. Sorted by density-aware key
    # (dense > MoE, then higher embedding_length, then larger param count).
    required_solo_caps = {"completion", "thinking", "tools", "vision"}
    solo_candidates = []
    seen_names = set()
    for cat in ["reasoning", "code-gen", "lightweight", "vision"]:
        for model in classified[cat]:
            if route(model) not in seen_names:
                seen_names.add(route(model))
                caps = set(model.get("capabilities", []))
                if required_solo_caps.issubset(caps):
                    solo_candidates.append(model)
    classified["solo"] = sorted(solo_candidates, key=_density_sort_key, reverse=True)
    for model in classified["solo"]:
        qualified_categories.setdefault(route(model), set()).add("solo")

    # Broaden the map for explicit override anchoring: an override is a
    # loaded-set choice, so a tools-capable code-gen model can also serve the
    # lightweight/vision roles even when the profile's size ranking would not
    # normally select it. This map is never used for ordinary role ranking.
    anchor_models = {}
    for category in ("reasoning", "code-gen", "lightweight", "vision", "audio"):
        for model in classified.get(category, []):
            anchor_models.setdefault(route(model), model)
    for model_route, model in anchor_models.items():
        # This map is for explicit overrides, but it must still respect the
        # effective post-media capabilities and the reasoning embedding floor.
        caps = set(model.get("capabilities") or ())
        categories = qualified_categories.setdefault(model_route, set())
        if "tools" in caps:
            categories.add("lightweight")
        embedding = model.get("embedding_length")
        if {"thinking", "tools"}.issubset(caps) and (
            not min_reasoning_embedding
            or embedding is None
            or embedding >= min_reasoning_embedding
        ):
            categories.add("reasoning")
        if {"tools", "vision"}.issubset(caps):
            categories.add("vision")
        if {"completion", "thinking", "tools", "vision"}.issubset(caps):
            categories.add("solo")
        if (
            model.get("code_family") is not None
            and "completion" in caps
            and codegen_capable(model)
        ):
            categories.add("code-gen")

    _apply_profile_policy(
        classified, models, profile, min_reasoning_embedding=min_reasoning_embedding
    )

    # Read-only integration seam for mapping onboarding. The callback sees the
    # exact post-qualification, post-profile candidate categories but cannot
    # change the model list or any role assignment.
    if category_observer is not None:
        if not callable(category_observer):
            raise ValueError("invalid category observer")
        category_observer(
            copy.deepcopy(
                {
                    name: classified.get(name, [])
                    for name in ("reasoning", "code-gen", "lightweight", "solo")
                }
            )
        )

    # Explicit caller control: voice, local-engine resolution and other shared
    # consumers must never inherit a process-global evidence toggle.
    if evidence_mode not in {"off", "shadow"}:
        raise ValueError("invalid model evidence mode")
    if evidence_mode != "off":
        from model_evidence import rank_qualified

        proposed = copy.deepcopy(classified)
        audit = {}
        changed = rank_qualified(proposed, profile=profile, audit=audit)
        potential_pairs = sum(
            stats.get("eligible_pairs", 0)
            for per_source in audit.get("coverage_by_category", {}).values()
            for stats in per_source.values()
        )
        logger.info(
            "Model evidence %s: outcome=%s sources=%d mappings=%d "
            "comparable_scores=%d potential_pairs=%d scale_mismatches=%d "
            "missing_identifiers=%d partial_sources_excluded=%d "
            "reordered_categories=%d",
            evidence_mode,
            audit.get("outcome", "unknown"),
            audit.get("sources", 0),
            audit.get("mappings", 0),
            audit.get("comparable", 0),
            potential_pairs,
            audit.get("scale_mismatches", 0),
            audit.get("missing_identifiers", 0),
            audit.get("partial_sources_excluded", 0),
            changed,
        )
        logger.info(
            "Model evidence unique eligibility=%d source_coverage=%s "
            "duplicate_seats_excluded=%d",
            audit.get("eligible_unique", 0),
            audit.get("coverage_by_source", {}),
            audit.get("duplicate_slots_skipped", 0),
        )
        if audit.get("coverage_by_category"):
            logger.info(
                "Model evidence coverage per source/category: %s",
                audit["coverage_by_category"],
            )
        if audit.get("selected"):
            logger.info(
                "Model evidence selected comparable sets: %s", audit["selected"]
            )
        if evidence_mode == "shadow":

            def route_name(model):
                return model.get("provider", "ollama") + "/" + model["name"]

            for category in ("reasoning", "code-gen", "lightweight", "solo"):
                before = [route_name(model) for model in classified.get(category, [])]
                after = [route_name(model) for model in proposed.get(category, [])]
                if before != after:
                    logger.warning(
                        "Model evidence shadow %s: baseline=%s proposed=%s "
                        "(no configuration change)",
                        category,
                        before,
                        after,
                    )
            if not changed:
                logger.info(
                    "Model evidence shadow: no proven ordering change; inspect "
                    "mapping, source freshness, scales and category gates"
                )

    if not classified["solo"]:
        logger.warning(
            "No solo models found (need completion+thinking+tools+vision); "
            "local-solo may use a degraded text fallback; use local for a separate observer"
        )

    def pick(category, fallback_category=None, index=0, exclude_routes=None):
        """Pick the Nth model (0-based) from a category, with fallback."""
        exclude_routes = exclude_routes or set()
        src = classified.get(category, [])
        if index < len(src):
            candidate = route(src[index])
            if index == 0 or candidate not in exclude_routes:
                return candidate
        if fallback_category:
            src_fb = classified.get(fallback_category, [])
            if index < len(src_fb):
                candidate = route(src_fb[index])
                if index == 0 or candidate not in exclude_routes:
                    return candidate
        else:
            return None
        # Final fallback: scan all categories for the Nth distinct model.
        # Categories overlap (a code-gen model is promoted into reasoning), so
        # deduplicate by route before indexing; otherwise a secondary council
        # seat resolves to the same model as the primary seat.
        all_models = []
        seen_routes = set()
        for c in ["reasoning", "code-gen", "lightweight", "vision"]:
            for model in classified.get(c, []):
                model_route = route(model)
                if model_route in seen_routes:
                    continue
                seen_routes.add(model_route)
                all_models.append(model)
        all_models = [
            model
            for model in all_models
            if not model["strict_code_caps"] or codegen_capable(model)
        ]
        if index >= 1:
            # A secondary seat must not repeat the route already assigned to
            # its primary seat when a distinct alternative exists.
            eligible_models = [
                model for model in all_models if route(model) not in exclude_routes
            ]
            if eligible_models:
                candidate_index = (
                    index - 1 if len(eligible_models) < len(all_models) else index
                )
                if candidate_index < len(eligible_models):
                    return route(eligible_models[candidate_index])
                return route(eligible_models[0])
            if all_models and all(
                _has_required_capabilities(model, ["completion"])
                for model in all_models
            ):
                # Secondary seats (index >= 1) exist for council diversity; on
                # fleets too small to supply one, reuse an available resident so
                # the seat still resolves — diversity then comes from variants,
                # as in local-solo. Primary seats (index 0) legitimately stay
                # unset when their category is empty.
                return route(all_models[0])
            return None
        if index < len(all_models):
            return route(all_models[index])
        return None

    selected_routes = {}

    def pick_role(category, fallback_category=None, index=0):
        resolved = pick(
            category,
            fallback_category,
            index=index,
            exclude_routes=selected_routes.get(category, set()) if index else None,
        )
        if resolved:
            selected_routes.setdefault(category, set()).add(resolved)
        return resolved

    role_map = {
        "reasoning": pick_role("reasoning", "code-gen"),
        "reasoning_2": pick_role("reasoning", "code-gen", index=1),
        "reasoning_3": pick_role("reasoning", "code-gen", index=2),
        "code-gen": pick_role("code-gen", "reasoning"),
        "code-gen_2": pick_role("code-gen", "reasoning", index=1),
        "code-gen_3": pick_role("code-gen", "reasoning", index=2),
        "lightweight": pick_role("lightweight", "code-gen"),
        "lightweight_2": pick_role("lightweight", "code-gen", index=1),
        "lightweight_3": pick_role("lightweight", "code-gen", index=2),
        "vision": pick_role("vision"),
        "audio": pick_role("audio"),
        "solo": pick_role("solo", "code-gen"),
        "solo_2": pick_role("solo", "code-gen", index=1),
    }

    resolved = {role: model for role, model in role_map.items() if model}

    if moe_codegen_reuse:
        code_gen_model = resolved.get("code-gen")
        code_gen_name = code_gen_model.split("/", 1)[-1] if code_gen_model else None
        code_gen_details = next(
            (m for m in classified["code-gen"] if route(m) == code_gen_model), None
        )
        if code_gen_details and code_gen_details.get("is_moe"):
            resolved["lightweight"] = code_gen_model
            resolved["lightweight_2"] = resolved.get("code-gen_2", code_gen_model)
            reused_categories = ["lightweight"]
            # The reused primary can now repeat a numbered lightweight seat.
            # Fill those seats from unused lightweight-origin candidates first,
            # so a distinct resident is not left idle while a seat duplicates.
            reused_routes = [resolved["lightweight"]]
            lightweight_candidates = [
                route(model) for model in classified["lightweight"]
            ]
            for key in ("lightweight_2", "lightweight_3"):
                preferred = resolved.get(key)
                if preferred and preferred not in reused_routes:
                    resolved[key] = preferred
                    reused_routes.append(preferred)
                    continue
                replacement = next(
                    (
                        candidate
                        for candidate in lightweight_candidates
                        if candidate not in reused_routes
                    ),
                    None,
                )
                if replacement:
                    resolved[key] = replacement
                    reused_routes.append(replacement)
                elif preferred:
                    resolved[key] = preferred
            model_caps = code_gen_details.get("capabilities") or []
            if "vision" in model_caps:
                resolved["vision"] = code_gen_model
                reused_categories.append("vision")
            logger.info(
                f"MoE code-gen reuse: {code_gen_name} serving {', '.join(reused_categories)}"
            )

    if classification_report is not None:
        classification_report.update(
            {
                "candidate_pools": {
                    name: [route(model) for model in classified.get(name, [])]
                    for name in (
                        "reasoning",
                        "code-gen",
                        "lightweight",
                        "vision",
                        "audio",
                        "solo",
                    )
                },
                "qualified_categories": {
                    route_name: sorted(categories)
                    for route_name, categories in qualified_categories.items()
                },
                "speech_services": speech_service_routes(models),
            }
        )

    return resolved


def _apply_profile_policy(
    classified, model_entries, profile, min_reasoning_embedding=0
):
    """Apply profile-specific category ranking/admission without model discovery.

    Profiles are measured policies, not model-name preferences. ``quiet`` is
    resource-first (smallest qualified model per category), ``loud`` is
    quality-first (largest/densest qualified model per category), and
    ``balanced`` keeps the default category ranking unchanged. Capability
    qualification happens before this function, so a model that lacks the
    required tools/thinking/vision never enters the ranking.
    """
    if profile is None:
        return
    if profile not in {"quiet", "balanced", "loud"}:
        logger.warning(
            "Unknown local model profile %r; using default resolution", profile
        )
        return
    if profile == "balanced":
        return

    def _source(model):
        return next(
            (
                entry
                for entry in model_entries
                if isinstance(entry, dict)
                and entry.get("name") == model.get("name")
                and entry.get("provider", "ollama") == model.get("provider", "ollama")
            ),
            {},
        )

    def _param_count(model):
        source = _source(model)
        value = model.get("param_count", source.get("param_count"))
        if value is not None:
            try:
                return float(value)
            except (TypeError, ValueError):
                pass
        return float(extract_param_count(model.get("name", "")) or 0)

    def _size_gb(model):
        source = _source(model)
        try:
            return float(model.get("size_gb", source.get("size_gb")) or 0)
        except (TypeError, ValueError):
            return 0.0

    def _capabilities(model):
        source = _source(model)
        return set(model.get("capabilities") or source.get("capabilities") or ())

    def _is_moe(model):
        source = _source(model)
        return bool(model.get("is_moe", source.get("is_moe", False)))

    def _embedding_length(model):
        source = _source(model)
        try:
            return float(
                model.get("embedding_length", source.get("embedding_length")) or 0
            )
        except (TypeError, ValueError):
            return 0.0

    def _quiet_key(model):
        # Unknown size sorts last; equal resources prefer the more capable
        # model, then the smaller parameter count.
        size = _size_gb(model)
        return (
            size if size > 0 else float("inf"),
            -int("thinking" in _capabilities(model)),
            _param_count(model),
        )

    def _loud_key(model, category):
        if category == "code-gen":
            # MoE breadth first, then the largest measured model.
            return (_is_moe(model), _size_gb(model), _param_count(model))
        if category == "reasoning":
            # Dense depth first, then embedding width, then measured size.
            return (
                not _is_moe(model),
                _embedding_length(model),
                _param_count(model),
                _size_gb(model),
            )
        return (_size_gb(model), _param_count(model))

    for category in ("code-gen", "reasoning", "vision", "lightweight"):
        if category not in classified:
            continue
        if profile == "quiet":
            classified[category].sort(key=_quiet_key)
            classified[category] = classified[category][:1]
        else:
            classified[category].sort(
                key=lambda model, category=category: _loud_key(model, category),
                reverse=True,
            )
