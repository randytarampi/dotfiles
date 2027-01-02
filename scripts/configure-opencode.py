#!/usr/bin/env python3
"""
Configure OpenCode Helper.
Constructs the opencode.json configuration based on presets, mode, local Ollama, and templates.
Also registers the voice plugin in cli.json (v2 TUI-client home) via configure-opencode-voice.py.
"""

from __future__ import annotations

import sys
import json
import argparse
import os
import re
import shutil
import subprocess  # nosec B404 - managed script/gateway orchestration; no shell, env-staged
import tempfile
import stat
from pathlib import Path

SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
LIB_DIR = SCRIPT_DIR if SCRIPT_DIR.endswith("lib") else os.path.join(SCRIPT_DIR, "lib")
if LIB_DIR not in sys.path:
    sys.path.insert(0, LIB_DIR)

import logger  # noqa: E402 -- local imports follow the scripts/lib sys.path bootstrap.
import opencode_host  # noqa: E402 -- local import follows the bootstrap.
from constants import (  # noqa: E402 -- local import follows bootstrap.
    OPENCODE_V2_COMPATIBLE_PROVIDER_PACKAGE,
    get_litellm_proxy_mode,
    get_ollama_local_base_url,
    is_meridian_configured,
)
from litellm_aliases import (  # noqa: E402
    canonical_allowlist_key,
    resolve_alias,
)
from litellm_route_preflight import (  # noqa: E402 -- scripts/lib bootstrap.
    authorize_gateway_client,
)
from model_catalogues import get_models  # noqa: E402 -- scripts/lib bootstrap.
from ai_models import (  # noqa: E402 -- scripts/lib bootstrap.
    is_ollama_decision_model_name,
    is_specialized_model_name,
)
from litellm_config import _registry_model_refs  # noqa: E402 -- scripts/lib bootstrap.
from opencode_config import (  # noqa: E402 -- local import follows bootstrap.
    get_available_tiers,
    build_tier_args,
    get_preset_providers,
    get_slim_config_path,
    normalize_marketplace_activation,
)
from env import load_env  # noqa: E402 -- local import follows bootstrap.
from caddy_domains import load_domains  # noqa: E402 -- local import follows bootstrap.
from tier_resolve import (  # noqa: E402 -- local import follows bootstrap.
    list_local_ollama_models,
    resolve_local_hint,
    servable_local_routes,
)
from tier_registry import (  # noqa: E402
    excludes_local_ollama,
    filter_role_overrides,
    is_max_mixed_preset,
    is_ollama_cloud_only_preset,
    is_pro_mixed_preset,
)

from local_engines import (  # noqa: E402 -- local import follows bootstrap.
    engine_gate_active,
    iter_engine_discovery,
    local_endpoint_for,
    local_provider_block,
    resolve_engine,
    url_is_loopback,
)
from basic_memory_ownership import ensure_basic_memory_ownership  # noqa: E402
from mcp_retirement import (  # noqa: E402
    RETIRED_MCP_NAMES,
    find_opencode_managed_entries,
    retire_opencode_mcp,
)
from opencode_plugins import (  # noqa: E402  # sys.path bootstrap above is intentional.
    active_plugin_specs,
    context_mode_permission_rules,
    plugin_specs,
)
from models_dev import (  # noqa: E402 -- local import follows bootstrap.
    fetch_models_dev,
    get_ollama_context_length,
    get_ollama_modalities,
    build_model_entry,
)
from cli_helpers import (  # noqa: E402 -- local import follows bootstrap.
    add_common_args,
    add_data_policy_args,
    add_skip_arg,
    add_model_override_args,
    add_min_reasoning_embedding_arg,
    enable_data_policy_cli,
    forward_common_args,
    forward_data_policy_args,
    forward_model_override_args,
    forward_min_reasoning_embedding_arg,
    parse_skip,
    preset_choice_type,
)
from generation_lock import (  # noqa: E402 -- local import follows bootstrap.
    with_generation_lock,
)
from unavailable_presets import (  # noqa: E402
    DISABLED_PRESETS,
    reject_disabled_preset,
    without_disabled_presets,
)
from provider_endpoints import (  # noqa: E402 -- local import follows bootstrap.
    apply_policy_preset_balance,
    filter_allowlist_models,
    mistral_preset_region_error,
    model_ref_is_nonstandard,
    model_ref_policy_allowed,
    ISOLATED_PRESET_PROVIDERS,
    POLICY_BALANCED_PRESETS,
    POOLSIDE_ROUTED_CONTEXT,
    POOLSIDE_ROUTED_MODEL_ID,
    POOLSIDE_ROUTED_OUTPUT,
    conservative_limit,
    PROVIDER_ENDPOINTS,
    provider_models,
    selected_optional_providers,
)
from free_preset_registry import PRESETS as DYNAMIC_FREE_PRESETS  # noqa: E402
from free_preset_runtime import prepare_dynamic_free_registry  # noqa: E402
from context_window import (  # noqa: E402 -- local import follows bootstrap.
    configured_client_ceiling,
    ollama_server_cap,
    resolve_context_window,
    resolve_local_context,
    resolve_output_tokens,
)

DEFAULT_CADDY_ZONES_CONFIG = "~/.config/caddy/ddns-zones.json"


def expand_path(path_value: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(path_value)))


def build_opencode_server_config() -> dict[str, object] | None:
    """Retained compatibility seam; the v2 web service owns this config now."""
    return None


def local_model_limits(status, ceiling=None):
    """Resolve OpenCode limit.context/limit.output for a local model.

    Uses the selected engine's reported native window, capped by the
    per-host client ceiling. Unknown native context falls back to the shared
    32768 floor; the output budget keeps an 8K reserve and 32K cap.
    """
    status = status if isinstance(status, dict) else {}
    native = (
        status.get("model_context_length")
        or status.get("max_context_window")
        or status.get("context_length")
        or status.get("max_model_len")
    )
    context = resolve_context_window(
        native,
        configured_client_ceiling() if ceiling is None else ceiling,
    )
    return {
        "context": context,
        "output": resolve_output_tokens(context, status.get("max_tokens")),
    }


def local_ollama_context(native):
    """Effective context for a local Ollama model, including unknown native."""
    return resolve_local_context(
        native,
        client_ceiling=configured_client_ceiling(default=None),
        server_cap=ollama_server_cap(),
    )


def build_local_provider(
    provider: str, models: list[dict], *, check_health: bool = True
) -> dict[str, object] | None:
    """Build an OpenCode local-engine provider from the shared registry."""
    if not engine_gate_active(provider):
        return None
    engine = resolve_engine(provider)
    chat_types = engine.get("chat_model_types") if engine else None
    if chat_types:
        models = [model for model in models if model.get("model_type") in chat_types]
    if not models:
        return None

    def _model_entry(model: dict) -> dict[str, object]:
        # Enrich modalities from the engine's own metadata so OpenCode's
        # client-side attachment gating accepts images for vision-capable
        # models (same mapping the Ollama path uses: vision → image).
        # OpenCode treats custom provider entries without `modalities` as
        # text-only before any API call, even when the backend accepts them.
        entry: dict[str, object] = {"name": model["name"]}
        lookup = engine.get("metadata_lookup") if engine else None
        caps_fn = engine.get("metadata_capabilities") if engine else None
        status = {}
        if lookup:
            try:
                status = lookup(model["name"]) or {}
            except Exception:
                status = {}
        if caps_fn:
            try:
                capabilities = set(caps_fn(status) or [])
            except Exception:
                capabilities = set()
            input_modalities = ["text"]
            if "vision" in capabilities:
                input_modalities.append("image")
            if "audio" in capabilities:
                input_modalities.append("audio")
            if len(input_modalities) > 1:
                entry["modalities"] = {
                    "input": input_modalities,
                    "output": ["text"],
                }
        entry["limit"] = local_model_limits(status)
        return entry

    return local_provider_block(
        provider,
        {model["name"]: _model_entry(model) for model in models},
        check_health=check_health,
    )


def _admit_direct_local(config, owner, model):
    """Admit one unwrapped local selection through discovery evidence."""
    label = f"{owner}/{model}"
    if model.endswith(":cloud") or "-cloud" in model:
        raise RuntimeError(
            f"Direct local selection {label} is a cloud stub, not an installed local "
            "model"
        )
    disabled = config.get("disabled_providers") or []
    if owner in disabled:
        raise RuntimeError(
            f"Direct local selection {label} targets a disabled provider; enable it "
            "explicitly before selecting it"
        )
    providers = config.setdefault("providers", {})
    provider = providers.get(owner)
    settings = (provider or {}).get("settings") or {}
    existing_base = settings.get("baseURL") or settings.get("baseUrl")
    if existing_base and not url_is_loopback(existing_base):
        raise RuntimeError(
            f"Direct local selection {label} has a non-loopback provider endpoint: "
            f"{existing_base}"
        )
    engine_endpoint = local_endpoint_for(owner, "openai")
    if not engine_endpoint or not url_is_loopback(engine_endpoint[0]):
        raise RuntimeError(
            f"Direct local selection {label} has no loopback engine endpoint"
        )
    if not engine_gate_active(owner):
        raise RuntimeError(
            f"Direct local selection {label} requires the {owner} engine gate"
        )
    discovery = iter_engine_discovery(owner)
    if discovery.status != "ok_models":
        raise RuntimeError(
            f"Direct local selection {label} cannot verify installed models: "
            f"{discovery.reason or discovery.status}"
        )
    record = next(
        (item for item in discovery.records if item.get("name") == model), None
    )
    if record is None:
        raise RuntimeError(
            f"Direct local selection {label} is not an installed, discovered model"
        )
    canonical = build_local_provider(owner, [record], check_health=False)
    if not canonical or not url_is_loopback(
        (canonical.get("settings") or {}).get("baseURL", "")
    ):
        raise RuntimeError(
            f"Direct local selection {label} has no loopback provider block"
        )
    canonical_base = canonical["settings"]["baseURL"]
    if existing_base and existing_base.rstrip("/") != canonical_base.rstrip("/"):
        raise RuntimeError(
            f"Direct local selection {label} targets a provider endpoint that does "
            f"not match discovery: {existing_base} != {canonical_base}"
        )
    if provider is None:
        providers[owner] = canonical
    else:
        merged = provider.setdefault("settings", {})
        merged.setdefault("baseURL", canonical_base)
        provider.setdefault("package", canonical.get("package"))
        provider.setdefault("name", canonical.get("name", owner))
        provider.setdefault("models", {}).setdefault(model, canonical["models"][model])
        final_base = merged.get("baseURL") or merged.get("baseUrl") or ""
        if not url_is_loopback(final_base) or final_base.rstrip(
            "/"
        ) != canonical_base.rstrip("/"):
            raise RuntimeError(
                f"Direct local selection {label} final provider endpoint is not the "
                f"discovered loopback endpoint: {final_base or 'missing'}"
            )


def register_local_provider(config: dict, provider: str, block: dict | None) -> None:
    """Register a local-engine provider in any generated config branch."""
    if block:
        config["providers"][provider] = block


def _native_permissions(external_dir_permissions, legacy_permission=None):
    """Build the native v2 ordered permissions array.

    v2 evaluates ordered rules with last-match-wins, so the broad
    external_directory ask-all rule leads and the narrower temp-directory
    allow rules follow to win the last match (restoring the v1 behaviour of
    prompting for external paths except the trusted temp dirs). A legacy
    v1 permission map handed to this helper directly (internal callers and
    tests) is converted last; the emitter itself no longer constructs one.
    """
    actions = {"bash": "shell", "task": "subagent", "write": "edit", "patch": "edit"}
    rules = [{"action": "external_directory", "resource": "*", "effect": "ask"}]
    rules.extend(
        {"action": "external_directory", "resource": resource, "effect": effect}
        for resource, effect in external_dir_permissions.items()
    )
    if isinstance(legacy_permission, dict):
        for action, resources in legacy_permission.items():
            if action == "external_directory":
                continue
            if isinstance(resources, dict):
                rules.extend(
                    {
                        "action": actions.get(action, action),
                        "resource": resource,
                        "effect": effect,
                    }
                    for resource, effect in resources.items()
                )
            else:
                rules.append(
                    {
                        "action": actions.get(action, action),
                        "resource": "*",
                        "effect": resources,
                    }
                )
    return rules


_MCP_OAUTH_FIELDS = {
    "clientId": "client_id",
    "clientSecret": "client_secret",
    "callbackPort": "callback_port",
    "redirectUri": "redirect_uri",
}


def _convert_mcp_server_entry(name, entry):
    """Normalize one flat v1 map entry into its native v2 server object.

    Directional precedence: a legacy ``enabled`` value (when present) is
    converted by inversion and wins over any already-native ``disabled``;
    without legacy ``enabled`` the native ``disabled`` value is preserved
    (a native disabled server never silently becomes enabled); malformed
    non-boolean policy values are refused, never coerced.
    """
    server = dict(entry) if isinstance(entry, dict) else {}
    if isinstance(entry, dict) and "enabled" in entry:
        if not isinstance(entry["enabled"], bool):
            raise ValueError(f"MCP server {name!r} has non-boolean enabled")
        server["disabled"] = not entry["enabled"]
        server.pop("enabled", None)
    elif "disabled" in server and not isinstance(server["disabled"], bool):
        raise ValueError(f"MCP server {name!r} has non-boolean disabled")
    else:
        server.setdefault("disabled", False)
    timeout = server.pop("timeout", None)
    if isinstance(timeout, int):
        server["timeout"] = {"catalog": timeout, "execution": timeout}
    for legacy, native in _MCP_OAUTH_FIELDS.items():
        if legacy in server:
            server[native] = server.pop(legacy)
    return server


OPENCODE_CONFIG_FILE_NAME = "opencode.json"


