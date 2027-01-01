"""Pure LiteLLM proxy configuration generation from dotfiles registries."""

from __future__ import annotations

import json
import copy
import math
import logging
import os
import plistlib
import re
import stat
import time
import tempfile
from datetime import datetime, timedelta, timezone
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import constants
from constants import (
    get_meridian_base_url,
    get_ollama_local_base_url,
    is_meridian_configured,
)
from discover_models import list_cloud_ollama_models
from ai_models import (
    is_known_unqualified_tts,
    is_specialized_model_name,
    preferred_modality_replacements,
)
from local_engines import (
    active_engines,
    engine_equivalent_names,
    iter_engine_models,
    iter_engine_models_strict,
    local_endpoint_for,
    _ollama_metadata,
)
from provider_endpoints import (
    POOLSIDE_ROUTED_MODEL_ID,
    POOLSIDE_ROUTED_MODEL_INFO,
    PROVIDER_ENDPOINTS,
    conservative_limit,
    selected_optional_providers,
    provider_models,
)
from litellm_routing import routing_entries_are_safe
from litellm_aliases import (  # noqa: E402 -- lib sibling import.
    canonical_allowlist_key,
    canonical_served_bridge_target,
)
from model_catalogues import open_same_origin

import models_dev  # noqa: E402 -- lib sibling import.

# Fetch seam for the models.dev rate index; tests stub this module attribute.
_MODELS_DEV_FETCH = models_dev.fetch_models_dev

logger = logging.getLogger(__name__)

FREE_ROUTE_OWNER_EXCEPTIONS = {
    "opencode/big-pickle": {
        "approved": "2026-10-27",
        "reason": "Owner-authorized always-free exception",
        "host": "opencode",
    }
}


def classify_free_route(model_id, host, route_source, role):
    """Pure route-level classifier; catalogue metadata is not billing enforcement."""
    model_id = str(model_id)
    host = str(host or "unknown").lower()
    exception = FREE_ROUTE_OWNER_EXCEPTIONS.get(model_id)
    if exception and host == exception["host"]:
        reason = "owner exception (2026-10-27)"
        classification = "free-classified"
    elif "free" in model_id.lower():
        reason = "model ID contains 'free'"
        classification = "free-classified"
    elif host == "cohere" and model_id.lower().startswith(("cohere/", "cohere_chat/")):
        reason = "Cohere server of record"
        classification = "free-classified"
    elif host == "poolside" and model_id.lower().startswith("poolside/"):
        reason = "Poolside server of record"
        classification = "free-classified"
    else:
        reason = "route does not meet the free-classification policy"
        classification = "known-unqualified"
    return {
        "model_id": model_id,
        "upstream_host": host,
        "route_source": str(route_source or "unknown"),
        "effective_role": str(role or "unknown"),
        "classification": classification,
        "classification_reason": reason,
    }


OPENAI_SERVICE_LANES_ENV = "DOTFILES_USE_OPENAI_SERVICE_LANES"
LITELLM_SETUP_GATE = "DOTFILES_RUN_LITELLM_SETUP=1"
OPENAI_SERVICE_LANE_MODELS = {
    "gpt-6.2-sol",
    "gpt-6.2-astra",
    "gpt-6.3-astra",
    "gpt-6-luna",
}
# 18 November 2026: these two new OpenAI families have authoritative prices
# including their cache-retention and long-context variants.
GPT62_OFFICIAL_PRICE_BASES = ("gpt-6.2-sol", "gpt-6.2-astra", "gpt-6.3-astra")
# 6 December 2026: the Fable 5.2 one-hour cache-write rate is official and is
# absent from current models.dev snapshots. Treat the checked-in row as
# authoritative for direct Anthropic and Meridian gateways.
ANTHROPIC_OFFICIAL_PRICE_BASES = ("claude-fable-5-2",)


def _scaled_openai_lane_info(standard, lane):
    """Clone and scale priced fields without changing limits or protocol metadata."""
    result = dict(standard or {})
    multiplier = 0.5 if lane == "flex" else 2.0
    rate_keys = (
        "input_cost_per_token",
        "output_cost_per_token",
        "cache_read_input_token_cost",
        "cache_creation_input_token_cost",
        "input_cost_per_token_above_272k_tokens",
        "output_cost_per_token_above_272k_tokens",
        "cache_read_input_token_cost_above_272k_tokens",
        "cache_creation_input_token_cost_above_272k_tokens",
    )
    for key in rate_keys:
        value = result.get(key)
        if isinstance(value, (int, float)):
            result[key] = value * multiplier
    return result


OPENROUTER_FREE_TWINS_ENV = "DOTFILES_LITELLM_INCLUDE_OPENROUTER_FREE_TWINS"

# Cloud providers whose live /v1/models catalogue the generator enumerates
# into the model list. Non-enumerable providers (openai keyless, opencode
# 403) keep their single curated default alias instead.
LIVE_CATALOGUE_PROVIDERS = (
    "google",
    "openrouter",
    "ollama-cloud",
    "cerebras",
    "cohere",
    "poolside",
    "huggingface",
    "openai",
)
last_generation_notes = []
COHERE_CATALOGUE_MAX_PAGES = 20
GOOGLE_CATALOGUE_MAX_PAGES = 10

# Upstream per-id pricing captured during catalogue fetches (id →
# (prompt, completion) USD/token strings). The emission loop turns OpenRouter
# pricing strings into model_info cost rates; other providers stay unpriced.
_LIVE_CATALOGUE_PRICES: dict[str, dict[str, tuple[str, str]]] = {}

# Lazy snapshot of the installed LiteLLM bundled cost map. Reading the same
# file the upstream service uses keeps custom rates authoritative rather than
# invented; a missing map leaves rows honestly unpriced.
BUILTIN_COST_MAP: dict = {}
_BUILTIN_COST_MAP_LOADED = False


