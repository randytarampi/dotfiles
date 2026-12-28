#!/usr/bin/env python3
"""Verify that generated config files exist for enabled features.

Read-only drift check. For each DOTFILES_RUN_*_SETUP gate that is enabled,
verifies that the expected generated output files exist.

Exit codes:
  0 — all enabled features have their output files
  1 — one or more enabled features are missing output files
"""

import os
import sys
import importlib.util
import json
import math
import platform
import re
import shutil
import subprocess
import plistlib
import shlex
import time
from pathlib import Path
from typing import Optional


def check_caddy_brew_agent(plist_path, runner, *, is_darwin=None, uid=None):
    """Report whether the competing Homebrew Caddy user agent is present or loaded."""
    if is_darwin is None:
        is_darwin = sys.platform == "darwin"
    if not is_darwin:
        print("  ⊘ Homebrew Caddy LaunchAgent check (non-darwin, skipped)")
        return False

    loaded = False
    if uid is None:
        uid = os.getuid()
    try:
        loaded = (
            runner(["launchctl", "print", f"gui/{uid}/sh.brew.caddy"]).returncode == 0
        )
    except OSError:
        pass

    if plist_path.exists() or loaded:
        print(
            "  ✗ Homebrew Caddy LaunchAgent conflicts with the root Caddy admin API on 127.0.0.1:2019; Homebrew points at $(brew --prefix)/etc/Caddyfile, which this repo never writes. Remediate with user-level `brew services stop caddy` (no sudo)."
        )
        return False
    print("  ✓ Homebrew Caddy LaunchAgent absent (no admin API 2019 conflict)")
    return True


sys.path.insert(0, str(Path(__file__).with_name("lib")))
from litellm_routing import routing_config_text_is_safe
from constants import get_litellm_oauth_gate, get_litellm_proxy_mode
from litellm_aliases import resolve_canonical_identity
from model_catalogues import _configured_litellm_port
import litellm_config
from litellm_config import APP_KEYS
import tier_coverage
import opencode_web
import opencode_host
from meridian_path import meridian_v2_qualification

HOME = Path.home()
OMLX_AUDIO_UPLOAD_SIZE_PATTERN = re.compile(
    r"^\d+(?:\.\d+)?(?:KB|MB|GB)$", re.IGNORECASE
)
CORTEX_HOME = Path(
    os.environ.get("SNOWFLAKE_HOME", str(HOME / ".snowflake")).strip()
).expanduser()


def get_brew_prefix() -> Optional[Path]:
    try:
        result = subprocess.run(
            ["brew", "--prefix"], capture_output=True, text=True, check=True
        )
        prefix = result.stdout.strip()
        if prefix:
            return Path(prefix)
    except Exception:
        pass
    for prefix in ["/opt/homebrew", "/usr/local"]:
        if Path(prefix).exists():
            return Path(prefix)
    return None


BREW_PREFIX = get_brew_prefix()
CADDY_CHECK_PATHS = (
    [BREW_PREFIX / "etc/caddy/Caddyfile"]
    if sys.platform == "darwin" and BREW_PREFIX
    else [Path("/etc/caddy/Caddyfile")] if sys.platform != "darwin" else []
)


def get_backup_timer_repo_paths(local_checkout: Path) -> list[str]:
    """Return checkout paths that a deployed backup timer may legitimately use."""
    repo_paths: list[str] = []
    local_path = local_checkout.expanduser()
    if local_path.is_absolute():
        try:
            repo_paths.append(str(local_path.resolve(strict=True)))
        except OSError:
            pass

    chezmoi_bin = shutil.which("chezmoi")
    if chezmoi_bin:
        try:
            # Fixed-argument invocation of a resolved binary with no
            # operator-controlled input — B603/B607 do not apply.
            probe = subprocess.run(  # nosec B603, B607
                [chezmoi_bin, "source-path"],
                capture_output=True,
                text=True,
            )
            source_path = probe.stdout.strip()
            if probe.returncode == 0 and source_path:
                source = Path(source_path).expanduser()
                if source.is_absolute() and source.exists():
                    repo_paths.append(str(source.resolve(strict=True)))
        except (OSError, subprocess.SubprocessError, ValueError):
            pass

    try:
        git_bin = shutil.which("git")
        if not git_bin:
            return list(dict.fromkeys(repo_paths))
        worktrees = subprocess.run(
            [
                git_bin,
                "-C",
                str(local_path),
                "worktree",
                "list",
                "--porcelain",
            ],
            capture_output=True,
            text=True,
        )  # nosec B603 - git_bin and all arguments above are repository-controlled.
    except (OSError, subprocess.SubprocessError):
        worktrees = None

    if worktrees is not None and worktrees.returncode == 0:
        for record in worktrees.stdout.split("\n\n"):
            lines = record.splitlines()
            if any(
                line == "prunable" or line.startswith("prunable ") for line in lines
            ):
                continue
            worktree_line = next(
                (line for line in lines if line.startswith("worktree ")), None
            )
            if worktree_line is None:
                continue
            worktree = worktree_line.removeprefix("worktree ").strip()
            if not worktree or "\x00" in worktree:
                continue
            path = Path(worktree).expanduser()
            if path.is_absolute() and path.exists():
                try:
                    repo_paths.append(str(path.resolve(strict=True)))
                except OSError:
                    continue

    return list(dict.fromkeys(repo_paths))


def backup_timer_repo_path_is_allowed(
    program_arguments: list[str], repo_paths: list[str]
) -> bool:
    """Check the exact ``make -C`` operand against known repository paths."""
    command_path = None
    token_sequences = [program_arguments]
    while token_sequences and command_path is None:
        tokens = token_sequences.pop()
        for index, argument in enumerate(tokens[:-2]):
            if Path(argument).name == "make" and tokens[index + 1] == "-C":
                command_path = Path(tokens[index + 2]).expanduser()
                break
        for index, argument in enumerate(tokens[:-1]):
            if argument != "-c":
                continue
            try:
                token_sequences.append(shlex.split(tokens[index + 1]))
            except ValueError:
                return False
    if command_path is None or not command_path.is_absolute():
        return False
    try:
        normalized_command_path = command_path.resolve(strict=True)
        allowed_paths = {
            Path(path).expanduser().resolve(strict=True) for path in repo_paths
        }
    except OSError:
        return False
    return normalized_command_path in allowed_paths


def validate_caddy_auth_conf(path: Path) -> tuple[bool, int]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return False, 0

    seen: set[tuple[str, str]] = set()
    valid_entries = 0
    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue

        user, password_hash = line.split(":", 1)
        user = user.strip()
        password_hash = password_hash.strip()
        if not user or not password_hash:
            continue

        entry = (user, password_hash)
        if entry in seen:
            continue
        seen.add(entry)
        valid_entries += 1

    return valid_entries > 0, valid_entries


