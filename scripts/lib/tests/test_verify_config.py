from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace
import json
import pytest

SCRIPT_PATH = Path(__file__).resolve().parents[2] / "verify-config.py"
SPEC = spec_from_file_location("verify_config", SCRIPT_PATH)
assert SPEC is not None
assert SPEC.loader is not None
VERIFY_CONFIG = module_from_spec(SPEC)
SPEC.loader.exec_module(VERIFY_CONFIG)
PATCHER_PATH = Path(__file__).resolve().parents[2] / "configure-litellm-venv.py"
PATCHER_SPEC = spec_from_file_location("litellm_venv_patch_for_doctor", PATCHER_PATH)
assert PATCHER_SPEC is not None and PATCHER_SPEC.loader is not None
PATCHER = module_from_spec(PATCHER_SPEC)
PATCHER_SPEC.loader.exec_module(PATCHER)


def _mock_git_and_chezmoi(monkeypatch, current, worktree_output, source):
    monkeypatch.setattr(
        VERIFY_CONFIG.shutil,
        "which",
        lambda name: f"/usr/bin/{name}",
    )

    def fake_run(args, **kwargs):
        if args[-1] == "source-path":
            return SimpleNamespace(returncode=0, stdout=f"{source}\n")
        assert args == [
            "/usr/bin/git",
            "-C",
            str(current),
            "worktree",
            "list",
            "--porcelain",
        ]
        return SimpleNamespace(returncode=0, stdout=worktree_output)

    monkeypatch.setattr(VERIFY_CONFIG.subprocess, "run", fake_run)


def test_litellm_routing_validation_is_structural_and_port_aware():
    safe = """
# .mozart and http://127.0.0.1:4000 are comments, not routing
model_list:
  - model_name: openai/wolf.mozart-v1
    litellm_params:
      model: openai/wolf.mozart-v1
      api_base: http://evil.localhost:4000/v1
"""
    assert VERIFY_CONFIG.validate_litellm_routing_text(safe)
    assert not VERIFY_CONFIG.validate_litellm_routing_text(
        'model_list:\n  - litellm_params:\n      api_base: "http://LOCALHOST:4000/v1"\n'
    )


def test_litellm_venv_patch_status_reports_applied_and_drift(tmp_path):
    root = (
        tmp_path
        / ".local/share/litellm/venv/lib/python3.11/site-packages/litellm/proxy"
    )
    root.mkdir(parents=True)
    utils = root / "utils.py"
    env = {"DOTFILES_RUN_LITELLM_SETUP": "1", "HOME": str(tmp_path)}
    upstream = (
        PATCHER.EXPECTED_DEF
        + "\n    try:\n        return get_model_info(model)\n    except Exception:\n        return None\n"
    )
    patched = PATCHER.patched_source(upstream)
    utils.write_text(patched)
    status = VERIFY_CONFIG.litellm_venv_patch_status(environ=env)[0]
    assert "applied" in status
    assert patched.index(PATCHER.EXPECTED_DEF) < patched.index(PATCHER.BEGIN)
    assert patched.index(PATCHER.BEGIN) < patched.index(PATCHER.GUARD)
    assert patched.index(PATCHER.GUARD) < patched.index(PATCHER.END)
    for invalid in (
        PATCHER.EXPECTED_DEF + "\n    " + PATCHER.BEGIN + "\n    " + PATCHER.END + "\n",
        PATCHER.EXPECTED_DEF
        + "\n"
        + PATCHER.GUARD
        + "\n    "
        + PATCHER.BEGIN
        + "\n    "
        + PATCHER.END
        + "\n",
        PATCHER.EXPECTED_DEF
        + "\n    "
        + PATCHER.END
        + "\n    "
        + PATCHER.GUARD
        + "\n    "
        + PATCHER.BEGIN
        + "\n",
    ):
        utils.write_text(invalid)
        assert (
            "run make deploy" in VERIFY_CONFIG.litellm_venv_patch_status(environ=env)[0]
        )
        with pytest.raises(ValueError, match="incomplete patch"):
            PATCHER.patched_source(invalid)
    utils.write_text("# dotfiles listing-enrichment bypass: begin HF fast path\n")
    assert "run make deploy" in VERIFY_CONFIG.litellm_venv_patch_status(environ=env)[0]
    utils.write_text("plain upstream source\n")
    assert "run make deploy" in VERIFY_CONFIG.litellm_venv_patch_status(environ=env)[0]
    assert not VERIFY_CONFIG.validate_litellm_routing_text(
        'model_list:\n  - litellm_params:\n      gateway: "localhost:4000"\n'
    )
    assert VERIFY_CONFIG.validate_litellm_routing_text(
        'model_list:\n  - litellm_params:\n      api_base: "http://127.0.0.1:40000/v1"\n'
    )
    assert not VERIFY_CONFIG.validate_litellm_routing_text(
        'model_list:\n  - litellm_params:\n      api_base: "http://[::1]:4100/v1"\n',
        port=4100,
    )