def _builtin_cost_map(environ=None):
    """Load cost rates once per process.

    The checked-in snapshot (configs/litellm/model-rates.json) wins: it covers
    wire families the installed package's bundled backup file lacks (claude-*
    entries are absent there). The installed file is the fallback so the rest
    of the map (gemini, gpt, …) prices without snapshotting everything. A
    missing map leaves rows honestly unpriced.
    """
    global BUILTIN_COST_MAP, _BUILTIN_COST_MAP_LOADED
    if _BUILTIN_COST_MAP_LOADED:
        return BUILTIN_COST_MAP
    _BUILTIN_COST_MAP_LOADED = True
    snapshot_path = (
        Path(__file__).resolve().parents[2] / "configs/litellm/model-rates.json"
    )
    try:
        snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
        if isinstance(snapshot, dict) and isinstance(snapshot.get("models"), dict):
            BUILTIN_COST_MAP = {
                str(key): value
                for key, value in snapshot["models"].items()
                if isinstance(value, dict)
            }
    except (OSError, json.JSONDecodeError):
        pass
    root = os.environ.get(
        "LITELLM_ROOT", str(Path("~/.local/share/litellm").expanduser())
    )
    matches = sorted(
        Path(root).glob(
            "venv/lib/python3*/site-packages/litellm/"
            "model_prices_and_context_window_backup.json"
        )
    )
    if matches:
        try:
            data = json.loads(matches[0].read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = None
        if isinstance(data, dict):
            for key, value in data.items():
                if isinstance(value, dict):
                    BUILTIN_COST_MAP.setdefault(str(key), value)
    return BUILTIN_COST_MAP


def builtin_rates(wire_model):
    """Return model_info rates for a wire model from the installed cost map.

    Looks up the namespaced key first (e.g. 'gemini/gemini-3.8-flash'), then
    the provider-stripped bare key (e.g. 'claude-sonnet-5-5', which the
    bundled maps only alias bare). Subscription rows (wire 'chatgpt/…', token
    bundles billed via a plan, not per token) are never priced at API rates.
    """
    if not isinstance(wire_model, str) or "/" not in wire_model:
        return None
    if wire_model.startswith("chatgpt/"):
        return None
    provider, model_id = wire_model.split("/", 1)
    cost_map = _builtin_cost_map()
    # The reviewed Fable rate snapshot is authoritative over an installed
    # namespaced cost-map entry that can be older or omit one-hour cache writes.
    # Other model families keep the established namespaced-first behaviour.
    if (
        provider in {"anthropic", "meridian"}
        and model_id in ANTHROPIC_OFFICIAL_PRICE_BASES
    ) or (provider == "openai" and model_id in GPT62_OFFICIAL_PRICE_BASES):
        # The reviewed snapshot is authoritative and carries the long-context
        # and cache variants; an older installed namespaced row may omit them.
        entry = cost_map.get(model_id) or cost_map.get(wire_model)
    else:
        entry = cost_map.get(wire_model) or cost_map.get(model_id)
    if not isinstance(entry, dict):
        return None
    input_rate = entry.get("input_cost_per_token")
    output_rate = entry.get("output_cost_per_token")
    if not isinstance(input_rate, (int, float)) or not isinstance(
        output_rate, (int, float)
    ):
        return None
    info: dict[str, object] = {
        "input_cost_per_token": float(input_rate),
        "output_cost_per_token": float(output_rate),
    }
    for source_key, info_key in (
        ("cache_read_input_token_cost", "cache_read_input_token_cost"),
        ("cache_creation_input_token_cost", "cache_creation_input_token_cost"),
        (
            "cache_creation_input_token_cost_above_1hr",
            "cache_creation_input_token_cost_above_1hr",
        ),
        ("max_input_tokens", "max_input_tokens"),
        ("max_output_tokens", "max_output_tokens"),
        ("mode", "mode"),
        (
            "input_cost_per_token_above_272k_tokens",
            "input_cost_per_token_above_272k_tokens",
        ),
        (
            "output_cost_per_token_above_272k_tokens",
            "output_cost_per_token_above_272k_tokens",
        ),
        (
            "cache_read_input_token_cost_above_272k_tokens",
            "cache_read_input_token_cost_above_272k_tokens",
        ),
        (
            "cache_creation_input_token_cost_above_272k_tokens",
            "cache_creation_input_token_cost_above_272k_tokens",
        ),
    ):
        value = entry.get(source_key)
        if isinstance(value, (int, float, str)) and value is not None:
            info[info_key] = value
    return info


MODELS_DEV_WIRE_PROVIDERS = {
    "meridian": "anthropic",
    "anthropic": "anthropic",
    "google": "google",
    "openai": "openai",
    "chatgpt": "openai",
    "ollama-cloud": "ollama-cloud",
    "ollama": "ollama-cloud",
    "opencode": "opencode",
    "github-copilot": "github-copilot",
}

_MODELS_DEV_RATES: dict = {}
_MODELS_DEV_RATES_LOADED = False


def _models_dev_rates(environ=None):
    """Lazily build per-provider rates from models.dev ($/token units).

    models.dev lists costs per million tokens; LiteLLM wants per-token, so
    values divide by 1e6. Uses the shared 24h-cached fetch and degrades to
    an empty index on failure so generation never breaks on metadata.
    """
    global _MODELS_DEV_RATES, _MODELS_DEV_RATES_LOADED
    if _MODELS_DEV_RATES_LOADED:
        return _MODELS_DEV_RATES
    _MODELS_DEV_RATES_LOADED = True
    try:
        catalogue = _MODELS_DEV_FETCH()
    except Exception:
        catalogue = {}
    if not isinstance(catalogue, dict):
        catalogue = {}
    rates: dict[str, dict] = {}
    for provider in models_dev.SUPPORTED_PROVIDERS:
        entries = (catalogue.get(provider) or {}).get("models")
        if not isinstance(entries, dict):
            continue
        provider_rates = {}
        for model_id, entry in entries.items():
            if isinstance(model_id, str) and model_id:
                provider_rates[model_id] = entry if isinstance(entry, dict) else {}
        rates[provider] = provider_rates
    _MODELS_DEV_RATES = rates
    return _MODELS_DEV_RATES


def _models_dev_rate_entry(entry):
    """Convert one models.dev model entry into LiteLLM model_info rates."""
    cost = entry.get("cost") if isinstance(entry, dict) else None
    if not isinstance(cost, dict):
        return None
    input_rate = cost.get("input")
    output_rate = cost.get("output")
    if not isinstance(input_rate, (int, float)) or not isinstance(
        output_rate, (int, float)
    ):
        return None
    info: dict[str, object] = {
        "input_cost_per_token": float(input_rate) / 1e6,
        "output_cost_per_token": float(output_rate) / 1e6,
    }
    for source_key, info_key in (
        ("cache_read", "cache_read_input_token_cost"),
        ("cache_write", "cache_creation_input_token_cost"),
    ):
        value = cost.get(source_key)
        if isinstance(value, (int, float)):
            info[info_key] = float(value) / 1e6
    limit = entry.get("limit") if isinstance(entry, dict) else None
    if isinstance(limit, dict):
        if isinstance(limit.get("context"), (int, float)) and limit["context"] > 0:
            info["max_input_tokens"] = int(limit["context"])
        if isinstance(limit.get("output"), (int, float)) and limit["output"] > 0:
            info["max_output_tokens"] = int(limit["output"])
    return info


def model_rates(provider, model_id, wire_model):
    """Rates for one emitted row: models.dev first, installed map as fallback.

    ChatGPT-transport rows (subscription lanes) deliberately use the OpenAI
    API rates as an estimate — the plan bundle has no per-token price, and
    the user wants usage pages to show a comparable number for every lane.
    """
    # GPT-6.2 prices were published after some models.dev snapshots and the
    # managed LiteLLM release were built; do not let stale model metadata
    # silently override these reviewed official rates.
    if provider == "openai" and model_id in GPT62_OFFICIAL_PRICE_BASES:
        official = builtin_rates(wire_model)
        if official:
            return official
    if (
        provider in {"anthropic", "meridian"}
        and model_id in ANTHROPIC_OFFICIAL_PRICE_BASES
    ):
        official = builtin_rates(wire_model)
        if official:
            return official
    dev_provider = MODELS_DEV_WIRE_PROVIDERS.get(provider)
    if dev_provider:
        candidates = [model_id]
        if provider == "ollama":
            # Daemon cloud stubs spell their suffix two ways upstream;
            # match whichever form models.dev carries, never blind-strip.
            for suffix in (":cloud", "-cloud"):
                if model_id.endswith(suffix):
                    candidates.append(model_id[: -len(suffix)])
        for dev_id in candidates:
            info = _models_dev_rate_entry(
                _models_dev_rates().get(dev_provider, {}).get(dev_id)
            )
            if info:
                return info
    return builtin_rates(wire_model)


def build_rates_snapshot(environ=None):
    """Generate the models.dev-derived rates document for cost-map merging.

    Keys are bare model ids (the shape request-time cost resolution looks up
    regardless of the wire namespace, verified for claude/gemini/gpt wires).
    OpenAI ids also emit `chatgpt/<id>` twins: the installed bundled map has
    namespaced chatgpt entries with deliberately-empty (subscription) rates,
    and those shadow the bare key at request-time resolution — pricing the
    twin makes the subscription-lane estimate actually record.
    """
    rates = {}
    for provider, entries in _models_dev_rates(environ).items():
        for model_id, entry in entries.items():
            info = _models_dev_rate_entry(entry)
            if info:
                rates[model_id] = info
                if provider == "openai":
                    # Protocol metadata controls LiteLLM's chat-to-Responses
                    # bridge; a rates-only twin incorrectly uses the upstream
                    # chat endpoint instead of the subscription Responses API.
                    rates[f"chatgpt/{model_id}"] = {
                        **info,
                        "mode": "responses",
                        "litellm_provider": "chatgpt",
                    }
                elif provider == "ollama-cloud":
                    # Daemon cloud-stub requests carry ':cloud'/-cloud
                    # suffix spellings (with and without the ollama/
                    # namespace); the bundled map never prices either form,
                    # so emit priced twins for every stub spelling a client
                    # may request.
                    for suffix in (":cloud", "-cloud"):
                        rates[f"{model_id}{suffix}"] = info
                        rates[f"ollama/{model_id}{suffix}"] = info
    # The runtime snapshot is installed ahead of the checked-in fallback.
    # Overlay the two newly released families here, or deployment could
    # overwrite the reviewed official cost rows with stale models.dev prices.
    official_map = _builtin_cost_map()
    for base in GPT62_OFFICIAL_PRICE_BASES:
        for suffix in ("", "-flex", "-fast"):
            model_id = base + suffix
            official = official_map.get(model_id)
            if not isinstance(official, dict):
                continue
            rates[model_id] = dict(official)
            if f"chatgpt/{model_id}" in rates:
                # Retain the subscription response transport for a priced
                # estimate; this is not an assertion of API billing.
                rates[f"chatgpt/{model_id}"] = {
                    **official,
                    "mode": "responses",
                    "litellm_provider": "chatgpt",
                }
    # Keep the reviewed Fable 5.2 official row ahead of stale models.dev data
    # for both the direct Anthropic and Meridian gateway spellings.
    for base in ANTHROPIC_OFFICIAL_PRICE_BASES:
        official = official_map.get(base)
        if isinstance(official, dict):
            rates[base] = dict(official)
            rates[f"anthropic/{base}"] = dict(official)
            rates[f"meridian/{base}"] = dict(official)
    # Provenance stamps the cache's data vintage (deterministic inside the
    # 24h cache window); empty when the fetch degraded.
    fetched = ""
    try:
        fetched = time.strftime(
            "%Y-%m-%dT%H:%M:%SZ",
            time.gmtime(os.path.getmtime(models_dev.CACHE_FILE)),
        )
    except OSError:
        pass
    return {
        "_provenance": {"source": "models.dev api.json", "fetched": fetched},
        "models": rates,
    }


def openrouter_pricing_for(model_id):
    """Return model_info cost rates for a raw (canonicalized) OpenRouter id.

    Sidecar keys hold the raw upstream spelling, which keeps the ':free'
    suffix that canonicalization strips; try the spelled and suffix-dropped
    forms. Rates return only when both prompt and completion parse."""
    rates = _LIVE_CATALOGUE_PRICES.get("openrouter", {})
    for candidate in (model_id, model_id + ":free"):
        pricing = rates.get(candidate)
        if pricing:
            break
    else:
        return None
    try:
        return {
            "input_cost_per_token": float(pricing[0]),
            "output_cost_per_token": float(pricing[1]),
        }
    except (TypeError, ValueError):
        return None


# Per-client virtual keys provisioned in the LiteLLM proxy (alias → env var
# name persisted in service.env). Shared source for configure-litellm.py
# (provisioning) and verify-config.py (doctor allowlist).
APP_KEYS = {
    "opencode": "LITELLM_OPENCODE_KEY",
    "pi": "LITELLM_PI_KEY",
    "paseo": "LITELLM_PASEO_KEY",
    "openwebui": "LITELLM_OPENWEBUI_KEY",
    "junie": "LITELLM_JUNIE_KEY",
    "codex": "LITELLM_CODEX_KEY",
    "claude": "LITELLM_CLAUDE_KEY",
    "copilot-cli": "LITELLM_COPILOT_CLI_KEY",
    "jetbrains": "LITELLM_JETBRAINS_KEY",
    "vscode": "LITELLM_VSCODE_KEY",
    "cursor": "LITELLM_CURSOR_KEY",
    "xcode": "LITELLM_XCODE_KEY",
}

# Bundle identity is installation evidence, not proof of a usable IDE transport.
IDE_APP_BUNDLES = {
    "jetbrains": ("JetBrains Toolbox.app", "com.jetbrains.toolbox"),
    "vscode": ("Visual Studio Code.app", "com.microsoft.VSCode"),
    "cursor": ("Grok Build.app", "com.todesktop.230313mzl4w4u92"),
    "xcode": ("Xcode.app", "com.apple.dt.Xcode"),
}


# Production Cursor is now distributed as Grok Build. Preserve the legacy
# bundle name while requiring the same verified production bundle identifier.
IDE_APP_BUNDLE_ALIASES = {"cursor": ("Cursor.app",)}


def ide_app_installed(client, roots=None):
    """Require a recognized app directory with the expected bundle identity."""
    app_name, bundle_id = IDE_APP_BUNDLES[client]
    if roots is None:
        roots = (Path("/Applications"), Path.home() / "Applications")
    names = (app_name, *IDE_APP_BUNDLE_ALIASES.get(client, ()))
    for root in roots:
        for name in names:
            app = Path(root) / name
            info = app / "Contents/Info.plist"
            if app.is_symlink() or not app.is_dir() or info.is_symlink():
                continue
            try:
                with info.open("rb") as source:
                    metadata = plistlib.load(source)
                if (
                    isinstance(metadata, dict)
                    and metadata.get("CFBundleIdentifier") == bundle_id
                ):
                    return True
            except (OSError, plistlib.InvalidFileException, ValueError, TypeError):
                continue
    return False


# Descriptive inventory only; provisioning and consumer wiring remain owned by
# their existing configure/generate scripts.
_ELIGIBILITY = {
    "setup_gate": "DOTFILES_RUN_LITELLM_SETUP=1",
    "installed": "client installation is present",
    "user_enabled": "explicit user opt-in is recorded",
    "verified_usable_transport": "supported transport is verified usable",
}


def _client_row(
    client,
    env_name,
    signatures,
    transports,
    owner,
    gates,
    auth,
    read_path,
    classification,
    credential,
    status=None,
    eligibility=None,
    evidence=(),
):
    return {
        "client": client,
        "env_name": env_name,
        "key_file": f"~/.local/share/litellm/clients/{client}.key",
        "install_signatures": signatures,
        "transports": transports,
        "config_owner": owner,
        "setup_gates": gates,
        "auth_source": auth,
        "consumer_read_path": read_path,
        "classification": classification,
        "credential_policy": credential,
        "eligibility": dict(eligibility or _ELIGIBILITY),
        "classification_status": status or classification,
        "evidence": list(evidence) or ["scripts/lib/litellm_config.py:CLIENT_REGISTRY"],
    }


CLIENT_REGISTRY = [
    _client_row(
        "opencode",
        APP_KEYS["opencode"],
        ["opencode CLI installed"],
        ["OpenAI-compatible"],
        "scripts/configure-opencode.py",
        [LITELLM_SETUP_GATE],
        "file-or-env",
        "scripts/lib/litellm_client_auth.py",
        "eligible",
        "provision",
    ),
    _client_row(
        "pi",
        APP_KEYS["pi"],
        ["pi CLI installed"],
        ["OpenAI-compatible"],
        "scripts/configure-pi.py",
        ["DOTFILES_USE_LITELLM_PROXY=1", LITELLM_SETUP_GATE],
        "file-or-env",
        "scripts/configure-pi.py provider config",
        "eligible",
        "provision",
    ),
    _client_row(
        "paseo",
        APP_KEYS["paseo"],
        ["Paseo CLI installed"],
        [
            "OpenAI-compatible",
            "STT/TTS audio endpoints require exact route qualification",
        ],
        "scripts/configure-paseo-voice.py",
        [
            "DOTFILES_RUN_PASEO_VOICE_SETUP=1",
            "DOTFILES_USE_LITELLM_PROXY=1",
            LITELLM_SETUP_GATE,
        ],
        "file",
        "~/.local/share/litellm/clients/paseo.key",
        "eligible",
        "provision",
        "Dedicated Paseo speech credential; installed consumer and audio routes NOT YET verified",
    ),
    _client_row(
        "openwebui",
        APP_KEYS["openwebui"],
        ["Open WebUI installed"],
        ["OpenAI-compatible"],
        "scripts/configure-openwebui.py",
        [LITELLM_SETUP_GATE],
        "file-or-env",
        "Open WebUI connection settings",
        "eligible",
        "provision",
    ),
    _client_row(
        "junie",
        APP_KEYS["junie"],
        ["JetBrains IDE with Junie"],
        ["OpenAI-compatible"],
        "scripts/generate-jetbrains-profiles.py",
        [LITELLM_SETUP_GATE],
        "file",
        "~/.local/share/litellm/clients/junie.key",
        "eligible",
        "provision; derived twins use --groups-json",
    ),
    _client_row(
        "copilot-cli",
        APP_KEYS["copilot-cli"],
        ["GitHub Copilot CLI installed"],
        ["OpenAI-compatible", "completions wire API"],
        "scripts/copilot-litellm",
        [
            "DOTFILES_RUN_COPILOT_SETUP=1",
            "DOTFILES_USE_LITELLM_PROXY=1",
            LITELLM_SETUP_GATE,
        ],
        "file",
        "scripts/copilot-litellm environment",
        "eligible",
        "provision",
        "installed adapter; live request remains UNKNOWN",
    ),
    _client_row(
        "codex",
        APP_KEYS["codex"],
        ["Codex CLI installed"],
        ["Responses API", "OpenAI-compatible"],
        "scripts/configure-codex.py managed block",
        [
            "DOTFILES_RUN_CODEX_SETUP=1",
            "DOTFILES_USE_LITELLM_PROXY=1",
            LITELLM_SETUP_GATE,
        ],
        "file-or-env",
        "~/.codex/config.toml [model_providers.litellm]",
        "eligible",
        "provision",
        "eligible; not live-verified (dedicated key + routed task + deploy markers owner-gated)",
    ),
    _client_row(
        "claude",
        APP_KEYS["claude"],
        ["Claude CLI installed"],
        [
            "Anthropic Messages at gateway root",
            "standalone CLI wrapper; live qualification pending",
        ],
        "scripts/claude-litellm",
        ["DOTFILES_RUN_CLAUDE_SETUP=1", LITELLM_SETUP_GATE],
        "file-or-env",
        "Claude gateway configuration",
        "eligible",
        "provision",
        "D1c; standalone Claude CLI launcher is implemented, provision only after transport qualification",
        eligibility={
            "setup_gate": "DOTFILES_RUN_LITELLM_SETUP=1",
            "installed": "Claude CLI installation detected when provisioning is enabled",
            "user_enabled": "DOTFILES_RUN_CLAUDE_SETUP=1",
            "verified_usable_transport": "Messages transport code is implemented; live qualification remains outstanding",
        },
    ),
    _client_row(
        "jetbrains",
        APP_KEYS["jetbrains"],
        [
            "/Applications/JetBrains Toolbox.app or ~/Applications/JetBrains Toolbox.app",
            "CFBundleIdentifier com.jetbrains.toolbox verified",
        ],
        ["credential provisioning only; transport UNVERIFIED"],
        "credential provisioning only; no IDE settings consumer claimed",
        [
            "DOTFILES_RUN_JETBRAINS_SETUP=1",
            "DOTFILES_USE_LITELLM_PROXY=1",
            LITELLM_SETUP_GATE,
        ],
        "file",
        "~/.local/share/litellm/clients/jetbrains.key",
        "eligible",
        "provision",
        "Credential provisioning only; transport remains UNVERIFIED",
        eligibility={
            "setup_gate": "DOTFILES_RUN_LITELLM_SETUP=1",
            "installed": "JetBrains Toolbox app bundle with expected bundle identifier",
            "user_enabled": "DOTFILES_RUN_JETBRAINS_SETUP=1",
            "verified_usable_transport": "Credential provisioning eligibility only; transport UNVERIFIED",
        },
    ),
    _client_row(
        "vscode",
        APP_KEYS["vscode"],
        [
            "/Applications/Visual Studio Code.app or ~/Applications/Visual Studio Code.app",
            "CFBundleIdentifier com.microsoft.VSCode verified",
        ],
        ["extension-dependent; UNVERIFIED"],
        "credential provisioning only; no IDE settings consumer claimed",
        [
            "DOTFILES_RUN_VSCODE_SETUP=1",
            "DOTFILES_USE_LITELLM_PROXY=1",
            LITELLM_SETUP_GATE,
        ],
        "file",
        "~/.local/share/litellm/clients/vscode.key",
        "eligible",
        "provision",
        "Credential provisioning only; transport remains UNVERIFIED",
        eligibility={
            "setup_gate": "DOTFILES_RUN_LITELLM_SETUP=1",
            "installed": "Visual Studio Code app bundle with expected bundle identifier",
            "user_enabled": "DOTFILES_RUN_VSCODE_SETUP=1",
            "verified_usable_transport": "Credential provisioning eligibility only; transport UNVERIFIED",
        },
    ),
    _client_row(
        "xcode",
        APP_KEYS["xcode"],
        [
            "/Applications/Xcode.app or ~/Applications/Xcode.app",
            "CFBundleIdentifier com.apple.dt.Xcode verified",
        ],
        ["credential provisioning only; transport UNVERIFIED"],
        "credential provisioning only; no Xcode model-settings consumer claimed",
        [
            "DOTFILES_RUN_XCODE_SETUP=1",
            "DOTFILES_USE_LITELLM_PROXY=1",
            LITELLM_SETUP_GATE,
        ],
        "file",
        "~/.local/share/litellm/clients/xcode.key",
        "eligible",
        "provision",
        "Credential provisioning only; Xcode AI transport remains UNVERIFIED",
        eligibility={
            "setup_gate": "DOTFILES_RUN_LITELLM_SETUP=1",
            "installed": "Xcode app bundle with expected bundle identifier",
            "user_enabled": "DOTFILES_RUN_XCODE_SETUP=1",
            "verified_usable_transport": "Credential provisioning eligibility only; transport UNVERIFIED",
        },
    ),
    _client_row(
        "copilot",
        "not-applicable",
        ["GitHub Copilot extension installed"],
        ["extension-dependent"],
        "pending",
        ["DOTFILES_RUN_COPILOT_SETUP=1"],
        "env",
        "Copilot extension settings",
        "classification-only",
        "no-credential",
        "D2c real-session qualification",
    ),
    _client_row(
        "cursor",
        APP_KEYS["cursor"],
        [
            "/Applications/Cursor.app or ~/Applications/Cursor.app",
            "CFBundleIdentifier com.todesktop.230313mzl4w4u92 verified",
        ],
        ["OpenAI-compatible base URL override; server-to-gateway route UNVERIFIED"],
        "Cursor Settings > Models (manual; no IDE settings mutation)",
        [
            "DOTFILES_RUN_CURSOR_SETUP=1",
            "DOTFILES_USE_LITELLM_PROXY=1",
            LITELLM_SETUP_GATE,
        ],
        "file",
        "manual entry from ~/.local/share/litellm/clients/cursor.key",
        "eligible",
        "provision",
        "Credential provisioning only; remote transport and live inference UNVERIFIED",
        eligibility={
            "setup_gate": "DOTFILES_RUN_LITELLM_SETUP=1",
            "installed": "Cursor production app bundle with expected bundle identifier",
            "user_enabled": "DOTFILES_RUN_CURSOR_SETUP=1",
            "verified_usable_transport": "Credential-only; Cursor server-to-gateway transport UNVERIFIED",
        },
    ),
    _client_row(
        "gemini",
        "LITELLM_GEMINI_KEY",
        ["Gemini CLI installed"],
        ["pending protocol verification"],
        "pending",
        ["DOTFILES_RUN_GEMINI_SETUP=1"],
        "file-or-env",
        "Gemini CLI configuration",
        "pending-qualification",
        "pending",
        "D3 verify-installed-version-protocol gate",
    ),
    _client_row(
        "hermes",
        "LITELLM_HERMES_KEY",
        ["Hermes installed"],
        ["OpenAI-compatible chat_completions (Hermes 0.22.4 config_providers.py)"],
        "scripts/configure-hermes.py",
        ["DOTFILES_RUN_HERMES_SETUP=1", "DOTFILES_USE_LITELLM_PROXY=1"],
        "key_env (pool precedence may supersede)",
        "HERMES_HOME/config.yaml providers.dotfiles-litellm; explicit --provider dotfiles-litellm --model <alias>",
        "config-only",
        "defer",
        "configuration scaffold only; credential-pool delivery and live transport remain unqualified",
    ),
]

# Free classification is catalogue policy only, never a billing guarantee.
# Runtime zero-charge enforcement is separate and remains deferred.
for _row in CLIENT_REGISTRY:
    _row["free_route_policy"] = {
        "model_name_contains_free": True,
        "provider_server_of_record_only": ["cohere", "poolside"],
        "third_party_hosting_excluded": True,
        "classifier": "litellm_config:classify_free_route",
    }


class LiveCatalogueError(Exception):
    """A provider's live model catalogue could not be enumerated."""


class RoutingInvariantError(ValueError):
    """The generated routing table would create a local proxy loop."""


def validate_routing_entries(entries, *, port=4000):
    """Reject entries that route LiteLLM back through itself or a retired Mozart alias.

    Mozart was retired as a managed router in 2026-11-19, but a persisted or
    migrated config can still name it. The denylist stays so a historical alias
    cannot become a live loop target.
    """
    # Single shared validator: generator and doctor must not keep parallel
    # field-selection implementations that could drift apart (Oracle L2).
    if not routing_entries_are_safe(entries, port=port):
        raise RoutingInvariantError("refusing LiteLLM routing loop")


def _include_openrouter_free_twins(environ):
    value = str(environ.get(OPENROUTER_FREE_TWINS_ENV, "1")).strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise RuntimeError(f"unsupported {OPENROUTER_FREE_TWINS_ENV} value {value!r}")


def _model_name(item):
    return item.get("name") if isinstance(item, dict) else str(item)


def _entry(
    alias,
    model,
    *,
    api_base=None,
    key_env=None,
    key_literal=None,
    alias_kind=None,
    model_info=None,
    service_tier=None,
    upstream_host=None,
    upstream_model_id=None,
    source_kind=None,
    metadata_model_id=None,
    metadata_provider=None,
    observed_at=None,
    expires_at=None,
):
    params = {"model": model}
    if api_base:
        params["api_base"] = api_base
    if key_env:
        params["api_key"] = f"os.environ/{key_env}"
    elif key_literal:
        params["api_key"] = key_literal
    if model_info:
        params["model_info"] = model_info
    if service_tier:
        params["service_tier"] = service_tier
    return {
        "model_name": alias,
        "litellm_params": params,
        "_alias_kind": alias_kind or ("bare" if "/" not in alias else "qualified"),
        "_upstream_ref": (api_base or "", model),
        "_route_provenance": {
            "upstream_host": upstream_host or "unknown",
            "upstream_model_id": upstream_model_id or "unknown",
            "source_kind": source_kind or "unknown",
            "metadata_model_id": metadata_model_id or upstream_model_id or "unknown",
            "metadata_provider": metadata_provider or "unknown",
            "observed_at": observed_at,
            "expires_at": expires_at,
        },
    }


def oauth_cache_path(provider, environ=None):
    """Resolve the installed LiteLLM OAuth cache file, including its overrides."""
    environ = os.environ if environ is None else environ
    home = Path(environ.get("HOME", str(Path.home()))).expanduser()
    if provider == "github_copilot":
        directory = Path(
            environ.get(
                "GITHUB_COPILOT_TOKEN_DIR", str(home / ".config/litellm/github_copilot")
            )
        ).expanduser()
        return directory / environ.get("GITHUB_COPILOT_API_KEY_FILE", "api-key.json")
    if provider == "chatgpt":
        directory = Path(
            environ.get("CHATGPT_TOKEN_DIR", str(home / ".config/litellm/chatgpt"))
        ).expanduser()
        return directory / environ.get("CHATGPT_AUTH_FILE", "auth.json")
    raise ValueError(f"unsupported OAuth provider: {provider}")


def oauth_cache_expiry(provider, environ=None):
    """Return expiry timestamp for a parseable, unexpired OAuth cache."""
    try:
        payload = json.loads(
            oauth_cache_path(provider, environ).read_text(encoding="utf-8")
        )
        if not isinstance(payload, dict):
            return None
        token_fields = (
            ("token",)
            if provider == "github_copilot"
            else ("access_token", "refresh_token")
        )
        if any(
            not isinstance(payload.get(field), str) or not payload[field].strip()
            for field in token_fields
        ):
            return None
        expires = payload.get("expires_at")
        if isinstance(expires, bool) or not isinstance(expires, (int, float)):
            return None
        expires = float(expires)
        if not math.isfinite(expires):
            return None
        if expires <= time.time() + (60 if provider == "chatgpt" else 0):
            return None
        return expires
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None


CHATGPT_REPORT_OK = "ok"
CHATGPT_REPORT_MISSING = "missing"
CHATGPT_REPORT_UNSAFE = "unsafe"
CHATGPT_REPORT_MALFORMED = "malformed"


def chatgpt_verified_openai_models_report(environ=None):
    """Return ``(state, ids)`` for the ChatGPT verified-ID report.

    ``chatgpt_verified_openai_models`` deliberately collapses every failure to
    an empty set. Consumers that must distinguish "there is no usable report"
    from "the report proves nothing is verified" need the reason, because the
    two are opposite operational facts: the first denies a subscription route,
    the second merely proves no subscription ID is qualified. See #361.
    """
    environ = os.environ if environ is None else environ
    home = Path(environ.get("HOME", str(Path.home()))).expanduser()
    path = home / ".local/share/litellm/chatgpt_verified_models.json"
    try:
        if path.is_symlink():
            return CHATGPT_REPORT_UNSAFE, frozenset()
        mode = stat.S_IMODE(path.stat().st_mode)
    except FileNotFoundError:
        return CHATGPT_REPORT_MISSING, frozenset()
    except OSError:
        return CHATGPT_REPORT_UNSAFE, frozenset()
    if mode != 0o600:
        return CHATGPT_REPORT_UNSAFE, frozenset()
    try:
        values = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return CHATGPT_REPORT_MALFORMED, frozenset()
    if not isinstance(values, list) or any(
        not isinstance(value, str) or not value or "/" in value for value in values
    ):
        return CHATGPT_REPORT_MALFORMED, frozenset()
    return CHATGPT_REPORT_OK, frozenset(values)


def chatgpt_verified_openai_models(environ=None):
    """Read the mode-600 IDs verified through a supervised ChatGPT session."""
    state, ids = chatgpt_verified_openai_models_report(environ)
    return set(ids) if state == CHATGPT_REPORT_OK else set()


def _google_catalogue_rows(payload):
    """Extract (entries, id_field, next_token_field) from a Google catalogue page.

    Google serves two shapes: the OpenAI-compatible endpoint returns
    ``{"data": [{"id": ...}], "nextPageToken": ...}`` while the native API
    returns ``{"models": [{"name": "models/<id>"}], "next_page_token": ...}``.
    """
    if not isinstance(payload, dict):
        return None, None, None
    if isinstance(payload.get("data"), list):
        return payload["data"], "id", "nextPageToken"
    if isinstance(payload.get("models"), list):
        return payload["models"], "name", "next_page_token"
    return None, None, None


def _live_catalogue(provider, key, base_url, timeout=10):
    """Fetch a provider's live /models IDs, failing closed when unreachable."""
    # bandit B310: provider catalogues are https-only; validate before the
    # request is constructed so urlopen can never see a custom scheme.
    parsed = urllib.parse.urlsplit(base_url)
    if parsed.scheme != "https" or not parsed.netloc:
        # bandit B310: audit the constructed URL before urlopen sees it.
        raise LiveCatalogueError(f"refusing non-https catalogue url for {provider}")
    catalogue_path = parsed.path.rstrip("/")
    if provider in ("cohere", "huggingface") and not catalogue_path:
        catalogue_path = "/v1"
    if provider == "cohere":
        model_ids = set()
        page_token = None
        seen_tokens = set()
        for page_number in range(COHERE_CATALOGUE_MAX_PAGES):
            query: dict[str, str | int] = {"page_size": 1000}
            if page_token:
                query["page_token"] = page_token
            url = urllib.parse.urlunsplit(
                (
                    parsed.scheme,
                    parsed.netloc,
                    catalogue_path + "/models",
                    urllib.parse.urlencode(query),
                    "",
                )
            )
            request = urllib.request.Request(
                url,
                headers={
                    "Authorization": f"Bearer {key}",
                    "User-Agent": "dotfiles-catalogue/1.0",
                },
            )
            try:
                with open_same_origin(request, timeout=timeout) as response:
                    payload = json.load(response)
            except (
                urllib.error.URLError,
                ValueError,
                TypeError,
                AttributeError,
            ) as error:
                raise LiveCatalogueError(
                    f"live model catalogue enumeration failed for {provider}: {error}"
                ) from error
            if not isinstance(payload, dict) or not isinstance(
                payload.get("models"), list
            ):
                raise LiveCatalogueError(
                    "malformed Cohere catalogue: expected models list"
                )
            for item in payload["models"]:
                if (
                    not isinstance(item, dict)
                    or not isinstance(item.get("name"), str)
                    or not isinstance(item.get("endpoints", []), list)
                ):
                    raise LiveCatalogueError("malformed Cohere catalogue model entry")
                if "chat" in item.get("endpoints", []) and not item.get(
                    "is_deprecated", False
                ):
                    model_ids.add(item["name"])
            next_token = payload.get("next_page_token")
            if next_token is not None and not isinstance(next_token, str):
                raise LiveCatalogueError(
                    "malformed Cohere catalogue: next_page_token must be a string"
                )
            if not next_token:
                return sorted(model_ids)
            if next_token in seen_tokens:
                raise LiveCatalogueError("Cohere catalogue repeated next_page_token")
            seen_tokens.add(next_token)
            if page_number + 1 >= COHERE_CATALOGUE_MAX_PAGES:
                raise LiveCatalogueError(
                    f"Cohere catalogue exceeded {COHERE_CATALOGUE_MAX_PAGES} pages"
                )
            page_token = next_token
    if provider == "google":
        model_ids = set()
        page_token = None
        seen_tokens = set()
        for page_number in range(GOOGLE_CATALOGUE_MAX_PAGES):
            # The OpenAI-compatible endpoint rejects pageSize ("Unknown
            # name"); fetch page 1 plain and forward only a real token.
            query: dict[str, str | int] = {}
            if page_token:
                query["pageToken"] = page_token
            url = urllib.parse.urlunsplit(
                (
                    parsed.scheme,
                    parsed.netloc,
                    catalogue_path + "/models",
                    urllib.parse.urlencode(query),
                    "",
                )
            )
            request = urllib.request.Request(
                url,
                headers={
                    "Authorization": f"Bearer {key}",
                    "User-Agent": "dotfiles-catalogue/1.0",
                },
            )
            try:
                with open_same_origin(request, timeout=timeout) as response:
                    payload = json.load(response)
            except (
                urllib.error.URLError,
                ValueError,
                TypeError,
                AttributeError,
            ) as error:
                raise LiveCatalogueError(
                    f"live model catalogue enumeration failed for {provider}: {error}"
                ) from error
            entries, id_field, next_field = _google_catalogue_rows(payload)
            if entries is None:
                raise LiveCatalogueError(
                    "malformed Google catalogue: expected data or models list"
                )
            for item in entries:
                if not isinstance(item, dict) or not isinstance(
                    item.get(id_field), str
                ):
                    raise LiveCatalogueError("malformed Google catalogue model entry")
                model_ids.add(item[id_field])
            next_token = payload.get(next_field)
            if next_token is not None and not isinstance(next_token, str):
                raise LiveCatalogueError(
                    "malformed Google catalogue: nextPageToken must be a string"
                )
            if not next_token:
                return sorted(model_ids)
            if next_token in seen_tokens:
                raise LiveCatalogueError("Google catalogue repeated nextPageToken")
            seen_tokens.add(next_token)
            if page_number + 1 >= GOOGLE_CATALOGUE_MAX_PAGES:
                raise LiveCatalogueError(
                    f"Google catalogue exceeded {GOOGLE_CATALOGUE_MAX_PAGES} pages"
                )
            page_token = next_token
    url = urllib.parse.urlunsplit(
        (parsed.scheme, parsed.netloc, catalogue_path + "/models", "", "")
    )
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {key}",
            "User-Agent": "dotfiles-catalogue/1.0",
        },
    )
    try:
        with open_same_origin(request, timeout=timeout) as response:
            payload = json.load(response)
    except (urllib.error.URLError, ValueError, TypeError, AttributeError) as error:
        raise LiveCatalogueError(
            f"live model catalogue enumeration failed for {provider}: {error}"
        ) from error
    if not isinstance(payload, dict):
        raise LiveCatalogueError(
            f"live model catalogue for {provider} was not an object"
        )
    data = payload.get("data", [])
    if not isinstance(data, list):
        raise LiveCatalogueError(
            f"live model catalogue for {provider} had invalid data"
        )
    for item in data:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        pricing = item.get("pricing")
        if (
            isinstance(pricing, dict)
            and isinstance(pricing.get("prompt"), str)
            and isinstance(pricing.get("completion"), str)
        ):
            _LIVE_CATALOGUE_PRICES.setdefault(provider, {})[str(item["id"])] = (
                pricing["prompt"],
                pricing["completion"],
            )
    return sorted(
        str(item["id"]) for item in data if isinstance(item, dict) and item.get("id")
    )


