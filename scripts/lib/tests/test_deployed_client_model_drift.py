import importlib.util
import json
import urllib.error
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "check-model-drift.py"
SPEC = importlib.util.spec_from_file_location("model_drift", SCRIPT)
drift = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(drift)

FAKE_PI_KEY = "fake-" + "key-never-reported"
FAKE_OPENCODE_KEY = "fake-" + "opencode-key"


def client_home(tmp_path, monkeypatch, client="pi"):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("DOTFILES_USE_LITELLM_PROXY", "1")
    keys = tmp_path / ".local/share/litellm/clients"
    keys.mkdir(parents=True)
    key = keys / f"{client}.key"
    key.write_text(FAKE_PI_KEY)
    key.chmod(0o600)
    monkeypatch.setenv("DOTFILES_RUN_LITELLM_SETUP", "1")
    monkeypatch.setenv("LITELLM_PORT", "4000")
    monkeypatch.setattr(drift, "_configured_litellm_port", lambda: 4000)
    return key


def write_pi(tmp_path, data):
    path = tmp_path / ".pi/agent/models.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))
    return path


def write_pi_settings(tmp_path, data):
    path = tmp_path / ".pi/agent/settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))
    return path


def pi_provider(tmp_path, provider, model):
    return {
        "baseUrl": "http://127.0.0.1:4000/v1",
        "apiKey": f"!cat {tmp_path}/.local/share/litellm/clients/pi.key",
        "models": [{"id": model}],
    }


def test_scoped_same_url_and_cross_provider_collision(tmp_path, monkeypatch):
    client_home(tmp_path, monkeypatch)
    write_pi(
        tmp_path,
        {
            "providers": {
                "ollama": {
                    "baseUrl": "http://127.0.0.1:4000/v1",
                    "apiKey": f"!cat {tmp_path}/.local/share/litellm/clients/pi.key",
                    "models": [{"id": "shared"}],
                },
                "omlx": {
                    "baseUrl": "http://127.0.0.1:4000/v1",
                    "apiKey": f"!cat {tmp_path}/.local/share/litellm/clients/pi.key",
                    "models": [{"id": "shared"}],
                },
            }
        },
    )
    calls = []
    monkeypatch.setattr(
        drift,
        "get_catalogue",
        lambda url, key: (
            calls.append((url, key)) or {"data": [{"id": "ollama/shared"}]}
        ),
    )
    report, violations = drift.audit_client_providers()
    assert len(calls) == 2
    assert all(call[1] == FAKE_PI_KEY for call in calls)
    assert [
        entry["outcome"] for entry in report["results"] if entry.get("wire_model_id")
    ] == ["MISSING", "MISSING"]
    assert len(violations) == 2
    assert FAKE_PI_KEY not in json.dumps(report)


def test_missing_and_auth_unknown(tmp_path, monkeypatch):
    client_home(tmp_path, monkeypatch)
    write_pi(
        tmp_path,
        {
            "providers": {
                "ollama": {
                    "baseUrl": "http://127.0.0.1:4000/v1",
                    "apiKey": f"!cat {tmp_path}/.local/share/litellm/clients/pi.key",
                    "models": [{"id": "known-missing"}],
                },
                "omlx": {
                    "baseUrl": "http://127.0.0.1:4000/v1",
                    "apiKey": f"!cat {tmp_path}/.local/share/litellm/clients/pi.key",
                    "models": [{"id": "unknown"}],
                },
            }
        },
    )

    def fetch(url, key):
        if len(getattr(fetch, "calls", [])):
            raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, None)
        fetch.calls = [1]
        return {"data": []}

    monkeypatch.setattr(drift, "get_catalogue", fetch)
    report, violations = drift.audit_client_providers()
    assert "MISSING" in [item["outcome"] for item in report["results"]]
    assert "UNKNOWN" in [item["outcome"] for item in report["results"]]
    assert violations
    assert report["complete"] is False


