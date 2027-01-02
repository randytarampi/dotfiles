import importlib.util
import json
from pathlib import Path
import sys
from unittest.mock import patch

from model_catalogues import load_allowlists

SCRIPT_PATH = Path(__file__).resolve().parents[2] / "check-model-drift.py"
SPEC = importlib.util.spec_from_file_location("check_model_drift", SCRIPT_PATH)
assert SPEC is not None
assert SPEC.loader is not None
DRIFT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(DRIFT)


def test_marketplace_activation_is_not_treated_as_a_model_reference():
    data = {
        "presets": {
            "pro": {
                "orchestrator": {"model": "openai/gpt-6.2-sol"},
                "marketplace": {"agents": ["alvin/debugger@1.0.0"]},
            }
        },
        "marketplace": {"enabled": True},
    }
    assert list(DRIFT.iter_models(data)) == ["openai/gpt-6.2-sol"]


def test_live_drift_allowlist_uses_ids_not_display_names(tmp_path):
    path = tmp_path / "openai.json"
    path.write_text('{"models": {"real-id": {"name": "Pretty name"}}}')
    assert load_allowlists({"openai": path}) == {"openai": {"real-id"}}


def test_opencode_native_providers_inventory_is_audited(tmp_path, monkeypatch):
    """The drift lane must read OpenCode's native v2 providers key (falling
    back to the legacy provider key) instead of reporting a malformed
    inventory."""
    path = tmp_path / "opencode.json"
    path.write_text(
        json.dumps(
            {
                "providers": {
                    "litellm": {"models": {"gpt": {"id": "litellm/openai/gpt-x"}}}
                }
            }
        )
    )
    monkeypatch.setattr(DRIFT, "_client_is_active", lambda client, port: True)
    monkeypatch.setattr(
        DRIFT, "_audit_providers", lambda *args, **kwargs: ([], [], False)
    )
    result = DRIFT._audit_client("opencode", path, 4000)
    assert not any(
        report.get("reason") == "malformed provider inventory"
        for report in result["results"]
    )
    assert result["complete"]


def test_opencode_legacy_provider_inventory_is_still_audited(tmp_path, monkeypatch):
    path = tmp_path / "opencode.json"
    path.write_text(
        json.dumps(
            {
                "provider": {
                    "litellm": {"models": {"gpt": {"id": "litellm/openai/gpt-x"}}}
                }
            }
        )
    )
    monkeypatch.setattr(DRIFT, "_client_is_active", lambda client, port: True)
    monkeypatch.setattr(
        DRIFT, "_audit_providers", lambda *args, **kwargs: ([], [], False)
    )
    result = DRIFT._audit_client("opencode", path, 4000)
    assert not any(
        report.get("reason") == "malformed provider inventory"
        for report in result["results"]
    )
    assert result["complete"]


