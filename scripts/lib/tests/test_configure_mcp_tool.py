import importlib.util
import json
import os
import shutil
import subprocess
import sys

try:
    import tomllib
except ImportError:
    import tomli as tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).parents[2]


def load_script():
    spec = importlib.util.spec_from_file_location(
        "configure_mcp_tool", ROOT / "configure-mcp-tool.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_toml_runtime_check_is_scoped_to_toml_mcp_tool(monkeypatch):
    module = load_script()
    monkeypatch.setattr(
        module.sys, "argv", ["configure-mcp-tool.py", "--dry-run", "opencode"]
    )
    monkeypatch.setattr(module, "resolve_env_files", lambda *_: [])
    monkeypatch.setattr(module, "resolve_defs_list", lambda *_: [])
    monkeypatch.setattr(
        module,
        "_ensure_toml_runtime",
        lambda: pytest.fail("JSON must not select runtime"),
    )
    module.main()


def test_toml_merge_subcommand_requires_locked_runtime_without_tomli(monkeypatch):
    module = load_script()
    monkeypatch.setattr(
        module.sys,
        "argv",
        ["configure-mcp-tool.py", "merge-configs", "--format", "toml-mcpServers"],
    )
    monkeypatch.setitem(module.sys.modules, "tomllib", None)
    monkeypatch.setitem(module.sys.modules, "tomli", None)
    monkeypatch.setattr(
        module.subprocess,
        "run",
        lambda *args, **kwargs: (_ for _ in ()).throw(FileNotFoundError("poetry")),
    )
    with pytest.raises(RuntimeError, match="Poetry and its locked runtime"):
        module._ensure_toml_runtime()


def test_python310_without_global_parser_hands_off_before_toml_writes(tmp_path):
    python310 = shutil.which("python3.10")
    if not python310:
        pytest.skip("Python 3.10 required for isolated no-parser regression")
    bare = tmp_path / "bare"
    subprocess.run([python310, "-m", "venv", "--without-pip", str(bare)], check=True)
    interpreter = bare / "bin/python"
    missing = subprocess.run(
        [str(interpreter), "-c", "import tomllib, tomli"], capture_output=True
    )
    assert missing.returncode != 0
    assert (
        subprocess.run(
            [str(interpreter), "-c", "import tomli"], capture_output=True
        ).returncode
        != 0
    )
    tools = tmp_path / "bin"
    tools.mkdir()
    poetry = tools / "poetry"
    # Resolve only the environment lookup; the actual merger runs in the
    # locked interpreter executing this test, not in a fake parser.
    poetry.write_text('#!/bin/sh\nprintf "%s\\n" "$LOCKED_PYTHON"\n')
    poetry.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    env = {
        "HOME": str(home),
        "PATH": f"{tools}:/usr/bin:/bin",
        "LOCKED_PYTHON": sys.executable,
    }
    target = tmp_path / "config.toml"
    original = (
        "# BEGIN DOTFILES MANAGED PROVIDERS\n"
        '[model_providers.fixture]\nname = "keep"\n'
        "# END DOTFILES MANAGED PROVIDERS\n"
    )
    target.write_text(original)
    command = [
        str(interpreter),
        str(ROOT / "configure-mcp-tool.py"),
        "merge-configs",
        "--format",
        "toml-mcpServers",
        "--mcp-path",
        str(target),
        "--output-content",
        '[mcp_servers.fixture]\ncommand = "dummy"\n',
    ]
    snapshots = []
    for _ in range(2):
        result = subprocess.run(
            command, env=env, cwd=tmp_path, capture_output=True, text=True
        )
        assert result.returncode == 0, result.stderr
        snapshots.append(target.read_bytes())
    assert snapshots[0] == snapshots[1]
    assert original.strip() in target.read_text()

    project = tmp_path / "project"
    project.mkdir()
    for launcher in ("configure-mcp-tool.py", "configure-mcps.py"):
        args = [
            str(interpreter),
            str(ROOT / launcher),
            "--mode",
            "project",
            "--project-dir",
            str(project),
            "--project-mcps",
            "context7",
        ]
        args += ["--tools", "codex"] if launcher == "configure-mcps.py" else ["codex"]
        for _ in range(2):
            result = subprocess.run(
                args, env=env, cwd=tmp_path, capture_output=True, text=True
            )
            assert result.returncode == 0, result.stderr
        assert (project / ".codex/config.toml").is_file()


def test_chezmoi_mcp_failure_never_reports_success(tmp_path):
    template = (
        ROOT.parent / ".chezmoiscripts/run_onchange_15-configure-mcp.sh.tmpl"
    ).read_text()
    start = template.index('if [[ -x "$CONFIGURE_MCPS"')
    segment = template[start:]
    fake = tmp_path / "configure-mcps.py"
    fake.write_text("#!/bin/sh\nexit 37\n")
    fake.chmod(0o755)
    registry = tmp_path / "registry.json"
    registry.write_text("{}")
    script = (
        "set -eu\ninfo() { :; }; warn() { :; }; "
        'die() { exit 1; }; ok() { printf "SUCCESS\\n"; };\n'
        'CONFIGURE_MCPS="$1"; MCP_REGISTRY="$2";\n' + segment
    )
    result = subprocess.run(
        ["/bin/bash", "-c", script, "fixture", str(fake), str(registry)],
        env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert "SUCCESS" not in result.stdout


def write_config(path, servers, **extra):
    path.write_text(json.dumps({"mcpServers": servers, **extra}), encoding="utf-8")


def read_config(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_pi_old_only_migrates_and_removes_old_file(tmp_path):
    module = load_script()
    agent_dir = tmp_path / ".pi" / "agent"
    agent_dir.mkdir(parents=True)
    old = agent_dir / "mcp.json"
    adapter = agent_dir / "mcp-adapter.json"
    write_config(old, {"old": {"command": "old"}})

    assert module.migrate_pi_mcp_config(old, adapter)
    assert not old.exists()
    assert read_config(adapter)["mcpServers"] == {"old": {"command": "old"}}


def test_pi_both_files_prefer_adapter_and_append_old_only(tmp_path):
    module = load_script()
    old = tmp_path / "mcp.json"
    adapter = tmp_path / "mcp-adapter.json"
    write_config(
        old,
        {"same": {"command": "old"}, "old": {"command": "old"}},
        custom_top_level={"keep": True},
    )
    write_config(
        adapter,
        {"same": {"command": "adapter"}, "new": {"command": "new"}},
        imports=["other.json"],
    )

    module.migrate_pi_mcp_config(old, adapter)
    result = read_config(adapter)
    assert not old.exists()
    assert result["custom_top_level"] == {"keep": True}
    assert result["imports"] == ["other.json"]
    assert result["mcpServers"] == {
        "same": {"command": "adapter"},
        "new": {"command": "new"},
        "old": {"command": "old"},
    }


def test_pi_new_only_is_a_no_op_for_migration(tmp_path):
    module = load_script()
    adapter = tmp_path / "mcp-adapter.json"
    write_config(adapter, {"new": {"command": "new"}})

    before = adapter.read_text(encoding="utf-8")
    assert not module.migrate_pi_mcp_config(tmp_path / "mcp.json", adapter)
    assert adapter.read_text(encoding="utf-8") == before


def test_pi_migration_is_gate_off_no_op(tmp_path, monkeypatch):
    module = load_script()
    old = tmp_path / "mcp.json"
    adapter = tmp_path / "mcp-adapter.json"
    write_config(old, {"old": {"command": "old"}})
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("DOTFILES_RUN_MCP_SETUP", "0")
    args = SimpleNamespace(
        tool="pi",
        mode="global",
        project_dir=str(tmp_path),
        env_file="",
        project_mcps="",
        include="",
        exclude="",
        dry_run=False,
        show_secrets=False,
        no_backup=True,
    )

    module.orchestrate_mcp_config(args)
    assert old.exists()
    assert not adapter.exists()


def _args(tmp_path, mode="global"):
    return SimpleNamespace(
        tool="pi",
        mode=mode,
        project_dir=str(tmp_path),
        env_file="",
        project_mcps="",
        include="",
        exclude="",
        dry_run=False,
        show_secrets=False,
        no_backup=True,
    )


def test_pi_global_orchestration_keeps_adapter_collision(tmp_path, monkeypatch):
    module = load_script()
    agent_dir = tmp_path / ".pi" / "agent"
    agent_dir.mkdir(parents=True)
    old = agent_dir / "mcp.json"
    adapter = agent_dir / "mcp-adapter.json"
    write_config(old, {"collision": {"source": "old"}})
    write_config(adapter, {"collision": {"source": "adapter"}, "adapter": {}})
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("DOTFILES_RUN_MCP_SETUP", "1")
    monkeypatch.setattr(
        module,
        "resolve_defs_list",
        lambda *_args: [{"name": "collision", "command": "generated"}],
    )
    monkeypatch.setattr(
        module,
        "format_configs_to_str",
        lambda *_args: json.dumps(
            {"mcpServers": {"collision": {"source": "generated"}}}
        ),
    )

    module.orchestrate_mcp_config(_args(tmp_path))
    result = read_config(adapter)
    assert result["mcpServers"]["collision"] == {"source": "adapter"}
    assert result["mcpServers"]["adapter"] == {}
    assert not old.exists()


def test_pi_project_orchestration_generates_native_project_file(tmp_path, monkeypatch):
    module = load_script()
    monkeypatch.setattr(
        module,
        "resolve_defs_list",
        lambda *_args: [{"name": "project", "command": "project"}],
    )
    monkeypatch.setattr(
        module,
        "format_configs_to_str",
        lambda *_args: json.dumps({"mcpServers": {"project": {"command": "project"}}}),
    )

    module.orchestrate_mcp_config(_args(tmp_path, mode="project"))
    assert (
        read_config(tmp_path / ".pi/mcp.json")["mcpServers"]["project"]["command"]
        == "project"
    )


def test_pi_atomic_migration_failure_leaves_old_file(tmp_path, monkeypatch):
    module = load_script()
    old = tmp_path / "mcp.json"
    adapter = tmp_path / "mcp-adapter.json"
    write_config(old, {"old": {"command": "old"}})
    old_before = old.read_text(encoding="utf-8")
    monkeypatch.setattr(
        module.os, "replace", lambda *_args: (_ for _ in ()).throw(OSError("boom"))
    )

    try:
        module.migrate_pi_mcp_config(old, adapter)
    except OSError:
        pass
    else:
        raise AssertionError("expected atomic replacement failure")
    assert old.read_text(encoding="utf-8") == old_before
    assert not adapter.exists()


def test_registry_uses_adapter_global_and_native_project_paths():
    registry = json.loads(
        (ROOT.parent / "configs/mcp/global-mcps.json").read_text(encoding="utf-8")
    )
    pi = registry["tools"]["pi"]
    assert pi["mcp_path"] == "~/.pi/agent/mcp-adapter.json"
    assert pi["project_mcp_path"] == ".pi/mcp.json"


def test_toml_mcp_merge_preserves_unowned_comments_and_tables(tmp_path):
    module = load_script()
    path = tmp_path / "config.toml"
    path.write_text(
        "# before MCP\n"
        "[mcp_servers.old]\ncommand = 'old'\n"
        "# BEGIN DOTFILES MANAGED PROVIDERS\n"
        "[model_providers.meridian]\nname = 'Meridian'\n"
        "# END DOTFILES MANAGED PROVIDERS\n",
        encoding="utf-8",
    )
    generated = """[mcp_servers.alpha]
command = "alpha"

[mcp_servers.alpha.env]
TOKEN = "test"

[mcp_servers.beta]
command = "beta"
"""

    module.merge_configs_to_file("toml-mcpServers", path, generated)
    once = path.read_text(encoding="utf-8")
    module.merge_configs_to_file("toml-mcpServers", path, generated)
    twice = path.read_text(encoding="utf-8")

    assert twice == once
    assert "# before MCP" in twice
    assert (
        "# BEGIN DOTFILES MANAGED PROVIDERS\n[model_providers.meridian]\nname = 'Meridian'\n# END DOTFILES MANAGED PROVIDERS"
        in twice
    )
    parsed = tomllib.loads(twice)
    assert parsed["model_providers"]["meridian"]["name"] == "Meridian"
    assert parsed["mcp_servers"] == {
        # Not generated in this run, so it is user-owned and retained. See #394.
        "old": {"command": "old"},
        "alpha": {"command": "alpha", "env": {"TOKEN": "test"}},
        "beta": {"command": "beta"},
    }


def test_toml_mcp_merge_handles_indented_headers_and_rejects_multiline_strings(
    tmp_path,
):
    module = load_script()
    path = tmp_path / "config.toml"
    path.write_text(
        '  [mcp_servers.old]\ncommand = "old"\n'
        '[model_providers.user]\nname = "keep"\n',
        encoding="utf-8",
    )
    module.merge_configs_to_file(
        "toml-mcpServers", path, '[mcp_servers.new]\ncommand = "new"\n'
    )
    assert tomllib.loads(path.read_text())["mcp_servers"] == {
        # An indented header for a name this run does not generate is still a
        # user-owned table and is retained. See #394.
        "old": {"command": "old"},
        "new": {"command": "new"},
    }
    assert tomllib.loads(path.read_text())["model_providers"]["user"]["name"] == "keep"

    original = '[model_providers.user]\nname = """\n[mcp_servers.fake]\n"""\n'
    path.write_text(original, encoding="utf-8")
    with pytest.raises(ValueError, match="multiline strings"):
        module.merge_configs_to_file(
            "toml-mcpServers", path, '[mcp_servers.new]\ncommand = "new"\n'
        )
    assert path.read_text(encoding="utf-8") == original


def test_toml_mcp_merge_then_codex_owned_block_reconcile_is_idempotent(
    tmp_path, monkeypatch
):
    module = load_script()
    codex_spec = importlib.util.spec_from_file_location(
        "configure_codex_mcp_test", ROOT / "configure-codex.py"
    )
    assert codex_spec and codex_spec.loader
    codex = importlib.util.module_from_spec(codex_spec)
    codex_spec.loader.exec_module(codex)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("DOTFILES_RUN_CODEX_SETUP", raising=False)
    monkeypatch.delenv("DOTFILES_USE_LITELLM_PROXY", raising=False)
    path = tmp_path / "config.toml"
    original = (
        "# BEGIN DOTFILES MANAGED PROVIDERS\n"
        "[model_providers.meridian]\nname = 'Meridian'\n"
        "# END DOTFILES MANAGED PROVIDERS\n"
        "\n[model_providers.user]\nname = 'User'\n"
    )
    path.write_text(original, encoding="utf-8")
    module.merge_configs_to_file(
        "toml-mcpServers", path, '[mcp_servers.alpha]\ncommand = "alpha"\n'
    )
    merged = path.read_text(encoding="utf-8")
    stripped = codex.strip_owned_block(
        merged,
        "# BEGIN DOTFILES MANAGED PROVIDERS",
        "# END DOTFILES MANAGED PROVIDERS",
        "model_providers",
    )
    assert (
        codex.strip_owned_block(
            stripped,
            "# BEGIN DOTFILES MANAGED PROVIDERS",
            "# END DOTFILES MANAGED PROVIDERS",
            "model_providers",
        )
        == stripped
    )
    parsed = tomllib.loads(stripped)
    assert parsed["model_providers"]["user"]["name"] == "User"
    assert parsed["mcp_servers"]["alpha"]["command"] == "alpha"
    assert "# BEGIN DOTFILES MANAGED PROVIDERS" not in stripped


@pytest.mark.parametrize(
    "original",
    [
        '[mcp_servers."quoted-name"]\ncommand = "old"\n',
    ],
)
def test_unsupported_toml_merge_layout_refuses_without_writing(tmp_path, original):
    module = load_script()
    path = tmp_path / "config.toml"
    path.write_text(original, encoding="utf-8")
    before = path.stat()
    with pytest.raises(ValueError):
        module.merge_configs_to_file(
            "toml-mcpServers", path, '[mcp_servers.new]\ncommand = "new"\n'
        )
    assert path.read_text(encoding="utf-8") == original
    assert path.stat().st_mtime_ns == before.st_mtime_ns


@pytest.mark.parametrize(
    "fmt,namespace",
    [
        ("json-mcpServers", "mcpServers"),
        ("json-mcpServers-merge", "mcpServers"),
        ("json-servers", "servers"),
        ("opencode-internal", "mcp"),
        ("json-mcpServers-http", "mcpServers"),
        ("json-mcpServers-antigravity", "mcpServers"),
    ],
)
def test_basic_memory_collision_refuses_overwrite_for_json_clients(
    tmp_path, fmt, namespace
):
    module = load_script()
    path = tmp_path / "client.json"
    generated_entry = {"command": "uvx", "args": ["basic-memory", "mcp"]}
    custom_entry = {"command": "custom-basic-memory", "args": ["--vault", "private"]}
    if namespace == "mcp":
        generated = {"mcp": {"basic-memory": generated_entry}}
        existing = {"mcp": {"basic-memory": custom_entry}, "user": "retain"}
    else:
        generated = {namespace: {"basic-memory": generated_entry}}
        existing = {namespace: {"basic-memory": custom_entry}, "user": "retain"}
    path.write_text(json.dumps(existing), encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(ValueError, match="refusing to overwrite"):
        module.merge_configs_to_file(fmt, path, json.dumps(generated))
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "fmt,namespace",
    [
        ("json-mcpServers-merge", "mcpServers"),
        ("json-servers", "servers"),
        ("json-mcpServers-http", "mcpServers"),
        ("json-mcpServers-antigravity", "mcpServers"),
    ],
)
def test_merge_preserves_unrelated_user_servers_in_shared_namespace(
    tmp_path, fmt, namespace
):
    """A user-registered server must survive regeneration of a managed one.

    These formats write into files the user also edits (Copilot, Claude
    Desktop, Antigravity, VS Code), so the namespace is shared. Replacing it
    wholesale on regeneration silently deletes their registrations.
    """
    module = load_script()
    path = tmp_path / "client.json"
    user_entry = {
        "command": "/usr/local/bin/personal-notes",
        "args": ["--vault", "/vault"],
    }
    existing = {namespace: {"personal-notes": user_entry}, "theme": "dark"}
    path.write_text(json.dumps(existing), encoding="utf-8")
    generated = {
        namespace: {
            "basic-memory": {
                "command": "uvx",
                "args": ["basic-memory", "mcp"],
            }
        }
    }
    module.merge_configs_to_file(fmt, path, json.dumps(generated))
    merged = json.loads(path.read_text())
    assert merged[namespace]["personal-notes"] == user_entry
    assert "basic-memory" in merged[namespace]
    assert merged["theme"] == "dark"


@pytest.mark.parametrize(
    "fmt,namespace",
    [
        ("json-mcpServers-merge", "mcpServers"),
        ("json-servers", "servers"),
        ("json-mcpServers-http", "mcpServers"),
        ("json-mcpServers-antigravity", "mcpServers"),
    ],
)
@pytest.mark.parametrize(
    "unselected_name",
    [
        "mongodb",
        "MongoDB",
        "notion",
        "Notion",
        "sentry",
        "Sentry",
        "github",
        "context-mode",
    ],
)
def test_shared_names_not_generated_are_preserved_even_when_templates_collide(
    tmp_path, fmt, namespace, unselected_name
):
    """Template stems and emitted names cannot prove an existing entry's owner."""
    module = load_script()
    path = tmp_path / "client.json"
    user_entry = {"command": "user-supplied", "env": {"MCP_TOKEN": "private"}}
    path.write_text(
        json.dumps({namespace: {unselected_name: user_entry}, "theme": "keep"}),
        encoding="utf-8",
    )
    generated = {namespace: {"new-managed": {"command": "generated"}}}
    module.merge_configs_to_file(fmt, path, json.dumps(generated))
    first = path.read_bytes()
    module.merge_configs_to_file(fmt, path, json.dumps(generated))
    assert path.read_bytes() == first
    result = json.loads(first)
    assert result[namespace][unselected_name] == user_entry
    assert result[namespace]["new-managed"] == {"command": "generated"}
    assert result["theme"] == "keep"


@pytest.mark.parametrize(
    "fmt,namespace",
    [
        ("json-mcpServers-merge", "mcpServers"),
        ("json-servers", "servers"),
        ("json-mcpServers-http", "mcpServers"),
        ("json-mcpServers-antigravity", "mcpServers"),
    ],
)
def test_shared_generated_name_replaces_customized_entry_as_before(
    tmp_path, fmt, namespace
):
    """Only Basic Memory has a fail-closed customization collision guard."""
    module = load_script()
    path = tmp_path / "client.json"
    path.write_text(
        json.dumps({namespace: {"github": {"command": "custom", "env": {"X": "1"}}}}),
        encoding="utf-8",
    )
    module.merge_configs_to_file(
        fmt, path, json.dumps({namespace: {"github": {"command": "generated"}}})
    )
    assert json.loads(path.read_text())[namespace] == {
        "github": {"command": "generated"}
    }


@pytest.mark.parametrize(
    "fmt,namespace",
    [
        ("json-mcpServers-merge", "mcpServers"),
        ("json-servers", "servers"),
        ("json-mcpServers-http", "mcpServers"),
        ("json-mcpServers-antigravity", "mcpServers"),
    ],
)
def test_shared_merge_rejects_invalid_generated_map_without_mutation(
    tmp_path, fmt, namespace
):
    module = load_script()
    path = tmp_path / "client.json"
    path.write_text(json.dumps({namespace: {"personal": {"command": "keep"}}}))
    before = path.read_bytes()
    with pytest.raises(ValueError, match="server map"):
        module.merge_configs_to_file(
            fmt,
            path,
            json.dumps({namespace: {"new": {"command": "safe"}}, "theme": "bad"}),
        )
    assert path.read_bytes() == before


def test_json_merge_retires_managed_idea_and_xcode(tmp_path, monkeypatch):
    monkeypatch.setenv("DOTFILES_RETIRE_MCP_SERVERS", "1")
    module = load_script()
    path = tmp_path / "mcp.json"
    path.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "idea": {
                        "type": "streamable-http",
                        "url": "http://127.0.0.1:64342/stream",
                    },
                    "xcode": {"command": "xcrun", "args": ["mcpbridge"]},
                    "keep": {"command": "keep"},
                }
            }
        ),
        encoding="utf-8",
    )
    module.merge_configs_to_file(
        "json-mcpServers-merge",
        path,
        json.dumps({"mcpServers": {"keep": {"command": "keep"}}}),
    )
    assert set(json.loads(path.read_text())["mcpServers"]) == {"keep"}