def _live_catalogue_snapshot(
    provider, key, base_url, timeout=10, *, clock=None, fetch=None
):
    """Return catalogue IDs with a bounded window measured around a full fetch."""
    clock = clock or (lambda: datetime.now(timezone.utc))
    started = clock()
    if started.tzinfo is None or started.utcoffset() is None:
        raise LiveCatalogueError("catalogue observation clock must be timezone-aware")
    observed = started.astimezone(timezone.utc)
    models = (fetch or _live_catalogue)(provider, key, base_url, timeout)
    finished = clock()
    if finished.tzinfo is None or finished.utcoffset() is None:
        raise LiveCatalogueError("catalogue observation clock must be timezone-aware")
    completed = finished.astimezone(timezone.utc)
    if completed < observed or completed >= observed + timedelta(hours=1):
        raise LiveCatalogueError("catalogue observation interval is invalid or expired")
    return {
        "models": models,
        "observed_at": completed.isoformat(),
        "expires_at": (observed + timedelta(hours=1)).isoformat(),
    }


def _safe_models(provider):
    try:
        return [
            dict(item) if isinstance(item, dict) else _model_name(item)
            for item in iter_engine_models(provider)
            if _model_name(item)
        ]
    except Exception:
        return []


def _chat_model_names(provider, raw_records, suppressed_ollama):
    """Names that pass the chat-publication filters for one engine pool."""
    raw_models = [
        _model_name(model)
        for model in raw_records
        if not isinstance(model, dict)
        or model.get("model_type") in (None, "llm", "vlm")
    ]
    if provider == "ollama":
        raw_models = [name for name in raw_models if name not in suppressed_ollama]
    return sorted(
        name for name in raw_models if name and not is_specialized_model_name(name)
    )