def _native_reasoning_capability(model):
    """Translate V1 ``reasoning``/``reasoning_options`` into V2 capability form.

    V2 builds model variants from ``capabilities.reasoning.effort`` (plus
    ``toggle`` and ``budget``); the V1 ``reasoning_options`` list is accepted by
    the schema but declares no variants. Leaving V1 fields in place made every
    generated provider model fall back to the provider package default
    (``low``/``medium``/``high``), so an authored ``max``/``xhigh`` Slim role
    variant failed model resolution with ``VariantUnavailableError``.

    Mutates ``model`` by removing the V1 fields; returns the V2 dictionary, or
    ``None`` when the entry declared nothing usable.
    """
    supported = model.pop("reasoning", None)
    options = model.pop("reasoning_options", None)
    capability = {}
    if isinstance(supported, bool):
        capability["supported"] = supported
    declared = False
    if isinstance(options, list):
        for option in options:
            if not isinstance(option, dict):
                continue
            kind = option.get("type")
            if kind == "toggle":
                capability["toggle"] = True
                declared = True
            elif kind == "effort":
                values = option.get("values")
                if (
                    isinstance(values, list)
                    and values
                    and all(isinstance(value, str) and value for value in values)
                ):
                    capability["effort"] = list(values)
                    declared = True
            elif kind == "budget_tokens":
                budget = {}
                for key in ("min", "max"):
                    value = option.get(key)
                    if isinstance(value, (int, float)) and not isinstance(value, bool):
                        budget[key] = int(value)
                if budget:
                    capability["budget"] = budget
                    declared = True
    if declared and "supported" not in capability:
        # V2 treats effort/toggle/budget as controls on a reasoning model.
        capability["supported"] = True
    return capability or None


def _native_model_entry(entry):
    """Convert supported V1 model metadata at the V2 provider boundary."""
    if not isinstance(entry, dict):
        return entry
    model = dict(entry)
    if "id" in model:
        model["modelID"] = model.pop("id")
    capabilities = dict(model.get("capabilities") or {})
    modalities = model.pop("modalities", None)
    if isinstance(modalities, dict):
        for direction in ("input", "output"):
            if direction in modalities:
                capabilities[direction] = modalities[direction]
    if "tool_call" in model:
        capabilities["tools"] = model.pop("tool_call")
    reasoning = _native_reasoning_capability(model)
    if reasoning:
        capabilities["reasoning"] = reasoning
    if capabilities:
        model["capabilities"] = capabilities
    cost = model.get("cost")
    if isinstance(cost, dict) and ("cache_read" in cost or "cache_write" in cost):
        cost = dict(cost)
        cache = dict(cost.get("cache") or {})
        for old, new in (("cache_read", "read"), ("cache_write", "write")):
            if old in cost:
                cache[new] = cost.pop(old)
        cost["cache"] = cache
        model["cost"] = cost
    if model.pop("status", None) == "deprecated":
        model["disabled"] = True
    variants = model.get("variants")
    if isinstance(variants, dict):
        model["variants"] = [
            {"id": name, "settings": settings} for name, settings in variants.items()
        ]
    return model


def _native_provider_models(config):
    for provider in (config.get("providers") or {}).values():
        if isinstance(provider, dict) and isinstance(provider.get("models"), dict):
            provider["models"] = {
                name: _native_model_entry(entry)
                for name, entry in provider["models"].items()
            }


def _meridian_entry_matches(value: object) -> bool:
    """Match the precise Meridian plugin entry forms (not substring soup):
    the bare scoped package name; a scoped-package version alias; a plugin
    path whose segments contain the @rynfar/meridian package directory and
    end in the plugin's entry module — including the ``dist/meridian-v2``
    form that ``meridian setup --v2`` registers on OpenCode v2 hosts
    (recorded on the 2026-11-02 cutover); and the same forms as owner
    disable directives (a ``-`` prefix).
    """
    if not isinstance(value, str):
        return False
    directive = value.startswith("-")
    body = value[1:] if directive else value
    if body in ("@rynfar/meridian",) or body.startswith("@rynfar/meridian@"):
        return True
    return (
        "/@rynfar/meridian/" in body
        and (
            body.endswith("meridian.ts")
            or body.endswith("meridian.mjs")
            or body.endswith("meridian-v2")
        )
    ) or body.rstrip("/") == "@rynfar/meridian"


def meridian_preserved_entries(config_dir_path):
    """Return Meridian plugin entries from the on-disk config worth
    preserving across regeneration.

    `meridian setup --v2` owns its OpenCode registration outside this repo's
    manifest; a wholesale plugins rebuild would erase it on every generate.
    Preserved exactly as found (string path or `{package}` object). Opt-out is
    respected: when the prior config has no Meridian entry, or only a
    disable-directive form (`-@rynfar/meridian...`), nothing is synthesized.
    Unreadable prior config = no preservation (additive feature; fail open).
    """
    entries = []
    try:
        with open(
            os.path.join(config_dir_path, OPENCODE_CONFIG_FILE_NAME), encoding="utf-8"
        ) as f:
            prior = json.load(f)
    except (OSError, ValueError):
        return entries
    prior_plugins = prior.get("plugins", prior.get("plugin", []))
    if not isinstance(prior_plugins, list):
        return entries
    for entry in prior_plugins:
        if isinstance(entry, str):
            value = entry
        elif isinstance(entry, dict):
            value = entry.get("package", "")
        else:
            value = None
        if _meridian_entry_matches(value):
            entries.append(entry)
    return entries


def _carry_forward_retired_mcp(mcp_config, installed_path):
    """Keep installed retired-name entries visible to the retirement policy."""
    if not isinstance(mcp_config, dict) or not os.path.isfile(installed_path):
        return
    try:
        with open(installed_path, "r", encoding="utf-8") as installed_handle:
            installed_mcp = json.load(installed_handle).get("mcp", {})
    except (OSError, ValueError):
        return
    if not isinstance(installed_mcp, dict):
        return
    installed_servers = installed_mcp.get("servers", {})
    present = set(mcp_config)
    # Native mcp.servers is authoritative on exact-key collisions; the old
    # MCP-only writer could also leave flat siblings behind. Preserve distinct
    # key spellings rather than collapsing them case-insensitively.
    candidates = []
    for source in (installed_servers, installed_mcp):
        if isinstance(source, dict):
            candidates.extend(
                (name, entry)
                for name, entry in source.items()
                if name != "servers" and name.lower() in RETIRED_MCP_NAMES
            )
    for name, candidate in candidates:
        if name in present or not isinstance(candidate, dict):
            continue
        mcp_config[name] = candidate
        present.add(name)


def _native_mcp_config(mcp_config):
    """Convert the merged v1 flat MCP map to the native v2 mcp.servers shape."""
    if isinstance(mcp_config.get("servers"), dict):
        return mcp_config  # Already native v2.
    servers = {}
    for name, entry in mcp_config.items():
        servers[name] = _convert_mcp_server_entry(name, entry)
    return {"servers": servers}


def _apply_routed_model_limits(model_identity, model):
    if model_identity == POOLSIDE_ROUTED_MODEL_ID and isinstance(model, dict):
        current = model.get("limit")
        model["limit"] = {
            **(current if isinstance(current, dict) else {}),
            "context": conservative_limit(
                current.get("context") if isinstance(current, dict) else None,
                POOLSIDE_ROUTED_CONTEXT,
            ),
            "output": conservative_limit(
                current.get("output") if isinstance(current, dict) else None,
                POOLSIDE_ROUTED_OUTPUT,
            ),
        }
    return model


def _is_local_specialized(provider_name, model_id):
    """True for local engine entries the gateway intentionally does not serve."""
    return provider_name in ("ollama", "omlx") and (
        is_specialized_model_name(model_id) or is_ollama_decision_model_name(model_id)
    )


def _ollama_cloud_served_stub(identity, available):
    """Only reuse the same cloud model under an alias actually served by LiteLLM."""
    if not identity.startswith("ollama-cloud/"):
        return None
    name = identity.split("/", 1)[1]
    for stub in (f"ollama/{name}:cloud", f"ollama/{name}-cloud"):
        if stub in available:
            return stub
    return None


def _remap_ollama_cloud_stub_aliases(models, catalogue_ids):
    """Expose an allowlisted cloud model through its served daemon stub alias."""
    for identity in list(models):
        if not identity.startswith("ollama-cloud/") or identity in catalogue_ids:
            continue
        stub = _ollama_cloud_served_stub(identity, catalogue_ids)
        if stub is not None:
            entry = models.pop(identity)
            entry["id"] = stub
            if entry.get("name") == identity:
                entry["name"] = stub
            models.setdefault(stub, entry)
    return models


def apply_litellm_client_gate(config: dict) -> None:
    """Map canonical model references to gateway-only or direct transports."""
    # The gateway keys Anthropic allowlist models under the meridian owner
    # exactly when it serves them (litellm_config mirrors this condition), so
    # the client inventory must use the same namespace.
    meridian_serves = is_meridian_configured() and bool(
        os.environ.get("MERIDIAN_API_KEY", "").strip()
    )

    def inventory_owner(provider_name):
        if provider_name == "anthropic" and meridian_serves:
            return "meridian"
        if provider_name == "cohere":
            # The gateway serves Cohere as cohere_chat/<id> lanes.
            return "cohere_chat"
        return provider_name

    if not get_litellm_proxy_mode():
        return
    if os.environ.get("DOTFILES_RUN_LITELLM_SETUP", "0") != "1":
        raise RuntimeError(
            "DOTFILES_USE_LITELLM_PROXY=1 requires DOTFILES_RUN_LITELLM_SETUP=1"
        )
    base_url = f"http://127.0.0.1:{os.environ.get('LITELLM_PORT', '4000')}/v1"
    key_path = Path("~/.local/share/litellm/clients/opencode.key").expanduser()
    if not key_path.is_file() or key_path.is_symlink():
        raise RuntimeError(f"OpenCode LiteLLM key file is unavailable: {key_path}")
    providers = config.setdefault("providers", {})
    local_provider_blocks = {
        name: provider
        for name, provider in providers.items()
        if name in {"ollama", "omlx", "llamacpp"}
    }
    models = {}
    for provider_name, provider in providers.items():
        for model_id, model in (provider.get("models", {}) or {}).items():
            if _is_local_specialized(provider_name, model_id):
                continue
            owner = inventory_owner(provider_name)
            identity = (
                f"google/models/{model_id.removeprefix('models/')}"
                if provider_name == "google"
                else f"{owner}/{model_id}"
            )
            models[identity] = {
                **model,
                "id": identity,
                "name": model.get("name", identity),
            }
            _apply_routed_model_limits(identity, models[identity])
    # Registry-wide inventory coverage: the deployed Slim file also selects
    # dormant-preset models whose provider blocks this tier does not build
    # (Google, Open Router, OpenCode Zen, GitHub Copilot). The gateway serves
    # those owners from repo allowlists/live catalogues, so seed the same
    # allowlist-derived identities — never invent aliases beyond them.
    configs_root = Path(__file__).resolve().parents[1] / "configs/opencode"
    for allowlist_provider in (
        "google",
        "openrouter",
        "opencode",
        "github-copilot",
        "openai",
        "ollama-cloud",
        "anthropic",
        "cohere",
        "poolside",
        "mistral",
    ):
        allowlist_path = configs_root / f"{allowlist_provider}-models.json"
        if not allowlist_path.is_file():
            continue
        try:
            allowlist = json.loads(allowlist_path.read_text(encoding="utf-8"))["models"]
        except (OSError, json.JSONDecodeError):
            continue
        allowlist = filter_allowlist_models(allowlist_provider, allowlist, os.environ)
        for model_id, model in allowlist.items():
            # Google allowlist keys are bare while the gateway aliases strip
            # the native 'models/' prefix; OpenRouter allowlist keys use the
            # upstream spellings the gateway now serves verbatim (one alias
            # per model, ':free' variants included), so compose from the raw
            # key. Other providers have no transport-suffix spellings.
            if allowlist_provider == "google":
                model_id = canonical_allowlist_key(model_id)
                identity = f"google/models/{model_id}"
            else:
                identity = f"{inventory_owner(allowlist_provider)}/{model_id}"
            models.setdefault(
                identity,
                {
                    "id": identity,
                    "name": (
                        model.get("name", identity)
                        if isinstance(model, dict)
                        else identity
                    ),
                },
            )
            _apply_routed_model_limits(identity, models[identity])
    # Catalogue honesty: only advertise models the gateway actually serves.
    # The allowlist seeds cover dormant presets; anything the live gateway
    # does not list would otherwise fail at request time, so filter it here
    # (UNKNOWN discipline when the catalogue itself is unavailable).
    try:
        client_key = key_path.read_text(encoding="utf-8").strip()
        catalogue_ids = get_models(f"{base_url}/models", client_key)
        if catalogue_ids is None:
            # get_models returns None for any fetch/auth failure; never
            # convert that to an empty allowlist (UNKNOWN discipline).
            raise ValueError("gateway catalogue unavailable")
        models = _remap_ollama_cloud_stub_aliases(models, catalogue_ids)
        selected_refs = _registry_model_refs()
        unserved = sorted(set(models) - catalogue_ids)
        selected_unserved = [
            identity for identity in unserved if identity in selected_refs
        ]
        inventory_unserved = [
            identity for identity in unserved if identity not in selected_refs
        ]
        if selected_unserved:
            logger.warning(
                "Dropped %d registry selection(s) the gateway does not serve: %s",
                len(selected_unserved),
                ", ".join(selected_unserved),
            )
        if inventory_unserved:
            logger.info(
                "Skipped %d allowlist model(s) the gateway does not serve on this host",
                len(inventory_unserved),
            )
            logger.debug("Unserved allowlist models: %s", ", ".join(inventory_unserved))
        models = {
            identity: entry
            for identity, entry in models.items()
            if identity in catalogue_ids
        }
    except (ValueError, OSError, TimeoutError) as error:
        logger.warning(
            "UNKNOWN gateway catalogue unavailable (%s) — inventory unfiltered",
            error,
        )
    resolution = resolve_alias(
        "openai/gpt-6-luna",
        True,
        client_key=key_path.resolve(),
        gateway_url=base_url,
    )
    config["providers"] = {
        **local_provider_blocks,
        "litellm": {
            "name": "LiteLLM",
            "package": OPENCODE_V2_COMPATIBLE_PROVIDER_PACKAGE,
            "settings": {
                "baseURL": resolution["base_url"],
                "apiKey": resolution["api_key"],
            },
            "models": models,
        },
    }

    model_fields = {"model", "small_model", "primaryModel", "smallModel"}

    def rewrite_model(value):
        if not isinstance(value, str) or "/" not in value:
            return value
        owner, model_id = value.split("/", 1)
        if not owner or not model_id:
            raise RuntimeError(f"Malformed OpenCode model selection: {value!r}")
        if owner in {"ollama", "omlx", "llamacpp"}:
            _admit_direct_local(config, owner, model_id)
            return value
        identity = (
            f"google/models/{model_id.removeprefix('models/')}"
            if owner == "google"
            else f"{inventory_owner(owner)}/{model_id}"
        )
        if identity not in models:
            identity = _ollama_cloud_served_stub(identity, models) or identity
        if identity not in models:
            raise RuntimeError(
                f"OpenCode gateway alias is not configured for canonical model {value}"
            )
        return resolve_alias(
            identity, True, client_key=key_path.resolve(), gateway_url=base_url
        )["model"]

    def rewrite_models(node):
        if isinstance(node, dict):
            return {
                key: (
                    rewrite_model(child)
                    if key in model_fields
                    else rewrite_models(child)
                )
                for key, child in node.items()
            }
        if isinstance(node, list):
            return [rewrite_models(child) for child in node]
        return node

    for field in model_fields:
        if field in config:
            config[field] = rewrite_model(config[field])
    for field in (key for key in config if key != "provider"):
        config[field] = rewrite_models(config[field])


