#!/usr/bin/env python3
"""Generate Pi agent configuration from the shared OpenCode tier registry."""

import argparse, copy, json, os, shlex, shutil, subprocess, sys
from pathlib import Path
import stat

CLOUD_TAG = ":cloud"


def _is_gateway_chat_alias(identity):
    """Exclude non-chat and cloud-stub aliases from local Pi defaults."""
    if not isinstance(identity, str) or not identity.startswith(("omlx/", "ollama/")):
        return False
    if CLOUD_TAG in identity or identity.endswith("-cloud"):
        return False
    if "no-model-available" in identity:
        return False
    return not is_specialized_model_name(identity.partition("/")[-1])


def preferred_gateway_default(resolved_default, litellm_models):
    """Return the top-level gateway default identity for Pi in gateway mode.

    A role-resolved, gateway-served local chat identity wins ahead of
    alphabetical entry order. A resolved cloud stub or specialized helper is
    not a usable chat default. When the resolved default is remote or unserved,
    the existing family-order scan selects a qualifying local chat alias.
    """
    litellm_models = litellm_models or []
    canonical_default = (resolved_default or "").removeprefix("litellm/")
    served = {entry.get("id") for entry in litellm_models}
    if canonical_default in served and _is_gateway_chat_alias(canonical_default):
        return canonical_default
    for family in ("omlx/", "ollama/"):
        for entry in litellm_models:
            entry_id = entry.get("id")
            if isinstance(entry_id, str) and entry_id.startswith(family):
                if _is_gateway_chat_alias(entry_id):
                    return entry_id
    return None


SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, SCRIPT_DIR)
sys.path.insert(0, os.path.join(SCRIPT_DIR, "lib"))
import logger  # noqa: E402 -- local imports follow the scripts/lib sys.path bootstrap.
from env import load_env  # noqa: E402 -- local import follows bootstrap.
from cli_helpers import (  # noqa: E402 -- local import follows bootstrap.
    add_common_args,
    add_data_policy_args,
    add_model_override_args,
    add_min_reasoning_embedding_arg,
    enable_data_policy_cli,
    preset_choice_type,
)
from constants import (  # noqa: E402 -- local import follows bootstrap.
    BASE_URLS,
    get_litellm_proxy_mode,
    get_meridian_base_url,
    get_ollama_local_base_url,
)
from discover_models import (  # noqa: E402 -- local import follows bootstrap.
    list_local_ollama_models,
)
from file_utils import (  # noqa: E402 -- local import follows bootstrap.
    backup_file,
    write_text_file,
)
from opencode_config import (  # noqa: E402 -- local import follows bootstrap.
    get_available_tiers,
)
from provider_endpoints import (  # noqa: E402 -- local import follows bootstrap.
    apply_policy_preset_balance,
    filter_allowed_model_refs,
    mistral_preset_region_error,
    model_ref_is_nonstandard,
    model_ref_policy_allowed,
    PROVIDER_ENDPOINTS,
    provider_models,
    provider_base_url,
    selected_optional_providers,
    OPTIONAL_INFERENCE_PROVIDERS,
)
from tier_resolve import (  # noqa: E402 -- local import follows bootstrap.
    get_model_details,
    servable_local_routes,
)
from local_engines import (  # noqa: E402 -- local import follows bootstrap.
    LOCAL_ENGINES,
    engine_gate_active,
    local_endpoint_for,
    resolve_engine,
)
from litellm_aliases import resolve_alias  # noqa: E402
from litellm_route_preflight import (  # noqa: E402 -- scripts/lib bootstrap.
    authorize_gateway_client,
)
from ai_models import is_specialized_model_name  # noqa: E402
from context_window import (  # noqa: E402 -- local import follows bootstrap.
    DEFAULT_CLIENT_CONTEXT_CEILING,
    configured_client_ceiling,
    ollama_server_cap,
    resolve_local_context,
    resolve_output_tokens,
)
import tier_registry  # noqa: E402 -- local import follows bootstrap.
import pi_profiles  # noqa: E402
from free_preset_registry import PRESETS as DYNAMIC_FREE_PRESETS  # noqa: E402
from free_preset_runtime import prepare_dynamic_free_registry  # noqa: E402
from unavailable_presets import DISABLED_PRESETS  # noqa: E402
from model_catalogues import (  # noqa: E402 -- local import follows bootstrap.
    get_catalogue,
)

# pi-skills is not an npm package; skills are provisioned through settings["skills"].
# Keep this mechanism for future packages shipped with pi-core.
_BUILTIN_PACKAGES = frozenset()

ROOT = Path(SCRIPT_DIR).parent
SLIM = ROOT / "configs/opencode/oh-my-opencode-slim.json"
# Map OMO-Slim preset roles to the matching pi-subagents built-in. The six
# built-ins have their own task contracts; a visual OMO observer is *not*
# Pi's read-only code reviewer. Map only semantically matching roles. The
# reviewer inherits subagents.defaultModel rather than a vision specialization.
# Roles with no equivalent (designer, observer, council) likewise stay unmapped.
ROLE_TO_BUILTIN = {
    "orchestrator": "delegate",
    "oracle": "oracle",
    "librarian": "researcher",
    "explorer": "scout",
    "fixer": "worker",
}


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


# Cache of model_id -> Ollama model details discovered via `ollama show`.
# A model's native window can be smaller than the global OLLAMA_CONTEXT_LENGTH cap
# (e.g. a 128K model under a 192K cap), so we cap the advertised window at the
# model's own limit to avoid asking it for tokens it can never hold.
_model_details_cache = {}


DEFAULT_CLIENT_CONTEXT_CAP = DEFAULT_CLIENT_CONTEXT_CEILING


def resolve_effective_context_window(native, backend, client_policy=None):
    """Resolve the advertised client window for any local backend.

    The advertised window is the tightest of the model's native context, any
    explicit per-client policy, the owner's per-host ceiling and a configured
    Ollama daemon cap. A smaller server or client setting never gets raised by
    another larger one. Unknown native context falls back to 32768.
    """
    policies = [
        value
        for value in (
            client_policy,
            configured_client_ceiling(default=None),
        )
        if value is not None
    ]
    client_ceiling = min(policies) if policies else None
    server_cap = ollama_server_cap() if backend == "ollama" else None
    return resolve_local_context(
        native,
        client_ceiling=client_ceiling,
        server_cap=server_cap,
    )


def _native_context(model_id, provider="ollama"):
    """Best-effort native context window for a model via `ollama show`.

    Returns the model's own context length, or None when unknown/unavailable.
    Cached per model so the `ollama show` subprocess runs at most once each.
    """
    return _model_details(model_id, provider).get("context_length")


def _model_details(model_id, provider="ollama"):
    """Return cached local-model details for a provider/model pair."""
    cache_key = (provider, model_id)
    if cache_key not in _model_details_cache:
        engine = resolve_engine(provider)
        if engine and engine.get("details_provider_arg"):
            _model_details_cache[cache_key] = get_model_details(model_id, provider)
        else:
            _model_details_cache[cache_key] = get_model_details(model_id)
    return _model_details_cache[cache_key]


def _model_context_window(model_id, local, provider="ollama"):
    """Context window to advertise for a model.

    Local models are capped by resolve_effective_context_window() at
    min(native-if-known, client cap) so Pi never requests a window the model
    can't hold, with a 32768 fallback when native context is unknown.
    Cloud/API models omit the override so Pi can use its own model metadata.
    """
    if local:
        native = _native_context(model_id, provider)
        return resolve_effective_context_window(native, provider)
    return None


def local_gateway_targets(identity, bare_local_models=None):
    """Return candidate (engine, model) pairs for a gateway identity.

    Gateway identities keep their canonical ``<engine>/<model>`` spelling, so
    the prefix is authoritative. LiteLLM also publishes a bare ``<model>`` twin
    beside every local alias on each active local engine, and a name can be
    served by more than one engine, so bare aliases resolve to every matching
    candidate. Known specialized name families are a cheap pre-filter; chat
    capability is settled later against engine metadata. Cloud stubs keep Pi's
    own metadata, and a gated-off engine is never contacted or given a window —
    the identity itself stays in the gateway list because the served catalogue,
    not the local gate, decides what Pi can select.
    """
    if (
        not isinstance(identity, str)
        or CLOUD_TAG in identity
        or identity.endswith("-cloud")
    ):
        return ()
    candidates = tuple((bare_local_models or {}).get(identity, ()))
    if candidates:
        return tuple(
            target
            for target in candidates
            if not is_specialized_model_name(target[1])
            and engine_gate_active(target[0])
        )
    provider, separator, model = identity.partition("/")
    if not separator or not model or provider not in LOCAL_ENGINES:
        return ()
    if is_specialized_model_name(model) or not engine_gate_active(provider):
        return ()
    return ((provider, model),)


