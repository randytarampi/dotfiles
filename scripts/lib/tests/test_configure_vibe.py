"""Lifecycle, ownership and MCP projection tests for configure-vibe.py."""

import importlib.util
import json
import os
import sys
import tomllib
from pathlib import Path
from unittest.mock import patch

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(TESTS_DIR, "..", "..", ".."))

SPEC = importlib.util.spec_from_file_location(
    "configure_vibe",
    os.path.join(REPO_ROOT, "scripts", "configure-vibe.py"),
)
assert SPEC and SPEC.loader
configure_vibe = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(configure_vibe)


@pytest.fixture()
def vibe_home(tmp_path, monkeypatch):
    home = tmp_path / ".vibe"
    monkeypatch.setattr(configure_vibe, "VIBE_HOME", home)
    monkeypatch.setattr(configure_vibe, "CONFIG_D_DIR", home / "config.d")
    monkeypatch.setattr(configure_vibe, "AGENTS_MD", home / "AGENTS.md")
    return home


def _install(vibe_home, *args):
    return configure_vibe.main(list(args))


def _assert_clean_failure(vibe_home):
    assert not (vibe_home / "config.d").exists() or not list(
        (vibe_home / "config.d").iterdir()
    )
    assert not (vibe_home / ".dotfiles-manifest.json").exists()
    assert not (vibe_home / "AGENTS.md").exists()


def test_sha256_helpers():
    assert configure_vibe.sha256_text("hello") == configure_vibe.sha256_text("hello")
    assert len(configure_vibe.sha256_text("hello")) == 64


def test_manifest_roundtrip_uses_valid_fragment_name(vibe_home):
    manifest = {"10-dotfiles-core.toml": {"sha256": "a" * 64, "description": "test"}}
    configure_vibe.save_manifest(manifest)
    assert configure_vibe.load_manifest() == manifest


def test_manifest_rejects_traversal_and_malformed_entries(vibe_home):
    vibe_home.mkdir(parents=True)
    for payload in (
        {"../config.toml": {"sha256": "a" * 64}},
        {"10-dotfiles-core.toml": {"sha256": "short"}},
        {"10-dotfiles-core.toml": {"sha256": "a" * 64, "extra": 1}},
        ["not", "an", "object"],
    ):
        (vibe_home / ".dotfiles-manifest.json").write_text(json.dumps(payload))
        with pytest.raises(configure_vibe.ConfigError):
            configure_vibe.load_manifest()


def test_dry_run_and_empty_check_do_not_write(vibe_home):
    assert _install(vibe_home, "--dry-run") == 0
    _assert_clean_failure(vibe_home)
    assert _install(vibe_home, "--check") == 1
    _assert_clean_failure(vibe_home)


def test_install_is_idempotent_and_preserves_unowned_agents_bytes(vibe_home):
    vibe_home.mkdir(parents=True)
    original = "# User notes\n\nKeep this text.\n"
    (vibe_home / "AGENTS.md").write_text(original)
    assert _install(vibe_home) == 0
    first = (vibe_home / "AGENTS.md").read_bytes()
    assert first.startswith(original.encode())
    mtimes = {
        path.name: path.stat().st_mtime_ns
        for path in list((vibe_home / "config.d").iterdir())
        + [vibe_home / "AGENTS.md", vibe_home / ".dotfiles-manifest.json"]
    }
    assert _install(vibe_home) == 0
    assert (vibe_home / "AGENTS.md").read_bytes() == first
    for path in list((vibe_home / "config.d").iterdir()) + [
        vibe_home / "AGENTS.md",
        vibe_home / ".dotfiles-manifest.json",
    ]:
        assert path.stat().st_mtime_ns == mtimes[path.name]
    assert _install(vibe_home, "--check") == 0


def test_safe_upgrade_uses_prior_owned_hash(vibe_home):
    assert _install(vibe_home) == 0
    manifest_path = vibe_home / ".dotfiles-manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["10-dotfiles-core.toml"]["sha256"] = configure_vibe.sha256_text(
        "old owned content"
    )
    manifest_path.write_text(json.dumps(manifest))
    fragment = vibe_home / "config.d" / "10-dotfiles-core.toml"
    fragment.write_text("old owned content")
    assert _install(vibe_home) == 0
    assert (
        fragment.read_text()
        == configure_vibe.FRAGMENTS["10-dotfiles-core.toml"]["content"]
    )
    assert _install(vibe_home, "--check") == 0