def apply_litellm_slim_gate(
    slim: dict,
    config: dict,
    previous_slim=None,
    *,
    preserve_dynamic=False,
    selected_preset=None,
    persist_local_admissions=False,
) -> dict:
    """Route every Slim selection using the gateway inventory built for OpenCode."""
    if not get_litellm_proxy_mode():
        return slim
    gateway = config.get("providers", {}).get("litellm", {}).get("models", {})
    dynamic_selected_refs = {
        value["model"]
        for preset in ("free", "omo-slim-opencode-zen-free")
        for key, value in slim.get("presets", {}).get(preset, {}).items()
        if key != "marketplace"
        if isinstance(value, dict)
        and isinstance(value.get("model"), str)
        and value["model"].startswith("litellm/")
    }
    available = {
        model.get("id") for model in gateway.values() if isinstance(model, dict)
    }
    key_path = (
        Path("~/.local/share/litellm/clients/opencode.key").expanduser().resolve()
    )
    base_url = f"http://127.0.0.1:{os.environ.get('LITELLM_PORT', '4000')}/v1"
    # Local Ollama and gated local-engine models are direct endpoints, not
    # LiteLLM aliases; project and global inventories can omit their catalogues.
    direct_exceptions = {"meridian"}
    local_owners = {"ollama", "omlx", "llamacpp"}
    previous_values = set()
    if isinstance(previous_slim, dict):

        def collect_previous(node):
            if isinstance(node, dict):
                for field, child in node.items():
                    if field in {"model", "primaryModel"} and isinstance(child, str):
                        previous_values.add(child)
                    elif field == "fallback" and isinstance(child, dict):
                        for chain in child.values():
                            if isinstance(chain, list):
                                previous_values.update(
                                    item for item in chain if isinstance(item, str)
                                )
                    else:
                        collect_previous(child)
            elif isinstance(node, list):
                for child in node:
                    collect_previous(child)

        collect_previous(previous_slim)

    def rewrite_model(value):
        """Resolve one gateway alias, preserving direct exceptions and local models.

        Raise RuntimeError when a selection requires an alias but has no unique
        match in the gateway inventory.
        """
        if not isinstance(value, str):
            return value
        if value.startswith("_local:"):
            return value
        if value.startswith("litellm/"):
            value = value[len("litellm/") :]
            if not value or value.startswith("litellm/") or "/" not in value:
                raise RuntimeError(f"Malformed wrapped LiteLLM selection: {value!r}")
            wrapped = True
        else:
            wrapped = False
        if "/" not in value:
            raise RuntimeError(f"Malformed OpenCode model selection: {value!r}")
        owner, model = value.split("/", 1)
        if not owner or not model:
            raise RuntimeError(f"Malformed OpenCode model selection: {value!r}")
        if owner in direct_exceptions:
            return value
        if owner in local_owners and not wrapped:
            _admit_direct_local(config, owner, model)
            return value
        # Anthropic selections route through the Meridian gateway aliases
        # (same canonical model IDs, meridian/ owner namespace). When
        # Meridian does not serve but the gateway has a direct Anthropic
        # alias, fall back to it — same canonical identity, real coverage.
        # Cohere selections route through the cohere_chat/ wire namespace.
        owner_for_lookup = {
            "anthropic": "meridian",
            "cohere": "cohere_chat",
        }.get(owner, owner)
        exact_alias = f"{owner_for_lookup}/{model}"
        matches = [item for item in available if item == exact_alias]
        if not matches and owner == "anthropic":
            direct_alias = f"anthropic/{model}"
            matches = [item for item in available if item == direct_alias]
        canonical_model = canonical_allowlist_key(model)
        if not matches:
            matches = [
                item
                for item in available
                if item.split("/", 1)[0] == owner_for_lookup
                and canonical_allowlist_key(item.split("/", 1)[1]) == canonical_model
            ]
        if not matches and owner == "anthropic":
            matches = [
                item
                for item in available
                if item.split("/", 1)[0] == "anthropic"
                and canonical_allowlist_key(item.split("/", 1)[1]) == canonical_model
            ]
        if not matches and owner == "ollama-cloud":
            served_stub = _ollama_cloud_served_stub(value, available)
            if served_stub:
                matches = [served_stub]
            else:
                raise RuntimeError(
                    f"OpenCode Slim selection has no LiteLLM gateway alias: {value}"
                )
        if len(matches) != 1:
            if (
                owner == "github-copilot"
                and os.environ.get("DOTFILES_LITELLM_OAUTH_PROVIDERS") != "1"
            ):
                raise RuntimeError(
                    "OpenCode GitHub Copilot selection withheld: enable DOTFILES_LITELLM_OAUTH_PROVIDERS=1"
                )
            raise RuntimeError(
                f"OpenCode Slim selection has no LiteLLM gateway alias: {value}"
            )
        if wrapped and matches[0] not in available:
            raise RuntimeError(
                f"Wrapped LiteLLM selection has no gateway alias: {value}"
            )
        routed = resolve_alias(
            matches[0], True, client_key=key_path, gateway_url=base_url
        )["model"]
        return routed

    model_fields = {"model", "primaryModel"}

    def rewrite_chain_item(item):
        """Rewrite one entry of an ordered ``model`` array.

        OMO-Slim 3.0.10 accepts an ordered array of strings (or ``{id,
        variant}`` objects) and advances to the next entry when a model
        fails. Local chains must pass through untouched — the local branch of
        ``rewrite_model`` admits them — while gateway entries still require a
        unique served alias.
        """
        if isinstance(item, dict):
            if isinstance(item.get("id"), str):
                return {**item, "id": rewrite_model(item["id"])}
            return visit(item)
        return rewrite_model(item)

    def visit(node):
        if isinstance(node, dict):
            result = {}
            for key, child in node.items():
                if key == "marketplace":
                    result[key] = child
                    continue
                if key in model_fields:
                    if (
                        preserve_dynamic
                        and key == "model"
                        and isinstance(child, str)
                        and child in dynamic_selected_refs
                    ):
                        result[key] = child
                    elif isinstance(child, list):
                        result[key] = [rewrite_chain_item(item) for item in child]
                    else:
                        result[key] = rewrite_model(child)
                elif key == "fallback" and isinstance(child, dict):
                    result[key] = {
                        role: (
                            [rewrite_model(model) for model in chain]
                            if isinstance(chain, list)
                            else chain
                        )
                        for role, chain in child.items()
                    }
                else:
                    result[key] = visit(child)
            return result
        if isinstance(node, list):
            return [visit(child) for child in node]
        return node

    import copy

    result = copy.deepcopy(slim)
    if selected_preset is None:
        selected_preset = slim.get("preset")

    presets = result.get("presets", {})
    if not isinstance(presets, dict):
        raise RuntimeError("Slim presets must be an object")
    has_selector = isinstance(selected_preset, str) and bool(selected_preset)

    def validate_section(section, location, *, mutate_local=True):
        if mutate_local or persist_local_admissions:
            try:
                return visit(section)
            except RuntimeError as error:
                raise RuntimeError(f"{location}: {error}") from error
        # Standalone tier switching writes only the Slim file. Validate an
        # inactive local preset against a disposable inventory, but reject it
        # if it would require a consumer provider/model that this path cannot
        # persist; the caller then omits the choice with a warning. Full
        # generation sets persist_local_admissions so the paired config keeps
        # the admitted providers and models.
        saved_providers = config.get("providers")
        working_providers = copy.deepcopy(saved_providers or {})
        config["providers"] = working_providers
        try:
            result = visit(section)
        except RuntimeError as error:
            raise RuntimeError(f"{location}: {error}") from error
        finally:
            if saved_providers is None:
                config.pop("providers", None)
            else:
                config["providers"] = saved_providers
        if working_providers != (saved_providers or {}):
            raise RuntimeError(
                f"{location}: inactive local selection needs a provider or model "
                "that only a full OpenCode generation persists"
            )
        return result

    if not has_selector:
        return visit(result)

    if selected_preset not in presets:
        raise RuntimeError(f"Active Slim preset is unavailable: {selected_preset}")
    tiers = result.get("_tiers", {})
    councils = result.get("council", {})
    if not isinstance(tiers, dict) or not isinstance(councils, dict):
        raise RuntimeError("Slim tier and council selectors must be objects")
    council_presets = councils.get("presets", {})
    if not isinstance(council_presets, dict):
        raise RuntimeError("Slim council presets must be an object")
    required = {selected_preset}
    if councils.get("default_preset"):
        required.add(councils["default_preset"])
    names = set(presets) | set(tiers) | set(council_presets)
    unavailable = {}
    routed = {}
    for name in names:
        try:
            routed[name] = [
                (
                    validate_section(
                        section[name],
                        f"{label}.{name}",
                        mutate_local=name in required,
                    )
                    if name in section
                    else None
                )
                for label, section in (
                    ("presets", presets),
                    ("_tiers", tiers),
                    ("council.presets", council_presets),
                )
            ]
        except RuntimeError as error:
            unavailable[name] = error
    # A retained tier cannot point to a council choice that was omitted.
    changed = True
    while changed:
        changed = False
        for name, tier in tiers.items():
            dependency = (
                tier.get("council", {}).get("default_preset")
                if isinstance(tier, dict)
                else None
            )
            tier_council = tier.get("council", {}) if isinstance(tier, dict) else {}
            tier_presets = (
                tier_council.get("presets", {})
                if isinstance(tier_council, dict)
                else {}
            )
            if (
                name not in unavailable
                and dependency
                and dependency not in tier_presets
                and (dependency not in council_presets or dependency in unavailable)
            ):
                cause = unavailable.get(dependency)
                unavailable[name] = RuntimeError(
                    f"Unavailable council choice: {dependency}"
                    + (f": {cause}" if cause else "")
                )
                changed = True
    for name, error in sorted(unavailable.items()):
        logger.warning("Omitting unavailable Slim choice %s: %s", name, error)
    for name in required:
        if name not in names or name in unavailable:
            raise RuntimeError(
                f"Active Slim selection unavailable: {name}: {unavailable.get(name, 'missing definition')}"
            ) from unavailable.get(name)
    for name in names:
        for index, section in enumerate((presets, tiers, council_presets)):
            if name in unavailable:
                section.pop(name, None)
            elif name in section:
                section[name] = routed[name][index]
    for key, value in list(councils.items()):
        if key != "presets":
            councils[key] = validate_section(value, f"council.{key}")
    for key, value in list(result.items()):
        if key not in {"presets", "_tiers", "council"}:
            result[key] = validate_section(value, key)
    return result


def route_dynamic_free_registry(registry, audit, preset, config):
    """Route only dynamically selected free references through validated aliases."""
    if not get_litellm_proxy_mode():
        return registry
    selected = audit.get("presets", {}).get(preset, {}).get("selected", {})
    if not isinstance(selected, dict) or not selected:
        raise RuntimeError("Dynamic free preset audit has no selected routes")
    key_path = Path("~/.local/share/litellm/clients/opencode.key").expanduser()
    if not key_path.is_file() or key_path.is_symlink():
        raise RuntimeError(f"OpenCode LiteLLM key file is unavailable: {key_path}")
    if os.environ.get("DOTFILES_RUN_LITELLM_SETUP") != "1":
        raise RuntimeError("LiteLLM proxy mode requires the LiteLLM setup gate")
    base_url = f"http://127.0.0.1:{os.environ.get('LITELLM_PORT', '4000')}/v1"
    aliases = set()
    for serving_ref in selected.values():
        if not isinstance(serving_ref, str) or not serving_ref:
            raise RuntimeError(
                "Dynamic free audit contains an invalid serving reference"
            )
        aliases.add(serving_ref)
    sections = [
        registry["presets"][preset],
        registry.get("_tiers", {}).get(preset, {}),
        registry.get("council", {}).get("presets", {}).get(preset, {}),
    ]

    def collect(node):
        if isinstance(node, dict):
            for field, value in node.items():
                if field in {"model", "primaryModel"} and isinstance(value, str):
                    aliases.add(value)
                elif field == "fallback" and isinstance(value, dict):
                    for chain in value.values():
                        if isinstance(chain, list):
                            aliases.update(chain)
                else:
                    collect(value)
        elif isinstance(node, list):
            for value in node:
                collect(value)

    for section in sections:
        collect(section)
    models = {}
    for alias in sorted(aliases):
        models[alias] = {"id": alias, "name": alias}
    config["providers"] = {
        "litellm": {
            "name": "LiteLLM",
            "package": OPENCODE_V2_COMPATIBLE_PROVIDER_PACKAGE,
            "settings": {
                "baseURL": base_url,
                "apiKey": "{file:" + str(key_path.resolve()) + "}",
            },
            "models": models,
        },
    }

    def rewrite(node):
        if isinstance(node, dict):
            result = {}
            for key, child in node.items():
                if key in {"model", "primaryModel"} and isinstance(child, str):
                    result[key] = f"litellm/{child}" if child in aliases else child
                elif key == "fallback" and isinstance(child, dict):
                    result[key] = {
                        role: (
                            [
                                f"litellm/{item}" if item in aliases else item
                                for item in chain
                            ]
                            if isinstance(chain, list)
                            else chain
                        )
                        for role, chain in child.items()
                    }
                else:
                    result[key] = rewrite(child)
            return result
        if isinstance(node, list):
            return [rewrite(item) for item in node]
        return node

    import copy

    result = copy.deepcopy(registry)
    result.setdefault("presets", {})[preset] = rewrite(sections[0])
    result.setdefault("_tiers", {})[preset] = rewrite(sections[1])
    result.setdefault("council", {}).setdefault("presets", {})[preset] = rewrite(
        sections[2]
    )
    return result