def test_json_merge_preserves_retired_signature_by_default(tmp_path, caplog):
    module = load_script()
    path = tmp_path / "mcp.json"
    path.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "idea": {
                        "type": "streamable-http",
                        "url": "http://127.0.0.1:64342/stream",
                    },
                    "xcode": {"command": "xcrun", "args": ["mcpbridge"]},
                    "keep": {"command": "keep"},
                }
            }
        ),
        encoding="utf-8",
    )
    module.merge_configs_to_file(
        "json-mcpServers-merge",
        path,
        json.dumps({"mcpServers": {"keep": {"command": "keep"}}}),
    )
    assert set(json.loads(path.read_text())["mcpServers"]) == {
        "idea",
        "xcode",
        "keep",
    }
    assert "DOTFILES_RETIRE_MCP_SERVERS=1" in caplog.text


def test_opencode_merge_retires_managed_flat_and_native_entries(tmp_path, monkeypatch):
    monkeypatch.setenv("DOTFILES_RETIRE_MCP_SERVERS", "1")
    module = load_script()
    path = tmp_path / "opencode.json"
    path.write_text(
        json.dumps(
            {
                "mcp": {
                    "idea": {
                        "type": "remote",
                        "url": "http://127.0.0.1:64342/stream",
                    },
                    "servers": {
                        "xcode": {
                            "type": "local",
                            "command": ["xcrun", "mcpbridge"],
                        },
                        "keep": {"type": "local", "command": ["keep"]},
                    },
                }
            }
        ),
        encoding="utf-8",
    )
    module.merge_configs_to_file(
        "opencode-internal",
        path,
        json.dumps({"mcp": {"keep": {"type": "local", "command": ["keep"]}}}),
    )
    mcp = json.loads(path.read_text())["mcp"]
    assert "idea" not in mcp
    assert set(mcp["servers"]) == {"keep"}