def test_unsupported_key_expression_never_executed(tmp_path, monkeypatch):
    client_home(tmp_path, monkeypatch)
    write_pi(
        tmp_path,
        {
            "providers": {
                "ollama": {
                    "baseUrl": "http://127.0.0.1:4000/v1",
                    "apiKey": "!cat /tmp/evil; touch /tmp/ran",
                    "models": [{"id": "x"}],
                }
            }
        },
    )
    monkeypatch.setattr(
        drift, "get_catalogue", lambda *_: pytest.fail("must not fetch")
    )
    report, _ = drift.audit_client_providers()
    assert not report["complete"]
    assert any(item["outcome"] == "UNKNOWN" for item in report["results"])


def test_direct_route_is_explicitly_not_proxied(tmp_path, monkeypatch):
    client_home(tmp_path, monkeypatch)
    write_pi(
        tmp_path,
        {
            "providers": {
                "google": {
                    "baseUrl": "https://generativelanguage.googleapis.com/v1",
                    "models": [{"id": "gemini"}],
                }
            }
        },
    )
    report, _ = drift.audit_client_providers()
    assert any(item["reason"] == "DIRECT_NOT_PROXIED" for item in report["results"])
    assert all(item["outcome"] != "MATCH" for item in report["results"])


def test_opencode_native_provider_without_explicit_url_is_not_called_malformed(
    tmp_path, monkeypatch
):
    client_home(tmp_path, monkeypatch, "opencode")
    path = tmp_path / ".config/opencode/opencode.json"
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps({"provider": {"openai": {"models": {"gpt-6.2-sol": {}}}}})
    )
    monkeypatch.setattr(
        drift,
        "get_catalogue",
        lambda *_: pytest.fail("native provider should not use the proxy key"),
    )
    report, violations = drift.audit_client_providers()
    assert not violations
    assert any(
        item.get("field") == "provider.openai"
        and item["outcome"] == "UNKNOWN"
        and item.get("reason") == "NATIVE_PROVIDER_NOT_PROXIED"
        for item in report["results"]
    )
    assert report["complete"] is False


def test_key_symlink_rejected(tmp_path, monkeypatch):
    key = client_home(tmp_path, monkeypatch)
    other = tmp_path / "other.key"
    other.write_text("fake")
    key.unlink()
    key.symlink_to(other)
    write_pi(
        tmp_path,
        {
            "providers": {
                "ollama": {
                    "baseUrl": "http://127.0.0.1:4000/v1",
                    "apiKey": f"!cat {key}",
                    "models": [{"id": "x"}],
                }
            }
        },
    )
    report, _ = drift.audit_client_providers()
    assert not report["complete"]
    assert "fake" not in json.dumps(report)


def test_pi_role_override_missing(tmp_path, monkeypatch):
    client_home(tmp_path, monkeypatch)
    write_pi(
        tmp_path,
        {
            "providers": {
                "ollama": {
                    "baseUrl": "http://127.0.0.1:4000/v1",
                    "apiKey": f"!cat {tmp_path}/.local/share/litellm/clients/pi.key",
                    "models": [{"id": "listed"}],
                }
            }
        },
    )
    write_pi_settings(
        tmp_path,
        {
            "defaultProvider": "ollama",
            "subagents": {"agentOverrides": {"coder": {"model": "not-listed"}}},
        },
    )
    monkeypatch.setattr(drift, "get_catalogue", lambda *_: {"data": [{"id": "listed"}]})
    report, _ = drift.audit_client_providers()
    assert any("MISSING" in item["outcome"] for item in report["results"])
    assert any(
        item["field"] == "subagents.agentOverrides.coder.model"
        and item["outcome"] == "MISSING"
        for item in report["results"]
    )