def test_drifted_install_refuses_without_force_and_force_backs_up(vibe_home):
    assert _install(vibe_home) == 0
    fragment = vibe_home / "config.d" / "10-dotfiles-core.toml"
    fragment.write_text("user drift")
    assert _install(vibe_home) == 1
    assert fragment.read_text() == "user drift"
    assert _install(vibe_home, "--force") == 0
    assert (
        fragment.read_text()
        == configure_vibe.FRAGMENTS["10-dotfiles-core.toml"]["content"]
    )
    assert Path(str(fragment) + ".bak").exists()


def test_unowned_identical_fragment_is_not_adopted_without_force(vibe_home):
    config_d = vibe_home / "config.d"
    config_d.mkdir(parents=True)
    fragment = config_d / "10-dotfiles-core.toml"
    fragment.write_text(configure_vibe.FRAGMENTS["10-dotfiles-core.toml"]["content"])
    before = fragment.read_bytes()
    assert _install(vibe_home) == 1
    assert fragment.read_bytes() == before
    assert not (vibe_home / ".dotfiles-manifest.json").exists()
    assert _install(vibe_home, "--force") == 0
    assert configure_vibe.load_manifest()["10-dotfiles-core.toml"][
        "sha256"
    ] == configure_vibe.sha256_text(before.decode())


@pytest.mark.parametrize("kind", ["check-retire", "check-force"])
def test_incompatible_flags_rejected_without_writes(vibe_home, kind):
    args = ["--check", "--retire"] if kind == "check-retire" else ["--check", "--force"]
    assert _install(vibe_home, *args) == 2
    _assert_clean_failure(vibe_home)


def test_retire_refuses_drift_and_preserves_manifest_and_agents(vibe_home):
    assert _install(vibe_home) == 0
    fragment = vibe_home / "config.d" / "10-dotfiles-core.toml"
    fragment.write_text("drift")
    agents_before = (vibe_home / "AGENTS.md").read_bytes()
    manifest_before = (vibe_home / ".dotfiles-manifest.json").read_bytes()
    assert _install(vibe_home, "--retire") == 1
    assert fragment.read_text() == "drift"
    assert (vibe_home / "AGENTS.md").read_bytes() == agents_before
    assert (vibe_home / ".dotfiles-manifest.json").read_bytes() == manifest_before


def test_retire_force_removes_and_leaves_unowned_agents_bytes(vibe_home):
    vibe_home.mkdir(parents=True)
    (vibe_home / "AGENTS.md").write_text("keep-before\n")
    assert _install(vibe_home) == 0
    content = (vibe_home / "AGENTS.md").read_text()
    assert content.startswith("keep-before\n")
    assert content.endswith(configure_vibe.AGENTS_MARKER_END + "\n")
    assert _install(vibe_home, "--retire") == 0
    assert (vibe_home / "AGENTS.md").read_text() == "keep-before\n"
    assert not (vibe_home / ".dotfiles-manifest.json").exists()
    assert not any((vibe_home / "config.d").iterdir())


def test_manifest_traversal_never_deletes_user_config(vibe_home):
    vibe_home.mkdir(parents=True)
    user_config = vibe_home / "config.toml"
    user_config.write_text("user-owned")
    (vibe_home / ".dotfiles-manifest.json").write_text(
        json.dumps(
            {"../config.toml": {"sha256": configure_vibe.sha256_text("user-owned")}}
        )
    )
    assert _install(vibe_home, "--retire") == 1
    assert user_config.read_text() == "user-owned"
    assert (vibe_home / ".dotfiles-manifest.json").exists()


def test_symlinked_config_dir_is_rejected(vibe_home, tmp_path):
    vibe_home.mkdir(parents=True)
    real = tmp_path / "real-config-d"
    real.mkdir()
    (vibe_home / "config.d").symlink_to(real)
    assert _install(vibe_home) == 1
    assert not list(real.iterdir())