def _publishable_chat_record(provider, model):
    """True when a replacement record can itself become a chat route."""
    if isinstance(model, str):
        name = model
        model_type = None
    elif isinstance(model, dict):
        name = model.get("name")
        model_type = model.get("model_type")
    else:
        return False
    if not isinstance(name, str) or not name:
        return False
    if model_type not in (None, "llm", "vlm"):
        return False
    if is_specialized_model_name(name):
        return False
    # An unknown oMLX type means classification metadata was unavailable; it
    # must not suppress a healthy Ollama route that may still be published.
    if provider == "omlx" and isinstance(model, dict) and model_type is None:
        return False
    return True


def _modality_include(name, model_type):
    return (
        model_type == "audio_stt"
        or (model_type == "audio_tts" and not is_known_unqualified_tts(name))
        or model_type
        in {
            "embedding",
            "embeddings",
            "rerank",
            "reranking",
            "reranker",
            "conversion",
            "markitdown",
        }
    )


def _modality_endpoint_entries(provider, base_url, key_env, environ):
    key_env = key_env if key_env and environ.get(key_env, "").strip() else None
    entries = []
    for item in _safe_models(provider):
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        model_type = item.get("model_type")
        if provider == "ollama" and model_type is None and name:
            # R8 P0.1 typed publication: production Ollama discovery is
            # untyped (name/size/provider only). Classify candidates at this
            # boundary through the bounded, cached /api/show hook so an
            # installed-but-untyped embedding model can reach the gateway;
            # failures and non-embedding results stay UNKNOWN honestly.
            metadata = _ollama_metadata(name)
            capabilities = metadata.get("capabilities") or []
            if "embedding" in capabilities:
                model_type = "embedding"
        if name and _modality_include(name, model_type):
            entries.extend(
                [
                    _entry(
                        f"{provider}/{name}",
                        f"openai/{name}",
                        api_base=base_url,
                        key_env=key_env,
                        # Keyless local engines (api_key_env None) still need a
                        # non-empty api_key on the openai/ transport: LiteLLM
                        # refuses wire calls with HTTP 500 missing credentials
                        # otherwise. `none` is the doctor-legal no-credential
                        # placeholder (verify-config.py allows none or
                        # os.environ/<name>; the local upstream — Ollama — is
                        # unauthenticated by design and ignores it).
                        key_literal=None if key_env else "none",
                    ),
                ]
            )
    return entries