def test_caddyfile_validation_runs_when_binary_is_available(tmp_path, monkeypatch):
    caddyfile = tmp_path / "Caddyfile"
    caddyfile.write_text("example.com {\n  respond ok\n}\n")
    calls = []

    def fake_run(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(
            returncode=0, stdout="adapted config to JSON\n", stderr=""
        )

    monkeypatch.setattr(VERIFY_CONFIG.shutil, "which", lambda name: "/usr/bin/caddy")
    monkeypatch.setattr(VERIFY_CONFIG.subprocess, "run", fake_run)

    valid, output = VERIFY_CONFIG.validate_caddyfile(caddyfile)

    assert valid
    assert "adapted config to JSON" in output
    assert calls == [
        ["/usr/bin/caddy", "adapt", "--config", str(caddyfile), "--pretty"]
    ]


def test_caddyfile_validation_skips_without_binary(tmp_path, monkeypatch):
    caddyfile = tmp_path / "Caddyfile"
    caddyfile.write_text("invalid")
    monkeypatch.setattr(VERIFY_CONFIG.shutil, "which", lambda name: None)

    assert VERIFY_CONFIG.validate_caddyfile(caddyfile) == (None, "")


def test_litellm_client_gate_enforces_gateway_only_prerequisites(tmp_path, monkeypatch):
    # Direct mode reads deployed configs under the given home; isolate from
    # the real machine so the assert is a contract check, not a state check.
    assert not VERIFY_CONFIG.litellm_client_gate_errors(
        {"DOTFILES_USE_LITELLM_PROXY": "0"}, home=tmp_path
    )
    errors = VERIFY_CONFIG.litellm_client_gate_errors(
        {"DOTFILES_USE_LITELLM_PROXY": "1", "DOTFILES_RUN_LITELLM_SETUP": "0"},
        home=tmp_path,
    )
    assert errors == [
        "DOTFILES_USE_LITELLM_PROXY=1 requires DOTFILES_RUN_LITELLM_SETUP=1"
    ]

    key_dir = tmp_path / ".local/share/litellm/clients"
    key_dir.mkdir(parents=True)
    for client in VERIFY_CONFIG.APP_KEYS:
        (key_dir / f"{client}.key").write_text("key")
    config_path = tmp_path / ".local/share/litellm/config.yaml"
    config_path.write_text('  - model_name: "openai/gpt-x"\n')
    monkeypatch.setattr(
        VERIFY_CONFIG.litellm_config, "_registry_model_refs", lambda: {"openai/gpt-x"}
    )
    monkeypatch.setattr(VERIFY_CONFIG.shutil, "which", lambda _: "/fake/paseo")
    assert (
        VERIFY_CONFIG.litellm_client_gate_errors(
            {
                "DOTFILES_USE_LITELLM_PROXY": "1",
                "DOTFILES_RUN_LITELLM_SETUP": "1",
                "OPENAI_API_KEY": "direct-key",
            },
            home=tmp_path,
        )
        == []
    )
    config_path.write_text('  - model_name: "openrouter/missing"\n')
    assert any(
        "cannot resolve canonical alias" in error
        for error in VERIFY_CONFIG.litellm_client_gate_errors(
            {"DOTFILES_USE_LITELLM_PROXY": "1", "DOTFILES_RUN_LITELLM_SETUP": "1"},
            home=tmp_path,
        )
    )


def test_paseo_key_requirement_follows_voice_gate(tmp_path, monkeypatch):
    key_dir = tmp_path / ".local/share/litellm/clients"
    key_dir.mkdir(parents=True)
    for client in VERIFY_CONFIG.APP_KEYS:
        (key_dir / f"{client}.key").write_text("synthetic")
    (key_dir / "paseo.key").unlink()
    config = tmp_path / ".local/share/litellm/config.yaml"
    config.write_text('  - model_name: "openai/gpt-x"\n')
    monkeypatch.setattr(
        VERIFY_CONFIG.litellm_config, "_registry_model_refs", lambda: {"openai/gpt-x"}
    )
    monkeypatch.setattr(VERIFY_CONFIG.shutil, "which", lambda _: "/fake/paseo")
    base = {
        "DOTFILES_USE_LITELLM_PROXY": "1",
        "DOTFILES_RUN_LITELLM_SETUP": "1",
        "DOTFILES_RUN_PASEO_VOICE_SETUP": "1",
        "OPENAI_API_KEY": "synthetic",
    }
    assert VERIFY_CONFIG.litellm_client_gate_errors(base, home=tmp_path) == [
        f"LiteLLM proxy mode requires client key file: {key_dir / 'paseo.key'}"
    ]
    voice_off = {
        **base,
        "DOTFILES_RUN_PASEO_VOICE_SETUP": "0",
    }  # paseo gates not all on
    assert VERIFY_CONFIG.litellm_client_gate_errors(voice_off, home=tmp_path) == []
    monkeypatch.setattr(VERIFY_CONFIG.shutil, "which", lambda _: None)
    missing_cli = VERIFY_CONFIG.litellm_client_gate_errors(base, home=tmp_path)
    assert "LiteLLM proxy mode requires installed Paseo CLI: paseo" in missing_cli


def test_litellm_openai_subscription_preflight_direct_subscription_or_unavailable(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        VERIFY_CONFIG.litellm_config,
        "_registry_model_refs",
        lambda: {"openai/gpt-verified"},
    )
    clients = tmp_path / ".local/share/litellm/clients"
    clients.mkdir(parents=True)
    for client in VERIFY_CONFIG.APP_KEYS:
        (clients / f"{client}.key").write_text("virtual-key")
    config = tmp_path / ".local/share/litellm/config.yaml"
    config.write_text('  - model_name: "openai/gpt-verified"\n')

    direct_env = {
        "HOME": str(tmp_path),
        "DOTFILES_USE_LITELLM_PROXY": "1",
        "DOTFILES_RUN_LITELLM_SETUP": "1",
        "OPENAI_API_KEY": "direct-key",
    }
    assert VERIFY_CONFIG.litellm_client_gate_errors(direct_env, home=tmp_path) == []

    cache = tmp_path / ".config/litellm/chatgpt/auth.json"
    cache.parent.mkdir(parents=True)
    cache.write_text(
        json.dumps(
            {"access_token": "a", "refresh_token": "r", "expires_at": 4102444800}
        )
    )
    verified = tmp_path / ".local/share/litellm/chatgpt_verified_models.json"
    verified.write_text('["gpt-verified"]')
    verified.chmod(0o600)
    subscription_env = {
        "HOME": str(tmp_path),
        "DOTFILES_USE_LITELLM_PROXY": "1",
        "DOTFILES_RUN_LITELLM_SETUP": "1",
        "DOTFILES_LITELLM_OAUTH_PROVIDERS": "1",
    }
    assert (
        VERIFY_CONFIG.litellm_client_gate_errors(subscription_env, home=tmp_path) == []
    )
    assert any(
        row[:2] == ("openai", "SUBSCRIPTION-chatgpt")
        for row in VERIFY_CONFIG.litellm_oauth_readiness(subscription_env)
    )

    config.write_text('  - model_name: "another/alias"\n')
    errors = VERIFY_CONFIG.litellm_client_gate_errors(
        {
            "HOME": str(tmp_path),
            "DOTFILES_USE_LITELLM_PROXY": "1",
            "DOTFILES_RUN_LITELLM_SETUP": "1",
        },
        home=tmp_path,
    )
    assert errors == [
        "LiteLLM proxy mode cannot resolve canonical alias: openai/gpt-verified; set OPENAI_API_KEY or run litellm-oauth.py --provider chatgpt"
    ]


def test_litellm_direct_mode_rejects_gateway_rewrite_residue(tmp_path):
    config = tmp_path / ".config/opencode/opencode.json"
    config.parent.mkdir(parents=True)
    config.write_text('{"model":"openai/gpt-x"}')
    assert (
        VERIFY_CONFIG.litellm_client_gate_errors(
            {"DOTFILES_USE_LITELLM_PROXY": "0"}, home=tmp_path
        )
        == []
    )
    config.write_text('{"model":"litellm/openai/gpt-x"}')
    assert any(
        "LiteLLM transport references" in error
        for error in VERIFY_CONFIG.litellm_client_gate_errors(
            {"DOTFILES_USE_LITELLM_PROXY": "0"}, home=tmp_path
        )
    )


def test_direct_mode_gateway_residue_uses_configured_non_default_port(
    tmp_path, monkeypatch
):
    config = tmp_path / ".config/opencode/opencode.json"
    config.parent.mkdir(parents=True)
    config.write_text(
        '{"provider":{"openai":{"options":{"baseURL":"http://127.0.0.1:4567/v1"}}}}'
    )


@pytest.mark.parametrize(
    "url, expected",
    [
        ("http://127.0.0.1:4000", True),
        ("http://127.0.0.1:4000/v1", True),
        ("http://127.0.0.1:40001/v1", False),
        ("https://localhost:4000?x=1", True),
    ],
)
def test_direct_mode_gateway_port_requires_origin_boundary(
    tmp_path, monkeypatch, url, expected
):
    config = tmp_path / ".config/opencode/opencode.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"baseURL": url}))
    monkeypatch.setenv("LITELLM_PORT", "4000")
    errors = VERIFY_CONFIG._direct_mode_routing_errors(tmp_path)
    assert any("gateway endpoint" in error for error in errors) is expected


def test_direct_mode_residue_port_is_independent_of_litellm_run_gate(
    tmp_path, monkeypatch
):
    config = tmp_path / ".config/opencode/opencode.json"
    config.parent.mkdir(parents=True)
    config.write_text(
        '{"provider":{"openai":{"options":{"baseURL":"http://127.0.0.1:4567/v1"}}}}'
    )
    monkeypatch.setenv("DOTFILES_RUN_LITELLM_SETUP", "0")
    monkeypatch.setenv("LITELLM_PORT", "4567")
    errors = VERIFY_CONFIG.litellm_client_gate_errors(
        {"DOTFILES_USE_LITELLM_PROXY": "0", "DOTFILES_RUN_LITELLM_SETUP": "0"},
        home=tmp_path,
    )
    assert any("gateway endpoint on port 4567" in error for error in errors)
    monkeypatch.setenv("DOTFILES_RUN_LITELLM_SETUP", "1")
    monkeypatch.setenv("LITELLM_PORT", "4567")
    assert any(
        "gateway endpoint" in error
        for error in VERIFY_CONFIG.litellm_client_gate_errors(
            {"DOTFILES_USE_LITELLM_PROXY": "0", "DOTFILES_RUN_LITELLM_SETUP": "1"},
            home=tmp_path,
        )
    )


def test_litellm_ui_contradiction_requires_enabled_ui():
    # Main gate off: never an error, regardless of switches.
    assert not VERIFY_CONFIG.litellm_ui_contradiction_errors(
        {
            "DOTFILES_RUN_LITELLM_SETUP": "0",
            "DOTFILES_LITELLM_UI_EXPOSED": "1",
        }
    )
    # Gate on, UI exposed, service default disables it: contradiction.
    assert VERIFY_CONFIG.litellm_ui_contradiction_errors(
        {
            "DOTFILES_RUN_LITELLM_SETUP": "1",
            "DOTFILES_LITELLM_UI_EXPOSED": "1",
        }
    )
    # Explicit override re-enables the UI: no contradiction.
    assert not VERIFY_CONFIG.litellm_ui_contradiction_errors(
        {
            "DOTFILES_RUN_LITELLM_SETUP": "1",
            "DOTFILES_LITELLM_UI_EXPOSED": "1",
            "LITELLM_DISABLE_ADMIN_UI": "False",
        }
    )
    # Persisted False is drift: generation resets to True without an override.
    assert VERIFY_CONFIG.litellm_ui_contradiction_errors(
        {
            "DOTFILES_RUN_LITELLM_SETUP": "1",
            "DOTFILES_LITELLM_UI_EXPOSED": "1",
        }
    )
    assert not VERIFY_CONFIG.litellm_ui_contradiction_errors(
        {
            "DOTFILES_RUN_LITELLM_SETUP": "1",
            "DOTFILES_LITELLM_UI_EXPOSED": "1",
            "LITELLM_DISABLE_ADMIN_UI": "False",
        },
    )


def test_backup_timer_accepts_current_and_valid_sibling_worktrees(
    tmp_path, monkeypatch
):
    current = tmp_path / "current-worktree"
    main = tmp_path / "main-worktree"
    source = tmp_path / "deployed-checkout"
    for path in (current, main, source):
        path.mkdir()
    _mock_git_and_chezmoi(
        monkeypatch,
        current,
        f"worktree {main}\nHEAD abc123\n\nworktree {current}\nHEAD def456\n",
        source,
    )

    paths = VERIFY_CONFIG.get_backup_timer_repo_paths(current)

    assert VERIFY_CONFIG.backup_timer_repo_path_is_allowed(
        ["/usr/bin/make", "-C", str(main), "openwebui-backup"], paths
    )
    assert VERIFY_CONFIG.backup_timer_repo_path_is_allowed(
        ["/usr/bin/make", "-C", str(current), "openwebui-backup"], paths
    )
    nested_command = (
        "exec /usr/bin/env -i HOME=/tmp PATH=/usr/bin /bin/bash "
        "--noprofile --norc -c "
        f"'exec make -C \"{main}\" openwebui-backup'"
    )
    assert VERIFY_CONFIG.backup_timer_repo_path_is_allowed(
        ["/bin/bash", "-c", nested_command], paths
    )


def test_backup_timer_rejects_prunable_and_missing_worktrees(tmp_path, monkeypatch):
    current = tmp_path / "current-worktree"
    prunable = tmp_path / "prunable-worktree"
    missing = tmp_path / "missing-worktree"
    current.mkdir()
    prunable.mkdir()
    _mock_git_and_chezmoi(
        monkeypatch,
        current,
        (
            f"worktree {prunable}\nHEAD abc123\nprunable gitdir missing\n\n"
            f"worktree {missing}\nHEAD def456\n"
        ),
        current,
    )

    paths = VERIFY_CONFIG.get_backup_timer_repo_paths(current)

    assert not VERIFY_CONFIG.backup_timer_repo_path_is_allowed(
        ["/usr/bin/make", "-C", str(prunable), "openwebui-backup"], paths
    )
    assert not VERIFY_CONFIG.backup_timer_repo_path_is_allowed(
        ["/usr/bin/make", "-C", str(missing), "openwebui-backup"], paths
    )


def test_backup_timer_rejects_prefix_sharing_and_unrelated_repository_paths(
    tmp_path, monkeypatch
):
    current = tmp_path / "repo"
    prefix_sharing = tmp_path / "repo-unrelated"
    unrelated_repo = tmp_path / "other-repository"
    current.mkdir()
    prefix_sharing.mkdir()
    unrelated_repo.mkdir()
    _mock_git_and_chezmoi(
        monkeypatch,
        current,
        f"worktree {current}\nHEAD abc123\n",
        current,
    )

    paths = VERIFY_CONFIG.get_backup_timer_repo_paths(current)

    for path in (prefix_sharing, unrelated_repo):
        assert not VERIFY_CONFIG.backup_timer_repo_path_is_allowed(
            ["/usr/bin/make", "-C", str(path), "openwebui-backup"], paths
        )


def test_opencode_compaction_is_required_when_gate_runs(tmp_path, monkeypatch):
    opencode_dir = tmp_path / ".config" / "opencode"
    opencode_dir.mkdir(parents=True)
    (opencode_dir / "dcp.jsonc").write_text('{"compress": {}}', encoding="utf-8")
    monkeypatch.setattr(VERIFY_CONFIG, "HOME", tmp_path)
    monkeypatch.setenv("DOTFILES_RUN_OPENCODE_SETUP", "1")

    managed = opencode_dir / "opencode.json"
    managed.write_text('{"compaction": {"auto": false}}', encoding="utf-8")
    assert VERIFY_CONFIG.check_opencode_orphan_files() == 0

    managed.write_text('{"compaction": {"auto": "false"}}', encoding="utf-8")
    assert VERIFY_CONFIG.check_opencode_orphan_files() == 1

    managed.write_text("{}", encoding="utf-8")
    assert VERIFY_CONFIG.check_opencode_orphan_files() == 1


def test_external_directory_ask_rule_must_lead_native_permissions(
    tmp_path, monkeypatch
):
    opencode_dir = tmp_path / ".config" / "opencode"
    opencode_dir.mkdir(parents=True)
    (opencode_dir / "dcp.jsonc").write_text('{"compress": {}}', encoding="utf-8")
    monkeypatch.setattr(VERIFY_CONFIG, "HOME", tmp_path)
    monkeypatch.setenv("DOTFILES_RUN_OPENCODE_SETUP", "1")

    managed = opencode_dir / "opencode.json"
    managed.write_text(
        json.dumps(
            {
                "compaction": {"auto": False},
                "permissions": [
                    {"action": "external_directory", "resource": "*", "effect": "ask"},
                    {
                        "action": "external_directory",
                        "resource": "/tmp/**",
                        "effect": "allow",
                    },
                ],
            }
        )
    )
    assert VERIFY_CONFIG.check_opencode_orphan_files() == 0

    managed.write_text(
        json.dumps(
            {
                "compaction": {"auto": False},
                # Trailing ask rule loses the last match: blocked by doctor.
                "permissions": [
                    {
                        "action": "external_directory",
                        "resource": "/tmp/**",
                        "effect": "allow",
                    },
                    {"action": "external_directory", "resource": "*", "effect": "ask"},
                ],
            }
        )
    )
    assert VERIFY_CONFIG.check_opencode_orphan_files() == 1

    # Legacy v1 file (permission map) predates the cutover: not checked.
    managed.write_text(
        json.dumps(
            {
                "compaction": {"auto": False},
                "permission": {"bash": {"git push": "ask"}},
            }
        )
    )
    assert VERIFY_CONFIG.check_opencode_orphan_files() == 0


def test_adopted_opencode_memory_config_is_not_an_orphan(tmp_path, monkeypatch):
    opencode_dir = tmp_path / ".config" / "opencode"
    opencode_dir.mkdir(parents=True)
    (opencode_dir / "dcp.jsonc").write_text('{"compress": {}}', encoding="utf-8")
    (opencode_dir / "opencode-mem.jsonc").write_text(
        '{"webServerHost": "127.0.0.1", "embeddingModel": "local", "opencodeModel": "inherit"}',
        encoding="utf-8",
    )
    (opencode_dir / "opencode.json").write_text(
        '{"compaction": {"auto": false}}', encoding="utf-8"
    )
    monkeypatch.setattr(VERIFY_CONFIG, "HOME", tmp_path)
    monkeypatch.setenv("DOTFILES_RUN_OPENCODE_SETUP", "1")
    monkeypatch.setenv("DOTFILES_RUN_OPENCODE_MEMORY_SETUP", "1")
    assert VERIFY_CONFIG.check_opencode_orphan_files() == 0
    assert not any(
        gate == "DOTFILES_RUN_OPENCODE_MEMORY_SETUP"
        for gate, _description, _paths in VERIFY_CONFIG.CHECKS
    )


def test_mcp_checks_include_pi_adapter_path():
    assert any(
        gate == "DOTFILES_RUN_MCP_SETUP"
        and any(path.name == "mcp-adapter.json" for path in paths)
        for gate, _description, paths in VERIFY_CONFIG.CHECKS
    )


_LITELLM_POLICY_CONFIG = """
litellm_settings:
  telemetry: false
general_settings:
  master_key: os.environ/LITELLM_MASTER_KEY
  database_url: os.environ/DATABASE_URL
"""


def test_meridian_registration_present_accepts_v1_and_v2_shapes():
    plugin_path = "x/@rynfar/meridian/plugin/meridian.ts"
    assert VERIFY_CONFIG.meridian_registration_present({"plugin": [plugin_path]})
    assert VERIFY_CONFIG.meridian_registration_present(
        {"plugins": [{"package": plugin_path}]}
    )
    assert VERIFY_CONFIG.meridian_registration_present(
        {"plugins": [{"package": plugin_path, "options": {}}]}
    )
    # A non-plugin entry must never satisfy the registration check.
    assert not VERIFY_CONFIG.meridian_registration_present(
        {"plugins": ["@some/other-plugin"]}
    )
    assert not VERIFY_CONFIG.meridian_registration_present({"permission": []})
    assert not VERIFY_CONFIG.meridian_registration_present({"plugin": "not-a-list"})
    assert not VERIFY_CONFIG.meridian_registration_present(None)


def _litellm_env(**overrides):
    values = {
        "LITELLM_MASTER_KEY": "sk-" + "x" * 20,
        "LITELLM_PORT": "4000",
        "DISABLE_ADMIN_UI": "False",
        "LITELLM_LOCAL_MODEL_COST_MAP": "True",
        "DATABASE_URL": "postgresql://localhost/litellm",
    }
    values.update(overrides)
    return values


def test_litellm_service_env_accepts_pre_provisioning_state():
    """Fresh installs: per-app virtual keys may be absent before first run."""
    problems = VERIFY_CONFIG.validate_litellm_service_env(
        _litellm_env(), _LITELLM_POLICY_CONFIG
    )
    assert problems == []


def test_litellm_service_env_accepts_provisioned_per_app_keys():
    env = _litellm_env(
        **{name: "sk-" + "y" * 20 for name in VERIFY_CONFIG.APP_KEYS.values()}
    )
    problems = VERIFY_CONFIG.validate_litellm_service_env(env, _LITELLM_POLICY_CONFIG)
    assert problems == []


def test_litellm_service_env_accepts_ssl_cert_file_passthrough():
    """SSL_CERT_FILE is an optional synced passthrough, never an unexpected extra."""
    problems = VERIFY_CONFIG.validate_litellm_service_env(
        _litellm_env(SSL_CERT_FILE="/Users/randy.tarampi/bonterra-ca.pem"),
        _LITELLM_POLICY_CONFIG,
    )
    assert problems == []


def test_litellm_service_env_accepts_oauth_cache_overrides_and_defaults():
    overrides = {
        "CHATGPT_TOKEN_DIR": "/custom/chatgpt",
        "CHATGPT_AUTH_FILE": "auth.json",
        "GITHUB_COPILOT_TOKEN_DIR": "/custom/copilot",
        "GITHUB_COPILOT_ACCESS_TOKEN_FILE": "access-token.json",
        "GITHUB_COPILOT_API_KEY_FILE": "api-key.json",
    }
    assert (
        VERIFY_CONFIG.validate_litellm_service_env(
            _litellm_env(**overrides), _LITELLM_POLICY_CONFIG
        )
        == []
    )
    assert (
        VERIFY_CONFIG.validate_litellm_service_env(
            _litellm_env(), _LITELLM_POLICY_CONFIG
        )
        == []
    )
    rejected = VERIFY_CONFIG.validate_litellm_service_env(
        _litellm_env(UNKNOWN_CACHE_OVERRIDE="x"), _LITELLM_POLICY_CONFIG
    )
    assert any("UNKNOWN_CACHE_OVERRIDE" in problem for problem in rejected)


@pytest.mark.parametrize(
    "provider,key_env,model",
    [
        ("cohere_chat", "COHERE_API_KEY", "cohere_chat/command-r"),
        ("cerebras", "CEREBRAS_API_KEY", "cerebras/llama-3.3-70b"),
        ("huggingface", "HF_TOKEN", "huggingface/org/model"),
    ],
)
def test_litellm_policy_accepts_api_key_provider_references(provider, key_env, model):
    config = (
        "model_list:\n"
        f"  - model_name: {provider}/test\n    litellm_params:\n"
        f"      model: {model}\n      api_key: os.environ/{key_env}\n"
        + _LITELLM_POLICY_CONFIG
    )
    env = _litellm_env(**{key_env: "provider-key"})
    assert VERIFY_CONFIG.validate_litellm_service_env(env, config) == []


def test_litellm_policy_accepts_model_entry_without_api_key():
    config = (
        "model_list:\n  - model_name: cohere_chat/test\n    litellm_params:\n"
        "      model: cohere_chat/command-r\n" + _LITELLM_POLICY_CONFIG
    )
    assert VERIFY_CONFIG.validate_litellm_service_env(_litellm_env(), config) == []


def test_litellm_coverage_warnings_read_persisted_notes_and_skip_malformed(
    tmp_path, monkeypatch
):
    path = tmp_path / "last_generation_notes.json"
    monkeypatch.setattr(VERIFY_CONFIG, "LITELLM_NOTES_PATH", path)
    assert VERIFY_CONFIG.litellm_coverage_warnings() == []
    path.write_text('["opencode/model: UNKNOWN"]')
    assert VERIFY_CONFIG.litellm_coverage_warnings() == [
        "LiteLLM coverage: opencode/model: UNKNOWN"
    ]
    path.write_text("not json")
    assert VERIFY_CONFIG.litellm_coverage_warnings() == []


@pytest.mark.parametrize(
    "provider,filename,envkey",
    [
        ("github_copilot", "api-key.json", "GITHUB_COPILOT_TOKEN_DIR"),
        ("chatgpt", "auth.json", "CHATGPT_TOKEN_DIR"),
    ],
)
def test_litellm_oauth_readiness_candidate_and_unknown(
    tmp_path, monkeypatch, provider, filename, envkey
):
    cache = tmp_path / filename
    cache.write_text(
        json.dumps(
            {"expires_at": 4102444800, "token": "copilot"}
            if provider == "github_copilot"
            else {
                "expires_at": 4102444800,
                "access_token": "access",
                "refresh_token": "refresh",
            }
        )
    )
    rows = VERIFY_CONFIG.litellm_oauth_readiness(
        {
            envkey: str(tmp_path),
            "HOME": str(tmp_path),
            "DOTFILES_LITELLM_OAUTH_PROVIDERS": "1",
        }
    )
    candidate = next(row for row in rows if row[0] == provider)
    assert candidate[1] == "MATCH-candidate"
    assert "expires" in candidate[2]
    unknown = next(
        row
        for row in VERIFY_CONFIG.litellm_oauth_readiness(
            {"HOME": str(tmp_path / "missing"), "DOTFILES_LITELLM_OAUTH_PROVIDERS": "1"}
        )
        if row[0] == provider
    )
    assert unknown[1] == "UNKNOWN"
    assert "litellm-oauth.py" in unknown[2]


def test_litellm_oauth_readiness_reports_gate_withheld():
    rows = VERIFY_CONFIG.litellm_oauth_readiness(
        {"DOTFILES_LITELLM_OAUTH_PROVIDERS": "0"}
    )
    assert len(rows) == 3
    assert all(row[1] == "WITHHELD" for row in rows)
    assert all("DOTFILES_LITELLM_OAUTH_PROVIDERS=0" in row[2] for row in rows)


def test_litellm_service_env_validation_stays_on_service_database_name():
    env = _litellm_env(LITELLM_DATABASE_URL="postgresql://localhost/litellm")
    env.pop("DATABASE_URL")
    problems = VERIFY_CONFIG.validate_litellm_service_env(env, _LITELLM_POLICY_CONFIG)
    assert any("DATABASE_URL" in problem for problem in problems)
    assert any("unexpected entries" in problem for problem in problems)


def test_litellm_service_env_rejects_unexpected_extras():
    problems = VERIFY_CONFIG.validate_litellm_service_env(
        _litellm_env(UNRELATED_VAR="x"), _LITELLM_POLICY_CONFIG
    )
    assert any("UNRELATED_VAR" in problem for problem in problems)


def test_litellm_service_env_accepts_default_lru_size():
    env = _litellm_env(DEFAULT_MAX_LRU_CACHE_SIZE="4096")
    assert VERIFY_CONFIG.validate_litellm_service_env(env, _LITELLM_POLICY_CONFIG) == []


def test_litellm_service_env_requires_core_and_config_refs():
    config = _LITELLM_POLICY_CONFIG + "\n  api_key: os.environ/OPENROUTER_API_KEY\n"
    problems = VERIFY_CONFIG.validate_litellm_service_env(
        {key: value for key, value in _litellm_env().items() if key != "DATABASE_URL"},
        config,
    )
    assert any("DATABASE_URL" in problem for problem in problems)
    assert any("OPENROUTER_API_KEY" in problem for problem in problems)


def test_litellm_service_env_detects_master_key_port_drift():
    problems = VERIFY_CONFIG.validate_litellm_service_env(
        _litellm_env(LITELLM_MASTER_KEY="short"), _LITELLM_POLICY_CONFIG, "4100"
    )
    assert any("master-key shape" in problem for problem in problems)
    problems = VERIFY_CONFIG.validate_litellm_service_env(
        _litellm_env(), _LITELLM_POLICY_CONFIG, "4100"
    )
    assert any("LITELLM_PORT drift" in problem for problem in problems)


def test_litellm_service_env_rejects_inline_api_keys_and_missing_policy():
    problems = VERIFY_CONFIG.validate_litellm_service_env(
        _litellm_env(), _LITELLM_POLICY_CONFIG + "  api_key: sk-inline-secret\n"
    )
    assert any("inline api_key" in problem for problem in problems)
    problems = VERIFY_CONFIG.validate_litellm_service_env({}, "")
    assert any("telemetry/master-key policy" in problem for problem in problems)


def test_litellm_cost_rates_status_reports_drift_and_current(tmp_path):
    root = (
        tmp_path / "home/.local/share/litellm/venv/lib/python3.11/site-packages/litellm"
    )
    root.mkdir(parents=True)
    cost_map = root / "model_prices_and_context_window_backup.json"
    cost_map.write_text('{"gpt-5.5": {"input_cost_per_token": 0.0000015}}\n')
    env = {"DOTFILES_RUN_LITELLM_SETUP": "1", "HOME": str(tmp_path / "home")}
    rates = {
        "models": {"claude-sonnet-5-5": {"input_cost_per_token": 2e-06, "mode": "chat"}}
    }
    snapshot = tmp_path / "model-rates.json"
    snapshot.write_text(json.dumps(rates))
    drifted = VERIFY_CONFIG.litellm_cost_rates_status(
        environ=env, snapshot_path=snapshot
    )
    assert any(
        "priced differently" in line and "make deploy" in line for line in drifted
    )
    cost_map.write_text(
        json.dumps({**json.loads(cost_map.read_text()), **rates["models"]}) + "\n"
    )
    current = VERIFY_CONFIG.litellm_cost_rates_status(
        environ=env, snapshot_path=snapshot
    )
    assert any("installed map matches model-rates.json" in line for line in current)
    assert (
        VERIFY_CONFIG.litellm_cost_rates_status(
            environ={"DOTFILES_RUN_LITELLM_SETUP": "0"},
            snapshot_path=snapshot,
        )
        == []
    )


def _pricing_probe_fixture(
    tmp_path,
    monkeypatch,
    *,
    runtime_rate=1e-7,
    input_rate=1e-7,
    output_rate=5e-7,
    mode="responses",
    provider="chatgpt",
):
    home = tmp_path / "home"
    root = home / ".local/share/litellm"
    package = root / "venv/lib/python3.11/site-packages/litellm"
    package.mkdir(parents=True)
    (root / "venv/bin").mkdir(parents=True)
    (root / "venv/bin/python").write_text("stub interpreter")
    wire = "chatgpt/gpt-6-luna"
    (root / "config.yaml").write_text(
        f'  - model_name: "{wire}"\n      model: "{wire}"\n'
    )
    (package / "model_prices_and_context_window_backup.json").write_text(
        json.dumps(
            {
                wire: {
                    "input_cost_per_token": runtime_rate,
                    "output_cost_per_token": output_rate,
                    "mode": mode,
                    "litellm_provider": provider,
                }
            }
        )
    )
    snapshot = tmp_path / "snapshot.json"
    snapshot.write_text(
        json.dumps(
            {
                "models": {
                    wire: {
                        "input_cost_per_token": input_rate,
                        "output_cost_per_token": output_rate,
                        "mode": "responses",
                        "litellm_provider": "chatgpt",
                    }
                }
            }
        )
    )
    env = {"HOME": str(home), "DOTFILES_RUN_LITELLM_SETUP": "1"}
    calls = []

    def run(args, **kwargs):
        calls.append((args, kwargs))
        assert kwargs["timeout"] == 15
        assert kwargs["env"] == {
            "HOME": str(home),
            "PATH": "/usr/bin:/bin",
            "LITELLM_LOCAL_MODEL_COST_MAP": "True",
        }
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps(
                [
                    {
                        "wire": wire,
                        "prompt": input_rate,
                        "completion": output_rate,
                        "mode": mode,
                        "provider": provider,
                        "bridge_mode": mode,
                    }
                ]
            ),
            stderr="",
        )

    monkeypatch.setattr(VERIFY_CONFIG.subprocess, "run", run)
    return home, env, snapshot, calls


