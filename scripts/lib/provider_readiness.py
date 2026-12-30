"""Non-networking provider readiness evaluator.

Evaluates provider readiness states without making network calls:
- CONFIGURED:   Credential is present and non-empty
- QUALIFIED:    Credential is present, non-empty, and matches expected format
- UNAVAILABLE:  Credential is absent or empty

Used by tier_detect.sh and configure scripts to determine which presets
can be safely activated without making network requests.

States are evaluated per-consumer because different consumers use
different auth transports (OAuth vs API key vs gateway).
"""

import os
from pathlib import Path
from typing import Optional

# Provider -> (env var, expected format check)
PROVIDER_CREDENTIALS = {
    "ollama": ("OLLAMA_API_KEY", None),  # Ollama Cloud API key
    "openai": ("OPENAI_API_KEY", lambda v: v.startswith("sk-")),
    "anthropic": ("ANTHROPIC_API_KEY", lambda v: v.startswith("sk-ant-")),
    "mistral": ("MISTRAL_API_KEY", lambda v: len(v) >= 32),
    "groq": ("GROQ_API_KEY", None),
    "cloudflare": ("CLOUDFLARE_API_TOKEN", None),
    "nvidia-nim": ("NVIDIA_NIM_API_KEY", None),
}

# OAuth providers (subscription-based, no API key needed)
OAUTH_PROVIDERS = {
    "chatgpt": "chatgpt",  # ChatGPT Plus OAuth via Codex bridge
    "github_copilot": "github_copilot",  # GitHub Copilot OAuth
}


class ReadinessState:
    CONFIGURED = "CONFIGURED"
    QUALIFIED = "QUALIFIED"
    UNAVAILABLE = "UNAVAILABLE"
    UNKNOWN = "UNKNOWN"


def check_api_key(provider: str, environ: Optional[dict] = None) -> str:
    """Check API key readiness for a provider.

    Returns CONFIGURED, QUALIFIED, or UNAVAILABLE.
    """
    env = environ or os.environ
    if provider not in PROVIDER_CREDENTIALS:
        return ReadinessState.UNKNOWN

    env_var, format_check = PROVIDER_CREDENTIALS[provider]
    value = env.get(env_var, "")

    if not value or not value.strip():
        return ReadinessState.UNAVAILABLE

    # Check format if a validator is provided
    if format_check and not format_check(value):
        return ReadinessState.CONFIGURED  # Present but format unknown

    return ReadinessState.QUALIFIED


def check_oauth(provider: str, environ: Optional[dict] = None) -> str:
    """Check OAuth subscription readiness for a provider.

    OAuth providers don't use API keys — they use device-flow tokens
    stored in cache directories. We check for cache existence.
    """
    env = environ or os.environ
    home = Path(env.get("HOME", str(Path.home())))

    cache_dirs = {
        "chatgpt": home / ".config" / "litellm" / "chatgpt" / "auth.json",
        "github_copilot": home
        / ".config"
        / "litellm"
        / "github_copilot"
        / "api-key.json",
    }

    if provider not in cache_dirs:
        return ReadinessState.UNKNOWN

    cache_path = cache_dirs[provider]
    if cache_path.exists():
        return ReadinessState.QUALIFIED

    return ReadinessState.UNAVAILABLE


def check_provider(provider: str, environ: Optional[dict] = None) -> str:
    """Check overall readiness for a provider.

    Tries OAuth first (for subscription providers), then API key.
    """
    if provider in OAUTH_PROVIDERS:
        oauth_state = check_oauth(provider, environ)
        if oauth_state == ReadinessState.QUALIFIED:
            return oauth_state

    return check_api_key(provider, environ)


def get_ready_providers(environ: Optional[dict] = None) -> list:
    """Return list of providers that are CONFIGURED or QUALIFIED."""
    ready = []
    for provider in list(PROVIDER_CREDENTIALS.keys()) + list(OAUTH_PROVIDERS.keys()):
        state = check_provider(provider, environ)
        if state in (ReadinessState.CONFIGURED, ReadinessState.QUALIFIED):
            ready.append(provider)
    return ready


def is_preset_ready(preset: str, environ: Optional[dict] = None) -> bool:
    """Check if a preset's required providers are ready.

    Preset provider requirements:
    - ollama: needs ollama
    - chatgpt: needs chatgpt (OAuth) or openai (API key)
    - anthropic: needs anthropic
    - mistral: needs mistral
    - ollama-chatgpt: needs ollama + (chatgpt or openai)
    - ollama-mistral: needs ollama + mistral
    - chatgpt-anthropic: needs (chatgpt or openai) + anthropic
    - pro: needs ollama + mistral + (chatgpt or openai)
    - max: needs all providers
    """
    env = environ or os.environ
    ready = set(get_ready_providers(env))

    requirements = {
        "ollama": {"ollama"},
        "chatgpt": ({"chatgpt"} if "chatgpt" in ready else {"openai"}),
        "anthropic": {"anthropic"},
        "mistral": {"mistral"},
        "ollama-chatgpt": {"ollama"}
        | ({"chatgpt"} if "chatgpt" in ready else {"openai"}),
        "ollama-mistral": {"ollama", "mistral"},
        "chatgpt-anthropic": ({"chatgpt"} if "chatgpt" in ready else {"openai"})
        | {"anthropic"},
        "ollama-chatgpt-anthropic": {"ollama", "anthropic"}
        | ({"chatgpt"} if "chatgpt" in ready else {"openai"}),
        "pro": {"ollama", "mistral"}
        | ({"chatgpt"} if "chatgpt" in ready else {"openai"}),
        "max": {"ollama", "mistral", "anthropic"}
        | ({"chatgpt"} if "chatgpt" in ready else {"openai"}),
    }

    if preset not in requirements:
        return True  # Unknown preset — assume ready (let caller handle)

    required = requirements[preset]
    return required.issubset(ready)


def get_tier_recommendation(environ: Optional[dict] = None) -> str:
    """Recommend the best available tier based on ready providers.

    Never recommends "max" — that requires explicit opt-in.
    Returns "local" if no cloud providers are ready.
    """
    ready = set(get_ready_providers(environ))

    has_ollama = "ollama" in ready
    has_openai = "openai" in ready or "chatgpt" in ready
    has_anthropic = "anthropic" in ready
    has_mistral = "mistral" in ready

    # Priority: pro > ollama-mistral > ollama-chatgpt > single providers > local
    if has_ollama and has_mistral and has_openai:
        return "pro"
    if has_ollama and has_mistral:
        return "ollama-mistral"
    if has_ollama and has_openai:
        return "ollama-chatgpt"
    if has_ollama and has_anthropic:
        return "ollama-chatgpt-anthropic"
    if has_mistral:
        return "mistral"
    if has_openai:
        return "chatgpt"
    if has_anthropic:
        return "anthropic"
    if has_ollama:
        return "ollama"

    return "local"


if __name__ == "__main__":
    # CLI for testing
    import sys

    if len(sys.argv) > 1:
        provider = sys.argv[1]
        state = check_provider(provider)
        print(f"{provider}: {state}")
    else:
        print("Ready providers:", get_ready_providers())
        print("Recommended tier:", get_tier_recommendation())