def test_toml_merge_retires_managed_idea_and_xcode(tmp_path, monkeypatch):
    monkeypatch.setenv("DOTFILES_RETIRE_MCP_SERVERS", "1")
    module = load_script()
    path = tmp_path / "config.toml"
    path.write_text(
        '[mcp_servers.idea]\ntype = "streamable-http"\n'
        'url = "http://127.0.0.1:64342/stream"\n\n'
        '[mcp_servers.xcode]\ncommand = "xcrun"\nargs = ["mcpbridge"]\n\n'
        '[mcp_servers.keep]\ncommand = "keep"\n',
        encoding="utf-8",
    )
    module.merge_configs_to_file(
        "toml-mcpServers",
        path,
        '[mcp_servers.keep]\ncommand = "keep"\n',
    )
    text = path.read_text()
    assert "[mcp_servers.idea]" not in text
    assert "[mcp_servers.xcode]" not in text
    assert "[mcp_servers.keep]" in text


def test_pi_adapter_merge_retires_managed_idea_and_xcode(tmp_path, monkeypatch):
    monkeypatch.setenv("DOTFILES_RETIRE_MCP_SERVERS", "1")
    module = load_script()
    path = tmp_path / "mcp-adapter.json"
    path.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "idea": {
                        "type": "streamable-http",
                        "url": "http://127.0.0.1:64342/stream",
                    },
                    "xcode": {"command": "xcrun", "args": ["mcpbridge"]},
                    "keep": {"command": "keep"},
                }
            }
        ),
        encoding="utf-8",
    )
    module.merge_pi_adapter_config(
        path, json.dumps({"mcpServers": {"keep": {"command": "keep"}}})
    )
    assert set(json.loads(path.read_text())["mcpServers"]) == {"keep"}