def test_json_main_keeps_progress_out_of_stdout(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", [str(SCRIPT_PATH), "--json"])
    monkeypatch.setattr(DRIFT, "load_env", lambda: None)
    monkeypatch.setattr(DRIFT, "_model_assignment_violations", lambda: [])
    monkeypatch.setattr(
        DRIFT, "audit_junie_profiles", lambda: ({"results": [], "complete": True}, [])
    )
    monkeypatch.setattr(
        DRIFT, "audit_client_providers", lambda: ({"results": [], "complete": True}, [])
    )
    monkeypatch.setattr(DRIFT, "_record_stale_model_warning", lambda results: None)
    monkeypatch.setattr(DRIFT, "_model_drift_exit_status", lambda *args: 0)
    assert DRIFT.main() == 0
    captured = capsys.readouterr()
    json.loads(captured.out)
    assert "Checking slim presets" not in captured.out
    assert "Checking slim presets" in captured.err


def test_catalogue_cache_fetches_same_url_and_key_once(monkeypatch):
    setattr(DRIFT, "_CATALOGUE_CACHE", {})
    calls = []
    payload = {"data": []}
    monkeypatch.setattr(
        DRIFT, "get_catalogue", lambda url, key: calls.append((url, key)) or payload
    )
    assert (
        DRIFT._cached_catalogue("https://example.test/v1/models", "secret") is payload
    )
    assert (
        DRIFT._cached_catalogue("https://example.test/v1/models", "secret") is payload
    )
    assert calls == [("https://example.test/v1/models", "secret")]


def test_slim_litellm_prefix_normalizes_before_allowlist_check(monkeypatch):
    monkeypatch.setattr(DRIFT, "load_allowlists", lambda _: {"openai": {"model"}})
    monkeypatch.setattr(DRIFT, "active_engines", lambda: [])
    data = {"model": "litellm/openai/model"}
    assert DRIFT.check_slim(data, proxy_mode=True) == []
    assert "direct mode" in DRIFT.check_slim(data, proxy_mode=False)[0]


def test_slim_litellm_unknown_normalized_identity_is_error(monkeypatch):
    monkeypatch.setattr(DRIFT, "load_allowlists", lambda _: {"openai": set()})
    monkeypatch.setattr(DRIFT, "active_engines", lambda: [])
    assert DRIFT.check_slim({"model": "litellm/openai/missing"}, proxy_mode=True)


def test_slim_mistral_models_use_checked_in_allowlist(monkeypatch):
    monkeypatch.setattr(DRIFT, "active_engines", lambda: [])
    assert "mistral" in DRIFT.ALLOWLISTS
    data = {
        "presets": {
            "pro": {
                "explorer": {"model": "mistral/mistral-large-4"},
                "observer": {"model": "mistral/mistral-small-latest"},
            }
        }
    }
    assert DRIFT.check_slim(data, proxy_mode=False) == []


def test_openai_lane_alias_checked_against_proxy_inventory(monkeypatch):
    monkeypatch.setattr(DRIFT, "load_allowlists", lambda _: {"openai": set()})
    monkeypatch.setattr(DRIFT, "active_engines", lambda: [])
    monkeypatch.setattr(DRIFT, "_configured_litellm_port", lambda: 4000)
    monkeypatch.setattr(
        DRIFT, "get_models", lambda url, api_key="": {"gpt-6.2-sol-flex"}
    )
    assert DRIFT.check_slim({"model": "openai/gpt-6.2-sol-flex"}, proxy_mode=True) == []
    violations = DRIFT.check_slim({"model": "openai/gpt-6.2-sol-fast"}, proxy_mode=True)
    assert violations == ["openai/gpt-6.2-sol-fast is not served by the LiteLLM proxy"]
    # Direct mode must check lane-shaped IDs against the native allowlist.
    monkeypatch.setattr(DRIFT, "get_models", lambda url, api_key="": None)
    data = {"model": "openai/gpt-6.2-sol-flex"}
    assert DRIFT.check_slim(data, proxy_mode=False) == [
        "openai/gpt-6.2-sol-flex is not in the openai model allowlist"
    ]
    monkeypatch.setattr(
        DRIFT, "load_allowlists", lambda _: {"openai": {"gpt-6.2-sol-flex"}}
    )
    assert DRIFT.check_slim(data, proxy_mode=False) == []


def test_proxy_inventory_uses_the_service_master_key_when_env_is_absent(
    monkeypatch,
):
    monkeypatch.setattr(DRIFT, "load_allowlists", lambda _: {"openai": set()})
    monkeypatch.setattr(DRIFT, "active_engines", lambda: [])
    monkeypatch.setattr(DRIFT, "_configured_litellm_port", lambda: 4000)
    monkeypatch.delenv("LITELLM_MASTER_KEY", raising=False)
    monkeypatch.setattr(DRIFT, "resolve_master_key", lambda _environ: "service-key")
    calls = []
    monkeypatch.setattr(
        DRIFT,
        "get_models",
        lambda url, api_key="": calls.append((url, api_key)),
    )
    DRIFT.check_slim({"model": "openai/gpt-6.2-sol-flex"}, proxy_mode=True)
    assert calls == [("http://127.0.0.1:4000/v1/models", "service-key")]


def test_litellm_gateway_alias_prefix_is_not_a_provider_conflict():
    reports, violation, complete = DRIFT._compare_pi_selection(
        Path("settings.json"),
        ("defaultModel", "litellm", "omlx/Qwen4", True),
        {"litellm": {"omlx/Qwen4"}},
        {"litellm", "omlx"},
    )
    assert reports == []
    assert violation is None
    assert complete is True


def test_openai_lane_alias_requires_available_proxy_inventory(monkeypatch):
    monkeypatch.setattr(DRIFT, "load_allowlists", lambda _: {"openai": set()})
    monkeypatch.setattr(DRIFT, "active_engines", lambda: [])
    monkeypatch.setattr(DRIFT, "_configured_litellm_port", lambda: 4000)
    calls = []

    def fake_get_models(url, api_key=""):
        calls.append((url, api_key))
        return None

    monkeypatch.setattr(DRIFT, "get_models", fake_get_models)
    monkeypatch.setenv("LITELLM_MASTER_KEY", "sk-test")
    violations = DRIFT.check_slim({"model": "openai/gpt-6.2-sol-flex"}, proxy_mode=True)

    assert calls == [("http://127.0.0.1:4000/v1/models", "sk-test")]
    assert violations == [
        "openai/gpt-6.2-sol-flex cannot be validated: "
        "LiteLLM proxy inventory unavailable"
    ]


def test_local_engine_drift_is_skipped_when_gate_is_off(monkeypatch):
    monkeypatch.setenv("DOTFILES_RUN_OMLX_SETUP", "0")
    assert DRIFT.check_local_engine_models() == []


def test_local_engine_drift_skips_when_engine_is_unreachable(monkeypatch):
    monkeypatch.setenv("DOTFILES_RUN_OMLX_SETUP", "1")
    with (
        patch.object(DRIFT, "deployed_engine_references", return_value={"missing"}),
        patch.object(DRIFT, "active_engines", return_value=["omlx"]),
        patch.object(DRIFT, "iter_engine_models_strict", return_value=None),
    ):
        assert DRIFT.check_local_engine_models() == []


def test_local_engine_drift_skips_catalogue_error_without_false_missing(monkeypatch):
    """Swallowed catalogue errors read as engine-unavailable, not all-missing.

    Exercises the real chain: the oMLX lister raises under strict mode →
    iter_engine_models_strict converts the exception to None → drift skips
    the engine instead of reporting every deployed model missing.
    """
    import local_engines
    import omlx

    monkeypatch.setenv("DOTFILES_RUN_OMLX_SETUP", "1")
    monkeypatch.setitem(
        local_engines.LOCAL_ENGINES["omlx"], "health_check", lambda: (True, "")
    )
    with (
        patch.object(DRIFT, "deployed_engine_references", return_value={"missing"}),
        patch.object(DRIFT, "active_engines", return_value=["omlx"]),
        patch.object(omlx, "list_omlx_models", side_effect=RuntimeError("refused")),
    ):
        assert DRIFT.check_local_engine_models() == []


def test_omlx_lister_non_strict_returns_empty_on_error(monkeypatch):
    """Default listing stays byte-identical: errors collapse to []."""
    import local_engines
    import omlx

    monkeypatch.setenv("DOTFILES_RUN_OMLX_SETUP", "1")
    monkeypatch.setitem(
        local_engines.LOCAL_ENGINES["omlx"], "health_check", lambda: (True, "")
    )
    with patch.object(omlx, "list_omlx_models", side_effect=RuntimeError("refused")):
        assert local_engines.iter_engine_models("omlx") == []


def test_local_engine_drift_reports_missing_deployed_model(monkeypatch):
    monkeypatch.setenv("DOTFILES_RUN_OMLX_SETUP", "1")
    with (
        patch.object(DRIFT, "deployed_engine_references", return_value={"missing"}),
        patch.object(DRIFT, "active_engines", return_value=["omlx"]),
        patch.object(
            DRIFT, "iter_engine_models_strict", return_value=[{"name": "present"}]
        ),
    ):
        assert DRIFT.check_local_engine_models() == [
            "omlx model missing is not present in the live catalogue"
        ]


def test_junie_profile_scan_skips_manifest_and_non_object_json(tmp_path, monkeypatch):
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    (models_dir / ".dotfiles-generated-profiles.json").write_text(
        json.dumps(["generated-profile"]), encoding="utf-8"
    )
    (models_dir / "invalid-shape.json").write_text("[]", encoding="utf-8")
    profile_path = models_dir / "actual-profile.json"
    profile_path.write_text(
        json.dumps(
            {
                "baseUrl": "http://127.0.0.1:4000/v1/chat/completions",
                "primaryModel": {"id": "legitimate-model-reference"},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("JUNIE_MODELS_DIR", str(models_dir))
    monkeypatch.setenv("JUNIE_LOCAL_GROUPS", str(tmp_path / "missing-groups.json"))
    catalogue_requests = []

    def empty_catalogue(url, api_key=""):
        catalogue_requests.append(url)
        return {"data": []}

    monkeypatch.setattr(DRIFT, "get_catalogue", empty_catalogue)

    violations = DRIFT.check_junie_profiles()

    assert len(catalogue_requests) == 1
    assert violations == [
        f"{profile_path} points to missing model legitimate-model-reference at "
        "http://127.0.0.1:4000/v1/chat/completions"
    ]
    assert DRIFT.profile_models(models_dir / "invalid-shape.json") is None


def test_provider_url_and_key_read_v2_native_settings(tmp_path, monkeypatch):
    """Native v2 emission carries provider URL/keys under `settings`; the
    audit must accept it the same way it accepted the legacy `options`."""
    module = DRIFT

    v2_provider = {
        "package": "x",
        "settings": {"baseURL": "http://127.0.0.1:4000/v1", "apiKey": "{file:/k}"},
        "models": {"a": {"name": "a"}},
    }
    assert (
        module._provider_base_url("opencode", v2_provider) == "http://127.0.0.1:4000/v1"
    )
    assert (
        module._direct_route_reason(
            "opencode",
            "litellm",
            {"settings": {"baseURL": "http://127.0.0.1:4001/v1"}},
            "http://127.0.0.1:4001/v1",
        )
        == "DIRECT_NOT_PROXIED"
    )
    legacy_provider = {
        "options": {"baseURL": "http://127.0.0.1:4000/v1", "apiKey": "{file:/k}"},
        "models": {"a": {"name": "a"}},
    }
    assert (
        module._provider_base_url("opencode", legacy_provider)
        == "http://127.0.0.1:4000/v1"
    )
    # A native provider whose settings carry no baseURL is NATIVE, not malformed.
    assert (
        module._direct_route_reason("opencode", "anthropic", {"settings": {}}, None)
        == "NATIVE_PROVIDER_NOT_PROXIED"
    )


def test_native_provider_does_not_fall_back_to_stale_legacy_fields():
    native = {
        "package": "@opencode/ai/providers/openai-compatible",
        "settings": {},
        "options": {
            "baseURL": "http://127.0.0.1:4000/v1",
            "apiKey": "{file:/stale}",
        },
    }
    assert DRIFT._provider_base_url("opencode", native) is None
    assert DRIFT._opencode_connection_settings(native).get("apiKey") is None
    assert (
        DRIFT._direct_route_reason("opencode", "anthropic", native, None)
        == "NATIVE_PROVIDER_NOT_PROXIED"
    )
