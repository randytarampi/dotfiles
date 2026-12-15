#!/usr/bin/env python3
"""
Configure optional model providers for the Codex CLI.

Adds Meridian, Ollama Cloud, Ollama Local, and optionally GitHub Copilot as available providers in
~/.codex/config.toml without changing Codex's default provider (OpenAI).
Preserves Codex's runtime-managed configuration (marketplaces, plugins,
desktop settings, MCP servers). Switch providers at runtime with:
  codex -c model_provider=meridian -m <model>
"""

import argparse
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
from pathlib import Path

try:
    import tomllib
except ImportError:  # Python 3.10 compatibility
    import tomli as tomllib

SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
LIB_DIR = SCRIPT_DIR if SCRIPT_DIR.endswith("lib") else os.path.join(SCRIPT_DIR, "lib")
if LIB_DIR not in sys.path:
    sys.path.insert(0, LIB_DIR)

import logger
import ai_models
from cli_helpers import add_common_args
from file_utils import backup_file, write_text_file
from model_catalogues import (  # noqa: E402
    _configured_litellm_port,
    fetch_loopback_models,
    read_private_client_key,
)
import tier_registry
from discover_models import list_local_ollama_models
from env import load_env
from local_engines import (
    active_engine_pools,
    local_endpoint_for,
    resolve_engine,
    resolve_local_winner,
)

PROFILES_START = "# BEGIN DOTFILES MANAGED PROFILES"
PROFILES_END = "# END DOTFILES MANAGED PROFILES"
DEFAULT_OLLAMA_CLOUD_MODEL = "glm-5.4"
V2_MANIFEST = ".dotfiles-codex-profiles.json"
ROOT_MODEL_ENV = "DOTFILES_CODEX_ROOT_MODEL"

BASE_PROVIDER_CONFIG = """[model_providers.meridian]
name = "Meridian"
base_url = "http://127.0.0.1:3456/v1"
wire_api = "responses"
requires_openai_auth = true
env_key = "MERIDIAN_API_KEY"

[model_providers.ollama-cloud]
name = "Ollama Cloud"
base_url = "https://ollama.com/v1"
wire_api = "responses"
env_key = "OLLAMA_API_KEY"
"""


def _model_parts(model_ref):
    return model_ref.split("/", 1) if "/" in model_ref else ("ollama", model_ref)


def resolve_local_model():
    """Resolve the best chat-capable model from the combined local pool."""
    models = [model for pool in active_engine_pools().values() for model in pool]
    return resolve_local_winner(models, "openai") or ""


def selected_litellm_profile_model():
    """Return only a deliberate, TOML-safe gateway alias; never guess a model."""
    if not build_litellm_provider_config():
        return ""
    name = os.environ.get("DOTFILES_CODEX_LITELLM_MODEL", "")
    if not name:
        return ""
    if len(name) > 200 or not re.fullmatch(r"[A-Za-z0-9._:/+-]+", name):
        raise ValueError(
            "invalid DOTFILES_CODEX_LITELLM_MODEL; expected exact served alias"
        )
    return name


def build_profiles_config(ollama_model, local_model="", preserved_litellm_profile=""):
    provider, model = _model_parts(local_model) if local_model else ("ollama", "local")
    engine = resolve_engine(provider)
    profile_provider = engine["profile_provider"] if engine else "ollama"
    local_profile = (
        f'\n[profiles.local]\nmodel = "{model}"\n'
        f'model_provider = "{profile_provider}"\n'
    )
    litellm_model = selected_litellm_profile_model()
    if litellm_model:
        litellm_profile = (
            f'\n[profiles.litellm]\nmodel = "{litellm_model}"\n'
            'model_provider = "litellm"\n'
        )
    else:
        litellm_profile = preserved_litellm_profile
    return f"""# BEGIN DOTFILES MANAGED PROFILES
[profiles.meridian]
model = "claude-sonnet-5-5"
model_provider = "meridian"
model_reasoning_effort = "high"

[profiles.ollama-cloud]
model = "ollama-cloud/{ollama_model}"
model_provider = "ollama-cloud"
{litellm_profile}

[profiles.copilot]
model = "copilot-model-id"
model_provider = "github-copilot"
{local_profile}# END DOTFILES MANAGED PROFILES
"""