def test_litellm_cost_rates_runtime_probe_matches_exact_chatgpt_wire(
    tmp_path, monkeypatch
):
    home, env, snapshot, calls = _pricing_probe_fixture(tmp_path, monkeypatch)
    status = VERIFY_CONFIG.litellm_cost_rates_status(
        home=home, environ=env, snapshot_path=snapshot
    )
    assert any("1 exact chatgpt wire model(s) verified" in line for line in status)
    assert len(calls) == 1
    args, _ = calls[0]
    assert args[0] == str(home / ".local/share/litellm/venv/bin/python")
    assert "chatgpt/gpt-6-luna" in args[-1]
    assert "cost_per_token" in args[2]


def test_litellm_cost_rates_runtime_probe_missing_rate_is_unknown(
    tmp_path, monkeypatch
):
    home, env, snapshot, _ = _pricing_probe_fixture(tmp_path, monkeypatch)
    snapshot.write_text(
        json.dumps(
            {
                "models": {
                    "chatgpt/gpt-6-luna": {
                        "input_cost_per_token": 1e-7,
                        "output_cost_per_token": None,
                        "mode": "responses",
                        "litellm_provider": "chatgpt",
                    }
                }
            }
        )
    )
    status = VERIFY_CONFIG.litellm_cost_rates_status(
        home=home, environ=env, snapshot_path=snapshot
    )
    assert any("UNKNOWN" in line for line in status)