def validate_caddyfile(path: Path) -> tuple[Optional[bool], str]:
    """Validate an existing Caddyfile when the Caddy binary is available.

    Uses `caddy adapt`: it runs the full parser and config builder without
    provisioning runtime state. `caddy validate` additionally loads TLS
    automation material, which a root-owned Caddy service keeps unreadable
    for the user running this doctor, so it fails closed without evidence of
    a config problem.
    """
    caddy = shutil.which("caddy")
    if not caddy or not path.is_file():
        return None, ""
    try:
        result = subprocess.run(  # nosec B603 - caddy is PATH-resolved; fixed arguments, no operator input.
            [caddy, "adapt", "--config", str(path), "--pretty"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as error:
        return False, str(error)
    output = (result.stdout + result.stderr).strip()
    return result.returncode == 0, output[-2000:]


def validate_litellm_routing_text(config_text: str, port: int = 4000) -> bool:
    """Return false when LiteLLM config points at its own port or a retired Mozart alias."""
    return routing_config_text_is_safe(config_text, port=port)


LITELLM_NOTES_PATH = HOME / ".local/share/litellm/last_generation_notes.json"


def litellm_oauth_readiness(environ=None):
    """Return weak OAuth cache candidates; cache presence is not auth proof."""
    environ = os.environ if environ is None else environ
    rows = []
    oauth_enabled = get_litellm_oauth_gate(environ)
    for provider in ("github_copilot", "chatgpt"):
        if not oauth_enabled:
            rows.append(
                (
                    provider,
                    "WITHHELD",
                    "DOTFILES_LITELLM_OAUTH_PROVIDERS=0; enable only where proxy device-flow pauses are acceptable",
                )
            )
            continue
        expiry = litellm_config.oauth_cache_expiry(provider, environ)
        if expiry is None:
            rows.append(
                (
                    provider,
                    "UNKNOWN",
                    f"cache absent/expired — run litellm-oauth.py --provider {provider}",
                )
            )
        else:
            date = (
                __import__("datetime")
                .datetime.fromtimestamp(expiry)
                .astimezone()
                .strftime("%Y-%m-%d %H:%M:%S %Z")
            )
            warning = (
                " — re-run bootstrap within 24 hours"
                if expiry < time.time() + 86400
                else ""
            )
            rows.append(
                (
                    provider,
                    "MATCH-candidate",
                    f"token cache present, expires {date}{warning}",
                )
            )
    if environ.get("OPENAI_API_KEY", "").strip():
        rows.append(("openai", "DIRECT-openai", "OPENAI_API_KEY configured"))
    elif oauth_enabled and litellm_config.oauth_cache_expiry("chatgpt", environ):
        verified = litellm_config.chatgpt_verified_openai_models(environ)
        if verified:
            rows.append(
                (
                    "openai",
                    "SUBSCRIPTION-chatgpt",
                    f"{len(verified)} verified model ID(s)",
                )
            )
        else:
            rows.append(
                ("openai", "UNKNOWN", "no verified ChatGPT subscription model IDs")
            )
    elif not oauth_enabled:
        rows.append(
            (
                "openai",
                "WITHHELD",
                "DOTFILES_LITELLM_OAUTH_PROVIDERS=0; set OPENAI_API_KEY or bootstrap ChatGPT models",
            )
        )
    else:
        rows.append(
            ("openai", "UNKNOWN", "OPENAI_API_KEY unset; ChatGPT cache unavailable")
        )
    return rows


def litellm_coverage_warnings(path=None):
    """Read persisted generation notes; never discover models during doctor."""
    try:
        notes = json.loads(Path(path or LITELLM_NOTES_PATH).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(notes, list) or any(not isinstance(note, str) for note in notes):
        return []
    return [f"LiteLLM coverage: {note}" for note in notes]


def validate_litellm_service_env(
    litellm_env_values: dict,
    config_text: str,
    expected_litellm_port: str = "4000",
) -> list:
    """Validate the LiteLLM service env against config refs and policy.

    Returns human-readable problem strings (after the two-space/symbol
    prefix shape used by check output); empty list means the artifact set
    is valid. Core entries are required; the per-app virtual keys
    (APP_KEYS) may be absent on fresh installs before the first
    provisioning run, optional synced passthroughs (SSL_CERT_FILE) may be
    absent or present, and unexpected extras always fail.
    """
    problems = []
    try:
        routing_port = int(expected_litellm_port)
    except ValueError:
        routing_port = 4000
    if not validate_litellm_routing_text(config_text, routing_port):
        problems.append("LiteLLM config: Mozart-alias/self-routing loop detected")
    refs = set(re.findall(r"os\.environ/([A-Z][A-Z0-9_]*)", config_text))
    core_env = {
        "LITELLM_MASTER_KEY",
        "LITELLM_PORT",
        "DISABLE_ADMIN_UI",
        "LITELLM_LOCAL_MODEL_COST_MAP",
        "DEFAULT_MAX_LRU_CACHE_SIZE",
    }
    # Per-app virtual keys provisioned by configure-litellm.py are allowed
    # to be absent (fresh installs before the first provisioning run) but
    # never allow unexpected extras.
    oauth_cache_env = {
        "CHATGPT_TOKEN_DIR",
        "CHATGPT_AUTH_FILE",
        "GITHUB_COPILOT_TOKEN_DIR",
        "GITHUB_COPILOT_ACCESS_TOKEN_FILE",
        "GITHUB_COPILOT_API_KEY_FILE",
    }
    # Optional passthroughs synced from ~/.env by litellm_service_env_sync:
    # SSL_CERT_FILE carries corporate TLS trust (e.g. Cloudflare WARP).
    optional_env = {"SSL_CERT_FILE"}
    expected_env = (
        core_env | set(APP_KEYS.values()) | refs | oauth_cache_env | optional_env
    )
    unexpected_env = set(litellm_env_values) - expected_env
    missing_required = ((core_env - {"DEFAULT_MAX_LRU_CACHE_SIZE"}) | refs) - set(
        litellm_env_values
    )
    if unexpected_env:
        problems.append(
            "LiteLLM service env: unexpected entries: "
            + ", ".join(sorted(unexpected_env))
        )
    if missing_required:
        problems.append(
            "LiteLLM service env: missing required entries: "
            + ", ".join(sorted(missing_required))
        )
    if "DATABASE_URL" not in litellm_env_values:
        problems.append("LiteLLM service env: DATABASE_URL is required")
    master_key = litellm_env_values.get("LITELLM_MASTER_KEY", "")
    if not master_key.startswith("sk-") or len(master_key) < 16:
        problems.append("LiteLLM service env: invalid master-key shape")
    if litellm_env_values.get("LITELLM_PORT") != expected_litellm_port:
        problems.append("LiteLLM service env: LITELLM_PORT drift")
    api_key_lines = [
        line.strip()
        for line in config_text.splitlines()
        if line.strip().startswith("api_key:")
    ]
    if any(
        not (
            line.split(":", 1)[1].strip().startswith("os.environ/")
            or line.split(":", 1)[1].strip() == "none"
        )
        for line in api_key_lines
    ):
        problems.append("LiteLLM config: inline api_key detected")
    if (
        "telemetry: false" not in config_text
        or "master_key: os.environ/LITELLM_MASTER_KEY" not in config_text
        or "database_url: os.environ/DATABASE_URL" not in config_text
    ):
        problems.append("LiteLLM config: telemetry/master-key policy mismatch")
    return problems


def litellm_client_gate_errors(environ=None, home=None, slim_registry=None):
    """Validate gateway-only mode prerequisites and canonical alias coverage."""
    environ = os.environ if environ is None else environ
    try:
        proxy_mode = get_litellm_proxy_mode(environ)
    except ValueError as error:
        return [str(error)]
    root = Path(home or environ.get("HOME", HOME)).expanduser()
    if not proxy_mode:
        return _direct_mode_routing_errors(root)
    if environ.get("DOTFILES_RUN_LITELLM_SETUP", "0") != "1":
        return ["DOTFILES_USE_LITELLM_PROXY=1 requires DOTFILES_RUN_LITELLM_SETUP=1"]
    errors = []
    for client in APP_KEYS:
        if client == "paseo":
            row = next(
                row for row in litellm_config.CLIENT_REGISTRY if row["client"] == client
            )
            if not all(
                environ.get(gate.split("=", 1)[0], "0") == gate.split("=", 1)[1]
                for gate in row["setup_gates"]
            ):
                continue
            if shutil.which("paseo") is None:
                errors.append("LiteLLM proxy mode requires installed Paseo CLI: paseo")
                continue
        if client == "paseo":
            row = next(
                row for row in litellm_config.CLIENT_REGISTRY if row["client"] == client
            )
            if not all(
                environ.get(gate.split("=", 1)[0], "0") == gate.split("=", 1)[1]
                for gate in row["setup_gates"]
            ):
                continue
        if client in litellm_config.IDE_APP_BUNDLES:
            row = next(
                row for row in litellm_config.CLIENT_REGISTRY if row["client"] == client
            )
            if not all(
                environ.get(gate.split("=", 1)[0], "0") == gate.split("=", 1)[1]
                for gate in row["setup_gates"]
            ):
                continue
            if not litellm_config.ide_app_installed(
                client, (Path("/Applications"), root / "Applications")
            ):
                continue
        key_path = root / ".local/share/litellm/clients" / f"{client}.key"
        if key_path.is_symlink() or not key_path.is_file():
            errors.append(f"LiteLLM proxy mode requires client key file: {key_path}")
    config_path = root / ".local/share/litellm/config.yaml"
    if not config_path.is_file():
        errors.append(f"LiteLLM proxy mode requires gateway config: {config_path}")
        return errors
    aliases = set()
    for line in config_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("- "):
            stripped = stripped[2:].lstrip()
        if not stripped.startswith("model_name:"):
            continue
        value = stripped.split(":", 1)[1].strip()
        try:
            alias = json.loads(value) if value.startswith('"') else value.strip("'")
        except json.JSONDecodeError:
            continue
        if isinstance(alias, str):
            aliases.add(alias)
    canonical_refs = (
        litellm_config._collect_model_refs(slim_registry)
        if isinstance(slim_registry, dict)
        else litellm_config._registry_model_refs()
    )
    for canonical in canonical_refs:
        transport = f"litellm/{canonical}"
        resolved = resolve_canonical_identity(transport, True)
        if canonical.startswith("openai/"):
            model_id = canonical.split("/", 1)[1]
            direct_covered = (
                bool(environ.get("OPENAI_API_KEY", "").strip()) and canonical in aliases
            )
            subscription_covered = (
                get_litellm_oauth_gate(environ)
                and litellm_config.oauth_cache_expiry("chatgpt", environ) is not None
                and model_id in litellm_config.chatgpt_verified_openai_models(environ)
                and canonical in aliases
            )
            if direct_covered or subscription_covered:
                continue
            errors.append(
                f"LiteLLM proxy mode cannot resolve canonical alias: {canonical}; set OPENAI_API_KEY or run litellm-oauth.py --provider chatgpt"
            )
            continue
        if resolved != canonical or canonical not in aliases:
            errors.append(
                f"LiteLLM proxy mode cannot resolve canonical alias: {canonical}"
            )
    return errors


def _direct_mode_routing_errors(home):
    """Reject generated OpenCode/Pi configs that retain gateway rewrites."""
    errors = []
    candidates = (
        home / ".config/opencode/opencode.json",
        home / ".pi/agent/models.json",
        home / "pi-agent/models.json",
    )
    for path in candidates:
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            errors.append(f"Direct mode config root must be an object: {path}")
            continue
        providers = data.get("providers", data.get("provider", {}))
        if isinstance(providers, dict) and "litellm" in providers:
            errors.append(f"Direct mode has a LiteLLM provider in {path}")
        values = []

        def collect(value):
            if isinstance(value, dict):
                for child in value.values():
                    collect(child)
            elif isinstance(value, list):
                for child in value:
                    collect(child)
            elif isinstance(value, str):
                values.append(value)

        collect(data)
        if any(value.startswith("litellm/") for value in values):
            errors.append(f"Direct mode has LiteLLM transport references in {path}")
        gateway_port = _configured_litellm_port() or 4000
        gateway_origins = (
            f"http://127.0.0.1:{gateway_port}",
            f"http://localhost:{gateway_port}",
            f"https://127.0.0.1:{gateway_port}",
            f"https://localhost:{gateway_port}",
        )
        if any(
            value == origin
            or value.startswith((f"{origin}/", f"{origin}?", f"{origin}:"))
            for value in values
            for origin in gateway_origins
        ):
            errors.append(
                f"Direct mode has a gateway endpoint on port {gateway_port} in {path}"
            )
    return errors


def litellm_ui_contradiction_errors(environ=None):
    """Return an error when the UI is both disabled and exposed.

    The Caddy UI site (DOTFILES_LITELLM_UI_EXPOSED=1) is only useful when
    the proxy serves /ui — i.e. when LITELLM_DISABLE_ADMIN_UI does not
    disable the Admin UI. Only reports when
    the main LiteLLM gate is on.
    """
    environ = environ or os.environ
    if environ.get("DOTFILES_RUN_LITELLM_SETUP", "0") != "1":
        return []
    if environ.get("DOTFILES_LITELLM_UI_EXPOSED", "") != "1":
        return []
    override = environ.get("LITELLM_DISABLE_ADMIN_UI", "").strip().lower()
    effective_disabled = override or "True"
    if effective_disabled.lower() in {"true", "1", "yes"}:
        return [
            "LiteLLM Admin UI is disabled while DOTFILES_LITELLM_UI_EXPOSED=1; "
            "set LITELLM_DISABLE_ADMIN_UI=False to serve the UI, or unset "
            "DOTFILES_LITELLM_UI_EXPOSED"
        ]
    return []


def litellm_tier_coverage_errors(environ=None):
    """Report Slim registry selections the deployed gateway inventory cannot serve.

    Mirrors apply_litellm_slim_gate via scripts/lib/tier_coverage.py so the
    doctor's row and a deploy-time gateway-only failure cannot disagree.
    UNKNOWN inventory (no generated opencode.json provider.litellm block,
    e.g. direct mode or not yet generated) is a non-blocking notice, never an
    error — matching the repository's UNKNOWN discipline.
    """
    environ = os.environ if environ is None else environ
    try:
        proxy_mode = get_litellm_proxy_mode(environ)
    except ValueError as error:
        return [str(error)], []
    if not proxy_mode:
        return [], []
    if environ.get("DOTFILES_RUN_LITELLM_SETUP", "0") != "1":
        return [], ["LiteLLM tier coverage (DOTFILES_RUN_LITELLM_SETUP=0)"]
    slim_path = Path(__file__).resolve().parent.parent / (
        "configs/opencode/oh-my-opencode-slim.json"
    )
    try:
        slim = json.loads(slim_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        return [f"LiteLLM tier coverage: slim registry unreadable: {error}"], []
    if not isinstance(slim, dict):
        return ["LiteLLM tier coverage: slim registry is not an object"], []
    home = Path(environ.get("HOME", HOME)).expanduser()
    installed_slim_path = home / ".config/opencode/oh-my-opencode-slim.json"
    try:
        installed_slim = json.loads(installed_slim_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        return [
            f"LiteLLM tier coverage: installed Slim projection unreadable: {error}"
        ], []
    if not isinstance(installed_slim, dict):
        return ["LiteLLM tier coverage: installed Slim projection is not an object"], []
    selected_preset = installed_slim.get("preset")
    presets = slim.get("presets")
    if (
        not isinstance(selected_preset, str)
        or not isinstance(presets, dict)
        or selected_preset not in presets
    ):
        return [
            "LiteLLM tier coverage: installed Slim projection selects an unknown preset"
        ], []
    if (
        not isinstance(installed_slim.get("presets"), dict)
        or selected_preset not in installed_slim["presets"]
    ):
        return [
            f"LiteLLM tier coverage: installed Slim projection omits selected preset {selected_preset!r}"
        ], []
    council_containers = [("root", installed_slim.get("council"))]
    installed_tiers = installed_slim.get("_tiers", {})
    if not isinstance(installed_tiers, dict):
        return ["LiteLLM tier coverage: installed _tiers is not an object"], []
    for name, tier in installed_tiers.items():
        if isinstance(tier, dict):
            council_containers.append((f"tier {name}", tier.get("council")))
    for label, council in council_containers:
        if council is None or isinstance(council, dict) and "model" in council:
            continue
        if not isinstance(council, dict) or not isinstance(
            council.get("presets"), dict
        ):
            return [f"LiteLLM tier coverage: {label} lacks council presets"], []
        council_default = council.get("default_preset")
        if council_default and (
            not isinstance(council_default, str)
            or council_default not in council["presets"]
        ):
            return [f"LiteLLM tier coverage: {label} has missing council default"], []
    inventory = tier_coverage.load_inventory_from_opencode_json(
        home / ".config/opencode/opencode.json"
    )
    if inventory is None:
        return [], ["LiteLLM tier coverage: gateway inventory unavailable (UNKNOWN)"]
    unserved = tier_coverage.unresolved_refs(installed_slim, inventory)
    if not unserved:
        return [], []
    shown = sorted(unserved, key=lambda item: item.location)[:8]
    suffix = " …" if len(unserved) > len(shown) else ""
    detail = ", ".join(f"{entry.location}: {entry.ref}" for entry in shown)
    return [
        f"LiteLLM tier coverage: {len(unserved)} installed Slim selection(s) "
        f"have no gateway alias: {detail}{suffix}"
    ], []


def omlx_turboquant_status(home=None, environ=None):
    """Return the doctor status row without conflating unavailable with empty."""
    from local_engines import iter_engine_models_strict

    environ = os.environ if environ is None else environ
    if environ.get("DOTFILES_RUN_OMLX_SETUP", "0") != "1":
        return "oMLX TurboQuant KV: skipped (DOTFILES_RUN_OMLX_SETUP=0)", None
    root = Path(home or environ.get("HOME", HOME)).expanduser()
    kv_type = (environ.get("OLLAMA_KV_CACHE_TYPE") or "").strip().lower()
    bit_map = {"q8_0": 8, "q4_0": 4}
    discovered = iter_engine_models_strict("omlx")
    if discovered is None:
        return "oMLX TurboQuant KV: discovery unavailable (UNKNOWN)", None
    ids = {
        model["name"]
        for model in discovered
        if isinstance(model, dict) and isinstance(model.get("name"), str)
    }
    try:
        data = json.loads(
            (root / ".omlx/model_settings.json").read_text(encoding="utf-8")
        )
    except (OSError, json.JSONDecodeError):
        data = {}
    profiles = data.get("models", {}) if isinstance(data, dict) else {}
    if kv_type not in bit_map:
        profile_count = sum(
            1 for model_id in ids if isinstance(profiles, dict) and model_id in profiles
        )
        return (
            "oMLX TurboQuant KV: no KV policy requested (KV type unset/f16); "
            f"{profile_count} profiles present",
            None,
        )
    applied = sum(
        1
        for model_id in ids
        if isinstance(profiles, dict)
        and isinstance(profiles.get(model_id), dict)
        and profiles[model_id].get("turboquant_kv_enabled") is True
        and profiles[model_id].get("turboquant_kv_bits") == bit_map[kv_type]
    )
    return (
        f"oMLX TurboQuant KV: applied {applied} of {len(ids)} discovered models",
        applied < len(ids),
    )


def litellm_venv_patch_status(home=None, environ=None):
    environ = os.environ if environ is None else environ
    if environ.get("DOTFILES_RUN_LITELLM_SETUP", "0") != "1":
        return []
    root = Path(home or environ.get("HOME", HOME)).expanduser() / ".local/share/litellm"
    matches = list(
        (root / "venv/lib").glob("python3*/site-packages/litellm/proxy/utils.py")
    )
    if not matches:
        return []
    source = matches[0].read_text(encoding="utf-8")
    function = re.search(r"^def _safe_get_model_info\s*\(.*:\s*$", source, re.M)
    guard = 'if isinstance(model, str) and model.startswith("huggingface/"):'
    begin = "# dotfiles listing-enrichment bypass: begin HF fast path"
    end = "# dotfiles listing-enrichment bypass: end HF fast path"
    function_end = function.end() if function else -1
    begin_pos = source.find(begin)
    guard_pos = source.find(guard)
    end_pos = source.find(end)
    if (
        all(position >= 0 for position in (function_end, begin_pos, guard_pos, end_pos))
        and function_end < begin_pos < guard_pos < end_pos
    ):
        return [
            "✓ LiteLLM venv listing bypass: applied (HF enrichment skipped for /v1/models)"
        ]
    return ["⚠ drift-report: run make deploy to apply the listing bypass"]


def litellm_cost_rates_status(home=None, environ=None, snapshot_path=None):
    """Report whether the installed cost map carries the checked-in rate snapshot."""
    environ = os.environ if environ is None else environ
    if environ.get("DOTFILES_RUN_LITELLM_SETUP", "0") != "1":
        return []
    root = Path(home or environ.get("HOME", HOME)).expanduser() / ".local/share/litellm"
    matches = list(
        (root / "venv/lib").glob(
            "python3*/site-packages/litellm/"
            "model_prices_and_context_window_backup.json"
        )
    )
    if not matches:
        return ["⚠ LiteLLM pricing probe: UNKNOWN (managed cost map is unavailable)"]
    repo_snapshot = (
        Path(__file__).resolve().parents[1] / "configs/litellm/model-rates.json"
    )
    runtime_snapshot = root / "model-rates.json"
    candidates = [snapshot_path] if snapshot_path else [runtime_snapshot, repo_snapshot]
    source_path = None
    models: dict = {}
    for candidate in candidates:
        try:
            loaded = json.loads(candidate.read_text(encoding="utf-8")).get("models", {})
        except (OSError, json.JSONDecodeError, AttributeError):
            continue
        if isinstance(loaded, dict) and loaded:
            source_path = candidate
            models = loaded
            break
    if source_path is None:
        return [
            "⚠ LiteLLM cost rates: no readable rates snapshot (%s or %s); pricing probe UNKNOWN"
            % (runtime_snapshot, repo_snapshot)
        ]
    try:
        installed = json.loads(matches[0].read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ["⚠ LiteLLM cost rates: installed cost map is unreadable"]
    if not isinstance(installed, dict):
        return ["⚠ LiteLLM cost rates: installed cost map has unexpected shape"]
    drift = sorted(
        model_id
        for model_id, entry in models.items()
        if isinstance(entry, dict)
        and (
            not isinstance(installed.get(model_id), dict)
            or any(
                installed[model_id].get(key) != value for key, value in entry.items()
            )
        )
    )
    if not drift:
        drift_status = (
            "✓ LiteLLM cost rates: installed map matches %s" % source_path.name
        )
    else:
        drift_status = (
            "⚠ LiteLLM cost rates: %d model(s) priced differently; run make deploy to merge %s (%s)"
            % (
                len(drift),
                source_path.name,
                ", ".join(drift[:4]) + (", …" if len(drift) > 4 else ""),
            )
        )

    venv_python = root / "venv/bin/python"
    if not venv_python.is_file():
        return [
            drift_status,
            "⚠ LiteLLM pricing probe: UNKNOWN (managed venv interpreter is unavailable)",
        ]

    # Limit the runtime probe to exact chatgpt wire IDs represented in both the
    # generated gateway config and the authoritative snapshot; never infer a
    # provider from a colliding bare model name.
    config_path = root / "config.yaml"
    try:
        config_text = config_path.read_text(encoding="utf-8")
    except OSError:
        return [
            drift_status,
            "⚠ LiteLLM pricing probe: UNKNOWN (generated config is unavailable)",
        ]
    configured_wires = set(
        re.findall(r'(?m)^\s*model:\s*["\']?(chatgpt/[^"\'\s]+)', config_text)
    )
    snapshot_wires = {
        model_id
        for model_id, entry in models.items()
        if isinstance(model_id, str)
        and model_id.startswith("chatgpt/")
        and isinstance(entry, dict)
    }
    missing_snapshot = sorted(configured_wires - snapshot_wires)[:5]
    if missing_snapshot:
        return [
            drift_status,
            "⚠ LiteLLM pricing probe: UNKNOWN (configured chatgpt wires missing from rates snapshot: %s)"
            % ", ".join(missing_snapshot),
        ]
    missing_installed = {
        wire
        for wire in (snapshot_wires & configured_wires) - set(installed)
        if isinstance(models[wire], dict)
        and models[wire].get("input_cost_per_token") is not None
        and models[wire].get("output_cost_per_token") is not None
    }
    if missing_installed:
        return [
            drift_status,
            "⚠ LiteLLM pricing probe: UNKNOWN (priced chatgpt wires missing from installed map: %s)"
            % ", ".join(sorted(missing_installed)[:5]),
        ]
    wire_ids = sorted(configured_wires)
    installed_models = set(installed)
    sample = [
        model_id
        for model_id in wire_ids
        if model_id in models and model_id in installed_models
    ][:5]
    if not sample:
        if configured_wires:
            return [
                drift_status,
                "⚠ LiteLLM pricing probe: UNKNOWN (configured chatgpt wires have no verified priced sample)",
            ]
        return [
            drift_status,
            "⚠ LiteLLM pricing probe: UNKNOWN (no exact priced chatgpt wire IDs to sample)",
        ]

    probe_code = r"""import json, sys
import litellm
from litellm.main import responses_api_bridge_check
rows = []
for wire in json.loads(sys.argv[1]):
    provider, bare = wire.split("/", 1)
    info = litellm.get_model_info(model=wire)
    prompt, completion = litellm.cost_per_token(
        model=wire, prompt_tokens=1, completion_tokens=1,
        custom_llm_provider=provider,
    )
    bridge_info, _ = responses_api_bridge_check(
        model=bare, custom_llm_provider=provider
    )
    map_entry = litellm.model_cost.get(wire) or {}
    rows.append({
        "wire": wire, "prompt": prompt, "completion": completion,
        "mode": info.get("mode"), "provider": info.get("litellm_provider"),
        "bridge_mode": bridge_info.get("mode"),
        "map_priced": all(
            map_entry.get(key) is not None
            for key in ("input_cost_per_token", "output_cost_per_token")
        ),
    })
print(json.dumps(rows, allow_nan=False))
"""
    try:
        # Fixed probe code and managed interpreter; wire IDs are JSON argv data.
        result = subprocess.run(  # nosec B603
            [str(venv_python), "-c", probe_code, json.dumps(sample)],
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
            env={
                "HOME": str(root.parents[2]),
                "PATH": "/usr/bin:/bin",
                "LITELLM_LOCAL_MODEL_COST_MAP": "True",
            },
        )
        rows = json.loads(result.stdout) if result.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        rows = None
    if (
        not isinstance(rows, list)
        or len(rows) != len(sample)
        or any(not isinstance(row, dict) for row in rows)
    ):
        return [
            drift_status,
            "⚠ LiteLLM pricing probe: UNKNOWN (managed runtime probe failed or timed out)",
        ]

    failures = []
    unknown = []
    unpriced = []
    observed_wires = [row.get("wire") for row in rows]
    if sorted(observed_wires) != sorted(sample):
        unknown.append("probe returned missing, duplicate or unexpected wire IDs")
    invalid_rows = False
    for row in rows:
        wire = row.get("wire")
        if not isinstance(wire, str) or wire not in sample:
            continue
        expected = models.get(wire)
        runtime = installed.get(wire)
        if not isinstance(expected, dict) or not isinstance(runtime, dict):
            unknown.append(wire)
            continue
        expected_values = [
            expected.get("input_cost_per_token"),
            expected.get("output_cost_per_token"),
        ]
        if any(
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value < 0
            for value in expected_values
        ):
            unknown.append(wire)
            invalid_rows = True
            continue
        if any(
            runtime.get(key) is None
            for key in ("input_cost_per_token", "output_cost_per_token")
        ):
            unknown.append(wire)
            continue
        for key, actual in (
            ("input_cost_per_token", row.get("prompt")),
            ("output_cost_per_token", row.get("completion")),
        ):
            rate = expected.get(key)
            if rate is None or actual is None:
                unknown.append(wire)
                break
            if (
                isinstance(rate, bool)
                or not isinstance(rate, (int, float))
                or not math.isfinite(rate)
                or rate < 0
                or isinstance(actual, bool)
                or not isinstance(actual, (int, float))
                or not math.isfinite(actual)
                or actual < 0
            ):
                unknown.append(wire)
                invalid_rows = True
                break
            if actual == 0 and row.get("map_priced") is False:
                # LiteLLM 1.115.1 ships chatgpt/* wires with no cost keys at
                # all, so the runtime prices them at zero even though the
                # checked-in snapshot still records API rates. That is an
                # explicit upstream pricing decision, not drift: record it as
                # a visible, non-blocking classification instead of a mismatch.
                unpriced.append(wire)
                break
            if abs(actual - rate) > max(1e-12, abs(rate) * 1e-6):
                failures.append(wire)
                break
        if wire.startswith("chatgpt/") and (
            expected.get("mode") != "responses"
            or expected.get("litellm_provider") != "chatgpt"
            or runtime.get("mode") != "responses"
            or runtime.get("litellm_provider") != "chatgpt"
            or row.get("mode") != "responses"
            or row.get("provider") != "chatgpt"
            or row.get("bridge_mode") != "responses"
        ):
            failures.append(wire)
    if invalid_rows:
        return [
            drift_status,
            "⚠ LiteLLM pricing probe: UNKNOWN for %s (invalid, non-finite or negative rate value)"
            % ", ".join(sorted(set(unknown))),
        ]
    if failures:
        return [
            drift_status,
            "⚠ LiteLLM pricing probe: mismatch for %s; run make deploy and inspect generated aliases/rates"
            % ", ".join(sorted(set(failures))),
        ]
    if unpriced:
        return [
            drift_status,
            "⚠ LiteLLM pricing probe: chatgpt wires unpriced upstream (runtime spend reports 0): %s"
            % ", ".join(sorted(set(unpriced))),
        ]
    if unknown:
        return [
            drift_status,
            "⚠ LiteLLM pricing probe: UNKNOWN for %s (missing or unpriced rate metadata)"
            % ", ".join(sorted(set(unknown))),
        ]
    return [
        drift_status,
        "✓ LiteLLM pricing probe: %d exact chatgpt wire model(s) verified with the managed runtime"
        % len(rows),
    ]


def litellm_pricing_status_blocks(statuses, home=None, environ=None):
    """Block configured ChatGPT pricing uncertainty, but not absent optional pricing."""
    environ = os.environ if environ is None else environ
    if environ.get("DOTFILES_RUN_LITELLM_SETUP", "0") != "1":
        return False
    root = Path(home or environ.get("HOME", HOME)).expanduser()
    try:
        config_text = (root / ".local/share/litellm/config.yaml").read_text(
            encoding="utf-8"
        )
    except OSError:
        return False
    configured_wires = re.findall(
        r'(?m)^\s*model:\s*["\']?(chatgpt/[^"\'\s]+)', config_text
    )
    if configured_wires:
        # Upstream's own pricing decision is not configuration drift: 1.115.1
        # ships chatgpt/* wires unpriced, so a zero runtime rate is reported as
        # a visible warning rather than a blocking mismatch.
        unpriced_upstream = "⚠ LiteLLM pricing probe: chatgpt wires unpriced upstream"
        return any(
            status.startswith(("⚠ LiteLLM cost rates:", "⚠ LiteLLM pricing probe:"))
            and not status.startswith(unpriced_upstream)
            for status in statuses
        )
    # This runtime probe is specific to ChatGPT wires. Other gateway
    # prerequisites are checked independently by the doctor.
    return False


# Gate → list of (description, file path) checks
CHECKS = [
    (
        "DOTFILES_RUN_OPENCODE_SETUP",
        "OpenCode config",
        [
            HOME / ".config/opencode/opencode.json",
            HOME / ".config/opencode/oh-my-opencode-slim.json",
        ],
    ),
    (
        "DOTFILES_RUN_MCP_SETUP",
        "MCP configs",
        [
            HOME / ".config/opencode/mcp",
            HOME / ".pi/agent/mcp-adapter.json",
        ],
    ),
    (
        "DOTFILES_RUN_PI_SETUP",
        "Pi config",
        [
            HOME / ".pi/agent/settings.json",
            HOME / ".pi/agent/models.json",
            HOME / ".pi/agent/auth.json",
        ],
    ),
    (
        "DOTFILES_RUN_CORTEX_SETUP",
        "Cortex config",
        [
            CORTEX_HOME / "cortex/settings.json",
            CORTEX_HOME / "cortex/permissions.json",
            CORTEX_HOME / "cortex/mcp.json",
        ],
    ),
    (
        "DOTFILES_RUN_AGENT_GUIDANCE_SETUP",
        "Agent guidance files",
        [
            HOME / "AGENTS.md",
            HOME / ".claude/CLAUDE.md",
            HOME / ".codex/AGENTS.md",
            HOME / ".cursor/AGENTS.md",
            HOME / ".config/opencode/AGENTS.md",
            HOME / ".gemini/GEMINI.md",
            HOME / ".junie/AGENTS.md",
            HOME / ".copilot/copilot-instructions.md",
            HOME / ".pi/agent/AGENTS.md",
            HOME / ".snowflake/cortex/AGENTS.md",
            HOME / "Documents/Cline/Rules/AGENTS.md",
        ],
    ),
    (
        "DOTFILES_RUN_CADDY_SETUP",
        "Caddy config",
        CADDY_CHECK_PATHS,
    ),
    (
        "DOTFILES_RUN_SKILLS_SETUP",
        "Skills manifest",
        [
            Path(os.path.dirname(__file__), "..", "configs", "skills", "skills.json"),
            *sorted(
                Path(path)
                for path in Path(
                    os.path.dirname(__file__), "..", "configs", "skills"
                ).glob("skills.*.json")
            ),
        ],
    ),
    (
        "DOTFILES_RUN_OLLAMA_DAEMON_SETUP",
        "Ollama daemon env config",
        [
            HOME / "Library/LaunchAgents/com.dotfiles.ollama-env.plist",
        ],
    ),
    (
        "DOTFILES_RUN_OMLX_SETUP",
        "oMLX settings",
        [
            HOME / ".omlx/settings.json",
            Path("/Library/LaunchDaemons/com.dotfiles.omlx-wired-limit.plist"),
        ],
    ),
    (
        "DOTFILES_RUN_OPENWEBUI_SETUP",
        "Open WebUI deployment",
        # Platform-specific: the LaunchAgent (macOS) or the systemd user unit
        # (Linux) carries the service contract; the shared venv/data/service-env
        # paths are common. Full validation lives in the dedicated section below.
        (
            [
                HOME / "Library/LaunchAgents/com.openwebui.web.plist",
            ]
            if sys.platform == "darwin"
            else [HOME / ".config/systemd/user/open-webui.service"]
        )
        + [
            HOME / ".local/share/openwebui/venv",
            HOME / ".local/share/openwebui/data",
            HOME / ".local/share/openwebui/logs",
            HOME / ".local/share/openwebui/service.env",
        ],
    ),
]


def check_acp_agents(config):
    """Report invalid ACP registration as an error, missing binaries as warnings."""
    if not isinstance(config, dict):
        print("  \u2717 ACP agents: OpenCode config must be an object")
        return 1
    acp_agents = config.get("acpAgents", {})
    if not isinstance(acp_agents, dict):
        print("  \u2717 ACP agents: acpAgents must be an object")
        return 1
    failed = 0
    for name, entry in acp_agents.items():
        if not isinstance(entry, dict):
            print(f"  \u2717 ACP agent '{name}': entry must be an object")
            failed = 1
            continue
        command = entry.get("command")
        if isinstance(command, list):
            cmd = command[0] if command else None
        else:
            cmd = command
        if not isinstance(cmd, str) or not cmd.strip():
            print(f"  \u2717 ACP agent '{name}': invalid command")
            failed = 1
        elif not shutil.which(cmd):
            print(
                f"  \u26a0 ACP agent '{name}' configured but command '{cmd}' not found on PATH"
            )
    return failed


def validate_omlx_settings(data):
    """Return schema violations for managed oMLX settings values."""
    errors = []
    if not isinstance(data, dict):
        return ["oMLX settings root must be a JSON object"]
    sections = {}
    for name in ("server", "model", "memory", "scheduler"):
        value = data.get(name, {})
        if not isinstance(value, dict):
            errors.append(f"{name} must be a JSON object")
            value = {}
        sections[name] = value
    server = sections["server"]
    if not isinstance(server.get("host"), str):
        errors.append("server.host must be a string")
    if type(server.get("port")) is not int or not 1 <= server["port"] <= 65535:
        errors.append("server.port must be an integer from 1 to 65535")
    upload_size = server.get("max_audio_upload_size")
    if upload_size is not None and not isinstance(upload_size, str):
        errors.append(
            "server.max_audio_upload_size must be a string with an explicit unit "
            "such as 128MB"
        )
    elif isinstance(upload_size, str) and not OMLX_AUDIO_UPLOAD_SIZE_PATTERN.fullmatch(
        upload_size.strip()
    ):
        errors.append(
            "server.max_audio_upload_size must be a value with an explicit unit "
            "such as 128MB; unitless values are refused (oMLX would read them as bytes)"
        )
    model_dirs = sections["model"].get("model_dirs")
    if not isinstance(model_dirs, list) or not all(
        isinstance(value, str) for value in model_dirs
    ):
        errors.append("model.model_dirs must be a list of strings")
    memory = sections["memory"]
    guard_tier = memory.get("memory_guard_tier")
    guard_ceiling = memory.get("memory_guard_custom_ceiling_gb")
    guard_ceiling_valid = (
        isinstance(guard_ceiling, (int, float))
        and not isinstance(guard_ceiling, bool)
        and guard_ceiling > 0
    )
    if (
        memory.get("prefill_memory_guard") is not False
        and guard_tier
        not in {
            "safe",
            "balanced",
            "aggressive",
        }
        and not (guard_tier == "custom" and guard_ceiling_valid)
    ):
        errors.append(
            "memory.memory_guard_tier must be safe, balanced, aggressive, or "
            "custom with a positive memory_guard_custom_ceiling_gb; absent is "
            "allowed when prefill is false (OMLX_MEMORY_GUARD)"
        )
    scheduler = sections["scheduler"]
    if (
        type(scheduler.get("max_concurrent_requests")) is not int
        or scheduler["max_concurrent_requests"] < 1
    ):
        errors.append("scheduler.max_concurrent_requests must be an integer >= 1")
    cache = data.get("cache", {})
    if not isinstance(cache, dict):
        errors.append("cache must be a JSON object")
        cache = {}
    if cache.get("ssd_cache_dir") is not None and not isinstance(
        cache.get("ssd_cache_dir"), str
    ):
        errors.append("cache.ssd_cache_dir must be a string or null")
    if not isinstance(cache.get("enabled"), bool):
        errors.append("cache.enabled must be a boolean")
    if not isinstance(cache.get("ssd_cache_max_size"), str):
        errors.append("cache.ssd_cache_max_size must be a string")
    if not isinstance(cache.get("hot_cache_max_size"), str):
        errors.append("cache.hot_cache_max_size must be a string")
    if not isinstance(cache.get("hot_cache_write_through"), bool):
        errors.append("cache.hot_cache_write_through must be a boolean")
    if (
        type(cache.get("initial_cache_blocks")) is not int
        or cache["initial_cache_blocks"] < 0
    ):
        errors.append("cache.initial_cache_blocks must be an integer >= 0")
    mcp = data.get("mcp", {})
    if not isinstance(mcp, dict):
        errors.append("mcp must be a JSON object")
        mcp = {}
    if not isinstance(mcp.get("expose_tools"), bool):
        errors.append("mcp.expose_tools must be a boolean")
    elif mcp["expose_tools"] and os.environ.get("OMLX_MCP_EXPOSE_TOOLS") != "1":
        errors.append("mcp.expose_tools must be false unless OMLX_MCP_EXPOSE_TOOLS=1")
    if mcp.get("config_path") is not None and not isinstance(
        mcp.get("config_path"), str
    ):
        errors.append("mcp.config_path must be a string or null")
    return errors


def check_ssh_permissions():
    """Warn if SSH config or private keys have wrong permissions."""
    ssh_dir = HOME / ".ssh"
    if not ssh_dir.exists():
        return

    # Check ~/.ssh/config should be 0600
    config = ssh_dir / "config"
    if config.exists():
        stat = config.stat()
        mode = stat.st_mode & 0o777
        if mode != 0o600:
            print(f"  \u26a0 SSH config permissions: {oct(mode)} (should be 600)")

    # Check private keys should be 0600
    for key in ssh_dir.glob("id_*"):
        if key.is_file() and not key.name.endswith(".pub"):
            stat = key.stat()
            mode = stat.st_mode & 0o777
            if mode != 0o600:
                print(
                    f"  \u26a0 SSH key {key.name} permissions: {oct(mode)} (should be 600)"
                )


def check_opencode_orphan_files():
    """Detect unmanaged OpenCode config files that may override opencode.json."""
    if os.environ.get("DOTFILES_RUN_OPENCODE_SETUP", "0") != "1":
        print(
            "  \u2298 OpenCode orphan file checks "
            "(gate DOTFILES_RUN_OPENCODE_SETUP=0, skipped)"
        )
        return 0

    opencode_dir = HOME / ".config/opencode"
    managed_config_path = opencode_dir / "opencode.json"
    cli_path = opencode_dir / "cli.json"
    dcp_json_path = opencode_dir / "dcp.json"
    dcp_config_path = opencode_dir / "dcp.jsonc"
    exit_code = 0

    if cli_path.exists():
        try:
            cli_root = json.loads(cli_path.read_text(encoding="utf-8"))
            # Upstream v2 consumes both roots (probe-verified 2026-10-31): an
            # ordered entry array and a {"plugins": [...]} object form.
            if isinstance(cli_root, list):
                cli_entries = cli_root
            elif isinstance(cli_root, dict) and isinstance(
                cli_root.get("plugins", []), list
            ):
                cli_entries = cli_root["plugins"]
            else:
                raise ValueError(
                    "cli.json root must be an array or a {plugins: [...]} object"
                )
            for entry in cli_entries:
                spec = entry.get("package", "") if isinstance(entry, dict) else entry
                if isinstance(spec, str) and spec.startswith(
                    ("@slkiser/opencode-quota", "quota")
                ):
                    print(
                        "  \u26a0 OpenCode cli.json: retired quota plugin "
                        "still registered (remove during cutover)"
                    )
        except (OSError, ValueError) as error:
            print(f"  \u2717 OpenCode cli.json: could not parse {cli_path}: {error}")
            exit_code = 1

    # Transitional co-registration: managed TUI-capable plugins (DCP, memory)
    # and the TUI-client-only voice plugin must not linger in tui.json once
    # their v2 homes carry them. The writers clean tui.json on their next
    # run; doctor surfaces leftover registrations without failing the run.
    tui_path = opencode_dir / "tui.json"
    if tui_path.exists():
        try:
            tui_root = json.loads(tui_path.read_text(encoding="utf-8"))
            tui_entries = (
                tui_root.get("plugin", []) if isinstance(tui_root, dict) else []
            )
            if isinstance(tui_entries, list):
                managed_tui_prefixes = (
                    "@renjfk/opencode-voice",
                    "@bojackduy/opencode-voice",
                    "@tarquinen/opencode-dcp",
                )
                lingering = {
                    spec
                    for entry in tui_entries
                    if isinstance(entry, (dict, str))
                    for spec in (
                        (
                            entry.get("package", "")
                            if isinstance(entry, dict)
                            else entry
                        ),
                    )
                    if isinstance(spec, str) and spec.startswith(managed_tui_prefixes)
                }
                if lingering:
                    print(
                        "  \u26a0 OpenCode tui.json: managed plugin entries pending "
                        f"clean-up: {sorted(lingering)}"
                    )
        except (json.JSONDecodeError, OSError):
            pass

    if dcp_json_path.exists() and dcp_config_path.exists():
        print(
            "  \u2717 Both dcp.json and dcp.jsonc exist in ~/.config/opencode/ "
            "— dcp.jsonc will shadow dcp.json. Remove dcp.json."
        )
        exit_code = 1

    if dcp_config_path.exists():
        print(f"  \u2713 DCP config: {dcp_config_path}")
        try:
            content = dcp_config_path.read_text(encoding="utf-8")
            content = re.sub(r"/\*.*?\*/", "", content, flags=re.DOTALL)
            content = re.sub(r"(^|\s)//.*$", r"\1", content, flags=re.MULTILINE)
            dcp_config = json.loads(content)
        except (json.JSONDecodeError, OSError):
            dcp_config = {}

        if not isinstance(dcp_config, dict) or "compress" not in dcp_config:
            print(
                '  \u26a0 dcp.jsonc has no "compress" configuration — '
                "DCP will use defaults."
            )
    else:
        print(f"  \u2717 DCP config: MISSING {dcp_config_path}")
        exit_code = 1

    try:
        managed_config = json.loads(managed_config_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        managed_config = {}
    managed_keys = set(managed_config) if isinstance(managed_config, dict) else set()

    compaction = (
        managed_config.get("compaction") if isinstance(managed_config, dict) else None
    )
    if not isinstance(compaction, dict) or compaction.get("auto") is not False:
        print(
            "  \u2717 OpenCode compaction: expected opencode.json "
            '"compaction": {"auto": false}'
        )
        exit_code = 1
    else:
        print("  \u2713 OpenCode compaction: native auto-compaction disabled")

    # Native v2 only: the external-directory ask rule must lead the ordered
    # permissions array so the narrower allows win the last match (fail-closed
    # migration stop condition). Legacy v1 files carry "permission" maps and
    # are checked only after the machine cutover.
    permissions = (
        managed_config.get("permissions") if isinstance(managed_config, dict) else None
    )
    if isinstance(permissions, list):
        ask_first = [
            {"action": "external_directory", "resource": "*", "effect": "ask"}
        ] == permissions[:1]
        if ask_first:
            print("  \u2713 OpenCode permissions: external-directory ask rule leads")
        else:
            print(
                "  \u2717 OpenCode permissions: the external-directory ask rule "
                "must be the first entry of the ordered permissions array"
            )
            exit_code = 1

    for path in sorted(opencode_dir.glob("*.jsonc")):
        if path.name in {"dcp.jsonc", "opencode-mem.jsonc"}:
            continue

        try:
            content = path.read_text(encoding="utf-8")
            try:
                config = json.loads(content)
            except json.JSONDecodeError:
                content = re.sub(r"/\*.*?\*/", "", content, flags=re.DOTALL)
                content = re.sub(r"(^|\s)//.*$", r"\1", content, flags=re.MULTILINE)
                config = json.loads(content)
        except (json.JSONDecodeError, OSError):
            print(f"  \u26a0 Orphan config file: {path.name} (could not parse)")
            continue

        if not isinstance(config, dict):
            print(f"  \u26a0 Orphan config file: {path.name} (not managed by dotfiles)")
            continue

        plugin_override_keys = {"plugin", "plugins"} & set(config)
        for key in sorted(plugin_override_keys):
            print(
                f"  \u2717 OpenCode override risk: {path.name} has a '{key}' key "
                "that replaces the managed opencode.json plugin array"
            )
            exit_code = 1

        overlapping_keys = (set(config) & managed_keys) - {"plugin", "plugins"}
        if overlapping_keys:
            for key in sorted(overlapping_keys):
                print(
                    f"  \u26a0 OpenCode override: {path.name} has key '{key}' "
                    "that may override opencode.json"
                )
        elif not plugin_override_keys:
            print(
                f"  \u26a0 Orphan config file: {path.name} " "(not managed by dotfiles)"
            )

    for path in sorted(opencode_dir.glob("*.bak")):
        live = opencode_dir / path.name[: -len(".bak")]
        if not live.exists():
            print(f"  \u26a0 Stale backup: {path.name} (live file gone)")
            continue
        try:
            if path.read_bytes() == live.read_bytes():
                # A doctor is read-only, even for redundant backups. Keeping
                # user-owned snapshots is preferable to implicit pruning.
                print(f"  \u26a0 Redundant backup: {path.name} (retained)")
                continue
        except OSError:
            pass
        print(f"  \u26a0 Stale backup: {path.name}")

    return exit_code


def meridian_registration_present(config):
    """Return True when opencode.json registers the Meridian plugin (v1 or v2)."""
    if config is None:
        return False
    plugins = config.get("plugins", config.get("plugin", []))
    if not isinstance(plugins, list):
        return False
    return any(
        (isinstance(entry, str) and "meridian.ts" in entry)
        or (isinstance(entry, dict) and "meridian.ts" in str(entry.get("package", "")))
        for entry in plugins
    )


def litellm_plist_contract_errors(arguments, litellm_root, expected_port):
    """Match emitted LaunchAgent contracts without interpreting shell code."""
    root = Path(litellm_root)
    expected_port = str(expected_port)
    mismatch = ["LiteLLM plist: launch contract mismatch"]
    if not re.fullmatch(r"[0-9]{1,5}", expected_port) or not (
        1 <= int(expected_port) <= 65535
    ):
        return ["LiteLLM plist: launch port drift"]
    # The emitter uses double quotes inside an outer single-quoted shell
    # argument. Refuse paths that would change those shell semantics.
    if not root.is_absolute() or any(c in str(root) for c in "'\"$\x60\\\r\n"):
        return mismatch
    home = root.parents[2]
    wrapper = (
        f'exec /usr/bin/env -i HOME="{home}" '
        f'PATH="/usr/bin:/bin:{root}/venv/bin" '
        "/bin/bash --noprofile --norc -c '"
        f'set -a && source "{root}/service.env" && set +a && '
    )
    generation = (
        f'exec "{root}/venv/bin/python" -I "{root}/launch-generation.py" '
        f'launch "{root}" {expected_port}'
    )
    legacy = (
        f'exec "{root}/venv/bin/litellm" --config "{root}/config.yaml" '
        f'--host 127.0.0.1 --port "{expected_port}" --num_workers 1'
    )
    if any(
        arguments == ["/bin/bash", "-c", wrapper + command + "'"]
        for command in (generation, legacy)
    ):
        return []
    return mismatch


def main():
    """Print configuration health checks and exit with status 1 on errors."""
    exit_code = 0

    for gate, description, paths in CHECKS:
        enabled = os.environ.get(gate, "0") == "1"
        if not enabled:
            print(f"  \u2298 {description} (gate {gate}=0, skipped)")
            continue

        if (
            gate == "DOTFILES_RUN_CADDY_SETUP"
            and sys.platform == "darwin"
            and BREW_PREFIX is None
        ):
            print(f"  \u2298 {description} (brew not found, skipped)")
            continue

        if gate == "DOTFILES_RUN_OLLAMA_DAEMON_SETUP" and sys.platform != "darwin":
            print(f"  \u2298 {description} (non-macOS, skipped)")
            continue

        if gate == "DOTFILES_RUN_OMLX_SETUP" and (
            sys.platform != "darwin" or platform.machine() != "arm64"
        ):
            # oMLX is Apple-Silicon/macOS only (mirrors script 29's check).
            print(f"  \u2298 {description} (unsupported platform for oMLX, skipped)")
            continue

        all_exist = True
        for path in paths:
            if (
                gate == "DOTFILES_RUN_OPENWEBUI_SETUP"
                and sys.platform != "darwin"
                and "Library/LaunchAgents/com.openwebui.web.plist" in str(path)
            ):
                continue
            if path.exists():
                # Only the oMLX settings JSON gets schema validation; the
                # wired-limit LaunchDaemon plist is XML, not JSON.
                if gate == "DOTFILES_RUN_OMLX_SETUP" and path.suffix == ".json":
                    try:
                        settings = json.loads(path.read_text(encoding="utf-8"))
                        for error in validate_omlx_settings(settings):
                            print(f"  \u2717 {description}: {error}")
                            all_exist = False
                    except (OSError, json.JSONDecodeError):
                        print(f"  \u2717 {description}: INVALID JSON {path}")
                        all_exist = False
                        continue
                print(f"  \u2713 {description}: {path}")
            else:
                print(f"  \u2717 {description}: MISSING {path}")
                all_exist = False

        if not all_exist:
            exit_code = 1

    # ddns-route53 multi-zone checks (only when CADDY setup is enabled)
    caddy_gate = os.environ.get("DOTFILES_RUN_CADDY_SETUP", "0") == "1"
    if caddy_gate:

        def run_launchctl_silently(args):
            return subprocess.run(  # nosec B603 B607 - fixed launchctl print, no shell
                args, capture_output=True, text=True, check=False
            )

        if sys.platform == "darwin" and not check_caddy_brew_agent(
            HOME / "Library/LaunchAgents/sh.brew.caddy.plist", run_launchctl_silently
        ):
            exit_code = 1
        zones_config_path = Path(
            os.path.expanduser(
                os.path.expandvars(
                    os.environ.get(
                        "CADDY_ZONES_CONFIG",
                        str(HOME / ".config/caddy/ddns-zones.json"),
                    )
                )
            )
        )

        if not zones_config_path.exists():
            print(
                f"  \u2298 ddns-route53 zones config (missing {zones_config_path}, skipped)"
            )
        else:
            try:
                with open(zones_config_path, encoding="utf-8") as f:
                    zones_data = json.load(f)
            except (json.JSONDecodeError, OSError):
                print(
                    f"  \u2717 ddns-route53 zones config: could not parse {zones_config_path}"
                )
                exit_code = 1
            else:
                if not isinstance(zones_data, dict):
                    print(
                        f"  ✗ ddns-route53 zones config: root must be a JSON object ({zones_config_path})"
                    )
                    exit_code = 1
                    zones_data = {}
                zones = zones_data.get("zones", [])
                if not isinstance(zones, list):
                    print(
                        f"  \u2717 ddns-route53 zones config: 'zones' must be a list ({zones_config_path})"
                    )
                    exit_code = 1
                else:
                    if not zones:
                        print(
                            f"  \u2298 ddns-route53 zones config (no zones listed in {zones_config_path})"
                        )

                    for zone in zones:
                        if not isinstance(zone, dict):
                            print(
                                "  \u2717 ddns-route53 zone entry: invalid zone object"
                            )
                            exit_code = 1
                            continue

                        zone_id = str(zone.get("hostedZoneId", "")).strip()
                        if not zone_id:
                            print(
                                "  \u2717 ddns-route53 zone entry: missing hostedZoneId"
                            )
                            exit_code = 1
                            continue

                        config_path = (
                            HOME / ".config/ddns-route53" / f"zone-{zone_id}.yml"
                        )
                        plist_path = (
                            HOME
                            / "Library/LaunchAgents"
                            / f"com.crazymax.ddns-route53.{zone_id}.plist"
                        )

                        if config_path.exists():
                            print(f"  \u2713 ddns-route53 zone config: {config_path}")
                        else:
                            print(
                                f"  \u2717 ddns-route53 zone config: MISSING {config_path}"
                            )
                            exit_code = 1

                        if plist_path.exists():
                            print(f"  \u2713 ddns-route53 LaunchAgent: {plist_path}")
                        else:
                            print(
                                f"  \u2717 ddns-route53 LaunchAgent: MISSING {plist_path}"
                            )
                            exit_code = 1
    else:
        print(
            "  \u2298 ddns-route53 multi-zone checks (gate DOTFILES_RUN_CADDY_SETUP=0, skipped)"
        )

    # Machine-local Caddy v2 files should be present when Caddy is enabled.
    if caddy_gate:
        caddyfile = CADDY_CHECK_PATHS[0] if CADDY_CHECK_PATHS else None
        if caddyfile and caddyfile.is_file():
            if not shutil.which("caddy"):
                print(
                    "  \u2717 Caddyfile validation unavailable: caddy executable not found"
                )
                exit_code = 1
            else:
                valid, output = validate_caddyfile(caddyfile)
                if valid:
                    print(f"  \u2713 Caddyfile parses: {caddyfile}")
                else:
                    print(f"  \u2717 Caddyfile validation failed: {caddyfile}")
                    if output:
                        print(f"    {output}")
                    exit_code = 1

        caddy_local_checks = [
            (HOME / ".config/caddy/ddns-zones.json", "Caddy DDNS zones"),
        ]
        for path, label in caddy_local_checks:
            if path.exists():
                print(f"  \u2713 {label}: {path}")
            else:
                print(
                    f"  \u26a0 {label}: missing {path} (machine-local; create if needed)"
                )

        caddy_auth_path = HOME / ".config/caddy/caddy-auth.conf"
        auth_valid, auth_count = validate_caddy_auth_conf(caddy_auth_path)
        if caddy_auth_path.exists() and auth_valid:
            print(
                f"  \u2713 Caddy auth config: {caddy_auth_path} ({auth_count} valid entries)"
            )
        elif not caddy_auth_path.exists():
            print(f"  \u2717 Caddy auth config: MISSING {caddy_auth_path}")
            exit_code = 1
        else:
            print(
                f"  \u2717 Caddy auth config: no valid user:hash entries in {caddy_auth_path}"
            )
            exit_code = 1

    # Parse opencode.json once for content-inspecting checks (Meridian, CodeGraph)
    opencode_json = HOME / ".config/opencode/opencode.json"
    opencode_config = None
    if opencode_json.exists():
        try:
            with open(opencode_json) as f:
                opencode_config = json.load(f)
            if not isinstance(opencode_config, dict):
                print("  \u2717 OpenCode config: opencode.json root must be an object")
                exit_code = 1
                opencode_config = None
        except (json.JSONDecodeError, OSError):
            opencode_config = None

    # OpenCode web checks (only enforced when enabled): localhost binding +
    # server block shape. External auth is handled by Caddy.
    opencode_web_gate = os.environ.get("DOTFILES_RUN_OPENCODE_WEB_SETUP", "0") == "1"
    opencode_web_plist = HOME / "Library/LaunchAgents/com.opencode.web.plist"
    if opencode_web_gate:
        if opencode_web_plist.exists():
            print(f"  \u2713 OpenCode web LaunchAgent: {opencode_web_plist}")
        else:
            print(f"  \u2717 OpenCode web LaunchAgent: MISSING {opencode_web_plist}")
            exit_code = 1

        # The web port is pinned on the LaunchAgent command (serve --port
        # "${OPENCODE_SERVER_PORT:-4096}"), not in the shared server config:
        # a fixed server.port is inherited by every opencode process (acp,
        # TUI) and collides with the web service.
        plist_port_ok = False
        if opencode_web_plist.exists():
            try:
                with open(opencode_web_plist) as f:
                    plist_text = f.read()
                plist_port_ok = (
                    "serve" in plist_text and "OPENCODE_SERVER_PORT" in plist_text
                )
            except OSError:
                plist_port_ok = False
        if plist_port_ok:
            print(
                "  \u2713 OpenCode web LaunchAgent: serve pinned to OPENCODE_SERVER_PORT"
            )
        else:
            print(
                "  \u2717 OpenCode web LaunchAgent: serve command missing --port with OPENCODE_SERVER_PORT"
            )
            exit_code = 1

        host_state, host_major = opencode_host.resolve_opencode_host()
        if not (host_state == "known" and host_major == 2):
            reported = (
                f"{host_state} (major {host_major})"
                if host_state == "known"
                else host_state
            )
            print(
                f"  \u2298 OpenCode web health: host is not a verified OpenCode v2 "
                f"binary ({reported}) — health evidence expected after cutover"
            )
        else:
            expected_version = opencode_host.host_version_string()
            port = opencode_web._validated_port(
                os.environ.get("OPENCODE_SERVER_PORT", "4096")
            )
            if port is None:
                print("  \u2717 OpenCode web health: invalid OPENCODE_SERVER_PORT")
                exit_code = 1
            else:
                # The credential is resolved inside opencode_web from its env
                # chain; the doctor never holds the password value, so the
                # failure text cannot carry password-derived data.
                outcome, info = opencode_web.request_server_info_configured(
                    f"http://127.0.0.1:{port}", expected_version=expected_version
                )
                if outcome == "ok":
                    print(
                        f"  \u2713 OpenCode web health: /api/info version "
                        f"{info['version']}"
                    )
                elif outcome == "unknown":
                    print(f"  \u2298 OpenCode web health: UNKNOWN ({info})")
                else:
                    print(f"  \u2717 OpenCode web health: {info}")
                    exit_code = 1

        # v2 note: the emitter no longer writes opencode.json server.cors
        # (v2 ignores the key; service flags live on the deployed command
        # line, asserted above). Legacy cors keys in existing files are
        # tolerated, never required.
    else:
        print("  \u2298 OpenCode web (gate DOTFILES_RUN_OPENCODE_WEB_SETUP=0, skipped)")

    # Open WebUI deployment artefacts and security modes.
    openwebui_gate = os.environ.get("DOTFILES_RUN_OPENWEBUI_SETUP", "0") == "1"
    openwebui_plist = HOME / "Library/LaunchAgents/com.openwebui.web.plist"
    openwebui_unit = HOME / ".config/systemd/user/open-webui.service"
    openwebui_root = HOME / ".local/share/openwebui"
    openwebui_mode_checks = [
        (openwebui_root / "data", "Open WebUI data directory"),
        (openwebui_root / "logs", "Open WebUI logs directory"),
        (openwebui_root / "service.env", "Open WebUI service env"),
    ]
    if openwebui_gate:
        venv_binary = openwebui_root / "venv/bin/open-webui"
        if not (venv_binary.is_file() and os.access(venv_binary, os.X_OK)):
            print(
                f"  \u2717 Open WebUI executable: MISSING or not executable {venv_binary}"
            )
            exit_code = 1
        else:
            print(f"  \u2713 Open WebUI executable: {venv_binary}")
        for path, label in openwebui_mode_checks:
            if path.exists():
                mode = path.stat().st_mode & 0o777
                expected = (
                    0o700
                    if path.name in {"data", "logs"}
                    else 0o600 if path.name == "service.env" else None
                )
                if expected is not None and mode != expected:
                    print(
                        f"  \u2717 {label}: mode {oct(mode)} (expected {oct(expected)})"
                    )
                    exit_code = 1
                else:
                    print(f"  \u2713 {label}: {path}")
            else:
                print(f"  \u2717 {label}: MISSING {path}")
                exit_code = 1
        service_env = openwebui_root / "service.env"
        required_names = {
            "WEBUI_SECRET_KEY",
            "WEBUI_ADMIN_EMAIL",
            "WEBUI_ADMIN_PASSWORD",
            "OPENWEBUI_API_KEY",
            "DEFAULT_LOCALE",
        }
        if service_env.is_file():
            names = {
                line.split("=", 1)[0].strip()
                for line in service_env.read_text(encoding="utf-8").splitlines()
                if "=" in line and line.split("=", 1)[0].strip()
            }
            missing_names = required_names - names
            if missing_names:
                print(
                    f"  \u2717 Open WebUI service env: missing required key names {sorted(missing_names)}"
                )
                exit_code = 1
            else:
                print("  \u2713 Open WebUI service env: required key names present")
        if openwebui_plist.is_file():
            plist_mode = openwebui_plist.stat().st_mode & 0o777
            plist_text = openwebui_plist.read_text(encoding="utf-8")
            if plist_mode != 0o600:
                print(
                    f"  \u2717 Open WebUI plist: mode {oct(plist_mode)} (expected 0o600)"
                )
                exit_code = 1
            try:
                plist = plistlib.loads(plist_text.encode())
                env_keys = set(plist.get("EnvironmentVariables", {}))
                if env_keys != {"DATA_DIR", "GLOBAL_LOG_LEVEL"}:
                    print(
                        f"  \u2717 Open WebUI plist: unexpected EnvironmentVariables keys {sorted(env_keys)}"
                    )
                    exit_code = 1
                if any(name in plist_text for name in required_names):
                    print(
                        "  \u2717 Open WebUI plist: secret or bootstrap variable name present"
                    )
                    exit_code = 1
                if (
                    "--noprofile --norc" not in plist_text
                    or "env -i" not in plist_text
                    or "bash -lc" in plist_text
                    or "DATA_DIR=" not in plist_text
                    or any(
                        name in plist_text
                        for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY")
                    )
                ):
                    print("  \u2717 Open WebUI plist: unsafe login-shell wrapper")
                    exit_code = 1
            except (OSError, plistlib.InvalidFileException, ValueError):
                print("  \u2717 Open WebUI plist: invalid property list")
                exit_code = 1
        if sys.platform != "darwin":
            if not openwebui_unit.is_file():
                print(f"  \u2717 Open WebUI systemd unit: MISSING {openwebui_unit}")
                exit_code = 1
            else:
                unit_text = openwebui_unit.read_text(encoding="utf-8")
                if (
                    "DATA_DIR=" not in unit_text
                    or "--noprofile --norc" not in unit_text
                    or "env -i" not in unit_text
                    or "WEBUI_SECRET_KEY" in unit_text
                ):
                    print("  \u2717 Open WebUI systemd unit: service contract mismatch")
                    exit_code = 1
        logs_dir = openwebui_root / "logs"
        if logs_dir.exists() and (logs_dir.stat().st_mode & 0o777) != 0o700:
            print(
                f"  \u2717 Open WebUI logs directory: mode {oct(logs_dir.stat().st_mode & 0o777)} (expected 0o700)"
            )
            exit_code = 1
        caddy_gate = os.environ.get("DOTFILES_RUN_CADDY_SETUP", "0") == "1"
        caddyfile = CADDY_CHECK_PATHS[0] if caddy_gate and CADDY_CHECK_PATHS else None
        if caddyfile and caddyfile.exists():
            caddy_text = caddyfile.read_text(encoding="utf-8")
            port = os.environ.get("OPENWEBUI_PORT", "8080")
            access_mode = os.environ.get("CADDY_ACCESS", "localhost").strip().lower()
            matcher_required = access_mode == "lan"
            chat_blocks = []
            lines = caddy_text.splitlines()
            for index, line in enumerate(lines):
                if "chat." not in line or not line.rstrip().endswith("{"):
                    continue
                depth = 0
                block = []
                for candidate in lines[index:]:
                    depth += candidate.count("{") - candidate.count("}")
                    block.append(candidate)
                    if depth == 0:
                        break
                chat_blocks.append("\n".join(block))
            functional_blocks = [
                block
                for block in chat_blocks
                if f"reverse_proxy 127.0.0.1:{port}" in block
            ]
            policies_ok = bool(functional_blocks) and all(
                ("@not_lan not remote_ip private_ranges" in block) == matcher_required
                for block in functional_blocks
            )
            if functional_blocks and policies_ok:
                print(f"  \u2713 Open WebUI Caddy site: {caddyfile}")
            else:
                print(
                    f"  \u2717 Open WebUI Caddy site: missing chat.* site in {caddyfile}"
                )
                exit_code = 1
        else:
            if caddy_gate:
                print("  \u2717 Open WebUI Caddy site: Caddyfile missing")
                exit_code = 1
            else:
                print("  \u2298 Open WebUI Caddy site (Caddy gate disabled)")
    else:
        wrong_platform_service = (
            openwebui_plist if sys.platform == "darwin" else openwebui_unit
        )
        if wrong_platform_service.exists():
            print(
                f"  \u2717 Open WebUI service remains while gate is off: {wrong_platform_service}"
            )
            exit_code = 1
        else:
            print(
                "  \u2298 Open WebUI (gate DOTFILES_RUN_OPENWEBUI_SETUP=0, LaunchAgent absent)"
            )

    terminal_gate = (
        openwebui_gate
        and os.environ.get("DOTFILES_RUN_OPENWEBUI_TERMINAL_SETUP", "0") == "1"
        # Terminal is macOS-priority per the approved design (bare-metal
        # launchd runtime; no Linux deployment).
        and sys.platform == "darwin"
    )
    terminal_plist = HOME / "Library/LaunchAgents/com.openwebui.terminal.plist"
    terminal_root = openwebui_root / "terminal-workspace"
    terminal_env = openwebui_root / "terminal.env"
    terminal_config = openwebui_root / "terminal.toml"
    terminal_binary = openwebui_root / "venv/bin/open-terminal"
    if terminal_gate:
        terminal_checks = [
            (terminal_binary, "Open Terminal executable"),
            (terminal_root, "Open Terminal workspace"),
            (terminal_env, "Open Terminal service env"),
            (terminal_config, "Open Terminal config"),
            (terminal_plist, "Open Terminal LaunchAgent"),
        ]
        for path, label in terminal_checks:
            if not path.exists():
                print(f"  \u2717 {label}: MISSING {path}")
                exit_code = 1
        if not (terminal_binary.is_file() and os.access(terminal_binary, os.X_OK)):
            print(
                f"  \u2717 Open Terminal executable: not executable {terminal_binary}"
            )
            exit_code = 1
        if terminal_root.exists() and (terminal_root.stat().st_mode & 0o777) != 0o700:
            print("  \u2717 Open Terminal workspace: expected mode 0o700")
            exit_code = 1
        if terminal_env.is_file():
            if terminal_env.stat().st_mode & 0o777 != 0o600:
                print("  \u2717 Open Terminal service env: expected mode 0o600")
                exit_code = 1
            names = {
                line.split("=", 1)[0].strip()
                for line in terminal_env.read_text(encoding="utf-8").splitlines()
                if "=" in line and line.split("=", 1)[0].strip()
            }
            required = {
                "OPEN_TERMINAL_API_KEY",
                "OPEN_TERMINAL_FILE_BROWSER_ROOT",
                "OPENWEBUI_TERMINAL_PORT",
            }
            if not required <= names:
                print("  \u2717 Open Terminal service env: required key names missing")
                exit_code = 1
        if terminal_plist.is_file():
            plist_mode = terminal_plist.stat().st_mode & 0o777
            plist_text = terminal_plist.read_text(encoding="utf-8")
            if plist_mode != 0o600:
                print("  \u2717 Open Terminal plist: expected mode 0o600")
                exit_code = 1
            if any(
                name in plist_text
                for name in (
                    "OPEN_TERMINAL_API_KEY",
                    "OPENAI_API_KEY",
                    "ANTHROPIC_API_KEY",
                    "WEBUI_SECRET_KEY",
                )
            ):
                print("  \u2717 Open Terminal plist: API key name/value present")
                exit_code = 1
            try:
                plist = plistlib.loads(plist_text.encode())
                env_keys = set(plist.get("EnvironmentVariables", {}))
                if env_keys != {"OPEN_TERMINAL_FILE_BROWSER_ROOT", "GLOBAL_LOG_LEVEL"}:
                    print("  \u2717 Open Terminal plist: unexpected environment keys")
                    exit_code = 1
                if (
                    "--noprofile --norc" not in plist_text
                    or "env -i" not in plist_text
                    or "bash -lc" in plist_text
                    or "OPEN_TERMINAL_FILE_BROWSER_ROOT=" not in plist_text
                ):
                    print("  \u2717 Open Terminal plist: unsafe login-shell wrapper")
                    exit_code = 1
            except (OSError, plistlib.InvalidFileException, ValueError):
                print("  \u2717 Open Terminal plist: invalid property list")
                exit_code = 1
        if terminal_config.is_file():
            config_mode = terminal_config.stat().st_mode & 0o777
            config_text = terminal_config.read_text(encoding="utf-8")
            expected_port = os.environ.get("OPENWEBUI_TERMINAL_PORT", "8123")
            expected_root = str(terminal_root)
            if config_mode != 0o600:
                print("  \u2717 Open Terminal config: expected mode 0o600")
                exit_code = 1
            if (
                'host = "127.0.0.1"' not in config_text
                or f"port = {expected_port}" not in config_text
                or f'file_browser_root = "{expected_root}"' not in config_text
            ):
                print(
                    "  \u2717 Open Terminal config: host/port/workspace settings mismatch"
                )
                exit_code = 1
    elif terminal_plist.exists():
        print(
            f"  \u2717 Open Terminal LaunchAgent remains while sub-gate is off: {terminal_plist}"
        )
        exit_code = 1
    else:
        print("  \u2298 Open Terminal (main/sub-gate disabled, LaunchAgent absent)")

    computer_gate = (
        openwebui_gate
        and os.environ.get("DOTFILES_RUN_OPENWEBUI_COMPUTER_SETUP", "0") == "1"
        # cptr is macOS-priority per the approved design (bare-metal
        # LaunchAgent runtime; no Linux deployment).
        and sys.platform == "darwin"
    )
    computer_root = HOME / ".local/share/cptr"
    computer_plist = HOME / "Library/LaunchAgents/com.openwebui.computer.plist"
    computer_venv = computer_root / "venv/bin/cptr"
    computer_data = computer_root / "data"
    computer_env = computer_root / "service.env"
    if computer_gate:
        # The service-env file is credential-bearing; its path is never
        # printed, so it is checked outside the generic loop (whose other
        # paths are safe to name in diagnostics).
        if not computer_env.exists():
            print(f"  \u2717 cptr service env: MISSING (under {computer_root})")
            exit_code = 1
        for path, label in (
            (computer_venv, "cptr executable"),
            (computer_data, "cptr data directory"),
            (computer_plist, "cptr LaunchAgent"),
        ):
            if not path.exists():
                print(f"  \u2717 {label}: MISSING {path}")
                exit_code = 1
        if not (computer_venv.is_file() and os.access(computer_venv, os.X_OK)):
            print(f"  \u2717 cptr executable: not executable (under {computer_root})")
            exit_code = 1
        if computer_data.exists() and (computer_data.stat().st_mode & 0o777) != 0o700:
            print("  \u2717 cptr data directory: expected mode 0o700")
            exit_code = 1
        if computer_env.is_file() and (computer_env.stat().st_mode & 0o777) != 0o600:
            print("  \u2717 cptr service env: expected mode 0o600")
            exit_code = 1
        computer_logs = computer_root / "logs"
        if not computer_logs.is_dir():
            print(
                "  \u2717 cptr logs directory: missing (may hold token-bearing setup log)"
            )
            exit_code = 1
        elif (computer_logs.stat().st_mode & 0o777) != 0o700:
            print("  \u2717 cptr logs directory: expected mode 0o700")
            exit_code = 1
        expected_cptr_data = str(computer_root / "data")
        expected_cptr_port = os.environ.get("OPENWEBUI_COMPUTER_PORT", "8124")
        if computer_env.is_file():
            env_values = {}
            for line in computer_env.read_text(encoding="utf-8").splitlines():
                if "=" in line:
                    key, value = line.split("=", 1)
                    env_values[key] = value.strip().strip("'\"")
            if set(env_values) != {"CPTR_DATA_DIR", "OPENWEBUI_COMPUTER_PORT"}:
                print("  \u2717 cptr service env: unexpected key names")
                exit_code = 1
            if env_values.get("CPTR_DATA_DIR") != expected_cptr_data:
                print("  \u2717 cptr service env: CPTR_DATA_DIR is not isolated")
                exit_code = 1
            if env_values.get("OPENWEBUI_COMPUTER_PORT") != expected_cptr_port:
                print("  \u2717 cptr service env: OPENWEBUI_COMPUTER_PORT drift")
                exit_code = 1
        if computer_plist.is_file():
            plist_mode = computer_plist.stat().st_mode & 0o777
            plist_text = computer_plist.read_text(encoding="utf-8")
            if plist_mode != 0o600:
                print("  \u2717 cptr plist: expected mode 0o600")
                exit_code = 1
            if any(
                name in plist_text
                for name in (
                    "OPENAI_API_KEY",
                    "ANTHROPIC_API_KEY",
                    "WEBUI_SECRET_KEY",
                    "GEMINI_",
                    "GOOGLE_",
                    "OPENROUTER_",
                    "MERIDIAN_",
                    "OLLAMA_API",
                    "GITHUB",
                    "GH_",
                )
            ):
                print("  \u2717 cptr plist: provider secret present")
                exit_code = 1
            if re.search(r"sk-[A-Za-z0-9_-]+", plist_text):
                print("  \u2717 cptr plist: sk- credential present")
                exit_code = 1
            if (
                "CPTR_DATA_DIR=" not in plist_text
                or "OPENWEBUI_COMPUTER_PORT=" not in plist_text
                or "env -i" not in plist_text
                or "--noprofile --norc" not in plist_text
                or "bash -lc" in plist_text
            ):
                print("  \u2717 cptr plist: unsafe or incomplete scrubbed wrapper")
                exit_code = 1
            try:
                plist = plistlib.loads(plist_text.encode())
                if "EnvironmentVariables" in plist:
                    print("  \u2717 cptr plist: EnvironmentVariables must be absent")
                    exit_code = 1
                arguments = " ".join(
                    str(item) for item in plist.get("ProgramArguments", [])
                )
                if (
                    "--host 127.0.0.1" not in arguments
                    or "--headless" not in arguments
                    or "--reload" in arguments
                ):
                    print("  \u2717 cptr plist: launch contract mismatch")
                    exit_code = 1
                env_match = re.search(r"env -i (.*?) /bin/bash", arguments)
                if not env_match:
                    print("  \u2717 cptr plist: env-i allowlist missing")
                    exit_code = 1
                else:
                    env_tokens = shlex.split(env_match.group(1))
                    env_values = {
                        token.split("=", 1)[0]: token.split("=", 1)[1]
                        for token in env_tokens
                        if "=" in token
                    }
                    env_keys = set(env_values)
                    if env_keys != {
                        "HOME",
                        "PATH",
                        "CPTR_DATA_DIR",
                        "OPENWEBUI_COMPUTER_PORT",
                    }:
                        print(
                            "  \u2717 cptr plist: wrapper environment allowlist mismatch"
                        )
                        exit_code = 1
                    if env_values.get("CPTR_DATA_DIR") != expected_cptr_data:
                        print("  \u2717 cptr plist: CPTR_DATA_DIR is not isolated")
                        exit_code = 1
                    if env_values.get("OPENWEBUI_COMPUTER_PORT") != expected_cptr_port:
                        print("  \u2717 cptr plist: wrapper port drift")
                        exit_code = 1
            except (OSError, plistlib.InvalidFileException, ValueError):
                print("  \u2717 cptr plist: invalid property list")
                exit_code = 1
    elif computer_plist.exists():
        print(
            f"  \u2717 cptr LaunchAgent remains while sub-gate is off: {computer_plist}"
        )
        exit_code = 1
    else:
        print("  \u2298 cptr (main/sub-gate disabled, LaunchAgent absent)")

    litellm_gate = os.environ.get("DOTFILES_RUN_LITELLM_SETUP", "0") == "1"
    for provider, status, detail in litellm_oauth_readiness():
        print(f"  {status}: LiteLLM {provider} OAuth — {detail}")
    litellm_root = HOME / ".local/share/litellm"
    installed_slim = None
    installed_slim_path = HOME / ".config/opencode/oh-my-opencode-slim.json"
    try:
        installed_slim = json.loads(installed_slim_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        pass  # The tier-coverage check below reports a missing projection.
    for error in litellm_client_gate_errors(home=HOME, slim_registry=installed_slim):
        print(f"  \u2717 {error}")
        exit_code = 1
    for error in litellm_ui_contradiction_errors():
        print(f"  \u2717 {error}")
        exit_code = 1
    tier_errors, tier_notices = litellm_tier_coverage_errors()
    for notice in tier_notices:
        print(f"  \u2298 {notice} (skipped)")
    for error in tier_errors:
        print(f"  \u2717 {error}")
        exit_code = 1
    if not tier_errors and not tier_notices:
        print("  \u2713 LiteLLM tier coverage: every Slim registry selection is served")
    turboquant_status, turboquant_incomplete = omlx_turboquant_status(home=HOME)
    if turboquant_incomplete is None:
        print(f"  \u2298 {turboquant_status}")
    elif turboquant_incomplete:
        print(f"  \u26a0 {turboquant_status}; run oMLX discovery and sync settings")
    else:
        print(f"  \u2713 {turboquant_status}")
    for status in litellm_venv_patch_status(home=HOME):
        print(f"  {status}")
    pricing_statuses = litellm_cost_rates_status(home=HOME)
    for status in pricing_statuses:
        print(f"  {status}")
    if litellm_pricing_status_blocks(pricing_statuses, home=HOME, environ=os.environ):
        exit_code = 1
    litellm_root = HOME / ".local/share/litellm"
    litellm_plist = HOME / "Library/LaunchAgents/com.litellm.proxy.plist"
    litellm_unit = HOME / ".config/systemd/user/litellm.service"
    expected_litellm_port = os.environ.get("LITELLM_PORT", "4000")
    if litellm_gate:
        for warning in litellm_coverage_warnings():
            print(f"  ⚠ {warning}")
        diagnostic_path = Path(__file__).with_name("litellm-diagnose.py")
        diagnostic_spec = importlib.util.spec_from_file_location(
            "litellm_diagnose", diagnostic_path
        )
        if diagnostic_spec and diagnostic_spec.loader:
            diagnostic_module = importlib.util.module_from_spec(diagnostic_spec)
            diagnostic_spec.loader.exec_module(diagnostic_module)
            diagnostic_code, diagnostic_summary = diagnostic_module.diagnose()
            # Runtime health is not configuration drift: the doctor verifies
            # deployed artifacts regenerate cleanly, not that a live service is
            # up (regeneration cannot start a stopped launchd service). Surface
            # the classification as a visible warning instead of silently
            # folding it into the exit code — the silent fold reported
            # "missing output files" with no offending ✗ line.
            symbol = "\u2713" if diagnostic_code == 0 else "\u26a0"
            print(f"  {symbol} LiteLLM diagnostic: {diagnostic_summary}")
            if diagnostic_code:
                print(
                    "  \u26a0 LiteLLM runtime is not healthy; run "
                    "'make litellm-diagnose' for the read-only report"
                )
        service_artifact = litellm_plist if sys.platform == "darwin" else litellm_unit
        litellm_paths = [
            (litellm_root / "venv/bin/litellm", "LiteLLM executable"),
            (litellm_root / "config.yaml", "LiteLLM config"),
            (litellm_root / "service.env", "LiteLLM service env"),
            (litellm_root / "data", "LiteLLM data directory"),
            (litellm_root / "logs", "LiteLLM logs directory"),
            (service_artifact, "LiteLLM service artifact"),
        ]
        for path, label in litellm_paths:
            if not path.exists():
                print(f"  \u2717 {label}: MISSING {path}")
                exit_code = 1
        for path in (litellm_root / "data", litellm_root / "logs"):
            if path.exists() and (path.stat().st_mode & 0o777) != 0o700:
                print(f"  \u2717 LiteLLM directory mode: {path}")
                exit_code = 1
        service_env = litellm_root / "service.env"
        litellm_env_values = {}
        if service_env.is_file():
            for line in service_env.read_text(encoding="utf-8").splitlines():
                if "=" in line:
                    key, value = line.split("=", 1)
                    litellm_env_values[key.strip()] = value.strip().strip("'\"")
            if service_env.stat().st_mode & 0o777 != 0o600:
                print("  \u2717 LiteLLM service env: key schema or mode mismatch")
                exit_code = 1
        if (litellm_root / "config.yaml").is_file():
            config_text = (litellm_root / "config.yaml").read_text(encoding="utf-8")
            for problem in validate_litellm_service_env(
                litellm_env_values, config_text, expected_litellm_port
            ):
                print(f"  \u2717 {problem}")
                exit_code = 1
        if sys.platform == "darwin":
            brew = shutil.which("brew")
            if brew:
                try:
                    postgres = subprocess.run(
                        [
                            brew,
                            "services",
                            "list",
                        ],  # nosec B603 - brew is PATH-resolved; fixed diagnostic arguments
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    started = any(
                        "postgresql" in line and "started" in line
                        for line in postgres.stdout.splitlines()
                    )
                    symbol = "\u2713" if started else "\u26a0"
                    print(
                        f"  {symbol} PostgreSQL brew service: {'started' if started else 'not started'} (diagnostic only)"
                    )
                except OSError:
                    print(
                        "  \u26a0 PostgreSQL brew service: status unavailable (diagnostic only)"
                    )
        if sys.platform == "darwin" and litellm_plist.is_file():
            plist_mode = litellm_plist.stat().st_mode & 0o777
            plist_text = litellm_plist.read_text(encoding="utf-8")
            if (
                plist_mode != 0o600
                or "LITELLM_MASTER_KEY" in plist_text
                or "EnvironmentVariables" in plist_text
            ):
                print(
                    "  \u2717 LiteLLM plist: mode/secrets/environment contract mismatch"
                )
                exit_code = 1
            if (
                "env -i" not in plist_text
                or "--noprofile --norc" not in plist_text
                or "bash -lc" in plist_text
            ):
                print("  \u2717 LiteLLM plist: unsafe wrapper")
                exit_code = 1
            try:
                plist = plistlib.loads(plist_text.encode())
                if not isinstance(plist, dict):
                    raise ValueError("expected a LaunchAgent property-list dictionary")
                arguments = plist.get("ProgramArguments")
                for message in litellm_plist_contract_errors(
                    arguments, litellm_root, expected_litellm_port
                ):
                    print(f"  \u2717 {message}")
                    exit_code = 1
            except (OSError, plistlib.InvalidFileException, ValueError):
                print("  \u2717 LiteLLM plist: invalid property list")
                exit_code = 1
        if sys.platform != "darwin" and litellm_unit.is_file():
            unit_text = litellm_unit.read_text(encoding="utf-8")
            if (
                "env -i" not in unit_text
                or "--noprofile --norc" not in unit_text
                or "LITELLM_MASTER_KEY" in unit_text
            ):
                print("  \u2717 LiteLLM systemd unit: service contract mismatch")
                exit_code = 1
    elif (litellm_plist if sys.platform == "darwin" else litellm_unit).exists():
        print(
            f"  \u2717 LiteLLM LaunchAgent remains while gate is off: {litellm_plist}"
        )
        exit_code = 1
    else:
        print("  \u2298 LiteLLM (gate disabled, LaunchAgent absent)")

    backup_timer_gate = (
        openwebui_gate
        and os.environ.get("DOTFILES_RUN_OPENWEBUI_BACKUP_SETUP", "0") == "1"
        and sys.platform == "darwin"
    )
    backup_timer = HOME / "Library/LaunchAgents/com.dotfiles.openwebui.backup.plist"
    if backup_timer_gate:
        if not backup_timer.is_file():
            print(f"  \u2717 Open WebUI backup timer: MISSING {backup_timer}")
            exit_code = 1
        else:
            timer_mode = backup_timer.stat().st_mode & 0o777
            if timer_mode != 0o600:
                print("  \u2717 Open WebUI backup timer: expected mode 0o600")
                exit_code = 1
            try:
                timer = plistlib.loads(
                    backup_timer.read_text(encoding="utf-8").encode()
                )
                interval = timer.get("StartCalendarInterval")
                if not isinstance(interval, dict) or interval != {
                    "Hour": 3,
                    "Minute": 0,
                }:
                    print(
                        "  \u2717 Open WebUI backup timer: expected StartCalendarInterval 03:00 exactly"
                    )
                    exit_code = 1
                if any(
                    key in timer for key in ("RunAtLoad", "KeepAlive", "StartInterval")
                ):
                    print(
                        "  \u2717 Open WebUI backup timer: continuous-run keys must be absent"
                    )
                    exit_code = 1
                program_arguments = [
                    str(item) for item in timer.get("ProgramArguments", [])
                ]
                arguments = " ".join(program_arguments)
                if (
                    "--noprofile --norc" not in arguments
                    or "env -i" not in arguments
                    or "bash -lc" in arguments
                ):
                    print("  \u2717 Open WebUI backup timer: unsafe shell wrapper")
                    exit_code = 1
                timer_env_match = re.search(r"env -i (.*?) /bin/bash", arguments)
                if not timer_env_match or {
                    token.split("=", 1)[0]
                    for token in shlex.split(timer_env_match.group(1))
                    if "=" in token
                } != {"HOME", "PATH"}:
                    print(
                        "  \u2717 Open WebUI backup timer: wrapper environment allowlist mismatch"
                    )
                    exit_code = 1
                log_path = str(HOME / ".local/share/openwebui/logs/backup-timer.log")
                timer_text = backup_timer.read_text(encoding="utf-8")
                local_checkout = str(Path(__file__).resolve().parent.parent)
                repo_paths = get_backup_timer_repo_paths(Path(local_checkout))
                if (
                    "openwebui-backup" not in arguments
                    or not backup_timer_repo_path_is_allowed(
                        program_arguments, repo_paths
                    )
                    or log_path not in timer_text
                ):
                    print(
                        "  \u2717 Open WebUI backup timer: program or log contract mismatch"
                    )
                    exit_code = 1
            except (OSError, plistlib.InvalidFileException, ValueError):
                print("  \u2717 Open WebUI backup timer: invalid property list")
                exit_code = 1
    elif backup_timer.exists():
        print(
            f"  \u2717 Open WebUI backup timer remains while schedule gate is off: {backup_timer}"
        )
        exit_code = 1
    else:
        print("  \u2298 Open WebUI backup timer (gate disabled, plist absent)")

    # Optional Meridian plugin check (only enforced when enabled)
    meridian_gate = os.environ.get("DOTFILES_RUN_MERIDIAN_SETUP", "0") == "1"
    host_state, host_major = opencode_host.resolve_opencode_host()
    if host_state == "known" and host_major == 2:
        host_version = opencode_host.host_version_string() or "unknown"
        if meridian_gate and not meridian_v2_qualification(
            host_version, binary_form="cli"
        ):
            print(
                f"  \u26a0 Meridian host qualification: CLI {host_version} not in upstream qualified set (2.0.16, 2.0.21, 2.0.31)"
            )
    if meridian_gate:
        if opencode_json.exists():
            if opencode_config is not None and meridian_registration_present(
                opencode_config
            ):
                print("  \u2713 Meridian plugin: registered in opencode.json")
            elif opencode_config is not None:
                print("  \u2717 Meridian plugin: not found in opencode.json")
                exit_code = 1
            else:
                print("  \u2717 Meridian plugin: could not parse opencode.json")
                exit_code = 1
        else:
            print("  \u2717 Meridian plugin: opencode.json not found")
            exit_code = 1
    else:
        print("  \u2298 Meridian plugin (gate DOTFILES_RUN_MERIDIAN_SETUP=0, skipped)")

    # Optional Junie model profiles check (only enforced when enabled)
    junie_gate = os.environ.get("DOTFILES_RUN_JUNIE_CLI_SETUP", "0") == "1"
    junie_models_dir = HOME / ".junie" / "models"
    if junie_gate:
        if junie_models_dir.exists() and junie_models_dir.is_dir():
            has_models = any(junie_models_dir.iterdir())
            if has_models:
                print(f"  \u2713 Junie model profiles: {junie_models_dir}")
            else:
                print(f"  \u2717 Junie model profiles: empty {junie_models_dir}")
                exit_code = 1
        else:
            print(f"  \u2717 Junie model profiles: MISSING {junie_models_dir}")
            exit_code = 1
    else:
        print(
            "  \u2298 Junie model profiles (gate DOTFILES_RUN_JUNIE_CLI_SETUP=0, skipped)"
        )

    # CodeGraph MCP registration check (reuses cached opencode_config)
    codegraph_gate = os.environ.get("DOTFILES_RUN_CODEGRAPH_SETUP", "0") == "1"
    if codegraph_gate:
        if opencode_config is not None:
            mcps = opencode_config.get("mcp", {})
            mcps = mcps.get("servers", mcps) if isinstance(mcps, dict) else {}
            if isinstance(mcps, dict) and "codegraph" in mcps:
                print("  \u2713 CodeGraph MCP: registered in opencode.json")
            else:
                print("  \u2717 CodeGraph MCP: not found in opencode.json")
                exit_code = 1
        elif opencode_json.exists():
            print("  \u2717 CodeGraph MCP: could not parse opencode.json")
            exit_code = 1
        else:
            print("  \u2717 CodeGraph MCP: opencode.json not found")
            exit_code = 1
    else:
        print("  \u2298 CodeGraph MCP (gate DOTFILES_RUN_CODEGRAPH_SETUP=0, skipped)")

    # OpenCode orphan config check (only enforced when OpenCode setup is enabled)
    exit_code = max(exit_code, check_opencode_orphan_files())

    # OpenCode v2 installs generated acpAgents in Slim, not opencode.json.
    # Only enforce this for managed OpenCode deployments. Missing/malformed
    # output is a failed generation, never evidence of empty registrations.
    if os.environ.get("DOTFILES_RUN_OPENCODE_SETUP", "0") == "1":
        if not isinstance(installed_slim, dict):
            print(
                "  \u2717 ACP agents: installed Slim configuration unavailable or malformed"
            )
            exit_code = 1
        else:
            exit_code = max(exit_code, check_acp_agents(installed_slim))

    # SSH permissions drift check (always runs — security-critical)
    check_ssh_permissions()

    if exit_code == 0:
        print("\nAll enabled features have their output files.")
    else:
        print(
            "\nSome enabled features are missing output files. Run 'make configure' to regenerate."
        )

    sys.exit(exit_code)


if __name__ == "__main__":
    main()
