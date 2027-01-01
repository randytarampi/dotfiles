"""Shared tier registry access layer.

Treats configs/opencode/oh-my-opencode-slim.json ``presets`` as the canonical
tier -> role -> model registry.  Consumers use this module to resolve local
model placeholders consistently.
"""

import json
import fnmatch
import os
from typing import Any, Dict, List, Optional, Union

import logger

PROFILE_NAMES = frozenset({"quiet", "balanced", "loud"})

# Presets whose effective consumer policy is Ollama Cloud only.  Keep this
# classification centralized so generated OpenCode configs and voice wiring
# cannot drift apart when a preset is renamed or added.
OLLAMA_CLOUD_ONLY_PRESETS = frozenset({"ollama"})
PRO_MIXED_PRESETS = frozenset({"pro"})
MAX_MIXED_PRESETS = frozenset({"max"})
OLLAMA_CLOUD_VOICE_PRESETS = frozenset({"pro", "max", "ollama"})


def is_ollama_cloud_only_preset(tier: str) -> bool:
    """Return True for presets that isolate OpenAI/Anthropic/Mistral/local."""
    return tier in OLLAMA_CLOUD_ONLY_PRESETS


def is_pro_mixed_preset(tier: str) -> bool:
    """Return True for the Ollama Cloud + OpenAI + Mistral pro preset."""
    return tier in PRO_MIXED_PRESETS


def is_max_mixed_preset(tier: str) -> bool:
    """Return True for the four-provider max preset."""
    return tier in MAX_MIXED_PRESETS


def excludes_local_ollama(tier: str) -> bool:
    """Return True when a cloud preset must not register the local daemon."""
    return (
        tier in OLLAMA_CLOUD_ONLY_PRESETS
        or tier in PRO_MIXED_PRESETS
        or tier in MAX_MIXED_PRESETS
        or tier == "chatgpt"
    )


def uses_ollama_cloud_voice(tier: str) -> bool:
    """Return True for tiers whose voice cleanup uses the Ollama Cloud route."""
    return tier in OLLAMA_CLOUD_VOICE_PRESETS


def get_profile_name(registry: Dict, tier: str) -> Optional[str]:
    """Return a supported resolution profile for a tier, if configured."""
    tier_config = registry.get("_tiers", {}).get(tier, {})
    profile = tier_config.get("profile") if isinstance(tier_config, dict) else None
    name = profile.get("name") if isinstance(profile, dict) else None
    return name if name in PROFILE_NAMES else None


def load_registry(slim_path: Optional[str] = None) -> Dict[str, Any]:
    """Load and validate the registry.

    This performs file I/O; ``classify_models_for_preset`` may also invoke
    subprocesses through ``tier_resolve``.
    """
    if slim_path is None:
        slim_path = os.path.abspath(
            os.path.join(
                os.path.dirname(__file__),
                "..",
                "..",
                "configs",
                "opencode",
                "oh-my-opencode-slim.json",
            )
        )
    with open(slim_path, "r", encoding="utf-8") as config_file:
        registry = json.load(config_file)
    for warning in validate_registry(registry):
        logger.warning(warning)
    return registry


def get_preset(registry: Dict, tier: str) -> Dict[str, Any]:
    return registry["presets"][tier]


def collect_placeholder_categories(value: Optional[str]) -> Optional[str]:
    if isinstance(value, str) and value.startswith("_local:"):
        return value[len("_local:") :]
    return None


def uses_local_placeholders(registry: Dict, tier: str) -> bool:
    return bool(get_preset_placeholder_categories(registry, tier))


def get_preset_placeholder_categories(registry: Dict, tier: str) -> set:
    categories = set()
    for role_config in get_preset(registry, tier).values():
        if isinstance(role_config, dict):
            category = collect_placeholder_categories(role_config.get("model"))
            if category:
                categories.add(category)
    return categories


def classify_models_for_preset(
    models: List[Union[str, Dict[str, Any]]],
    registry: Dict,
    tier: str,
    min_reasoning_embedding: int = 0,
    profile: Optional[str] = None,
    evidence_mode: str = "off",
    classification_report: Optional[Dict[str, Any]] = None,
) -> Dict[str, str]:
    from tier_resolve import resolve_roles_from_list

    return resolve_roles_from_list(
        models,
        min_reasoning_embedding=min_reasoning_embedding,
        moe_codegen_reuse=uses_local_placeholders(registry, tier),
        profile=profile,
        evidence_mode=evidence_mode,
        classification_report=classification_report,
    )


def apply_placeholder_overrides(
    category_models: Dict[str, str], overrides: List[str]
) -> None:
    """Apply category overrides in place; callers rely on this mutation."""
    for override in overrides or []:
        if "=" not in override:
            raise ValueError(
                f"Malformed placeholder override {override!r}; expected category=model"
            )
        category, model = override.split("=", 1)
        if not category or not model:
            raise ValueError(
                f"Malformed placeholder override {override!r}; expected category=model"
            )
        if category not in category_models:
            logger.warning("Unknown placeholder category override: %s", category)
        category_models[category] = model


