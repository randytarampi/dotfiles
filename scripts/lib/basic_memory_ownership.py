"""Non-destructive ownership guard for the shared Basic Memory MCP name.

The dotfiles generator may install a missing server or re-render an identical
entry, but must never silently replace a user-selected vault, command or env.
A conflict fails before writes. The owner can remove the old entry to adopt
the managed defaults, or keep their existing MCP configuration untouched.
"""

import re

_MANAGED_VERSION_PIN = re.compile(r"^basic-memory==\d+\.\d+\.\d+$")


def _command_shape(entry):
    command = entry.pop("command", None)
    args = list(entry.pop("args", None) or [])
    if isinstance(command, list):
        args = command[1:] if len(command) > 1 else args
        command = command[0] if command else None
    return command, args


def _comparison_shape(entry, *, copilot_wildcard_tools=False):
    """Reduce the known MCP entry layouts to their substantive fields.

    Handled layouts: template/JSON ``{command, args, env}``, v2-native
    ``{command: [bin, ...args], environment}``, and any variant carrying
    ``disabled``/``enabled`` policy keys. Fields that only express the same
    intent in a different layout (``environment`` vs ``env``, a bundled
    argument array) must not read as a user-owned divergence.
    """
    if not isinstance(entry, dict):
        return entry
    # Normalize only layout aliases; all other fields must match to avoid
    # overwriting user-owned tool filters, timeouts, cwd, or transport settings.
    normalized = dict(entry)
    command, args = _command_shape(normalized)
    environment = normalized.pop("environment", None)
    env = normalized.pop("env", None)
    if environment is not None and env is not None and environment != env:
        normalized["environment"] = environment
    enabled = normalized.pop("enabled", None)
    disabled = normalized.pop("disabled", None)
    if enabled is None:
        enabled = not bool(disabled)
    elif disabled is not None and bool(enabled) == bool(disabled):
        normalized["disabled"] = disabled
    # Only Copilot documents "*" as the same default as omitting "tools".
    # Context Mode adds this explicit default after our managed render.
    # Other clients use this shared guard too: never normalize their tool
    # filters without equivalent consumer-specific evidence.
    tools = normalized.get("tools")
    if (
        copilot_wildcard_tools
        and isinstance(tools, (list, tuple))
        and list(tools) == ["*"]
    ):
        normalized.pop("tools", None)
    return {
        **normalized,
        "command": command,
        "args": args,
        "env": dict(environment if environment is not None else env or {}),
        "enabled": bool(enabled),
    }


def _transport_value(entry, key):
    if key in entry:
        return entry[key]
    for env_key in ("env", "environment"):
        env = entry.get(env_key)
        if isinstance(env, dict) and key in env:
            return env[key]
    return None


def _managed_transport_upgrade(previous, generated, *, copilot_wildcard_tools=False):
    """Allow the managed Basic Memory transport defaults to migrate.

    The managed entry previously pinned ``protocol: 2026-07-28``; it now uses
    protocol auto-negotiation and ``UV_OFFLINE=1`` from a warmed cache. Only
    those managed values may change. Any other explicitly user-selected
    protocol or offline value still refuses overwrite.
    """
    if not isinstance(previous, dict) or not isinstance(generated, dict):
        return False
    previous_protocol = previous.get("protocol")
    generated_protocol = generated.get("protocol")
    if previous_protocol not in (None, "auto", "2026-07-28"):
        return False
    if generated_protocol not in (None, previous_protocol):
        return False
    previous_offline = _transport_value(previous, "UV_OFFLINE")
    generated_offline = _transport_value(generated, "UV_OFFLINE")
    if previous_offline not in (None, "1"):
        return False
    if generated_offline not in (None, previous_offline, "1"):
        return False
    if generated_offline is None and previous_offline == "1":
        return False

    def shape_without_transport(entry):
        clean = {
            key: value
            for key, value in entry.items()
            if key not in {"protocol", "UV_OFFLINE"}
        }
        for env_key in ("env", "environment"):
            env = clean.get(env_key)
            if isinstance(env, dict):
                clean[env_key] = {
                    key: value for key, value in env.items() if key != "UV_OFFLINE"
                }
        return _comparison_shape(
            clean,
            copilot_wildcard_tools=copilot_wildcard_tools,
        )

    return shape_without_transport(previous) == shape_without_transport(generated)


def _managed_pin_upgrade(previous, generated, *, copilot_wildcard_tools=False):
    """Allow the managed Basic Memory release pin to migrate.

    The registry owns ``--from basic-memory==X.Y.Z``. A managed pin bump changes
    only that one argument, so it is a registry migration rather than a
    user-owned divergence. A user-selected vault root, extra flag, different
    package spec or changed environment value still refuses overwrite.
    """
    if not isinstance(previous, dict) or not isinstance(generated, dict):
        return False

    def normalised(entry):
        shape = _comparison_shape(
            dict(entry), copilot_wildcard_tools=copilot_wildcard_tools
        )
        if not any(
            _MANAGED_VERSION_PIN.match(str(argument)) for argument in shape["args"]
        ):
            return None
        shape["args"] = [
            (
                "<managed-version-pin>"
                if _MANAGED_VERSION_PIN.match(str(argument))
                else argument
            )
            for argument in shape["args"]
        ]
        return shape

    before = normalised(previous)
    return before is not None and before == normalised(generated)


def _server_map(document, namespace):
    value = document.get(namespace, {})
    if namespace == "mcp" and isinstance(value, dict):
        value = value.get("servers", value)
    if not isinstance(value, dict):
        raise ValueError("MCP server map must be an object")
    return value


def ensure_basic_memory_ownership(
    existing, generated, namespace, *, copilot_wildcard_tools=False
):
    """Reject collisions with a differently configured existing memory server."""
    if not isinstance(existing, dict) or not isinstance(generated, dict):
        raise ValueError("MCP configuration must be an object")
    before = _server_map(existing, namespace)
    after = _server_map(generated, namespace)
    if "basic-memory" not in after:
        return
    previous = before.get("basic-memory")
    if previous is not None:
        before_shape = _comparison_shape(
            previous, copilot_wildcard_tools=copilot_wildcard_tools
        )
        after_shape = _comparison_shape(
            after.get("basic-memory"), copilot_wildcard_tools=copilot_wildcard_tools
        )
        if before_shape != after_shape:
            if _managed_transport_upgrade(
                previous,
                after.get("basic-memory"),
                copilot_wildcard_tools=copilot_wildcard_tools,
            ):
                return
            if _managed_pin_upgrade(
                previous,
                after.get("basic-memory"),
                copilot_wildcard_tools=copilot_wildcard_tools,
            ):
                return
            raise ValueError(
                "existing basic-memory MCP configuration differs from the managed "
                "template; refusing to overwrite user-owned vault/arguments/env/settings"
            )
