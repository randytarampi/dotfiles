"""Shared provider endpoint metadata for generated agent configurations."""

import copy
import json
import os
import re
from pathlib import Path

POOLSIDE_ROUTED_MODEL_ID = "poolside/laguna-s-2.1"
POOLSIDE_ROUTED_CONTEXT = 262112
POOLSIDE_ROUTED_OUTPUT = 32768
POOLSIDE_ROUTED_MODEL_INFO = {
    "max_input_tokens": 262144,
    "max_output_tokens": POOLSIDE_ROUTED_OUTPUT,
}


def conservative_limit(existing, ceiling):
    """Cap a positive numeric configured limit without widening it."""
    if (
        isinstance(existing, (int, float))
        and not isinstance(existing, bool)
        and existing > 0
    ):
        return min(existing, ceiling)
    return ceiling


PROVIDER_ENDPOINTS = {
    "google": {
        "baseUrl": "https://generativelanguage.googleapis.com/v1beta/openai",
        "api": "openai-completions",
        "apiKeyEnv": "GEMINI_API_KEY",
        "allowlist": "configs/opencode/google-models.json",
    },
    "openrouter": {
        "baseUrl": "https://openrouter.ai/api/v1",
        "api": "openai-completions",
        "apiKeyEnv": "OPENROUTER_API_KEY",
        "allowlist": "configs/opencode/openrouter-models.json",
    },
    "opencode": {
        "baseUrl": "https://opencode.ai/zen/v1",
        "api": "openai-completions",
        "apiKeyEnv": "OPENCODE_API_KEY",
        "allowlist": "configs/opencode/opencode-models.json",
    },
    "cerebras": {
        "baseUrl": "https://api.cerebras.ai/v1",
        "apiKeyEnv": "CEREBRAS_API_KEY",
    },
    "cohere": {
        "baseUrl": "https://api.cohere.ai",
        "apiKeyEnv": "COHERE_API_KEY",
    },
    "poolside": {
        "baseUrl": "https://inference.poolside.ai/v1",
        "apiKeyEnv": "POOLSIDE_API_KEY",
    },
    "huggingface": {
        "baseUrl": "https://router.huggingface.co",
        "apiKeyEnv": "HF_TOKEN",
    },
    "groq": {
        "baseUrl": "https://api.groq.com/openai/v1",
        "api": "openai-completions",
        "apiKeyEnv": "GROQ_API_KEY",
        "allowlist": "configs/opencode/groq-models.json",
    },
    "mistral": {
        "baseUrl": "https://api.mistral.ai/v1",
        "api": "openai-completions",
        "apiKeyEnv": "MISTRAL_API_KEY",
        "allowlist": "configs/opencode/mistral-models.json",
    },
    "cloudflare": {
        "baseUrl": None,  # Account-specific; see provider_base_url().
        "api": "openai-completions",
        "apiKeyEnv": "CLOUDFLARE_API_TOKEN",
        "allowlist": "configs/opencode/cloudflare-models.json",
    },
    "nvidia-nim": {
        "baseUrl": "https://integrate.api.nvidia.com/v1",
        "api": "openai-completions",
        "apiKeyEnv": "NVIDIA_NIM_API_KEY",
        "allowlist": "configs/opencode/nvidia-nim-models.json",
    },
}


NONSTANDARD_DATA_POLICY_ENV = "DOTFILES_ALLOW_NONSTANDARD_DATA_POLICY_MODELS"
# Provider-agnostic policy classes. Allowlist model metadata may declare
# "data_policy": "<class>" (standard by default); a class requires its
# corresponding operator opt-in and is excluded otherwise. Add future classes
# here so presets and provider filters inherit the same gating.
DATA_POLICY_ENV_FLAGS = {"nonstandard": NONSTANDARD_DATA_POLICY_ENV}
POLICY_BALANCED_PRESETS = ("pro", "max")


def env_truthy(value):
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def allows_nonstandard_data_policy(environ=None):
    """Return whether nonstandard-data-policy models are explicitly allowed."""

    env = os.environ if environ is None else environ
    return env_truthy(env.get(NONSTANDARD_DATA_POLICY_ENV, ""))


