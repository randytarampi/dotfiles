"""Retire managed MCP entries that are no longer generated.

Name alone is not proof of ownership. An entry is removed only when its
transport still matches the signature that this repository used to emit.
"""

IDEA_STREAM_URL = "http://127.0.0.1:64342/stream"
IDEA_TYPES = frozenset({"http", "streamable-http", "remote", "sse"})
XCODE_COMMAND = ("xcrun", "mcpbridge")
IDEA_MANAGED_KEYS = frozenset({"type", "url", "disabled", "enabled"})
XCODE_MANAGED_KEYS = frozenset({"type", "command", "args", "disabled", "enabled"})


def _only_managed_keys(entry, allowed):
    return isinstance(entry, dict) and set(entry) <= allowed


def _policy_is_default(entry):
    if "disabled" in entry and entry["disabled"] is not False:
        return False
    if "enabled" in entry and entry["enabled"] is not True:
        return False
    return True


def _idea_entry(entry):
    return (
        _only_managed_keys(entry, IDEA_MANAGED_KEYS)
        and _policy_is_default(entry)
        and entry.get("url") == IDEA_STREAM_URL
        and entry.get("type") in IDEA_TYPES
    )


def _xcode_entry(entry):
    if not _only_managed_keys(entry, XCODE_MANAGED_KEYS) or not _policy_is_default(
        entry
    ):
        return False
    command = entry.get("command")
    args = entry.get("args") or []
    if isinstance(command, list):
        return tuple(command) == XCODE_COMMAND and not args
    return command == XCODE_COMMAND[0] and list(args) == [XCODE_COMMAND[1]]


_RETIRED = {
    "idea": _idea_entry,
    "xcode": _xcode_entry,
}

RETIRED_MCP_NAMES = frozenset(_RETIRED)


def find_managed_entries(servers):
    """Return retired managed server names without mutating the map."""
    if not isinstance(servers, dict):
        return set()
    matches = set()
    for name, entry in servers.items():
        matcher = _RETIRED.get(name.lower())
        if matcher and matcher(entry):
            matches.add(name)
    return matches


def retire_managed_entries(servers):
    """Remove retired managed servers from one MCP server map in place."""
    removed = find_managed_entries(servers)
    for name in removed:
        del servers[name]
    return removed


def find_opencode_managed_entries(mcp):
    """Return retired managed servers from OpenCode's flat or native shapes."""
    if not isinstance(mcp, dict):
        return set()
    matches = find_managed_entries(mcp)
    if isinstance(mcp.get("servers"), dict):
        matches |= find_managed_entries(mcp["servers"])
    return matches


def retire_opencode_mcp(mcp):
    """Retire managed servers from OpenCode's flat or native MCP shapes."""
    removed = set()
    if not isinstance(mcp, dict):
        return removed
    removed |= retire_managed_entries(mcp)
    if isinstance(mcp.get("servers"), dict):
        removed |= retire_managed_entries(mcp["servers"])
    return removed
