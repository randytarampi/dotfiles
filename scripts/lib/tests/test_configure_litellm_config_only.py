"""Hermetic tests for configure-litellm.py's offline config-only path."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "scripts/configure-litellm.py"
SPEC = importlib.util.spec_from_file_location("configure_litellm_config_only", SCRIPT)
assert SPEC and SPEC.loader
CONFIGURE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CONFIGURE)


@pytest.fixture(autouse=True)
def isolate_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(
        CONFIGURE, "GENERATION_NOTES_PATH", tmp_path / "generation-notes.json"
    )
    monkeypatch.setenv("DOTFILES_RUN_LITELLM_SETUP", "1")
    monkeypatch.setenv("LITELLM_DATABASE_URL", "postgresql://example/db")
    for name in (
        "DOTFILES_USE_LITELLM_PROXY",
        "LITELLM_MASTER_KEY",
        "LITELLM_PORT",
        "OPENAI_SERVICE_LANES",
    ):
        monkeypatch.delenv(name, raising=False)


def _stub_offline_render(monkeypatch):
    monkeypatch.setattr(CONFIGURE, "compute_model_list", lambda **kwargs: [])
    monkeypatch.setattr(CONFIGURE, "validate_service_lane_runtime", lambda: True)
    monkeypatch.setattr(CONFIGURE, "_anthropic_bridges", lambda: {})
    monkeypatch.setattr(
        CONFIGURE, "assert_subscription_wires", lambda *args, **kwargs: (True, "")
    )
    monkeypatch.setattr(
        CONFIGURE.litellm_config,
        "build_rates_snapshot",
        lambda: {"fixture": {"input": 1.0}},
    )
    monkeypatch.setattr(
        CONFIGURE,
        "_request_json",
        lambda *args, **kwargs: pytest.fail("config-only must not contact the proxy"),
    )


def test_config_only_conflict_is_checked_before_setup(monkeypatch, capsys):
    monkeypatch.delenv("DOTFILES_RUN_LITELLM_SETUP", raising=False)
    monkeypatch.delenv("LITELLM_DATABASE_URL", raising=False)
    monkeypatch.setattr(
        sys, "argv", ["configure-litellm.py", "--config-only", "--require-ready"]
    )

    with pytest.raises(SystemExit) as exc:
        CONFIGURE.main()

    assert exc.value.code == 2
    assert (
        "--config-only cannot be combined with --require-ready"
        in capsys.readouterr().err
    )


def test_config_only_conflicts_with_require_ready(monkeypatch, capsys):
    monkeypatch.setattr(
        sys, "argv", ["configure-litellm.py", "--config-only", "--require-ready"]
    )

    with pytest.raises(SystemExit) as exc:
        CONFIGURE.main()

    assert exc.value.code == 2
    assert (
        "--config-only cannot be combined with --require-ready"
        in capsys.readouterr().err
    )


def test_config_only_writes_config_without_provisioning(monkeypatch):
    _stub_offline_render(monkeypatch)
    provisioning = []
    monkeypatch.setattr(
        CONFIGURE,
        "provision_app_keys",
        lambda *args, **kwargs: provisioning.append(True) or True,
    )
    monkeypatch.setattr(sys, "argv", ["configure-litellm.py", "--config-only"])

    assert CONFIGURE.main() == 0

    assert provisioning == []
    config = Path.home() / ".local/share/litellm/config.yaml"
    assert config.is_file()
    assert config.read_text(encoding="utf-8").strip()
    rates = Path.home() / ".local/share/litellm/model-rates.json"
    assert json.loads(rates.read_text(encoding="utf-8")) == {"fixture": {"input": 1.0}}


def test_default_path_still_provisions_keys(monkeypatch):
    _stub_offline_render(monkeypatch)
    provisioning = []
    monkeypatch.setattr(
        CONFIGURE,
        "provision_app_keys",
        lambda *args, **kwargs: provisioning.append((args, kwargs)) or True,
    )
    monkeypatch.setattr(sys, "argv", ["configure-litellm.py"])

    assert CONFIGURE.main() == 0

    assert len(provisioning) == 1


def test_non_strict_provisioning_uses_short_timeout(monkeypatch, tmp_path):
    seen = []

    def unreachable(url, method, master_key, payload=None, timeout=30):
        seen.append(timeout)
        raise OSError("unreachable")

    monkeypatch.setattr(CONFIGURE, "_request_json", unreachable)

    assert CONFIGURE._provision_app_keys("master", tmp_path / "service.env") is True
    assert seen == [5]


def test_strict_provisioning_uses_full_timeout(monkeypatch, tmp_path):
    seen = []

    def unreachable(url, method, master_key, payload=None, timeout=30):
        seen.append(timeout)
        raise OSError("unreachable")

    monkeypatch.setattr(CONFIGURE, "_request_json", unreachable)

    assert (
        CONFIGURE._provision_app_keys("master", tmp_path / "service.env", strict=True)
        is False
    )
    assert seen == [30]


def test_key_inventory_passes_the_timeout_to_every_page(monkeypatch):
    seen = []

    def request(url, method, master_key, payload=None, timeout=30):
        seen.append(timeout)
        page = int(url.rsplit("page=", 1)[1])
        return {"keys": [{"key_alias": f"key-{page}"}], "total_pages": 2}

    monkeypatch.setattr(CONFIGURE, "_request_json", request)

    records = CONFIGURE._all_key_records("http://127.0.0.1:4000", "master", timeout=5)

    assert [row["key_alias"] for row in records] == ["key-1", "key-2"]
    assert seen == [5, 5]


def _captured_require_ready(monkeypatch, argv, environ):
    captured = {}
    monkeypatch.setattr(
        CONFIGURE,
        "provision_app_keys",
        lambda *args, **kwargs: captured.update(kwargs) or True,
    )
    monkeypatch.setenv("LITELLM_MASTER_KEY", "master")
    for name, value in environ.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(sys, "argv", ["configure-litellm.py", *argv])
    assert CONFIGURE.main() == 0
    return captured


def test_require_ready_uses_the_configured_port(monkeypatch):
    captured = _captured_require_ready(
        monkeypatch, ["--require-ready"], {"LITELLM_PORT": "4123"}
    )

    assert captured["api_base"] == "http://127.0.0.1:4123"
    assert captured["strict"] is True


def test_require_ready_defaults_an_empty_port(monkeypatch):
    captured = _captured_require_ready(
        monkeypatch, ["--require-ready"], {"LITELLM_PORT": ""}
    )

    assert captured["api_base"] == "http://127.0.0.1:4000"


def test_require_ready_flag_overrides_the_environment(monkeypatch):
    captured = _captured_require_ready(
        monkeypatch, ["--require-ready", "--port", "4999"], {"LITELLM_PORT": "4123"}
    )

    assert captured["api_base"] == "http://127.0.0.1:4999"


def test_port_range_is_validated_before_provisioning(caplog):
    with caplog.at_level("ERROR"):
        assert CONFIGURE.main(["--require-ready", "--port", "0"]) == 1
        assert CONFIGURE.main(["--require-ready", "--port", "70000"]) == 1
    assert "between 1 and 65535" in caplog.text


def test_port_requires_require_ready():
    with pytest.raises(SystemExit) as excinfo:
        CONFIGURE.main(["--port", "4000"])
    assert excinfo.value.code == 2