def test_opencode_provider_key_alias_and_disabled_provider(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("DOTFILES_RUN_LITELLM_SETUP", "1")
    monkeypatch.setenv("DOTFILES_USE_LITELLM_PROXY", "1")
    key_dir = tmp_path / ".local/share/litellm/clients"
    key_dir.mkdir(parents=True)
    key = key_dir / "opencode.key"
    key.write_text(FAKE_OPENCODE_KEY)
    key.chmod(0o600)
    monkeypatch.setattr(drift, "_configured_litellm_port", lambda: 4000)
    config = tmp_path / ".config/opencode/opencode.json"
    config.parent.mkdir(parents=True)
    config.write_text(
        json.dumps(
            {
                "provider": {
                    "ollama": {
                        "options": {
                            "baseURL": "http://127.0.0.1:4000/v1",
                            "apiKey": f"{{file:{key}}}",
                        },
                        "models": {"ollama/model": {}},
                    },
                    "unused": {"disabled": True, "models": {"x": {}}},
                }
            }
        )
    )
    monkeypatch.setattr(
        drift, "get_catalogue", lambda *_: {"data": [{"id": "ollama/model"}]}
    )
    report, violations = drift.audit_client_providers()
    assert not violations
    assert {item["outcome"] for item in report["results"]} == {
        "MATCH",
        "SKIPPED_INACTIVE",
        "UNKNOWN",  # pi is audited too under the unified gate; its config is missing
    }
    assert FAKE_OPENCODE_KEY not in json.dumps(report)


@pytest.mark.parametrize("bad_first", [True, False])
def test_each_routed_provider_key_reference_is_validated(
    tmp_path, monkeypatch, bad_first
):
    client_home(tmp_path, monkeypatch)
    providers = {
        "ollama": pi_provider(tmp_path, "ollama", "bad-ref"),
        "omlx": pi_provider(tmp_path, "omlx", "known-missing"),
    }
    providers["ollama"]["apiKey"] = "!cat /tmp/not-authorized.key"
    if not bad_first:
        providers = dict(reversed(list(providers.items())))
    write_pi(tmp_path, {"providers": providers})
    monkeypatch.setattr(drift, "get_catalogue", lambda *_: {"data": []})
    report, violations = drift.audit_client_providers()
    by_id = {item["wire_model_id"]: item["outcome"] for item in report["results"]}
    assert by_id["bad-ref"] == "UNKNOWN"
    assert by_id["known-missing"] == "MISSING"
    assert any("known-missing" in item for item in violations)


def test_pi_settings_selections_use_matching_provider_and_strip_one_prefix(
    tmp_path, monkeypatch
):
    client_home(tmp_path, monkeypatch)
    write_pi(
        tmp_path,
        {
            "providers": {
                "ollama": pi_provider(tmp_path, "ollama", "ollama/inner/name"),
                "omlx": pi_provider(tmp_path, "omlx", "omlx/inner/name"),
            }
        },
    )
    write_pi_settings(
        tmp_path,
        {
            "defaultProvider": "ollama",
            "defaultModel": "ollama/ollama/inner/name",
            "subagents": {
                "defaultModel": "ollama/ollama/inner/name",
                "agentOverrides": {
                    "coder": {"provider": "omlx", "model": "omlx/not-listed"},
                },
            },
        },
    )
    monkeypatch.setattr(
        drift,
        "get_catalogue",
        lambda *_: {"data": [{"id": "ollama/inner/name"}, {"id": "omlx/inner/name"}]},
    )
    report, _ = drift.audit_client_providers()
    assert any(
        item["field"] == "subagents.agentOverrides.coder.model"
        and item["outcome"] == "MISSING"
        for item in report["results"]
    )
    assert any(item["outcome"] == "MISSING" for item in report["results"])


def test_qualified_pi_override_uses_its_provider_not_global_default(
    tmp_path, monkeypatch
):
    client_home(tmp_path, monkeypatch)
    # Unified gate audits both clients; give opencode a complete config so
    # report["complete"] reflects the pi subject of this test.
    opencode_key = tmp_path / ".local/share/litellm/clients/opencode.key"
    opencode_key.write_text(FAKE_OPENCODE_KEY, encoding="utf-8")
    opencode_key.chmod(0o600)
    opencode_config = tmp_path / ".config/opencode/opencode.json"
    opencode_config.parent.mkdir(parents=True, exist_ok=True)
    opencode_config.write_text(
        json.dumps(
            {
                "provider": {
                    "ollama": {
                        "options": {
                            "baseURL": "http://127.0.0.1:4000/v1",
                            "apiKey": f"{{file:{opencode_key}}}",
                        },
                        "models": {"Ornith-1.5-35B-A3B-MLX-4bit": {}},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    write_pi(
        tmp_path,
        {
            "providers": {
                "omlx": pi_provider(tmp_path, "omlx", "Ornith-1.5-35B-A3B-MLX-4bit"),
                "ollama": pi_provider(tmp_path, "ollama", "qwen3.8:27b-mlx"),
            }
        },
    )
    write_pi_settings(
        tmp_path,
        {
            "defaultProvider": "omlx",
            "defaultModel": "Ornith-1.5-35B-A3B-MLX-4bit",
            "subagents": {
                "defaultModel": "omlx/Ornith-1.5-35B-A3B-MLX-4bit",
                "agentOverrides": {
                    "oracle": {"model": "ollama/qwen3.8:27b-mlx"},
                },
            },
        },
    )
    monkeypatch.setattr(
        drift,
        "get_catalogue",
        lambda *_: {
            "data": [
                {"id": "Ornith-1.5-35B-A3B-MLX-4bit"},
                {"id": "qwen3.8:27b-mlx"},
            ]
        },
    )
    report, violations = drift.audit_client_providers()
    assert violations == []
    assert report["complete"] is True


def test_pi_explicit_provider_conflicting_with_qualified_model_is_unknown(
    tmp_path, monkeypatch
):
    client_home(tmp_path, monkeypatch)
    write_pi(
        tmp_path,
        {
            "providers": {
                "omlx": pi_provider(tmp_path, "omlx", "Ornith"),
                "ollama": pi_provider(tmp_path, "ollama", "qwen3.8"),
            }
        },
    )
    write_pi_settings(
        tmp_path,
        {
            "defaultProvider": "omlx",
            "defaultModel": "Ornith",
            "subagents": {
                "agentOverrides": {
                    "oracle": {"provider": "omlx", "model": "ollama/qwen3.8"}
                }
            },
        },
    )
    monkeypatch.setattr(
        drift,
        "get_catalogue",
        lambda *_: {"data": [{"id": "Ornith"}, {"id": "qwen3.8"}]},
    )
    report, _ = drift.audit_client_providers()
    assert report["complete"] is False
    assert any(
        item.get("field") == "subagents.agentOverrides.oracle.model"
        and item["outcome"] == "UNKNOWN"
        and item.get("reason") == "qualified model conflicts with explicit provider"
        for item in report["results"]
    )


def test_opencode_disabled_providers_and_enabled_missing_provider(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("DOTFILES_RUN_LITELLM_SETUP", "1")
    monkeypatch.setenv("DOTFILES_USE_LITELLM_PROXY", "1")
    monkeypatch.setattr(drift, "_configured_litellm_port", lambda: 4000)
    key_dir = tmp_path / ".local/share/litellm/clients"
    key_dir.mkdir(parents=True)
    key = key_dir / "opencode.key"
    key.write_text("fake")
    key.chmod(0o600)
    config = tmp_path / ".config/opencode/opencode.json"
    config.parent.mkdir(parents=True)
    config.write_text(
        json.dumps(
            {
                "disabled_providers": ["ollama-cloud"],
                "provider": {
                    "ollama-cloud": {
                        "options": {"baseURL": "https://remote.invalid/v1"},
                        "models": {"x": {}},
                    },
                    "ollama": {
                        "options": {"baseURL": "http://127.0.0.1:4000/v1"},
                        "models": {"x": {}},
                    },
                },
            }
        )
    )
    monkeypatch.setattr(
        drift, "get_catalogue", lambda *_: pytest.fail("no enabled provider key")
    )
    report, _ = drift.audit_client_providers()
    assert any(
        item["field"] == "provider.ollama-cloud"
        and item["outcome"] == "SKIPPED_INACTIVE"
        for item in report["results"]
    )
    assert any(
        item["field"] == "provider.ollama.models.x" and item["outcome"] == "UNKNOWN"
        for item in report["results"]
    )


@pytest.mark.parametrize("client", ["opencode", "pi"])
def test_missing_enabled_config_is_incomplete(tmp_path, monkeypatch, client):
    client_home(tmp_path, monkeypatch, client)
    monkeypatch.setenv("DOTFILES_RUN_LITELLM_SETUP", "1")
    monkeypatch.setattr(drift, "_configured_litellm_port", lambda: 4000)
    report, _ = drift.audit_client_providers()
    assert not report["complete"]
    assert any(item["outcome"] == "UNKNOWN" for item in report["results"])


def test_gate_off_missing_clients_are_explicitly_inactive(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(drift, "_configured_litellm_port", lambda: None)
    report, _ = drift.audit_client_providers()
    assert report["complete"]
    assert {item["outcome"] for item in report["results"]} == {"SKIPPED_INACTIVE"}


def test_missing_pi_settings_is_unknown_when_pi_routing_enabled(tmp_path, monkeypatch):
    client_home(tmp_path, monkeypatch)
    write_pi(tmp_path, {"providers": {"ollama": pi_provider(tmp_path, "ollama", "id")}})
    monkeypatch.setattr(drift, "get_catalogue", lambda *_: {"data": [{"id": "id"}]})
    report, _ = drift.audit_client_providers()
    assert any(
        item.get("reason") == "enabled Pi settings are missing"
        for item in report["results"]
    )
    assert not report["complete"]


def test_missing_pi_provider_file_with_existing_settings_remains_unknown(
    tmp_path, monkeypatch
):
    client_home(tmp_path, monkeypatch)
    write_pi_settings(
        tmp_path,
        {
            "defaultProvider": "omlx",
            "defaultModel": "Ornith",
            "subagents": {"agentOverrides": {"oracle": {"model": "ollama/qwen3.8"}}},
        },
    )
    report, violations = drift.audit_client_providers()
    assert not violations
    assert report["complete"] is False
    assert any(
        item.get("reason") == "enabled client config is missing"
        for item in report["results"]
    )


@pytest.mark.parametrize("url", ["http://127.0.0.1:broken/v1", "http://[broken/v1"])
def test_malformed_proxy_url_is_sanitized_unknown_and_other_missing_survives(
    tmp_path, monkeypatch, url
):
    client_home(tmp_path, monkeypatch)
    write_pi(
        tmp_path,
        {
            "providers": {
                "ollama": {**pi_provider(tmp_path, "ollama", "bad"), "baseUrl": url},
                "omlx": pi_provider(tmp_path, "omlx", "missing"),
            }
        },
    )
    monkeypatch.setattr(drift, "get_catalogue", lambda *_: {"data": []})
    report, violations = drift.audit_client_providers()
    assert "MISSING" in [item["outcome"] for item in report["results"]]
    assert "UNKNOWN" in [item["outcome"] for item in report["results"]]
    assert violations
    assert url not in json.dumps(report)


def test_opencode_provider_with_null_models_is_unknown_not_malformed(
    tmp_path, monkeypatch
):
    """A models-less provider is UNKNOWN inventory, never a fabricated zero.

    The generator emits models-less provider entries when generation-time
    catalogue enumeration lacked credentials, and the opencode app itself
    rewrites its own config (app-managed providers such as opencode-go).
    Absent/null maps must report UNKNOWN without a violation; the repo
    contract is 'unavailable is unknown, never silent zeros'.
    """
    client_home(tmp_path, monkeypatch, "opencode")
    config = tmp_path / ".config/opencode/opencode.json"
    config.parent.mkdir(parents=True)
    config.write_text(
        json.dumps({"provider": {"copilot": {"models": None}, "opengo": {}}})
    )
    monkeypatch.setattr(
        drift, "get_catalogue", lambda *_: pytest.fail("must not fetch")
    )
    report, violations = drift.audit_client_providers()
    assert violations == []
    model_reports = [
        item for item in report["results"] if item.get("field", "").endswith(".models")
    ]
    assert len(model_reports) == 2  # copilot explicit null + opengo absent key
    assert all(
        item["outcome"] == "UNKNOWN"
        and "UNKNOWN" in item["reason"]
        and "malformed" not in item["reason"]
        for item in model_reports
    )
    assert report["complete"] is False


def test_opencode_provider_non_dict_models_still_distinctly_reported(
    tmp_path, monkeypatch
):
    """A non-null invalid shape stays a distinct UNKNOWN report.

    The checker records malformed inventories as UNKNOWN reports with the
    'malformed model inventory' reason (never a violation and never a
    fabricated zero), keeping them distinct from the absent/null reason.
    """
    client_home(tmp_path, monkeypatch, "opencode")
    config = tmp_path / ".config/opencode/opencode.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"provider": {"broken": {"models": "garbage"}}}))
    monkeypatch.setattr(
        drift, "get_catalogue", lambda *_: pytest.fail("must not fetch")
    )
    report, violations = drift.audit_client_providers()
    assert violations == []
    assert any(
        item.get("field") == "provider.broken.models"
        and item["reason"] == "malformed model inventory"
        and item["outcome"] == "UNKNOWN"
        for item in report["results"]
    )
    assert report["complete"] is False


def codex_home(tmp_path, monkeypatch, root_model, provider="litellm", catalogue=None):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("DOTFILES_USE_LITELLM_PROXY", "1")
    monkeypatch.setenv("DOTFILES_RUN_CODEX_SETUP", "1")
    monkeypatch.setenv("DOTFILES_RUN_LITELLM_SETUP", "1")
    monkeypatch.setattr(drift, "_configured_litellm_port", lambda: 4000)
    monkeypatch.setattr(drift, "_client_key", lambda client: "fake-" + client)
    config_dir = tmp_path / ".codex"
    config_dir.mkdir(parents=True)
    lines = [f'model = "{root_model}"', f'model_provider = "{provider}"']
    if catalogue is not None:
        lines.append(f'model_catalog_json = "{catalogue}"')
    if provider == "litellm":
        lines.append(
            '[model_providers.litellm]\nname = "LiteLLM Proxy"\n'
            'base_url = "http://127.0.0.1:4000/v1"\n'
            'env_key = "LITELLM_CODEX_KEY"\nwire_api = "responses"'
        )
    (config_dir / "config.toml").write_text("\n".join(lines) + "\n")
    return config_dir


def test_codex_root_model_absent_from_served_catalogue_is_a_violation(
    tmp_path, monkeypatch
):
    codex_home(tmp_path, monkeypatch, "openai/gpt-6-astra")
    monkeypatch.setattr(
        drift,
        "_fetch_codex_catalogue",
        lambda key: drift.Catalogue(True, frozenset({"openai/gpt-6.2-astra"})),
    )
    audit = drift.audit_codex_config()
    assert audit["complete"] is True
    assert any("openai/gpt-6-astra" in item for item in audit["violations"])
    assert any(item["outcome"] == "MISSING" for item in audit["results"])


def test_codex_served_root_and_clean_catalogue_pass(tmp_path, monkeypatch):
    codex_home(tmp_path, monkeypatch, "ollama-cloud/deepseek-v4.1-flash")
    monkeypatch.setattr(
        drift,
        "_fetch_codex_catalogue",
        lambda key: drift.Catalogue(
            True, frozenset({"ollama-cloud/deepseek-v4.1-flash"})
        ),
    )
    audit = drift.audit_codex_config()
    assert audit["violations"] == []
    assert audit["complete"] is True
    assert all(item["outcome"] != "MISSING" for item in audit["results"])


def test_codex_managed_catalogue_with_stale_and_hosted_rows_fails(
    tmp_path, monkeypatch
):
    config_dir = codex_home(
        tmp_path,
        monkeypatch,
        "ollama-cloud/deepseek-v4.1-flash",
        catalogue=str(tmp_path / ".codex/dotfiles-litellm-models.json"),
    )
    catalogue = config_dir / "dotfiles-litellm-models.json"
    catalogue.write_text(
        json.dumps(
            {
                "_dotfiles_managed": {"schema": drift.CODEX_MANAGED},
                "models": [
                    {
                        "slug": "ollama-cloud/deepseek-v4.1-flash",
                        "supported_in_api": True,
                    },
                    {"slug": "openai/gpt-6-astra", "supported_in_api": True},
                    {"slug": "gpt-6-astra", "supported_in_api": False},
                ],
            }
        )
    )
    monkeypatch.setattr(
        drift,
        "_fetch_codex_catalogue",
        lambda key: drift.Catalogue(
            True, frozenset({"ollama-cloud/deepseek-v4.1-flash"})
        ),
    )
    audit = drift.audit_codex_config()
    assert any("openai/gpt-6-astra" in item for item in audit["violations"])
    assert any("hosted-only rows" in item for item in audit["violations"])
    assert audit["complete"] is True


def test_codex_gate_off_is_explicitly_inactive(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("DOTFILES_RUN_CODEX_SETUP", raising=False)
    audit = drift.audit_codex_config()
    assert audit["violations"] == []
    assert audit["complete"] is True
    assert audit["results"][0]["outcome"] == "SKIPPED_INACTIVE"


def test_codex_native_provider_has_no_gateway_reference(tmp_path, monkeypatch):
    codex_home(tmp_path, monkeypatch, "gpt-6-astra", provider="openai")
    monkeypatch.setattr(
        drift,
        "_fetch_codex_catalogue",
        lambda key: drift.Catalogue(True, frozenset({"openai/gpt-6.2-astra"})),
    )
    audit = drift.audit_codex_config()
    assert audit["violations"] == []
    assert audit["complete"] is True
    assert audit["results"][0]["outcome"] == "SKIPPED_INACTIVE"


def write_codex_manifest(config_dir, profiles):
    manifest = config_dir / ".dotfiles-codex-profiles.json"
    manifest.write_text(json.dumps({"schema": 1, "profiles": profiles}))
    manifest.chmod(0o600)
    return manifest


def test_codex_manifest_expected_sidecar_missing_is_incomplete(tmp_path, monkeypatch):
    config_dir = codex_home(tmp_path, monkeypatch, "ollama-cloud/deepseek-v4.1-flash")
    write_codex_manifest(config_dir, {"litellm": "a" * 64})
    monkeypatch.setattr(
        drift,
        "_fetch_codex_catalogue",
        lambda key: drift.Catalogue(
            True, frozenset({"ollama-cloud/deepseek-v4.1-flash"})
        ),
    )
    audit = drift.audit_codex_config()
    assert audit["complete"] is False
    assert any(
        "missing, changed or unreadable" in (item.get("reason") or "")
        for item in audit["results"]
    )


def test_codex_manifest_expected_sidecar_malformed_is_incomplete(tmp_path, monkeypatch):
    import hashlib

    config_dir = codex_home(tmp_path, monkeypatch, "ollama-cloud/deepseek-v4.1-flash")
    sidecar = config_dir / "litellm.config.toml"
    sidecar.write_text("not valid toml")
    sidecar.chmod(0o600)
    write_codex_manifest(
        config_dir, {"litellm": hashlib.sha256(sidecar.read_bytes()).hexdigest()}
    )
    monkeypatch.setattr(
        drift,
        "_fetch_codex_catalogue",
        lambda key: drift.Catalogue(
            True, frozenset({"ollama-cloud/deepseek-v4.1-flash"})
        ),
    )
    audit = drift.audit_codex_config()
    assert audit["complete"] is False
    assert any(
        "missing, changed or unreadable" in (item.get("reason") or "")
        for item in audit["results"]
    )


def test_codex_catalogue_with_malformed_rows_is_incomplete_not_a_crash(
    tmp_path, monkeypatch
):
    config_dir = codex_home(
        tmp_path,
        monkeypatch,
        "ollama-cloud/deepseek-v4.1-flash",
        catalogue=str(tmp_path / ".codex/dotfiles-litellm-models.json"),
    )
    (config_dir / "dotfiles-litellm-models.json").write_text(
        json.dumps(
            {
                "_dotfiles_managed": {"schema": drift.CODEX_MANAGED},
                "models": [
                    {"slug": None, "supported_in_api": True},
                    {"slug": "hosted-only", "supported_in_api": False},
                ],
            }
        )
    )
    monkeypatch.setattr(
        drift,
        "_fetch_codex_catalogue",
        lambda key: drift.Catalogue(
            True, frozenset({"ollama-cloud/deepseek-v4.1-flash"})
        ),
    )
    audit = drift.audit_codex_config()
    assert audit["complete"] is False
    assert any(
        "malformed or missing model rows" in (item.get("reason") or "")
        for item in audit["results"]
    )


def test_codex_catalogue_fetch_ignores_environment_proxies(monkeypatch):
    import http.client

    calls = []

    class FakeConnection:
        def __init__(self, host, port, timeout):
            calls.append((host, port, timeout))

        def request(self, method, target, headers):
            calls.append((method, target, headers["Authorization"]))

        def getresponse(self):
            class Response:
                status = 200

                def read(self, limit):
                    return json.dumps({"data": [{"id": "served-model"}]}).encode()

            return Response()

        def close(self):
            calls.append(("close",))

    monkeypatch.setattr(http.client, "HTTPConnection", FakeConnection)
    monkeypatch.setenv("http_proxy", "http://proxy.invalid:8080")
    monkeypatch.setenv("https_proxy", "http://proxy.invalid:8080")
    monkeypatch.setattr(drift, "_configured_litellm_port", lambda: 4000)
    payload = drift.fetch_loopback_models(4000, "fake-key")
    assert payload["data"] == [{"id": "served-model"}]
    assert calls[0] == ("127.0.0.1", 4000, 45)
    assert all("proxy.invalid" not in repr(call) for call in calls)


def test_codex_null_catalogue_is_incomplete(tmp_path, monkeypatch):
    config_dir = codex_home(
        tmp_path,
        monkeypatch,
        "ollama-cloud/deepseek-v4.1-flash",
        catalogue=str(tmp_path / ".codex/dotfiles-litellm-models.json"),
    )
    (config_dir / "dotfiles-litellm-models.json").write_text("null")
    monkeypatch.setattr(
        drift,
        "_fetch_codex_catalogue",
        lambda key: drift.Catalogue(
            True, frozenset({"ollama-cloud/deepseek-v4.1-flash"})
        ),
    )
    audit = drift.audit_codex_config()
    assert audit["complete"] is False
    assert any(
        "not a dotfiles-managed object" in (item.get("reason") or "")
        for item in audit["results"]
    )


def test_codex_managed_sidecar_with_a_non_string_model_is_incomplete(
    tmp_path, monkeypatch
):
    import hashlib

    config_dir = codex_home(tmp_path, monkeypatch, "gpt-6-astra", provider="openai")
    sidecar = config_dir / "litellm.config.toml"
    sidecar.write_text('model = 42\nmodel_provider = "litellm"\n')
    sidecar.chmod(0o600)
    write_codex_manifest(
        config_dir, {"litellm": hashlib.sha256(sidecar.read_bytes()).hexdigest()}
    )
    audit = drift.audit_codex_config()
    assert audit["complete"] is False
    assert any(
        "missing or malformed model/provider" in (item.get("reason") or "")
        for item in audit["results"]
    )
