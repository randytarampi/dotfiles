"""Non-destructive ownership guard for the shared Basic Memory MCP name.

The dotfiles generator may install a missing server or re-render an identical
entry, but must never silently replace a user-selected vault, command or env.
A conflict fails before writes. The owner can remove the old entry to adopt
the managed defaults, or keep their existing MCP configuration untouched.
"""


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
    command = normalized.pop("command", None)
    args = list(normalized.pop("args", None) or [])
    if isinstance(command, list):
        args = command[1:] if len(command) > 1 else args
        command = command[0] if command else None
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


def _managed_protocol_upgrade(previous, generated, *, copilot_wildcard_tools=False):
    """Allow the managed Basic Memory entry to gain a pinned MCP revision.

    OpenCode's ``auto`` negotiation races FastMCP's 2026-07-28 discovery probe
    and then falls back to a rejected initialize handshake. The managed entry
    therefore pins the protocol it serves. Existing entries that predate the
    pin (or explicitly rely on ``auto``) may adopt it, but any other explicit
    protocol remains user-owned and still refuses overwrite.
    """
    if not isinstance(previous, dict) or not isinstance(generated, dict):
        return False
    managed_protocol = generated.get("protocol")
    if managed_protocol is None:
        return False
    previous_protocol = previous.get("protocol")
    if previous_protocol not in (None, "auto", managed_protocol):
        return False

    def shape_without_protocol(entry):
        return _comparison_shape(
            {key: value for key, value in entry.items() if key != "protocol"},
            copilot_wildcard_tools=copilot_wildcard_tools,
        )

    return shape_without_protocol(previous) == shape_without_protocol(generated)


def ensure_basic_memory_ownership(
    existing, generated, namespace, *, copilot_wildcard_tools=False
):
    """Reject collisions with a differently configured existing memory server."""
    if not isinstance(existing, dict) or not isinstance(generated, dict):
        raise ValueError("MCP configuration must be an object")
    before = existing.get(namespace, {})
    after = generated.get(namespace, {})
    if namespace == "mcp":
        before = before.get("servers", before) if isinstance(before, dict) else before
        after = after.get("servers", after) if isinstance(after, dict) else after
    if not isinstance(before, dict) or not isinstance(after, dict):
        raise ValueError("MCP server map must be an object")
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
            if _managed_protocol_upgrade(
                previous,
                after.get("basic-memory"),
                copilot_wildcard_tools=copilot_wildcard_tools,
            ):
                return
            raise ValueError(
                "existing basic-memory MCP configuration differs from the managed "
                "template; refusing to overwrite user-owned vault/arguments/env/settings"
            )