def test_litellm_cost_rates_runtime_probe_accepts_legitimate_zero_rate(
    tmp_path, monkeypatch
):
    home, env, snapshot, _ = _pricing_probe_fixture(
        tmp_path, monkeypatch, runtime_rate=0.0, input_rate=0.0, output_rate=0.0
    )
    (
        home
        / ".local/share/litellm/venv/lib/python3.11/site-packages/litellm/model_prices_and_context_window_backup.json"
    ).write_text(
        json.dumps(
            {
                "chatgpt/gpt-6-luna": {
                    "input_cost_per_token": 0.0,
                    "output_cost_per_token": 0.0,
                    "mode": "responses",
                    "litellm_provider": "chatgpt",
                }
            }
        )
    )
    snapshot.write_text(
        json.dumps(
            {
                "models": {
                    "chatgpt/gpt-6-luna": {
                        "input_cost_per_token": 0.0,
                        "output_cost_per_token": 0.0,
                        "mode": "responses",
                        "litellm_provider": "chatgpt",
                    }
                }
            }
        )
    )
    monkeypatch.setattr(
        VERIFY_CONFIG.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0,
            stdout=json.dumps(
                [
                    {
                        "wire": "chatgpt/gpt-6-luna",
                        "prompt": 0.0,
                        "completion": 0.0,
                        "mode": "responses",
                        "provider": "chatgpt",
                        "bridge_mode": "responses",
                    }
                ]
            ),
            stderr="",
        ),
    )
    status = VERIFY_CONFIG.litellm_cost_rates_status(
        home=home, environ=env, snapshot_path=snapshot
    )
    assert any("verified" in line for line in status)


