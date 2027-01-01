#!/usr/bin/env python3
"""Generate managed $VIBE_HOME/config.d/*.toml fragments for Mistral Vibe.

Creates dotfiles-managed Vibe configuration fragments with a strict SHA-256
ownership manifest for safe upgrades and retirement. Never mutates user-owned
~/.vibe/config.toml or unrelated user content.

Usage:
    configure-vibe.py [--dry-run] [--check] [--retire] [--force]
                      [--mode global|project] [--project-dir PATH]
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

SELF = os.path.realpath(__file__)
SCRIPT_DIR = os.path.dirname(SELF)
DOTFILES_DIR = os.path.dirname(SCRIPT_DIR)
LIB_DIR = os.path.join(SCRIPT_DIR, "lib")

if LIB_DIR not in sys.path:
    sys.path.insert(0, LIB_DIR)

import logger  # noqa: E402
from cli_helpers import add_common_args  # noqa: E402

HOME = Path.home()
VIBE_HOME = Path(os.environ.get("VIBE_HOME", HOME / ".vibe"))
CONFIG_D_DIR = VIBE_HOME / "config.d"
MANIFEST_FILENAME = ".dotfiles-manifest.json"
AGENTS_MD = VIBE_HOME / "AGENTS.md"

AGENTS_MARKER_START = "<!-- VIBE_GUIDANCE_START -->"
AGENTS_MARKER_END = "<!-- VIBE_GUIDANCE_END -->"
_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
_ENV_REF_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")

FRAGMENTS = {
    "10-dotfiles-core.toml": {
        "description": "Advisory defaults: telemetry off",
        "content": """# Managed by configure-vibe.py — do not edit
# Advisory defaults for Mistral Vibe CLI and Desktop Local Code.

enable_telemetry = false
""",
    },
    "20-dotfiles-providers.toml": {
        "description": "Provider endpoint notes",
        "content": """# Managed by configure-vibe.py — do not edit
# Provider endpoint reference for Mistral Vibe.
# Provider routes are selected through Vibe's own configuration; this
# fragment is comments-only and does not force a provider or region.
""",
    },
    "30-dotfiles-mcps.toml": {
        "description": "MCP servers from configs/mcp/global-mcps.json",
        "content": None,
    },
}

AGENTS_BLOCK = f"""{AGENTS_MARKER_START}
<!-- Managed by configure-vibe.py — do not edit between markers -->
## Mistral Vibe Integration

This section is managed by the dotfiles repository.

- Vibe CLI and Desktop Local Code share $VIBE_HOME configuration
- Managed config fragments live in $VIBE_HOME/config.d/
- Skills are discovered from ~/.agents/skills
- MCP servers are projected from the repository's canonical MCP registry