def model_policy_allowed(meta, environ=None):
    """Return whether a model's declared data-policy class is allowed."""

    env = os.environ if environ is None else environ
    policy = (
        str((meta or {}).get("data_policy", "standard") or "standard").strip().lower()
    )
    if policy in {"", "standard"}:
        return True
    flag = DATA_POLICY_ENV_FLAGS.get(policy)
    if flag is None:
        return False
    return env_truthy(env.get(flag, ""))


def _allowlist_models(provider):
    root = Path(__file__).resolve().parents[2]
    path = root / PROVIDER_ENDPOINTS[provider]["allowlist"]
    with path.open(encoding="utf-8") as file:
        return json.load(file).get("models", {})


def provider_models(provider, environ=None):
    """Return sorted model IDs from a provider's checked-in allowlist.

    Mistral entries may declare supported regions; callers inherit the
    validated canonical Mistral region, which excludes region-absent models
    such as ``mistral-large-4`` in the US. Any provider's entries may declare
    a nonstandard ``data_policy`` class; such models stay excluded unless the
    matching opt-in environment flag is set.
    """
    models = _allowlist_models(provider)
    if provider == "mistral":
        region = mistral_region(environ)
        models = {
            model_id: meta
            for model_id, meta in models.items()
            if not isinstance(meta, dict)
            or not meta.get("regions")
            or region in meta["regions"]
        }
    models = {
        model_id: meta
        for model_id, meta in models.items()
        if model_policy_allowed(meta, environ)
    }
    return sorted(models)


def _model_ref_metadata(ref):
    if not isinstance(ref, str) or "/" not in ref:
        return None
    provider, model_id = ref.split("/", 1)
    if provider in PROVIDER_ENDPOINTS and "allowlist" in PROVIDER_ENDPOINTS[provider]:
        models = _allowlist_models(provider)
    else:
        root = Path(__file__).resolve().parents[2]
        path = root / "configs" / "opencode" / f"{provider}-models.json"
        if not path.is_file():
            return None
        try:
            models = json.loads(path.read_text(encoding="utf-8")).get("models", {})
        except (OSError, json.JSONDecodeError):
            return None
    meta = models.get(model_id)
    return meta if isinstance(meta, dict) else None


def model_ref_policy_allowed(ref, environ=None):
    """Return whether a provider/model ref's policy and region are allowed."""
    if not isinstance(ref, str) or "/" not in ref:
        return True
    provider, model_id = ref.split("/", 1)
    if provider == "mistral" and _model_ref_metadata(ref) is not None:
        return model_id in provider_models("mistral", environ)
    meta = _model_ref_metadata(ref)
    if meta is None:
        return True
    return model_policy_allowed(meta, environ)


def model_ref_is_nonstandard(ref):
    meta = _model_ref_metadata(ref)
    if not isinstance(meta, dict):
        return False
    policy = str(meta.get("data_policy", "standard") or "standard").strip().lower()
    return policy not in {"", "standard"}


def filter_allowlist_models(provider, models, environ=None):
    """Filter an allowlist model map through region and data-policy metadata."""
    if provider == "mistral":
        available = set(provider_models("mistral", environ))
        return {mid: meta for mid, meta in models.items() if mid in available}
    if not isinstance(models, dict):
        return models
    root = Path(__file__).resolve().parents[2]
    path = root / "configs" / "opencode" / f"{provider}-models.json"
    meta_map = {}
    if path.is_file():
        try:
            meta_map = json.loads(path.read_text(encoding="utf-8")).get("models", {})
        except (OSError, json.JSONDecodeError):
            meta_map = {}
    return {
        mid: meta
        for mid, meta in models.items()
        if model_policy_allowed(meta_map.get(mid, meta), environ)
    }


def filter_allowed_model_refs(refs, environ=None):
    return {
        ref: value
        for ref, value in refs.items()
        if model_ref_policy_allowed(ref, environ)
    }