def _parse_role_override(override: str):
    if "=" not in override:
        raise ValueError(
            f"Malformed role override {override!r}; expected role=model or role@pattern=model"
        )
    selector, model = override.split("=", 1)
    scoped = "@" in selector
    role, pattern = selector.split("@", 1) if scoped else (selector, None)
    if not role or not model or (scoped and not pattern):
        raise ValueError(
            f"Malformed role override {override!r}; expected role=model or role@pattern=model"
        )
    return role, pattern, model


def filter_role_overrides(overrides: Optional[List[str]], tier: str) -> List[str]:
    """Keep unscoped overrides and those scoped to the requested tier."""
    canonical_tier = tier
    filtered = []
    for override in overrides or []:
        _, pattern, _ = _parse_role_override(override)
        if pattern is None or fnmatch.fnmatchcase(canonical_tier, pattern):
            filtered.append(override)
    return filtered


def effective_role_overrides(
    overrides: Optional[List[str]], requested_tier: str
) -> List[str]:
    """Select overrides by the user's tier, then strip consumed scopes.

    A downstream consumer may materialize a *different* fallback preset.
    Re-evaluating @patterns against that fallback would invert the selection,
    so return ordinary role=model overrides after checking the requested tier.
    """
    return [
        f"{role}={model}"
        for override in filter_role_overrides(overrides, requested_tier)
        for role, _, model in [_parse_role_override(override)]
    ]


def materialize_role_models(
    registry: Dict,
    tier: str,
    category_models: Dict[str, str],
    role_overrides: Optional[List[str]] = None,
    servable_routes: Optional[set] = None,
    qualified_categories: Optional[Dict[str, List[str]]] = None,
    protected_categories: Optional[set] = None,
    reuse_local_overrides: bool = False,
) -> Dict[str, str]:
    """Resolve every role of one preset to a model reference.

    ``servable_routes`` turns explicit local overrides into *hints*: a hint that
    names a canonical checkpoint now served under an alias is promoted in its
    resolved form, while a hint that is not servable is logged and dropped so
    the resolved model stays in place.

    A hint is subject to that treatment whenever it targets a ``_local:``
    placeholder **or** names a local engine (``omlx/``, ``ollama/``). A cloud
    preset's concrete role — ``ollama-chatgpt.observer``, say — is not a placeholder,
    but a local override on it still has to resolve to the served alias, or the
    canonical spelling reaches the deployed configuration. Cloud overrides, and
    callers without a discovery pool (offline or non-local paths), keep the
    previous blind-override behaviour.
    """
    from local_engines import is_local_provider_ref
    from tier_resolve import resolve_local_hint

    if (
        reuse_local_overrides
        and qualified_categories
        and servable_routes
        and uses_local_placeholders(registry, tier)
    ):
        expanded = dict(category_models)
        protected = set(protected_categories or ())
        preset_categories = {
            category
            for role_config in get_preset(registry, tier).values()
            if isinstance(role_config, dict)
            for category in [collect_placeholder_categories(role_config.get("model"))]
            if category
        }
        for override in filter_role_overrides(role_overrides or [], tier):
            _, _, model = _parse_role_override(override)
            if not is_local_provider_ref(model):
                continue
            resolved = resolve_local_hint(model, servable_routes)
            if not resolved:
                continue
            categories = [
                category
                for category in qualified_categories.get(resolved, ())
                if category in preset_categories and category not in protected
            ]
            if not categories:
                continue
            for category in categories:
                expanded[category] = resolved
            logger.info(
                "Local override %s anchors categories: %s",
                resolved,
                ", ".join(sorted(categories)),
            )
        category_models = expanded

    role_models = {}
    preset_roles = {}
    for role, role_config in get_preset(registry, tier).items():
        if not isinstance(role_config, dict) or "model" not in role_config:
            continue
        preset_roles[role] = collect_placeholder_categories(role_config["model"])
        model_ref = role_config["model"]
        category = preset_roles[role]
        if category:
            role_models[role] = category_models.get(category)
        else:
            role_models[role] = model_ref
    for override in filter_role_overrides(role_overrides, tier):
        role, _, model = _parse_role_override(override)
        if role not in role_models:
            logger.warning("Unknown role override: %s", role)
            role_models[role] = model
            continue
        category = preset_roles.get(role)
        remote_override = "/" in model and not is_local_provider_ref(model)
        local_hint = (
            servable_routes is not None
            and not remote_override
            and (category is not None or is_local_provider_ref(model))
        )
        if local_hint:
            resolved_hint = resolve_local_hint(model, servable_routes)
            if resolved_hint:
                role_models[role] = resolved_hint
            else:
                logger.warning(
                    "Local role override %s=%s is not servable; keeping %s",
                    role,
                    model,
                    (
                        f"the ranked {category} winner {role_models.get(role)}"
                        if category
                        else f"the resolved source model {role_models.get(role)}"
                    ),
                )
            continue
        role_models[role] = model
    return role_models