def test_basic_memory_collision_allows_identical_json_and_non_memory_entries(tmp_path):
    module = load_script()
    path = tmp_path / "client.json"
    generated = {"mcpServers": {"basic-memory": {"command": "uvx"}}}
    existing = {
        "mcpServers": {
            "basic-memory": {"command": "uvx"},
            "custom": {"command": "user"},
        }
    }
    path.write_text(json.dumps(existing), encoding="utf-8")
    module.merge_configs_to_file("json-mcpServers-merge", path, json.dumps(generated))
    assert json.loads(path.read_text())["mcpServers"]["basic-memory"] == {
        "command": "uvx"
    }


_V2_BUNDLE = [
    "uvx",
    "--prerelease=allow",
    "--from",
    "basic-memory==1.0.0",
    "basic-memory",
    "mcp",
]


def _v2_native_documents(extra=None):
    """Existing/generated opencode-internal docs for one Basic Memory entry.

    Recorded 2026-11-03 from the live OpenCode v2 host: the existing
    native-shaped entry (bundled command array, `environment` alias,
    `disabled: false` policy key) differed from the template only in layout.
    """
    entry = {
        "type": "local",
        "command": list(_V2_BUNDLE),
        "environment": {"BASIC_MEMORY_FORCE_LOCAL": "true"},
    }
    existing = {"mcp": {"servers": {"basic-memory": {**entry, **(extra or {})}}}}
    return existing, {"mcp": {"servers": {"basic-memory": entry}}}


