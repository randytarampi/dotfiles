#!/usr/bin/env python3
"""
Configure MCP Tool Helper.
Consolidates all registry parses, template resolutions, format conversions, and file merges.
"""

import sys
import json
import argparse
import os
import re
import stat
import fnmatch
import tempfile
from pathlib import Path
import subprocess  # nosec B404 - fixed argv; no shell or generated configuration commands.

SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
LIB_DIR = SCRIPT_DIR if SCRIPT_DIR.endswith("lib") else os.path.join(SCRIPT_DIR, "lib")
if LIB_DIR not in sys.path:
    sys.path.insert(0, LIB_DIR)

import logger
from env import load_env
from basic_memory_ownership import ensure_basic_memory_ownership  # noqa: E402
from mcp_retirement import (  # noqa: E402
    RETIRED_MCP_NAMES,
    find_managed_entries,
    find_opencode_managed_entries,
    retire_managed_entries,
    retire_opencode_mcp,
)


def _retirement_enabled():
    return os.environ.get("DOTFILES_RETIRE_MCP_SERVERS", "0") == "1"


def _maybe_retire(servers):
    matches = find_managed_entries(servers)
    if not matches:
        return set()
    if _retirement_enabled():
        return retire_managed_entries(servers)
    logger.warning(
        "Preserving retired managed MCP server(s) %s; set "
        "DOTFILES_RETIRE_MCP_SERVERS=1 for one explicit cleanup run",
        ", ".join(sorted(matches)),
    )
    return set()


def _maybe_retire_opencode(mcp):
    matches = find_opencode_managed_entries(mcp)
    if not matches:
        return set()
    if _retirement_enabled():
        return retire_opencode_mcp(mcp)
    logger.warning(
        "Preserving retired managed MCP server(s) %s; set "
        "DOTFILES_RETIRE_MCP_SERVERS=1 for one explicit cleanup run",
        ", ".join(sorted(matches)),
    )
    return set()