def test_litellm_cost_rates_runtime_probe_rejects_chatgpt_mode_drift(
    tmp_path, monkeypatch
):
    home, env, snapshot, _ = _pricing_probe_fixture(tmp_path, monkeypatch, mode="chat")
    status = VERIFY_CONFIG.litellm_cost_rates_status(
        home=home, environ=env, snapshot_path=snapshot
    )
    assert any("mismatch" in line and "chatgpt/gpt-6-luna" in line for line in status)


@pytest.mark.parametrize("failure", ["timeout", "nonzero", "malformed"])
def test_litellm_cost_rates_runtime_probe_failure_is_unknown(
    tmp_path, monkeypatch, failure
):
    home, env, snapshot, _ = _pricing_probe_fixture(tmp_path, monkeypatch)

    def fail(*_args, **_kwargs):
        if failure == "timeout":
            raise VERIFY_CONFIG.subprocess.TimeoutExpired("managed-python", 15)
        return SimpleNamespace(
            returncode=1 if failure == "nonzero" else 0,
            stdout="not json" if failure == "malformed" else "",
            stderr="secret or traceback must not be surfaced",
        )

    monkeypatch.setattr(VERIFY_CONFIG.subprocess, "run", fail)
    status = VERIFY_CONFIG.litellm_cost_rates_status(
        home=home, environ=env, snapshot_path=snapshot
    )
    assert any(
        "UNKNOWN" in line and "probe failed or timed out" in line for line in status
    )
    assert "secret" not in " ".join(status)


