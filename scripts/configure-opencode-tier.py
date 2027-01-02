#!/usr/bin/env python3
"""
OpenCode Tier Helper.
Handles local Ollama model role classification and placeholder resolution.
"""

import copy
import sys
import json
import importlib.util
import argparse
import os
import stat
from typing import Optional

SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
LIB_DIR = SCRIPT_DIR if SCRIPT_DIR.endswith("lib") else os.path.join(SCRIPT_DIR, "lib")
if LIB_DIR not in sys.path:
    sys.path.insert(0, LIB_DIR)

from env import load_env  # noqa: E402 -- local import follows bootstrap.

import logger  # noqa: E402 -- local imports follow the scripts/lib sys.path bootstrap.
from opencode_config import (  # noqa: E402 -- local import follows bootstrap.
    get_available_tiers,
    normalize_marketplace_activation,
)
from local_engines import (  # noqa: E402 -- local import follows bootstrap.
    engine_gate_active,
    resolve_engine,
)
from tier_resolve import (  # noqa: E402 -- local import follows bootstrap.
    list_local_ollama_models,
    servable_local_routes,
)
from cli_helpers import (  # noqa: E402 -- local import follows bootstrap.
    add_common_args,
    add_data_policy_args,
    add_model_override_args,
    enable_data_policy_cli,
    preset_choice_type,
)
from constants import get_litellm_proxy_mode  # noqa: E402
import tier_registry  # noqa: E402 -- local import follows bootstrap.
from provider_endpoints import (  # noqa: E402
    POLICY_BALANCED_PRESETS,
    apply_policy_preset_balance,
    mistral_preset_region_error,
    model_ref_is_nonstandard,
    model_ref_policy_allowed,
)
from unavailable_presets import (  # noqa: E402 -- scripts/lib bootstrap above.
    DISABLED_PRESETS,
    reject_disabled_preset,
    without_disabled_presets,
)
from free_preset_registry import PRESETS as DYNAMIC_FREE_PRESETS  # noqa: E402
from free_preset_runtime import prepare_dynamic_free_registry  # noqa: E402

OPENCODE_CONFIG_FILENAME = "opencode.json"


def _csv_env(name):
    return [
        value.strip() for value in os.environ.get(name, "").split(",") if value.strip()
    ]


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


def _reject_policy_denied_refs(policy_refs):
    denied = sorted(
        ref for ref in policy_refs if not model_ref_policy_allowed(ref, os.environ)
    )
    if denied:
        raise RuntimeError(
            "Tier switch would reference policy-gated model(s) "
            f"{', '.join(denied)}, but the current data-policy/region gate excludes "
            "them; rerun with --allow-nonstandard-data-policy-models on an allowed "
            "region"
        )


def _consumer_advertised_model_refs(config_dir):
    path = os.path.join(config_dir, "opencode.json")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            config = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return set()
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


def _merge_dynamic_free_registry(target, resolved, selected):
    """Retain custom config while replacing stale dynamic-free selections."""
    result = copy.deepcopy(target)
    for name in DYNAMIC_FREE_PRESETS:
        result.get("presets", {}).pop(name, None)
        result.get("_tiers", {}).pop(name, None)
        result.get("council", {}).get("presets", {}).pop(name, None)
    result.setdefault("presets", {})[selected] = copy.deepcopy(
        resolved["presets"][selected]
    )
    result.setdefault("_tiers", {})[selected] = copy.deepcopy(
        resolved["_tiers"][selected]
    )
    council = result.setdefault("council", {})
    council["default_preset"] = resolved.get("council", {}).get("default_preset")
    selected_council = resolved.get("council", {}).get("presets", {}).get(selected)
    if selected_council is not None:
        council.setdefault("presets", {})[selected] = copy.deepcopy(selected_council)
    return result