def test_partial_write_failure_restores_files_and_manifest(vibe_home):
    assert _install(vibe_home) == 0
    fragment = vibe_home / "config.d" / "10-dotfiles-core.toml"
    fragment.write_text("owned drift")
    manifest_path = vibe_home / ".dotfiles-manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["10-dotfiles-core.toml"]["sha256"] = configure_vibe.sha256_text(
        "owned drift"
    )
    manifest_path.write_text(json.dumps(manifest))
    agents_before = (vibe_home / "AGENTS.md").read_bytes()
    manifest_before = manifest_path.read_bytes()
    (vibe_home / "AGENTS.md").write_text("changed")
    agents_changed = (vibe_home / "AGENTS.md").read_bytes()
    with patch.object(configure_vibe, "save_manifest", side_effect=OSError("boom")):
        assert _install(vibe_home, "--force") == 1
    assert fragment.read_text() == "owned drift"
    assert (vibe_home / "AGENTS.md").read_bytes() == agents_changed
    assert manifest_path.read_bytes() == manifest_before
    assert agents_before != agents_changed


def test_malformed_agents_markers_are_refused(vibe_home):
    vibe_home.mkdir(parents=True)
    original = configure_vibe.AGENTS_MARKER_START + "\nabc\n"
    (vibe_home / "AGENTS.md").write_text(original)
    assert _install(vibe_home) == 1
    assert (vibe_home / "AGENTS.md").read_text() == original


def test_mcp_projection_uses_vibe_transport_and_secure_auth_refs(vibe_home):
    assert _install(vibe_home) == 0
    text = (vibe_home / "config.d" / "30-dotfiles-mcps.toml").read_text()
    parsed = tomllib.loads(text)
    servers = {entry["name"]: entry for entry in parsed["mcp_servers"]}
    assert "github" in servers and "context7" in servers
    assert servers["github"]["transport"] == "streamable-http"
    assert servers["github"]["url"] == "https://api.githubcopilot.com/mcp/"
    assert servers["github"]["auth"] == {
        "type": "static",
        "api_key_env": "GH_TOKEN",
        "api_key_header": "Authorization",
        "api_key_format": "Bearer {token}",
    }
    assert servers["context7"]["auth"]["api_key_env"] == "CONTEXT7_API_KEY"
    assert servers["basic-memory"]["transport"] == "stdio"
    assert servers["basic-memory"]["command"] == "uvx"
    assert servers["basic-memory"]["env"]["UV_OFFLINE"] == "1"
    assert servers["codegraph"]["transport"] == "stdio"
    assert all(entry.get("command") != "" for entry in servers.values())
    assert "Notion" not in servers and "MongoDB" not in servers


def test_mcp_projection_reports_missing_and_unsupported_entries(
    monkeypatch, caplog, tmp_path
):
    repo = tmp_path / "repo"
    (repo / "configs/mcp/templates").mkdir(parents=True)
    registry = {
        "project_mcp_templates": ["notion"],
        "tools": {
            "vibe": {
                "mcp_servers": [
                    {"template": "missing-template"},
                    {"template": "envref"},
                ]
            }
        },
    }
    (repo / "configs/mcp/global-mcps.json").write_text(json.dumps(registry))
    (repo / "configs/mcp/templates/envref.json").write_text(
        json.dumps(
            {
                "name": "envref",
                "type": "command",
                "command": "npx",
                "args": ["-y", "server"],
                "env": {"SECRET": "${MISSING_SECRET}"},
            }
        )
    )

    class FakeResolver:
        @staticmethod
        def resolve_defs_list(
            templates_dir, template_names, tool_config, mode, **kwargs
        ):
            result = []
            for name in template_names:
                path = Path(templates_dir) / f"{name}.json"
                if path.exists():
                    result.append(json.loads(path.read_text()))
            return result

    monkeypatch.setattr(configure_vibe, "DOTFILES_DIR", str(repo))
    monkeypatch.setattr(
        configure_vibe, "_load_configure_mcp_tool", lambda: FakeResolver()
    )
    rendered = configure_vibe.generate_mcp_toml()
    assert "missing-template" in rendered
    assert "template missing" in rendered
    assert "envref" in rendered
    assert "runtime interpolation unsupported" in rendered
    assert "project MCP templates withheld" not in rendered
    assert tomllib.loads(rendered) == {}


