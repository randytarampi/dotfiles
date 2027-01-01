"""Conservative, non-networking provider readiness and tier selection.

This module is the shared selector used by tier_detect.sh. It never probes
the network and never treats a PATH executable, a cache filename, a key
format heuristic or an unknown preset as authenticated/qualified evidence:

* UNAVAILABLE — no configured credential or trusted receipt.
* CONFIGURED  — an explicit direct-provider credential is present; live
                authentication, entitlement and model acceptance remain UNKNOWN.
* UNKNOWN     — subscription/OAuth state or an unrecognised provider cannot be
                established offline.

Only explicit environment credentials participate in automatic selection.
OAuth CLI presence and cached files are reported UNKNOWN, not QUALIFIED.
"""

from __future__ import annotations

import argparse
import os
from typing import Optional

from provider_endpoints import mistral_preset_region_error


class ReadinessState:
    CONFIGURED = "CONFIGURED"
    UNAVAILABLE = "UNAVAILABLE"
    UNKNOWN = "UNKNOWN"
    # Retained for callers that distinguish an authenticated/qualified receipt
    # from a merely configured credential. No offline heuristic returns this.
    QUALIFIED = "QUALIFIED"


# Direct API-key provider -> environment variable. Key presence is CONFIGURED,
# never QUALIFIED; format/length heuristics are not authentication evidence.
PROVIDER_CREDENTIALS = {
    "ollama": "OLLAMA_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "mistral": "MISTRAL_API_KEY",
    "groq": "GROQ_API_KEY",
    "cloudflare": "CLOUDFLARE_API_TOKEN",
    "nvidia-nim": "NVIDIA_NIM_API_KEY",
}

# Subscription/OAuth providers require provider-specific receipt evidence; a
# cache path or CLI on PATH is not proof of entitlement/acceptance.
OAUTH_PROVIDERS = {
    "chatgpt": "chatgpt",
    "github_copilot": "github_copilot",
}


def check_api_key(provider: str, environ: Optional[dict] = None) -> str:
    """Return CONFIGURED for a non-empty direct credential, else availability."""
    env = os.environ if environ is None else environ
    env_var = PROVIDER_CREDENTIALS.get(provider)
    if env_var is None:
        return ReadinessState.UNKNOWN
    value = str(env.get(env_var, "") or "").strip()
    if not value:
        return ReadinessState.UNAVAILABLE
    return ReadinessState.CONFIGURED


def check_oauth(provider: str, environ: Optional[dict] = None) -> str:
    """OAuth cache/existence is not proof of authentication; report UNKNOWN."""
    if provider not in OAUTH_PROVIDERS:
        return ReadinessState.UNKNOWN
    # An absent cache is unavailable; a present cache is still UNKNOWN because
    # expiry, adapter acceptance and model entitlement require live/provider
    # receipts rather than filename presence. No path or environment heuristic
    # is inspected here.
    return ReadinessState.UNKNOWN


def check_provider(provider: str, environ: Optional[dict] = None) -> str:
    if provider in OAUTH_PROVIDERS:
        return check_oauth(provider, environ)
    return check_api_key(provider, environ)


def get_ready_providers(environ: Optional[dict] = None) -> list:
    """Return providers with an explicitly configured direct credential."""
    ready = []
    for provider in PROVIDER_CREDENTIALS:
        if check_api_key(provider, environ) == ReadinessState.CONFIGURED:
            ready.append(provider)
    return ready


# Existing well-defined presets only. Candidate/new presets must not appear
# here until their model IDs and variant/tool/image acceptance are shown.
PRESET_REQUIREMENTS = {
    "ollama": {"ollama"},
    "pro": {"ollama", "openai", "mistral"},
    "chatgpt": {"openai"},
    "anthropic": {"anthropic"},
    "ollama-chatgpt": {"ollama", "openai"},
    "chatgpt-anthropic": {"openai", "anthropic"},
    "ollama-chatgpt-anthropic": {"ollama", "openai", "anthropic"},
    "omo-slim-openai": {"openai"},
    "omo-slim-forty-dollars": {"openai", "anthropic"},
    "mistral": {"mistral"},
    "ollama-mistral": {"ollama", "mistral"},
    "max": {"ollama", "openai", "anthropic", "mistral"},
}

LOCAL_PRESETS = frozenset(
    {
        "local",
        "local-solo",
        "local-quiet",
        "local-loud",
    }
)


def is_preset_ready(
    preset: str,
    environ: Optional[dict] = None,
    *,
    has_local_ollama: bool = False,
    has_omlx: bool = False,
) -> bool:
    """Return True only when known preset requirements are configured."""
    if preset in LOCAL_PRESETS:
        return bool(has_local_ollama or has_omlx)
    requirements = PRESET_REQUIREMENTS.get(preset)
    if requirements is None:
        return False  # Unknown/unqualified preset is never assumed ready.
    if mistral_preset_region_error(preset, environ):
        return False
    ready = set(get_ready_providers(environ))
    return requirements.issubset(ready)


def get_tier_recommendation(
    environ: Optional[dict] = None,
    *,
    has_local_ollama: bool = False,
    has_omlx: bool = False,
) -> str:
    """Select the most capable conservative existing preset.

    Never selects an unqualified candidate preset or paid max tier. Missing
    credentials are unavailable, not a fallback to a paid route.
    """
    ready = set(get_ready_providers(environ))
    has_ollama = "ollama" in ready
    has_openai = "openai" in ready
    has_anthropic = "anthropic" in ready
    has_mistral = "mistral" in ready
    mistral_ready = not mistral_preset_region_error("mistral", environ)

    if has_ollama and has_openai and has_anthropic:
        return "ollama-chatgpt-anthropic"
    if has_ollama and has_openai and has_mistral and mistral_ready:
        return "pro"
    if has_ollama and has_openai:
        return "ollama-chatgpt"
    if has_ollama and has_mistral and not has_openai and mistral_ready:
        return "ollama-mistral"
    if has_ollama and has_anthropic:
        # No existing combined preset without OpenAI; never claim the
        # three-provider preset is ready when OpenAI is unavailable.
        return "anthropic"
    if has_ollama:
        return "ollama"
    if has_openai and has_anthropic:
        return "chatgpt-anthropic"
    if has_openai:
        return "chatgpt"
    if has_anthropic:
        return "anthropic"
    if has_mistral and mistral_ready:
        return "mistral"
    if has_local_ollama or has_omlx:
        return "local"
    return "local"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--tier", action="store_true", help="Print selected tier")
    parser.add_argument("--has-local-ollama", action="store_true")
    parser.add_argument("--has-omlx", action="store_true")
    parser.add_argument("--preset", help="Check one preset instead")
    args = parser.parse_args(argv)
    if args.preset:
        ready = is_preset_ready(
            args.preset,
            os.environ,
            has_local_ollama=args.has_local_ollama,
            has_omlx=args.has_omlx,
        )
        print("CONFIGURED" if ready else "UNAVAILABLE")
        return 0 if ready else 1
    print(
        get_tier_recommendation(
            os.environ,
            has_local_ollama=args.has_local_ollama,
            has_omlx=args.has_omlx,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