def build_v2_profiles(ollama_model, local_model=""):
    provider, model = _model_parts(local_model) if local_model else ("ollama", "local")
    engine = resolve_engine(provider)
    profiles = {
        "meridian": 'model = "claude-sonnet-5-5"\nmodel_provider = "meridian"\nmodel_reasoning_effort = "high"\n',
        "ollama-cloud": f'model = "ollama-cloud/{ollama_model}"\nmodel_provider = "ollama-cloud"\n',
        "copilot": 'model = "copilot-model-id"\nmodel_provider = "github-copilot"\n',
        "local": f'model = "{model}"\nmodel_provider = "{engine["profile_provider"] if engine else "ollama"}"\n',
    }
    litellm_model = selected_litellm_profile_model()
    if litellm_model:
        profiles["litellm"] = f'model = "{litellm_model}"\nmodel_provider = "litellm"\n'
    return profiles


def _atomic_private_write(path, content, *, create_only=False):
    """Write private data atomically, refusing to clobber any existing backup."""
    path = Path(path)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as output:
            os.fchmod(output.fileno(), 0o600)
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        if create_only:
            os.link(temporary, path)
        else:
            os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _check_v2_directory(directory):
    """Refuse unsafe Codex-home paths before reading/writing owned sidecars."""
    directory = Path(directory)
    if directory.is_symlink() or any(
        parent.is_symlink() for parent in directory.parents
    ):
        raise ValueError("refusing symlinked Codex profile directory")
    if directory.exists():
        info = directory.stat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o022
        ):
            raise ValueError("refusing unsafe Codex profile directory")


def _read_v2_manifest(config_dir):
    _check_v2_directory(config_dir)
    path = Path(config_dir) / V2_MANIFEST
    if path.is_symlink():
        raise ValueError(f"refusing symlink Codex profile manifest: {path}")
    try:
        info = path.lstat()
    except FileNotFoundError:
        return {}
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o600
        or info.st_nlink != 1
    ):
        raise ValueError(f"refusing unsafe Codex profile manifest: {path}")
    if info.st_size > 65536:
        raise ValueError("oversize Codex profile ownership manifest")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("invalid Codex profile ownership manifest")
    if data.get("schema") != 1 or not isinstance(data.get("profiles"), dict):
        raise ValueError("invalid Codex profile ownership manifest")
    profiles = data["profiles"]
    if any(
        not re.fullmatch(r"[a-z][a-z0-9-]*", name)
        or not isinstance(digest, str)
        or not re.fullmatch(r"[0-9a-f]{64}", digest)
        for name, digest in profiles.items()
    ):
        raise ValueError("invalid Codex profile ownership entries")
    return profiles


def _write_v2_profile(path, content):
    path = Path(path)
    if path.is_symlink():
        raise ValueError(f"refusing symlink Codex profile: {path}")
    if path.exists():
        info = path.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) != 0o600
        ):
            raise ValueError(f"refusing unsafe Codex profile: {path}")
        if path.read_text(encoding="utf-8") != content:
            raise ValueError(f"refusing to overwrite foreign Codex profile: {path}")
        return False
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(prefix=".dotfiles-codex-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            os.fchmod(output.fileno(), 0o600)
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        os.link(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return True


def _reconcile_v2_profiles(config_dir, sidecars, previous, dry_run):
    import hashlib
    from datetime import datetime, timezone

    directory = Path(config_dir)
    _check_v2_directory(directory)
    current = {}
    for name, content in sidecars.items():
        path = directory / f"{name}.config.toml"
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
        if path.exists() or path.is_symlink():
            if path.is_symlink() or not path.is_file():
                raise ValueError(f"refusing unsafe Codex profile: {path}")
            info = path.lstat()
            if (
                info.st_uid != os.getuid()
                or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600
            ):
                raise ValueError(f"refusing unsafe Codex profile: {path}")
            old_digest = previous.get(name)
            actual = hashlib.sha256(path.read_bytes()).hexdigest()
            if old_digest != actual:
                raise ValueError(f"refusing to overwrite foreign Codex profile: {path}")
            if actual != digest and not dry_run:
                backup = path.with_name(
                    f".{path.name}.backup-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
                )
                _atomic_private_write(backup, path.read_bytes(), create_only=True)
                _atomic_private_write(path, content.encode("utf-8"))
        elif not dry_run:
            _write_v2_profile(path, content)
        current[name] = digest

    for name, digest in previous.items():
        if name in current:
            continue
        path = directory / f"{name}.config.toml"
        if not path.exists() and not path.is_symlink():
            continue
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"refusing to remove modified Codex profile: {path}")
        info = path.lstat()
        if (
            info.st_uid != os.getuid()
            or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) != 0o600
            or hashlib.sha256(path.read_bytes()).hexdigest() != digest
        ):
            raise ValueError(f"refusing to remove modified Codex profile: {path}")
        if not dry_run:
            backup = path.with_name(
                f".{path.name}.backup-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
            )
            _atomic_private_write(backup, path.read_bytes(), create_only=True)
            path.unlink()
    if not dry_run:
        payload = (
            json.dumps(
                {"schema": 1, "profiles": current}, sort_keys=True, indent=2
            ).encode()
            + b"\n"
        )
        _atomic_private_write(directory / V2_MANIFEST, payload)