LOCAL_CHAIN_LENGTH = 3


def _service_kind(model_type):
    if model_type in {"embedding", "embeddings"}:
        return "embedding"
    if model_type in {"reranker", "rerank", "reranking"}:
        return "reranker"
    if model_type == "decision":
        return "decision"
    return None


def _group_service_routes(models):
    grouped = {}
    for model in models or []:
        if not isinstance(model, dict):
            continue
        kind = _service_kind(str(model.get("model_type") or "").lower())
        name = model.get("name")
        provider = model.get("provider", "ollama")
        if kind and isinstance(name, str) and name:
            grouped.setdefault(kind, set()).add(f"{provider}/{name}")
    return grouped


def _ordered_service(values, modality):
    from ai_models import ordered_by_modality_preference

    return ordered_by_modality_preference(sorted(values or ()), modality)


def service_assignment_summary(models, candidate_pools=None, speech_services=None):
    """Summarize non-chat local service assignments for operator logs.

    Chat roles are logged separately. This covers the remaining classified
    families: audio-input chat candidates, speech services, embeddings,
    rerankers and decision models. It is read-only and never changes routing.
    """
    grouped = _group_service_routes(models)
    pools = candidate_pools or {}
    speech = speech_services or {}
    summary = {
        "audio_input": sorted(pools.get("audio") or []),
        "stt": _ordered_service(speech.get("stt"), "audio_stt"),
        "tts": _ordered_service(speech.get("tts"), "audio_tts"),
        "sts": sorted(speech.get("sts") or []),
        "embedding": _ordered_service(grouped.get("embedding"), "embedding"),
        "reranker": _ordered_service(grouped.get("reranker"), "reranker"),
        "decision": _ordered_service(grouped.get("decision"), "decision"),
    }
    return {key: value for key, value in summary.items() if value}


def _role_chain(primary, category, category_pools, servable_routes):
    if not category or not isinstance(primary, str) or not primary:
        return primary
    chain = [primary]
    for candidate in category_pools.get(category) or []:
        if len(chain) >= LOCAL_CHAIN_LENGTH:
            break
        if candidate in chain:
            continue
        if servable_routes is not None and candidate not in servable_routes:
            continue
        chain.append(candidate)
    return chain if len(chain) > 1 else primary


def build_role_model_chains(
    registry: Dict,
    tier: str,
    category_pools: Dict[str, List[str]],
    category_models: Dict[str, str],
    role_overrides: Optional[List[str]] = None,
    servable_routes: Optional[set] = None,
    qualified_categories: Optional[Dict[str, List[str]]] = None,
    protected_categories: Optional[set] = None,
    reuse_local_overrides: bool = False,
) -> Dict[str, Any]:
    """Return ``{role: model-or-chain}`` for one local preset.

    Each role keeps its resolved primary at the head of an ordered ``model``
    array and is followed by the next-ranked qualified models of the same
    category (at most :data:`LOCAL_CHAIN_LENGTH`, best first) so OMO-Slim
    advances at runtime when the preferred model fails or its drive is
    unmounted. A role with a single servable candidate keeps the historical
    plain-string value: an array of one cannot advance, and downstream
    consumers already understand strings.
    """
    role_models = materialize_role_models(
        registry,
        tier,
        category_models,
        role_overrides,
        servable_routes=servable_routes,
        qualified_categories=qualified_categories,
        protected_categories=protected_categories,
        reuse_local_overrides=reuse_local_overrides,
    )
    preset = get_preset(registry, tier)
    chains = {}
    for role, primary in role_models.items():
        role_config = preset.get(role)
        category = (
            collect_placeholder_categories(role_config.get("model"))
            if isinstance(role_config, dict)
            else None
        )
        chains[role] = _role_chain(primary, category, category_pools, servable_routes)
    return chains


def validate_registry(registry: Dict) -> List[str]:
    warnings = []
    preset_keys = set(registry.get("presets", {}))
    tier_keys = set(registry.get("_tiers", {}))
    if preset_keys != tier_keys:
        warnings.append(
            "presets and _tiers tier keys differ: "
            f"presets-only={sorted(preset_keys - tier_keys)}, "
            f"_tiers-only={sorted(tier_keys - preset_keys)}"
        )
    for tier, tier_config in registry.get("_tiers", {}).items():
        if not isinstance(tier_config, dict) or "profile" not in tier_config:
            continue
        profile = tier_config.get("profile")
        name = profile.get("name") if isinstance(profile, dict) else None
        if name not in PROFILE_NAMES:
            warnings.append(f"tier {tier!r} has unknown profile name: {name!r}")
        if tier not in registry.get(
            "presets", {}
        ) or not get_preset_placeholder_categories(registry, tier):
            warnings.append(f"tier {tier!r} has a profile but no _local: placeholders")
    return warnings