# Engine vocabulary for models that never consume chat context. Used when an
# engine publishes a model_type but no chat-type allowlist (Ollama sets
# `decision` for routing models and reports no type for chat models).
NON_CHAT_MODEL_TYPES = frozenset(
    {
        "audio",
        "audio_tts",
        "decision",
        "embedding",
        "reranker",
        "speech",
        "transcription",
        "tts",
    }
)


def chat_capable_local(details, provider):
    """Return whether engine metadata positively identifies a chat model.

    Reported capability words are authoritative: a set without ``completion``
    marks a reranker, speech or decision model that must not inherit a chat
    window. When the engine reports no capability words, a reported
    ``model_type`` must be one of the engine's chat types; an engine without a
    chat-type list still rejects the engine vocabulary's explicit non-chat
    types, so an Ollama decision model with empty capabilities is not mistaken
    for a chat model. Unknown metadata returns True: absence of evidence is not
    evidence of a non-chat model, and suppressing there would restore Pi's 128K
    default for the models this contract exists for.
    """
    capabilities = details.get("capabilities") or []
    if capabilities:
        return "completion" in capabilities
    engine = resolve_engine(provider) or {}
    chat_types = engine.get("chat_model_types")
    model_type = details.get("model_type")
    if model_type and chat_types:
        return model_type in chat_types
    if model_type:
        return model_type not in NON_CHAT_MODEL_TYPES
    return True


def bare_local_gateway_models(gateway_models):
    """Map bare gateway aliases to the local engines that own them.

    LiteLLM publishes a bare ``<model>`` twin beside every ``<engine>/<model>``
    local alias, so the served catalogue itself is the ownership evidence. This
    stays correct when local discovery was skipped, and a name served by several
    engines keeps every candidate.
    """
    bare = {}
    for identity in gateway_models:
        for provider, model in local_gateway_targets(identity):
            candidates = bare.setdefault(model, [])
            if (provider, model) not in candidates:
                candidates.append((provider, model))
    return bare


# Targets already warned about a missing engine context, so the qualified
# identity and its bare twin do not log the same warning twice per run.
_missing_context_warned = set()


def gateway_model_entry(identity, bare_local_models=None):
    """Build a Pi model entry for the LiteLLM gateway.

    Pi's OpenAI-compatible gateway transport cannot learn a model's window, and
    Pi's own default is 128K, so a local model served through the gateway would
    otherwise advertise less than its direct provider entry. Local identities
    therefore carry the same effective window: the tightest of native context,
    the per-host client ceiling and any configured server cap. A bare alias
    served by several engines takes the tightest candidate.

    An engine that reports no context metadata is never given the 32768
    unknown-context floor: that is a lookup failure, not a measurement, so the
    entry keeps Pi's metadata and a warning names the identity. Non-chat engine
    models and every other gateway identity likewise omit the override.
    """
    entry = model_entry(identity, provider="litellm")
    targets = local_gateway_targets(identity, bare_local_models)
    if not targets:
        return entry
    windows = []
    for provider, model in targets:
        details = _model_details(model, provider)
        if details.get("context_length") is None:
            if (provider, model) not in _missing_context_warned:
                _missing_context_warned.add((provider, model))
                logger.warning(
                    "No engine context metadata for local gateway identity %s/%s; "
                    "leaving Pi's default window",
                    provider,
                    model,
                )
            continue
        if not chat_capable_local(details, provider):
            continue
        windows.append((_model_context_window(model, True, provider), model, provider))
    if not windows:
        return entry
    tightest_window, tightest_model, tightest_provider = min(windows)
    # The direct provider entry carries compat and thinkingLevelMap; the
    # gateway alias must expose the same capability contract or Pi silently
    # clamps local preset variants (for example `max`) to a lower level on the
    # gateway route. Copy the identity-level fields, not the window we just
    # computed from the tightest candidate.
    direct_entry = model_entry(tightest_model, local=True, provider=tightest_provider)
    for field in ("compat", "thinkingLevelMap", "input", "reasoning"):
        if field in direct_entry:
            entry[field] = direct_entry[field]
    entry["contextWindow"] = tightest_window
    entry["maxTokens"] = min(
        resolve_output_tokens(
            window, _model_details(model, provider).get("max_output_tokens")
        )
        for window, model, provider in windows
    )
    return entry