def test_project_mode_reports_unsupported_without_writes(vibe_home):
    assert _install(vibe_home, "--mode", "project") == 2
    _assert_clean_failure(vibe_home)


def test_force_backup_symlink_cannot_write_through_user_config(vibe_home, tmp_path):
    assert _install(vibe_home) == 0
    fragment = vibe_home / "config.d" / "10-dotfiles-core.toml"
    fragment.write_text("drift")
    synthetic = tmp_path / "synthetic-user-config.toml"
    synthetic.write_text("user-owned\n")
    Path(str(fragment) + ".bak").symlink_to(synthetic)
    assert _install(vibe_home, "--force") == 1
    assert synthetic.read_text() == "user-owned\n"
    assert fragment.read_text() == "drift"


def test_agents_backup_symlink_cannot_write_through_user_config(vibe_home, tmp_path):
    assert _install(vibe_home) == 0
    agents = vibe_home / "AGENTS.md"
    agents.write_text("changed by user\n")
    synthetic = tmp_path / "synthetic-agents-config.md"
    synthetic.write_text("user-owned\n")
    Path(str(agents) + ".bak").symlink_to(synthetic)
    assert _install(vibe_home, "--force") == 1
    assert synthetic.read_text() == "user-owned\n"
    assert agents.read_text() == "changed by user\n"


def test_backup_failure_aborts_before_mutation(vibe_home, monkeypatch):
    assert _install(vibe_home) == 0
    fragment = vibe_home / "config.d" / "10-dotfiles-core.toml"
    fragment.write_text("drift")
    manifest_before = (vibe_home / ".dotfiles-manifest.json").read_bytes()
    monkeypatch.setattr(
        configure_vibe,
        "_safe_backup",
        lambda path: (_ for _ in ()).throw(OSError("backup denied")),
    )
    assert _install(vibe_home, "--force") == 1
    assert fragment.read_text() == "drift"
    assert (vibe_home / ".dotfiles-manifest.json").read_bytes() == manifest_before


def test_retirement_failure_on_second_unlink_restores_everything(
    vibe_home, monkeypatch
):
    assert _install(vibe_home) == 0
    fragments = {
        path.name: path.read_bytes() for path in (vibe_home / "config.d").iterdir()
    }
    agents_before = (vibe_home / "AGENTS.md").read_bytes()
    manifest_before = (vibe_home / ".dotfiles-manifest.json").read_bytes()
    original_unlink = Path.unlink
    state = {"calls": 0}

    def flaky_unlink(self, *args, **kwargs):
        if (vibe_home / "config.d") in self.parents:
            state["calls"] += 1
            if state["calls"] == 2:
                raise PermissionError("second unlink denied")
        return original_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", flaky_unlink)
    assert _install(vibe_home, "--retire") == 1
    assert {
        path.name: path.read_bytes() for path in (vibe_home / "config.d").iterdir()
    } == fragments
    assert (vibe_home / "AGENTS.md").read_bytes() == agents_before
    assert (vibe_home / ".dotfiles-manifest.json").read_bytes() == manifest_before


def test_retirement_manifest_unlink_failure_restores_fragments_and_agents(
    vibe_home, monkeypatch
):
    assert _install(vibe_home) == 0
    fragments = {
        path.name: path.read_bytes() for path in (vibe_home / "config.d").iterdir()
    }
    agents_before = (vibe_home / "AGENTS.md").read_bytes()
    manifest_before = (vibe_home / ".dotfiles-manifest.json").read_bytes()
    original_unlink = Path.unlink

    def flaky_unlink(self, *args, **kwargs):
        if self.name == ".dotfiles-manifest.json":
            raise PermissionError("manifest unlink denied")
        return original_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", flaky_unlink)
    assert _install(vibe_home, "--retire") == 1
    assert {
        path.name: path.read_bytes() for path in (vibe_home / "config.d").iterdir()
    } == fragments
    assert (vibe_home / "AGENTS.md").read_bytes() == agents_before
    assert (vibe_home / ".dotfiles-manifest.json").read_bytes() == manifest_before