@pytest.mark.parametrize(
    "rows",
    [
        [None],
        ["not an object"],
        [{"wire": "chatgpt/gpt-6-luna", "prompt": True, "completion": 5e-7}],
        [{"wire": "chatgpt/gpt-6-luna", "prompt": float("nan"), "completion": 5e-7}],
        [{"wire": "chatgpt/gpt-6-luna", "prompt": -1.0, "completion": 5e-7}],
        [
            {"wire": "chatgpt/gpt-6-luna", "prompt": 1e-7, "completion": 5e-7},
            {"wire": "chatgpt/gpt-6-luna", "prompt": 1e-7, "completion": 5e-7},
        ],
        [{"wire": "chatgpt/wrong", "prompt": 1e-7, "completion": 5e-7}],
        [],
    ],
)
def test_litellm_cost_rates_runtime_probe_rejects_malformed_rows_as_unknown(
    tmp_path, monkeypatch, rows
):
    home, env, snapshot, _ = _pricing_probe_fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(
        VERIFY_CONFIG.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0, stdout=json.dumps(rows, allow_nan=True), stderr=""
        ),
    )
    status = VERIFY_CONFIG.litellm_cost_rates_status(
        home=home, environ=env, snapshot_path=snapshot
    )
    assert any("UNKNOWN" in line for line in status)


@pytest.mark.parametrize("invalid", [True, "not-a-number", float("inf"), -1.0])
def test_litellm_cost_rates_runtime_probe_invalid_expected_rates_are_unknown(
    tmp_path, monkeypatch, invalid
):
    home, env, snapshot, _ = _pricing_probe_fixture(tmp_path, monkeypatch)
    snapshot.write_text(
        json.dumps(
            {
                "models": {
                    "chatgpt/gpt-6-luna": {
                        "input_cost_per_token": invalid,
                        "output_cost_per_token": 5e-7,
                        "mode": "responses",
                        "litellm_provider": "chatgpt",
                    }
                }
            },
            allow_nan=True,
        )
    )
    status = VERIFY_CONFIG.litellm_cost_rates_status(
        home=home, environ=env, snapshot_path=snapshot
    )
    assert any("UNKNOWN" in line for line in status)


def test_litellm_cost_rates_missing_rate_guard_is_decisive(tmp_path, monkeypatch):
    home, env, snapshot, _ = _pricing_probe_fixture(tmp_path, monkeypatch)
    wire = "chatgpt/gpt-6-luna"
    installed_path = (
        home
        / ".local/share/litellm/venv/lib/python3.11/site-packages/litellm/model_prices_and_context_window_backup.json"
    )
    installed_path.write_text(
        json.dumps({wire: {"mode": "responses", "litellm_provider": "chatgpt"}})
    )
    snapshot.write_text(
        json.dumps(
            {
                "models": {
                    wire: {
                        "input_cost_per_token": 1e-7,
                        "output_cost_per_token": 5e-7,
                        "mode": "responses",
                        "litellm_provider": "chatgpt",
                    }
                }
            }
        )
    )
    status = VERIFY_CONFIG.litellm_cost_rates_status(
        home=home, environ=env, snapshot_path=snapshot
    )

    def assertion(result):
        return any(
            "UNKNOWN" in line and "missing or unpriced" in line for line in result
        )

    assert assertion(status)
    # Mutation proof: the pre-fix implementation skipped the pricing probe and
    # returned only ordinary drift status, which fails this exact assertion.
    pre_fix_status = [line for line in status if "pricing probe:" not in line]
    assert not assertion(pre_fix_status)


def test_litellm_cost_rates_runtime_probe_skips_gate_and_reports_missing_venv(
    tmp_path, monkeypatch
):
    home, env, snapshot, calls = _pricing_probe_fixture(tmp_path, monkeypatch)
    assert (
        VERIFY_CONFIG.litellm_cost_rates_status(
            home=home,
            environ={"DOTFILES_RUN_LITELLM_SETUP": "0"},
            snapshot_path=snapshot,
        )
        == []
    )
    (home / ".local/share/litellm/venv/bin/python").unlink()
    status = VERIFY_CONFIG.litellm_cost_rates_status(
        home=home, environ=env, snapshot_path=snapshot
    )
    assert any(
        "UNKNOWN" in line and "interpreter is unavailable" in line for line in status
    )
    assert calls == []


@pytest.mark.parametrize(
    "status",
    [
        "⚠ LiteLLM cost rates: no readable rates snapshot",
        "⚠ LiteLLM cost rates: installed cost map is unreadable",
        "⚠ LiteLLM cost rates: installed cost map has unexpected shape",
        "⚠ LiteLLM pricing probe: UNKNOWN (managed venv interpreter is unavailable)",
        "⚠ LiteLLM pricing probe: UNKNOWN (managed runtime probe failed or timed out)",
        "⚠ LiteLLM pricing probe: UNKNOWN for chatgpt/gpt-x (invalid rate)",
        "⚠ LiteLLM pricing probe: mismatch for chatgpt/gpt-x",
    ],
)
def test_litellm_pricing_exit_decision_blocks_unverified_configured_chatgpt(
    tmp_path, status
):
    home = tmp_path / "home"
    config = home / ".local/share/litellm/config.yaml"
    config.parent.mkdir(parents=True)
    config.write_text('  model: "chatgpt/gpt-x"\n')

    assert (
        VERIFY_CONFIG.litellm_pricing_status_blocks(
            [status], home=home, environ={"DOTFILES_RUN_LITELLM_SETUP": "1"}
        )
        is True
    )


def test_litellm_pricing_exit_decision_allows_unavailable_when_no_chatgpt_is_configured(
    tmp_path,
):
    home = tmp_path / "home"
    config = home / ".local/share/litellm/config.yaml"
    config.parent.mkdir(parents=True)
    config.write_text('  model: "openai/gpt-x"\n')

    assert (
        VERIFY_CONFIG.litellm_pricing_status_blocks(
            ["⚠ LiteLLM cost rates: installed cost map is unreadable"],
            home=home,
            environ={"DOTFILES_RUN_LITELLM_SETUP": "1"},
        )
        is False
    )
    for status in (
        "⚠ LiteLLM pricing probe: UNKNOWN (managed cost map is unavailable)",
        "⚠ LiteLLM pricing probe: UNKNOWN (managed venv interpreter is unavailable)",
        "⚠ LiteLLM pricing probe: UNKNOWN (managed runtime probe failed or timed out)",
    ):
        assert (
            VERIFY_CONFIG.litellm_pricing_status_blocks(
                [status], home=home, environ={"DOTFILES_RUN_LITELLM_SETUP": "1"}
            )
            is False
        )
    assert (
        VERIFY_CONFIG.litellm_pricing_status_blocks(
            [
                "⚠ LiteLLM pricing probe: UNKNOWN (no exact priced chatgpt wire IDs to sample)"
            ],
            home=home,
            environ={"DOTFILES_RUN_LITELLM_SETUP": "1"},
        )
        is False
    )


def test_litellm_pricing_exit_decision_is_nonblocking_when_gate_is_off(tmp_path):
    home = tmp_path / "home"
    config = home / ".local/share/litellm/config.yaml"
    config.parent.mkdir(parents=True)
    config.write_text('  model: "chatgpt/gpt-x"\n')

    assert (
        VERIFY_CONFIG.litellm_pricing_status_blocks(
            ["⚠ LiteLLM cost rates: installed cost map is unreadable"],
            home=home,
            environ={"DOTFILES_RUN_LITELLM_SETUP": "0"},
        )
        is False
    )


def test_tier_coverage_preserves_empty_environment(monkeypatch):
    """An explicit empty environment must not inherit process proxy settings."""
    monkeypatch.setenv("DOTFILES_USE_LITELLM_PROXY", "invalid")
    assert VERIFY_CONFIG.litellm_tier_coverage_errors({}) == ([], [])
    errors, notices = VERIFY_CONFIG.litellm_tier_coverage_errors()
    assert len(errors) == 1
    assert "DOTFILES_USE_LITELLM_PROXY" in errors[0]
    assert notices == []


def test_tier_coverage_uses_supplied_home(tmp_path, monkeypatch):
    """Inventory lookup follows the supplied HOME, independently of the process."""
    monkeypatch.setenv("HOME", str(tmp_path / "process-home"))
    home = tmp_path / "supplied-home"
    config = home / ".config/opencode/opencode.json"
    config.parent.mkdir(parents=True)
    config.write_text(
        json.dumps(
            {
                "provider": {
                    "litellm": {
                        "models": {"opencode/big-pickle": {"id": "opencode/big-pickle"}}
                    }
                }
            }
        )
    )
    source = json.loads(
        (
            Path(__file__).resolve().parents[3]
            / "configs/opencode/oh-my-opencode-slim.json"
        ).read_text()
    )
    (home / ".config/opencode/oh-my-opencode-slim.json").write_text(json.dumps(source))
    env = {
        "HOME": str(home),
        "DOTFILES_USE_LITELLM_PROXY": "1",
        "DOTFILES_RUN_LITELLM_SETUP": "1",
    }
    errors, notices = VERIFY_CONFIG.litellm_tier_coverage_errors(env)
    assert len(errors) == 1
    assert "have no gateway alias:" in errors[0]
    assert notices == []


