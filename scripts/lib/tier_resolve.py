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

import logger
from ai_models import is_ollama_decision_model_name, is_specialized_model_name
from discover_models import find_ollama, list_local_ollama_models
from local_engines import resolve_engine

_WARNED_MESSAGES = set()

# New local chat families need affirmative completion, thinking and tools.
# Names alone do not prove endpoint capability or establish model priority.
LOCAL_QUALIFIED_CODE_FAMILIES = (
    "qwen4",
    "flint",
    "inkling",
    "ernie-5.5-flash",
    "deepseek-v4.1-flash",
    "hy4",
    "glm-5.3-flash",
    "qwen3.8-flash-next",
)


def _warn_once(message):
    if message not in _WARNED_MESSAGES:
        _WARNED_MESSAGES.add(message)
        logger.warning(message)


def extract_param_count(model_name: str) -> int:
    """Extract parameter count from model name for size-based classification.

    Parses patterns like :27b, :480b, :1t from model tags.
    Returns 0 if no size pattern is found.
    """
    match = re.search(
        r"(?<![0-9a-zA-Z])(\d+(?:\.\d+)?)([bmt])(?![0-9a-z])", model_name, re.IGNORECASE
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
        capabilities = list(dict.fromkeys([*status_caps, *derived_caps]))
        model_type = status.get("model_type")
        context_length = (
            status.get("context_length")
            or status.get("max_context_window")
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
            "quantization": status.get("quantization"),
            "is_moe": (
                bool(is_moe)
                if is_moe is not None
                else bool(
                    (
                        status.get("architecture")
                        and "moe" in status["architecture"].lower()
                    )
                    or re.search(r"A\d+(?:\.\d+)?B", bare_name, re.IGNORECASE)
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


def resolve_roles_from_list(
    models: list,
    min_reasoning_embedding: int = 0,
    moe_codegen_reuse: bool = False,
    profile=None,
    evidence_mode="off",
    category_observer=None,
) -> dict:
    """Classify local Ollama models into role categories and return {role: "ollama/model_name"}.

    Args:
      models: list of model dicts ({"name": str, "size_gb": float}) or strings
      min_reasoning_embedding: if > 0, exclude models whose embedding_length is
        below this threshold from reasoning/solo roles (0 = disabled, default).
        Models with unknown embedding_length are not filtered out.
      moe_codegen_reuse: when enabled, reuse a MoE code-gen model for lightweight
        and vision roles to minimize the number of loaded local models.
    """
    classified = {
        "reasoning": [],
        "code-gen": [],
        "_name_qualified_code_gen": [],
        "lightweight": [],
        "vision": [],
        "audio": [],
        "all": [],
    }
    model_details_cache = {}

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
        if is_specialized_model_name(model_name) and record_type not in {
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

        name_lower = model_name.lower()
        has_audio_capability = (
            "audio" in model.get("capabilities", [])
            if isinstance(model, dict)
            else False
        )
        has_audio_capability = has_audio_capability or "audio" in details.get(
            "capabilities", []
        )
        # Multimodal Gemma 4 models with tools can occupy the lightweight and
        # vision buckets; they are also added to audio below. Keep audio-only
        # Gemma 4 models in the audio category.
        is_gemma4_vision_model = (
            "gemma4" in name_lower
            and "vision" in model.get("capabilities", [])
            and "tools" in model.get("capabilities", [])
            if isinstance(model, dict)
            else False
        )
        if isinstance(model, dict) and (
            model.get("model_type") in {"audio_stt", "audio_tts", "audio_sts"}
            or (has_audio_capability and not is_gemma4_vision_model)
        ):
            category = "audio"
        else:
            category = None

        if category is None and any(
            p in name_lower
            for p in ["r1", "reasoning", "deep-think", "think", "qwq", "reflection"]
        ):
            category = "reasoning"
        elif category is None and any(
            p in name_lower
            for p in [
                "coder",
                "code",
                "coding",
                "devstral",
                "codestral",
                "laguna",
                "ornith",
                "mellum",
                *LOCAL_QUALIFIED_CODE_FAMILIES,
            ]
        ):
            category = "code-gen"
            classified["_name_qualified_code_gen"].append(
                {"name": model_name, "size_gb": size_gb, "provider": provider}
            )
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

        classified[category].append(
            {
                "name": model_name,
                "size_gb": size_gb,
                "primary_category": category,
                "provider": provider,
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
    existing_reasoning_names = {m["name"] for m in classified["reasoning"]}
    for model in classified["code-gen"]:
        if model["name"] in existing_reasoning_names:
            continue
        details = get_cached_model_details(
            model["name"], model.get("provider", "ollama")
        )
        caps = set(details.get("capabilities", []))
        is_curated_family = any(
            family in model["name"].lower() for family in LOCAL_QUALIFIED_CODE_FAMILIES
        )
        if {"thinking", "tools"}.issubset(caps) and (
            not is_curated_family or "completion" in caps
        ):
            promoted = {
                "name": model["name"],
                "size_gb": model.get("size_gb", 0.0),
                "primary_category": "code-gen",
                "provider": model.get("provider", "ollama"),
                **(
                    {"equivalent_ollama_names": list(model["equivalent_ollama_names"])}
                    if model.get("equivalent_ollama_names")
                    else {}
                ),
                **({"is_moe": model["is_moe"]} if model.get("is_moe") else {}),
            }
            classified["reasoning"].append(promoted)
            existing_reasoning_names.add(model["name"])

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
            capabilities = set(details.get("capabilities", []))
            # Engine-equivalence bridge: union capability metadata that only
            # the replaced Ollama entry reports (e.g. `audio` from
            # `ollama show` that oMLX discovery does not expose). Must run
            # before category composition below reads capabilities. Safe by
            # construction: local_engines records equivalent_ollama_names
            # only when the oMLX entry replaced the SAME model (exact name
            # or (family, params) identity), so the union joins two views of
            # one model, never two different models.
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
    _code_gen_name_qualified = set()
    for m in classified.get("_name_qualified_code_gen", []):
        _code_gen_name_qualified.add(m["name"])

    def codegen_capable(model):
        caps = set(model.get("capabilities") or [])
        if model["name"] not in _code_gen_name_qualified:
            return _has_required_capabilities(model, ["thinking", "completion"])
        # New families need reported reasoning, tool and completion flags.
        # oMLX currently infers some capabilities from llm/vlm model_type,
        # so live protocol acceptance is still a separate prerequisite.
        # Existing name-qualified families retain their established contract.
        if any(
            family in model["name"].lower() for family in LOCAL_QUALIFIED_CODE_FAMILIES
        ):
            return {"completion", "thinking", "tools"}.issubset(caps)
        return not caps or _has_required_capabilities(model, ["completion"])

    # A curated VLM may be a valid visual observer even when optional
    # reasoning is disabled. Preserve that narrower capability without
    # advertising it as a thinking/code-gen or four-capability solo model.
    curated_visuals = [
        model
        for model in classified["code-gen"]
        if any(
            family in model["name"].lower() for family in LOCAL_QUALIFIED_CODE_FAMILIES
        )
        and {"completion", "tools", "vision"}.issubset(
            set(model.get("capabilities") or [])
        )
    ]
    classified["code-gen"] = [
        model for model in classified["code-gen"] if codegen_capable(model)
    ]
    classified["lightweight"] = [
        m for m in classified["lightweight"] if _has_required_capabilities(m, ["tools"])
    ]
    classified["vision"] = [
        m for m in classified["lightweight"] if "vision" in m.get("capabilities", [])
    ]
    existing_vision = {m["name"] for m in classified["vision"]}
    classified["vision"].extend(
        model for model in curated_visuals if model["name"] not in existing_vision
    )
    classified["vision"].sort(key=_size_sort_key, reverse=True)

    audio_models = classified["audio"] + [
        m for m in classified["lightweight"] if "audio" in m.get("capabilities", [])
    ]
    classified["audio"] = list({m["name"]: m for m in audio_models}.values())
    classified["audio"].sort(key=_size_sort_key, reverse=True)

    if not classified["vision"]:
        logger.warning(
            "No vision-capable local models found; observer role will not have a local model"
        )
    if not classified["audio"]:
        _warn_once(
            "No audio-capable local models found; audio role will not have a local model"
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
            if model["name"] not in seen_names:
                seen_names.add(model["name"])
                caps = set(model.get("capabilities", []))
                if required_solo_caps.issubset(caps):
                    solo_candidates.append(model)
    classified["solo"] = sorted(solo_candidates, key=_density_sort_key, reverse=True)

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
            "local-solo tier will fall back to code-gen+vision pattern"
        )

    def curated_without_thinking(model):
        name = model["name"].lower()
        if not any(family in name for family in LOCAL_QUALIFIED_CODE_FAMILIES):
            return False
        return not {"completion", "thinking", "tools"}.issubset(
            set(model.get("capabilities") or [])
        )

    def pick(category, fallback_category=None, index=0):
        """Pick the Nth model (0-based) from a category, with fallback."""
        src = classified.get(category, [])
        if index < len(src):
            return src[index]["name"]
        if (
            index >= 1
            and len(src) == 1
            and (not fallback_category or not classified.get(fallback_category))
            and _has_required_capabilities(src[0], ["completion"])
        ):
            return src[0]["name"]
        if fallback_category:
            src_fb = classified.get(fallback_category, [])
            if index < len(src_fb):
                return src_fb[index]["name"]
            if index >= 1 and not src_fb and len(src) == 1:
                return src[0]["name"]
        else:
            return None
        # Final fallback: scan all categories for the Nth available model
        all_models = []
        for c in ["reasoning", "code-gen", "lightweight", "vision"]:
            all_models.extend(classified.get(c, []))
        # Do not bypass the new coding qualification through the old
        # cross-category fallback when only a visual, non-thinking model
        # is available. Legacy families retain their existing policy.
        if category in {"reasoning", "code-gen", "solo"}:
            all_models = [
                model for model in all_models if not curated_without_thinking(model)
            ]
        if index < len(all_models):
            return all_models[index]["name"]
        if (
            index >= 1
            and all_models
            and all(
                _has_required_capabilities(model, ["completion"])
                for model in all_models
            )
        ):
            # Secondary seats (index >= 1) exist for council diversity; on
            # fleets too small to supply one, reuse an available resident so
            # the seat still resolves — diversity then comes from variants,
            # as in local-solo. Primary seats (index 0) legitimately stay
            # unset when their category is empty.
            return all_models[0]["name"]
        if index >= 1:
            return None
        return None

    role_map = {
        "reasoning": pick("reasoning", "code-gen"),
        "reasoning_2": pick("reasoning", "code-gen", index=1),
        "reasoning_3": pick("reasoning", "code-gen", index=2),
        "code-gen": pick("code-gen", "reasoning"),
        "code-gen_2": pick("code-gen", "reasoning", index=1),
        "code-gen_3": pick("code-gen", "reasoning", index=2),
        "lightweight": pick("lightweight", "code-gen"),
        "lightweight_2": pick("lightweight", "code-gen", index=1),
        "lightweight_3": pick("lightweight", "code-gen", index=2),
        "vision": pick("vision"),
        "audio": pick("audio"),
        "solo": pick("solo", "code-gen"),
        "solo_2": pick("solo", "code-gen", index=1),
    }

    # Solo candidates survive profile truncation of other categories. Include
    # them without allowing excluded raw inventory records to relabel a route.
    model_providers = {
        model["name"]: model.get("provider", "ollama")
        for cat in ("reasoning", "code-gen", "lightweight", "vision", "audio", "solo")
        for model in classified[cat]
    }
    resolved = {}
    for role, model in role_map.items():
        if model:
            resolved[role] = f"{model_providers.get(model, 'ollama')}/{model}"

    if moe_codegen_reuse:
        code_gen_model = resolved.get("code-gen")
        code_gen_name = code_gen_model.split("/", 1)[-1] if code_gen_model else None
        code_gen_details = next(
            (m for m in classified["code-gen"] if m["name"] == code_gen_name), None
        )
        if code_gen_details and code_gen_details.get("is_moe"):
            resolved["lightweight"] = code_gen_model
            resolved["lightweight_2"] = resolved.get("code-gen_2", code_gen_model)
            reused_categories = ["lightweight"]
            model_caps = code_gen_details.get("capabilities") or []
            if "vision" in model_caps:
                resolved["vision"] = code_gen_model
                reused_categories.append("vision")
            logger.info(
                f"MoE code-gen reuse: {code_gen_name} serving {', '.join(reused_categories)}"
            )

    return resolved


def _apply_profile_policy(
    classified, model_entries, profile, min_reasoning_embedding=0
):
    """Apply profile-specific category ranking/admission without model discovery."""
    if profile is None:
        return
    if profile not in {"quiet", "balanced", "loud"}:
        logger.warning(
            "Unknown local model profile %r; using default resolution", profile
        )
        return
    if profile == "balanced":
        return

    def score(model, category):
        name = model.get("name", "").lower()
        source = next(
            (
                entry
                for entry in model_entries
                if isinstance(entry, dict) and entry.get("name") == model.get("name")
            ),
            {},
        )
        moe = model.get("is_moe", source.get("is_moe", False))
        params = model.get(
            "param_count", source.get("param_count")
        ) or extract_param_count(name)
        if category == "code-gen":
            if profile == "quiet":
                return ("mellum" in name, -int(params or 0))
            return ("ornith" in name or bool(moe), int(params or 0))
        if category == "reasoning":
            if profile == "quiet":
                return ("gemma" in name, "mellum" in name, -int(params or 0))
            return (
                "qwen" in name and not moe,
                "ornith" in name or bool(moe),
                int(params or 0),
            )
        if category == "vision":
            return ("gemma" in name, int(params or 0))
        return (int(params or 0),)

    for category in ("code-gen", "reasoning", "vision"):
        classified[category].sort(
            key=lambda model: score(model, category), reverse=True
        )
        if profile == "quiet":
            classified[category] = classified[category][:1]
    if profile == "quiet" and classified["reasoning"]:

        def _gemma_qualified(candidate):
            caps = candidate.get("capabilities", [])
            caps_ok = not caps or all(cap in caps for cap in ["thinking", "tools"])
            embedding_ok = (
                not min_reasoning_embedding
                or min_reasoning_embedding <= 0
                or candidate.get("embedding_length") is None
                or candidate["embedding_length"] >= min_reasoning_embedding
            )
            return caps_ok and embedding_ok

        gemmas = [
            m for m in classified["lightweight"] if "gemma" in m.get("name", "").lower()
        ]
        qualified = [m for m in gemmas if _gemma_qualified(m)]

        def _quiet_size_key(m):
            # Mirror _size_sort_key so sizing falls back through the name
            # tag (e.g. "gemma4-14b" where the detail lookup omits the
            # count) instead of treating an unknown size as zero.
            name_count = extract_param_count(m.get("name", ""))
            if name_count > 0:
                return name_count
            show_count = m.get("param_count")
            if show_count is not None and show_count > 0:
                return float(show_count)
            return m.get("size_gb", 0.0)

        if qualified:
            # Quiet prefers the small end: pick the smallest qualified Gemma
            # rather than only the first (largest) entry in the sorted list.
            classified["reasoning"] = [min(qualified, key=_quiet_size_key)]