def test_crlf_prefix_preserved_across_install_check_idempotence_and_retire(vibe_home):
    vibe_home.mkdir(parents=True)
    original = b"# User notes\r\n\r\nKeep these bytes.\r\n"
    (vibe_home / "AGENTS.md").write_bytes(original)
    assert _install(vibe_home) == 0
    installed = (vibe_home / "AGENTS.md").read_bytes()
    assert installed.startswith(original)
    assert b"\r\n" in installed[len(original) :]
    assert _install(vibe_home) == 0
    assert (vibe_home / "AGENTS.md").read_bytes() == installed
    assert _install(vibe_home, "--check") == 0
    assert _install(vibe_home, "--retire") == 0
    assert (vibe_home / "AGENTS.md").read_bytes() == original


def test_chmod_failure_rolls_back_fragment_and_manifest(vibe_home, monkeypatch):
    assert _install(vibe_home) == 0
    fragment = vibe_home / "config.d" / "10-dotfiles-core.toml"
    fragment.write_text("drift")
    manifest_path = vibe_home / ".dotfiles-manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["10-dotfiles-core.toml"]["sha256"] = configure_vibe.sha256_text("drift")
    manifest_path.write_text(json.dumps(manifest))
    manifest_before = manifest_path.read_bytes()
    original_chmod = configure_vibe.os.chmod
    state = {"failed": False}

    def flaky_chmod(path, mode):
        if str(path) == str(fragment) and not state["failed"]:
            state["failed"] = True
            raise PermissionError("chmod denied")
        return original_chmod(path, mode)

    monkeypatch.setattr(configure_vibe.os, "chmod", flaky_chmod)
    assert _install(vibe_home, "--force") == 1
    assert fragment.read_text() == "drift"
    assert manifest_path.read_bytes() == manifest_before


def test_fresh_install_failure_removes_new_directories(vibe_home, monkeypatch):
    monkeypatch.setattr(
        configure_vibe,
        "save_manifest",
        lambda manifest: (_ for _ in ()).throw(OSError("manifest write denied")),
    )
    assert _install(vibe_home) == 1
    assert not vibe_home.exists()


def test_existing_directory_mode_is_restored_on_failure(vibe_home, monkeypatch):
    config_d = vibe_home / "config.d"
    config_d.mkdir(parents=True)
    config_d.chmod(0o755)
    monkeypatch.setattr(
        configure_vibe,
        "save_manifest",
        lambda manifest: (_ for _ in ()).throw(OSError("manifest write denied")),
    )
    assert _install(vibe_home) == 1
    assert config_d.stat().st_mode & 0o777 == 0o755
    assert list(config_d.iterdir()) == []
    assert not (vibe_home / ".dotfiles-manifest.json").exists()


def test_manifest_only_repair_is_saved_and_audit_passes(vibe_home):
    assert _install(vibe_home) == 0
    manifest_path = vibe_home / ".dotfiles-manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["10-dotfiles-core.toml"]["sha256"] = "0" * 64
    manifest_path.write_text(json.dumps(manifest))
    fragment = vibe_home / "config.d" / "10-dotfiles-core.toml"
    mtime = fragment.stat().st_mtime_ns
    assert _install(vibe_home, "--check") == 1
    assert _install(vibe_home) == 0
    assert fragment.stat().st_mtime_ns == mtime
    assert configure_vibe.load_manifest()["10-dotfiles-core.toml"][
        "sha256"
    ] == configure_vibe.sha256_text(
        configure_vibe.FRAGMENTS["10-dotfiles-core.toml"]["content"]
    )
    assert _install(vibe_home, "--check") == 0


def test_failure_removes_nested_created_ancestors(tmp_path, monkeypatch):
    home = tmp_path / "nested" / "deep" / ".vibe"
    monkeypatch.setattr(configure_vibe, "VIBE_HOME", home)
    monkeypatch.setattr(configure_vibe, "CONFIG_D_DIR", home / "config.d")
    monkeypatch.setattr(configure_vibe, "AGENTS_MD", home / "AGENTS.md")
    monkeypatch.setattr(
        configure_vibe,
        "save_manifest",
        lambda manifest: (_ for _ in ()).throw(OSError("manifest write denied")),
    )
    assert configure_vibe.main([]) == 1
    assert not (tmp_path / "nested").exists()