def test_basic_memory_v2_native_entry_with_identical_substance_passes(tmp_path):
    module = load_script()
    path = tmp_path / "opencode.json"
    existing, generated = _v2_native_documents({"disabled": False})
    path.write_text(json.dumps(existing), encoding="utf-8")
    module.merge_configs_to_file("opencode-internal", path, json.dumps(generated))
    assert (
        json.loads(path.read_text())["mcp"]["servers"]["basic-memory"]["type"]
        == "local"
    )


def test_basic_memory_v2_native_entry_accepts_managed_protocol_upgrade(tmp_path):
    module = load_script()
    path = tmp_path / "opencode.json"
    entry = {
        "type": "local",
        "command": list(_V2_BUNDLE),
        "environment": {"BASIC_MEMORY_FORCE_LOCAL": "true"},
    }
    existing = {"mcp": {"basic-memory": entry}}
    generated = {"mcp": {"basic-memory": {**entry, "protocol": "2026-07-28"}}}
    path.write_text(json.dumps(existing), encoding="utf-8")
    module.merge_configs_to_file("opencode-internal", path, json.dumps(generated))
    assert (
        json.loads(path.read_text())["mcp"]["basic-memory"]["protocol"] == "2026-07-28"
    )


def test_basic_memory_native_opencode_merge_updates_existing_server_map(tmp_path):
    module = load_script()
    registry = json.loads(
        (ROOT.parent / "configs/mcp/global-mcps.json").read_text(encoding="utf-8")
    )
    spec = registry["tools"]["opencode"]
    definitions = module.resolve_defs_list(
        str(ROOT.parent / "configs/mcp/templates"), ["basic-memory"], spec, "global"
    )
    generated = module.format_configs_to_str(spec["format"], definitions)
    generated_entry = json.loads(generated)["mcp"]["basic-memory"]
    existing_entry = {
        key: value for key, value in generated_entry.items() if key != "protocol"
    }
    path = tmp_path / "opencode.json"
    path.write_text(
        json.dumps(
            {
                "mcp": {
                    "servers": {
                        "basic-memory": existing_entry,
                        "keep": {"type": "local", "command": ["keep"]},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    module.merge_configs_to_file("opencode-internal", path, generated)
    mcp = json.loads(path.read_text())["mcp"]
    assert mcp["servers"]["basic-memory"]["protocol"] == "2026-07-28"
    assert "basic-memory" not in mcp
    assert mcp["servers"]["keep"] == {"type": "local", "command": ["keep"]}


def test_basic_memory_v2_native_entry_with_different_env_refuses(tmp_path):
    module = load_script()
    path = tmp_path / "opencode.json"
    bundle = ["uvx", "basic-memory", "mcp"]
    existing = {
        "mcp": {
            "servers": {
                "basic-memory": {
                    "type": "local",
                    "command": ["uvx", "basic-memory", "mcp"],
                    "environment": {"BASIC_MEMORY_FORCE_LOCAL": "false"},
                }
            }
        }
    }
    generated = {
        "mcp": {"servers": {"basic-memory": {"type": "local", "command": bundle}}}
    }
    path.write_text(json.dumps(existing), encoding="utf-8")
    with pytest.raises(ValueError, match="refusing to overwrite"):
        module.merge_configs_to_file("opencode-internal", path, json.dumps(generated))


def test_basic_memory_toml_collision_preserves_bytes(tmp_path):
    module = load_script()
    path = tmp_path / "config.toml"
    old = '[mcp_servers.basic-memory]\ncommand = "custom"\n'
    new = '[mcp_servers.basic-memory]\ncommand = "uvx"\n'
    path.write_text(old, encoding="utf-8")
    with pytest.raises(ValueError, match="refusing to overwrite"):
        module.merge_configs_to_file("toml-mcpServers", path, new)
    assert path.read_text(encoding="utf-8") == old


def test_basic_memory_pi_adapter_user_definition_wins(tmp_path):
    module = load_script()
    path = tmp_path / "mcp-adapter.json"
    path.write_text(
        json.dumps(
            {
                "mcpServers": {"basic-memory": {"command": "private"}},
                "custom": "retain",
            }
        )
    )
    module.merge_pi_adapter_config(
        path, json.dumps({"mcpServers": {"basic-memory": {"command": "uvx"}}})
    )
    result = json.loads(path.read_text())
    assert result["mcpServers"]["basic-memory"]["command"] == "private"
    assert result["custom"] == "retain"


def test_pi_legacy_memory_collision_preserves_old_file(tmp_path):
    module = load_script()
    old = tmp_path / "mcp.json"
    adapter = tmp_path / "mcp-adapter.json"
    original = {
        "mcpServers": {
            "basic-memory": {"command": "custom-memory"},
            "other": {"command": "other"},
        }
    }
    old.write_text(json.dumps(original), encoding="utf-8")
    with pytest.raises(ValueError, match="refusing to overwrite"):
        module.migrate_pi_mcp_config(
            old,
            adapter,
            generated_data={
                "mcpServers": {
                    "basic-memory": {"command": "uvx"},
                }
            },
        )
    assert json.loads(old.read_text()) == original
    assert not adapter.exists()


def test_pi_legacy_memory_identical_registration_can_migrate(tmp_path):
    module = load_script()
    old = tmp_path / "mcp.json"
    adapter = tmp_path / "mcp-adapter.json"
    old.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "basic-memory": {"command": "uvx"},
                    "old": {"command": "preserve"},
                }
            }
        ),
        encoding="utf-8",
    )
    assert module.migrate_pi_mcp_config(
        old,
        adapter,
        generated_data={
            "mcpServers": {
                "basic-memory": {"command": "uvx"},
            }
        },
    )
    assert json.loads(adapter.read_text())["mcpServers"]["basic-memory"] == {
        "command": "uvx"
    }
    assert json.loads(adapter.read_text())["mcpServers"]["old"] == {
        "command": "preserve"
    }
    assert not old.exists()


def test_basic_memory_registry_renders_compatible_runtime_across_all_clients():
    """Prove each producer/format carries the same local, private MCP contract."""
    module = load_script()
    registry = json.loads(
        (ROOT.parent / "configs/mcp/global-mcps.json").read_text(encoding="utf-8")
    )
    templates = ROOT.parent / "configs/mcp/templates"
    expected = json.loads((templates / "basic-memory.json").read_text(encoding="utf-8"))
    assert len(registry["tools"]) == 15
    for tool, spec in registry["tools"].items():
        definitions = module.resolve_defs_list(
            str(templates), ["basic-memory"], spec, "global"
        )
        assert len(definitions) == 1, tool
        assert definitions[0]["name"] == "basic-memory"
        rendered = module.format_configs_to_str(spec["format"], definitions)
        if spec["format"] == "toml-mcpServers":
            entry = tomllib.loads(rendered)["mcp_servers"]["basic-memory"]
            env = entry["env"]
            command = [entry["command"], *entry["args"]]
        else:
            payload = json.loads(rendered)
            if spec["format"] == "json-servers":
                namespace = "servers"
            elif spec["format"] == "opencode-internal":
                namespace = "mcp"
            else:
                namespace = "mcpServers"
            entry = payload[namespace]["basic-memory"]
            env = entry.get("environment", entry.get("env", {}))
            command = (
                entry["command"]
                if isinstance(entry["command"], list)
                else [entry["command"], *entry.get("args", [])]
            )
        assert command == [expected["command"], *expected["args"]], tool
        assert env == expected["env"], tool
        if spec["format"] == "opencode-internal":
            assert entry["protocol"] == expected["protocol"], tool
        else:
            assert "protocol" not in entry, tool


def test_basic_memory_absent_from_generated_set_preserves_unproven_owner(
    tmp_path, caplog
):
    """An unselected Basic Memory name is not proof of past repo ownership."""
    module = load_script()
    path = tmp_path / "mcp.json"
    path.write_text(
        json.dumps({"mcpServers": {"basic-memory": {"command": "custom"}}}),
        encoding="utf-8",
    )
    module.merge_configs_to_file(
        "json-mcpServers-merge",
        path,
        json.dumps({"mcpServers": {"codegraph": {"command": "codegraph"}}}),
    )
    assert json.loads(path.read_text())["mcpServers"] == {
        "basic-memory": {"command": "custom"},
        "codegraph": {"command": "codegraph"},
    }
    assert "template-name matches do not prove ownership" in caplog.text


@pytest.mark.parametrize(
    "extra",
    [
        {"enabled_tools": ["search"]},
        {"disabled_tools": ["delete"]},
        {"cwd": "/private/vault"},
        {"timeout": 10},
        {"headers": {"Authorization": "Bearer {env:MY_TOKEN}"}},
    ],
)
def test_basic_memory_extra_owned_settings_refuse_overwrite(tmp_path, extra):
    module = load_script()
    path = tmp_path / "opencode.json"
    existing, generated = _v2_native_documents(extra)
    path.write_text(json.dumps(existing), encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(ValueError, match="refusing to overwrite"):
        module.merge_configs_to_file("opencode-internal", path, json.dumps(generated))
    assert path.read_bytes() == before


# --- Gemini settings.json shared-namespace merge (#393) ------------------

_SETTINGS_GENERATED = {
    "mcpServers": {"basic-memory": {"command": "uvx", "args": ["basic-memory", "mcp"]}}
}


def test_settings_merge_preserves_unrelated_user_servers_and_fields(tmp_path):
    """Gemini settings.json is a shared file; only generated names are owned."""
    module = load_script()
    path = tmp_path / "settings.json"
    user_entry = {
        "command": "/usr/local/bin/personal-notes",
        "args": ["--vault", "/vault"],
        "env": {"TOKEN": "user-owned"},
    }
    existing = {
        "mcpServers": {"personal-notes": user_entry},
        "theme": "dark",
        "ui": {"footer": "hidden"},
    }
    path.write_text(json.dumps(existing), encoding="utf-8")

    module.merge_configs_to_file(
        "json-settings-merge", path, json.dumps(_SETTINGS_GENERATED)
    )

    merged = json.loads(path.read_text())
    assert merged["mcpServers"]["personal-notes"] == user_entry
    assert "basic-memory" in merged["mcpServers"]
    assert merged["theme"] == "dark"
    assert merged["ui"] == {"footer": "hidden"}


def test_settings_merge_keeps_unmanaged_names_that_match_no_template(tmp_path):
    """No stem-based ownership: a name absent from this run is never deleted."""
    module = load_script()
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps({"mcpServers": {"sentry": {"command": "user-sentry"}}}),
        encoding="utf-8",
    )

    module.merge_configs_to_file(
        "json-settings-merge", path, json.dumps(_SETTINGS_GENERATED)
    )

    merged = json.loads(path.read_text())
    assert merged["mcpServers"]["sentry"] == {"command": "user-sentry"}
    assert "basic-memory" in merged["mcpServers"]


def test_settings_merge_is_idempotent(tmp_path):
    module = load_script()
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")

    module.merge_configs_to_file(
        "json-settings-merge", path, json.dumps(_SETTINGS_GENERATED)
    )
    first = path.read_text(encoding="utf-8")
    module.merge_configs_to_file(
        "json-settings-merge", path, json.dumps(_SETTINGS_GENERATED)
    )
    assert path.read_text(encoding="utf-8") == first


def test_settings_merge_refuses_malformed_namespace_without_mutating(tmp_path):
    module = load_script()
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps({"mcpServers": ["not", "an", "object"], "theme": "dark"}),
        encoding="utf-8",
    )
    before = path.read_bytes()

    with pytest.raises(ValueError, match="must be an object"):
        module.merge_configs_to_file(
            "json-settings-merge", path, json.dumps(_SETTINGS_GENERATED)
        )

    assert path.read_bytes() == before