def _compaction_tokens(local_refs):
    """Compaction reserve/keep as 33% of the tightest usable local chat context.

    Pi's compaction is a single global block, so one reserve value yields
    different per-model *trigger fractions* (auto-compaction fires when
    contextTokens > contextWindow - reserveTokens). Basing 33% on the smallest
    effective window -- including chat models whose native context is unknown
    and therefore advertise the 32768 fallback -- guarantees the tightest model
    triggers at ~67% while larger windows get gentler, later triggers. Uses
    the same precedence as the model entries, so a smaller Ollama daemon cap
    also tightens compaction.

    Models the engine metadata identifies as non-chat (speech, reranker,
    decision) are skipped: they never consume Pi's chat context, and a speech
    entry's small window must not cut the reserve for every chat model.
    """
    ceiling = configured_client_ceiling(default=None) or DEFAULT_CLIENT_CONTEXT_CAP
    natives = []
    for ref in local_refs:
        if "/" in ref:
            provider, model = ref.split("/", 1)
        else:
            provider, model = "ollama", ref
        details = _model_details(model, provider)
        if not chat_capable_local(details, provider):
            continue
        natives.append(
            resolve_effective_context_window(details.get("context_length"), provider)
        )
    base = min(natives) if natives else ceiling
    # Short native windows must never reserve more than the usable context.
    return min(max(1024, round(0.33 * base)), max(1, base // 2))


def model_entry(model_id, name=None, local=False, provider="ollama"):
    """Build a pi model entry.

    Only local models receive client context caps. Cloud models keep Pi's
    metadata without querying local backends for remote model limits.
    """
    compat: dict[str, object] = {}
    selected_details = _model_details(model_id, provider) if local else {}
    if local:
        compat = {
            "supportsDeveloperRole": False,
            "supportsReasoningEffort": "thinking"
            in selected_details.get("capabilities", []),
        }
        if compat["supportsReasoningEffort"]:
            compat["thinkingFormat"] = "openai"

    resolved_window = _model_context_window(model_id, local, provider)
    return {
        "id": model_id,
        "name": name or model_id,
        "reasoning": True,
        "input": ["text"],
        **(
            {
                "contextWindow": resolved_window,
                "maxTokens": resolve_output_tokens(
                    resolved_window, selected_details.get("max_output_tokens")
                ),
            }
            if resolved_window is not None
            else {}
        ),
        "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0},
        **(
            {
                "compat": compat,
                "thinkingLevelMap": {"xhigh": "max"},
            }
            if local
            else {}
        ),
    }


def build_local_provider(provider, model_ids):
    """Build a gated local-engine Pi provider, or return None when unavailable."""
    if not engine_gate_active(provider):
        return None
    engine = resolve_engine(provider)
    endpoint = local_endpoint_for(provider, "openai")
    if engine is None or endpoint is None:
        return None
    health_check = engine.get("health_check")
    if health_check and not health_check()[0]:
        return None
    base_url, api_key_env = endpoint
    provider_config = {
        "baseUrl": base_url,
        "api": "openai-completions",
        "models": [
            model_entry(model_id, local=True, provider=provider)
            for model_id in model_ids
        ],
    }
    if api_key_env and os.environ.get(api_key_env, "").strip():
        provider_config["apiKey"] = f"${api_key_env}"
    elif not api_key_env or engine.get("api_key_optional"):
        # Keyless-capable engine (e.g. oMLX no-key loopback mode accepts any
        # bearer token): Pi still requires an apiKey field to consider the
        # provider authenticated, so emit a literal placeholder (provider id).
        provider_config["apiKey"] = provider
    # else: the engine requires its API key and it is unset — omit apiKey so
    # pi treats the provider as unauthenticated and skips it in resolution.
    return provider_config


def apply_litellm_provider_overrides(providers, port="4000"):
    if not get_litellm_proxy_mode():
        return
    if os.environ.get("DOTFILES_RUN_LITELLM_SETUP", "0") != "1":
        raise RuntimeError(
            "DOTFILES_USE_LITELLM_PROXY=1 requires DOTFILES_RUN_LITELLM_SETUP=1"
        )
    key_file = Path("~/.local/share/litellm/clients/pi.key").expanduser()
    if (
        any(
            path.is_symlink()
            for path in (key_file.parent.parent, key_file.parent, key_file)
        )
        or not key_file.is_file()
    ):
        raise RuntimeError(
            "Pi LiteLLM key file unavailable; refusing to generate canary config"
        )
    metadata = key_file.stat()
    if metadata.st_uid != os.getuid() or stat.S_IMODE(metadata.st_mode) != 0o600:
        raise RuntimeError(
            "Pi LiteLLM key file permissions are unsafe; refusing to generate canary config"
        )
    client_dir = key_file.parent
    directory_metadata = client_dir.stat()
    if (
        directory_metadata.st_uid != os.getuid()
        or stat.S_IMODE(directory_metadata.st_mode) & 0o077
    ):
        raise RuntimeError(
            "Pi LiteLLM client directory permissions are unsafe; refusing to generate canary config"
        )
    endpoint = f"http://127.0.0.1:{port}/v1"
    for provider in ("openai", "ollama", "omlx"):
        if provider in providers:
            providers[provider]["baseUrl"] = endpoint
            providers[provider]["apiKey"] = f"!cat {shlex.quote(str(key_file))}"


def litellm_cloud_aliases(port="4000"):
    """Return checked-in cloud aliases confirmed by LiteLLM, or empty on UNKNOWN."""
    key_file = Path("~/.local/share/litellm/clients/pi.key").expanduser()
    try:
        if any(
            path.is_symlink()
            for path in (key_file.parent.parent, key_file.parent, key_file)
        ):
            raise ValueError("symlinked key path")
        metadata = key_file.stat()
        directory_metadata = key_file.parent.stat()
        if not key_file.is_file():
            raise ValueError("missing key file")
        if metadata.st_uid != os.getuid():
            raise ValueError("key file has the wrong owner")
        if stat.S_IMODE(metadata.st_mode) != 0o600:
            raise ValueError("key file has unsafe permissions")
        if directory_metadata.st_uid != os.getuid():
            raise ValueError("client directory has the wrong owner")
        if stat.S_IMODE(directory_metadata.st_mode) & 0o077:
            raise ValueError("unsafe key file")
        key = key_file.read_text(encoding="utf-8").strip()
        if not key:
            raise ValueError("empty key")
        catalogue = get_catalogue(f"http://127.0.0.1:{port}/v1/models", key)
        data = catalogue.get("data") if isinstance(catalogue, dict) else None
        if not isinstance(data, list):
            raise ValueError("malformed catalogue")
        available = set()
        for item in data:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                raise ValueError("malformed catalogue")
            available.add(item["id"])
    except Exception:
        logger.warning(
            "Pi LiteLLM catalogue unavailable; model availability is UNKNOWN"
        )
        # Explicit empty presence per provider (UNKNOWN discipline): the
        # providers exist, nothing is confirmed — never a silent absence.
        return {provider: {} for provider in ("google", "openrouter", "opencode")}
    routes = {provider: {} for provider in ("google", "openrouter", "opencode")}
    for catalogue_id in available:
        # Pi's provider model id is already the exact LiteLLM wire id. Provider
        # qualification belongs in settings references, not the catalogue.
        identity = catalogue_id
        wire = f"litellm/{identity}"
        if identity.startswith("google/models/"):
            routes["google"][identity.removeprefix("google/models/")] = wire
        elif identity.startswith("openrouter/"):
            routes["openrouter"][identity.removeprefix("openrouter/")] = wire
        elif identity.startswith("opencode/"):
            routes["opencode"][identity.removeprefix("opencode/")] = wire
        else:
            for provider in OPTIONAL_INFERENCE_PROVIDERS:
                if identity.startswith(provider + "/"):
                    routes.setdefault(provider, {})[
                        identity[len(provider) + 1 :]
                    ] = wire
                    break
    routes["_available"] = {item: item for item in available}
    return routes


def local_chat_model_ids(models, provider):
    """Return chat-capable IDs for a registered local provider."""
    engine = resolve_engine(provider)
    chat_types = engine.get("chat_model_types") if engine else None
    return sorted(
        {
            model["name"]
            for model in models
            if isinstance(model, dict)
            and model.get("provider") == provider
            and (not chat_types or model.get("model_type") in chat_types)
        }
    )


def _install_package(pkg, dry_run, mode):
    """Install one pi package via `pi install`, prefixing npm: when needed."""
    if pkg in _BUILTIN_PACKAGES:
        return
    if shutil.which("pi") is None:
        logger.warning("`pi` CLI not found; skipping package install")
        return
    source = pkg if pkg.startswith("npm:") else f"npm:{pkg}"
    if dry_run:
        logger.info("Would install package: %s", source)
        return
    logger.info("Installing package: %s", source)
    result = subprocess.run(
        ["pi", "install", source],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        logger.warning("Failed to install %s: %s", source, result.stderr.strip())
    else:
        logger.info("Installed package: %s", source)


def _ensure_packages(packages, dry_run=False, mode="global"):
    """Ensure all configured packages are installed (idempotent).

    Runs `pi list --no-approve` to discover what is already installed, then
    installs only the missing ones. Builtin packages are skipped (they ship with
    pi-core and have no install step); existing packages are not refreshed, even
    when specified with `@latest`. Use Pi's `pi update` command to refresh them.
    In dry-run the install is logged, not executed.
    """
    if shutil.which("pi") is None:
        logger.warning("`pi` CLI not found; skipping package installation")
        return
    try:
        result = subprocess.run(
            ["pi", "list", "--no-approve"],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            logger.warning(
                "Could not run `pi list` (%s); skipping package install",
                result.stderr.strip(),
            )
            return
    except Exception as exc:  # pylint: disable=broad-exception-caught
        logger.warning("Could not run `pi list` (%s); skipping package install", exc)
        return

    installed = set()
    for line in result.stdout.splitlines():
        name = line.strip()
        if (
            not name
            or name.startswith("User packages:")
            or name.startswith("Project packages:")
            or name.startswith("/")
        ):
            continue
        if name.startswith("npm:"):
            name = name[4:]
        if name.endswith(" (filtered)"):
            name = name[: -len(" (filtered)")]
        installed.add(name)

    to_install = [
        source
        for pkg in packages
        if (source := pkg.get("source") if isinstance(pkg, dict) else pkg)
        and source not in _BUILTIN_PACKAGES
        and source.removeprefix("npm:") not in installed
    ]
    if not to_install:
        logger.info("All %d packages already installed", len(packages))
        return
    logger.info(
        "Installing %d missing package(s): %s", len(to_install), ", ".join(to_install)
    )
    for pkg in to_install:
        _install_package(pkg, dry_run, mode)


def _cleanup_generated_agents(out, roles, dry_run):
    """Remove the stub agents/<role>.md (and .bak) files a previous run
    generated. They collide by name with the pi-subagents built-ins, so a
    leftover stub would override the real built-in. Only files that contain
    the generation marker are removed, preserving genuine user agents.
    Idempotent and dry-run aware (in dry-run it logs intent, deletes nothing).
    """
    marker = "Pi subagent role:"
    removed = 0
    for role in roles:
        for suffix in (".md", ".md.bak"):
            path = out / "agents" / f"{role}{suffix}"
            if not path.exists():
                continue
            try:
                is_stub = marker in path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                is_stub = False
            if not is_stub:
                continue
            if dry_run:
                logger.info("Would remove stale generated agent: %s", path)
            else:
                path.unlink()
            removed += 1
    if removed:
        logger.info("Removed %d stale generated subagent file(s)", removed)


def seed_plugin_configs(dry_run=False, mode="global"):
    """Seed default rpiv-* plugin config files. Non-destructive: skips existing."""
    if os.environ.get("DOTFILES_RUN_PI_SETUP", "0") != "1":
        return
    # Only seed global configs in global mode — project mode should not
    # write to the user's ~/.config directory.
    if mode != "global":
        return
    config_dir = Path(
        os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config"))
    )
    seeds = {
        "rpiv-todo/config.json": {"maxWidgetLines": 8, "collapseKey": "alt+t"},
        "rpiv-ask-user-question/config.json": {"collapseKey": "alt+o"},
        "rpiv-voice/voice.json": {
            "hallucinationFilterEnabled": True,
            "equalizerEnabled": False,
        },
        "rpiv-i18n/locale.json": {"locale": "en"},
    }
    for rel_path, content in seeds.items():
        target = config_dir / rel_path
        if target.exists():
            continue
        if dry_run:
            logger.info("Would seed plugin config: %s", target)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8") as f:
            json.dump(content, f, indent=2)
            f.write("\n")
        logger.info("Seeded plugin config: %s", target)


def _role_models_from_env():
    """Bridge DOTFILES_ROLE_MODELS into role overrides (flag form wins).

    Mirrors configure-opencode-tier.py: the deprecated
    DOTFILES_LOCAL_FALLBACK_ROLES alias warns and is honoured only when
    the canonical env var is unset.
    """
    values = [
        value.strip()
        for value in os.environ.get("DOTFILES_ROLE_MODELS", "").split(",")
        if value.strip()
    ]
    if values:
        return values
    if os.environ.get("DOTFILES_LOCAL_FALLBACK_ROLES"):
        logger.warning(
            "Deprecated DOTFILES_LOCAL_FALLBACK_ROLES; use DOTFILES_ROLE_MODELS instead"
        )
        return [
            value.strip()
            for value in os.environ.get("DOTFILES_LOCAL_FALLBACK_ROLES", "").split(",")
            if value.strip()
        ]
    return None


def apply_preserved_preferences(settings, prev):
    """Preserve user Pi preferences while codified defaults seed fresh installs."""
    for key in ("tuiMode", "followUpMode", "steeringMode", "showHardwareCursor"):
        if prev.get(key) is not None:
            settings[key] = prev[key]
    for key in ("markdown", "terminal"):
        if isinstance(prev.get(key), dict):
            settings[key] = {**settings.get(key, {}), **prev[key]}
    if "lastChangelogVersion" in prev:
        settings["lastChangelogVersion"] = prev["lastChangelogVersion"]
    else:
        settings.pop("lastChangelogVersion", None)


def _load_previous_settings(path):
    """Load and validate existing Pi settings before any configuration side effects."""
    try:

        def reject_constant(value):
            raise ValueError(f"non-standard JSON constant {value}")

        previous = json.loads(
            path.read_text(encoding="utf-8"), parse_constant=reject_constant
        )
    except (OSError, ValueError) as error:
        raise ValueError(
            f"Malformed settings.json at {path} — refusing rewrite; back up and repair the file, then re-run."
        ) from error
    if not isinstance(previous, dict):
        raise ValueError(
            f"Malformed settings.json at {path}: expected a JSON object — refusing rewrite; back up and repair the file, then re-run."
        )
    subagents = previous.get("subagents", {})
    if not isinstance(subagents, dict):
        raise ValueError(
            f"Malformed settings.json at {path}: subagents must be an object — refusing rewrite; back up and repair the file, then re-run."
        )
    overrides = subagents.get("agentOverrides", {})
    if not isinstance(overrides, dict):
        raise ValueError(
            f"Malformed settings.json at {path}: subagents.agentOverrides must be an object — refusing rewrite; back up and repair the file, then re-run."
        )
    return previous


def _settings_snapshot(path):
    """Capture file identity and bytes for a bounded prewrite change check."""
    try:
        metadata = path.stat()
        content = path.read_bytes()
    except FileNotFoundError:
        return None
    return (
        metadata.st_dev,
        metadata.st_ino,
        metadata.st_size,
        metadata.st_mtime_ns,
        content,
    )


def main():
    p = argparse.ArgumentParser(
        description="Configure Pi from the shared AI tier registry", allow_abbrev=False
    )
    add_common_args(p, no_backup=True)
    add_model_override_args(p)
    add_data_policy_args(p)
    add_min_reasoning_embedding_arg(p)
    p.add_argument("--mode", choices=["global", "project"], default="global")
    available_tiers = [
        tier
        for tier in get_available_tiers()
        if tier not in DISABLED_PRESETS or tier in DYNAMIC_FREE_PRESETS
    ]
    p.add_argument("--preset", type=preset_choice_type(available_tiers), required=True)
    p.add_argument(
        "--skip",
        default=None,
        help="Comma-separated steps to skip (currently only: mcps)",
    )
    p.add_argument("--no-local-fallbacks", action="store_true")
    p.add_argument(
        "--optional-local-fallback",
        action="store_true",
        help="Skip a local fallback preset when no runnable local models are discovered",
    )
    p.add_argument("--ollama-base-url")
    p.add_argument(
        "--profiles-only",
        action="store_true",
        help="Create an unselected global saved profile without changing active Pi state",
    )
    args = p.parse_args()
    enable_data_policy_cli(args)

    if args.profiles_only:
        if args.preset in DYNAMIC_FREE_PRESETS:
            logger.critical(
                "Dynamic free presets are not supported with --profiles-only"
            )
            return 1
        unsupported = []
        if args.mode != "global":
            unsupported.append("--mode")
        if args.role_models:
            unsupported.append("--role-model/--local-fallback-role")
        if args.category_models:
            unsupported.append("--category-model/--local-fallback-placeholder")
        if args.local_fallback_preset is not None:
            unsupported.append("--local-fallback-preset")
        if args.min_reasoning_embedding is not None:
            unsupported.append("--min-reasoning-embedding")
        if args.skip is not None:
            unsupported.append("--skip")
        if args.no_local_fallbacks:
            unsupported.append("--no-local-fallbacks")
        if args.optional_local_fallback:
            unsupported.append("--optional-local-fallback")
        if args.ollama_base_url is not None:
            unsupported.append("--ollama-base-url")
        if args.no_backup:
            unsupported.append("--no-backup")
        if args.preset in DYNAMIC_FREE_PRESETS:
            unsupported.append(
                "dynamic free preset (profiles-only requires current selection evidence)"
            )
        if unsupported:
            p.error("--profiles-only does not support: " + ", ".join(unsupported))
        registry = apply_policy_preset_balance(
            tier_registry.load_registry(SLIM), os.environ
        )
        if args.preset in DYNAMIC_FREE_PRESETS:
            registry, _ = prepare_dynamic_free_registry(
                registry, [args.preset], os.environ
            )
        try:
            profile = pi_profiles.build_profile(
                registry, args.preset, {}, ROLE_TO_BUILTIN
            )
            agent_dir = Path(
                os.environ.get("PI_CODING_AGENT_DIR", "~/.pi/agent")
            ).expanduser()
            plan = pi_profiles.plan_profile(
                agent_dir, args.preset, profile, pi_profiles.digest(SLIM.read_bytes())
            )
            status = (
                plan["disposition"]
                if args.dry_run
                else pi_profiles.create_profile(plan)
            )
        except (OSError, ValueError) as error:
            logger.error("Pi saved profile refused: %s", error)
            return 1
        logger.info("Pi saved profile: %s; not activated", status)
        return 1 if status.startswith("REFUSED_") else 0

    # Load ~/.env so standalone runs see gate/endpoint vars (OMLX_* etc.);
    # inside make deploy the parent environment already carries them.
    load_env()
    enable_data_policy_cli(args)
    _missing_context_warned.clear()
    # Refuse explicitly unusable limits before writing any managed output.
    try:
        configured_client_ceiling()
    except ValueError as error:
        logger.critical("Invalid local context ceiling: %s", error)
        return 1

    effective_roles = args.role_models or _role_models_from_env() or []
    preset = args.preset
    override_registry = None
    if effective_roles or args.category_models or preset in DYNAMIC_FREE_PRESETS:
        override_registry = tier_registry.load_registry(SLIM)
        preset = preset or override_registry.get("preset", "ollama-chatgpt")
    if preset in DYNAMIC_FREE_PRESETS and (effective_roles or args.category_models):
        p.error("Dynamic free preset model overrides are refused")

    out = (
        Path(os.environ.get("PI_CODING_AGENT_DIR", "~/.pi/agent")).expanduser()
        if args.mode == "global"
        else Path(".pi/agent")
    )
    prev_settings = out / "settings.json"
    try:
        settings_snapshot = _settings_snapshot(prev_settings)
        previous = (
            _load_previous_settings(prev_settings)
            if settings_snapshot is not None
            else {}
        )
    except (OSError, ValueError) as error:
        logger.critical("%s", error)
        return 1

    # Env bridge mirroring configure-opencode-tier.py: DOTFILES_ROLE_MODELS
    # feeds --role-model so role overrides work without flags.
    if args.role_models is None:
        args.role_models = effective_roles or None
    registry = copy.deepcopy(override_registry or tier_registry.load_registry(SLIM))
    registry = apply_policy_preset_balance(registry, os.environ)
    preset = preset or registry.get("preset", "ollama-chatgpt")
    region_error = mistral_preset_region_error(preset, os.environ)
    if region_error:
        logger.critical("%s", region_error)
        return 1
    dynamic_audit = None
    if preset in DYNAMIC_FREE_PRESETS:
        try:
            registry, dynamic_audit = prepare_dynamic_free_registry(
                registry, [preset], os.environ, consumer="pi"
            )
        except Exception as error:
            logger.critical(
                "Unable to resolve dynamic free preset before writes: %s", error
            )
            return 1
    roles = tier_registry.get_preset(registry, preset)
    local_preset = tier_registry.uses_local_placeholders(registry, preset)
    if args.local_fallback_preset:
        resolution_preset = args.local_fallback_preset
    elif local_preset:
        resolution_preset = preset
    else:
        resolution_preset = "local"

    if args.no_local_fallbacks and local_preset:
        logger.warning("--no-local-fallbacks is ignored for local preset %s", preset)
    discover_local = not args.no_local_fallbacks or local_preset
    if discover_local and preset not in DYNAMIC_FREE_PRESETS:
        local_models = list_local_ollama_models()
    else:
        logger.info(
            "Skipping local Ollama model discovery for cloud preset %s "
            "(--no-local-fallbacks)",
            preset,
        )
        local_models = []
    classification_report = {}
    category_models = (
        tier_registry.classify_models_for_preset(
            local_models,
            registry,
            resolution_preset,
            args.min_reasoning_embedding,
            profile=tier_registry.get_profile_name(registry, preset),
            classification_report=classification_report,
        )
        if local_models
        else {}
    )
    if not category_models:
        if not local_models:
            logger.warning(
                "No local Ollama models found; local model fallbacks are unavailable"
            )
    tier_registry.apply_placeholder_overrides(category_models, args.category_models)
    # The requested preset owns the scope decision, even if a local fallback
    # resolves with another preset's role mapping.
    matched_overrides = tier_registry.filter_role_overrides(args.role_models, preset)
    effective_overrides = tier_registry.effective_role_overrides(
        args.role_models, preset
    )
    qualified_categories = classification_report.get("qualified_categories") or {}
    protected_categories = {
        item.split("=", 1)[0]
        for item in (args.category_models or [])
        if isinstance(item, str) and "=" in item
    }
    reuse_local_overrides = os.environ.get(
        "DOTFILES_REUSE_LOCAL_OVERRIDES", "1"
    ).strip().lower() not in {"0", "false", "no", "off"}
    role_models = tier_registry.materialize_role_models(
        registry,
        resolution_preset if local_preset else preset,
        category_models,
        effective_overrides,
        servable_routes=servable_local_routes(local_models) if local_models else None,
        qualified_categories=qualified_categories,
        protected_categories=protected_categories,
        reuse_local_overrides=reuse_local_overrides,
    )
    if preset in DYNAMIC_FREE_PRESETS and dynamic_audit:
        role_models = {
            role: ref
            for role, ref in dynamic_audit["presets"][preset]["selected"].items()
            if role in role_models or role in {"coder", "task_worker"}
        }
        category_models = dict(role_models)
    if any(
        isinstance(model, str) and model.startswith("github-copilot/")
        for model in role_models.values()
    ):
        native_auth = (
            Path(os.environ.get("PI_CODING_AGENT_DIR", "~/.pi/agent")).expanduser()
            / "auth.json"
        )
        copilot_auth_detected = False
        try:
            auth_data = json.loads(native_auth.read_text(encoding="utf-8"))
            copilot_auth_detected = any(
                key in auth_data for key in ("copilot", "github-copilot")
            )
        except (OSError, json.JSONDecodeError):
            pass
        if not copilot_auth_detected:
            logger.warning(
                "Preset references github-copilot models — complete Pi's native Copilot /login"
            )
    unresolved = {
        value
        for value in role_models.values()
        if isinstance(value, str) and value.startswith("_local:")
    }
    local_models_missing = bool(
        local_preset and (not local_models or not category_models or unresolved)
    )
    if unresolved:
        logger.warning(
            "Unresolved local model placeholders; using ollama/no-model-available: %s",
            ", ".join(sorted(unresolved)),
        )
        role_models = {
            role: ("ollama/no-model-available" if model in unresolved else model)
            for role, model in role_models.items()
        }
    policy_refs = _collect_policy_refs(
        {"roles": role_models, "categories": category_models}
    )
    denied_policy_refs = sorted(
        ref for ref in policy_refs if not model_ref_policy_allowed(ref, os.environ)
    )
    if denied_policy_refs:
        raise RuntimeError(
            "Pi model selection references policy-gated model(s) "
            f"{', '.join(denied_policy_refs)}, but the current data-policy/region "
            "gate excludes them; rerun with --allow-nonstandard-data-policy-models "
            "on an allowed region"
        )
    if args.local_fallback_preset:
        logger.info("Using local fallback preset: %s", args.local_fallback_preset)
    candidate_pools = classification_report.get("candidate_pools") or {}
    speech_services = classification_report.get("speech_services") or {}
    service_assignments = tier_registry.service_assignment_summary(
        local_models, candidate_pools, speech_services
    )
    applied = {}
    skipped_scoped = []
    if args.role_models:
        matched = set(matched_overrides)
        for item in args.role_models:
            selector, model = item.split("=", 1)
            role = selector.split("@", 1)[0]
            if "@" in selector and item not in matched:
                skipped_scoped.append(selector)
            elif role_models.get(role) == model:
                applied[role] = model
    if role_models or category_models:
        discovery_report = {
            "preset": preset,
            "profile": tier_registry.get_profile_name(registry, preset) or "none",
            "classified": category_models,
            "roles": role_models,
            "applied_overrides": applied,
            "skipped_overrides": skipped_scoped,
            "candidate_pools": candidate_pools,
            "services": service_assignments,
        }
        logger.info(
            "Local discovery report:\n"
            + json.dumps(discovery_report, indent=2, sort_keys=True)
        )
    skipped = {item.strip() for item in (args.skip or "").split(",") if item.strip()}
    unknown_skip = skipped - {"mcps"}
    if unknown_skip:
        p.error(f"Unknown --skip step(s): {', '.join(sorted(unknown_skip))}")
    if "mcps" in skipped:
        logger.info("MCPs not configured by configure-pi.py — --skip mcps is a no-op")

    # Local model IDs (the part after "ollama/") + compaction reserve.
    # Computed early so settings["compaction"] and the provider model
    # entries share one set of `ollama show` lookups (cached in _native_ctx_cache).
    local_refs = sorted(
        {v for v in category_models.values() if not v.endswith("no-model-available")}
    )
    ollama_ids = sorted(
        {
            ref.split("/", 1)[-1]
            for ref in local_refs
            if not (
                (
                    engine := resolve_engine(
                        ref.split("/", 1)[0] if "/" in ref else "ollama"
                    )
                )
                and engine.get("provider_config")
            )
        }
    )
    local_engine_ids = {
        provider: local_chat_model_ids(local_models, provider)
        for provider in {
            model.get("provider")
            for model in local_models
            if isinstance(model, dict) and model.get("provider")
        }
        if (engine := resolve_engine(provider)) and engine.get("provider_config")
    }
    cloud_path = ROOT / "configs/opencode/ollama-cloud-models.json"
    with cloud_path.open(encoding="utf-8") as f:
        cloud = json.load(f).get("models", {})
    pi_litellm_proxy = get_litellm_proxy_mode()
    proxy_key_path = Path("~/.local/share/litellm/clients/pi.key").expanduser()
    gateway_models = set()
    cloud_routes = {}
    dynamic_gateway_roles = set()
    if pi_litellm_proxy:
        if os.environ.get("DOTFILES_RUN_LITELLM_SETUP", "0") != "1":
            raise RuntimeError(
                "DOTFILES_USE_LITELLM_PROXY=1 requires DOTFILES_RUN_LITELLM_SETUP=1"
            )
        if (
            any(
                path.is_symlink()
                for path in (
                    proxy_key_path.parent.parent,
                    proxy_key_path.parent,
                    proxy_key_path,
                )
            )
            or not proxy_key_path.is_file()
        ):
            raise RuntimeError(f"Pi LiteLLM key file is unavailable: {proxy_key_path}")
        key_metadata = proxy_key_path.stat()
        client_metadata = proxy_key_path.parent.stat()
        if (
            key_metadata.st_uid != os.getuid()
            or stat.S_IMODE(key_metadata.st_mode) != 0o600
            or client_metadata.st_uid != os.getuid()
            or stat.S_IMODE(client_metadata.st_mode) & 0o077
        ):
            raise RuntimeError(
                f"Pi LiteLLM client key permissions are unsafe: {proxy_key_path}"
            )
        cloud_routes = litellm_cloud_aliases(os.environ.get("LITELLM_PORT", "4000"))
        if "_available" not in cloud_routes:
            # The gateway catalogue is UNKNOWN (unreachable/malformed). Under
            # the frozen no-silent-fallback policy no proxy transport can be
            # resolved and nothing is confirmed this run; hard-failing every
            # deploy partway is worse than honestly keeping the previous
            # generation serving what it already served. Never write a
            # direct-routing fallback for this client.
            out = (
                Path(os.environ.get("PI_CODING_AGENT_DIR", "~/.pi/agent")).expanduser()
                if args.mode == "global"
                else Path(".pi/agent")
            )
            prior_files = [
                out / "settings.json",
                out / "models.json",
                out / "auth.json",
            ]
            existing = [path for path in prior_files if path.is_file()]
            if not existing:
                raise RuntimeError(
                    "Pi LiteLLM catalogue is UNKNOWN and no prior Pi "
                    "configuration exists to preserve; run again when the "
                    "gateway catalogue is reachable"
                )
            logger.error(
                "Pi LiteLLM catalogue unavailable (UNKNOWN); preserved the "
                "previous Pi configuration: %s",
                ", ".join(str(path) for path in existing),
            )
            return
        # A stale, revoked or unattestable subscription generation must not
        # become new gateway-only Pi configuration. Same read-only contract as
        # `configure-all.sh`, checked against this client's own pi.key only: a
        # Pi deployment is never asked to hold the OpenCode key. The
        # advertisement set is the one `litellm_cloud_aliases` just read, so
        # this does not repeat the catalogue request.
        raw_available = cloud_routes.get("_available", {})
        authorization = authorize_gateway_client("pi", catalogue=set(raw_available))
        if not authorization.permitted:
            logger.critical(
                "Refusing gateway-only Pi configuration (%s): %s "
                "— reconcile an existing installation with 'make configure' (it restarts the managed "
                "producer and regenerates the clients); a bare 'make deploy' can stop at this hook "
                "when the producer was skipped, and a first install still needs DOTFILES_RUN_LITELLM_SETUP=1.",
                authorization.state,
                authorization.reason,
            )
            return 1
        # Every policy-allowed advertised gateway identity belongs in Pi's
        # model list — users pick from /model, not just preset role selections.
        cloud_routes["_available"] = filter_allowed_model_refs(
            raw_available, os.environ
        )
        gateway_models.update(cloud_routes.get("_available", {}))
        if preset in DYNAMIC_FREE_PRESETS and dynamic_audit:
            selected_refs = dynamic_audit["presets"][preset]["selected"]
            selected_gateway = {}
            for role, ref in selected_refs.items():
                if ref not in cloud_routes.get("_available", {}):
                    raise RuntimeError(
                        f"Pi dynamic route {role} has no advertised LiteLLM alias: {ref}"
                    )
                selected_gateway[role] = "litellm/" + ref
                dynamic_gateway_roles.add(role)
            role_models.update(selected_gateway)
        resolved = {}
        for role, model_ref in role_models.items():
            if role in dynamic_gateway_roles:
                resolved[role] = model_ref
                continue
            if (
                not isinstance(model_ref, str)
                or "/" not in model_ref
                or model_ref.startswith("_local:")
            ):
                resolved[role] = model_ref
                continue
            if not model_ref_policy_allowed(model_ref, os.environ):
                logger.warning(
                    "Pi model %s is excluded by its data-policy/region gate",
                    model_ref,
                )
                resolved[role] = None
                continue
            provider, model_id = model_ref.split("/", 1)
            if model_ref in cloud_routes.get("_available", {}):
                canonical_ref = model_ref
                transport = "litellm/" + model_ref
            elif provider == "anthropic":
                lookup_id = model_id
                transport = resolve_alias(
                    f"meridian/{model_id}",
                    True,
                    client_key=proxy_key_path.resolve(),
                    gateway_url=f"http://127.0.0.1:{os.environ.get('LITELLM_PORT', '4000')}/v1",
                )["model"]
                canonical_ref = f"meridian/{model_id}"
                if transport.removeprefix("litellm/") not in cloud_routes.get(
                    "_available", set()
                ):
                    logger.warning(
                        "Pi LiteLLM alias is not advertised for %s", canonical_ref
                    )
                    resolved[role] = None
                    continue
            elif provider in cloud_routes:
                lookup_id = (
                    model_id.removeprefix("models/")
                    if provider == "google"
                    else model_id
                )
                transport = cloud_routes.get(provider, {}).get(lookup_id)
                if transport is None:
                    logger.warning(
                        "Pi LiteLLM alias is not advertised for %s", model_ref
                    )
                    resolved[role] = None
                    continue
                canonical_ref = (
                    f"google/models/{lookup_id}" if provider == "google" else model_ref
                )
            else:
                canonical_ref = model_ref
                transport = resolve_alias(
                    canonical_ref,
                    True,
                    client_key=proxy_key_path.resolve(),
                    gateway_url=f"http://127.0.0.1:{os.environ.get('LITELLM_PORT', '4000')}/v1",
                )["model"]
                if transport.removeprefix("litellm/") not in cloud_routes.get(
                    "_available", set()
                ):
                    logger.warning(
                        "Pi LiteLLM alias is not advertised for %s", model_ref
                    )
                    resolved[role] = None
                    continue
            gateway_models.add(transport.removeprefix("litellm/"))
            resolved[role] = transport
        role_models = resolved
    compaction_tokens = _compaction_tokens(local_refs)

    orchestrator_model = role_models["orchestrator"]
    if orchestrator_model is None:
        orchestrator_model = next(
            iter(category_models.values()),
            next(
                (
                    model
                    for role, model in role_models.items()
                    if role != "orchestrator" and isinstance(model, str) and model
                ),
                None,
            ),
        )
    if orchestrator_model is None:
        logger.warning(
            "No default model could be derived from the preset or local models"
        )
        default = "ollama/no-model-available"
    else:
        default = orchestrator_model
    if (
        pi_litellm_proxy
        and preset in DYNAMIC_FREE_PRESETS
        and "orchestrator" in dynamic_gateway_roles
    ):
        default = role_models["orchestrator"]
    elif (
        pi_litellm_proxy
        and isinstance(default, str)
        and "/" in default
        and not os.environ.get("DOTFILES_PI_DEFAULT_MODEL", "").strip()
    ):
        canonical_default = default.removeprefix("litellm/")
        if canonical_default == "ollama/no-model-available":
            raise RuntimeError("Pi default model has no advertised LiteLLM alias")
        elif canonical_default in cloud_routes.get("_available", set()):
            default = "litellm/" + canonical_default
            gateway_models.add(canonical_default)
        elif canonical_default.startswith("google/"):
            key = canonical_default.split("/", 2)[-1].removeprefix("models/")
            default = cloud_routes.get("google", {}).get(key)
        elif canonical_default.startswith("openrouter/"):
            key = canonical_default.split("/", 1)[1]
            default = cloud_routes.get("openrouter", {}).get(key)
        else:
            default = resolve_alias(
                canonical_default,
                True,
                client_key=proxy_key_path.resolve(),
                gateway_url=f"http://127.0.0.1:{os.environ.get('LITELLM_PORT', '4000')}/v1",
            )["model"]
            if default.removeprefix("litellm/") not in cloud_routes.get(
                "_available", set()
            ):
                raise RuntimeError("Pi default model has no advertised LiteLLM alias")
            gateway_models.add(default.removeprefix("litellm/"))
        if default is None or default == "ollama/no-model-available":
            raise RuntimeError("Pi default model has no advertised LiteLLM alias")
    if pi_litellm_proxy and preset in DYNAMIC_FREE_PRESETS and dynamic_audit:
        if dynamic_audit["presets"][preset]["eligible_count"] < 1:
            raise RuntimeError("Dynamic Pi preset has no eligible models")
        default = role_models["orchestrator"]
    if local_models_missing:
        if args.optional_local_fallback:
            logger.info(
                "Skipping optional local fallback preset %s: no runnable local models discovered",
                preset,
            )
            return 0
        has_prior_config = settings_snapshot is not None or any(
            (out / name).exists() for name in ("models.json", "auth.json")
        )
        if not has_prior_config:
            logger.info(
                "No local models discovered during first Pi bootstrap for preset %s; "
                "skipping local configuration without writing unusable placeholders",
                preset,
            )
            return 0
        logger.critical(
            "Local preset %s has no runnable local models; refusing to overwrite "
            "Pi configuration with unavailable placeholders",
            preset,
        )
        return 1
    provider, _, default_model = default.partition("/")
    settings = {
        "defaultProvider": provider,
        "defaultModel": default_model or default,
        "defaultThinkingLevel": roles.get("orchestrator", {}).get("variant", "medium"),
        "theme": "light/dark",
        "tuiMode": "fullscreen",
        "markdown": {"mermaid": "final"},
        "followUpMode": "all",
        "steeringMode": "all",
        "terminal": {"showTerminalProgress": True},
        "showHardwareCursor": True,
        "compaction": {
            "enabled": True,
            "reserveTokens": compaction_tokens,
            "keepRecentTokens": compaction_tokens,
        },
        "retry": {
            "enabled": True,
            "maxRetries": 3,
        },
        # Override Pi's DEFAULT_HTTP_IDLE_TIMEOUT_MS (300000ms / 5 min) which
        # governs both the Undici body/headers idle timeout and the fallback
        # provider timeout. 15 min covers cold 27B Ollama loads + long generation
        # while keeping failure-detection latency reasonable. The SDK defaults
        # (OpenAI/Anthropic: 600000ms / 10 min) apply for retry.provider.timeoutMs.
        "httpIdleTimeoutMs": 900000,
        "enableInstallTelemetry": False,
        "enableAnalytics": False,
        "enabledModels": [],  # populated after providers are built
        "packages": [
            "npm:pi-mcp-adapter",
            "npm:pi-web-access",
            "npm:pi-subagents",
            "npm:@plannotator/pi-extension",
            "npm:@juicesharp/rpiv-todo",
            "npm:@juicesharp/rpiv-ask-user-question",
            "npm:@juicesharp/rpiv-voice",
            "npm:@juicesharp/rpiv-i18n",
            # Context Mode is a native Pi extension, not a second MCP server.
            # Its package ships ctx-* skills that duplicate the copies its
            # installer writes to ~/.agents/skills, so exclude the package
            # copies and keep the user-level ones.
            *(
                [
                    {
                        "source": "npm:context-mode",
                        "skills": [
                            "-pi/skills/ctx-doctor",
                            "-pi/skills/ctx-stats",
                            "-pi/skills/ctx-upgrade",
                        ],
                    }
                ]
                if os.environ.get("DOTFILES_RUN_CONTEXT_MODE_SETUP", "0") == "1"
                else []
            ),
        ],
        "skills": ["~/.pi/agent/skills", ".pi/skills"],
        # pi-mcp-adapter owns /mcp; its opt-out of the built-in MCP extension
        # must survive every settings regeneration.
        "extensions": [".pi/extensions", "-builtin:mcp"],
        "subagents": {"defaultModel": default, "agentOverrides": {}},
    }
    # Pin each built-in's model via agentOverrides. The built-ins have no
    # `model` in frontmatter, so without this they inherit only
    # subagents.defaultModel. Model-only: each built-in keeps its native
    # thinking level. Roles with no built-in (designer, council) are skipped.
    for role, builtin in ROLE_TO_BUILTIN.items():
        if role not in role_models:
            continue
        # Unresolvable role models (e.g. _local placeholders on a machine with
        # no local daemon) must not become agent overrides: a None model would
        # crash provider parsing later and pin the built-in to nothing.
        if not role_models[role]:
            continue
        override = {"model": role_models[role]}
        role_config = roles.get(role, {})
        if isinstance(role_config, dict) and role_config.get("variant"):
            override["thinking"] = role_config["variant"]
        settings["subagents"]["agentOverrides"][builtin] = override
    providers = {}
    local_base = args.ollama_base_url or get_ollama_local_base_url()
    providers["ollama"] = {
        "baseUrl": local_base,
        "api": "openai-completions",
        "apiKey": "ollama",
        "models": [model_entry(x, local=True) for x in ollama_ids],
    }
    for provider, model_ids in local_engine_ids.items():
        provider_config = build_local_provider(provider, model_ids)
        if provider_config:
            providers[provider] = provider_config
    if cloud and not pi_litellm_proxy:
        providers["ollama-cloud"] = {
            "baseUrl": BASE_URLS["ollama-cloud"],
            "api": "openai-completions",
            "apiKey": "$OLLAMA_API_KEY",
            "models": [model_entry(model_id) for model_id in cloud],
        }
    providers["meridian"] = {
        "baseUrl": get_meridian_base_url(),
        "api": "openai-responses",
        "apiKey": "$MERIDIAN_API_KEY",
        "models": [],
    }
    providers["openai"] = {
        "baseUrl": BASE_URLS["openai"],
        "api": "openai-completions",
        "apiKey": "$OPENAI_API_KEY",
        "models": [],
    }
    skipped_providers = []
    skipped_provider_names = []
    emitted_providers = []
    optional_routes = selected_optional_providers(os.environ, preset=preset)
    for provider, endpoint in PROVIDER_ENDPOINTS.items():
        if provider in OPTIONAL_INFERENCE_PROVIDERS and (
            provider not in optional_routes or pi_litellm_proxy
        ):
            continue
        if pi_litellm_proxy and provider in ("google", "openrouter"):
            continue
        # Registry entries without an "api"/"allowlist" pair (litellm-only
        # catalogue providers like cerebras/cohere/huggingface) have no pi
        # client wiring — skip them instead of KeyError-ing.
        if "api" not in endpoint or "allowlist" not in endpoint:
            continue
        key_env = endpoint["apiKeyEnv"]
        if not os.environ.get(key_env, "").strip():
            skipped_providers.append(f"{provider} ({key_env})")
            skipped_provider_names.append(provider)
            continue
        providers[provider] = {
            "baseUrl": provider_base_url(provider, os.environ),
            "api": endpoint["api"],
            "apiKey": f"${key_env}",
            "models": [
                model_entry(model_id)
                for model_id in provider_models(provider, os.environ)
            ],
        }
        emitted_providers.append(provider)
    if emitted_providers:
        logger.info(
            "Providers emitted with configured API keys: %s",
            ", ".join(emitted_providers),
        )
    if skipped_providers:
        logger.warning(
            "Providers skipped because API keys are unavailable: %s",
            ", ".join(skipped_providers),
        )
    if pi_litellm_proxy:
        if not gateway_models:
            raise RuntimeError(
                "Pi LiteLLM mode has no resolvable canonical model aliases"
            )
        entries = []
        bare_local_models = bare_local_gateway_models(gateway_models)
        for identity in sorted(gateway_models):
            entry = gateway_model_entry(identity, bare_local_models)
            if identity.startswith("google/models/"):
                entry["compat"] = {"supportsStore": False}
            entries.append(entry)
        # The key indirection only needs some valid canonical identity; the
        # seeded set may include bare local engine names which resolve_alias
        # rejects, so pick the first entry with a provider/model shape.
        key_identity = next(
            (identity for identity in sorted(gateway_models) if "/" in identity),
            "ollama/no-model-available",
        )
        key_indirection = resolve_alias(
            key_identity,
            True,
            client_key=f"!cat {shlex.quote(str(proxy_key_path.resolve()))}",
            gateway_url=f"http://127.0.0.1:{os.environ.get('LITELLM_PORT', '4000')}/v1",
        )
        providers["litellm"] = {
            "baseUrl": f"http://127.0.0.1:{os.environ.get('LITELLM_PORT', '4000')}/v1",
            "api": "openai-completions",
            "apiKey": key_indirection["api_key"],
            "models": entries,
        }
    skipped_role_overrides = {}
    builtin_roles = {builtin: role for role, builtin in ROLE_TO_BUILTIN.items()}
    for builtin, override in list(settings["subagents"]["agentOverrides"].items()):
        model_ref = override.get("model") or ""
        provider = model_ref.split("/", 1)[0] if "/" in model_ref else ""
        if provider in skipped_provider_names:
            skipped_role_overrides.setdefault(provider, []).append(
                builtin_roles.get(builtin, builtin)
            )
            del settings["subagents"]["agentOverrides"][builtin]
    if skipped_role_overrides:
        logger.warning(
            "Omitted Pi agent overrides for unavailable providers: %s",
            "; ".join(
                f"{provider} ({', '.join(sorted(roles))})"
                for provider, roles in sorted(skipped_role_overrides.items())
            ),
        )
    default_provider = default.split("/", 1)[0] if "/" in default else ""
    if default_provider in skipped_provider_names:
        available_model = next(
            (
                f"{provider}/{entry['id']}"
                for provider, provider_config in providers.items()
                for entry in provider_config.get("models", [])
                if entry.get("id")
            ),
            "",
        )
        default = available_model or "ollama/no-model-available"
        settings["defaultProvider"], _, settings["defaultModel"] = default.partition(
            "/"
        )
        settings["subagents"]["defaultModel"] = default
    explicit_default = os.environ.get("DOTFILES_PI_DEFAULT_MODEL", "").strip()
    if explicit_default:
        provider, separator, model_id = explicit_default.partition("/")
        if (
            not separator
            or not provider
            or not model_id
            or not any(
                entry.get("id") == model_id
                for entry in providers.get(provider, {}).get("models", [])
            )
        ):
            raise ValueError(
                "DOTFILES_PI_DEFAULT_MODEL must name an emitted provider/model"
            )
        settings["defaultProvider"] = provider
        settings["defaultModel"] = model_id
    elif pi_litellm_proxy:
        litellm_models = providers.get("litellm", {}).get("models", [])
        preferred = preferred_gateway_default(default, litellm_models)
        if preferred and settings["defaultProvider"] == "litellm":
            settings["defaultProvider"] = "litellm"
            settings["defaultModel"] = preferred
        elif preferred is None and default.removeprefix("litellm/").startswith(
            ("omlx/", "ollama/")
        ):
            # A resolved local non-chat/cloud alias must not remain Pi's chat
            # default merely because there was no eligible fallback.
            raise RuntimeError(
                "Pi resolved local default has no eligible gateway chat alias"
            )
    if not pi_litellm_proxy:
        direct_refs = set()
        for override in settings["subagents"]["agentOverrides"].values():
            ref = override.get("model") if isinstance(override, dict) else None
            if isinstance(ref, str) and model_ref_is_nonstandard(ref):
                direct_refs.add(ref)
        default_ref = f"{settings['defaultProvider']}/{settings['defaultModel']}"
        if model_ref_is_nonstandard(default_ref):
            direct_refs.add(default_ref)
        missing_direct_refs = []
        for ref in sorted(direct_refs):
            provider, _, model_id = ref.partition("/")
            emitted = providers.get(provider, {}).get("models", [])
            if not any(
                isinstance(entry, dict) and entry.get("id") == model_id
                for entry in emitted
            ):
                missing_direct_refs.append(ref)
        if missing_direct_refs:
            raise RuntimeError(
                "Pi would reference policy-gated model(s) "
                f"{', '.join(missing_direct_refs)}, but the emitted provider "
                "inventory does not advertise them; configure the matching provider "
                "credentials and --allow-nonstandard-data-policy-models"
            )
    auth = {
        "anthropic": {"type": "api_key", "key": "$ANTHROPIC_API_KEY"},
        "openai": {"type": "api_key", "key": "$OPENAI_API_KEY"},
    }
    for provider, endpoint in PROVIDER_ENDPOINTS.items():
        if not (pi_litellm_proxy and provider in ("google", "openrouter")):
            auth[provider] = {"type": "api_key", "key": f"${endpoint['apiKeyEnv']}"}
    if pi_litellm_proxy:
        # Pi prefers the static auth entry in auth.json over a provider's
        # apiKey from models.json; when LITELLM_PI_KEY is not exported to the
        # Pi process the litellm entry would stay unresolved while Pi still
        # sends the stale stored credential. models.json already supplies the
        # gateway key for the litellm provider, so emit no conflicting auth
        # entry at all.
        auth = {}
    # Derive enabledModels from actual provider model IDs instead of hardcoding
    # patterns that may not match any available model in a local-solo tier.
    all_model_ids = [
        (provider, entry["id"])
        for provider, config in providers.items()
        for entry in config.get("models", [])
    ]
    # Build glob patterns from model family prefixes.
    # - Cloud models (name:tag:cloud) → glob on the name prefix (e.g. "glm-*")
    # - Local Ollama models (name:tag) → include the full ID (tags aren't globbable)
    # - API models (family-variant) → glob on the family prefix (e.g. "claude-*")
    prefixes: set[str] = set()
    for provider, mid in all_model_ids:
        if pi_litellm_proxy:
            prefixes.add(f"{provider}/{mid}")
            continue
        if mid.startswith(("google/models/", "openrouter/")):
            prefixes.add(f"litellm/{mid}")
            continue
        if CLOUD_TAG in mid:
            # Strip ":cloud" suffix, then glob on the family prefix
            base = mid.replace(CLOUD_TAG, "")
            parts = base.split("-", 1)
            if len(parts) == 2:
                prefixes.add(f"{parts[0]}-*")
            else:
                prefixes.add(base)
        elif ":" in mid:
            # Local Ollama model — include the full ID
            prefixes.add(mid.rsplit("/", 1)[-1])
        else:
            parts = mid.split("-", 1)
            if len(parts) == 2:
                prefixes.add(f"{parts[0]}-*")
    if default_model:
        prefixes.add(default_model)
    settings["enabledModels"] = sorted(prefixes)
    # Preserve any user-added agentOverrides we do not manage (e.g. a custom
    # agent the user added by hand). Mapped built-ins are (re)set from the
    # preset above; everything else is carried over so it survives
    # a regenerate. Legacy entries written by pre-ROLE_TO_BUILTIN versions
    # (string-form overrides keyed by preset role name, e.g.
    # "orchestrator": "ollama/old-model") are dropped: role names are now
    # system-owned (pinned via builtins or falling through to
    # subagents.defaultModel), so carrying them over would pin roles to
    # models that may no longer exist locally.
    # A previous generator pinned reviewer from observer, but settings.json
    # has no provenance for individual overrides. Preserve existing reviewer
    # entries rather than silently erasing potentially user-owned preferences.
    # Fresh settings omit reviewer and inherit subagents.defaultModel.
    # A source role named reviewer has no mapped Pi built-in. Exclude it from
    # generator ownership so explicit unsupported role selections cannot
    # erase a user-authored agentOverrides.reviewer entry.
    managed = set(ROLE_TO_BUILTIN.values()) | (set(role_models) - {"reviewer"})
    old_overrides = previous.get("subagents", {}).get("agentOverrides", {})
    for name, val in old_overrides.items():
        if name not in managed:
            settings["subagents"]["agentOverrides"][name] = val
    if preset in DYNAMIC_FREE_PRESETS:
        settings = {**previous, **settings}
    apply_preserved_preferences(settings, previous)
    settings["theme"] = os.environ.get("PI_THEME", "").strip() or previous.get(
        "theme", "light/dark"
    )

    files = {
        out / "settings.json": settings,
        out / "models.json": {"providers": providers},
        out / "auth.json": auth,
    }
    try:
        current_snapshot = _settings_snapshot(prev_settings)
    except OSError:
        logger.critical(
            "Cannot verify Pi settings before writing; refusing generated writes"
        )
        return 1
    if current_snapshot != settings_snapshot:
        logger.critical(
            "Pi settings changed during configuration; refusing generated writes: %s",
            prev_settings,
        )
        return 1
    for path, content in files.items():
        text = (
            content
            if isinstance(content, str)
            else json.dumps(content, indent=2) + "\n"
        )
        if args.dry_run:
            logger.info("Would write %s", path)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and not args.no_backup:
            backup_file(str(path), enabled=True)
        write_text_file(str(path), text, backup=False)
    # Remove the stub agents/<role>.md (and .bak) files a previous run
    # generated; they shadow the pi-subagents built-ins by name, so a
    # leftover stub would override the real built-in. Only files bearing
    # the generation marker are touched, so a genuine user agent is left alone.
    _cleanup_generated_agents(out, roles, args.dry_run)
    seed_plugin_configs(dry_run=args.dry_run, mode=args.mode)
    # Ensure all referenced packages are installed (idempotent).
    _ensure_packages(settings["packages"], args.dry_run, args.mode)
    logger.info("Pi configured: %s (preset=%s)", out, preset)


if __name__ == "__main__":
    sys.exit(main() or 0)