def resolve_ollama_cloud_model():
    """Resolve the configured tier's Ollama Cloud model without failing setup."""
    try:
        slim_path = os.path.join(
            SCRIPT_DIR, "..", "configs", "opencode", "oh-my-opencode-slim.json"
        )
        registry = tier_registry.load_registry(slim_path)
        tier = os.environ.get("DOTFILES_OPENCODE_TIER") or registry["preset"]
        preset = tier_registry.get_preset(registry, tier)
        original_model = preset["orchestrator"]["model"]
        if not isinstance(original_model, str) or not original_model.startswith(
            "ollama-cloud/"
        ):
            note = (
                f"orchestrator model for tier {tier} is not ollama-cloud "
                f"({original_model}) — using default {DEFAULT_OLLAMA_CLOUD_MODEL}"
            )
            logger.warning(note)
            return DEFAULT_OLLAMA_CLOUD_MODEL, note
        model = ai_models.strip_provider_prefix(original_model)
        note = f"derived from tier {tier} ({original_model})"
        return model, note
    except Exception as exc:
        note = (
            f"could not derive Ollama Cloud model ({exc}) — using default "
            f"{DEFAULT_OLLAMA_CLOUD_MODEL}"
        )
        logger.warning(note)
        return DEFAULT_OLLAMA_CLOUD_MODEL, note


COPILOT_PROVIDER_CONFIG = """[model_providers.github-copilot]
name = "GitHub Copilot"
base_url = "https://api.githubcopilot.com/v1"
env_key = "GITHUB_TOKEN"
wire_api = "responses"
"""


LITELLM_PROVIDER_START = "# BEGIN DOTFILES MANAGED PROVIDER litellm"
LITELLM_PROVIDER_END = "# END DOTFILES MANAGED PROVIDER litellm"
LITELLM_PROVIDER_TEMPLATE = """# BEGIN DOTFILES MANAGED PROVIDER litellm
[model_providers.litellm]
name = "LiteLLM Proxy"
base_url = "{base_url}"
env_key = "LITELLM_CODEX_KEY"
wire_api = "responses"
# END DOTFILES MANAGED PROVIDER litellm
"""


def build_litellm_provider_config():
    """Build the litellm provider block when setup gate and proxy are active."""
    if (
        os.environ.get("DOTFILES_RUN_CODEX_SETUP", "0") != "1"
        or os.environ.get("DOTFILES_USE_LITELLM_PROXY", "0") != "1"
    ):
        return ""
    port = os.environ.get("LITELLM_PORT", "4000")
    return LITELLM_PROVIDER_TEMPLATE.format(base_url=f"http://127.0.0.1:{port}/v1")