def _suppress_modality_predecessors(entries):
    """Drop a curated predecessor once its replacement alias is served.

    Alias-first publication drops duplicate spellings of one checkpoint and
    avoids silently drifting back to a curated predecessor. Distinct
    checkpoints stay published as fallbacks: ``cohere-transcribe`` remains the
    preferred STT route, while ``qwen3-asr`` stays available when Cohere is
    listed but fails qualification. Suppression is conditional on the
    replacement actually being present, which keeps an outage from removing the
    last usable model.
    """
    suppressed = preferred_modality_replacements(
        available_names=[item["model_name"] for item in entries]
    )
    if not suppressed:
        return entries
    kept, dropped = [], []
    for item in entries:
        bare = item["model_name"].rsplit("/", 1)[-1].lower()
        replacement = suppressed.get(bare)
        if replacement and bare != replacement.lower():
            dropped.append((item["model_name"], replacement))
            continue
        kept.append(item)
    for name, replacement in sorted(dropped):
        logger.info(
            "Modality predecessor %s suppressed; curated replacement %s is served",
            name,
            replacement,
        )
    return kept


def _modality_entries(environ):
    """Build exact-id aliases for discovered local non-chat models."""
    entries = []
    for provider in sorted(active_engines()):
        endpoint = local_endpoint_for(provider, "openai")
        if endpoint is not None:
            entries.extend(_modality_endpoint_entries(provider, *endpoint, environ))
    entries = _suppress_modality_predecessors(entries)
    names = {}
    for item in entries:
        names.setdefault(item["model_name"].split("/", 1)[1], []).append(item)
    for model_id, qualified in sorted(names.items()):
        if len(qualified) == 1:
            item = qualified[0]
            provider = item["model_name"].split("/", 1)[0]
            api_key_value = item["litellm_params"].get("api_key", "")
            key_env = None
            key_literal = None
            if api_key_value.startswith("os.environ/"):
                key_env = api_key_value[len("os.environ/") :] or None
            elif api_key_value:
                key_literal = api_key_value
            entries.append(
                _entry(
                    model_id,
                    item["litellm_params"]["model"],
                    api_base=item["litellm_params"].get("api_base"),
                    key_env=key_env,
                    key_literal=key_literal,
                    alias_kind="bare",
                )
            )
    return entries


def _registry_model_refs():
    """Collect canonical references from managed model registries and tier docs."""
    root = Path(__file__).resolve().parents[2]
    refs = set()
    for path in (
        root / "configs/junie/model-groups.json",
        root / "configs/opencode/oh-my-opencode-slim.json",
    ):
        try:
            refs.update(
                _collect_model_refs(json.loads(path.read_text(encoding="utf-8")))
            )
        except (OSError, json.JSONDecodeError):
            continue
    try:
        refs.update(
            _markdown_model_refs((root / "docs/tiers.md").read_text(encoding="utf-8"))
        )
    except OSError:
        pass
    return refs


def _collect_model_refs(source):
    """Collect model-field references while respecting each field's provider."""
    refs = set()
    prefixes = (
        "ollama-cloud/",
        "opencode/",
        "openrouter/",
        "google/models/",
        "openai/",
        "cohere/",
        "poolside/",
    )

    def collect_fallback(value):
        if isinstance(value, str):
            if value.startswith(prefixes):
                refs.add(value)
        elif isinstance(value, (dict, list)):
            iterable = value.values() if isinstance(value, dict) else value
            for child in iterable:
                collect_fallback(child)

    def collect(value):
        if isinstance(value, dict):
            provider = value.get("provider")
            for field, provider_key in (
                ("model", None),
                ("primaryModel", "provider"),
                ("fasterModel", "fasterProvider"),
            ):
                model = value.get(field)
                model_provider = (
                    (value.get(provider_key) or provider) if provider_key else provider
                )
                if not isinstance(model, str) or model.startswith(
                    ("http://", "https://", "_local:")
                ):
                    continue
                if model_provider in (
                    "openrouter",
                    "google",
                    "openai",
                    "ollama-cloud",
                    "opencode",
                    "poolside",
                    "cohere",
                ):
                    expected_prefix = {
                        "openrouter": "openrouter/",
                        "google": "google/models/",
                        "openai": "openai/",
                        "ollama-cloud": "ollama-cloud/",
                        "opencode": "opencode/",
                        "poolside": _POOLSIDE_ALIAS_PREFIX,
                        "cohere": _COHERE_ALIAS_PREFIX,
                    }[model_provider]
                    if model.startswith(expected_prefix):
                        refs.add(model)
                    elif model_provider == "google":
                        refs.add(f"google/models/{model.removeprefix('models/')}")
                    else:
                        refs.add(f"{model_provider}/{model}")
                elif model_provider is None and model.startswith(prefixes):
                    refs.add(model)
            for key, child in value.items():
                if key == "fallback":
                    collect_fallback(child)
                elif key not in ("model", "primaryModel", "fasterModel"):
                    collect(child)
        elif isinstance(value, list):
            for child in value:
                collect(child)

    collect(source)
    return refs


def _markdown_model_refs(document):
    """Return qualified model references from tier-table model cells."""
    import re

    refs = set()
    in_tier = False
    for line in document.splitlines():
        if line.startswith("### "):
            in_tier = " Tier" in line
        if not in_tier or "|" not in line:
            continue
        for cell in line.split("|"):
            refs.update(
                match.group(1)
                for match in re.finditer(
                    r"`((?:ollama-cloud|opencode|openrouter|google/models|openai)/[A-Za-z0-9._:/-]+)`",
                    cell,
                )
            )
    return refs


def _provider_alias_prefix(provider):
    return "cohere_chat/" if provider == "cohere" else provider + "/"


# Providers whose ledger families are preserved across live-catalogue
# outages, with the alias namespaces each provider owns. The retention
# helper enforces binding/credential parity ONLY for these providers;
# every other live-catalogue provider keeps the historical unconditional
# prefix retention.
_COHERE_ALIAS_PREFIX = "cohere/"
_POOLSIDE_ALIAS_PREFIX = "poolside/"
RETENTION_NAMESPACES = {
    "cohere": ("cohere_chat/", _COHERE_ALIAS_PREFIX),
    "poolside": (_POOLSIDE_ALIAS_PREFIX,),
}


def _retained_ledger_families(
    provider, previous_entries, *, key_env, expected_api_base
):
    """Previously verified entries for a provider's alias namespaces.

    Deterministic prior-alias retention (per the #79 review finding): on an
    unavailable catalogue, preserve already-served records for both Cohere
    namespaces and Poolside only while the previous upstream binding and
    credential policy remain valid — the stored entry must still reference
    the same ``os.environ/<key_env>``-shaped credential and the same
    ``api_base`` (``None`` for native providers). Never fabricates new
    aliases on UNKNOWN; revoked or rebinded credentials are not preserved.
    Retained aliases are preserved but runtime UNKNOWN (configuration identity
    only; this does not prove the stored secret is still valid).
    Providers outside RETENTION_NAMESPACES keep the historical
    unconditional prefix retention (``key_env``/``expected_api_base``
    ignored).
    """
    namespaces = RETENTION_NAMESPACES.get(provider, (f"{provider}/",))
    strict = provider in RETENTION_NAMESPACES
    retained = []
    for item in previous_entries or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("model_name", ""))
        if not name.startswith(namespaces):
            continue
        params = item.get("litellm_params", {})
        if strict:
            if params.get("api_key") != f"os.environ/{key_env}":
                continue
            if params.get("api_base") != expected_api_base:
                continue
        retained.append(
            {
                **item,
                "_alias_kind": "qualified",
                "_upstream_ref": params.get("model", ""),
                "_route_provenance": {
                    "upstream_host": "unknown",
                    "upstream_model_id": "unknown",
                    "metadata_model_id": "unknown",
                    "source_kind": "retained-ledger",
                },
            }
        )
    return retained