def resolve_council_presets(
    council_presets, category_models_by_preset, fallback_category_models
):
    """Resolve each council preset with the categories classified for it.

    A council preset may belong to a different local profile than the active
    tier. Falling back to one active-tier category map silently gives that
    council the wrong models, so resolve per preset first and use the active
    map only when a preset has no own classification.
    """
    fallback_category_models = fallback_category_models or {}

    def resolve_value(value, category_models):
        if isinstance(value, str):
            category = tier_registry.collect_placeholder_categories(value)
            return category_models.get(category, value) if category else value
        if isinstance(value, dict):
            return {
                key: (
                    item
                    if key == "marketplace"
                    else resolve_value(item, category_models)
                )
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [resolve_value(item, category_models) for item in value]
        return value

    return {
        name: resolve_value(
            preset, category_models_by_preset.get(name, fallback_category_models)
        )
        for name, preset in (council_presets or {}).items()
    }


def _dynamic_gateway_aliases(environ, audit):
    """Bind selected upstream identities to aliases advertised by LiteLLM."""
    from pathlib import Path
    from model_catalogues import get_catalogue

    port = environ.get("LITELLM_PORT", "4000")
    endpoint = f"http://127.0.0.1:{port}/v1"
    key_path = Path("~/.local/share/litellm/clients/opencode.key").expanduser()
    if (
        key_path.is_symlink()
        or not key_path.is_file()
        or stat.S_IMODE(key_path.stat().st_mode) != 0o600
        or key_path.stat().st_uid != os.getuid()
    ):
        raise ValueError("OpenCode LiteLLM key file is unavailable or unsafe")
    key = key_path.read_text(encoding="utf-8").strip()
    if not key:
        raise ValueError("OpenCode LiteLLM client key is empty")
    payload = get_catalogue(f"{endpoint}/models", key)
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        raise ValueError("LiteLLM /models response is malformed")
    aliases = [row.get("id") for row in data if isinstance(row, dict)]
    if len(aliases) != len(data) or any(
        not isinstance(alias, str) for alias in aliases
    ):
        raise ValueError("LiteLLM /models aliases are malformed")
    if len(aliases) != len(set(aliases)):
        raise ValueError("LiteLLM /models aliases are ambiguous")

    config_path = Path(
        os.path.join(
            environ.get("LITELLM_ROOT", "~/.local/share/litellm"), "config.yaml"
        )
    ).expanduser()
    manifest_path = config_path.with_name("free-route-manifest.json")
    if config_path.is_symlink() or manifest_path.is_symlink():
        raise ValueError("refusing symlinked LiteLLM evidence file")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    # The route projection comes from the trusted producer config, never from
    # the manifest. LiteLLM writes a credential-free companion route projection.
    projection_path = config_path.with_name("free-route-config.json")
    projection = json.loads(projection_path.read_text(encoding="utf-8"))
    routes = projection.get("routes") if isinstance(projection, dict) else None
    if not isinstance(routes, list):
        raise ValueError("trusted LiteLLM route projection is unavailable")
    if not all(isinstance(route, dict) for route in routes):
        raise ValueError("trusted LiteLLM route projection is malformed")
    if projection.get("config_binding_sha256") != manifest.get("config_binding_sha256"):
        raise ValueError("trusted route projection does not match manifest binding")
    from free_route_manifest import config_binding_digest

    config_projection = [
        {
            "model_name": row.get("model_name"),
            "litellm_params": row.get("litellm_params"),
        }
        for row in routes
    ]
    if config_binding_digest(config_projection) != manifest.get(
        "config_binding_sha256"
    ):
        raise ValueError("trusted route projection digest is invalid")
    for preset, chosen in audit["presets"].items():
        for role, serving_ref in chosen["selected"].items():
            if not isinstance(serving_ref, str) or serving_ref not in aliases:
                raise ValueError(f"no advertised LiteLLM alias for selected {role}")
    return {"manifest": manifest, "projection": projection, "aliases": aliases}


def load_effective_opencode_config(config_dir):
    """Merge managed JSON configs: global, project root, then config directory."""
    config_dir = os.path.realpath(os.path.expanduser(config_dir))
    global_dir = os.path.realpath(
        os.path.join(os.path.expanduser("~"), ".config", "opencode")
    )
    config_paths = [os.path.join(global_dir, OPENCODE_CONFIG_FILENAME)]
    if config_dir != global_dir:
        config_paths.append(
            os.path.join(os.path.dirname(config_dir), OPENCODE_CONFIG_FILENAME)
        )
        config_paths.append(os.path.join(config_dir, OPENCODE_CONFIG_FILENAME))

    def merge(target, overrides):
        """Recursively apply overrides to target, replacing non-dict values."""
        for key, value in overrides.items():
            if key in {"provider", "plugin", "agent", "permission"}:
                canonical = {
                    "provider": "providers",
                    "plugin": "plugins",
                    "agent": "agents",
                    "permission": "permissions",
                }[key]
                if canonical in overrides:
                    continue
                key = canonical
            if (
                key == "mcp"
                and isinstance(value, dict)
                and isinstance(value.get("servers"), dict)
            ):
                # Normalize a mixed legacy/native map into flat entries for the
                # standalone tier consumer. Keeping the "servers" wrapper
                # would leave a bogus server named "servers" beside the real
                # servers and defeat later canonical v2 normalization.
                value = {
                    **{
                        name: entry
                        for name, entry in value.items()
                        if name != "servers"
                    },
                    **value["servers"],
                }
            if isinstance(value, dict) and isinstance(target.get(key), dict):
                merge(target[key], value)
            else:
                target[key] = value

    consumer_config = {}
    loaded = False
    for path in config_paths:
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError(f"OpenCode config must be an object: {path}")
        merge(consumer_config, data)
        loaded = True
    if not loaded:
        raise FileNotFoundError(f"No OpenCode consumer config found for {config_dir}")
    return consumer_config


def filter_omlx_models_for_gate(models):
    """Exclude oMLX entries when its opt-in gate is disabled."""
    if all(
        engine_gate_active(model.get("provider", ""))
        for model in models
        if isinstance(model, dict)
    ):
        return models
    return [
        model
        for model in models
        if not isinstance(model, dict)
        or not (
            (engine := resolve_engine(model.get("provider", "")))
            and engine.get("gate_required")
        )
    ]


def orchestrate_tier_switch(
    tier: str,
    no_local_fallbacks: bool,
    role_models: list,
    local_fallback_preset: Optional[str] = None,
    category_models: Optional[list] = None,
    min_reasoning_embedding: int = 0,
    dry_run: bool = False,
    evidence_mode: str = "off",
    paired_writer: bool = False,
):
    """Materialize a tier with model overrides, local fallbacks and proxy routing.

    Write the Slim config under OPENCODE_DIR or the global config directory;
    dry runs log planned writes without changing files.
    """
    dynamic_free = tier in DYNAMIC_FREE_PRESETS
    try:
        if not dynamic_free:
            reject_disabled_preset(tier)
        if local_fallback_preset:
            reject_disabled_preset(local_fallback_preset)
        if dynamic_free and (role_models or category_models):
            raise ValueError("Model overrides are refused for dynamic free presets")
    except ValueError as error:
        logger.critical("%s", error)
        sys.exit(1)
    use_litellm_proxy = get_litellm_proxy_mode()
    if use_litellm_proxy and os.environ.get("DOTFILES_RUN_LITELLM_SETUP", "0") != "1":
        logger.critical(
            "DOTFILES_USE_LITELLM_PROXY=1 requires DOTFILES_RUN_LITELLM_SETUP=1"
        )
        sys.exit(1)

    opencode_dir = os.environ.get("OPENCODE_DIR")
    if opencode_dir:
        config_dir = os.path.abspath(os.path.expanduser(opencode_dir))
    else:
        config_dir = os.path.join(os.path.expanduser("~"), ".config", "opencode")

    config_path = os.path.join(config_dir, "oh-my-opencode-slim.json")
    source_path = os.path.abspath(
        os.path.join(
            os.path.dirname(SCRIPT_DIR),
            "configs",
            "opencode",
            "oh-my-opencode-slim.json",
        )
    )

    dynamic_source_registry = None
    dynamic_audit = None
    gateway_aliases = None
    if dynamic_free:
        if role_models:
            logger.critical(
                "Role model overrides are refused for dynamically resolved free tiers"
            )
            sys.exit(1)
        try:
            with open(source_path, encoding="utf-8") as source_file:
                source_registry = json.load(source_file)
            dynamic_source_registry, dynamic_audit = prepare_dynamic_free_registry(
                source_registry,
                [tier],
                os.environ,
            )
        except Exception as error:
            logger.critical(
                "Unable to resolve dynamic free tier before writes: %s", error
            )
            sys.exit(1)

    had_previous_slim = os.path.exists(config_path)
    if not had_previous_slim:
        # Project mode: create a sanitized copy before any discovery or selection.
        if os.path.exists(source_path):
            try:
                with open(source_path, encoding="utf-8") as source_file:
                    pristine_source = json.load(source_file)
                source_registry = (
                    dynamic_source_registry
                    if dynamic_source_registry is not None
                    else without_disabled_presets(pristine_source)
                )
            except (OSError, ValueError, UnicodeDecodeError) as error:
                logger.critical(
                    "Failed to load or sanitize Slim source %s: %s", source_path, error
                )
                sys.exit(1)
            # Stage the sanitized seed in memory; write only after tier
            # validation/discovery succeeds so a refused switch never creates
            # a placeholder configuration on a fresh host.
        else:
            logger.critical(f"Config path does not exist: {config_path}")
            sys.exit(1)

    tiers_source = source_path if os.path.exists(source_path) else config_path
    if not os.path.exists(tiers_source):
        logger.critical(f"Source tiers file does not exist: {tiers_source}")
        sys.exit(1)

    try:
        loaded_registry = tier_registry.load_registry(tiers_source)
        if dynamic_source_registry is not None:
            loaded_registry = copy.deepcopy(dynamic_source_registry)
        standard_registry = (
            dynamic_source_registry
            if dynamic_source_registry is not None
            else without_disabled_presets(loaded_registry)
        )
        registry = apply_policy_preset_balance(standard_registry, os.environ)
    except Exception as e:
        logger.critical(f"Failed to load tiers source {tiers_source}: {e}")
        sys.exit(1)

    tiers_dict = registry.get("_tiers", {})
    if tier not in tiers_dict:
        logger.critical(f"Tier '{tier}' not found in _tiers key of {tiers_source}")
        sys.exit(1)
    region_error = mistral_preset_region_error(tier, os.environ)
    if region_error:
        logger.critical("%s", region_error)
        sys.exit(1)

    tier_config = tiers_dict[tier]
    profile = tier_registry.get_profile_name(registry, tier)
    logger.info("Resolved tier profile for '%s': %s", tier, profile or "none")
    resolution_preset = local_fallback_preset or (
        tier if tier_registry.uses_local_placeholders(registry, tier) else "local"
    )
    local_preset = tier_registry.uses_local_placeholders(registry, resolution_preset)

    local_role_models = {}
    models_list = []
    classification_report = {}
    if (not no_local_fallbacks or local_preset) and not dynamic_free:
        models_list = list_local_ollama_models()
        models_list = filter_omlx_models_for_gate(models_list)
        if models_list:
            local_role_models = tier_registry.classify_models_for_preset(
                models_list,
                registry,
                resolution_preset,
                min_reasoning_embedding,
                profile=profile,
                evidence_mode=evidence_mode,
                classification_report=classification_report,
            )

    tier_registry.apply_placeholder_overrides(local_role_models, category_models)
    fallback_role_models = local_role_models
    # Every servable route of this run's pool: explicit local overrides are
    # hints, so an unservable one degrades to the ranked category winner
    # instead of becoming a broken primary.
    servable_routes = servable_local_routes(models_list) if models_list else None
    requested_role_models = tier_registry.filter_role_overrides(role_models, tier)
    qualified_categories = classification_report.get("qualified_categories") or {}
    protected_categories = {
        item.split("=", 1)[0]
        for item in (category_models or [])
        if isinstance(item, str) and "=" in item
    }
    reuse_local_overrides = os.environ.get(
        "DOTFILES_REUSE_LOCAL_OVERRIDES", "1"
    ).strip().lower() not in {"0", "false", "no", "off"}
    resolved_role_models = tier_registry.materialize_role_models(
        registry,
        tier,
        fallback_role_models,
        requested_role_models,
        servable_routes=servable_routes,
        qualified_categories=qualified_categories,
        protected_categories=protected_categories,
        reuse_local_overrides=reuse_local_overrides,
    )
    if dynamic_free:
        if dynamic_audit is None:
            raise RuntimeError("Dynamic free tier audit is unavailable")
        resolved_role_models = dict(dynamic_audit["presets"][tier]["selected"])
        fallback_role_models = {}
        if use_litellm_proxy and not dry_run:
            gateway_aliases = _dynamic_gateway_aliases(os.environ, dynamic_audit)
    if not fallback_role_models:
        logger.warning("No local Ollama models discovered; skipping local fallbacks")
    if (
        tier_registry.uses_local_placeholders(registry, tier)
        and not dynamic_free
        and not fallback_role_models
    ):
        raise RuntimeError(
            "Local tier requires discovered local models; refusing to overwrite "
            "working configuration with unresolved _local: placeholders"
        )
    candidate_pools = classification_report.get("candidate_pools") or {}
    active_role_chains = None
    if local_preset and not dynamic_free and fallback_role_models:
        active_role_chains = tier_registry.build_role_model_chains(
            registry,
            tier,
            candidate_pools,
            fallback_role_models,
            requested_role_models,
            servable_routes=servable_routes,
            qualified_categories=qualified_categories,
            protected_categories=protected_categories,
            reuse_local_overrides=reuse_local_overrides,
        )
    speech_services = classification_report.get("speech_services") or {}
    service_assignments = tier_registry.service_assignment_summary(
        models_list, candidate_pools, speech_services
    )
    if fallback_role_models:
        discovery_report = {
            "tier": tier,
            "profile": profile or "none",
            "classified": local_role_models,
            "roles": resolved_role_models,
            "role_overrides": requested_role_models,
            "fallback_chains": active_role_chains or {},
            "candidate_pools": candidate_pools,
            "services": service_assignments,
        }
        logger.info(
            "Local discovery report:\n"
            + json.dumps(discovery_report, indent=2, sort_keys=True)
        )
    # Report the actual resolved roles. Whether an override was skipped is a
    # separate audit fact; it must never hide the active role assignment.
    role_assignments = [
        f"  {role} → {model}"
        for role, model in sorted(resolved_role_models.items())
        if model
    ]
    if role_assignments and not local_preset:
        logger.info("Cloud role assignments:\n" + "\n".join(role_assignments))
    applied_scoped = {
        item.split("=", 1)[0]
        for item in requested_role_models
        if "@" in item.split("=", 1)[0]
    }
    skipped_scoped = [
        item.split("=", 1)[0]
        for item in role_models or []
        if "=" in item
        and "@" in item.split("=", 1)[0]
        and item.split("=", 1)[0] not in applied_scoped
    ]
    if skipped_scoped:
        logger.info(
            "Skipped scoped role-model overrides for requested tier %s: %s",
            tier,
            ", ".join(skipped_scoped),
        )
    if fallback_role_models:
        if not dynamic_free and tier_registry.uses_local_placeholders(registry, tier):
            tier_council = tier_config.get("council", {})
            council_presets = tier_council.get("presets", {})
            if tier in council_presets:
                cp = council_presets[tier] or {}
                councillor_models = []
                for role_key in ["alpha", "beta", "gamma"]:
                    placeholder = cp.get(role_key, {}).get("model", "")
                    category_key = placeholder.replace("_local:", "")
                    resolved = local_role_models.get(category_key, placeholder)
                    councillor_models.append(resolved)
                unique_councillors = set(councillor_models)
                if len(unique_councillors) < 3:
                    logger.warning(
                        f"Council has {len(unique_councillors)} distinct model(s) of 3 councillors — "
                        f"consider adding more diverse local models"
                    )

            needed_categories = sorted(
                tier_registry.get_preset_placeholder_categories(registry, tier)
            )
            sparse_categories = [
                category
                for category in needed_categories
                if len(
                    [
                        model
                        for role, model in local_role_models.items()
                        if role == category or role.startswith(f"{category}_")
                    ]
                )
                <= 1
            ]
            if sparse_categories:
                logger.warning(
                    f"Sparse local model categories for tier '{tier}': {', '.join(sparse_categories)}"
                )

            unique_models = set(fallback_role_models.values())
            logger.info(
                f"Local tier '{tier}': {len(unique_models)} distinct model(s) across "
                f"{len(fallback_role_models)} role categories"
            )
            # Show full role→model assignments for local tiers
            local_role_lines = []
            for role, model in sorted(resolved_role_models.items()):
                if model:
                    local_role_lines.append(f"  {role} → {model}")
            if local_role_lines:
                logger.info(
                    "Local tier role assignments:\n" + "\n".join(local_role_lines)
                )

    try:
        read_config_path = config_path if os.path.exists(config_path) else source_path
        with open(read_config_path, "r", encoding="utf-8") as f:
            loaded_target = json.load(f)
        previous_slim = copy.deepcopy(loaded_target) if had_previous_slim else None
        if dynamic_source_registry is not None:
            target_config = _merge_dynamic_free_registry(
                loaded_target, dynamic_source_registry, tier
            )
        else:
            target_config = without_disabled_presets(loaded_target)
    except Exception as e:
        logger.critical(f"Failed to load target config {config_path}: {e}")
        sys.exit(1)

    target_config["preset"] = tier

    # Update preset role assignments from source presets
    source_presets_data = registry.get("presets", {})
    # Refresh dormant policy-balanced presets from the source so previews
    # enabled in an earlier generation do not linger after opt-in is removed.
    advertised_refs = _consumer_advertised_model_refs(config_dir)
    standard_presets = standard_registry.get("presets", {})
    dormant_standard_presets = set()
    for preset_name in POLICY_BALANCED_PRESETS:
        if preset_name in source_presets_data:
            candidate = source_presets_data[preset_name]
            policy_refs = _collect_policy_refs(candidate)
            if policy_refs and (
                any(
                    not model_ref_policy_allowed(ref, os.environ) for ref in policy_refs
                )
                or not policy_refs.issubset(advertised_refs)
            ):
                standard_candidate = standard_presets.get(preset_name)
                if isinstance(standard_candidate, dict):
                    candidate = standard_candidate
                    if preset_name != tier:
                        dormant_standard_presets.add(preset_name)
            target_config.setdefault("presets", {})[preset_name] = json.loads(
                json.dumps(candidate)
            )
    if tier in source_presets_data:
        source_preset = json.loads(json.dumps(source_presets_data[tier]))
        assigned_roles = (
            active_role_chains
            if active_role_chains is not None
            else resolved_role_models
        )
        for role, model in assigned_roles.items():
            if role in source_preset and isinstance(source_preset[role], dict):
                if model is None:
                    del source_preset[role]
                else:
                    source_preset[role]["model"] = model
        if "presets" not in target_config:
            target_config["presets"] = {}
        target_config["presets"][tier] = json.loads(json.dumps(source_preset))
        logger.info(f"Updated preset role assignments for '{tier}' from source")
    else:
        logger.warning(
            f"No preset '{tier}' found in source presets; role assignments not updated"
        )

    # Materialize every placeholder-bearing preset in the target config, not
    # just the active one. OMO-Slim's preset picker and editor read this file
    # directly, so an unresolved `_local:` entry there is a visible, unrunnable
    # model until the next tier switch. Each preset keeps its own resolution
    # profile (quiet/balanced/loud/none); models are discovered once per run.
    preset_category_models = (
        {tier: fallback_role_models} if fallback_role_models else {}
    )
    if models_list:
        materialized_local_categories = {}
        materialized_local_pools = {}
        materialized_local_qualified = {}
        for preset_name in list(target_config.get("presets", {})):
            if preset_name == tier:
                continue
            if preset_name not in source_presets_data:
                logger.warning(
                    "No source preset '%s' found; local placeholders not materialized",
                    preset_name,
                )
                continue
            if not tier_registry.uses_local_placeholders(registry, preset_name):
                continue
            preset_profile = tier_registry.get_profile_name(registry, preset_name)
            category_key = preset_profile or ""
            if category_key not in materialized_local_categories:
                preset_report = {}
                preset_categories = tier_registry.classify_models_for_preset(
                    models_list,
                    registry,
                    preset_name,
                    min_reasoning_embedding,
                    profile=preset_profile,
                    evidence_mode=evidence_mode,
                    classification_report=preset_report,
                )
                tier_registry.apply_placeholder_overrides(
                    preset_categories, category_models
                )
                materialized_local_categories[category_key] = preset_categories
                materialized_local_pools[category_key] = (
                    preset_report.get("candidate_pools") or {}
                )
                materialized_local_qualified[category_key] = (
                    preset_report.get("qualified_categories") or {}
                )
            preset_categories = materialized_local_categories[category_key]
            preset_category_models[preset_name] = preset_categories
            # Inactive local presets carry the same ordered fallback chains as
            # the active one: OMO-Slim's picker reads this file directly, so a
            # preset that becomes active must not lose its runtime fallbacks.
            preset_role_models = tier_registry.build_role_model_chains(
                registry,
                preset_name,
                materialized_local_pools.get(category_key) or {},
                preset_categories,
                tier_registry.filter_role_overrides(role_models, preset_name),
                servable_routes=servable_routes,
                qualified_categories=materialized_local_qualified.get(category_key),
                protected_categories=protected_categories,
                reuse_local_overrides=reuse_local_overrides,
            )
            preset_source = json.loads(json.dumps(source_presets_data[preset_name]))
            for role, model in preset_role_models.items():
                if role in preset_source and isinstance(preset_source[role], dict):
                    if model is None:
                        del preset_source[role]
                    else:
                        preset_source[role]["model"] = model
            target_config["presets"][preset_name] = preset_source
            logger.info(
                "Materialized local preset '%s' (%s profile) for runtime switching",
                preset_name,
                preset_profile or "none",
            )
    elif any(
        name in source_presets_data
        and tier_registry.uses_local_placeholders(registry, name)
        for name in target_config.get("presets", {})
    ):
        logger.warning(
            "Local models were not discovered for this run; inactive local "
            "presets keep _local: placeholders until discovery succeeds"
        )

    source_council = tier_config.get("council", {})
    if "council" not in target_config:
        target_config["council"] = {}
    target_config["council"]["default_preset"] = source_council.get("default_preset")
    source_presets = json.loads(json.dumps(source_council.get("presets", {}) or {}))

    # Keep a council definition for every preset the registry exposes, not just
    # the active one. OMO-Slim resolves councils by name at runtime, so a local
    # preset selected after this switch must not fall back to the previous
    # tier's councillors (or fail because its name is absent).
    for other_tier_config in tiers_dict.values():
        other_presets = other_tier_config.get("council", {}).get("presets", {})
        for preset_name, preset_value in (other_presets or {}).items():
            source_presets.setdefault(preset_name, json.loads(json.dumps(preset_value)))

    standard_tiers = standard_registry.get("_tiers", {})
    for preset_name in dormant_standard_presets:
        standard_council = (
            standard_tiers.get(preset_name, {})
            .get("council", {})
            .get("presets", {})
            .get(preset_name)
        )
        if isinstance(standard_council, dict):
            source_presets[preset_name] = json.loads(json.dumps(standard_council))

    target_config["council"]["presets"] = source_presets

    if dynamic_free:
        if dynamic_source_registry is None:
            raise RuntimeError("Dynamic free source registry is unavailable")
        dynamic_source = dynamic_source_registry["_tiers"][tier]
        target_config.setdefault("_tiers", {})[tier] = copy.deepcopy(dynamic_source)

    if "_tiers" in target_config:
        del target_config["_tiers"]

    if fallback_role_models:
        logger.info("Resolving _local: model placeholders...")
        target_config["council"]["presets"] = resolve_council_presets(
            target_config["council"]["presets"],
            preset_category_models,
            fallback_role_models,
        )
    else:
        logger.warning(
            "No local Ollama models found — _local: placeholders will not be resolved"
        )

    policy_section = {
        "presets": target_config.get("presets", {}),
        "council": target_config.get("council", {}).get("presets", {}),
    }
    if isinstance(target_config.get("fallback"), dict):
        policy_section["fallback"] = target_config["fallback"]
    policy_refs = _collect_policy_refs(policy_section)
    if not dry_run:
        _reject_policy_denied_refs(policy_refs)

    if use_litellm_proxy and paired_writer and not dynamic_free:
        logger.info(
            "Paired writer: deferring LiteLLM admission and validation to configure-opencode.py"
        )
    elif use_litellm_proxy:
        if dry_run:
            logger.info("Would apply LiteLLM transport mapping to materialized tier")
        else:
            try:
                consumer_config = load_effective_opencode_config(config_dir)
                helper_path = os.path.join(SCRIPT_DIR, "configure-opencode.py")
                spec = importlib.util.spec_from_file_location(
                    "configure_opencode_transport", helper_path
                )
                if spec is None or spec.loader is None:
                    raise RuntimeError("Unable to load OpenCode transport helper")
                helper = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(helper)
                if gateway_aliases:
                    if dynamic_audit is None:
                        raise RuntimeError(
                            "Dynamic free tier gateway audit is unavailable"
                        )
                    selected = dynamic_audit["presets"][tier]["selected"]
                    for role, serving_ref in selected.items():
                        if (
                            not isinstance(serving_ref, str)
                            or serving_ref not in gateway_aliases["aliases"]
                        ):
                            raise ValueError(
                                f"no advertised LiteLLM alias for selected {role}"
                            )
                    target_config = helper.route_dynamic_free_registry(
                        target_config,
                        {"presets": {tier: {"selected": selected}}},
                        tier,
                        consumer_config,
                    )
                else:
                    providers_before = json.dumps(
                        {
                            "providers": consumer_config.get("providers", {}),
                            "disabled_providers": consumer_config.get(
                                "disabled_providers", []
                            ),
                        },
                        sort_keys=True,
                    )
                    target_config = helper.apply_litellm_slim_gate(
                        target_config,
                        consumer_config,
                        previous_slim,
                        selected_preset=tier,
                    )
                    if (
                        json.dumps(
                            {
                                "providers": consumer_config.get("providers", {}),
                                "disabled_providers": consumer_config.get(
                                    "disabled_providers", []
                                ),
                            },
                            sort_keys=True,
                        )
                        != providers_before
                    ):
                        raise RuntimeError(
                            "Tier switch would materialise local provider blocks "
                            "that are not persisted; run configure-opencode.py "
                            "to rebuild the consumer config first"
                        )
            except Exception as exc:
                raise RuntimeError(
                    f"Failed to apply LiteLLM mapping to standalone tier output: {exc}"
                ) from exc

    normalize_marketplace_activation(target_config)

    if not dry_run and not use_litellm_proxy and policy_refs:
        consumer_path = os.path.join(config_dir, "opencode.json")
        try:
            with open(consumer_path, "r", encoding="utf-8") as consumer_file:
                consumer_config = json.load(consumer_file)
        except (OSError, json.JSONDecodeError) as error:
            raise RuntimeError(
                "Policy-gated models require a readable opencode.json provider "
                "inventory; rerun configure-opencode.py with the matching "
                f"--allow-nonstandard-data-policy-models flag: {error}"
            ) from error
        providers = consumer_config.get("providers", {})
        for ref in sorted(policy_refs):
            provider, model_id = ref.split("/", 1)
            models = (
                providers.get(provider, {}).get("models", {})
                if isinstance(providers.get(provider), dict)
                else {}
            )
            if not isinstance(models, dict) or model_id not in models:
                raise RuntimeError(
                    f"Tier switch would reference policy-gated model {ref}, but "
                    "opencode.json does not advertise it; rerun "
                    "configure-opencode.py with the matching "
                    "--allow-nonstandard-data-policy-models flag"
                )

    try:
        if dry_run:
            logger.info(f"Would write tier configuration to {config_path}")
        else:
            os.makedirs(os.path.dirname(config_path), exist_ok=True)
            with open(config_path, "w", encoding="utf-8") as f:
                json.dump(target_config, f, indent=2)
                f.write("\n")
    except Exception as e:
        logger.critical(f"Failed to write configuration to {config_path}: {e}")
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser(
        description="Switches the active OpenCode tier and updates configuration."
    )
    add_common_args(parser)
    parser.add_argument(
        "--no-local-fallbacks",
        action="store_true",
        help="Omit local Ollama models from fallback chains",
    )
    available_tiers = [
        name
        for name in get_available_tiers()
        if name not in DISABLED_PRESETS or name in DYNAMIC_FREE_PRESETS
    ]
    add_model_override_args(parser, preset_choices=available_tiers)
    add_data_policy_args(parser)
    parser.add_argument(
        "--min-reasoning-embedding",
        type=int,
        default=None,
        help="Minimum embedding_length for reasoning/solo roles (0 = disabled). "
        "Env: DOTFILES_MIN_REASONING_EMBEDDING (default 0).",
    )
    parser.add_argument(
        "--preset",
        dest="preset",
        required=True,
        type=preset_choice_type(available_tiers),
        help="Preferred interface: active OpenCode tier to set",
    )
    parser.add_argument(
        "--model-evidence",
        choices=("off", "shadow"),
        default=None,
        help="Offline benchmark research mode (off or non-mutating shadow). "
        "No evidence-based apply path is shipped.",
    )
    parser.add_argument(
        "--paired-writer",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    args = parser.parse_args()
    enable_data_policy_cli(args)
    load_env()
    enable_data_policy_cli(args)
    evidence_mode = args.model_evidence or "off"
    if os.environ.get("DOTFILES_USE_MODEL_EVIDENCE_RANKING") == "1":
        logger.info(
            "Legacy DOTFILES_USE_MODEL_EVIDENCE_RANKING ignored; "
            "evidence is shadow-only until host task acceptance"
        )
    logger.info("Effective local model evidence mode: %s", evidence_mode)
    if args.min_reasoning_embedding is None:
        try:
            args.min_reasoning_embedding = int(
                os.environ.get("DOTFILES_MIN_REASONING_EMBEDDING", "0") or "0"
            )
        except ValueError as error:
            parser.error(f"Invalid DOTFILES_MIN_REASONING_EMBEDDING value: {error}")
    args.local_fallback_preset = args.local_fallback_preset or os.environ.get(
        "DOTFILES_LOCAL_FALLBACK_PRESET"
    )
    if args.preset in DYNAMIC_FREE_PRESETS and (
        args.role_models or args.category_models or args.local_fallback_preset
    ):
        parser.error("Dynamic free presets refuse model and local fallback overrides")
    if args.role_models is None:
        args.role_models = _csv_env("DOTFILES_ROLE_MODELS")
        if not args.role_models and os.environ.get("DOTFILES_LOCAL_FALLBACK_ROLES"):
            logger.warning(
                "Deprecated DOTFILES_LOCAL_FALLBACK_ROLES; use DOTFILES_ROLE_MODELS instead"
            )
            args.role_models = _csv_env("DOTFILES_LOCAL_FALLBACK_ROLES")
    if args.category_models is None:
        args.category_models = _csv_env("DOTFILES_CATEGORY_MODELS")
        if not args.category_models and os.environ.get(
            "DOTFILES_LOCAL_FALLBACK_PLACEHOLDERS"
        ):
            logger.warning(
                "Deprecated DOTFILES_LOCAL_FALLBACK_PLACEHOLDERS; use DOTFILES_CATEGORY_MODELS instead"
            )
            args.category_models = _csv_env("DOTFILES_LOCAL_FALLBACK_PLACEHOLDERS")

    orchestrate_tier_switch(
        args.preset,
        args.no_local_fallbacks,
        args.role_models,
        local_fallback_preset=args.local_fallback_preset,
        category_models=args.category_models,
        min_reasoning_embedding=args.min_reasoning_embedding,
        dry_run=args.dry_run,
        evidence_mode=evidence_mode,
        paired_writer=args.paired_writer,
    )


if __name__ == "__main__":
    main()