# --- TOML mcp_servers preservation (#394) --------------------------------

_TOML_GENERATED = """[mcp_servers.codegraph]
command = "codegraph"
args = ["serve"]
"""


def test_toml_merge_preserves_ungenerated_user_tables(tmp_path):
    """A table this run does not generate belongs to the user."""
    module = load_script()
    path = tmp_path / "config.toml"
    path.write_text(
        'model = "gpt"\n\n'
        "[mcp_servers.personal-notes]\n"
        'command = "/usr/local/bin/pn"\n'
        'args = ["--vault", "/vault"]\n\n'
        "[mcp_servers.personal-notes.env]\n"
        'TOKEN = "user-owned"\n',
        encoding="utf-8",
    )

    module.merge_configs_to_file("toml-mcpServers", path, _TOML_GENERATED)

    import tomllib

    merged = tomllib.loads(path.read_text(encoding="utf-8"))
    assert merged["model"] == "gpt"
    assert merged["mcp_servers"]["personal-notes"] == {
        "command": "/usr/local/bin/pn",
        "args": ["--vault", "/vault"],
        "env": {"TOKEN": "user-owned"},
    }
    assert merged["mcp_servers"]["codegraph"]["command"] == "codegraph"


def test_toml_merge_replaces_only_the_generated_name(tmp_path):
    module = load_script()
    path = tmp_path / "config.toml"
    path.write_text(
        "[mcp_servers.codegraph]\n"
        'command = "stale"\n\n'
        "[mcp_servers.other]\n"
        'command = "keep"\n',
        encoding="utf-8",
    )

    module.merge_configs_to_file("toml-mcpServers", path, _TOML_GENERATED)

    import tomllib

    merged = tomllib.loads(path.read_text(encoding="utf-8"))
    assert merged["mcp_servers"]["codegraph"]["command"] == "codegraph"
    assert merged["mcp_servers"]["other"]["command"] == "keep"