def resolve_selected_council_default(slim_data, selected_preset):
    """Align the active tier's authored council default before validation.

    The shipped registry keeps a top-level council default for legacy
    consumers; a tier switch must validate the selected tier's authored
    council choice rather than an unrelated dormant default.
    """
    if not isinstance(slim_data, dict) or not selected_preset:
        return
    tiers = slim_data.get("_tiers")
    council = slim_data.get("council")
    if not isinstance(tiers, dict) or not isinstance(council, dict):
        return
    tier = tiers.get(selected_preset)
    if not isinstance(tier, dict):
        return
    tier_council = tier.get("council")
    if not isinstance(tier_council, dict):
        return
    authored = tier_council.get("default_preset")
    if not isinstance(authored, str) or not authored:
        return
    council_presets = council.get("presets")
    tier_presets = tier_council.get("presets")
    if (isinstance(council_presets, dict) and authored in council_presets) or (
        isinstance(tier_presets, dict) and authored in tier_presets
    ):
        council["default_preset"] = authored


def _collect_policy_refs(node, refs=None):
    if refs is None:
        refs = set()
    if isinstance(node, dict):
        for value in node.values():
            _collect_policy_refs(value, refs)
    elif isinstance(node, list):
        for value in node:
            _collect_policy_refs(value, refs)
    elif isinstance(node, str) and "/" in node:
        if model_ref_is_nonstandard(node):
            refs.add(node)
    return refs


def _advertised_model_refs(config):
    providers = config.get("providers", {}) if isinstance(config, dict) else {}
    refs = set()
    if not isinstance(providers, dict):
        return refs
    for provider, block in providers.items():
        if not isinstance(block, dict):
            continue
        models = block.get("models", {})
        if not isinstance(models, dict):
            continue
        for model_id, meta in models.items():
            refs.add(f"{provider}/{model_id}")
            refs.add(str(model_id).removeprefix("litellm/"))
            if isinstance(meta, dict) and isinstance(meta.get("id"), str):
                refs.add(meta["id"].removeprefix("litellm/"))
    return refs


def apply_dormant_policy_fallback(
    slim_data, standard_slim_data, config, selected_preset=None
):
    """Keep dormant policy-balanced sections on standard refs when unroutable."""
    if not isinstance(slim_data, dict) or not isinstance(standard_slim_data, dict):
        return slim_data
    advertised = _advertised_model_refs(config)
    sections = []
    presets = slim_data.get("presets")
    standard_presets = standard_slim_data.get("presets")
    if isinstance(presets, dict) and isinstance(standard_presets, dict):
        sections.append((presets, standard_presets))
    council = slim_data.get("council")
    standard_council = standard_slim_data.get("council")
    if isinstance(council, dict) and isinstance(standard_council, dict):
        presets = council.get("presets")
        standard_presets = standard_council.get("presets")
        if isinstance(presets, dict) and isinstance(standard_presets, dict):
            sections.append((presets, standard_presets))
    tiers = slim_data.get("_tiers")
    standard_tiers = standard_slim_data.get("_tiers")
    if isinstance(tiers, dict) and isinstance(standard_tiers, dict):
        sections.append((tiers, standard_tiers))
    for preset_name in POLICY_BALANCED_PRESETS:
        if preset_name == selected_preset:
            continue
        policy_refs = set()
        for target, _standard in sections:
            _collect_policy_refs(target.get(preset_name), policy_refs)
        if not policy_refs:
            continue
        if not (
            any(not model_ref_policy_allowed(ref, os.environ) for ref in policy_refs)
            or not policy_refs.issubset(advertised)
        ):
            continue
        for target, standard in sections:
            if preset_name in standard and isinstance(standard[preset_name], dict):
                target[preset_name] = json.loads(json.dumps(standard[preset_name]))
    return slim_data


def validate_selected_policy_inventory(slim_data, config, selected_preset):
    """Refuse a selected preset whose policy-gated models cannot be routed."""
    if not selected_preset or not isinstance(slim_data, dict):
        return
    section = {
        "preset": (slim_data.get("presets") or {}).get(selected_preset, {}),
        "council": ((slim_data.get("council") or {}).get("presets") or {}).get(
            selected_preset, {}
        ),
        "tier": (slim_data.get("_tiers") or {}).get(selected_preset, {}),
    }
    if isinstance(slim_data.get("fallback"), dict):
        section["fallback"] = slim_data["fallback"]
    policy_refs = _collect_policy_refs(section)
    if not policy_refs:
        return
    denied = sorted(
        ref for ref in policy_refs if not model_ref_policy_allowed(ref, os.environ)
    )
    if denied:
        raise RuntimeError(
            "OpenCode configuration would reference policy-gated model(s) "
            f"{', '.join(denied)}, but the current data-policy/region gate excludes "
            "them; rerun with --allow-nonstandard-data-policy-models on an allowed "
            "region"
        )
    if get_litellm_proxy_mode():
        return
    advertised = _advertised_model_refs(config)
    missing = sorted(ref for ref in policy_refs if ref not in advertised)
    if missing:
        raise RuntimeError(
            "OpenCode configuration would reference policy-gated model(s) "
            f"{', '.join(missing)}, but the provider inventory does not advertise "
            "them; rerun configure-opencode.py with the matching "
            "--allow-nonstandard-data-policy-models flag and provider credentials"
        )


def prepare_config_candidates(
    config,
    slim_data,
    previous_slim=None,
    *,
    preserve_dynamic=False,
    selected_preset=None,
):
    """Validate both generated payloads before the caller installs either."""
    resolve_selected_council_default(slim_data, selected_preset)
    if not preserve_dynamic:
        slim_data = without_disabled_presets(slim_data)
    normalize_marketplace_activation(slim_data)
    clamp_slim_variants(slim_data, config.get("providers", {}), selected_preset)
    if preserve_dynamic and get_litellm_proxy_mode():
        # The selected dynamic routes were already validated against gateway evidence.
        slim_candidate = slim_data
    else:
        apply_litellm_client_gate(config)
        gate_kwargs = (
            {"selected_preset": selected_preset}
            if selected_preset
            and isinstance(slim_data.get("presets"), dict)
            and slim_data.get("presets")
            else {}
        )
        slim_candidate = apply_litellm_slim_gate(
            slim_data,
            config,
            previous_slim,
            persist_local_admissions=True,
            **gate_kwargs,
        )
    return (
        json.dumps(config, indent=2) + "\n",
        json.dumps(slim_candidate, indent=2) + "\n",
    )


_EFFORT_ORDER = ("none", "minimal", "low", "medium", "high", "xhigh", "max")


def _declared_variant_ids(entry):
    """Return the variant IDs a model actually offers, or None.

    Reads the V2 ``capabilities.reasoning.effort`` list first, then the V1
    ``reasoning_options`` effort values (still present before the V2 boundary
    conversion), and finally any explicitly authored ``variants`` — a name to
    settings dict or the V2 list of ``{id, settings}`` objects.
    """
    if not isinstance(entry, dict):
        return None
    effort = None
    capability = entry.get("capabilities")
    if isinstance(capability, dict):
        reasoning = capability.get("reasoning")
        if isinstance(reasoning, dict):
            candidate = reasoning.get("effort")
            if isinstance(candidate, list):
                effort = candidate
    if effort is None:
        options = entry.get("reasoning_options")
        if isinstance(options, list):
            for option in options:
                if isinstance(option, dict) and option.get("type") == "effort":
                    effort = option.get("values")
                    break
    ids = []
    if isinstance(effort, list):
        ids.extend(value for value in effort if isinstance(value, str) and value)
    variants = entry.get("variants")
    if isinstance(variants, dict):
        ids.extend(name for name in variants if isinstance(name, str) and name)
    elif isinstance(variants, list):
        for variant in variants:
            if isinstance(variant, dict):
                identifier = variant.get("id")
                if isinstance(identifier, str) and identifier:
                    ids.append(identifier)
    if not ids:
        return None
    seen = set()
    ordered = []
    for identifier in ids:
        if identifier not in seen:
            seen.add(identifier)
            ordered.append(identifier)
    return ordered


def clamp_slim_variants(slim_data, providers, selected_preset=None):
    """Clamp authored Slim role variants to model-declared variant IDs."""
    models = {}
    for provider, block in (providers or {}).items():
        for model_id, entry in (block.get("models") or {}).items():
            models[f"{provider}/{model_id}"] = entry
    for preset, roles in (slim_data.get("presets") or {}).items():
        if not isinstance(roles, dict):
            continue
        for role, ref in roles.items():
            if role == "marketplace":
                continue
            if not isinstance(ref, dict) or "variant" not in ref:
                continue
            model_id = ref.get("model")
            entry = models.get(model_id)
            if not entry:
                continue
            values = _declared_variant_ids(entry)
            if not values:
                values = None
            authored = ref["variant"]
            effective = authored
            if not values:
                effective = None
            elif authored not in values:
                ranked = sorted(
                    (v for v in values if v in _EFFORT_ORDER), key=_EFFORT_ORDER.index
                )
                if ranked:
                    wanted = (
                        _EFFORT_ORDER.index(authored)
                        if authored in _EFFORT_ORDER
                        else 0
                    )
                    effective = next(
                        (v for v in ranked if _EFFORT_ORDER.index(v) >= wanted),
                        ranked[-1],
                    )
                else:
                    effective = None
            if effective != authored:
                if effective is None:
                    ref.pop("variant", None)
                else:
                    ref["variant"] = effective
                logger.warning(
                    "Adjusted Slim variant preset=%s role=%s model=%s %s->%s",
                    preset,
                    role,
                    model_id,
                    authored,
                    effective or "<dropped>",
                )


def _marketplace_entry_id_version(entry):
    if not isinstance(entry, dict):
        return None
    manifest = entry.get("manifest")
    if isinstance(manifest, dict):
        entry_id = manifest.get("id")
        version = manifest.get("version")
        if entry_id and version:
            return entry_id, version
    entry_id = entry.get("id")
    version = entry.get("version")
    if entry_id and version:
        return entry_id, version
    return None


def reconcile_marketplace(packages, runner=subprocess.run, logger_=logger):
    """Install missing marketplace packages without blocking config generation."""
    if not packages:
        return
    cache_root = Path.home() / ".cache/opencode/npm/oh-my-opencode-slim@latest"
    cached = (
        sorted(cache_root.glob("*/node_modules/oh-my-opencode-slim/dist/cli/index.js"))
        if cache_root.is_dir()
        else []
    )

    def command(*parts):
        suffix = ["marketplace", *parts, "--host-flavor", "v2"]
        return (
            ["node", str(cached[-1]), *suffix]
            if cached
            else ["bunx", "oh-my-opencode-slim@latest", *suffix]
        )

    try:
        result = runner(
            command("list"), capture_output=True, text=True, check=False, timeout=60
        )
        if result.returncode:
            raise RuntimeError(
                (result.stderr or result.stdout or "list failed").strip()
            )
        try:
            entries = json.loads(result.stdout or "[]")
            installed = set()
            for entry in entries:
                id_version = _marketplace_entry_id_version(entry)
                if id_version:
                    installed.add(f"{id_version[0]}@{id_version[1]}")
        except (json.JSONDecodeError, TypeError):
            installed = set(
                re.findall(r"[\w.-]+/[\w.-]+(?:@[\w.+-]+)?", result.stdout or "")
            )
    except Exception as exc:
        logger_.warning(
            "Marketplace inventory failed; install manually with `bunx oh-my-opencode-slim@latest marketplace install <package> --host-flavor v2`: %s",
            exc,
        )
        return
    for requested in packages:
        name = requested.split("@", 1)[0]
        found = next(
            (item for item in installed if item.split("@", 1)[0] == name), None
        )
        if found:
            actual_version = found.partition("@")[2]
            requested_version = requested.partition("@")[2]
            if requested_version and actual_version != requested_version:
                logger_.warning(
                    "Marketplace package %s is installed at %s, not requested pin %s",
                    name,
                    actual_version,
                    requested_version,
                )
            continue
        try:
            result = runner(
                command("install", requested),
                capture_output=True,
                text=True,
                check=False,
                timeout=120,
            )
            if result.returncode:
                raise RuntimeError(
                    (result.stderr or result.stdout or "install failed").strip()
                )
            logger_.info("Marketplace install command completed for %s", requested)
        except Exception as exc:
            logger_.warning(
                "Could not install %s; run `bunx oh-my-opencode-slim@latest marketplace install %s --host-flavor v2` manually: %s",
                requested,
                requested,
                exc,
            )