def test_tier_coverage_checks_entire_installed_projection(tmp_path, monkeypatch):
    home = tmp_path / "home"
    config_dir = home / ".config/opencode"
    config_dir.mkdir(parents=True)
    source_root = tmp_path / "source"
    script_dir = source_root / "scripts"
    slim_dir = source_root / "configs/opencode"
    script_dir.mkdir(parents=True)
    slim_dir.mkdir(parents=True)
    monkeypatch.setattr(VERIFY_CONFIG, "__file__", str(script_dir / "verify-config.py"))
    source_path = slim_dir / "oh-my-opencode-slim.json"
    source = {
        "preset": "active",
        "presets": {
            "active": {
                "agent": {"model": "served/model"},
                "council": {
                    "default_preset": "active-council",
                    "presets": {
                        "active-council": {"council": {"model": "served/council"}}
                    },
                },
                "fallback": {"agent": ["served/fallback"]},
            },
            "inactive": {"agent": {"model": "missing/inactive"}},
        },
    }
    source["presets"]["archived-test"] = {"agent": {"model": "missing/archived-model"}}
    source_path.write_text(json.dumps(source))
    selected = source["presets"][source["preset"]]
    (config_dir / "oh-my-opencode-slim.json").write_text(
        json.dumps(
            {
                "preset": "active",
                "presets": {"active": selected},
                "council": selected["council"],
            }
        )
    )
    (config_dir / "opencode.json").write_text(
        json.dumps(
            {
                "provider": {
                    "litellm": {
                        "models": {
                            "m1": {"id": "served/model"},
                            "m2": {"id": "served/council"},
                            "m3": {"id": "served/fallback"},
                        }
                    }
                }
            }
        )
    )
    env = {
        "HOME": str(home),
        "DOTFILES_USE_LITELLM_PROXY": "1",
        "DOTFILES_RUN_LITELLM_SETUP": "1",
    }
    errors, _ = VERIFY_CONFIG.litellm_tier_coverage_errors(env)
    assert errors == []

    installed = json.loads((config_dir / "oh-my-opencode-slim.json").read_text())
    installed["presets"]["active"]["fallback"]["agent"] = ["missing/fallback"]
    (config_dir / "oh-my-opencode-slim.json").write_text(json.dumps(installed))
    errors, _ = VERIFY_CONFIG.litellm_tier_coverage_errors(env)
    assert len(errors) == 1 and "missing/fallback" in errors[0]
    installed["presets"]["active"]["fallback"]["agent"] = ["served/fallback"]
    installed["presets"]["inactive"] = source["presets"]["inactive"]
    (config_dir / "oh-my-opencode-slim.json").write_text(json.dumps(installed))
    errors, _ = VERIFY_CONFIG.litellm_tier_coverage_errors(env)
    assert len(errors) == 1 and "missing/inactive" in errors[0]

    installed["council"]["default_preset"] = "missing-council"
    (config_dir / "oh-my-opencode-slim.json").write_text(json.dumps(installed))
    errors, _ = VERIFY_CONFIG.litellm_tier_coverage_errors(env)
    assert len(errors) == 1 and "council" in errors[0]

    (config_dir / "oh-my-opencode-slim.json").write_text(
        json.dumps({"preset": "active", "presets": {}})
    )
    errors, _ = VERIFY_CONFIG.litellm_tier_coverage_errors(env)
    assert len(errors) == 1
    assert "omits selected preset 'active'" in errors[0]


@pytest.mark.parametrize(
    "setup_gate,proxy_gate,client_gate,installed,required",
    [
        ("1", "1", "1", True, True),
        ("0", "1", "1", True, False),
        ("1", "0", "1", True, False),
        ("1", "1", "0", True, False),
        ("1", "1", "1", False, False),
    ],
)
def test_optional_ide_credentials_match_provisioning_eligibility(
    tmp_path, monkeypatch, setup_gate, proxy_gate, client_gate, installed, required
):
    import plistlib

    real_app_installed = VERIFY_CONFIG.litellm_config.ide_app_installed
    monkeypatch.setattr(
        VERIFY_CONFIG.litellm_config,
        "ide_app_installed",
        lambda client, roots=None: real_app_installed(
            client, (tmp_path / "Applications",)
        ),
    )
    root = tmp_path / ".local/share/litellm"
    root.mkdir(parents=True)
    (root / "config.yaml").write_text("model_list: []\n")
    for client, app, identifier, gate in (
        (
            "jetbrains",
            "JetBrains Toolbox.app",
            "com.jetbrains.toolbox",
            "DOTFILES_RUN_JETBRAINS_SETUP",
        ),
        (
            "vscode",
            "Visual Studio Code.app",
            "com.microsoft.VSCode",
            "DOTFILES_RUN_VSCODE_SETUP",
        ),
        (
            "cursor",
            "Cursor.app",
            "com.todesktop.230313mzl4w4u92",
            "DOTFILES_RUN_CURSOR_SETUP",
        ),
        (
            "cursor",
            "Grok Build.app",
            "com.todesktop.230313mzl4w4u92",
            "DOTFILES_RUN_CURSOR_SETUP",
        ),
        ("xcode", "Xcode.app", "com.apple.dt.Xcode", "DOTFILES_RUN_XCODE_SETUP"),
    ):
        settings = {
            "DOTFILES_USE_LITELLM_PROXY": proxy_gate,
            "DOTFILES_RUN_LITELLM_SETUP": setup_gate,
            "HOME": str(tmp_path),
            gate: client_gate,
        }
        if installed:
            bundle = tmp_path / "Applications" / app / "Contents"
            bundle.mkdir(parents=True)
            (bundle / "Info.plist").write_bytes(
                plistlib.dumps({"CFBundleIdentifier": identifier})
            )
        errors = VERIFY_CONFIG.litellm_client_gate_errors(
            settings, home=tmp_path, slim_registry={"presets": {}}
        )
        credential_error = any(f"{client}.key" in error for error in errors)
        assert credential_error is required
        if installed:
            (bundle / "Info.plist").write_bytes(
                plistlib.dumps({"CFBundleIdentifier": "wrong.bundle"})
            )
            wrong_identity = VERIFY_CONFIG.litellm_client_gate_errors(
                settings, home=tmp_path, slim_registry={"presets": {}}
            )
            assert not any(f"{client}.key" in error for error in wrong_identity)
        if not installed:
            assert not VERIFY_CONFIG.litellm_config.ide_app_installed(
                client, (tmp_path / "Applications",)
            )


def test_opencode_doctor_retains_identical_backup(tmp_path, monkeypatch, capsys):
    opencode_dir = tmp_path / ".config/opencode"
    opencode_dir.mkdir(parents=True)
    (opencode_dir / "opencode.json").write_text(
        '{"compaction": {"auto": false}}', encoding="utf-8"
    )
    (opencode_dir / "dcp.jsonc").write_text('{"compress":{}}', encoding="utf-8")
    backup = opencode_dir / "opencode.json.bak"
    backup.write_bytes((opencode_dir / "opencode.json").read_bytes())
    before = backup.stat()
    monkeypatch.setattr(VERIFY_CONFIG, "HOME", tmp_path)
    monkeypatch.setenv("DOTFILES_RUN_OPENCODE_SETUP", "1")
    assert VERIFY_CONFIG.check_opencode_orphan_files() == 0
    assert backup.read_bytes() == (opencode_dir / "opencode.json").read_bytes()
    assert backup.stat().st_mtime_ns == before.st_mtime_ns
    assert "Redundant backup" in capsys.readouterr().out


@pytest.mark.parametrize(
    "agents",
    [
        [],
        {"broken": None},
        {"broken": {"command": []}},
        {"broken": {"command": {"nested": "not-a-command"}}},
    ],
)
def test_acp_doctor_reports_malformed_entries_without_crashing(agents, capsys):
    assert VERIFY_CONFIG.check_acp_agents({"acpAgents": agents}) == 1
    assert "ACP agent" in capsys.readouterr().out


def test_acp_doctor_allows_valid_registrations_without_crashing(monkeypatch):
    monkeypatch.setattr(VERIFY_CONFIG.shutil, "which", lambda _: "/bin/tool")
    assert (
        VERIFY_CONFIG.check_acp_agents(
            {"acpAgents": {"hermes": {"command": ["/bin/hermes", "acp"]}}}
        )
        == 0
    )