def test_toml_merge_is_two_pass_stable(tmp_path):
    module = load_script()
    path = tmp_path / "config.toml"
    path.write_text('[mcp_servers.user]\ncommand = "keep"\n', encoding="utf-8")
    module.merge_configs_to_file("toml-mcpServers", path, _TOML_GENERATED)
    first = path.read_text(encoding="utf-8")
    module.merge_configs_to_file("toml-mcpServers", path, _TOML_GENERATED)
    assert path.read_text(encoding="utf-8") == first


def test_toml_merge_still_refuses_multiline_strings(tmp_path):
    module = load_script()
    path = tmp_path / "config.toml"
    path.write_text(
        '[mcp_servers.user]\ncommand = """\n[mcp_servers.evil]\n"""\n',
        encoding="utf-8",
    )
    before = path.read_bytes()
    with pytest.raises(ValueError, match="multiline"):
        module.merge_configs_to_file("toml-mcpServers", path, _TOML_GENERATED)
    assert path.read_bytes() == before


def test_toml_merge_refuses_quoted_mcp_table_names(tmp_path):
    module = load_script()
    path = tmp_path / "config.toml"
    path.write_text('[mcp_servers."odd name"]\ncommand = "x"\n', encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(ValueError, match="quoted MCP table names"):
        module.merge_configs_to_file("toml-mcpServers", path, _TOML_GENERATED)
    assert path.read_bytes() == before


def test_toml_merge_keeps_array_of_tables_alongside_generated_servers(tmp_path):
    """A neighbouring array-of-tables must not be disturbed by the merge."""
    module = load_script()
    path = tmp_path / "config.toml"
    path.write_text(
        '[mcp_servers.old]\ncommand = "old"\n[[user.items]]\nname = "keep"\n',
        encoding="utf-8",
    )

    module.merge_configs_to_file(
        "toml-mcpServers", path, '[mcp_servers.new]\ncommand = "new"\n'
    )

    import tomllib

    merged = tomllib.loads(path.read_text(encoding="utf-8"))
    assert merged["user"]["items"] == [{"name": "keep"}]
    assert merged["mcp_servers"] == {
        "old": {"command": "old"},
        "new": {"command": "new"},
    }


# --- write safety (#395) -------------------------------------------------


def test_merge_refuses_symlinked_destination(tmp_path):
    module = load_script()
    real = tmp_path / "real.json"
    real.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
    link = tmp_path / "link.json"
    link.symlink_to(real)
    before = real.read_bytes()
    with pytest.raises(ValueError, match="symlink"):
        module.merge_configs_to_file(
            "json-mcpServers-merge", link, json.dumps({"mcpServers": {"a": {}}})
        )
    assert real.read_bytes() == before


def test_merge_refuses_hardlinked_destination(tmp_path):
    module = load_script()
    original = tmp_path / "original.json"
    original.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
    second = tmp_path / "second.json"
    os.link(original, second)
    before = original.read_bytes()
    with pytest.raises(ValueError, match="link"):
        module.merge_configs_to_file(
            "json-mcpServers-merge", second, json.dumps({"mcpServers": {"a": {}}})
        )
    assert original.read_bytes() == before


def test_failed_write_leaves_previous_file_intact(tmp_path, monkeypatch):
    module = load_script()
    path = tmp_path / "client.json"
    path.write_text(json.dumps({"mcpServers": {"keep": {"command": "x"}}}))
    before = path.read_bytes()

    def _boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(module.os, "replace", _boom)
    with pytest.raises(OSError):
        module.merge_configs_to_file(
            "json-mcpServers-merge", path, json.dumps({"mcpServers": {"a": {}}})
        )
    assert path.read_bytes() == before
    assert not [
        n for n in os.listdir(tmp_path) if n.startswith(".mcp-") and n.endswith(".tmp")
    ]


def test_atomic_write_leaves_no_temporary_files(tmp_path):
    module = load_script()
    path = tmp_path / "client.json"
    path.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
    module.merge_configs_to_file(
        "json-mcpServers-merge",
        path,
        json.dumps({"mcpServers": {"a": {"command": "c"}}}),
    )
    assert sorted(p.name for p in tmp_path.iterdir()) == ["client.json"]


@pytest.mark.parametrize("kind", ["symlink", "hardlink"])
def test_mcp_backup_refuses_link_without_mutating_files(tmp_path, kind):
    module = load_script()
    path = tmp_path / "client.json"
    write_config(path, {"keep": {}})
    before = path.read_bytes()
    unrelated = tmp_path / "unrelated"
    unrelated.write_bytes(b"unrelated")
    backup = tmp_path / "client.json.bak"
    if kind == "symlink":
        backup.symlink_to(unrelated)
    else:
        os.link(unrelated, backup)
    with pytest.raises(ValueError, match="link"):
        module.merge_configs_to_file(
            "json-mcpServers-merge",
            path,
            json.dumps({"mcpServers": {"new": {}}}),
            backup=True,
        )
    assert path.read_bytes() == before
    assert unrelated.read_bytes() == b"unrelated"
    assert backup.read_bytes() == b"unrelated"


def test_mcp_linked_parent_refused_before_read(tmp_path):
    module = load_script()
    real = tmp_path / "real"
    real.mkdir()
    path = real / "client.json"
    path.write_bytes(b"not even JSON")
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        module.merge_configs_to_file(
            "json-mcpServers-merge", link / path.name, "{}", backup=True
        )
    assert path.read_bytes() == b"not even JSON"
    assert sorted(p.name for p in real.iterdir()) == ["client.json"]


def test_backup_failure_and_explicit_opt_out(tmp_path, monkeypatch):
    module = load_script()
    path = tmp_path / "client.json"
    write_config(path, {"keep": {}})
    before = path.read_bytes()
    replace = module.os.replace

    def fail_backup(source, destination):
        if str(destination).endswith(".bak"):
            raise OSError("disk full")
        return replace(source, destination)

    monkeypatch.setattr(module.os, "replace", fail_backup)
    output = json.dumps({"mcpServers": {"new": {}}})
    with pytest.raises(OSError, match="backup failed"):
        module.merge_configs_to_file("json-mcpServers-merge", path, output, backup=True)
    assert path.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["client.json"]
    module.merge_configs_to_file("json-mcpServers-merge", path, output)
    assert read_config(path)["mcpServers"] == {"keep": {}, "new": {}}


def test_mcp_backup_preserves_original_bytes_and_noop(tmp_path):
    module = load_script()
    path = tmp_path / "client.json"
    before = b'{"mcpServers": {}}\r\n'
    path.write_bytes(before)
    output = json.dumps({"mcpServers": {"new": {}}})
    module.merge_configs_to_file("json-mcpServers-merge", path, output, backup=True)
    backup = tmp_path / "client.json.bak"
    assert backup.read_bytes() == before
    snapshot = path.stat()
    module.merge_configs_to_file("json-mcpServers-merge", path, output, backup=True)
    assert backup.read_bytes() == before
    assert path.stat().st_mtime_ns == snapshot.st_mtime_ns


@pytest.mark.parametrize("name", ["mcp.json", "mcp-adapter.json"])
def test_pi_migration_refuses_linked_leaf(tmp_path, name):
    module = load_script()
    old = tmp_path / "mcp.json"
    adapter = tmp_path / "mcp-adapter.json"
    real = tmp_path / "unrelated"
    real.write_bytes(b"not JSON")
    for path in (old, adapter):
        if path.name == name:
            path.symlink_to(real)
        else:
            write_config(path, {"keep": {}})
    with pytest.raises(ValueError, match="symlink"):
        module.migrate_pi_mcp_config(old, adapter)
    assert old.exists() and adapter.exists()
    assert real.read_bytes() == b"not JSON"
    assert not list(tmp_path.glob("*.bak"))


def test_pi_migration_backs_up_legacy_bytes(tmp_path):
    module = load_script()
    old = tmp_path / "mcp.json"
    adapter = tmp_path / "mcp-adapter.json"
    write_config(old, {"legacy": {}})
    before = old.read_bytes()
    assert module.migrate_pi_mcp_config(old, adapter)
    assert not old.exists()
    assert (tmp_path / "mcp.json.bak").read_bytes() == before
    assert read_config(adapter)["mcpServers"] == {"legacy": {}}


def test_pi_orchestration_refuses_linked_backup(tmp_path, monkeypatch):
    module = load_script()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("DOTFILES_RUN_MCP_SETUP", "1")
    directory = tmp_path / ".pi" / "agent"
    directory.mkdir(parents=True)
    adapter = directory / "mcp-adapter.json"
    write_config(adapter, {"keep": {}})
    before = adapter.read_bytes()
    unrelated = tmp_path / "unrelated"
    unrelated.write_bytes(b"unrelated")
    (directory / "mcp-adapter.json.bak").symlink_to(unrelated)
    monkeypatch.setattr(
        module,
        "resolve_defs_list",
        lambda *_args: [{"name": "new", "command": "generated"}],
    )
    monkeypatch.setattr(
        module,
        "format_configs_to_str",
        lambda *_args: json.dumps({"mcpServers": {"new": {}}}),
    )
    args = _args(tmp_path)
    args.no_backup = False
    with pytest.raises(ValueError, match="symlink"):
        module.orchestrate_mcp_config(args)
    assert adapter.read_bytes() == before
    assert unrelated.read_bytes() == b"unrelated"


@pytest.mark.parametrize("fail_at", [1, 2])
def test_mcp_fsync_failure_preserves_recoverable_bytes(tmp_path, monkeypatch, fail_at):
    module = load_script()
    path = tmp_path.resolve() / "client.json"
    backup = path.with_suffix(".json.bak")
    path.write_bytes(b"original")
    backup.write_bytes(b"previous backup")
    expected = module._mcp_file_stat(path)
    real_fsync = module.os.fsync
    calls = 0

    def fail_selected_fsync(fd):
        nonlocal calls
        calls += 1
        if calls == fail_at:
            raise OSError("injected fsync failure")
        real_fsync(fd)

    monkeypatch.setattr(module.os, "fsync", fail_selected_fsync)
    with pytest.raises(OSError, match="backup failed|injected fsync failure"):
        module._write_mcp_destination(path, b"updated", expected=expected, backup=True)
    assert calls == fail_at
    assert path.read_bytes() == b"original"
    assert backup.read_bytes() == (b"previous backup" if fail_at == 1 else b"original")
    assert sorted(p.name for p in path.parent.iterdir()) == [
        "client.json",
        "client.json.bak",
    ]


def test_mcp_snapshot_refuses_intervening_writer(tmp_path, monkeypatch):
    module = load_script()
    path = tmp_path.resolve() / "client.json"
    path.write_bytes(b"original")
    expected = module._mcp_file_stat(path)
    real_fsync = module.os.fsync

    def intervening_write(fd):
        real_fsync(fd)
        path.write_bytes(b"independent newer content")

    monkeypatch.setattr(module.os, "fsync", intervening_write)
    with pytest.raises(ValueError, match="changed during configuration"):
        module._write_mcp_destination(path, b"stale output", expected=expected)
    assert path.read_bytes() == b"independent newer content"
    assert list(path.parent.iterdir()) == [path]


@pytest.mark.skipif(os.name != "posix", reason="POSIX ownership and mode semantics")
def test_mcp_replacement_preserves_mode_and_private_backup(tmp_path):
    module = load_script()
    path = tmp_path.resolve() / "client.json"
    backup = path.with_suffix(".json.bak")
    path.write_bytes(b"original")
    path.chmod(0o640)
    backup.write_bytes(b"previous backup")
    backup.chmod(0o644)
    expected = module._mcp_file_stat(path)
    module._write_mcp_destination(path, b"updated", expected=expected, backup=True)
    assert path.read_bytes() == b"updated"
    assert path.stat().st_mode & 0o777 == 0o640
    assert path.stat().st_uid == expected.st_uid
    assert backup.read_bytes() == b"original"
    assert backup.stat().st_mode & 0o077 == 0


@pytest.mark.skipif(not hasattr(os, "geteuid"), reason="POSIX ownership check")
def test_mcp_refuses_foreign_owner_without_backup(tmp_path, monkeypatch):
    module = load_script()
    path = tmp_path.resolve() / "client.json"
    path.write_bytes(b"original")
    expected = module._mcp_file_stat(path)
    monkeypatch.setattr(module.os, "geteuid", lambda: expected.st_uid + 1)
    with pytest.raises(ValueError, match="owned by another user"):
        module._write_mcp_destination(path, b"updated", expected=expected, backup=False)
    assert path.read_bytes() == b"original"
    assert list(path.parent.iterdir()) == [path]


def test_mcp_refuses_directory_destination(tmp_path):
    module = load_script()
    path = tmp_path.resolve() / "client.json"
    path.mkdir()
    with pytest.raises(ValueError, match="non-regular"):
        module._write_mcp_destination(path, b"updated", expected=None)
    assert path.is_dir()
    assert list(path.parent.iterdir()) == [path]