def compute_model_list(environ=None, previous_entries=None, *, anthropic_bridges=None):
    """Return LiteLLM model entries without reading secrets or doing writes."""
    environ = environ or os.environ
    global last_generation_notes
    last_generation_notes = []
    # Per-invocation sidecar: rates captured during this fetch cycle only.
    _LIVE_CATALOGUE_PRICES.clear()
    entries = []
    previous_entries = previous_entries or []
    previous_by_alias = {
        item.get("model_name"): item
        for item in previous_entries
        if isinstance(item, dict) and isinstance(item.get("model_name"), str)
    }
    # Keep modality discovery separate: these rows must never enter chat candidates.
    modality_entries = _modality_entries(environ)
    modality_names = {
        item["model_name"] for item in modality_entries if item["_alias_kind"] == "bare"
    }
    # Catalogue scope gate: free (default) emits only routes classified free
    # by provider and server of record, plus curated selections; full restores the whole enumerated
    # catalogue. Unknown values are a hard configuration error.
    scope = str(environ.get("DOTFILES_LITELLM_CATALOGUE_SCOPE", "free")).strip().lower()
    if scope not in {"free", "full"}:
        raise RuntimeError(
            f"unsupported DOTFILES_LITELLM_CATALOGUE_SCOPE {scope!r}: expected 'free' or 'full'"
        )
    _include_openrouter_free_twins(environ)
    providers = active_engines()
    engine_pools = {}
    for provider in providers:
        records = _safe_models(provider)
        if not records:
            # A first-pass failure may still recover on the strict retry; use
            # the recovered records before calculating engine equivalence so
            # Ollama aliases are suppressed consistently with the final pool.
            recovered = iter_engine_models_strict(provider)
            if recovered:
                records = recovered
        engine_pools[provider] = records
    # An oMLX checkpoint replaces its Ollama copy by normalized identity. Only
    # publishable chat records may suppress the equivalent Ollama route: an
    # unknown-type oMLX record can be excluded later, and suppressing its
    # healthy Ollama alternative would remove both routes.
    publishable_pools = [
        (
            provider,
            [model for model in records if _publishable_chat_record(provider, model)],
        )
        for provider, records in engine_pools.items()
    ]
    suppressed_ollama = engine_equivalent_names(publishable_pools)
    for provider in providers:
        raw_records = engine_pools.get(provider, [])
        models = _chat_model_names(provider, raw_records, suppressed_ollama)
        # Local-family shrink guard (R6 recovery discipline): a gate-ON
        # engine's discovery outage is UNKNOWN evidence, never a removal
        # decision — the ledger's served family entries are retained and the
        # gap is recorded honestly. Bare twins regenerate on the next healthy
        # pass, so a degraded host keeps its namespaced family only.
        if not models:
            # A filtered-empty pool is not a discovery outage: a host with only
            # specialized/embedding models must not resurrect retired chat
            # entries from the ledger. Only a strict discovery failure may do
            # that, so a healthy engine with no local models is not mistaken for
            # an outage.
            strict_records = iter_engine_models_strict(provider)
            if strict_records:
                raw_records = strict_records
                models = _chat_model_names(provider, raw_records, suppressed_ollama)
            metadata_unknown = provider == "omlx" and any(
                isinstance(model, dict) and model.get("model_type") == "unknown"
                for model in raw_records
            )
            retained = []
            if not models and (
                (not raw_records and strict_records is None) or metadata_unknown
            ):
                retained = [
                    item
                    for item in previous_entries
                    if isinstance(item, dict)
                    and str(item.get("model_name", "")).startswith(provider + "/")
                    and str(item.get("model_name", "")).rsplit("/", 1)[-1]
                    not in suppressed_ollama
                ]
            if retained:
                last_generation_notes.append(
                    f"{provider}: UNKNOWN local discovery unavailable; "
                    "ledger family retained (bare twins regenerate on recovery)"
                )
                entries.extend(
                    {
                        **item,
                        "_alias_kind": item.get("_alias_kind", "qualified"),
                        "_route_provenance": {"source_kind": "retained-ledger"},
                    }
                    for item in retained
                )
            if not models and provider != "ollama":
                # Other engines publish nothing else from local discovery.
                continue
            # ollama falls through: daemon cloud stubs publish separately.
        if provider == "ollama":
            local_base = get_ollama_local_base_url().rstrip("/")
            base = local_base[:-3] if local_base.endswith("/v1") else local_base
            cloud_models = [_model_name(item) for item in list_cloud_ollama_models()]
            # The regular engine pool excludes cloud stubs, but tolerate mixed
            # pools and preserve one pair of aliases per installed model.
            ollama_models = sorted(dict.fromkeys(models + cloud_models))
            for model in ollama_models:
                # Daemon cloud stubs bill against the Ollama plan — price
                # them; bare local names (user hardware) stay unpriced. Stubs
                # emit ONLY the ollama/-namespaced alias: the naked
                # '<id>:cloud' twin is a duplicate of the same daemon route.
                is_stub = model.endswith(":cloud") or model.endswith("-cloud")
                cloud_info = (
                    model_rates("ollama", model, f"ollama/{model}") if is_stub else None
                )
                entries.append(
                    _entry(
                        f"ollama/{model}",
                        f"ollama/{model}",
                        api_base=base,
                        model_info=cloud_info,
                    )
                )
                if not is_stub:
                    entries.append(
                        _entry(
                            model,
                            f"ollama/{model}",
                            api_base=base,
                            alias_kind="bare",
                        )
                    )
            continue
        endpoint = local_endpoint_for(provider, "openai")
        if endpoint is None:
            # The engine's protocol endpoint is unresolvable: UNKNOWN
            # evidence — retain the family rather than silently dropping it.
            retained = [
                item
                for item in previous_entries
                if isinstance(item, dict)
                and str(item.get("model_name", "")).startswith(provider + "/")
            ]
            if retained:
                last_generation_notes.append(
                    f"{provider}: UNKNOWN local endpoint unavailable; ledger family retained"
                )
                entries.extend(
                    {
                        **item,
                        "_alias_kind": item.get("_alias_kind", "qualified"),
                        "_route_provenance": {"source_kind": "retained-ledger"},
                    }
                    for item in retained
                )
            continue
        base_url, key_env = endpoint
        key_env = key_env if key_env and environ.get(key_env, "").strip() else None
        for model in models:
            entries.extend(
                [
                    _entry(
                        f"{provider}/{model}",
                        f"openai/{model}",
                        api_base=base_url,
                        key_env=key_env,
                    ),
                    _entry(
                        model,
                        f"openai/{model}",
                        api_base=base_url,
                        key_env=key_env,
                        alias_kind="bare",
                    ),
                ]
            )

    # These accounts may offer trials, free tiers or paid capacity depending on
    # model and entitlement. Only full-scope, expressly opted-in routes are
    # advertised; a key or curated name never establishes a zero-charge route.
    # Free-scope LiteLLM catalogues continue to fail closed.
    if scope == "full":
        for provider, base_url in selected_optional_providers(environ).items():
            wire_provider = "nvidia_nim" if provider == "nvidia-nim" else provider
            key_env = PROVIDER_ENDPOINTS[provider]["apiKeyEnv"]
            for model_id in provider_models(provider, environ):
                entries.append(
                    _entry(
                        f"{provider}/{model_id}",
                        f"{wire_provider}/{model_id}",
                        api_base=base_url,
                        key_env=key_env,
                    )
                )
    elif environ.get("DOTFILES_OPTIONAL_INFERENCE_PROVIDERS", "").strip():
        last_generation_notes.append(
            "Optional inference providers are not eligible for free-scope "
            "catalogue without independent recurring-zero-charge evidence"
        )

    if is_meridian_configured() and environ.get("MERIDIAN_API_KEY", "").strip():
        allowlist = (
            Path(__file__).resolve().parents[2]
            / "configs/opencode/anthropic-models.json"
        )
        model_ids = sorted(json.loads(allowlist.read_text(encoding="utf-8"))["models"])
        # Meridian's user-facing surface includes /v1, but the Anthropic wire
        # adapter appends /v1/messages itself (same shape as the direct
        # api.anthropic.com entry), so the wire base must be root-only.
        meridian_wire_base = get_meridian_base_url().rstrip("/")
        if meridian_wire_base.endswith("/v1"):
            meridian_wire_base = meridian_wire_base[: -len("/v1")]
        entries.extend(
            _entry(
                f"meridian/{model_id}",
                f"anthropic/{model_id}",
                api_base=meridian_wire_base,
                key_env="MERIDIAN_API_KEY",
                # Claude wires are priced here explicitly: models.dev rates
                # first, then the installed cost map — the bundled map only
                # aliases bare claude ids, so the namespaced lookup LiteLLM
                # runs at request time misses and logs $0 spend.
                model_info=model_rates("meridian", model_id, f"anthropic/{model_id}"),
            )
            for model_id in model_ids
        )

    # refs are loop-invariant (two JSON reads + a tiers.md regex pass per
    # call) — compute once instead of per provider iteration.
    refs = _registry_model_refs()
    clouds = {
        "openai": (
            "OPENAI_API_KEY",
            "openai/gpt-6-luna",
            "https://api.openai.com/v1",
        ),
        "google": (
            "GEMINI_API_KEY",
            "gemini/gemini-2.5-flash",
            None,
        ),
        "openrouter": (
            "OPENROUTER_API_KEY",
            "openrouter/openai/gpt-4o",
            PROVIDER_ENDPOINTS["openrouter"]["baseUrl"],
        ),
        "opencode": (
            PROVIDER_ENDPOINTS["opencode"]["apiKeyEnv"],
            "openai/gpt-6-luna",
            PROVIDER_ENDPOINTS["opencode"]["baseUrl"],
        ),
        "ollama-cloud": (
            "OLLAMA_API_KEY",
            "openai/gpt-oss:120b",
            "https://ollama.com/v1",
        ),
        "cerebras": (
            "CEREBRAS_API_KEY",
            "cerebras/llama-3.3-70b",
            PROVIDER_ENDPOINTS["cerebras"]["baseUrl"],
        ),
        "cohere": ("COHERE_API_KEY", "", PROVIDER_ENDPOINTS["cohere"]["baseUrl"]),
        "huggingface": ("HF_TOKEN", "", PROVIDER_ENDPOINTS["huggingface"]["baseUrl"]),
    }
    for provider, (key_env, model, base_url) in clouds.items():
        requested = {
            ref.split("/", 1)[1] for ref in refs if ref.startswith(provider + "/")
        }
        if provider == "google":
            requested = {model_id.removeprefix("models/") for model_id in requested}
        key = environ.get(key_env, "").strip()
        if provider == "openai" and not key:
            if (
                constants.get_litellm_oauth_gate(environ)
                and oauth_cache_expiry("chatgpt", environ) is not None
            ):
                verified = chatgpt_verified_openai_models(environ)
                for model_id in sorted(requested & verified):
                    entries.append(
                        _entry(
                            f"openai/{model_id}",
                            f"chatgpt/{model_id}",
                            # Subscription lanes price at the provider's API
                            # rates as an estimate so usage is comparable.
                            model_info=model_rates(
                                "openai", model_id, f"chatgpt/{model_id}"
                            ),
                        )
                    )
                for model_id in sorted(requested - verified):
                    last_generation_notes.append(
                        f"openai/{model_id}: subscription-transport candidate NOT verified — run litellm-oauth.py --provider chatgpt which verifies ids"
                    )
                if requested and not requested & verified:
                    last_generation_notes.append(
                        "openai: UNKNOWN no verified ChatGPT subscription models"
                    )
                continue
            last_generation_notes.extend(
                f"openai/{model_id}: UNKNOWN OPENAI_API_KEY is unset"
                for model_id in sorted(requested)
            )
            continue
        if not key:
            continue
        if provider == "opencode":
            try:
                catalogue_snapshot = _live_catalogue_snapshot(
                    provider, key, PROVIDER_ENDPOINTS[provider]["baseUrl"]
                )
                confirmed = set(catalogue_snapshot["models"])
            except LiveCatalogueError:
                last_generation_notes.append(
                    "opencode: UNKNOWN; configured catalogue not accepted as live evidence"
                )
                retained = _retained_ledger_families(
                    provider,
                    previous_entries,
                    key_env=None,
                    expected_api_base=None,
                )
                entries.extend(retained)
                continue
        elif provider in LIVE_CATALOGUE_PROVIDERS and provider != "poolside":
            live_base = PROVIDER_ENDPOINTS.get(provider, {}).get("baseUrl", base_url)
            try:
                catalogue_snapshot = _live_catalogue_snapshot(provider, key, live_base)
                confirmed = set(catalogue_snapshot["models"])
            except LiveCatalogueError:
                last_generation_notes.append(
                    f"{provider}: UNKNOWN; ledger family retained"
                )
                # Unknown live evidence cannot revoke a model already served;
                # previously verified families persist only while their
                # upstream binding and credential policy remain valid.
                if provider in RETENTION_NAMESPACES:
                    expected_base = (
                        PROVIDER_ENDPOINTS.get(provider, {}).get("baseUrl", base_url)
                        if provider == "poolside"
                        else None
                    )
                    retained = _retained_ledger_families(
                        provider,
                        previous_entries,
                        key_env=key_env,
                        expected_api_base=expected_base,
                    )
                else:
                    retained = _retained_ledger_families(
                        provider,
                        previous_entries,
                        key_env=None,
                        expected_api_base=None,
                    )
                entries.extend(retained)
                continue
        else:
            confirmed = set()
            catalogue_snapshot = None
        # Canonicalize confirmed ids to the bare gateway-alias spelling so the
        # comparison matches how requested ids are collected (strips models/
        # and :free transport spellings).
        # Keep the raw catalogue ids: the free scope needs the upstream
        # ':free' spelling, which canonicalization intentionally removes.
        raw_confirmed = set(confirmed)
        confirmed = {canonical_allowlist_key(item) for item in confirmed}
        # Compare in the bare gateway-alias space on BOTH sides: requested
        # carries upstream spellings like ':free' or 'models/' that the
        # canonicalized confirmed set never contains.
        canonical_requested = {
            canonical_allowlist_key(model_id) for model_id in requested
        }
        for model_id in sorted(canonical_requested - confirmed):
            last_generation_notes.append(
                f"{provider}/{model_id}: UNKNOWN registry reference is not in catalogue/allowlist"
            )
        if scope == "free":
            # Free scope: emit only curated selections (allowlist/TIERS
            # references). OpenRouter and the cloud-capable local daemon
            # additionally keep upstream ids whose raw catalogue spelling
            # identifies them (':free' suffix / ':cloud' stubs).
            curated = confirmed & canonical_requested
            if provider in ("openrouter", "ollama-cloud"):
                # Curated keys are bare canonical ids; map them back to the
                # matching raw upstream spelling so only ONE alias per model
                # is emitted. Upstream may carry bare and suffixed spellings
                # of the same model under one canonical key — prefer the
                # longer (transport-suffixed) spelling deterministically so
                # ':free' models never also emit a bare paid-route twin.
                raw_upstream_by_key = {}
                for item in sorted(raw_confirmed):
                    key = canonical_allowlist_key(item)
                    held = raw_upstream_by_key.get(key)
                    if held is None or len(item) > len(held):
                        raw_upstream_by_key[key] = item
                curated = {raw_upstream_by_key.get(item, item) for item in curated}
                if provider == "openrouter" and _include_openrouter_free_twins(environ):
                    curated |= {
                        item
                        for item in raw_confirmed
                        if item.endswith(":free")
                        and classify_free_route(
                            f"openrouter/{item}",
                            "openrouter",
                            "live-catalogue",
                            "catalogue",
                        )["classification"]
                        == "free-classified"
                    }
                confirmed_models = curated
            else:
                confirmed_models = curated
        else:
            confirmed_models = confirmed
        if not confirmed_models:
            last_generation_notes.append(f"{provider}: UNKNOWN (no confirmed models)")
            continue
        if provider in LIVE_CATALOGUE_PROVIDERS:
            retained = []
            # Requested-absent retention honours every alias namespace the
            # provider owns (cohere keeps BOTH the cohere_chat/<id> wire and
            # the canonically-spelled cohere/<id> twin; other providers keep
            # their single spelling) so a temporarily delisted selection
            # cannot strand a saved Slim preset on one spelling only.
            namespaces = RETENTION_NAMESPACES.get(
                provider, (_provider_alias_prefix(provider),)
            )
            for alias, previous in previous_by_alias.items():
                if not isinstance(alias, str) or not alias.startswith(namespaces):
                    continue
                for ns in namespaces:
                    if alias.startswith(ns):
                        model_id = alias[len(ns) :]
                        break
                else:  # pragma: no cover - startswith(namespaces) guarantees a hit
                    continue
                if (
                    canonical_allowlist_key(model_id) in canonical_requested
                    and canonical_allowlist_key(model_id) not in confirmed
                ):
                    retained.append(
                        {
                            **previous,
                            "_alias_kind": "qualified",
                            "_upstream_ref": previous.get("litellm_params", {}).get(
                                "model", ""
                            ),
                            "_route_provenance": {"source_kind": "retained-ledger"},
                        }
                    )
            entries.extend(retained)
        for model_id in sorted(confirmed_models):
            if provider == "cohere":
                alias = wire_model = f"cohere_chat/{model_id}"
            elif provider == "huggingface":
                alias = wire_model = f"huggingface/{model_id}"
            elif provider == "cerebras":
                alias = wire_model = f"cerebras/{model_id}"
            elif provider == "google":
                alias = f"google/models/{model_id.removeprefix('models/')}"
                wire_model = f"gemini/{model_id.removeprefix('models/')}"
            else:
                alias = f"{provider}/{model_id}"
                wire_model = f"openai/{model_id}"
            model_info = None
            if provider == "openrouter":
                model_info = openrouter_pricing_for(model_id)
            if model_info is None:
                # Live-sidecar pricing wins; otherwise models.dev rates and
                # finally the installed LiteLLM cost map. Free and
                # subscription rows stay honest ($0 by live rates;
                # unpriced by design respectively).
                model_info = model_rates(provider, model_id, wire_model)
            entries.append(
                _entry(
                    alias,
                    wire_model,
                    api_base=(
                        None
                        if provider in ("cohere", "huggingface", "cerebras", "google")
                        else PROVIDER_ENDPOINTS.get(provider, {}).get(
                            "baseUrl", base_url
                        )
                    ),
                    key_env=key_env,
                    model_info=model_info,
                    upstream_host=provider,
                    upstream_model_id=(
                        f"cohere/{model_id}" if provider == "cohere" else model_id
                    ),
                    source_kind="live-catalogue",
                    metadata_model_id=model_id,
                    metadata_provider=provider,
                    observed_at=(catalogue_snapshot or {}).get("observed_at"),
                    expires_at=(catalogue_snapshot or {}).get("expires_at"),
                )
            )
            if provider == "cohere":
                # Canonically-spelled companion alias (mirrors the
                # anthropic/ meridian twin): slim selections and audits
                # reference cohere/<id> while the wire is cohere_chat/<id>.
                entries.append(
                    _entry(
                        f"cohere/{model_id}",
                        f"cohere_chat/{model_id}",
                        key_env=key_env,
                        model_info=model_info,
                        upstream_host=provider,
                        upstream_model_id=f"cohere/{model_id}",
                        source_kind="live-catalogue",
                        metadata_model_id=model_id,
                        metadata_provider=provider,
                        observed_at=(catalogue_snapshot or {}).get("observed_at"),
                        expires_at=(catalogue_snapshot or {}).get("expires_at"),
                    )
                )
            # Only confirmed direct API-key OpenAI routes may publish service
            # lanes; OAuth entries use chatgpt/ and never reach this branch.
            if (
                provider == "openai"
                and key_env == "OPENAI_API_KEY"
                and base_url
                == PROVIDER_ENDPOINTS.get("openai", {}).get(
                    "baseUrl", "https://api.openai.com/v1"
                )
                and environ.get("OPENAI_API_KEY", "").strip()
                and environ.get(OPENAI_SERVICE_LANES_ENV, "0") == "1"
                and model_id in OPENAI_SERVICE_LANE_MODELS
            ):
                base_entry = entries[-1]
                standard = model_info or model_rates("openai", model_id, wire_model)
                for lane in ("flex", "fast"):
                    lane_info = _scaled_openai_lane_info(standard, lane)
                    lane_alias = f"{alias}-{lane}"
                    if f"{model_id}-{lane}" in confirmed_models or any(
                        item["model_name"] == lane_alias for item in entries
                    ):
                        raise ValueError(
                            f"OpenAI service-lane alias collision: {lane_alias}"
                        )
                    entries.append(
                        _entry(
                            lane_alias,
                            wire_model,
                            api_base=base_entry["litellm_params"].get("api_base"),
                            key_env="OPENAI_API_KEY",
                            model_info=lane_info,
                            service_tier=lane,
                        )
                    )
    if environ.get("POOLSIDE_API_KEY", "").strip():
        poolside_requested = {
            ref.split("/", 1)[1]
            for ref in refs
            if ref.startswith(_POOLSIDE_ALIAS_PREFIX)
        }
        try:
            poolside_models = _live_catalogue(
                "poolside",
                environ["POOLSIDE_API_KEY"].strip(),
                PROVIDER_ENDPOINTS["poolside"]["baseUrl"],
            )
        except LiveCatalogueError:
            # Same retention contract as the provider loop's outage handler:
            # previously verified poolside families persist while their
            # upstream binding and credential policy remain valid.
            last_generation_notes.append("poolside: UNKNOWN; ledger family retained")
            entries.extend(
                _retained_ledger_families(
                    "poolside",
                    previous_entries,
                    key_env="POOLSIDE_API_KEY",
                    expected_api_base=PROVIDER_ENDPOINTS["poolside"]["baseUrl"],
                )
            )
        else:
            confirmed = {
                model_id.removeprefix(_POOLSIDE_ALIAS_PREFIX)
                for model_id in poolside_models
                if model_id.startswith(_POOLSIDE_ALIAS_PREFIX)
            }
            selected = confirmed & poolside_requested if scope == "free" else set()
            if scope == "full":
                selected = confirmed
            # Requested-absent retention mirrors the provider-loop contract:
            # a temporarily delisted but still-registry-requested poolside
            # selection stays served (stable alias mapping across catalogue
            # changes and restarts).
            for alias, previous in previous_by_alias.items():
                if not isinstance(alias, str) or not alias.startswith(
                    _POOLSIDE_ALIAS_PREFIX
                ):
                    continue
                model_id = alias[len(_POOLSIDE_ALIAS_PREFIX) :]
                if (
                    canonical_allowlist_key(model_id)
                    in {canonical_allowlist_key(ref) for ref in poolside_requested}
                    and canonical_allowlist_key(model_id) not in confirmed
                ):
                    entries.append(
                        {
                            **previous,
                            "_alias_kind": "qualified",
                            "_upstream_ref": previous.get("litellm_params", {}).get(
                                "model", ""
                            ),
                            "_route_provenance": {"source_kind": "retained-ledger"},
                        }
                    )
            for model_id in sorted(selected):
                entries.append(
                    _entry(
                        f"poolside/{model_id}",
                        # Poolside is not a native LiteLLM provider; the
                        # generic OpenAI-compatible client (openai/ prefix +
                        # api_base) is the only wire shape the router keeps.
                        # Poolside's API expects the model id WITH its
                        # provider prefix (catalogue ids are poolside/…),
                        # matching the OpenRouter-hosted free variants.
                        f"openai/poolside/{model_id}",
                        api_base=PROVIDER_ENDPOINTS["poolside"]["baseUrl"],
                        key_env="POOLSIDE_API_KEY",
                        model_info=(
                            {
                                **POOLSIDE_ROUTED_MODEL_INFO,
                                "max_input_tokens": conservative_limit(
                                    (
                                        previous_by_alias.get(
                                            f"poolside/{model_id}", {}
                                        )
                                        .get("litellm_params", {})
                                        .get("model_info")
                                        or {}
                                    ).get("max_input_tokens"),
                                    POOLSIDE_ROUTED_MODEL_INFO["max_input_tokens"],
                                ),
                                "max_output_tokens": conservative_limit(
                                    (
                                        previous_by_alias.get(
                                            f"poolside/{model_id}", {}
                                        )
                                        .get("litellm_params", {})
                                        .get("model_info")
                                        or {}
                                    ).get("max_output_tokens"),
                                    POOLSIDE_ROUTED_MODEL_INFO["max_output_tokens"],
                                ),
                            }
                            if f"poolside/{model_id}" == POOLSIDE_ROUTED_MODEL_ID
                            else None
                        ),
                    )
                )

    # Anthropic coverage comes solely from the meridian block above; the
    # clouds loop has no anthropic entry because no ref collector emits
    # anthropic/-prefixed ids (slim anthropic selections translate to
    # meridian/<id>). Keep the signal honest: silent when meridian covers
    # it, distinctive when an Anthropic key exists without meridian.
    anthropic_key = environ.get("ANTHROPIC_API_KEY", "").strip()
    meridian_key = environ.get("MERIDIAN_API_KEY", "").strip()
    meridian_covered = is_meridian_configured() and bool(meridian_key)
    if anthropic_key and meridian_covered:
        last_generation_notes.append("anthropic: covered by meridian aliases")
    elif anthropic_key and not meridian_covered:
        last_generation_notes.append(
            "anthropic: UNKNOWN configured but no meridian gateway — anthropic selections have no gateway alias (set MERIDIAN_API_KEY)"
        )

    oauth_models = {
        "github_copilot": ("gpt-6.1-terra",),
        "chatgpt": ("gpt-6.1-terra",),
    }
    for provider, model_ids in oauth_models.items():
        if not constants.get_litellm_oauth_gate(environ):
            last_generation_notes.append(
                f"OAuth provider {provider} withheld: DOTFILES_LITELLM_OAUTH_PROVIDERS=0 — set =1 only on machines where proxy device-flow pauses are acceptable"
            )
            continue
        if oauth_cache_expiry(provider, environ) is None:
            last_generation_notes.append(
                f"{provider}: OAuth token cache absent/expired — run litellm-oauth.py --provider {provider}"
            )
            continue
        for model_id in model_ids:
            alias = (
                f"github-copilot/{model_id}"
                if provider == "github_copilot"
                else f"{provider}/{model_id}"
            )
            entries.append(
                _entry(
                    alias,
                    (
                        f"github_copilot/{model_id}"
                        if provider == "github_copilot"
                        else f"{provider}/{model_id}"
                    ),
                )
            )
            last_generation_notes.append(
                f"{alias}: OAuth candidate alias — local OAuth cache present, but provider entitlement and adapter acceptance are UNKNOWN until a bounded request verifies this provider/model pair"
            )
    chat_names = {item["model_name"] for item in entries}
    collision = chat_names & modality_names
    if collision:
        raise ValueError(f"chat/modality model_name collision: {sorted(collision)}")
    entries.extend(modality_entries)
    try:
        routing_port = int(environ.get("LITELLM_PORT", "4000"))
    except (TypeError, ValueError):
        routing_port = 4000
    qualified = {
        item["model_name"] for item in entries if item["_alias_kind"] == "qualified"
    }
    bare_upstreams = {}
    for item in entries:
        if item["_alias_kind"] == "bare":
            bare_upstreams.setdefault(item["model_name"], set()).add(
                item["_upstream_ref"]
            )
    unambiguous_bare = {
        alias
        for alias, upstreams in bare_upstreams.items()
        if len(upstreams) == 1 and alias not in qualified
    }
    seen_qualified = set()
    seen_bare = set()
    filtered = []
    for item in entries:
        alias = item["model_name"]
        if item["_alias_kind"] == "qualified":
            if alias in seen_qualified:
                continue
            seen_qualified.add(alias)
        else:
            if alias not in unambiguous_bare or alias in seen_bare:
                continue
            seen_bare.add(alias)
        filtered.append(item)
    entries = sorted(filtered, key=lambda item: item["model_name"])
    entries, bridge_notes = apply_anthropic_bridges(entries, anthropic_bridges or {})
    last_generation_notes.extend(bridge_notes)
    validate_routing_entries(entries, port=routing_port)
    for item in entries:
        item.pop("_alias_kind", None)
        item.pop("_upstream_ref", None)
    return entries