def prepare_project_candidate(config):
    apply_litellm_client_gate(config)
    return config


def prepare_tier_candidate(
    config_dir,
    tier_args,
    consumer_config,
    base_slim=None,
    previous_slim=None,
    preserve_dynamic=False,
    selected_preset=None,
):
    """Run the tier writer with a private, owner-only consumer config.

    ``base_slim`` seeds the staging directory so the tier writer sees the
    fresh registry presets (not the stale deployed file), allowing dormant
    presets to propagate.  ``previous_slim`` is retained solely for
    ``apply_litellm_slim_gate`` regression tracking.
    """
    with tempfile.TemporaryDirectory(prefix="opencode-tier-") as staging_dir:
        staged_input = Path(staging_dir) / OPENCODE_CONFIG_FILE_NAME
        fd, temporary = tempfile.mkstemp(prefix=".opencode.", dir=staging_dir)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(json.dumps(consumer_config, indent=2))
                handle.write("\n")
            os.replace(temporary, staged_input)
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
            raise
        staged_env = {**os.environ, "OPENCODE_DIR": staging_dir}
        staged_path = Path(staging_dir) / "oh-my-opencode-slim.json"
        if base_slim is not None:
            write_private_atomic(staged_path, json.dumps(base_slim))
        subprocess.run(  # nosec B603 B607 - repo-root tier script, constant args, staged env
            tier_args, check=True, env=staged_env
        )
        if not staged_path.is_file():
            raise RuntimeError("tier staging did not produce Slim config")
        staged_slim = json.loads(staged_path.read_text(encoding="utf-8"))
        routed = (
            staged_slim
            if preserve_dynamic and get_litellm_proxy_mode()
            else apply_litellm_slim_gate(
                staged_slim,
                consumer_config,
                previous_slim,
                selected_preset=selected_preset or staged_slim.get("preset"),
                persist_local_admissions=True,
            )
        )
    return json.dumps(routed, indent=2) + "\n"


def merge_acp_agents_candidate(slim_payload, acp_agents_source_path):
    """Merge generated ACP agents into a staged Slim payload."""
    slim_data = json.loads(slim_payload)
    with open(acp_agents_source_path, "r", encoding="utf-8") as handle:
        acp_data = json.load(handle)
    if not isinstance(acp_data, dict) or not isinstance(
        acp_data.get("acpAgents"), dict
    ):
        raise ValueError(
            f"ACP agent config at {acp_agents_source_path} did not contain acpAgents"
        )
    slim_data["acpAgents"] = acp_data["acpAgents"]
    return json.dumps(slim_data, indent=2) + "\n"


def preserve_acp_agents(candidate_payload, source_path):
    """Copy the ACP payload into an already routed Slim candidate."""
    candidate = json.loads(candidate_payload)
    with open(source_path, encoding="utf-8") as handle:
        acp_data = json.load(handle)
    if not isinstance(acp_data, dict) or not isinstance(
        acp_data.get("acpAgents"), dict
    ):
        raise ValueError(f"ACP agent config at {source_path} did not contain acpAgents")
    candidate["acpAgents"] = acp_data["acpAgents"]
    return json.dumps(candidate, indent=2) + "\n"