def _ensure_toml_runtime():
    """Re-exec TOML work under the repository's locked Poetry interpreter."""
    try:
        import tomllib  # noqa: F401

        return
    except ImportError:
        try:
            import tomli  # noqa: F401

            return
        except ImportError:
            pass

    root = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    try:
        # Poetry is supplied by the operator's trusted PATH; all lookup args are fixed.
        lookup = subprocess.run(  # nosec B603,B607
            ["poetry", "--directory", root, "env", "info", "--executable"],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )  # nosec B603,B607 - fixed Poetry argv, trusted operator PATH; no shell.
        runtime = lookup.stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(
            "TOML MCP configuration requires Poetry and its locked runtime; run poetry install --only main --no-root in the dotfiles checkout."
        ) from exc
    if not runtime or not os.path.isfile(runtime):
        raise RuntimeError(
            "TOML MCP configuration requires an available locked Poetry runtime."
        )
    try:
        # Execute only the interpreter returned by the local Poetry project, with fixed code.
        subprocess.run(  # nosec B603
            [
                runtime,
                "-c",
                "try:\n import tomllib\nexcept ImportError:\n import tomli",
            ],
            check=True,
            timeout=10,
            capture_output=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(
            "Locked Poetry runtime is missing tomli; run poetry install."
        ) from exc
    if os.path.abspath(runtime) == os.path.abspath(sys.executable):
        raise RuntimeError(
            "Selected Poetry interpreter has no usable TOML parser; reinstall locked dependencies."
        )
    # Forward CLI arguments as argv to this same script, never through a shell.
    os.execv(
        runtime, [runtime, os.path.realpath(__file__), *sys.argv[1:]]
    )  # nosec B606


def _resolved_headers(d):
    headers = d.get("headers") or {}
    return {k: v for k, v in headers.items() if "${" not in str(v)}


def get_tool_config(registry_file: str, tool: str) -> dict:
    if not os.path.exists(registry_file):
        logger.critical(f"Registry file not found: {registry_file}")
        sys.exit(1)
    with open(registry_file, "r", encoding="utf-8") as f:
        reg = json.load(f)
    tools = reg.get("tools", {})
    if tool not in tools:
        available = ", ".join(tools.keys())
        logger.critical(f"Unknown tool '{tool}'. Available: {available}")
        sys.exit(1)
    return tools[tool]


def resolve_env_vars(obj):
    if isinstance(obj, str):

        def sub(m):
            var = m.group(1)
            val = os.environ.get(var)
            if val is not None:
                return val
            # Preserve unknown variable references like ${workspaceFolder}
            # (tool-specific runtime variables, not env vars)
            return m.group(0)

        return re.sub(r"\$\{(\w+)\}", sub, obj)
    elif isinstance(obj, dict):
        return {k: resolve_env_vars(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [resolve_env_vars(i) for i in obj]
    return obj


def resolve_env_files(env_file, mode, project_dir):
    files = []
    if env_file and os.path.isfile(env_file):
        files.append(env_file)

    global_env = os.path.expanduser("~/.config/opencode/.env")
    if os.path.isfile(global_env):
        files.append(global_env)

    if mode == "project" and project_dir:
        for candidate in [
            os.path.join(project_dir, ".opencode", ".env"),
            os.path.join(project_dir, ".ai", ".env"),
            os.path.join(project_dir, ".env"),
        ]:
            if os.path.isfile(candidate):
                files.append(candidate)
    return files


def filter_mcp_templates(
    template_list: list, include_patterns: str, exclude_patterns: str
) -> list:
    result = []
    inc_pats = (
        [pat.strip() for pat in include_patterns.split(",") if pat.strip()]
        if include_patterns
        else []
    )
    exc_pats = (
        [pat.strip() for pat in exclude_patterns.split(",") if pat.strip()]
        if exclude_patterns
        else []
    )

    for tpl in template_list:
        included = True
        if inc_pats:
            included = False
            for pat in inc_pats:
                if fnmatch.fnmatch(tpl, pat):
                    included = True
                    break

        excluded = False
        if exc_pats:
            for pat in exc_pats:
                if fnmatch.fnmatch(tpl, pat):
                    excluded = True
                    break

        if included and not excluded:
            result.append(tpl)

    return result


def resolve_defs_list(
    templates_dir, template_list, tool_config, mode, *, resolve_env=True
):
    server_overrides = {}
    if mode == "global":
        for s in tool_config.get("mcp_servers", []):
            name_override = s.get("name_override")
            extra_fields = s.get("extra_fields", {})
            if name_override or extra_fields:
                server_overrides[s["template"]] = {
                    "name_override": name_override,
                    "extra_fields": extra_fields,
                }

    results = []
    for tpl_name in template_list:
        tpl_path = os.path.join(templates_dir, tpl_name + ".json")
        if not os.path.exists(tpl_path):
            tpl_path = os.path.join(templates_dir, tpl_name)
        if not os.path.exists(tpl_path):
            logger.warning(f"Template {tpl_name} not found in {templates_dir}")
            continue

        with open(tpl_path, "r", encoding="utf-8") as f:
            tpl = json.load(f)

        override = server_overrides.get(tpl_name, {})
        if override.get("name_override"):
            tpl["name"] = override["name_override"]
        if override.get("extra_fields"):
            tpl["extra_fields"] = dict(override["extra_fields"])
            for k, v in override["extra_fields"].items():
                tpl[k] = v

        if resolve_env:
            tpl = resolve_env_vars(tpl)
        results.append(tpl)
    return results


def format_configs_to_str(fmt, defs):
    if fmt == "json-mcpServers":
        result = {"mcpServers": {}}
        for d in defs:
            name = d["name"]
            entry = {}
            if d.get("type") == "url":
                entry["type"] = "streamable-http"
                entry["url"] = d["url"]
            else:
                entry["command"] = d["command"]
                if d.get("args"):
                    entry["args"] = d["args"]
            if d.get("env") and any(v for v in d["env"].values()):
                entry["env"] = {k: v for k, v in d["env"].items() if v}
            if _resolved_headers(d):
                entry["headers"] = _resolved_headers(d)
            if "enabled" in d:
                entry["enabled"] = d["enabled"]
            if d.get("extra_fields"):
                entry.update(d["extra_fields"])
            result["mcpServers"][name] = entry
        return json.dumps(result, indent=4)

    elif fmt == "json-mcpServers-merge":
        # Same output shape as json-mcpServers; merge path differs in
        # merge_configs_to_file (top-level merge vs overwrite) to preserve other
        # keys in shared config files (e.g. claude_desktop_config.json).
        result = {"mcpServers": {}}
        for d in defs:
            name = d["name"]
            entry = {}
            if d.get("type") == "url":
                entry["type"] = "streamable-http"
                entry["url"] = d["url"]
            else:
                entry["command"] = d["command"]
                if d.get("args"):
                    entry["args"] = d["args"]
            if d.get("env") and any(v for v in d["env"].values()):
                entry["env"] = {k: v for k, v in d["env"].items() if v}
            if _resolved_headers(d):
                entry["headers"] = _resolved_headers(d)
            if "enabled" in d:
                entry["enabled"] = d["enabled"]
            if d.get("extra_fields"):
                entry.update(d["extra_fields"])
            result["mcpServers"][name] = entry
        return json.dumps(result, indent=4)

    elif fmt == "json-servers":
        # VS Code MCP format: top-level "servers" key with explicit type field.
        result = {"servers": {}}
        for d in defs:
            name = d["name"]
            entry = {}
            if d.get("type") == "url":
                entry["type"] = "http"
                entry["url"] = d["url"]
            else:
                entry["type"] = "stdio"
                entry["command"] = d["command"]
                if d.get("args"):
                    entry["args"] = d["args"]
            if d.get("env") and any(v for v in d["env"].values()):
                entry["env"] = {k: v for k, v in d["env"].items() if v}
            if _resolved_headers(d):
                entry["headers"] = _resolved_headers(d)
            result["servers"][name] = entry
        return json.dumps(result, indent=4)

    elif fmt == "toml-mcpServers":
        lines = []
        for d in defs:
            name = d["name"]
            lines.append(f"[mcp_servers.{name}]")
            if d.get("type") == "url":
                lines.append('type = "streamable-http"')
                lines.append(f'url = "{d["url"]}"')
                if _resolved_headers(d):
                    header_str = ", ".join(
                        f'"{k}" = "{v}"' for k, v in _resolved_headers(d).items()
                    )
                    lines.append(f"http_headers = {{ {header_str} }}")
            else:
                lines.append(f'command = "{d["command"]}"')
                if d.get("args"):
                    args_str = ", ".join(f'"{a}"' for a in d["args"])
                    lines.append(f"args = [{args_str}]")
                if d.get("env") and any(v for v in d["env"].values()):
                    lines.append(f"[mcp_servers.{name}.env]")
                    for k, v in d["env"].items():
                        if v:
                            lines.append(f'{k} = "{v}"')
            if "enabled" in d:
                lines.append(f'enabled = {str(d["enabled"]).lower()}')
            if d.get("extra_fields"):
                for k, v in d["extra_fields"].items():
                    if isinstance(v, bool):
                        lines.append(f"{k} = {str(v).lower()}")
                    elif isinstance(v, str):
                        lines.append(f'{k} = "{v}"')
            lines.append("")
        return "\n".join(lines)

    elif fmt == "opencode-internal":
        result = {}
        for d in defs:
            name = d["name"]
            if d.get("type") == "url":
                entry = {"type": "remote", "url": d["url"]}
            else:
                entry = {"type": "local"}
                cmd_array = [d["command"]] + d.get("args", [])
                entry["command"] = cmd_array
                if d.get("protocol"):
                    entry["protocol"] = d["protocol"]
            if d.get("env") and any(v for v in d["env"].values()):
                entry["environment"] = {k: v for k, v in d["env"].items() if v}
            if _resolved_headers(d):
                entry["headers"] = _resolved_headers(d)
            if "enabled" in d:
                entry["enabled"] = d["enabled"]
            result[name] = entry
        return json.dumps({"mcp": result}, indent=4)

    elif fmt == "json-settings-merge":
        mcp_servers = {}
        for d in defs:
            name = d["name"]
            entry = {}
            if d.get("type") == "url":
                # Gemini CLI settings.json only accepts stdio|sse|http; "http"
                # uses the Streamable HTTP transport.
                entry["type"] = "http"
                entry["url"] = d["url"]
            else:
                entry["command"] = d["command"]
                if d.get("args"):
                    entry["args"] = d["args"]
            if d.get("env") and any(v for v in d["env"].values()):
                entry["env"] = {k: v for k, v in d["env"].items() if v}
            if _resolved_headers(d):
                entry["headers"] = _resolved_headers(d)
            mcp_servers[name] = entry
        return json.dumps({"mcpServers": mcp_servers}, indent=4)

    elif fmt == "json-mcpServers-http":
        # GitHub Copilot CLI (~/.copilot/mcp-config.json). Remote renders
        # as {type: "http", url, headers, tools: ["*"]}; stdio as
        # {command, args, env}. Merges into existing mcpServers key.
        result = {"mcpServers": {}}
        for d in defs:
            name = d["name"]
            entry = {}
            if d.get("type") == "url":
                entry["type"] = "http"
                entry["url"] = d["url"]
                if _resolved_headers(d):
                    entry["headers"] = _resolved_headers(d)
                entry["tools"] = ["*"]
            else:
                entry["type"] = "stdio"
                entry["command"] = d["command"]
                if d.get("args"):
                    entry["args"] = d["args"]
                if d.get("env") and any(v for v in d["env"].values()):
                    entry["env"] = {k: v for k, v in d["env"].items() if v}
            result["mcpServers"][name] = entry
        return json.dumps(result, indent=4)

    elif fmt == "json-mcpServers-antigravity":
        # Google Antigravity CLI (~/.gemini/config/mcp_config.json). Remote
        # renders as {serverUrl, headers} (no `type` field; uses `serverUrl`
        # not `url`); stdio as {command, args, env}. Merges into existing
        # mcpServers key to preserve other servers (e.g. codegraph).
        result = {"mcpServers": {}}
        for d in defs:
            name = d["name"]
            entry = {}
            if d.get("type") == "url":
                entry["serverUrl"] = d["url"]
                if _resolved_headers(d):
                    entry["headers"] = _resolved_headers(d)
            else:
                entry["command"] = d["command"]
                if d.get("args"):
                    entry["args"] = d["args"]
                if d.get("env") and any(v for v in d["env"].values()):
                    entry["env"] = {k: v for k, v in d["env"].items() if v}
            result["mcpServers"][name] = entry
        return json.dumps(result, indent=4)
    else:
        logger.critical(f"Unsupported format: {fmt}")
        sys.exit(1)


def redact_secrets(obj):
    secret_key_re = re.compile(
        r"(TOKEN|SECRET|PASSWORD|KEY|AUTH|CREDENTIAL)", re.IGNORECASE
    )
    if isinstance(obj, dict):
        redacted = {}
        for key, value in obj.items():
            if secret_key_re.search(str(key)) and value:
                redacted[key] = "<redacted>"
            else:
                redacted[key] = redact_secrets(value)
        return redacted
    if isinstance(obj, list):
        return [redact_secrets(value) for value in obj]
    if isinstance(obj, str) and obj:
        redacted = re.sub(r"(Bearer\s+)[^\s\"']+", r"\1<redacted>", obj)
        redacted = re.sub(
            r"((?:token|secret|password|api[_-]?key)=)[^&\s\"']+",
            r"\1<redacted>",
            redacted,
            flags=re.IGNORECASE,
        )
        return redacted
    return obj


def redact_output_content(format_type, output_content):
    if format_type in [
        "json-mcpServers",
        "json-mcpServers-merge",
        "json-servers",
        "opencode-internal",
        "json-settings-merge",
        "json-mcpServers-http",
        "json-mcpServers-antigravity",
    ]:
        try:
            return json.dumps(redact_secrets(json.loads(output_content)), indent=4)
        except json.JSONDecodeError:
            return output_content
    return re.sub(
        r'(^\s*[A-Za-z_]*(?:TOKEN|SECRET|PASSWORD|KEY|AUTH|CREDENTIAL)[A-Za-z_]*\s*=\s*").*?(")',
        r"\1<redacted>\2",
        output_content,
        flags=re.IGNORECASE | re.MULTILINE,
    )


def _known_managed_server_names():
    """Names for advisory collision diagnostics, NOT ownership proof.

    Templates and registry overrides describe what this repository *could*
    generate, not who wrote an existing user config entry. In particular,
    file stems can differ from emitted names (mongodb -> MongoDB). A matching
    name cannot justify automatic retirement without recorded provenance.
    """
    root = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    names = set()
    templates_dir = os.path.join(root, "configs", "mcp", "templates")
    if os.path.isdir(templates_dir):
        for entry in os.listdir(templates_dir):
            if entry.endswith(".json"):
                names.add(entry[: -len(".json")])
                try:
                    with open(
                        os.path.join(templates_dir, entry), "r", encoding="utf-8"
                    ) as template_handle:
                        template = json.load(template_handle)
                except (OSError, ValueError):
                    continue
                # The canonical emitted name may differ from the filename:
                # mongodb.json declares "MongoDB"; notion.json says "Notion".
                if isinstance(template, dict) and isinstance(template.get("name"), str):
                    names.add(template["name"])
    registry_file = os.path.join(root, "configs", "mcp", "global-mcps.json")
    try:
        with open(registry_file, "r", encoding="utf-8") as handle:
            registry = json.load(handle)
    except (OSError, ValueError):
        return names
    for tool in registry.get("tools", {}).values():
        for server in tool.get("mcp_servers") or []:
            if server.get("name_override"):
                names.add(server["name_override"])
            if server.get("template"):
                names.add(server["template"])
    names.update(registry.get("project_mcp_templates") or [])
    names.update(RETIRED_MCP_NAMES)
    return names


def _mcp_file_stat(path):
    """Validate before I/O in trusted, quiescent directories.

    This guard is not a sandbox against concurrent hostile directory renames.
    Never resolve a symlink to make it acceptable.
    """
    target = Path(os.path.abspath(path))
    for component in (*reversed(target.parents), target):
        try:
            info = component.lstat()
        except FileNotFoundError:
            continue
        if (
            stat.S_ISLNK(info.st_mode)
            or getattr(info, "st_file_attributes", 0)
            & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError(f"refusing symlink or reparse point: {component}")
        if component != target:
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError(f"refusing non-directory MCP parent: {component}")
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(
                f"refusing non-regular or multiply-linked MCP file: {path}"
            )
        if hasattr(os, "geteuid") and info.st_uid != os.geteuid():
            raise ValueError(f"refusing MCP file owned by another user: {path}")
        return info
    return None


def _mcp_snapshot(info):
    if info is None:
        return None
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _check_mcp_snapshot(path, expected):
    if _mcp_snapshot(_mcp_file_stat(path)) != _mcp_snapshot(expected):
        raise ValueError(f"refusing MCP file changed during configuration: {path}")


def _backup_mcp_destination(path, expected):
    """Keep exact original bytes in a private atomic sibling backup."""
    _check_mcp_snapshot(path, expected)
    backup_path = os.fspath(path) + ".bak"
    backup_stat = _mcp_file_stat(backup_path)
    original = Path(path).read_bytes()
    _check_mcp_snapshot(path, expected)
    try:
        _write_mcp_destination(
            backup_path, original, expected=backup_stat, private=True
        )
    except OSError as exc:
        raise OSError(
            f"backup failed for {path}; pass --no-backup to opt out explicitly"
        ) from exc


def _write_mcp_destination(path, content, *, expected, backup=False, private=False):
    """Replace an MCP file atomically after validating its read snapshot."""
    path = os.path.abspath(path)
    _check_mcp_snapshot(path, expected)
    if isinstance(content, str):
        content = content.encode("utf-8")
    if expected is not None and not private:
        if Path(path).read_bytes() == content:
            _check_mcp_snapshot(path, expected)
            return
    if backup and expected is not None:
        _backup_mcp_destination(path, expected)
    directory = os.path.dirname(path)
    fd, temporary = tempfile.mkstemp(prefix=".mcp-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        if expected is not None and not private:
            os.chmod(temporary, stat.S_IMODE(expected.st_mode))
        _check_mcp_snapshot(path, expected)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def merge_configs_to_file(fmt, mcp_path, output, *, backup=False):
    mcp_path = os.path.abspath(mcp_path)
    file_stat = _mcp_file_stat(mcp_path)

    def write(content):
        _write_mcp_destination(mcp_path, content, expected=file_stat, backup=backup)

    # Validate the collision before touching the destination. Regular
    # regeneration is idempotent, but a prior custom Basic Memory entry
    # must never lose its user-selected vault or security environment.
    if file_stat is not None:
        with open(mcp_path, "r", encoding="utf-8") as handle:
            current_text = handle.read()
        _check_mcp_snapshot(mcp_path, file_stat)
        if fmt == "toml-mcpServers":
            try:
                import tomllib
            except ImportError:
                import tomli as tomllib
            existing_document = tomllib.loads(current_text)
            generated_document = tomllib.loads(output)
            namespace = "mcp_servers"
        else:
            existing_document = json.loads(current_text) if current_text.strip() else {}
            generated_document = json.loads(output)
            if fmt == "json-servers":
                namespace = "servers"
            elif fmt == "opencode-internal":
                namespace = "mcp"
            else:
                namespace = "mcpServers"
        ensure_basic_memory_ownership(
            existing_document,
            generated_document,
            namespace,
            # Copilot is the sole consumer of this format and documents
            # tools:["*"] as equivalent to the default unrestricted list.
            copilot_wildcard_tools=(fmt == "json-mcpServers-http"),
        )
    if file_stat is None:
        write(output)
        logger.info(f"Created file with configuration: {mcp_path}")
        return

    if fmt == "json-settings-merge":
        new_data = json.loads(output)
        content = current_text.strip()
        existing = json.loads(content) if content else {}
        retired = _maybe_retire(existing.get("mcpServers"))
        if retired:
            logger.info("Retired stale MCP server(s): %s", ", ".join(sorted(retired)))
        # Gemini settings.json is shared with the user and holds unrelated
        # settings. Merge per generated name only: a name this run does not
        # generate is user-owned and is never deleted, and ownership is not
        # inferred from a template stem. See #393.
        generated_servers = new_data.get("mcpServers")
        if isinstance(generated_servers, dict):
            current_servers = existing.get("mcpServers", {})
            if not isinstance(current_servers, dict):
                raise ValueError(
                    f"refusing to replace a non-object mcpServers namespace: {mcp_path}"
                )
            merged_servers = dict(current_servers)
            merged_servers.update(generated_servers)
            existing["mcpServers"] = merged_servers
        for key, value in new_data.items():
            if key != "mcpServers":
                existing.setdefault(key, value)
        write(json.dumps(existing, indent=4) + "\n")
        logger.info(f"Merged config into: {mcp_path}")

    elif fmt in (
        "json-mcpServers-merge",
        "json-servers",
        "json-mcpServers-http",
        "json-mcpServers-antigravity",
    ):
        # Merge the generated top-level key (mcpServers or servers) into the
        # existing JSON file, preserving other top-level keys. Required for
        # shared app config files like claude_desktop_config.json.
        #
        # These client namespaces are shared with user-authored registrations.
        # Only the *current generated set* may be replaced by name. Template
        # names cannot prove who created an older registration, so entries
        # absent from the generated set must survive until explicit retirement.
        # The Basic Memory collision guard above remains stricter; other
        # generated-name conflicts retain the pre-existing overwrite policy.
        new_data = json.loads(output)
        content = current_text.strip()
        existing = json.loads(content) if content else {}
        namespace_key = "servers" if fmt == "json-servers" else "mcpServers"
        retired = _maybe_retire(existing.get(namespace_key))
        if retired:
            logger.info("Retired stale MCP server(s): %s", ", ".join(sorted(retired)))
        if set(new_data) != {namespace_key} or not isinstance(
            new_data[namespace_key], dict
        ):
            raise ValueError("generated shared MCP config must contain one server map")
        generated_servers = new_data[namespace_key]
        current_servers = existing.get(namespace_key, {})
        if not isinstance(current_servers, dict):
            raise ValueError("existing MCP server map must be an object")
        possible_stale = (set(current_servers) & _known_managed_server_names()) - set(
            generated_servers
        )
        if possible_stale:
            logger.warning(
                "Preserving MCP server name(s) %r absent from generated config: "
                "template-name matches do not prove ownership. "
                "Review and remove obsolete registrations manually.",
                sorted(possible_stale),
            )
        merged_servers = dict(current_servers)
        merged_servers.update(generated_servers)
        existing[namespace_key] = merged_servers
        write(json.dumps(existing, indent=4) + "\n")
        logger.info(f"Merged config into: {mcp_path}")

    elif fmt == "opencode-internal":
        new_data = json.loads(output)
        content = current_text.strip()
        existing = json.loads(content) if content else {}
        retired = _maybe_retire_opencode(existing.get("mcp"))
        if retired:
            logger.info("Retired stale MCP server(s): %s", ", ".join(sorted(retired)))
        if "mcp" in new_data:
            if "mcp" not in existing:
                existing["mcp"] = {}
            incoming = new_data["mcp"]
            native_servers = existing["mcp"].get("servers")
            if isinstance(native_servers, dict):
                # Native v2 registrations live under mcp.servers. Keep that
                # envelope authoritative so an MCP-only run does not add a flat
                # sibling that leaves the installed registration stale.
                for name, entry in incoming.items():
                    if name == "servers" and isinstance(entry, dict):
                        native_servers.update(entry)
                        for server_name in entry:
                            existing["mcp"].pop(server_name, None)
                    else:
                        native_servers[name] = entry
                        existing["mcp"].pop(name, None)
            else:
                existing["mcp"].update(incoming)
        write(json.dumps(existing, indent=4) + "\n")
        logger.info(f"Merged mcp configs into: {mcp_path}")

    elif fmt == "toml-mcpServers":
        content = current_text

        try:
            import tomllib
        except ImportError:
            import tomli as tomllib

        # This line-oriented replacement deliberately rejects multiline TOML
        # strings: their contents can resemble table headers.
        if any(
            '"""' in line or "'''" in line
            for line in content.splitlines()
            if not line.lstrip().startswith("#")
        ):
            raise ValueError(
                "refusing TOML MCP merge with unsupported multiline strings"
            )
        existing_data = tomllib.loads(content)
        generated_data = tomllib.loads(output)
        retired_names = _maybe_retire(existing_data.get("mcp_servers"))
        if retired_names:
            logger.info(
                "Retired stale MCP server(s): %s", ", ".join(sorted(retired_names))
            )
        if set(generated_data) != {"mcp_servers"}:
            raise ValueError("generated TOML must contain only MCP servers")

        # Remove only the tables this run generates. A table with another name
        # is user-owned: the repository cannot prove it owns it, so it is
        # retained rather than stripped. Comments between tables belong to the
        # surrounding document and must remain untouched. See #394.
        generated_servers = generated_data["mcp_servers"]
        generated_names = set(generated_servers)
        lines = content.splitlines(keepends=True)
        retained = []
        removing_mcp = False
        for line in lines:
            header = re.match(r"^\s*\[([^]]+)\]\s*(?:#.*)?(?:\r?\n)?$", line)
            if header:
                table = header.group(1).strip()
                if '"' in table or "'" in table:
                    if table.startswith("mcp_servers."):
                        raise ValueError("refusing quoted MCP table names")
                if table.startswith("mcp_servers."):
                    owner = table.split(".", 1)[1].split(".", 1)[0]
                    removing_mcp = owner in generated_names or owner in retired_names
                else:
                    removing_mcp = False
            if not removing_mcp or line.lstrip().startswith("#"):
                retained.append(line)
        content = "".join(retained)
        updated = content.rstrip() + "\n\n" + output.strip() + "\n"
        updated_data = tomllib.loads(updated)
        expected = dict(existing_data)
        merged_servers = dict(existing_data.get("mcp_servers", {}))
        merged_servers.update(generated_servers)
        expected["mcp_servers"] = merged_servers
        if updated_data != expected:
            raise ValueError("refusing TOML MCP merge that changes unrelated settings")
        write(updated)
        logger.info(f"Updated TOML mcp servers in: {mcp_path}")
    else:
        write(output)
        logger.info(f"Overwrote file with configuration: {mcp_path}")


def _combine_pi_mcp_documents(old_data, generated_data, adapter_data):
    """Combine old, generated, and adapter documents in explicit precedence order."""
    result = {}
    for document in (old_data, generated_data, adapter_data):
        if document:
            result.update(document)
    servers = {}
    for document in (old_data, generated_data, adapter_data):
        if not document:
            continue
        candidate = document.get("mcpServers", {})
        if not isinstance(candidate, dict):
            raise ValueError("Pi MCP files must contain object-valued mcpServers")
        servers.update(candidate)
    result["mcpServers"] = servers
    retired = _maybe_retire(servers)
    if retired:
        logger.info("Retired stale MCP server(s): %s", ", ".join(sorted(retired)))
    return result


def migrate_pi_mcp_config(
    old_path, adapter_path, generated_data=None, dry_run=False, *, backup=True
):
    """Migrate Pi's old MCP file, retaining adapter-owned duplicate entries."""
    old = os.path.abspath(os.path.expanduser(old_path))
    adapter = os.path.abspath(os.path.expanduser(adapter_path))
    paths = [old, adapter]
    if backup:
        paths.extend([old + ".bak", adapter + ".bak"])
    if len(set(map(os.path.normcase, paths))) != len(paths):
        raise ValueError("legacy, adapter and backup MCP paths must differ")
    old_stat = _mcp_file_stat(old)
    adapter_stat = _mcp_file_stat(adapter)
    if old_stat is None:
        return False
    with open(old, "r", encoding="utf-8") as handle:
        old_data = json.load(handle)
    _check_mcp_snapshot(old, old_stat)
    if generated_data:
        # The legacy Pi file is user-owned, even when the current adapter
        # file is absent. Do not replace a pre-existing custom memory vault.
        ensure_basic_memory_ownership(old_data, generated_data, "mcpServers")
    adapter_data = {}
    if adapter_stat is not None:
        with open(adapter, "r", encoding="utf-8") as handle:
            adapter_data = json.load(handle)
        _check_mcp_snapshot(adapter, adapter_stat)
    merged = _combine_pi_mcp_documents(old_data, generated_data, adapter_data)
    if not dry_run:
        if backup:
            if adapter_stat is not None:
                _mcp_file_stat(adapter + ".bak")
            _backup_mcp_destination(old, old_stat)
        os.makedirs(os.path.dirname(adapter), exist_ok=True)
        _write_mcp_destination(
            adapter,
            json.dumps(merged, indent=4) + "\n",
            expected=adapter_stat,
            backup=backup,
        )
        _check_mcp_snapshot(old, old_stat)
        os.remove(old)
    logger.info(f"Migrated Pi MCP config {old} -> {adapter}")
    return True


def merge_pi_adapter_config(adapter_path, output, *, backup=False):
    """Write one atomic Pi adapter document with adapter precedence."""
    adapter_path = os.path.abspath(adapter_path)
    expected = _mcp_file_stat(adapter_path)
    generated = json.loads(output)
    existing = {}
    if expected is not None:
        with open(adapter_path, "r", encoding="utf-8") as handle:
            existing = json.load(handle)
        _check_mcp_snapshot(adapter_path, expected)
    merged = _combine_pi_mcp_documents({}, generated, existing)
    _write_mcp_destination(
        adapter_path,
        json.dumps(merged, indent=4) + "\n",
        expected=expected,
        backup=backup,
    )
    logger.info(f"Merged Pi MCP config into: {adapter_path}")


def cmd_get_tool_config(args):
    cfg = get_tool_config(args.registry_file, args.tool)
    print(json.dumps(cfg))


def cmd_get_info(args):
    cfg = get_tool_config(args.registry_file, args.tool)
    home = os.path.expanduser("~")
    mcp_path = cfg.get("mcp_path", "").replace("~", home)
    project_mcp_path = cfg.get("project_mcp_path", cfg.get("mcp_path", ""))

    resolved_path = mcp_path
    if args.mode == "project" and args.project_dir:
        resolved_path = os.path.join(args.project_dir, project_mcp_path)

    info = {
        "mcp_path": mcp_path,
        "format": cfg.get("format", ""),
        "project_mcp_path": project_mcp_path,
        "resolved_mcp_path": resolved_path,
    }
    print(json.dumps(info))


def cmd_get_templates(args):
    if args.mode == "project":
        if not os.path.exists(args.registry_file):
            logger.critical(f"Registry file not found: {args.registry_file}")
            sys.exit(1)
        with open(args.registry_file, "r", encoding="utf-8") as f:
            reg = json.load(f)
        registry_templates = reg.get("project_mcp_templates", [])
        if args.project_mcps:
            raw_list = [t.strip() for t in args.project_mcps.split(",") if t.strip()]
            expanded = []
            for item in raw_list:
                if item == "all":
                    expanded.extend(registry_templates)
                else:
                    expanded.append(item)
            print(" ".join(expanded))
            return
        print(" ".join(registry_templates))
    else:
        cfg = get_tool_config(args.registry_file, args.tool)
        servers = cfg.get("mcp_servers", [])
        templates = [s["template"] for s in servers if "template" in s]
        print(" ".join(templates))


def cmd_resolve_defs(args):
    tool_config = json.loads(args.tool_config)
    results = resolve_defs_list(
        args.templates_dir, args.template_list.split(), tool_config, args.mode
    )
    print(json.dumps(results))


def cmd_format_configs(args):
    defs = json.loads(args.defs_json)
    out = format_configs_to_str(args.format, defs)
    print(out)


def cmd_merge_configs(args):
    merge_configs_to_file(args.format, args.mcp_path, args.output_content)


def orchestrate_mcp_config(args):
    dotfiles_dir = os.path.abspath(
        os.path.join(os.path.dirname(os.path.realpath(__file__)), "..")
    )
    templates_dir = os.path.join(dotfiles_dir, "configs", "mcp", "templates")
    registry_file = os.path.join(dotfiles_dir, "configs", "mcp", "global-mcps.json")

    if not os.path.exists(registry_file):
        logger.critical(f"Registry not found at {registry_file}")
        sys.exit(1)

    project_dir = args.project_dir if args.project_dir else os.getcwd()

    env_files = resolve_env_files(args.env_file, args.mode, project_dir)
    for f in env_files:
        load_env(f)

    tool_config = get_tool_config(registry_file, args.tool)

    if (
        args.tool == "pi"
        and args.mode == "global"
        and os.environ.get("DOTFILES_RUN_MCP_SETUP", "0") != "1"
    ):
        logger.info("DOTFILES_RUN_MCP_SETUP is disabled — skipping Pi MCP migration")
        return

    home = os.path.expanduser("~")
    mcp_path = tool_config.get("mcp_path", "").replace("~", home)
    project_mcp_path = tool_config.get(
        "project_mcp_path", tool_config.get("mcp_path", "")
    )

    resolved_mcp_path = mcp_path
    if args.mode == "project" and project_dir:
        resolved_mcp_path = os.path.join(project_dir, project_mcp_path)

    format_type = tool_config.get("format", "")

    if format_type == "toml-mcpServers" and not args.dry_run:
        _ensure_toml_runtime()

    if args.mode == "project":
        with open(registry_file, "r", encoding="utf-8") as f:
            reg = json.load(f)
        registry_templates = reg.get("project_mcp_templates", [])
        if args.project_mcps:
            raw_list = [t.strip() for t in args.project_mcps.split(",") if t.strip()]
            template_list = []
            for item in raw_list:
                if item == "all":
                    template_list.extend(registry_templates)
                else:
                    template_list.append(item)
        else:
            template_list = registry_templates
    else:
        servers = tool_config.get("mcp_servers", [])
        template_list = [
            item["template"]
            for item in servers
            if "template" in item
            and (
                not item.get("opt_in_gate")
                or os.environ.get(item["opt_in_gate"]) == "1"
            )
        ]

    if args.include or args.exclude:
        template_list = filter_mcp_templates(template_list, args.include, args.exclude)
        if not template_list:
            logger.warning(
                "No MCP templates remaining after --include/--exclude filtering"
            )
            return

    for template_name in template_list:
        template_path = os.path.join(templates_dir, template_name + ".json")
        if not os.path.isfile(template_path):
            raise ValueError("unknown or missing MCP template: " + template_name)

    mcp_defs = resolve_defs_list(templates_dir, template_list, tool_config, args.mode)

    if not mcp_defs:
        logger.warning(
            f"No MCP definitions to generate for {args.tool} ({args.mode} mode)"
        )
        return

    output_content = format_configs_to_str(format_type, mcp_defs)

    if args.dry_run:
        print(f"# --- {args.tool} ({args.mode}) -> {resolved_mcp_path} ---")
        if args.show_secrets:
            print(output_content)
        else:
            print("# Secrets redacted; pass --show-secrets to print resolved values.")
            print(redact_output_content(format_type, output_content))
        return

    resolved_mcp_path = os.path.abspath(resolved_mcp_path)
    _mcp_file_stat(resolved_mcp_path)
    backup = not args.no_backup

    if args.tool == "pi" and args.mode == "global":
        old_path = os.path.join(os.path.dirname(resolved_mcp_path), "mcp.json")
        if _mcp_file_stat(old_path) is not None:
            migrate_pi_mcp_config(
                old_path,
                resolved_mcp_path,
                generated_data=json.loads(output_content),
                backup=backup,
            )
            return

    os.makedirs(os.path.dirname(resolved_mcp_path), exist_ok=True)
    if args.tool == "pi" and args.mode == "global":
        merge_pi_adapter_config(resolved_mcp_path, output_content, backup=backup)
        return

    merge_configs_to_file(format_type, resolved_mcp_path, output_content, backup=backup)

    logger.info(f"{args.tool} MCP config written to {resolved_mcp_path}")


def main():
    if len(sys.argv) > 1 and sys.argv[1] in [
        "get-tool-config",
        "get-info",
        "get-templates",
        "resolve-defs",
        "format-configs",
        "merge-configs",
    ]:
        parser = argparse.ArgumentParser(
            description="Configure MCP Tool CLI Helper Subcommands"
        )
        subparsers = parser.add_subparsers(dest="command", required=True)

        p_tc = subparsers.add_parser("get-tool-config")
        p_tc.add_argument("--registry-file", required=True)
        p_tc.add_argument("--tool", required=True)

        p_inf = subparsers.add_parser("get-info")
        p_inf.add_argument("--registry-file", required=True)
        p_inf.add_argument("--tool", required=True)
        p_inf.add_argument("--mode", default="global")
        p_inf.add_argument("--project-dir", default="")

        p_tpl = subparsers.add_parser("get-templates")
        p_tpl.add_argument("--registry-file", required=True)
        p_tpl.add_argument("--tool", required=True)
        p_tpl.add_argument("--mode", default="global")
        p_tpl.add_argument("--project-mcps", default="")

        p_res = subparsers.add_parser("resolve-defs")
        p_res.add_argument("--templates-dir", required=True)
        p_res.add_argument("--template-list", required=True)
        p_res.add_argument("--tool-config", required=True)
        p_res.add_argument("--mode", default="global")

        p_fmt = subparsers.add_parser("format-configs")
        p_fmt.add_argument("--format", required=True)
        p_fmt.add_argument("--defs-json", required=True)

        p_mrg = subparsers.add_parser("merge-configs")
        p_mrg.add_argument("--format", required=True)
        p_mrg.add_argument("--mcp-path", required=True)
        p_mrg.add_argument("--output-content", required=True)

        args = parser.parse_args()

        if args.command == "get-tool-config":
            cmd_get_tool_config(args)
        elif args.command == "get-info":
            cmd_get_info(args)
        elif args.command == "get-templates":
            cmd_get_templates(args)
        elif args.command == "resolve-defs":
            cmd_resolve_defs(args)
        elif args.command == "format-configs":
            cmd_format_configs(args)
        elif args.command == "merge-configs":
            if args.format == "toml-mcpServers":
                _ensure_toml_runtime()
            cmd_merge_configs(args)
    else:
        parser = argparse.ArgumentParser(
            description="Generate MCP configuration for a single AI tool from centralized templates."
        )
        parser.add_argument(
            "--mode",
            default="global",
            choices=["global", "project"],
            help="Config mode",
        )
        parser.add_argument(
            "--project-dir", default="", help="Project directory for project-mode"
        )
        parser.add_argument(
            "--project-mcps",
            default="",
            help="Comma-separated list of project MCP template names",
        )
        parser.add_argument(
            "--include",
            default="",
            help="Only include MCP templates matching these comma-separated globs",
        )
        parser.add_argument(
            "--exclude",
            default="",
            help="Exclude MCP templates matching these comma-separated globs",
        )
        parser.add_argument(
            "--env-file", default="", help="Path to .env file with secrets"
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Print generated config to stdout instead of writing",
        )
        parser.add_argument(
            "--show-secrets",
            action="store_true",
            help="With --dry-run, print resolved secret values instead of redacting them",
        )
        parser.add_argument(
            "--no-backup", action="store_true", help="Skip backup (backup-on default)"
        )
        parser.add_argument(
            "tool",
            help="AI tool to configure: ai, air, cursor, codex, opencode, gemini, junie, claude, claude_desktop, vscode, copilot, agy, cline, cortex",
        )
        args = parser.parse_args()

        orchestrate_mcp_config(args)


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as exc:
        logger.critical("%s", exc)
        sys.exit(1)