def apply_anthropic_bridges(model_list_rows, bridges):
    """Bind Claude-3p aliases to exact or explicitly canonical served rows."""
    rows = list(model_list_rows)
    by_name = {row.get("model_name"): row for row in rows if isinstance(row, dict)}
    additions = []
    warnings = []
    for preset, roles in sorted(bridges.items()):
        for role, wire_model in sorted(roles.items()):
            target = by_name.get(wire_model)
            canonical = None
            if target is None:
                canonical = canonical_served_bridge_target(wire_model)
                if canonical is not None:
                    target = by_name.get(canonical)
            if target is None:
                warnings.append(
                    f"anthropic bridge {preset}/{role} withheld: target {wire_model!r} is not generated"
                )
                continue
            alias = f"anthropic/claude-{preset}-{role}"
            candidate = copy.deepcopy(target)
            candidate["model_name"] = alias
            if canonical and canonical != wire_model:
                # Audit provenance belongs to the deployment's model_info,
                # not litellm_params, which the router forwards to providers.
                model_info = dict(candidate.get("model_info") or {})
                model_info.pop("id", None)
                model_info["canonical_bridge_source"] = wire_model
                candidate["model_info"] = model_info
            if alias in by_name:
                existing = by_name[alias]
                if existing.get("litellm_params") != candidate.get(
                    "litellm_params"
                ) or existing.get("model_info") != candidate.get("model_info"):
                    raise ValueError(
                        f"Claude bridge alias {alias} collides with a different route"
                    )
                continue
            additions.append(candidate)
            by_name[alias] = candidate
    rows.extend(additions)
    return sorted(rows, key=lambda item: item["model_name"]), warnings


