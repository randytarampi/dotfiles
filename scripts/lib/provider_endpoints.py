"""Shared provider endpoint metadata for generated agent configurations."""

import json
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


def provider_models(provider, environ=None):
    """Return sorted model IDs from a provider's checked-in allowlist.

    Mistral entries may declare supported regions; callers inherit the
    validated canonical Mistral region, which excludes region-absent models
    such as ``mistral-large-4`` in the US.
    """
    root = Path(__file__).resolve().parents[2]
    path = root / PROVIDER_ENDPOINTS[provider]["allowlist"]
    with path.open(encoding="utf-8") as file:
        models = json.load(file).get("models", {})
    if provider == "mistral":
        region = mistral_region(environ)
        models = {
            model_id: meta
            for model_id, meta in models.items()
            if not isinstance(meta, dict)
            or not meta.get("regions")
            or region in meta["regions"]
        }
    return sorted(models)


MISTRAL_PRESET_REQUIRED_MODELS = {
    "mistral": ("mistral-large-4", "mistral-small-latest"),
    "ollama-mistral": ("mistral-large-4", "mistral-small-latest"),
    "pro": ("mistral-large-4", "mistral-small-latest"),
}


def mistral_preset_region_error(preset, environ=None):
    """Return an actionable error when a Mistral preset is unavailable."""
    required = MISTRAL_PRESET_REQUIRED_MODELS.get(preset)
    if not required:
        return None
    region = mistral_region(environ)
    available = set(provider_models("mistral", environ))
    missing = [model_id for model_id in required if model_id not in available]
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
    import os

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
    import os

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
    import os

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
