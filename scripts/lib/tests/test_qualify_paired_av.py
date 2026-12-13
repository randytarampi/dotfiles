"""Hermetic boundary tests for the owner-run paired qualification command."""

import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "qualify-paired-av.py"
SPEC = importlib.util.spec_from_file_location("qualify_paired_av", SCRIPT)
COMMAND = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(COMMAND)


def test_dry_run_is_network_free(monkeypatch):
    calls = []
    monkeypatch.setattr(COMMAND, "local_endpoint_for", lambda *a: calls.append(1))
    monkeypatch.setattr(
        COMMAND.media_probe, "engine_identity", lambda *a: calls.append(1)
    )
    assert COMMAND.main(["--dry-run", "--model", "paired"]) == 0
    assert calls == []


def test_refuses_without_current_unary_evidence(monkeypatch):
    monkeypatch.setattr(
        COMMAND,
        "local_endpoint_for",
        lambda *a: ("http://127.0.0.1:11427/v1", "OMLX_API_KEY"),
    )
    monkeypatch.setattr(COMMAND.media_probe, "is_loopback", lambda _url: True)
    monkeypatch.setattr(
        COMMAND.media_probe,
        "engine_identity",
        lambda *a, **k: {"identity_complete": True},
    )
    monkeypatch.setattr(COMMAND.paired_av, "unary_ready", lambda *a, **k: None)
    called = []
    monkeypatch.setattr(COMMAND.paired_av, "qualify", lambda *a, **k: called.append(1))

    assert COMMAND.main(["--model", "paired"]) == 1
    assert called == []


def test_refuses_when_unary_identity_changed(monkeypatch):
    monkeypatch.setattr(
        COMMAND,
        "local_endpoint_for",
        lambda *a: ("http://127.0.0.1:11427/v1", "OMLX_API_KEY"),
    )
    monkeypatch.setattr(COMMAND.media_probe, "is_loopback", lambda _url: True)
    monkeypatch.setattr(
        COMMAND.media_probe,
        "engine_identity",
        lambda *a, **k: {"identity_complete": True},
    )
    monkeypatch.setattr(
        COMMAND.paired_av,
        "unary_ready",
        lambda *a, **k: {"identity_complete": True, "engine": "old"},
    )
    called = []
    monkeypatch.setattr(COMMAND.paired_av, "qualify", lambda *a, **k: called.append(1))

    assert COMMAND.main(["--model", "paired"]) == 1
    assert called == []


def test_cli_passes_the_engine_key_reference(monkeypatch):
    monkeypatch.setattr(
        COMMAND,
        "local_endpoint_for",
        lambda *a: ("http://127.0.0.1:11427/v1", "OMLX_API_KEY"),
    )
    monkeypatch.setattr(COMMAND.media_probe, "is_loopback", lambda _url: True)
    identity = {"identity_complete": True}
    calls = []
    monkeypatch.setattr(
        COMMAND.media_probe,
        "engine_identity",
        lambda *a, **k: calls.append(k) or identity,
    )
    monkeypatch.setattr(COMMAND.paired_av, "unary_ready", lambda *a, **k: identity)
    monkeypatch.setattr(
        COMMAND.paired_av,
        "qualify",
        lambda *a, **k: calls.append(k)
        or {
            "passed": False,
            "requests": 24,
            "failures": [],
            "controls": {},
        },
    )

    assert COMMAND.main(["--model", "m"]) == 0
    assert calls and all(item.get("api_key_env") == "OMLX_API_KEY" for item in calls)


def test_no_backup_flag_skips_the_snapshot(monkeypatch):
    monkeypatch.setattr(
        COMMAND,
        "local_endpoint_for",
        lambda *a: ("http://127.0.0.1:11427/v1", "OMLX_API_KEY"),
    )
    monkeypatch.setattr(COMMAND.media_probe, "is_loopback", lambda _url: True)
    identity = {"identity_complete": True}
    monkeypatch.setattr(
        COMMAND.media_probe, "engine_identity", lambda *a, **k: identity
    )
    monkeypatch.setattr(COMMAND.paired_av, "unary_ready", lambda *a, **k: identity)
    monkeypatch.setattr(
        COMMAND.paired_av,
        "qualify",
        lambda *a, **k: {
            "passed": True,
            "requests": 24,
            "failures": [],
            "controls": {},
        },
    )
    calls = []
    monkeypatch.setattr(COMMAND.paired_av, "backup", lambda *a: calls.append(1))
    monkeypatch.setattr(COMMAND.paired_av, "record", lambda *a, **k: True)

    assert COMMAND.main(["--model", "m", "--apply", "--no-backup"]) == 0
    assert calls == []