def render_config(environ=None, entries=None):
    environ = environ or os.environ
    if entries is None:
        entries = compute_model_list(environ)
    try:
        routing_port = int(environ.get("LITELLM_PORT", "4000"))
    except (TypeError, ValueError):
        routing_port = 4000
    validate_routing_entries(entries, port=routing_port)
    lines = ["model_list:" if entries else "model_list: []"]
    for entry in entries:
        params = entry["litellm_params"]
        routed_poolside_info = (
            params.get("model_info")
            if entry.get("model_name") == POOLSIDE_ROUTED_MODEL_ID
            else None
        )
        lines.extend(
            [
                f'  - model_name: {json.dumps(entry["model_name"])}',
                "    litellm_params:",
            ]
        )
        for key, value in params.items():
            if key == "model_info" and routed_poolside_info is not None:
                continue
            if key == "api_key":
                lines.append(f"      {key}: {value}")
            else:
                lines.append(f"      {key}: {json.dumps(value)}")
        if routed_poolside_info is not None:
            lines.append(f"    model_info: {json.dumps(routed_poolside_info)}")
        elif entry.get("model_info") is not None:
            lines.append(f"    model_info: {json.dumps(entry['model_info'])}")
    lines.extend(
        [
            "litellm_settings:",
            "  drop_params: true",
            # Upstream defaults litellm.telemetry=True (anonymous PostHog usage
            # events); the documented config-level opt-out is telemetry: false.
            "  telemetry: false",
            "general_settings:",
            "  master_key: os.environ/LITELLM_MASTER_KEY",
            "  database_url: os.environ/DATABASE_URL",
            "",
        ]
    )
    return "\n".join(lines)


def write_config(path, environ=None, entries=None):
    from free_route_manifest import (
        build_manifest,
        expected_config_routes,
        write_manifest,
    )

    path = Path(path)
    if entries is None:
        entries = compute_model_list(environ)
    manifest_path = path.with_name("free-route-manifest.json")
    projection_path = path.with_name("free-route-config.json")
    # Writing configuration is not a new catalogue observation.
    manifest = build_manifest(entries)
    projection = {
        "config_binding_sha256": manifest["config_binding_sha256"],
        "routes": expected_config_routes(entries),
    }
    rendered = render_config(environ, entries)
    unchanged = path.exists() and path.read_text(encoding="utf-8") == rendered
    if unchanged:
        write_manifest(manifest_path, manifest)
        write_manifest(projection_path, projection)
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or (path.exists() and path.stat().st_nlink != 1):
        raise ValueError(f"refusing unsafe LiteLLM config target: {path}")
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=".litellm.", text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(rendered)
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise
    write_manifest(manifest_path, manifest)
    write_manifest(projection_path, projection)
    ledger_path = previous_entries_ledger_path(path)
    fd, ledger_temp = tempfile.mkstemp(dir=path.parent, prefix=".litellm-models.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(entries, handle, sort_keys=True, indent=2)
            handle.write("\n")
        os.replace(ledger_temp, ledger_path)
    except BaseException:
        try:
            os.unlink(ledger_temp)
        except FileNotFoundError:
            pass
        raise
    return True


def previous_entries_ledger_path(config_path):
    """Companion JSON ledger alongside the deployed YAML config."""
    path = Path(config_path)
    return path.parent / (path.stem + ".models.json")


def read_previous_entries(config_path):
    """Read previously deployed model entries from the stdlib JSON ledger.

    The ledger is written beside the config on every successful generation;
    it must exist for retention. Reads stay stdlib-only: the deploy template's
    interpreter has no PyYAML.
    """
    ledger = previous_entries_ledger_path(config_path)
    if not ledger.is_file():
        return []
    try:
        entries = json.loads(ledger.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return entries if isinstance(entries, list) else []


def stage_backup_entries(backup_path, authorized_entries, environ=None):
    """Stage backup aliases only where current caller-supplied authorization exists."""
    backup = Path(backup_path)
    if not backup.is_file():
        raise FileNotFoundError(f"LiteLLM recovery backup is unavailable: {backup}")
    text = backup.read_text(encoding="utf-8")
    return stage_backup_text(text, authorized_entries, environ=environ)


def stage_backup_text(text, authorized_entries, environ=None):
    """Stage restricted backup YAML, using only independently authorized routes."""
    lines = text.splitlines()
    if not lines or lines[0] not in {"model_list:", "model_list: []"}:
        raise ValueError("unsupported LiteLLM recovery document header")
    index = 1
    while index < len(lines) and lines[index].startswith("  - model_name: "):
        index += 1
        if index >= len(lines) or lines[index] != "    litellm_params:":
            raise ValueError("truncated LiteLLM recovery entry")
        index += 1
        while index < len(lines) and lines[index].startswith("      "):
            index += 1
        if index < len(lines) and lines[index].startswith("    model_info: "):
            metadata = json.loads(lines[index].removeprefix("    model_info: "))
            if not isinstance(metadata, dict):
                raise ValueError("unsupported LiteLLM recovery model metadata")
            # Backup metadata never grants routes or overrides current authorization.
            index += 1
    if index >= len(lines) or lines[index] != "litellm_settings:":
        raise ValueError("truncated or malformed LiteLLM recovery model list")
    expected_tail = [
        "litellm_settings:",
        "  drop_params: true",
        "  telemetry: false",
        "general_settings:",
        "  master_key: os.environ/LITELLM_MASTER_KEY",
        "  database_url: os.environ/DATABASE_URL",
    ]
    if lines[index : index + len(expected_tail)] != expected_tail or any(
        line.strip() for line in lines[index + len(expected_tail) :]
    ):
        raise ValueError("unsupported or trailing LiteLLM recovery document content")
    entries = []
    matches = re.findall(
        r'^  - model_name: ("(?:[^"\\]|\\.)*")\n    litellm_params:\n((?:      [^\n]+\n)+)',
        text,
        re.MULTILINE,
    )
    if not matches and text.strip() != "model_list: []":
        raise ValueError("unsupported or empty LiteLLM recovery backup")
    if len(matches) != sum(line.startswith("  - model_name: ") for line in lines):
        raise ValueError("incomplete LiteLLM recovery entry")
    for model_name, params in matches:
        parsed = {}
        for line in params.splitlines():
            key, separator, value = line.strip().partition(": ")
            if not separator:
                raise ValueError("unsupported LiteLLM backup parameter syntax")
            parsed[key] = value if key == "api_key" else json.loads(value)
        entries.append({"model_name": json.loads(model_name), "litellm_params": parsed})
    backup_aliases = {entry["model_name"]: entry for entry in entries}
    authorized = {
        entry["model_name"]: entry
        for entry in authorized_entries
        if isinstance(entry, dict) and isinstance(entry.get("model_name"), str)
    }
    candidate = [authorized[alias] for alias in backup_aliases if alias in authorized]
    if not candidate:
        raise ValueError("backup contains no currently authorized model aliases")
    missing = sorted(set(authorized) - set(backup_aliases))
    if missing:
        logger.warning(
            "Authorized routes absent from recovery backup: %s", ", ".join(missing)
        )
    return render_config(environ=environ, entries=candidate), candidate


def write_previous_entries(config_path, entries):
    """Persist the deployed model entries to the companion JSON ledger."""
    ledger = previous_entries_ledger_path(config_path)
    if not ledger.parent.exists():
        ledger.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(dir=ledger.parent, prefix=".models.", text=True)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(list(entries or []), handle, indent=2, sort_keys=True)
        handle.write("\n")
    os.replace(temp_name, ledger)
    return True