@pytest.mark.parametrize("raw", ["[]", "null", "true", '"string"'])
def test_direct_mode_rejects_non_object_config_without_crashing(tmp_path, raw):
    opencode_dir = tmp_path / ".config/opencode"
    opencode_dir.mkdir(parents=True)
    (opencode_dir / "opencode.json").write_text(raw, encoding="utf-8")
    errors = VERIFY_CONFIG._direct_mode_routing_errors(tmp_path)
    assert len(errors) == 1
    assert "Direct mode config root must be an object" in errors[0]


def _doctor_run_with_isolated_home(monkeypatch, tmp_path, capsys, gates=None):
    monkeypatch.setattr(VERIFY_CONFIG, "HOME", tmp_path)
    monkeypatch.setattr(VERIFY_CONFIG, "CHECKS", [])
    monkeypatch.setenv("DOTFILES_USE_LITELLM_PROXY", "0")
    for key in list(__import__("os").environ):
        if key.startswith("DOTFILES_RUN_"):
            monkeypatch.setenv(key, (gates or {}).get(key, "0"))
    with pytest.raises(SystemExit) as caught:
        VERIFY_CONFIG.main()
    return caught.value.code, capsys.readouterr().out


def test_openwebui_caddy_doctor_uses_caddy_access_without_retired_public_flag(
    tmp_path, monkeypatch, capsys
):
    zones = tmp_path / ".config/caddy"
    zones.mkdir(parents=True)
    caddyfile = zones / "Caddyfile"
    caddyfile.write_text(
        "chat.example.com {\n"
        "  reverse_proxy 127.0.0.1:8080 {\n"
        "    flush_interval -1\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(VERIFY_CONFIG, "HOME", tmp_path)
    monkeypatch.setattr(VERIFY_CONFIG, "CADDY_CHECK_PATHS", [caddyfile])
    monkeypatch.setenv("CADDY_ACCESS", "public")
    monkeypatch.setenv("DOTFILES_OPENWEBUI_PUBLIC", "0")
    monkeypatch.setenv("DOTFILES_RUN_OPENWEBUI_SETUP", "1")
    monkeypatch.setenv("DOTFILES_RUN_CADDY_SETUP", "1")
    for key in list(__import__("os").environ):
        if key.startswith("DOTFILES_RUN_") and key not in {
            "DOTFILES_RUN_OPENWEBUI_SETUP",
            "DOTFILES_RUN_CADDY_SETUP",
        }:
            monkeypatch.setenv(key, "0")
    with pytest.raises(SystemExit):
        VERIFY_CONFIG.main()
    output = capsys.readouterr().out
    assert "Open WebUI Caddy site:" in output
    assert "Open WebUI Caddy site: Caddyfile missing" not in output


def test_main_rejects_non_object_opencode_root(tmp_path, monkeypatch, capsys):
    opencode_dir = tmp_path / ".config/opencode"
    opencode_dir.mkdir(parents=True)
    (opencode_dir / "opencode.json").write_text("[]", encoding="utf-8")
    code, output = _doctor_run_with_isolated_home(monkeypatch, tmp_path, capsys)
    assert code == 1
    assert "OpenCode config: opencode.json root must be an object" in output


def test_main_checks_installed_slim_acp_not_opencode_json(
    tmp_path, monkeypatch, capsys
):
    opencode_dir = tmp_path / ".config/opencode"
    opencode_dir.mkdir(parents=True)
    (opencode_dir / "opencode.json").write_text("{}", encoding="utf-8")
    (opencode_dir / "dcp.jsonc").write_text('{"compress":{}}', encoding="utf-8")
    (opencode_dir / "oh-my-opencode-slim.json").write_text(
        '{"acpAgents":{"hermes":{"command":[]}}}', encoding="utf-8"
    )
    # Avoid integration startup for other gated services, but enable the
    # managed OpenCode check after the shared isolation fixture is set up.
    code, output = _doctor_run_with_isolated_home(monkeypatch, tmp_path, capsys)
    # Perform a second pass with OpenCode gate explicitly enabled.
    monkeypatch.setenv("DOTFILES_RUN_OPENCODE_SETUP", "1")
    with pytest.raises(SystemExit) as caught:
        VERIFY_CONFIG.main()
    checked = capsys.readouterr().out
    assert caught.value.code == 1
    assert "ACP agent 'hermes': invalid command" in checked


def test_main_fails_when_caddy_binary_missing(tmp_path, monkeypatch, capsys):
    caddyfile = tmp_path / "Caddyfile"
    caddyfile.write_text(":80 { respond ok }", encoding="utf-8")
    _doctor_run_with_isolated_home(monkeypatch, tmp_path, capsys)
    monkeypatch.setenv("DOTFILES_RUN_CADDY_SETUP", "1")
    monkeypatch.setattr(VERIFY_CONFIG, "CADDY_CHECK_PATHS", [caddyfile])
    which = VERIFY_CONFIG.shutil.which
    monkeypatch.setattr(
        VERIFY_CONFIG.shutil,
        "which",
        lambda name: None if name == "caddy" else which(name),
    )
    with pytest.raises(SystemExit) as caught:
        VERIFY_CONFIG.main()
    assert caught.value.code == 1
    assert "Caddyfile validation unavailable: caddy executable not found" in (
        capsys.readouterr().out
    )


def _litellm_plist_arguments(root, *, legacy=False):
    """Round-trip the argv shape from the current and legacy plist emitters."""
    import plistlib

    if legacy:
        command = (
            f'exec "{root}/venv/bin/litellm" --config "{root}/config.yaml" '
            '--host 127.0.0.1 --port "4000" --num_workers 1'
        )
    else:
        command = (
            f'exec "{root}/venv/bin/python" -I "{root}/launch-generation.py" '
            f'launch "{root}" 4000'
        )
    wrapper = (
        f'exec /usr/bin/env -i HOME="{root.parents[2]}" '
        f'PATH="/usr/bin:/bin:{root}/venv/bin" '
        "/bin/bash --noprofile --norc -c '"
        f'set -a && source "{root}/service.env" && set +a && {command}'
        "'"
    )
    return plistlib.loads(
        plistlib.dumps({"ProgramArguments": ["/bin/bash", "-c", wrapper]})
    )["ProgramArguments"]


@pytest.mark.parametrize("legacy", [False, True])
def test_litellm_plist_accepts_emitted_contract(legacy):
    root = Path("/home/test user/.local/share/litellm")
    arguments = _litellm_plist_arguments(root, legacy=legacy)

    assert VERIFY_CONFIG.litellm_plist_contract_errors(arguments, root, "4000") == []


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("&& exec ", "&& : # exec "),
        ("/service.env", "/other.env"),
        ("/venv/bin/python", "/venv/bin/other"),
        (" 4000'", " 4001'"),
        (" 4000'", " 4000 --extra'"),
        (" 4000'", " 4000 4000'"),
        ('launch "/home/test user', 'launch "/home/other'),
        ('HOME="/home/test user"', 'HOME="/home/other"'),
        ("&& set +a &&", "; set +a;"),
    ],
)
def test_litellm_plist_rejects_modified_generation_command(old, new):
    root = Path("/home/test user/.local/share/litellm")
    arguments = _litellm_plist_arguments(root)
    assert old in arguments[2]
    arguments[2] = arguments[2].replace(old, new, 1)

    assert VERIFY_CONFIG.litellm_plist_contract_errors(arguments, root, "4000") == [
        "LiteLLM plist: launch contract mismatch"
    ]


def test_litellm_plist_rejects_legacy_flags_on_unrelated_executable():
    root = Path("/home/test user/.local/share/litellm")
    arguments = _litellm_plist_arguments(root, legacy=True)
    arguments[2] = arguments[2].replace(f"{root}/venv/bin/litellm", "/bin/echo")

    assert VERIFY_CONFIG.litellm_plist_contract_errors(arguments, root, "4000") == [
        "LiteLLM plist: launch contract mismatch"
    ]


@pytest.mark.parametrize(
    "arguments",
    [None, {}, "x", [], ["/bin/bash", "-c", 42], ["/bin/bash", "-c", "x", "y"]],
)
def test_litellm_plist_rejects_malformed_argument_array(arguments):
    root = Path("/home/test user/.local/share/litellm")

    assert VERIFY_CONFIG.litellm_plist_contract_errors(arguments, root, "4000") == [
        "LiteLLM plist: launch contract mismatch"
    ]