def build_provider_config(local_model=""):
    config = BASE_PROVIDER_CONFIG
    providers = set(active_engine_pools())
    if local_model:
        providers.add(_model_parts(local_model)[0])
    for provider in sorted(providers):
        engine = resolve_engine(provider)
        endpoint = local_endpoint_for(provider, "openai") if engine else None
        if not engine or not endpoint or not engine["provider_config"]:
            continue
        base_url, api_key_env = endpoint
        profile_provider = engine["profile_provider"]
        config += (
            f'\n[model_providers.{profile_provider}]\nname = "Local {provider}"\n'
            f'base_url = "{base_url}"\nwire_api = "responses"\n'
        )
        if api_key_env and os.environ.get(api_key_env, "").strip():
            config += f'env_key = "{api_key_env}"\n'
    if os.environ.get("GITHUB_TOKEN", "").strip():
        config += "\n" + COPILOT_PROVIDER_CONFIG
    litellm_config = build_litellm_provider_config()
    if litellm_config:
        config += "\n" + litellm_config
    return config


def strip_managed_profiles(content):
    return strip_owned_block(content, PROFILES_START, PROFILES_END, "profiles")


def managed_litellm_profile(content):
    """Return the exact managed LiteLLM table section, including its line ending."""
    if PROFILES_START not in content or PROFILES_END not in content:
        return ""
    managed = content.split(PROFILES_START, 1)[1].split(PROFILES_END, 1)[0]
    lines = managed.splitlines(keepends=True)
    for index, line in enumerate(lines):
        if line.strip() == "[profiles.litellm]":
            end = index + 1
            while end < len(lines) and not re.match(
                r"^\s*\[[^]]+\]\s*(?:#.*)?(?:\r?\n)?$", lines[end]
            ):
                end += 1
            return "".join(lines[index:end])
    return ""