def policy_model_replacements(environ=None):
    """Return allowed policy-variant replacements keyed by canonical ref.

    Allowlist metadata may declare ``data_policy`` and ``replaces`` (same
    provider). A replacement is offered only when the replacement model is
    currently available and its policy is allowed; otherwise the standard
    model remains in use.
    """
    replacements = {}
    for provider in sorted(PROVIDER_ENDPOINTS):
        if "allowlist" not in PROVIDER_ENDPOINTS[provider]:
            continue
        available = set(provider_models(provider, environ))
        models = _allowlist_models(provider)
        for model_id in sorted(models):
            meta = models.get(model_id)
            if not isinstance(meta, dict):
                continue
            replaced = meta.get("replaces")
            if not isinstance(replaced, str) or not replaced:
                continue
            if model_id not in available:
                continue
            standard_ref = f"{provider}/{replaced}"
            candidate = {
                "model": f"{provider}/{model_id}",
                "variant_map": (
                    meta.get("variant_map")
                    if isinstance(meta.get("variant_map"), dict)
                    else {}
                ),
            }
            replacements.setdefault(standard_ref, candidate)
    return replacements


def _rewrite_policy_entry(entry, replacements):
    if not isinstance(entry, dict):
        return
    model = entry.get("model")
    replacement = replacements.get(model) if isinstance(model, str) else None
    if not replacement:
        return
    entry["model"] = replacement["model"]
    variant = entry.get("variant")
    variant_map = replacement.get("variant_map") or {}
    if isinstance(variant, str) and variant in variant_map:
        entry["variant"] = variant_map[variant]


def _rewrite_policy_section(section, replacements):
    def _walk(value):
        if isinstance(value, dict):
            _rewrite_policy_entry(value, replacements)
            for nested in value.values():
                _walk(nested)
        elif isinstance(value, list):
            for index, item in enumerate(value):
                if isinstance(item, str) and item in replacements:
                    value[index] = replacements[item]["model"]
                else:
                    _walk(item)

    _walk(section)


def apply_policy_preset_balance(
    registry, environ=None, presets=POLICY_BALANCED_PRESETS
):
    """Rebalance pro/max role, council and fallback refs to allowed variants.

    Uses only allowlist-declared policy replacements and availability. When no
    replacement is available (flag off, region absent, or model not listed) the
    registry is returned unchanged so generated configurations omit those
    models entirely. Generic across providers and future policy classes.
    """

    replacements = policy_model_replacements(environ)
    if not replacements:
        return registry
    result = copy.deepcopy(registry)
    for preset_name in presets:
        preset = result.get("presets", {}).get(preset_name)
        if isinstance(preset, dict):
            _rewrite_policy_section(preset, replacements)
        tier = result.get("_tiers", {}).get(preset_name)
        if isinstance(tier, dict):
            _rewrite_policy_section(tier, replacements)
        top_council = result.get("council", {}).get("presets", {})
        if isinstance(top_council, dict):
            _rewrite_policy_section(top_council.get(preset_name), replacements)
    return result


MISTRAL_PRESET_REQUIRED_MODELS = {
    "mistral": ("mistral-large-4", "mistral-small-latest"),
    "ollama-mistral": ("mistral-large-4", "mistral-small-latest"),
    "pro": ("mistral-large-4", "mistral-small-latest"),
    "max": ("mistral-large-4", "mistral-small-latest"),
}

ISOLATED_PRESET_PROVIDERS = {
    "mistral": frozenset({"mistral"}),
    "ollama-mistral": frozenset({"mistral", "ollama-cloud"}),
    "pro": frozenset({"mistral", "ollama-cloud", "openai"}),
    "max": frozenset({"mistral", "ollama-cloud", "openai", "anthropic"}),
    "ollama": frozenset({"ollama-cloud"}),
}