For details, see docs/vibe.md in the dotfiles repository.
{AGENTS_MARKER_END}
"""


class ConfigError(Exception):
    """A fail-closed configuration or ownership error."""


class RecoveryError(Exception):
    """The operation failed and rollback could not fully restore prior state."""


START_BYTES = AGENTS_MARKER_START.encode("utf-8")
END_BYTES = AGENTS_MARKER_END.encode("utf-8")


def _agents_block_bytes(newline: bytes) -> bytes:
    return AGENTS_BLOCK.encode("utf-8").replace(b"\n", newline)


def _newline_for(data: bytes) -> bytes:
    return b"\r\n" if b"\r\n" in data else b"\n"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(8192), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _is_reparse(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        is_junction = getattr(path, "is_junction", None)
        return bool(is_junction and is_junction())
    except OSError:
        return True


def is_symlink(path: Path) -> bool:
    """Backward-compatible predicate covering symlinks and Windows junctions."""
    return _is_reparse(path)


def _assert_safe_path(path: Path, *, root: Path) -> None:
    """Reject symlinked/reparse ancestors and leaf paths outside the root."""
    if _is_reparse(root):
        raise ConfigError(f"Refusing to use symlinked/reparse Vibe home: {root}")
    try:
        resolved_root = root.resolve()
        resolved_path = path.resolve(strict=False)
        resolved_path.relative_to(resolved_root)
    except (OSError, ValueError) as error:
        raise ConfigError(f"Path escapes Vibe home: {path}") from error
    current = root
    parts = path.relative_to(root).parts
    for part in parts:
        current = current / part
        if current.exists() or current.is_symlink():
            if _is_reparse(current):
                raise ConfigError(f"Refusing to use symlinked/reparse path: {current}")


def _check_fragment_name(filename: str) -> None:
    if (
        not isinstance(filename, str)
        or filename not in FRAGMENTS
        or Path(filename).name != filename
        or "/" in filename
        or "\\" in filename
        or ".." in filename
    ):
        raise ConfigError(f"Manifest contains unmanaged fragment name: {filename!r}")


def validate_manifest(manifest: Any) -> dict[str, dict[str, str]]:
    if not isinstance(manifest, dict):
        raise ConfigError("Manifest root must be a JSON object")
    normalized: dict[str, dict[str, str]] = {}
    for filename, entry in manifest.items():
        _check_fragment_name(filename)
        if not isinstance(entry, dict):
            raise ConfigError(f"Manifest entry for {filename} must be an object")
        digest = entry.get("sha256")
        if not isinstance(digest, str) or not _DIGEST_RE.fullmatch(digest):
            raise ConfigError(f"Manifest entry for {filename} has invalid sha256")
        extra = set(entry) - {"sha256", "description"}
        if extra:
            raise ConfigError(
                f"Manifest entry for {filename} has unsupported keys: {sorted(extra)}"
            )
        description = entry.get("description", "")
        if not isinstance(description, str):
            raise ConfigError(f"Manifest description for {filename} must be text")
        normalized[filename] = {"sha256": digest, "description": description}
    return normalized


def _manifest_path() -> Path:
    return VIBE_HOME / MANIFEST_FILENAME


def load_manifest() -> dict[str, dict[str, str]]:
    path = _manifest_path()
    if not path.exists() and not path.is_symlink():
        return {}
    _assert_safe_path(path, root=VIBE_HOME)
    if not path.is_file():
        raise ConfigError(f"Manifest is not a regular file: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ConfigError(f"Could not read manifest at {path}: {error}") from error
    return validate_manifest(data)


def _atomic_write(path: Path, content: str | bytes, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = content.encode("utf-8") if isinstance(content, str) else content
    fd, temp_path = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(temp_path, path)
        os.chmod(path, mode)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)


def _safe_backup_destination(path: Path) -> Path:
    destination = Path(str(path) + ".bak")
    _assert_safe_path(destination, root=VIBE_HOME)
    if destination.exists() or destination.is_symlink():
        if _is_reparse(destination) or not destination.is_file():
            raise ConfigError(
                f"Refusing unsafe backup destination (symlink/non-file): {destination}"
            )
    return destination


def _safe_backup(path: Path) -> Path:
    """Atomically copy path to a validated non-reparse .bak destination."""
    import shutil

    destination = _safe_backup_destination(path)
    if _is_reparse(path) or not path.is_file():
        raise ConfigError(f"Refusing backup of unsafe source: {path}")
    mode = path.stat().st_mode & 0o777
    fd, temp_path = tempfile.mkstemp(
        dir=destination.parent, prefix=f".{destination.name}."
    )
    try:
        os.fchmod(fd, mode)
        with open(path, "rb") as source, os.fdopen(fd, "wb") as handle:
            shutil.copyfileobj(source, handle)
        os.replace(temp_path, destination)
        os.chmod(destination, mode)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)
    return destination


def save_manifest(manifest: dict[str, dict[str, str]]) -> None:
    normalized = validate_manifest(manifest)
    _assert_safe_path(_manifest_path(), root=VIBE_HOME)
    _atomic_write(
        _manifest_path(),
        json.dumps(normalized, indent=2) + "\n",
        0o600,
    )


def _load_configure_mcp_tool():
    path = Path(DOTFILES_DIR) / "scripts" / "configure-mcp-tool.py"
    spec = importlib.util.spec_from_file_location("configure_mcp_tool_vibe", path)
    if spec is None or spec.loader is None:
        raise ConfigError(f"Canonical MCP resolver unavailable: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _toml_inline_table(values: dict[str, str]) -> str:
    items = ", ".join(
        f"{key} = {_toml_string(str(value))}" for key, value in values.items()
    )
    return "{ " + items + " }"


def _vibe_auth_from_headers(headers: Any) -> tuple[dict[str, str] | None, str | None]:
    if not isinstance(headers, dict) or not headers:
        return None, None
    env_refs = []
    literal_headers: dict[str, str] = {}
    for header, raw_value in headers.items():
        header = str(header).strip()
        value = str(raw_value)
        if not header:
            return None, "empty header name"
        matches = _ENV_REF_RE.findall(value)
        if not matches:
            literal_headers[header] = value
            continue
        if len(matches) != 1 or value.count("${") != 1:
            return None, f"header {header!r} requires multiple environment references"
        variable = matches[0]
        api_key_format = value.replace(f"${{{variable}}}", "{token}")
        env_refs.append(
            {
                "api_key_env": variable,
                "api_key_header": header,
                "api_key_format": api_key_format,
            }
        )
    if len(env_refs) > 1:
        return None, "multiple environment-referenced headers are unsupported"
    if env_refs:
        auth = {"type": "static", **env_refs[0]}
        if literal_headers:
            auth["headers"] = literal_headers
        return auth, None
    return {"type": "static", "headers": literal_headers}, None


def _render_mcp_entry(template: dict) -> tuple[list[str] | None, str | None]:
    if not isinstance(template, dict):
        return None, "template is not an object"
    name = template.get("name")
    if not isinstance(name, str) or not name.strip():
        return None, "template has no name"
    kind = template.get("type")
    lines = ["[[mcp_servers]]", f"name = {_toml_string(name)}"]
    if kind == "url":
        url = template.get("url")
        if not isinstance(url, str) or not url:
            return None, "url template has no url"
        lines.extend(
            [
                'transport = "streamable-http"',
                f"url = {_toml_string(url)}",
            ]
        )
        auth, error = _vibe_auth_from_headers(template.get("headers"))
        if error:
            return None, error
        if auth:
            fields = []
            for key, value in auth.items():
                if key == "headers":
                    continue
                fields.append(f"{key} = {_toml_string(str(value))}")
            if auth.get("headers"):
                fields.append(f"headers = {_toml_inline_table(auth['headers'])}")
            lines.append("auth = { " + ", ".join(fields) + " }")
        lines.append("")
        return lines, None
    if kind == "command":
        command = template.get("command")
        if isinstance(command, list):
            if not command or not all(isinstance(part, str) for part in command):
                return None, "command template has invalid command array"
            command_line = "[" + ", ".join(_toml_string(part) for part in command) + "]"
        elif isinstance(command, str) and command:
            command_line = _toml_string(command)
        else:
            return None, "command template has no command"
        if template.get("protocol"):
            return None, f"unsupported protocol field {template['protocol']!r}"
        lines.extend(['transport = "stdio"', f"command = {command_line}"])
        args = template.get("args", [])
        if args:
            if not isinstance(args, list) or not all(
                isinstance(arg, str) for arg in args
            ):
                return None, "command template has invalid args"
            lines.append(
                "args = [" + ", ".join(_toml_string(arg) for arg in args) + "]"
            )
        env = template.get("env")
        if env:
            if not isinstance(env, dict):
                return None, "command template has invalid env"
            for key, value in env.items():
                if not isinstance(key, str) or not key:
                    return None, "command template has invalid env name"
                text = str(value)
                if "${" in text:
                    return (
                        None,
                        f"env {key!r} uses runtime interpolation unsupported by Vibe stdio",
                    )
            clean_env = {str(key): str(value) for key, value in env.items()}
            lines.append(f"env = {_toml_inline_table(clean_env)}")
        cwd = template.get("cwd")
        if cwd:
            lines.append(f"cwd = {_toml_string(str(cwd))}")
        lines.append("")
        return lines, None
    return None, f"unsupported template type {kind!r}"


def generate_mcp_toml(report: list[str] | None = None) -> str:
    """Project the registry-selected global Vibe MCP servers into TOML."""
    repo_root = Path(DOTFILES_DIR)
    global_mcps_path = repo_root / "configs" / "mcp" / "global-mcps.json"
    templates_dir = str(repo_root / "configs" / "mcp" / "templates")
    try:
        registry = json.loads(global_mcps_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ConfigError(
            f"Could not read MCP registry {global_mcps_path}: {error}"
        ) from error
    tools = registry.get("tools", {})
    tool_config = tools.get("vibe") if isinstance(tools, dict) else None
    if not isinstance(tool_config, dict):
        raise ConfigError("MCP registry has no tools.vibe entry")
    resolver = _load_configure_mcp_tool()
    template_names = [
        item["template"]
        for item in tool_config.get("mcp_servers", [])
        if isinstance(item, dict) and isinstance(item.get("template"), str)
    ]
    if not template_names:
        raise ConfigError("MCP registry tools.vibe selects no templates")
    missing = [
        name
        for name in template_names
        if not (Path(templates_dir) / f"{name}.json").exists()
    ]
    defs = resolver.resolve_defs_list(
        templates_dir, template_names, tool_config, "global", resolve_env=False
    )
    if missing and report is not None:
        report.append("missing templates: " + ", ".join(sorted(missing)))
    if registry.get("project_mcp_templates") and report is not None:
        report.append(
            "project MCP templates withheld from global config (project scope is unsupported by this generator)"
        )
    lines = [
        "# Managed by configure-vibe.py — do not edit",
        "# MCP servers projected from configs/mcp/global-mcps.json (Vibe global scope)",
    ]
    for missing_name in sorted(missing):
        lines.append(
            f"# Unsupported/disabled MCP entry {missing_name}: template missing"
        )
    for template in defs:
        rendered, error = _render_mcp_entry(template)
        if error:
            logger.warning(
                "Disabling unsupported Vibe MCP server %s: %s",
                template.get("name", "<unknown>"),
                error,
            )
            lines.append(
                f"# Unsupported/disabled MCP entry {template.get('name', '<unknown>')}: {error}"
            )
            continue
        lines.extend(rendered)
    return "\n".join(lines).rstrip() + "\n"


def _fragment_content(filename: str, spec: dict) -> str:
    content = spec["content"]
    if content is None and filename == "30-dotfiles-mcps.toml":
        report: list[str] = []
        rendered = generate_mcp_toml(report)
        return rendered
    if not isinstance(content, str) or not content.strip():
        raise ConfigError(f"No content for fragment: {filename}")
    return content


def _agents_new_text() -> tuple[bool, bytes]:
    """Return (needs_change, bytes) after byte-preserving AGENTS.md surgery."""
    if not AGENTS_MD.exists() and not AGENTS_MD.is_symlink():
        return True, _agents_block_bytes(b"\n")
    _assert_safe_path(AGENTS_MD, root=VIBE_HOME)
    if not AGENTS_MD.is_file():
        raise ConfigError(f"AGENTS.md is not a regular file: {AGENTS_MD}")
    try:
        data = AGENTS_MD.read_bytes()
    except OSError as error:
        raise ConfigError(f"Could not read {AGENTS_MD}: {error}") from error
    start_count = data.count(START_BYTES)
    end_count = data.count(END_BYTES)
    if start_count == 0 and end_count == 0:
        newline = _newline_for(data)
        block = _agents_block_bytes(newline)
        if not data:
            new_data = block
        elif data.endswith(b"\n"):
            new_data = data + block
        else:
            new_data = data + newline + block
        return new_data != data, new_data
    if start_count != 1 or end_count != 1:
        raise ConfigError(
            "AGENTS.md has malformed or duplicate managed markers; refusing to edit"
        )
    start = data.find(START_BYTES)
    end = data.find(END_BYTES)
    if end < start:
        raise ConfigError("AGENTS.md managed markers are out of order")
    end += len(END_BYTES)
    existing_block = data[start:end]
    newline = (
        _newline_for(existing_block)
        if b"\r\n" in existing_block
        else _newline_for(data)
    )
    block = _agents_block_bytes(newline)
    remainder = data[end:]
    if remainder.startswith(b"\r\n"):
        remainder = remainder[2:]
    elif remainder.startswith(b"\n"):
        remainder = remainder[1:]
    new_data = data[:start] + block + remainder
    return new_data != data, new_data


def _strip_agents_text() -> tuple[bool, bytes | None]:
    if not AGENTS_MD.exists() and not AGENTS_MD.is_symlink():
        return False, None
    _assert_safe_path(AGENTS_MD, root=VIBE_HOME)
    if not AGENTS_MD.is_file():
        raise ConfigError(f"AGENTS.md is not a regular file: {AGENTS_MD}")
    data = AGENTS_MD.read_bytes()
    start_count = data.count(START_BYTES)
    end_count = data.count(END_BYTES)
    if start_count == 0 and end_count == 0:
        return False, None
    if start_count != 1 or end_count != 1:
        raise ConfigError("AGENTS.md has malformed or duplicate managed markers")
    start = data.find(START_BYTES)
    end = data.find(END_BYTES)
    if end < start:
        raise ConfigError("AGENTS.md managed markers are out of order")
    end += len(END_BYTES)
    remainder = data[end:]
    if remainder.startswith(b"\r\n"):
        remainder = remainder[2:]
    elif remainder.startswith(b"\n"):
        remainder = remainder[1:]
    return True, data[:start] + remainder


def _plan_install(force: bool) -> tuple[list[dict], dict[str, str], bool, str | None]:
    manifest = load_manifest()
    desired = {
        filename: _fragment_content(filename, spec)
        for filename, spec in FRAGMENTS.items()
    }
    operations: list[dict] = []
    new_manifest = dict(manifest)
    for filename, spec in FRAGMENTS.items():
        path = CONFIG_D_DIR / filename
        _assert_safe_path(path, root=VIBE_HOME)
        content = desired[filename]
        wanted_hash = sha256_text(content)
        existing = path.exists()
        owned = manifest.get(filename)
        description = spec["description"]
        if not existing:
            operations.append(
                {"path": path, "content": content, "backup": False, "mode": 0o600}
            )
            new_manifest[filename] = {
                "sha256": wanted_hash,
                "description": description,
            }
            continue
        if not path.is_file():
            raise ConfigError(f"Managed fragment path is not a regular file: {path}")
        current_hash = sha256_file(path)
        if owned is not None:
            owned_hash = owned["sha256"]
            if current_hash == wanted_hash:
                new_manifest[filename] = {
                    "sha256": wanted_hash,
                    "description": description,
                }
                continue
            if current_hash != owned_hash and not force:
                raise ConfigError(
                    f"Refusing to overwrite drifted managed fragment: {path} (use --force)"
                )
            operations.append(
                {
                    "path": path,
                    "content": content,
                    "backup": True,
                    "mode": path.stat().st_mode & 0o777,
                }
            )
            new_manifest[filename] = {
                "sha256": wanted_hash,
                "description": description,
            }
            continue
        if not force:
            raise ConfigError(
                f"Refusing to adopt or overwrite unowned fragment: {path} (use --force to back up and replace)"
            )
        operations.append(
            {
                "path": path,
                "content": content,
                "backup": True,
                "mode": path.stat().st_mode & 0o777,
            }
        )
        new_manifest[filename] = {
            "sha256": wanted_hash,
            "description": description,
        }
    agents_changed, agents_text = _agents_new_text()
    if agents_changed:
        existing_mode = (
            AGENTS_MD.stat().st_mode & 0o777 if AGENTS_MD.exists() else 0o600
        )
        operations.append(
            {
                "path": AGENTS_MD,
                "content": agents_text,
                "backup": AGENTS_MD.exists(),
                "mode": existing_mode,
            }
        )
    return operations, new_manifest, agents_changed, new_manifest != manifest


def _restore_snapshot(path: Path, previous: tuple[bytes, int] | None) -> None:
    if previous is None:
        if path.exists() or path.is_symlink():
            path.unlink()
        return
    data, mode = previous
    fd, temp_path = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.restore.")
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(temp_path, path)
        os.chmod(path, mode)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)


def _apply_operations(
    operations: list[dict], manifest: dict[str, dict[str, str]]
) -> None:
    """Apply writes atomically with rollback of files, directories and manifest."""
    snapshots: dict[Path, tuple[bytes, int] | None] = {}
    for operation in operations:
        path = operation["path"]
        snapshots[path] = (
            (path.read_bytes(), path.stat().st_mode & 0o777) if path.exists() else None
        )
    manifest_path = _manifest_path()
    snapshots[manifest_path] = (
        (manifest_path.read_bytes(), manifest_path.stat().st_mode & 0o777)
        if manifest_path.exists()
        else None
    )
    backup_targets = [
        operation["path"]
        for operation in operations
        if operation["backup"] and not operation.get("no_backup")
    ]
    # Preflight every backup destination before creating any directory or file.
    for path in backup_targets:
        _safe_backup_destination(path)
    try:
        backups = [_safe_backup(path) for path in backup_targets]
    except Exception as error:
        raise ConfigError(f"Refusing mutation: backup failed: {error}") from error
    directory_snapshots: list[tuple[Path, bool, int | None]] = []
    seen_dirs: set[Path] = set()

    def _add_missing_chain(directory: Path) -> None:
        missing = []
        current = directory
        while not current.exists() and not current.is_symlink():
            missing.append(current)
            if current.parent == current:
                break
            current = current.parent
        for missing_dir in reversed(missing):
            if missing_dir not in seen_dirs:
                directory_snapshots.append((missing_dir, False, None))
                seen_dirs.add(missing_dir)

    for directory in (VIBE_HOME, CONFIG_D_DIR):
        if directory.exists() or directory.is_symlink():
            if _is_reparse(directory) or not directory.is_dir():
                raise ConfigError(
                    f"Refusing unsafe configuration directory: {directory}"
                )
        _add_missing_chain(directory)
    if CONFIG_D_DIR.exists() and CONFIG_D_DIR not in seen_dirs:
        directory_snapshots.append(
            (CONFIG_D_DIR, True, CONFIG_D_DIR.stat().st_mode & 0o777)
        )
        seen_dirs.add(CONFIG_D_DIR)

    def _restore_directories() -> list[str]:
        directory_errors: list[str] = []
        for directory, existed, mode in reversed(directory_snapshots):
            try:
                if existed and mode is not None:
                    if not directory.is_dir():
                        raise OSError("expected directory is missing")
                    os.chmod(directory, mode)
                else:
                    if directory.exists() and directory.is_dir():
                        directory.rmdir()
                    elif directory.exists():
                        raise OSError("unexpected non-directory path")
            except OSError as restore_error:
                directory_errors.append(f"{directory}: {restore_error}")
        return directory_errors

    try:
        for directory, existed, _ in directory_snapshots:
            if not existed:
                directory.mkdir()
        os.chmod(CONFIG_D_DIR, 0o700)
    except Exception as error:
        recovery_errors = _restore_directories()
        if recovery_errors:
            raise RecoveryError(
                f"{error}; directory rollback incomplete: " + "; ".join(recovery_errors)
            ) from error
        raise ConfigError(
            f"Could not prepare Vibe config directory: {error}"
        ) from error

    replaced: list[Path] = []
    try:
        for operation in operations:
            replaced.append(operation["path"])
            _atomic_write(operation["path"], operation["content"], operation["mode"])
        replaced.append(manifest_path)
        save_manifest(manifest)
    except Exception as error:
        recovery_errors = []
        for path in reversed(replaced):
            try:
                _restore_snapshot(path, snapshots.get(path))
            except Exception as restore_error:
                recovery_errors.append(f"{path}: {restore_error}")
        recovery_errors.extend(_restore_directories())
        if recovery_errors:
            raise RecoveryError(
                f"{error}; rollback incomplete: " + "; ".join(recovery_errors)
            ) from error
        raise
    if backups:
        logger.info(f"Backed up {len(backups)} file(s) before replacement")


def _audit() -> int:
    errors = 0
    try:
        manifest = load_manifest()
    except ConfigError as error:
        logger.error(str(error))
        return 1
    if not manifest:
        logger.error("No valid manifest found — Vibe configuration is not managed")
        errors += 1
    for filename, spec in FRAGMENTS.items():
        path = CONFIG_D_DIR / filename
        try:
            _assert_safe_path(path, root=VIBE_HOME)
        except ConfigError as error:
            logger.error(str(error))
            errors += 1
            continue
        if not path.exists():
            logger.warning(f"Missing managed fragment: {path}")
            errors += 1
            continue
        if not path.is_file():
            logger.error(f"Managed fragment is not a regular file: {path}")
            errors += 1
            continue
        try:
            desired = _fragment_content(filename, spec)
        except ConfigError as error:
            logger.error(str(error))
            errors += 1
            continue
        current = sha256_file(path)
        wanted = sha256_text(desired)
        if current != wanted:
            logger.warning(f"Drift detected against desired content: {path}")
            errors += 1
        entry = manifest.get(filename)
        if entry is None:
            logger.error(f"File is not owned by the manifest: {path}")
            errors += 1
        elif entry["sha256"] != current:
            logger.error(f"Manifest ownership hash mismatch: {path}")
            errors += 1
    try:
        needs_change, _ = _agents_new_text()
        if needs_change:
            if not AGENTS_MD.exists():
                logger.error(f"Missing managed AGENTS.md: {AGENTS_MD}")
            else:
                logger.error(f"AGENTS.md managed block drift: {AGENTS_MD}")
            errors += 1
    except ConfigError as error:
        logger.error(str(error))
        errors += 1
    return 1 if errors else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    add_common_args(parser, no_backup=True)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Audit drift without writing (exit 1 if drift)",
    )
    parser.add_argument(
        "--retire", action="store_true", help="Remove managed fragments"
    )
    parser.add_argument(
        "--force", action="store_true", help="Override drift refusal (creates backup)"
    )
    parser.add_argument(
        "--mode",
        choices=["global", "project"],
        default="global",
        help="Vibe configuration scope (project scope is unsupported and reports)",
    )
    parser.add_argument("--project-dir", default=os.getcwd())
    args = parser.parse_args(argv)
    if args.check and (args.retire or args.force):
        logger.error(
            "--check is a read-only audit and cannot be combined with --retire or --force"
        )
        return 2
    if args.mode == "project":
        logger.error(
            "Vibe project scope is unsupported: project config is the user-owned .vibe/config.toml; only explicit global config.d fragments are generated"
        )
        return 2
    if args.check:
        return _audit()
    if args.retire:
        return _retire(args.dry_run, args.force, args.no_backup)
    try:
        operations, manifest, _, manifest_changed = _plan_install(args.force)
    except ConfigError as error:
        logger.error(str(error))
        return 1
    if args.dry_run:
        for operation in operations:
            logger.info(f"[dry-run] Would write: {operation['path']}")
        if manifest_changed:
            logger.info(f"[dry-run] Would update manifest: {_manifest_path()}")
        if not operations and not manifest_changed:
            logger.info("[dry-run] No changes needed")
        return 0
    if not operations and not manifest_changed:
        logger.info("Vibe configuration already current.")
        return 0
    if args.no_backup:
        for operation in operations:
            operation["no_backup"] = True
    try:
        _apply_operations(operations, manifest)
    except RecoveryError as error:
        logger.error(f"Vibe configuration failed and rollback was incomplete: {error}")
        return 1
    except ConfigError as error:
        logger.error(
            f"Vibe configuration failed; no configuration changes were written: {error}"
        )
        return 1
    except Exception as error:
        logger.error(f"Vibe configuration failed; previous state restored: {error}")
        return 1
    logger.info(
        f"Vibe configuration complete ({len(operations)} file(s) updated; manifest {'updated' if manifest_changed else 'unchanged'})."
    )
    return 0


def _plan_retire(force: bool, no_backup: bool):
    manifest = load_manifest()
    if not manifest:
        return [], None, False, None
    removals = []
    for filename, entry in manifest.items():
        path = CONFIG_D_DIR / filename
        _assert_safe_path(path, root=VIBE_HOME)
        if not path.exists() and not path.is_symlink():
            continue
        if not path.is_file():
            raise ConfigError(f"Managed fragment path is not a regular file: {path}")
        current = sha256_file(path)
        if current != entry["sha256"] and not force:
            raise ConfigError(
                f"Refusing to remove drifted managed fragment: {path} (use --force)"
            )
        removals.append(
            {
                "path": path,
                "backup": force and not no_backup,
                "content": None,
                "mode": 0,
            }
        )
    agents_changed, agents_text = _strip_agents_text()
    return removals, agents_text if agents_changed else None, agents_changed, manifest


def _retire(dry_run: bool, force: bool, no_backup: bool = False) -> int:
    try:
        removals, agents_text, agents_changed, manifest = _plan_retire(force, no_backup)
    except ConfigError as error:
        logger.error(str(error))
        return 1
    if manifest is None:
        logger.warning("No manifest found — nothing to retire")
        return 0
    manifest_path = _manifest_path()
    agents_operation = None
    if agents_changed:
        mode = AGENTS_MD.stat().st_mode & 0o777 if AGENTS_MD.exists() else 0o600
        agents_operation = {
            "path": AGENTS_MD,
            "content": agents_text,
            "backup": AGENTS_MD.exists() and not no_backup,
            "mode": mode,
        }
    if dry_run:
        for removal in removals:
            logger.info(f"[dry-run] Would remove: {removal['path']}")
        if agents_operation:
            logger.info(f"[dry-run] Would update: {AGENTS_MD}")
        logger.info(f"[dry-run] Would remove manifest: {manifest_path}")
        return 0
    backup_targets = [removal["path"] for removal in removals if removal["backup"]]
    if agents_operation and agents_operation["backup"]:
        backup_targets.append(agents_operation["path"])
    # Preflight every backup destination before any mutation.
    try:
        for path in backup_targets:
            _safe_backup_destination(path)
        backups = [_safe_backup(path) for path in backup_targets]
    except Exception as error:
        logger.error(f"Refusing retirement: backup failed: {error}")
        return 1
    fragment_snapshots = {
        removal["path"]: (
            removal["path"].read_bytes(),
            removal["path"].stat().st_mode & 0o777,
        )
        for removal in removals
    }
    agents_snapshot = (
        (AGENTS_MD.read_bytes(), AGENTS_MD.stat().st_mode & 0o777)
        if AGENTS_MD.exists()
        else None
    )
    manifest_snapshot = (
        (manifest_path.read_bytes(), manifest_path.stat().st_mode & 0o777)
        if manifest_path.exists()
        else None
    )
    changed_paths: list[Path] = []
    try:
        for removal in removals:
            changed_paths.append(removal["path"])
            removal["path"].unlink()
        if agents_operation:
            changed_paths.append(agents_operation["path"])
            _atomic_write(
                agents_operation["path"],
                agents_operation["content"],
                agents_operation["mode"],
            )
        if manifest_path.exists():
            changed_paths.append(manifest_path)
            manifest_path.unlink()
    except Exception as error:
        recovery_errors = []
        for path in reversed(changed_paths):
            try:
                if path in fragment_snapshots:
                    _restore_snapshot(path, fragment_snapshots[path])
                elif path == AGENTS_MD:
                    _restore_snapshot(path, agents_snapshot)
                elif path == manifest_path:
                    _restore_snapshot(path, manifest_snapshot)
            except Exception as restore_error:
                recovery_errors.append(f"{path}: {restore_error}")
        if recovery_errors:
            logger.error(
                f"Retirement failed and rollback was incomplete: {error}; "
                + "; ".join(recovery_errors)
            )
        else:
            logger.error(f"Retirement failed; previous state restored: {error}")
        return 1
    if backups:
        logger.info(f"Backed up {len(backups)} file(s) before retirement")
    logger.info(f"Retired {len(removals)} managed fragment(s); manifest removed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