def write_private_atomic(path, content):
    """Atomically replace a credential-bearing config with owner-only bytes.

    Accepts ``str`` (encoded UTF-8) or ``bytes`` payloads; byte payloads are
    restored byte-exact so pair recovery never normalises or loses an
    existing generation.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    data = content.encode("utf-8") if isinstance(content, str) else bytes(content)
    if target.is_file():
        try:
            if (
                target.read_bytes() == data
                and stat.S_IMODE(target.stat().st_mode) == 0o600
            ):
                return
        except OSError:
            pass
    fd, temporary = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def install_config_pair(slim_path, config_path, slim_payload, config_payload):
    """Install the generated pair, recovering the prior Slim bytes on failure."""
    slim_path = Path(slim_path)
    config_path = Path(config_path)
    prior_slim = slim_path.read_bytes() if slim_path.exists() else None
    slim_mode = stat.S_IMODE(slim_path.stat().st_mode) if slim_path.exists() else None
    slim_mtime_ns = slim_path.stat().st_mtime_ns if slim_path.exists() else None
    candidate_slim = (
        slim_payload.encode("utf-8")
        if isinstance(slim_payload, str)
        else bytes(slim_payload)
    )
    try:
        write_private_atomic(slim_path, slim_payload)
    except Exception as error:
        raise RuntimeError(
            f"Failed to write oh-my-opencode-slim.json: {error}"
        ) from error
    try:
        write_private_atomic(config_path, config_payload)
    except Exception as error:
        try:
            if not slim_path.exists() or slim_path.read_bytes() != candidate_slim:
                raise RuntimeError("second write failed before Slim replacement")
            if prior_slim is not None:
                write_private_atomic(slim_path, prior_slim)
                os.chmod(slim_path, slim_mode)
                os.utime(slim_path, ns=(slim_mtime_ns, slim_mtime_ns))
            elif slim_path.exists():
                os.remove(slim_path)
        except Exception as recovery_error:
            raise RuntimeError(
                f"Failed to write opencode.json: {error}; failed to recover "
                f"oh-my-opencode-slim.json: {recovery_error}"
            ) from error
        raise RuntimeError(
            f"Failed to write opencode.json: {error}; restored the prior "
            "oh-my-opencode-slim.json generation"
        ) from error


def _build_ollama_cloud_model_maps(cloud_models, models_dev_data, local_ollama, preset):
    """Keep local models local and cloud identities on the canonical cloud route."""
    combined_models = {}
    if local_ollama and not excludes_local_ollama(preset):
        combined_models.update(local_ollama.get("models", {}))
    direct_cloud_models = {
        model_name: build_model_entry(model_name, models_dev_data, "ollama-cloud")
        for model_name in cloud_models
    }
    return combined_models, direct_cloud_models


def _register_ollama_cloud_routes(
    config, combined_models, direct_cloud_models, local_ollama, preset
):
    """Register direct cloud identities; local daemon stubs are never rewrites."""
    if combined_models:
        config["providers"]["ollama"] = {
            "models": combined_models,
            "name": "Ollama",
            "package": OPENCODE_V2_COMPATIBLE_PROVIDER_PACKAGE,
            "settings": {"baseURL": get_ollama_local_base_url()},
        }
    elif local_ollama and not excludes_local_ollama(preset):
        config["providers"]["ollama"] = local_ollama

    direct_key = os.environ.get("OLLAMA_API_KEY", "").strip()
    if direct_cloud_models and direct_key:
        config["providers"]["ollama-cloud"] = {"models": direct_cloud_models}
        return

    config["disabled_providers"].append("ollama-cloud")
    if not direct_cloud_models:
        return
    unavailable_ids = ", ".join(sorted(direct_cloud_models))
    logger.warning(
        "Ollama Cloud models unavailable because OLLAMA_API_KEY is unset: %s",
        unavailable_ids,
    )


def _selected_model_providers(args, preset, servable_routes, local_providers):
    selected_by_role = {}
    for item in filter_role_overrides(getattr(args, "role_models", None) or [], preset):
        if not isinstance(item, str) or "=" not in item:
            continue
        selector, model = item.split("=", 1)
        role = selector.split("@", 1)[0]
        provider = model.split("/", 1)[0] if "/" in model else ""
        if servable_routes is not None and (
            provider in local_providers or provider == "ollama"
        ):
            resolved = resolve_local_hint(model, servable_routes)
            if not resolved:
                continue
            model = resolved
        selected_by_role[role] = model
    providers = {}
    for model in selected_by_role.values():
        if not isinstance(model, str) or "/" not in model:
            continue
        provider, model_id = model.split("/", 1)
        if provider not in local_providers and provider != "ollama":
            continue
        providers.setdefault(provider, set()).add(model_id)
    return providers


def isolate_mistral_preset_providers(
    config,
    preset,
    local_engine_providers,
    explicit_providers=None,
    local_ollama=None,
):
    """Keep declared provider sets explicit after all route registration."""
    allowed = set(ISOLATED_PRESET_PROVIDERS.get(preset, ()))
    if not allowed:
        return config
    providers = config.get("providers", {})
    explicit = explicit_providers or {}
    if not isinstance(explicit, dict):
        explicit = {provider: set() for provider in explicit}
    for provider, models in explicit.items():
        if provider in (local_engine_providers or {}):
            allowed.add(provider)
            continue
        if provider == "ollama":
            block = providers.get("ollama") or local_ollama
            block_models = block.get("models") if isinstance(block, dict) else None
            if isinstance(block_models, dict) and any(
                model in block_models for model in models or ()
            ):
                providers["ollama"] = block
                allowed.add("ollama")
                config["disabled_providers"] = [
                    item
                    for item in config.get("disabled_providers", [])
                    if item != "ollama"
                ]
    removed = [provider for provider in list(providers) if provider not in allowed]
    for provider in removed:
        providers.pop(provider, None)
    config.setdefault("disabled_providers", []).extend(removed)
    return config


@with_generation_lock("configure-opencode")
def main():
    parser = argparse.ArgumentParser(
        description="Configure OpenCode json generator and orchestration."
    )
    add_common_args(parser, no_backup=True)
    add_model_override_args(parser)
    add_data_policy_args(parser)
    add_min_reasoning_embedding_arg(parser)
    available_tiers = [
        name
        for name in get_available_tiers()
        if name not in DISABLED_PRESETS or name in DYNAMIC_FREE_PRESETS
    ]
    parser.add_argument(
        "--preset",
        default=None,
        type=preset_choice_type(available_tiers),
    )
    parser.add_argument("--mode", default="global", choices=["global", "project"])
    add_skip_arg(parser, ["mcps", "acp-agents", "tier", "voice", "dcp", "marketplace"])
    args = parser.parse_args()
    enable_data_policy_cli(args)
    # One-way migration gate: native v2 configuration is only written for
    # a compatible host. A v1 (or unprobeable) host keeps its last honest
    # v1-shaped config; nothing is written this run.
    host_state, host_major = opencode_host.resolve_opencode_host()
    if not opencode_host.native_emission_decision(host_state, host_major, logger):
        return
    explicit_preset = args.preset
    source_root = Path(SCRIPT_DIR).resolve().parent
    logger.info("config source: %s/configs", source_root)
    chezmoi_source = os.environ.get("CHEZMOI_SOURCE_DIR")
    if chezmoi_source and Path(chezmoi_source).resolve() != source_root:
        logger.warning(
            "config source root %s differs from CHEZMOI_SOURCE_DIR %s; refusing to hide nested-worktree provenance",
            source_root,
            Path(chezmoi_source).resolve(),
        )
    skipped = parse_skip(
        args.skip, ["mcps", "acp-agents", "tier", "voice", "dcp", "marketplace"]
    )
    failures = 0

    configs_dir_path = os.path.abspath(
        os.path.join(os.path.dirname(SCRIPT_DIR), "configs")
    )

    opencode_dir = os.environ.get("OPENCODE_DIR")
    if opencode_dir:
        config_dir_path = os.path.abspath(os.path.expanduser(opencode_dir))
    else:
        config_dir_path = os.path.join(os.path.expanduser("~"), ".config", "opencode")

    # Fail closed on an unreadable existing managed config: a wholesale
    # regeneration would silently lose every entry it cannot parse —
    # including an upstream-registered Meridian plugin. Quarantine a private
    # copy of the unreadable file and stop; recovery is by inspection, never
    # by overwrite.
    _existing_managed_config = os.path.join(config_dir_path, OPENCODE_CONFIG_FILE_NAME)
    if args.mode == "global" and os.path.exists(_existing_managed_config):
        try:
            with open(_existing_managed_config, encoding="utf-8") as _existing_file:
                json.load(_existing_file)
        except (OSError, json.JSONDecodeError) as _unreadable:
            import time as _time

            _quarantine = os.path.join(
                config_dir_path,
                f"{OPENCODE_CONFIG_FILE_NAME}.unreadable-{int(_time.time())}",
            )
            try:
                shutil.copy2(_existing_managed_config, _quarantine)
                os.chmod(_quarantine, 0o600)
                _note = f"; quarantined to {_quarantine} (0600)"
            except OSError:
                _note = (
                    "; quarantine copy FAILED — nothing was changed except this message"
                )
            logger.critical(
                f"Existing {_existing_managed_config} is unreadable ({_unreadable}) — "
                f"refusing to overwrite user-owned config{_note}; resolve or remove the file and re-run."
            )
            sys.exit(1)

    # Load .env before validating selections so file-provided values cannot bypass the guard.
    env_path = os.path.join(config_dir_path, ".env")
    env_loaded = load_env(env_path)
    if env_loaded:
        logger.info(f"Sourced {env_path}")
    else:
        fallback_path = os.path.join(os.path.expanduser("~"), ".env")
        if load_env(fallback_path):
            logger.info(f"Sourced {fallback_path} (fallback)")
        else:
            logger.warning(
                f"{env_path} not found — run configure-secrets.py first for MCP server configs"
            )
    enable_data_policy_cli(args)

    # Validate after env loading but before any managed configuration write.
    try:
        configured_client_ceiling()
    except ValueError as error:
        logger.critical("Invalid local context ceiling: %s", error)
        return 1

    configured_preset = os.environ.get("DOTFILES_OPENCODE_TIER")
    requested_preset = explicit_preset or configured_preset
    installed_slim_path = os.path.join(config_dir_path, "oh-my-opencode-slim.json")
    had_installed_slim = os.path.lexists(installed_slim_path)
    if had_installed_slim:
        if os.path.islink(installed_slim_path) or not os.path.isfile(
            installed_slim_path
        ):
            parser.error(
                "Cannot safely inspect installed Slim config: expected a regular file"
            )
        try:
            with open(installed_slim_path, "rb") as f:
                installed_bytes = f.read()
            installed_slim = json.loads(installed_bytes)
        except (OSError, ValueError, UnicodeDecodeError):
            parser.error(
                "Cannot safely inspect installed Slim config; refusing overwrite"
            )
        if not isinstance(installed_slim, dict):
            parser.error(
                "Cannot safely inspect installed Slim config: expected an object"
            )
        disabled = set()
        if (
            isinstance(installed_slim, dict)
            and isinstance(installed_slim.get("preset"), str)
            and installed_slim.get("preset") in DISABLED_PRESETS
        ):
            disabled.add(installed_slim["preset"])
        council = (
            installed_slim.get("council") if isinstance(installed_slim, dict) else None
        )
        if (
            isinstance(council, dict)
            and isinstance(council.get("default_preset"), str)
            and council.get("default_preset") in DISABLED_PRESETS
        ):
            disabled.add(council["default_preset"])

        def scan_fallbacks(node):
            if isinstance(node, dict):
                for key, child in node.items():
                    if key == "fallback" and isinstance(child, dict):
                        for chain in child.values():
                            if isinstance(chain, list):
                                disabled.update(
                                    item
                                    for item in chain
                                    if isinstance(item, str)
                                    and item in DISABLED_PRESETS
                                )
                    else:
                        scan_fallbacks(child)
            elif isinstance(node, list):
                for child in node:
                    scan_fallbacks(child)

        scan_fallbacks(installed_slim)
        tiers = (
            installed_slim.get("_tiers", {}) if isinstance(installed_slim, dict) else {}
        )
        for tier in tiers.values() if isinstance(tiers, dict) else ():
            tier_council = tier.get("council", {}) if isinstance(tier, dict) else {}
            if (
                isinstance(tier_council, dict)
                and isinstance(tier_council.get("default_preset"), str)
                and tier_council.get("default_preset") in DISABLED_PRESETS
            ):
                disabled.add(tier_council["default_preset"])
        if disabled and not requested_preset:
            parser.error(
                "Installed Slim selects disabled preset(s) "
                f"{', '.join(sorted(disabled))}; choose an explicit --preset replacement"
            )
        if disabled:
            logger.warning(
                "Replacing installed disabled preset(s) %s with explicitly selected %s; "
                "the replacement may use paid routes. Review the route and cost implications before proceeding.",
                ", ".join(sorted(disabled)),
                requested_preset,
            )

    args.preset = requested_preset or "ollama-chatgpt"
    try:
        if args.preset not in DYNAMIC_FREE_PRESETS:
            reject_disabled_preset(args.preset)
        reject_disabled_preset(os.environ.get("DOTFILES_LOCAL_FALLBACK_PRESET", ""))
    except ValueError as error:
        parser.error(str(error))
    region_error = mistral_preset_region_error(args.preset, os.environ)
    if region_error:
        logger.critical("%s", region_error)
        return 1

    dynamic_registry = None
    dynamic_audit = None
    if args.preset in DYNAMIC_FREE_PRESETS:
        try:
            with open(get_slim_config_path(), encoding="utf-8") as source_file:
                source_registry = json.load(source_file)
            dynamic_registry, dynamic_audit = prepare_dynamic_free_registry(
                source_registry, [args.preset], os.environ
            )
        except Exception as error:
            logger.critical(
                "Unable to resolve dynamic free preset before writes: %s", error
            )
            sys.exit(1)

    # A stale, revoked or unattestable subscription generation must not become
    # new gateway-only client configuration. This is the same read-only
    # contract `configure-all.sh` preflights before the fleet writes any
    # gateway-only client, so a direct invocation is never weaker than the
    # orchestrator. Read-only: no generation, reload, admin request or restart.
    if get_litellm_proxy_mode():
        authorization = authorize_gateway_client("opencode")
        if not authorization.permitted:
            logger.critical(
                "Refusing gateway-only OpenCode configuration (%s): %s "
                "— reconcile an existing installation with 'make configure' (it restarts the managed "
                "producer and regenerates the clients); a bare 'make deploy' can stop at this hook "
                "when the producer was skipped, and a first install still needs DOTFILES_RUN_LITELLM_SETUP=1.",
                authorization.state,
                authorization.reason,
            )
            sys.exit(1)
        logger.info("Gateway authorisation: %s", authorization.state)

    if args.dry_run:
        logger.info(
            f"[dry-run] Would ensure config directory exists: {config_dir_path}"
        )
    else:
        os.makedirs(config_dir_path, exist_ok=True)

    use_local_env = os.environ.get("DOTFILES_USE_LOCAL_OLLAMA", "true").lower()
    with_local_ollama = use_local_env in ["true", "1"]

    local_ollama_models = []
    if with_local_ollama:
        try:
            local_ollama_models = list_local_ollama_models()
        except Exception:
            pass
    if (
        args.preset.startswith("local")
        and not local_ollama_models
        and not had_installed_slim
    ):
        logger.info(
            "No local models discovered during first OpenCode bootstrap for preset %s; "
            "skipping local configuration without writing unusable placeholders",
            args.preset,
        )
        return 0

    # Installed :cloud stubs stay daemon consumers; canonical cloud IDs are
    # never rewritten to stub IDs by this client generator.

    # Generate MCP Config (unless --skip-mcp was passed)
    mcp_config = {}
    # When --skip mcps, preserve existing MCP config instead of erasing it
    if args.mode == "global" and "mcps" in skipped:
        _output_path = os.path.join(config_dir_path, OPENCODE_CONFIG_FILE_NAME)
        if os.path.exists(_output_path):
            try:
                with open(_output_path, "r", encoding="utf-8") as _f:
                    _existing = json.load(_f)
                mcp_config = _existing.get("mcp", {})
                logger.info(
                    f"Preserving existing MCP config ({len(mcp_config)} servers) from {_output_path}"
                )
            except (json.JSONDecodeError, OSError) as e:
                logger.warning(
                    f"Could not read existing MCP config from {_output_path}: {e}"
                )
    if "mcps" not in skipped:
        mcp_args = [
            sys.executable,
            os.path.join(SCRIPT_DIR, "configure-mcp-tool.py"),
            "--mode",
            args.mode,
            "--env-file",
            env_path,
            "--dry-run",
            "--show-secrets",
            "--no-backup",
            "opencode",
        ]
        mcp_args += forward_common_args(args)
        # A failed/malformed child must never become an empty MCP catalogue:
        # downstream generation would then overwrite user-owned MCP entries.
        result = subprocess.run(mcp_args, capture_output=True, text=True, timeout=15)
        if result.returncode != 0:
            raise ValueError("MCP generator failed; preserving installed config")
        json_lines = [
            line
            for line in result.stdout.strip().splitlines()
            if not line.strip().startswith("#")
        ]
        mcp_json_str = "\n".join(json_lines).strip()
        if not mcp_json_str:
            raise ValueError("MCP generator returned no data")
        mrg_data = json.loads(mcp_json_str)
        if args.mode == "project" and mrg_data == {}:
            # A project with no MCP templates is a valid, empty project map.
            mcp_config = {}
        elif not isinstance(mrg_data, dict) or not isinstance(
            mrg_data.get("mcp"), dict
        ):
            raise ValueError("MCP generator returned invalid configuration")
        else:
            mcp_config = mrg_data["mcp"]

    # Direct global regeneration replaces the MCP map from templates. Carry
    # forward installed retired-name entries so the opt-in retirement policy
    # sees them instead of silently dropping user-owned registrations.
    if args.mode == "global":
        _carry_forward_retired_mcp(
            mcp_config, os.path.join(config_dir_path, OPENCODE_CONFIG_FILE_NAME)
        )

    # Read externalized models configs
    openai_models_path = os.path.join(
        configs_dir_path, "opencode", "openai-models.json"
    )
    ollama_cloud_models_path = os.path.join(
        configs_dir_path, "opencode", "ollama-cloud-models.json"
    )
    anthropic_models_path = os.path.join(
        configs_dir_path, "opencode", "anthropic-models.json"
    )
    opencode_models_path = os.path.join(
        configs_dir_path, "opencode", "opencode-models.json"
    )
    github_copilot_models_path = os.path.join(
        configs_dir_path, "opencode", "github-copilot-models.json"
    )
    google_models_path = os.path.join(
        configs_dir_path, "opencode", "google-models.json"
    )
    openrouter_models_path = os.path.join(
        configs_dir_path, "opencode", "openrouter-models.json"
    )

    openai_models = {}
    ollama_cloud_models = {}
    anthropic_models = {}
    opencode_models = {}
    github_copilot_models = {}
    google_models = {}
    openrouter_models = {}

    if os.path.exists(openai_models_path):
        with open(openai_models_path, "r", encoding="utf-8") as f:
            openai_models = json.load(f).get("models", {})
    if os.path.exists(ollama_cloud_models_path):
        with open(ollama_cloud_models_path, "r", encoding="utf-8") as f:
            ollama_cloud_models = json.load(f).get("models", {})
    if os.path.exists(anthropic_models_path):
        with open(anthropic_models_path, "r", encoding="utf-8") as f:
            anthropic_models = json.load(f).get("models", {})
    if os.path.exists(opencode_models_path):
        with open(opencode_models_path, "r", encoding="utf-8") as f:
            opencode_models = json.load(f).get("models", {})
    if os.path.exists(github_copilot_models_path):
        with open(github_copilot_models_path, "r", encoding="utf-8") as f:
            github_copilot_models = json.load(f).get("models", {})
    if os.path.exists(google_models_path):
        with open(google_models_path, "r", encoding="utf-8") as f:
            google_models = json.load(f).get("models", {})
    if os.path.exists(openrouter_models_path):
        with open(openrouter_models_path, "r", encoding="utf-8") as f:
            openrouter_models = json.load(f).get("models", {})

    for provider_name, model_map in (
        ("openai", openai_models),
        ("ollama-cloud", ollama_cloud_models),
        ("anthropic", anthropic_models),
        ("opencode", opencode_models),
        ("github-copilot", github_copilot_models),
        ("google", google_models),
        ("openrouter", openrouter_models),
    ):
        filtered = filter_allowlist_models(provider_name, model_map, os.environ)
        if provider_name == "openai":
            openai_models = filtered
        elif provider_name == "ollama-cloud":
            ollama_cloud_models = filtered
        elif provider_name == "anthropic":
            anthropic_models = filtered
        elif provider_name == "opencode":
            opencode_models = filtered
        elif provider_name == "github-copilot":
            github_copilot_models = filtered
        elif provider_name == "google":
            google_models = filtered
        elif provider_name == "openrouter":
            openrouter_models = filtered

    models_dev_data = fetch_models_dev()

    # Decode local ollama
    local_ollama = {}
    local_engine_models = {}
    for model in local_ollama_models:
        if isinstance(model, dict) and model.get("provider") != "ollama":
            local_engine_models.setdefault(model.get("provider"), []).append(model)
    local_engine_providers = {
        provider: block
        for provider, models in local_engine_models.items()
        if (block := build_local_provider(provider, models))
    }
    ollama_models = [
        model
        for model in local_ollama_models
        if not isinstance(model, dict)
        or not (
            (engine := resolve_engine(model.get("provider", "ollama")))
            and engine.get("provider_config")
        )
    ]
    if ollama_models:
        # Untyped Ollama discovery cannot distinguish a decision/ASR/embedding
        # model from a legacy chat model. The name-level guard keeps specialized
        # families out of the selectable chat provider; their gateway modality
        # rows are published separately by LiteLLM.
        model_names = sorted(
            name
            for name in (
                m["name"] if isinstance(m, dict) else str(m) for m in ollama_models
            )
            if name and not is_specialized_model_name(name)
        )
        # Enrich local Ollama models with context_length from `ollama show`
        # (ground truth — models.dev has no bare `ollama` provider). Local
        # models are free, so no cost field.
        models_obj = {}
        for name in model_names:
            native = get_ollama_context_length(name)
            ctx = local_ollama_context(native)
            models_obj[name] = build_model_entry(
                name,
                models_dev_data,
                "ollama-cloud",
                ollama_context=ctx,
                # Resolve local/cloud modalities from the models.dev catalog
                # or ollama show; the image hook routes attachments to the observer.
                modalities=get_ollama_modalities(name, models_dev_data),
            )
        if models_obj:
            local_ollama = local_provider_block("ollama", models_obj)

    # include_anthropic governs the anthropic provider block in global mode.
    # Project mode derives providers from the preset instead (see below).
    # Meridian-configured machines keep the Anthropic coverage regardless of
    # preset (the v1 flow keyed this off MERIDIAN_PLUGIN_PATH).
    include_anthropic = (
        args.preset
        in [
            "ollama-chatgpt-anthropic",
            "chatgpt-anthropic",
            "omo-slim-forty-dollars",
            "anthropic",
            "max",
        ]
        or is_meridian_configured()
    )

    # Allow access to cross-platform temp directories (/tmp, macOS
    # $TMPDIR, Windows %TEMP%) without prompting. These are used by
    # subagent fanout, build tools, and the orchestrator's own
    # configure-project.py (tempfile.mkdtemp).
    _external_dir_permissions = {
        "/tmp/**": "allow",
        "/var/tmp/**": "allow",
        "/var/folders/**": "allow",
        "/private/tmp/**": "allow",
        "/private/var/folders/**": "allow",
        "~/AppData/Local/Temp/**": "allow",
    }

    configured_plugins = active_plugin_specs()
    # Disabling a package in the manifest alone does not suppress its cache.
    context_mode_directives = (
        []
        if any(spec.startswith("context-mode@") for spec in configured_plugins)
        else ["-context-mode"]
    )
    if args.mode == "project":
        # Project configs must be self-sufficient: emit every provider the
        # selected preset references, and reset disabled_providers so an
        # unrelated global tier cannot suppress them. This makes project
        # presets orthogonal to the global tier (e.g. global `pro` disables
        # anthropic, but a project `anthropic` preset still works).
        try:
            needed_providers = get_preset_providers(args.preset, get_slim_config_path())
            if dynamic_registry is not None:
                needed_providers = {
                    ref["model"].split("/", 1)[0]
                    for ref in dynamic_registry["presets"][args.preset].values()
                    if isinstance(ref, dict) and isinstance(ref.get("model"), str)
                }
        except Exception as e:
            logger.warning(
                f"Could not derive required providers for preset "
                f"'{args.preset}' ({e}); project config may be incomplete."
            )
            needed_providers = set()

        config = {
            "$schema": "https://opencode.ai/config.json",
            "default_agent": "orchestrator",
            "mcp": mcp_config,
            "providers": {},
            "plugins": [],
            "agents": {},
            # Always reset; project presets must not inherit a global tier's
            # disabled_providers (e.g. global `pro` disables anthropic).
            "disabled_providers": [],
        }

        if "openai" in needed_providers and openai_models:
            config["providers"]["openai"] = {
                "models": {
                    mid: build_model_entry(mid, models_dev_data, "openai")
                    for mid in openai_models
                }
            }
        if "anthropic" in needed_providers and anthropic_models:
            config["providers"]["anthropic"] = {
                "models": {
                    mid: build_model_entry(mid, models_dev_data, "anthropic")
                    for mid in anthropic_models
                }
            }
        # Project cloud identities use the direct cloud provider; local daemon
        # stubs are never substituted for canonical IDs.
        if "ollama-cloud" in needed_providers and ollama_cloud_models:
            config["providers"]["ollama-cloud"] = {
                "models": {
                    mid: build_model_entry(mid, models_dev_data, "ollama-cloud")
                    for mid in ollama_cloud_models
                }
            }
        if "ollama" in needed_providers and local_ollama:
            config["providers"]["ollama"] = local_ollama
        for provider, block in local_engine_providers.items():
            register_local_provider(config, provider, block)
        if "opencode" in needed_providers and opencode_models:
            config["providers"]["opencode"] = {
                "models": {
                    mid: build_model_entry(mid, models_dev_data, "opencode")
                    for mid in opencode_models
                },
                "settings": {
                    "baseURL": "https://opencode.ai/zen/v1",
                    **(
                        {"apiKey": "{env:OPENCODE_API_KEY}"}
                        if os.environ.get("OPENCODE_API_KEY")
                        else {}
                    ),
                },
            }
        if "github-copilot" in needed_providers and github_copilot_models:
            config["providers"]["github-copilot"] = {
                "models": {
                    mid: build_model_entry(mid, models_dev_data, "github-copilot")
                    for mid in github_copilot_models
                },
                "settings": {"baseURL": "https://api.githubcopilot.com"},
            }

        if dynamic_registry is not None:
            selected_roles = dynamic_registry["presets"][args.preset]
            dynamic_models = {}
            for role in selected_roles.values():
                ref = role.get("model") if isinstance(role, dict) else None
                if isinstance(ref, str) and "/" in ref:
                    provider, model_id = ref.split("/", 1)
                    dynamic_models.setdefault(provider, set()).add(model_id)
            for provider, model_ids in dynamic_models.items():
                endpoint = PROVIDER_ENDPOINTS.get(provider)
                if endpoint:
                    config["providers"][provider] = {
                        "models": {
                            model_id: build_model_entry(
                                model_id, models_dev_data, provider
                            )
                            for model_id in model_ids
                        },
                        "settings": {
                            "baseURL": endpoint["baseUrl"],
                            "apiKey": "{env:%s}" % endpoint["apiKeyEnv"],
                        },
                    }

        # Mirror oh-my-opencode-slim PR #520: disable the full OpenCode
        # built-in agent set replaced by OMOS (build, explore, general, plan).
        # Preserve any existing agent entries instead of wholesale-replacing.
        for _agent_name in ("build", "explore", "general", "plan"):
            _existing = config["agents"].get(_agent_name)
            config["agents"][_agent_name] = {
                **(_existing if isinstance(_existing, dict) else {}),
                "disabled": True,
            }

        if not config["plugins"]:
            del config["plugins"]
        if not config["mcp"]:
            del config["mcp"]
        if not config["providers"]:
            del config["providers"]
        # Note: disabled_providers is intentionally retained even when empty,
        # so it overrides (clears) any inherited global disabled_providers.

    else:
        try:
            global_needed_providers = get_preset_providers(
                args.preset, get_slim_config_path()
            )
        except Exception as e:
            logger.warning(
                f"Could not derive required providers for preset "
                f"'{args.preset}' ({e}); using legacy global provider rules."
            )
            global_needed_providers = set()
        # Machine-state-dependent Meridian registration (meridian setup --v2
        # is not manifest-owned); filtered against the manifest entries.
        meridian_preserved = [
            entry
            for entry in meridian_preserved_entries(config_dir_path)
            if entry not in configured_plugins
        ]
        config = {
            "$schema": "https://opencode.ai/config.json",
            "default_agent": "orchestrator",
            "mcp": mcp_config,
            "compaction": {"auto": False},
            "providers": {},
            "plugins": [
                configured_plugins[0],
                # Manifest order drives the array; the plannotator entry is
                # the one spec emitted as a {package, options} object.
                *[
                    (
                        {
                            "package": plugin_spec,
                            "options": {
                                "workflow": "plan-agent",
                                "planningAgents": [
                                    "orchestrator",
                                    "council",
                                    "claude",
                                    "codex",
                                    "gemini",
                                    "junie",
                                    "copilot",
                                    "opencode",
                                ],
                            },
                        }
                        if plugin_spec.startswith("@plannotator/opencode")
                        else plugin_spec
                    )
                    for plugin_spec in configured_plugins[1:]
                ],
                *context_mode_directives,
                # OpenCode v2 may load already-installed package plugins even
                # after their manifest entry disappears. Disable the retired
                # memory plugin explicitly; never delete its user-owned data.
                "-opencode-mem",
                # OpenCode v2 also loads previously installed package plugins
                # from its cache. Manifest removal alone does not disable the
                # broken VibeGuard pre-tool hook on already provisioned hosts.
                # Cover both the package-derived and short plugin IDs.
                "-opencode-vibeguard.*",
                "-vibeguard.*",
                # Upstream Meridian registration, preserved verbatim; keep
                # this last for the existing registration-order contract.
                *meridian_preserved,
            ],
            "agents": {
                "build": {"disabled": True},
                "explore": {"disabled": True},
                "general": {"disabled": True},
                "plan": {"disabled": True},
            },
            "disabled_providers": [
                "google-vertex-anthropic",
                "google-vertex",
                "amazon-bedrock",
            ],
        }

        if args.preset.startswith("local"):
            if local_ollama:
                config["providers"]["ollama"] = local_ollama

            config["disabled_providers"].extend(["openai", "anthropic", "ollama-cloud"])
        elif args.preset in ("omo-slim-openai", "omo-slim-thirty-dollars"):
            if openai_models:
                config["providers"]["openai"] = {
                    "models": {
                        mid: build_model_entry(mid, models_dev_data, "openai")
                        for mid in openai_models
                    }
                }
            if opencode_models:
                config["providers"]["opencode"] = {
                    "models": {
                        mid: build_model_entry(mid, models_dev_data, "opencode")
                        for mid in opencode_models
                    },
                    "settings": {
                        "baseURL": "https://opencode.ai/zen/v1",
                        **(
                            {"apiKey": "{env:OPENCODE_API_KEY}"}
                            if os.environ.get("OPENCODE_API_KEY")
                            else {}
                        ),
                    },
                }
            if args.preset == "omo-slim-thirty-dollars" and github_copilot_models:
                config["providers"]["github-copilot"] = {
                    "models": {
                        mid: build_model_entry(mid, models_dev_data, "github-copilot")
                        for mid in github_copilot_models
                    },
                    "settings": {"baseURL": "https://api.githubcopilot.com"},
                }
            config["disabled_providers"].extend(["anthropic", "ollama-cloud", "ollama"])
        elif args.preset in DYNAMIC_FREE_PRESETS:
            selected_roles = dynamic_registry["presets"][args.preset]
            dynamic_models = {}
            for role in selected_roles.values():
                ref = role.get("model") if isinstance(role, dict) else None
                if isinstance(ref, str) and "/" in ref:
                    provider, model_id = ref.split("/", 1)
                    dynamic_models.setdefault(provider, set()).add(model_id)
            needed_providers = set(dynamic_models)
            for provider, model_ids in dynamic_models.items():
                endpoint = PROVIDER_ENDPOINTS.get(provider)
                if endpoint:
                    config["providers"][provider] = {
                        "models": {
                            model_id: build_model_entry(
                                model_id, models_dev_data, provider
                            )
                            for model_id in model_ids
                        },
                        "settings": {
                            "baseURL": endpoint["baseUrl"],
                            "apiKey": "{env:%s}" % endpoint["apiKeyEnv"],
                        },
                    }
            config["disabled_providers"].extend(
                provider
                for provider in (
                    "openai",
                    "anthropic",
                    "ollama-cloud",
                    "ollama",
                    "github-copilot",
                    "google",
                    "openrouter",
                    "opencode",
                )
                if provider not in needed_providers
            )
        elif args.preset == "omo-slim-opencode-zen-free":
            if "openai" in global_needed_providers and openai_models:
                config["providers"]["openai"] = {
                    "models": {
                        mid: build_model_entry(mid, models_dev_data, "openai")
                        for mid in openai_models
                    }
                }
            if opencode_models:
                config["providers"]["opencode"] = {
                    "models": {
                        mid: build_model_entry(mid, models_dev_data, "opencode")
                        for mid in opencode_models
                    },
                    "settings": {
                        "baseURL": "https://opencode.ai/zen/v1",
                        **(
                            {"apiKey": "{env:OPENCODE_API_KEY}"}
                            if os.environ.get("OPENCODE_API_KEY")
                            else {}
                        ),
                    },
                }
            config["disabled_providers"].extend(
                ["openai", "anthropic", "ollama-cloud", "ollama", "github-copilot"]
            )
            config["disabled_providers"] = [
                provider
                for provider in config["disabled_providers"]
                if provider not in global_needed_providers
            ]
        elif args.preset == "free":
            for provider, models in (
                ("opencode", opencode_models),
                ("google", google_models),
                ("openrouter", openrouter_models),
            ):
                endpoint = PROVIDER_ENDPOINTS[provider]
                if not os.environ.get(endpoint["apiKeyEnv"]):
                    logger.warning(
                        "%s key unavailable — skipping %s provider",
                        endpoint["apiKeyEnv"],
                        provider,
                    )
                    continue
                config["providers"][provider] = {
                    "models": {
                        mid: build_model_entry(mid, models_dev_data, provider)
                        for mid in models
                    },
                    "settings": {
                        "baseURL": endpoint["baseUrl"],
                        "apiKey": "{env:%s}" % endpoint["apiKeyEnv"],
                    },
                }
            config["disabled_providers"].extend(
                ["openai", "anthropic", "ollama-cloud", "ollama", "github-copilot"]
            )
            config["disabled_providers"] = [
                provider
                for provider in config["disabled_providers"]
                if provider not in global_needed_providers
            ]
        elif args.preset == "anthropic":
            if include_anthropic and anthropic_models:
                enriched_anthropic = {
                    mid: build_model_entry(mid, models_dev_data, "anthropic")
                    for mid in anthropic_models
                }
                config["providers"]["anthropic"] = {"models": enriched_anthropic}
            config["disabled_providers"].extend(["openai", "ollama-cloud", "ollama"])
        elif args.preset in ("chatgpt-anthropic", "omo-slim-forty-dollars"):
            if openai_models:
                enriched_openai = {
                    mid: build_model_entry(mid, models_dev_data, "openai")
                    for mid in openai_models
                }
                config["providers"]["openai"] = {"models": enriched_openai}
            if include_anthropic and anthropic_models:
                enriched_anthropic = {
                    mid: build_model_entry(mid, models_dev_data, "anthropic")
                    for mid in anthropic_models
                }
                config["providers"]["anthropic"] = {"models": enriched_anthropic}
            config["disabled_providers"].extend(["ollama-cloud", "ollama"])
        else:
            if openai_models:
                enriched_openai = {
                    mid: build_model_entry(mid, models_dev_data, "openai")
                    for mid in openai_models
                }
                config["providers"]["openai"] = {"models": enriched_openai}
            if ollama_cloud_models and args.preset != "chatgpt":
                combined_models, direct_cloud_models = _build_ollama_cloud_model_maps(
                    ollama_cloud_models,
                    models_dev_data,
                    local_ollama,
                    args.preset,
                )
                _register_ollama_cloud_routes(
                    config,
                    combined_models,
                    direct_cloud_models,
                    local_ollama,
                    args.preset,
                )
            elif local_ollama and not excludes_local_ollama(args.preset):
                # No cloud models at all; local-only provider
                config["providers"]["ollama"] = local_ollama
            if include_anthropic and anthropic_models:
                enriched_anthropic = {
                    mid: build_model_entry(mid, models_dev_data, "anthropic")
                    for mid in anthropic_models
                }
                config["providers"]["anthropic"] = {"models": enriched_anthropic}
            if is_ollama_cloud_only_preset(args.preset):
                config["providers"].pop("openai", None)
                config["providers"].pop("anthropic", None)
                config["providers"].pop("mistral", None)
                config["disabled_providers"].extend(
                    ["openai", "anthropic", "mistral", "ollama"]
                )
            elif is_pro_mixed_preset(args.preset):
                config["providers"].pop("anthropic", None)
                config["disabled_providers"].extend(["anthropic", "ollama"])
            elif is_max_mixed_preset(args.preset):
                config["providers"].pop("ollama", None)
                config["disabled_providers"].extend(["ollama"])
            elif args.preset == "chatgpt":
                config["providers"].pop("anthropic", None)
                config["disabled_providers"].extend(
                    ["anthropic", "ollama-cloud", "ollama"]
                )

        # Gated oMLX registration for every global tier class (one hoisted
        # call after the tier chain so omlx/ fallbacks always resolve).
        for provider, block in local_engine_providers.items():
            register_local_provider(config, provider, block)

        if not config["mcp"]:
            del config["mcp"]

    # Optional direct inference pools are deliberately disabled in gateway
    # mode. Gateway aliases are independently qualified by the LiteLLM
    # catalogue; direct configuration must not silently bypass that choice.
    if not get_litellm_proxy_mode():
        optional_routes = selected_optional_providers(os.environ, preset=args.preset)
        for provider, base_url in optional_routes.items():
            if args.mode == "project" and provider not in needed_providers:
                continue
            spec = PROVIDER_ENDPOINTS[provider]
            config.setdefault("providers", {})[provider] = {
                "package": OPENCODE_V2_COMPATIBLE_PROVIDER_PACKAGE,
                "settings": {
                    "baseURL": base_url,
                    "apiKey": "{env:" + spec["apiKeyEnv"] + "}",
                },
                "models": {
                    mid: build_model_entry(mid, models_dev_data, provider)
                    for mid in provider_models(provider, os.environ)
                },
            }

    servable_routes = (
        servable_local_routes(local_ollama_models) if local_ollama_models else None
    )
    isolate_mistral_preset_providers(
        config,
        args.preset,
        local_engine_providers,
        _selected_model_providers(
            args, args.preset, servable_routes, set(local_engine_providers)
        ),
        local_ollama=local_ollama,
    )

    if dynamic_registry is not None and get_litellm_proxy_mode():
        dynamic_registry = route_dynamic_free_registry(
            dynamic_registry, dynamic_audit, args.preset, config
        )

    # Convert every selected local/cloud/LiteLLM model to native v2 metadata.
    _native_provider_models(config)
    # Native permissions and MCP envelopes; v2-ignored fields are dropped.
    config["permissions"] = _native_permissions(
        _external_dir_permissions, config.pop("permissions", None)
    )
    # Explicitly gate ctx_* execution: native shell denial alone does not
    # cover ctx_execute in JavaScript/Python. The agent cannot self-upgrade.
    config["permissions"].extend(context_mode_permission_rules(configured_plugins))
    if config.get("mcp"):
        config["mcp"] = _native_mcp_config(config["mcp"])
        retired_matches = find_opencode_managed_entries(config["mcp"])
        if retired_matches:
            if os.environ.get("DOTFILES_RETIRE_MCP_SERVERS", "0") == "1":
                retired = retire_opencode_mcp(config["mcp"])
                logger.info(
                    "Retired stale MCP server(s): %s", ", ".join(sorted(retired))
                )
            else:
                logger.warning(
                    "Preserving retired managed MCP server(s) %s; set "
                    "DOTFILES_RETIRE_MCP_SERVERS=1 for one explicit cleanup run",
                    ", ".join(sorted(retired_matches)),
                )
    config.pop("server", None)
    config.pop("logLevel", None)

    # Prepare both managed outputs before either one is installed.
    output_path = os.path.join(config_dir_path, OPENCODE_CONFIG_FILE_NAME)
    if args.mode == "global" and os.path.isfile(output_path):
        # The regular OpenCode generator writes its config directly, not via
        # configure-mcp-tool's merge path. Enforce the same fail-closed rule.
        with open(output_path, "r", encoding="utf-8") as existing_handle:
            existing_config = json.load(existing_handle)
        ensure_basic_memory_ownership(existing_config, config, "mcp")

    if args.mode == "project":
        try:
            project_candidate = (
                config
                if dynamic_registry is not None and get_litellm_proxy_mode()
                else prepare_project_candidate(config)
            )
            opencode_candidate = json.dumps(project_candidate, indent=2) + "\n"
        except Exception as e:
            logger.critical(f"Failed to prepare OpenCode project config: {e}")
            sys.exit(1)
        if args.dry_run:
            logger.info(f"[dry-run] Would write opencode.json to {output_path}")
        else:
            write_private_atomic(output_path, opencode_candidate)
        summary_lines = [
            "OpenCode project config written!",
            "",
            f"Config written to: {output_path}",
            "  • Project MCPs, providers, and agent overrides",
            "",
            "Note: oh-my-opencode-slim.json is NOT written in project mode.",
            "      Use configure-opencode-tier.py in the project directory to set project-tier preset.",
            "Configure script complete!",
        ]
        logger.info("\n".join(summary_lines))
        return

    # global mode:
    # 2. Write oh-my-opencode-slim.json
    presets_json_path = os.path.join(
        configs_dir_path, "opencode", "oh-my-opencode-slim.json"
    )
    logger.info(
        f"Writing {os.path.join(config_dir_path, 'oh-my-opencode-slim.json')}..."
    )
    if not os.path.exists(presets_json_path):
        logger.critical(f"presets.json not found at {presets_json_path}")
        sys.exit(1)

    if "marketplace" not in skipped and not args.dry_run:
        try:
            with open(presets_json_path, encoding="utf-8") as source_file:
                source_marketplace = json.load(source_file)
            package_ids = sorted(
                {
                    package
                    for preset in source_marketplace.get("presets", {}).values()
                    if isinstance(preset, dict)
                    for package in preset.get("marketplace", {}).get("agents", [])
                }
            )
            reconcile_marketplace(package_ids)
        except Exception as exc:
            logger.warning(
                "Marketplace reconcile could not read source configuration: %s", exc
            )

    try:
        with open(presets_json_path, "r", encoding="utf-8") as f:
            slim_data = json.load(f)
        if dynamic_registry is not None:
            slim_data = dynamic_registry
            slim_data.setdefault("council", {})["default_preset"] = args.preset
        else:
            slim_data = without_disabled_presets(slim_data)
        standard_slim_data = json.loads(json.dumps(slim_data))
        slim_data = apply_policy_preset_balance(slim_data, os.environ)
        slim_data = apply_dormant_policy_fallback(
            slim_data, standard_slim_data, config, selected_preset=args.preset
        )
        previous_slim_path = os.path.join(config_dir_path, "oh-my-opencode-slim.json")
        previous_slim = None
        if os.path.isfile(previous_slim_path):
            try:
                with open(previous_slim_path, encoding="utf-8") as f:
                    previous_slim = json.load(f)
            except (OSError, ValueError):
                raise RuntimeError(
                    "Cannot safely inspect installed Slim config; refusing overwrite"
                ) from None
        acp_agents_source_path = os.path.join(
            configs_dir_path, "opencode", "acp-agents.json"
        )
        acp_merge_ready = False
        if "acp-agents" in skipped:
            logger.info("Skipping ACP agent wrappers")
        elif args.dry_run:
            logger.info(
                "[dry-run] Would run configure-acp-agents.py (skipped: child has no --dry-run)"
            )
        else:
            try:
                acp_result = subprocess.run(  # nosec B603 - fixed repo script via Python, no shell
                    [
                        sys.executable,
                        os.path.join(SCRIPT_DIR, "configure-acp-agents.py"),
                        "--preset",
                        args.preset,
                    ],
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                if acp_result.returncode != 0:
                    stderr = (acp_result.stderr or acp_result.stdout or "").strip()
                    logger.error(
                        f"ACP agent generation failed (exit {acp_result.returncode}); skipping merge"
                        + (f": {stderr}" if stderr else "")
                    )
                    failures += 1
                elif not os.path.exists(acp_agents_source_path):
                    logger.error(
                        f"ACP agent generation completed but {acp_agents_source_path} was not found; skipping merge"
                    )
                    failures += 1
                else:
                    try:
                        slim_data = json.loads(
                            merge_acp_agents_candidate(
                                json.dumps(slim_data), acp_agents_source_path
                            )
                        )
                        acp_merge_ready = True
                    except Exception as error:
                        logger.warning(
                            f"Failed to merge acpAgents into oh-my-opencode-slim.json: {error}"
                        )
                        failures += 1
            except Exception as error:
                logger.error(f"Failed to configure ACP agents: {error}")
                failures += 1
        opencode_candidate, slim_candidate = prepare_config_candidates(
            config,
            slim_data,
            previous_slim,
            preserve_dynamic=dynamic_registry is not None,
            selected_preset=args.preset,
        )
        if acp_merge_ready:
            base_data = json.loads(slim_candidate)
            base_data["acpAgents"] = slim_data["acpAgents"]
            slim_candidate = json.dumps(base_data, indent=2) + "\n"
        tier_candidate = None
        if "tier" not in skipped and not args.dry_run:
            tier_args_list = (
                build_tier_args(
                    tier=args.preset, no_local_fallbacks=not with_local_ollama
                )
                + forward_model_override_args(args)
                + forward_data_policy_args(args)
                + forward_min_reasoning_embedding_arg(args)
            )
            tier_args = (
                [
                    sys.executable,
                    os.path.join(SCRIPT_DIR, "configure-opencode-tier.py"),
                ]
                + tier_args_list
                + ["--paired-writer"]
            )
            tier_candidate = prepare_tier_candidate(
                config_dir_path,
                tier_args,
                config,
                base_slim=slim_data,
                previous_slim=previous_slim,
                selected_preset=args.preset,
                **({"preserve_dynamic": True} if dynamic_registry is not None else {}),
            )
        if not args.dry_run and tier_candidate is None:
            validate_selected_policy_inventory(slim_data, config, args.preset)
    except Exception as e:
        logger.critical(f"Failed to prepare OpenCode Slim config: {e}")
        sys.exit(1)

    # The paired tier writer may admit late-bound local providers/models into
    # the live consumer config. Re-serialize after staging so the installed
    # opencode.json includes every admission the final Slim payload references.
    if tier_candidate is not None:
        opencode_candidate = json.dumps(config, indent=2) + "\n"

    slim_output_path = os.path.join(config_dir_path, "oh-my-opencode-slim.json")
    if args.dry_run:
        logger.info(
            f"[dry-run] Would write routed oh-my-opencode-slim.json to {config_dir_path}"
        )
        logger.info(f"[dry-run] Would write opencode.json to {output_path}")
    else:
        try:
            install_config_pair(
                slim_output_path,
                output_path,
                tier_candidate if tier_candidate is not None else slim_candidate,
                opencode_candidate,
            )
            logger.info("oh-my-opencode-slim.json written (base config)")
            logger.info("opencode.json written")
        except Exception as error:
            logger.critical("%s", error)
            sys.exit(1)

    if args.mode == "project":
        return

    # 3. Report the active tier. Step 2 installs it as part of the config pair
    # (see tier_candidate); there is no separate tier write here, so never
    # claim one succeeded. This used to log success while acp_merge_ready
    # silently dropped the tier and left the base preset active.
    if "tier" in skipped:
        logger.info("Skipping active tier configuration")
    elif args.dry_run:
        logger.info(f"[dry-run] Active tier would be {args.preset}")
    elif tier_candidate is not None:
        logger.info(f"Active tier applied: {args.preset}")
    else:
        logger.warning(f"Active tier {args.preset} was not applied")
        failures += 1

    # 4. Configure voice plugin (cli.json)
    if "voice" in skipped:
        logger.info("Skipping voice plugin configuration")
    else:
        logger.info("Configuring voice plugin...")
    try:
        if "voice" in skipped:
            pass
        else:
            # Omit --stt-transport so tier changes preserve the saved microphone policy.
            # Qualify STT during deploy so a gateway-served oMLX ASR alias is
            # installed instead of omitting the route as unprobed.
            voice_args = [
                sys.executable,
                os.path.join(SCRIPT_DIR, "configure-opencode-voice.py"),
                "--preset",
                args.preset,
                "--probe-routes",
            ] + forward_common_args(args)
            voice_args += forward_model_override_args(args)
            voice_args += forward_min_reasoning_embedding_arg(args)
            if args.no_backup:
                voice_args.append("--no-backup")
            subprocess.run(voice_args, check=True)
            logger.info("Voice plugin configured")
    except Exception as e:
        logger.error(f"Failed to configure voice plugin: {e}")
        failures += 1

    # 4b. DCP: remove obsolete tui.json registration (manifest owns v2 loading)
    if "dcp" in skipped:
        logger.info("Skipping DCP TUI plugin configuration")
    else:
        logger.info("Configuring DCP TUI plugin...")
    try:
        if "dcp" in skipped:
            pass
        else:
            dcp_args = [
                sys.executable,
                os.path.join(SCRIPT_DIR, "configure-opencode-dcp.py"),
            ] + forward_common_args(args)
            if args.no_backup:
                dcp_args.append("--no-backup")
            subprocess.run(dcp_args, check=True)
            logger.info("DCP TUI plugin configured")
    except Exception as e:
        logger.error(f"Failed to configure DCP TUI plugin: {e}")
        failures += 1

    summary_lines = [
        "OpenCode configured!",
        "",
        f"Config written to: {config_dir_path}",
        "  • opencode.json (providers, MCP servers, plugins)",
        f"  • oh-my-opencode-slim.json (all presets, active: {args.preset})",
        "  • acp-agents.json (ACP-capable agent wrappers — see ~/.config/opencode/oh-my-opencode-slim.json)",
        "  • cli.json (voice TUI-client plugin config)",
        "",
        "To switch tiers:",
        "     configure-opencode-tier.py --preset pro",
        "     configure-opencode-tier.py --preset ollama-chatgpt",
        "     configure-opencode-tier.py --preset ollama-chatgpt-anthropic",
        "     configure-opencode-tier.py --preset chatgpt",
        "     configure-opencode-tier.py --preset anthropic",
        "     configure-opencode-tier.py --preset omo-slim-openai",
        "     configure-opencode-tier.py --preset omo-slim-thirty-dollars",
        "     configure-opencode-tier.py --preset omo-slim-opencode-zen-free",
        "     configure-opencode-tier.py --preset local",
        "     configure-opencode-tier.py --preset local-solo",
        "",
        "To regenerate without local ollama:",
        "     set DOTFILES_USE_LOCAL_OLLAMA=0 and re-run configure-opencode.py",
        "",
        "To add/update Meridian proxy plugin:",
        "     configure-meridian.py",
        "",
        "To configure voice plugin separately:",
        "     configure-opencode-voice.py --preset <tier>",
        "",
        "Configure script complete!",
    ]
    logger.info("\n".join(summary_lines))
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    raise SystemExit(main())