def _trusted_litellm_sidecar_model(config_dir):
    """Return the v2 litellm sidecar model only when ownership is verified."""
    if os.environ.get("DOTFILES_CODEX_PROFILES_V2", "0") != "1":
        return ""
    try:
        profiles = _read_v2_manifest(config_dir)
    except (OSError, ValueError):
        return ""
    digest = profiles.get("litellm")
    if not digest:
        return ""
    sidecar = Path(config_dir) / "litellm.config.toml"
    try:
        if sidecar.is_symlink():
            return ""
        info = sidecar.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) != 0o600
        ):
            return ""
        raw = sidecar.read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            return ""
        parsed = tomllib.loads(raw.decode("utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return ""
    if parsed.get("model_provider") == "litellm" and isinstance(
        parsed.get("model"), str
    ):
        return parsed["model"]
    return ""


def _installed_litellm_profile_model(config_dir, content):
    """Resolve the gateway profile's declared model from trusted managed state."""
    selected = selected_litellm_profile_model()
    if selected:
        return selected
    section = managed_litellm_profile(content)
    if section:
        parsed = tomllib.loads(section)
        model = parsed.get("profiles", {}).get("litellm", {}).get("model")
        if isinstance(model, str) and model:
            return model
    return _trusted_litellm_sidecar_model(config_dir)


def root_uses_gateway(content):
    """True when the root default is the managed LiteLLM provider block."""
    parsed = tomllib.loads(content)
    providers = parsed.get("model_providers", {})
    return (
        parsed.get("model_provider") == "litellm"
        and isinstance(providers, dict)
        and isinstance(providers.get("litellm"), dict)
    )


def served_gateway_models():
    """Live served IDs, or None when the gateway or key is unavailable."""
    try:
        key = read_private_client_key("codex")
    except ValueError as exc:
        logger.warning("Codex root-model check skipped: %s", exc)
        return None
    port = _configured_litellm_port() or 4000
    try:
        payload = fetch_loopback_models(port, key)
    except ValueError as exc:
        logger.warning("Codex root-model check skipped: %s", exc)
        return None
    models = set()
    for row in payload["data"]:
        if (
            not isinstance(row, dict)
            or not isinstance(row.get("id"), str)
            or not row["id"]
        ):
            logger.warning(
                "Codex root-model check skipped: live gateway catalogue is malformed"
            )
            return None
        models.add(row["id"])
    if not models:
        logger.warning(
            "Codex root-model check skipped: live gateway catalogue unavailable"
        )
        return None
    return models


def _skip_ws_only(text, index):
    while index < len(text) and text[index] in " \t\r":
        index += 1
    return index


def _skip_ws_comments(text, index):
    while index < len(text):
        if text[index] in " \t\r\n":
            index += 1
        elif text[index] == "#":
            newline = text.find("\n", index)
            index = len(text) if newline < 0 else newline + 1
        else:
            break
    return index


def _string_end(text, index):
    if text.startswith('"""', index):
        cursor = index + 3
        while cursor < len(text):
            if text[cursor] == "\\":
                cursor += 2
                continue
            if text.startswith('"""', cursor):
                run_end = cursor + 3
                while run_end < len(text) and text[run_end] == '"':
                    run_end += 1
                return run_end
            cursor += 1
        raise ValueError("unterminated multiline string")
    if text.startswith("'''", index):
        end = text.find("'''", index + 3)
        if end < 0:
            raise ValueError("unterminated multiline literal string")
        run_end = end + 3
        while run_end < len(text) and text[run_end] == "'":
            run_end += 1
        return run_end
    quote = text[index]
    cursor = index + 1
    while cursor < len(text):
        if quote == '"' and text[cursor] == "\\":
            cursor += 2
            continue
        if text[cursor] == quote:
            return cursor + 1
        if text[cursor] == "\n":
            raise ValueError("unterminated string")
        cursor += 1
    raise ValueError("unterminated string")


def _key_end(text, index):
    parts = []
    while True:
        index = _skip_ws_only(text, index)
        if index >= len(text):
            raise ValueError("missing root key")
        if text[index] in ('"', "'"):
            end = _string_end(text, index)
            parts.append(text[index + 1 : end - 1])
            index = end
        else:
            start = index
            while index < len(text) and (text[index].isalnum() or text[index] in "_-"):
                index += 1
            if index == start:
                raise ValueError("invalid root key")
            parts.append(text[start:index])
        index = _skip_ws_only(text, index)
        if index < len(text) and text[index] == ".":
            index += 1
            continue
        return ".".join(parts), index


def _value_end(text, index):
    index = _skip_ws_only(text, index)
    if index >= len(text):
        raise ValueError("missing root value")
    if text[index] in ('"', "'"):
        return _string_end(text, index)
    if text[index] in "[{":
        depth = 0
        cursor = index
        while cursor < len(text):
            char = text[cursor]
            if char in ('"', "'"):
                cursor = _string_end(text, cursor)
                continue
            if char == "#":
                newline = text.find("\n", cursor)
                cursor = len(text) if newline < 0 else newline + 1
                continue
            if char in "[{":
                depth += 1
                cursor += 1
                continue
            if char in "]}":
                depth -= 1
                cursor += 1
                if depth == 0:
                    return cursor
                continue
            cursor += 1
        raise ValueError("unterminated root array or inline table")
    start = index
    while index < len(text) and text[index] not in "\r\n#":
        index += 1
    while index > start and text[index - 1] in " \t":
        index -= 1
    return index


def _root_model_span(text):
    """Return the value span of the root-table model key, if present."""
    index = 0
    while True:
        index = _skip_ws_comments(text, index)
        if index >= len(text):
            return None
        if text[index] == "[":
            return None
        key, index = _key_end(text, index)
        index = _skip_ws_only(text, index)
        if index >= len(text) or text[index] != "=":
            raise ValueError("invalid root key assignment")
        value_start = _skip_ws_only(text, index + 1)
        value_end = _value_end(text, value_start)
        if key == "model":
            return value_start, value_end
        index = value_end


def _rewrite_root_model(content, target):
    """Replace only the root-table model value, preserving key formatting."""
    parsed = tomllib.loads(content)
    span = _root_model_span(content)
    if span is None:
        if "model" in parsed:
            return content, (
                "root model is present but could not be safely rewritten; "
                f"set {ROOT_MODEL_ENV} or edit it manually"
            )
        content = f'model = "{target}"\n' + content
    else:
        start, end = span
        content = content[:start] + f'"{target}"' + content[end:]
    if tomllib.loads(content).get("model") != target:
        raise ValueError("root model rewrite did not produce the target")
    return content, ""


def reconcile_root_model(config_dir, content, served_models, override=""):
    """Preserve a valid owner choice; repair only an unserved gateway root."""
    parsed = tomllib.loads(content)
    current = parsed.get("model")
    if not root_uses_gateway(content):
        return content, "root provider is not the managed gateway; model unchanged"
    if override:
        if override not in served_models:
            raise ValueError(
                f"{ROOT_MODEL_ENV} is not in the live served LiteLLM catalogue"
            )
        target, reason = override, ROOT_MODEL_ENV
    elif isinstance(current, str) and current in served_models:
        return content, f"root model {current} is served; unchanged"
    else:
        target = _installed_litellm_profile_model(config_dir, content)
        if not target:
            return (
                content,
                "root model is not served and no verified gateway profile target "
                f"exists; set {ROOT_MODEL_ENV} to an exact served alias",
            )
        if target not in served_models:
            raise ValueError(
                "managed litellm profile model is not in the live served "
                "catalogue; refusing an unverified root repair"
            )
        reason = "repairing an unserved gateway root"
    if target == current:
        return content, f"root model {current} already matches {reason}; unchanged"
    rewritten, failure = _rewrite_root_model(content, target)
    if failure:
        return content, failure
    return rewritten, f"root model {current!r} -> {target!r} ({reason})"


def strip_owned_block(content, start, end, table):
    lines = content.splitlines(keepends=True)
    starts = [i for i, line in enumerate(lines) if line.strip() == start]
    ends = [i for i, line in enumerate(lines) if line.strip() == end]
    if not starts and not ends:
        return content
    if len(starts) != 1 or len(ends) != 1 or starts[0] >= ends[0]:
        raise ValueError(f"ambiguous managed {table} markers")
    owned = tomllib.loads("".join(lines[starts[0] + 1 : ends[0]]))
    if set(owned) != {table}:
        raise ValueError(f"managed {table} markers enclose unrelated settings")
    return "".join(lines[: starts[0]] + lines[ends[0] + 1 :])


def reconcile_litellm_provider(content, enabled):
    """Reconcile the marked provider without modifying unowned TOML."""
    start_marker, end_marker = LITELLM_PROVIDER_START, LITELLM_PROVIDER_END
    lines = content.splitlines(keepends=True)
    starts = [i for i, line in enumerate(lines) if line.strip() == start_marker]
    ends = [i for i, line in enumerate(lines) if line.strip() == end_marker]
    if starts or ends:
        if len(starts) != 1 or len(ends) != 1 or starts[0] >= ends[0]:
            raise ValueError("ambiguous managed LiteLLM provider markers")
        try:
            marked = tomllib.loads("".join(lines[starts[0] + 1 : ends[0]]))
        except tomllib.TOMLDecodeError as exc:
            raise ValueError("invalid managed LiteLLM provider block") from exc
        if set(marked) != {"model_providers"} or set(marked["model_providers"]) != {
            "litellm"
        }:
            raise ValueError("managed markers do not enclose only the LiteLLM provider")
        content = "".join(lines[: starts[0]] + lines[ends[0] + 1 :])
    try:
        parsed = tomllib.loads(content)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"refusing invalid existing Codex TOML: {exc}") from exc
    if "litellm" in parsed.get("model_providers", {}):
        raise ValueError("refusing to overwrite unmanaged model_providers.litellm")
    if not enabled:
        return content
    block = build_litellm_provider_config().rstrip()
    return content.rstrip() + ("\n\n" if content.strip() else "") + block + "\n"


def build_summary_lines(
    config, config_path, ollama_cloud_model, note, local_model, root_note=""
):
    """Summarize the provider/profile configuration that was actually written."""
    lines = ["Codex providers configured!", "", f"Configuration: {config_path}"]
    for match in re.finditer(
        r"\[model_providers\.([^\]]+)\]\n(.*?)(?=\n\[|\Z)", config, re.DOTALL
    ):
        section = match.group(2)
        base_url = re.search(r'^base_url = "([^"]+)"', section, re.MULTILINE)
        wire_api = re.search(r'^wire_api = "([^"]+)"', section, re.MULTILINE)
        lines.append(
            f"  • {match.group(1)}: {base_url.group(1) if base_url else 'built-in'}"
            f" — {wire_api.group(1) if wire_api else 'native'}"
        )
    profiles = re.findall(r"\[profiles\.([^\]]+)\]", config)
    lines.append(f"  • profiles: {', '.join(profiles)}")
    parsed = tomllib.loads(config)
    root_provider = parsed.get("model_provider")
    lines.append(f"  • root provider: {root_provider or 'unset (Codex default)'}")
    if root_note:
        lines.append(f"  • root model: {parsed.get('model') or 'unset'} — {root_note}")
    profiles = parsed.get("profiles", {})
    if "litellm" in profiles:
        lines.append("  • opt-in profile: litellm")
        lines.append(
            "  • runtime profile selection: unknown (not read from configuration)"
        )
    if "litellm" in parsed.get("model_providers", {}) and root_provider != "litellm":
        lines.append(
            "  • note: model_providers.litellm is managed but not the root default; "
            'set model_provider = "litellm" manually to route the default through '
            "the gateway (owner-controlled switch)"
        )
    provider, model = _model_parts(local_model) if local_model else ("ollama", "none")
    lines.append(f"  • local profile: {model} via {provider}")
    lines.extend(
        [
            f"  • ollama-cloud model: {ollama_cloud_model} ({note})",
            "",
            "Switch providers at runtime:",
            "  codex -c model_provider=meridian -m claude-sonnet-5-5",
            f"  codex -c model_provider=ollama-cloud -m {ollama_cloud_model}",
            f"  codex -c model_provider={provider} -m {model}",
            "",
            "Configure script complete!",
        ]
    )
    return lines


def main():
    parser = argparse.ArgumentParser(
        description="Configure model providers in the Codex CLI configuration."
    )
    add_common_args(parser, no_backup=True)
    args = parser.parse_args()

    # Load ~/.env so standalone runs see gate/endpoint vars (OMLX_* etc.);
    # inside make deploy the parent environment already carries them.
    load_env()

    ollama_cloud_model, ollama_cloud_model_note = resolve_ollama_cloud_model()
    local_model = resolve_local_model()

    config_dir = os.path.expanduser("~/.codex")
    config_path = os.path.join(config_dir, "config.toml")

    try:
        if os.path.exists(config_path):
            with open(config_path, "r", encoding="utf-8") as config_file:
                content = config_file.read()
        else:
            content = ""
        original_content = content

        preserved_litellm_profile = ""
        if not os.environ.get("DOTFILES_CODEX_LITELLM_MODEL", ""):
            preserved_litellm_profile = managed_litellm_profile(content)
            if preserved_litellm_profile:
                if not build_litellm_provider_config():
                    raise ValueError(
                        "existing managed Codex LiteLLM profile requires its provider; "
                        "refusing gate-off regeneration rather than orphaning it. "
                        "Re-enable the Codex LiteLLM gateway or reconcile the "
                        "managed profile explicitly"
                    )
                logger.info(
                    "existing managed Codex LiteLLM profile preserved; set "
                    "DOTFILES_CODEX_LITELLM_MODEL to regenerate it with an exact served alias"
                )

        # Remove only the marked block before legacy provider cleanup.
        content = reconcile_litellm_provider(content, False)
        provider_start = "# BEGIN DOTFILES MANAGED PROVIDERS"
        provider_end = "# END DOTFILES MANAGED PROVIDERS"
        content = strip_owned_block(
            content, provider_start, provider_end, "model_providers"
        )
        profiles_v2 = os.environ.get("DOTFILES_CODEX_PROFILES_V2", "0") == "1"
        content = strip_managed_profiles(content)
        new_content = content.rstrip()
        if new_content:
            new_content += "\n\n"
        base_providers = build_provider_config(local_model)
        litellm_config = build_litellm_provider_config()
        if litellm_config:
            content = reconcile_litellm_provider(content, True)
            base_providers = base_providers.replace(litellm_config, "")
            new_content = content.rstrip()
            if new_content:
                new_content += "\n\n"
        generated_profiles = (
            ""
            if profiles_v2
            else build_profiles_config(
                ollama_cloud_model, local_model, preserved_litellm_profile
            )
        )
        existing = tomllib.loads(content)
        if profiles_v2 and (
            existing.get("profile") is not None or "profiles" in existing
        ):
            raise ValueError(
                "Codex v2 cannot use unmanaged legacy profile selectors or "
                "[profiles.*] tables; back up and migrate those owner entries "
                "manually before enabling sidecars"
            )
        for table, generated in (
            ("model_providers", base_providers),
            ("profiles", generated_profiles),
        ):
            collisions = set(existing.get(table, {})) & set(
                tomllib.loads(generated).get(table, {})
            )
            if collisions:
                sections = ", ".join(f"[{table}.{name}]" for name in sorted(collisions))
                raise ValueError(
                    f"unmanaged {table} collision: {sections}. Back up config.toml, "
                    "review only these sections, then manually remove or rename "
                    "approved legacy sections and rerun. Preserve ambiguous sections; "
                    "no automatic migration was performed."
                )
        new_content += f"{provider_start}\n{base_providers.rstrip()}\n{provider_end}"
        # Provider composition appends LiteLLM once, after legacy cleanup.
        if generated_profiles:
            new_content += "\n\n" + generated_profiles.rstrip()
        tomllib.loads(new_content)

        root_note = "root provider is not the managed gateway; model unchanged"
        if root_uses_gateway(new_content):
            served = served_gateway_models()
            if served is None:
                root_note = (
                    "root model left unchanged: live served catalogue unavailable"
                )
            else:
                new_content, root_note = reconcile_root_model(
                    config_dir,
                    new_content,
                    served,
                    os.environ.get(ROOT_MODEL_ENV, ""),
                )
                tomllib.loads(new_content)

        sidecars = {}
        if profiles_v2:
            sidecars = build_v2_profiles(ollama_cloud_model, local_model)
            for name, values in sidecars.items():
                sidecars[name] = f"# Generated by configure-codex.py\n{values}"
                parsed_sidecar = tomllib.loads(sidecars[name])
                if (
                    not isinstance(parsed_sidecar.get("model"), str)
                    or not isinstance(parsed_sidecar.get("model_provider"), str)
                    or set(parsed_sidecar)
                    - {"model", "model_provider", "model_reasoning_effort"}
                ):
                    raise ValueError(
                        f"invalid generated Codex v2 profile fields: {name}"
                    )

        previous_sidecars = _read_v2_manifest(config_dir) if profiles_v2 else {}
        if profiles_v2:
            # Preflight *all* profile ownership checks before touching even the
            # managed root block. Dry-run must perform the same refusal checks.
            _reconcile_v2_profiles(config_dir, sidecars, previous_sidecars, True)
        desired_digests = {
            name: hashlib.sha256(content.encode("utf-8")).hexdigest()
            for name, content in sidecars.items()
        }
        sidecar_changed = profiles_v2 and (
            previous_sidecars != desired_digests
            or any(
                not (Path(config_dir) / f"{name}.config.toml").is_file()
                or hashlib.sha256(
                    (Path(config_dir) / f"{name}.config.toml").read_bytes()
                ).hexdigest()
                != digest
                for name, digest in desired_digests.items()
            )
        )
        if new_content == original_content and not sidecar_changed:
            logger.info(f"Providers already configured in {config_path}")
        elif args.dry_run:
            logger.info(f"Would configure providers in {config_path}")
        else:
            os.makedirs(config_dir, exist_ok=True)
            if new_content != original_content:
                if os.path.exists(config_path) and not args.no_backup:
                    backup_path = backup_file(config_path, enabled=True)
                    if backup_path:
                        logger.info(f"Backed up existing config.toml to {backup_path}")
                write_text_file(config_path, new_content, backup=False)
            if profiles_v2 and sidecar_changed:
                _reconcile_v2_profiles(config_dir, sidecars, previous_sidecars, False)
            logger.info(f"Codex configuration written to {config_path}")
    except (OSError, ValueError) as exc:
        logger.critical(f"Failed to update Codex configuration: {exc}")
        sys.exit(1)

    summary_lines = build_summary_lines(
        new_content,
        config_path,
        ollama_cloud_model,
        ollama_cloud_model_note,
        local_model,
        root_note,
    )
    logger.info("\n".join(summary_lines))


if __name__ == "__main__":
    main()