def mistral_preset_region_error(preset, environ=None):
    """Return an actionable error when a Mistral preset is unavailable."""
    required = MISTRAL_PRESET_REQUIRED_MODELS.get(preset)
    if not required:
        return None
    region = mistral_region(environ)
    available = set(provider_models("mistral", environ))
    replacements = policy_model_replacements(environ)
    missing = []
    for model_id in required:
        if model_id in available:
            continue
        replacement = replacements.get(f"mistral/{model_id}")
        if replacement:
            replacement_id = replacement["model"].split("/", 1)[-1]
            if replacement_id in available:
                continue
        missing.append(model_id)
    if missing:
        return (
            f"Preset '{preset}' requires {', '.join(missing)}, unavailable in "
            f"DOTFILES_MISTRAL_REGION={region}; use DOTFILES_MISTRAL_REGION=global|eu "
            "or select a preset that does not require those models"
        )
    return None


OPTIONAL_INFERENCE_PROVIDERS = ("groq", "mistral", "cloudflare", "nvidia-nim")

# Canonical Mistral data-region origins. EU/US regional pricing uplift (if
# billed) is informational only; no price calculation consumes it yet.
MISTRAL_REGION_BASE_URLS = {
    "global": "https://api.mistral.ai/v1",
    "eu": "https://api.eu.mistral.ai/v1",
    "us": "https://api.us.mistral.ai/v1",
}


def mistral_region(environ=None):
    """Return the validated canonical Mistral region with a global default."""

    env = os.environ if environ is None else environ
    raw = str(env.get("DOTFILES_MISTRAL_REGION", "global") or "global")
    region = raw.strip().lower() or "global"
    if region not in MISTRAL_REGION_BASE_URLS:
        allowed = ", ".join(sorted(MISTRAL_REGION_BASE_URLS))
        raise ValueError(
            f"DOTFILES_MISTRAL_REGION={raw!r} is invalid; expected one of: {allowed}"
        )
    return region


def mistral_base_url(environ=None):
    """Return the canonical endpoint URL for the validated Mistral region."""
    return MISTRAL_REGION_BASE_URLS[mistral_region(environ)]


def provider_base_url(provider, environ=None):
    """Resolve only trusted provider origins; never interpolate an arbitrary host."""

    spec = PROVIDER_ENDPOINTS[provider]
    env = os.environ if environ is None else environ
    if provider == "mistral":
        return mistral_base_url(env)
    if provider != "cloudflare":
        return spec["baseUrl"]
    account = str(env.get("CLOUDFLARE_ACCOUNT_ID", "")).strip()
    if not account:
        return None
    if not re.fullmatch(r"[a-fA-F0-9]{32}", account):
        raise ValueError("CLOUDFLARE_ACCOUNT_ID must be a 32-character hex ID")
    return "https://api.cloudflare.com/client/v4/accounts/" f"{account}/ai/v1"


def selected_optional_providers(environ=None, *, preset=None):
    """Return explicitly selected, credentialed optional provider routes.

    Missing credentials are absent, not a deployment error. A malformed
    selection or Cloudflare account ID is an explicit configuration error.
    First-class Mistral presets include their Mistral route when selected;
    unrelated presets require explicit opt-in through the selector.
    """

    env = os.environ if environ is None else environ
    selected = str(env.get("DOTFILES_OPTIONAL_INFERENCE_PROVIDERS", "")).strip()
    if selected:
        names = [item.strip() for item in selected.split(",")]
    else:
        names = []
    if any(name not in OPTIONAL_INFERENCE_PROVIDERS for name in names):
        raise ValueError("unknown optional inference provider in selection")
    if len(set(names)) != len(names):
        raise ValueError("duplicate optional inference provider in selection")
    if (
        preset in MISTRAL_PRESET_REQUIRED_MODELS
        and str(env.get("MISTRAL_API_KEY", "")).strip()
        and "mistral" not in names
    ):
        names.append("mistral")
    result = {}
    for name in names:
        spec = PROVIDER_ENDPOINTS[name]
        # Validate fail-closed options such as the Mistral region before any
        # caller can write a config or silently use the global origin.
        url = provider_base_url(name, env)
        if not str(env.get(spec["apiKeyEnv"], "")).strip():
            continue
        if url is None:
            continue
        result[name] = url
    return result
