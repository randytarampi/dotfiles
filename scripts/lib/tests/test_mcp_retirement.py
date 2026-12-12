from mcp_retirement import retire_managed_entries, retire_opencode_mcp


def test_retire_managed_entries_removes_known_signatures():
    servers = {
        "idea": {"type": "streamable-http", "url": "http://127.0.0.1:64342/stream"},
        "xcode": {"command": "xcrun", "args": ["mcpbridge"]},
        "keep": {"command": "other"},
    }
    assert retire_managed_entries(servers) == {"idea", "xcode"}
    assert servers == {"keep": {"command": "other"}}


def test_retire_managed_entries_preserves_custom_same_name_entries():
    servers = {
        "idea": {"type": "http", "url": "http://127.0.0.1:9999/custom"},
        "xcode": {"command": "xcrun", "args": ["other"]},
    }
    assert retire_managed_entries(servers) == set()
    assert set(servers) == {"idea", "xcode"}


def test_retire_managed_entries_preserves_matching_transport_with_custom_fields():
    servers = {
        "idea": {
            "type": "streamable-http",
            "url": "http://127.0.0.1:64342/stream",
            "headers": {"Authorization": "Bearer custom"},
        },
        "xcode": {
            "command": "xcrun",
            "args": ["mcpbridge"],
            "env": {"DEVELOPER_DIR": "/custom"},
        },
    }
    assert retire_managed_entries(servers) == set()
    assert set(servers) == {"idea", "xcode"}


def test_retire_managed_entries_accepts_native_default_disabled_only():
    servers = {
        "idea": {
            "type": "remote",
            "url": "http://127.0.0.1:64342/stream",
            "disabled": False,
        },
        "xcode": {"command": "xcrun", "args": ["mcpbridge"], "disabled": False},
    }
    assert retire_managed_entries(servers) == {"idea", "xcode"}

    preserved = {
        "idea": {
            "type": "remote",
            "url": "http://127.0.0.1:64342/stream",
            "disabled": True,
        }
    }
    assert retire_managed_entries(preserved) == set()
    assert set(preserved) == {"idea"}


def test_retire_managed_entries_rejects_non_boolean_policy_flags():
    servers = {
        "idea": {
            "type": "remote",
            "url": "http://127.0.0.1:64342/stream",
            "disabled": "false",
        },
        "xcode": {
            "command": "xcrun",
            "args": ["mcpbridge"],
            "enabled": "true",
        },
    }
    assert retire_managed_entries(servers) == set()
    assert set(servers) == {"idea", "xcode"}


def test_retire_managed_entries_preserves_extra_args_on_list_command():
    servers = {
        "xcode": {
            "type": "local",
            "command": ["xcrun", "mcpbridge"],
            "args": ["--custom"],
        }
    }
    assert retire_managed_entries(servers) == set()
    assert set(servers) == {"xcode"}


def test_retire_opencode_mcp_handles_flat_and_native_shapes():
    mcp = {
        "idea": {"type": "remote", "url": "http://127.0.0.1:64342/stream"},
        "servers": {
            "xcode": {"type": "local", "command": ["xcrun", "mcpbridge"]},
            "keep": {"type": "local", "command": ["keep"]},
        },
    }
    assert retire_opencode_mcp(mcp) == {"idea", "xcode"}
    assert "idea" not in mcp
    assert set(mcp["servers"]) == {"keep"}
