"""Paseo daemon refresh tests: pure decisions, no live daemon."""

import importlib.util
from pathlib import Path
import sys

import pytest

SOURCE = Path(__file__).resolve().parents[2] / "configure-paseo-daemon.py"
SPEC = importlib.util.spec_from_file_location("paseo_daemon_under_test", SOURCE)
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)

CURRENT_NODE = Path(sys.executable).resolve()
STALE_NODE = CURRENT_NODE.with_name(CURRENT_NODE.name + ".removed")


def healthy_state():
    return {
        "localDaemon": "running",
        "desktopManaged": False,
        "daemonNode": str(CURRENT_NODE),
        "daemonVersion": "0.19.2",
    }


@pytest.fixture
def cli(monkeypatch):
    monkeypatch.setattr(module.shutil, "which", lambda _: "/bin/paseo")
    monkeypatch.delenv(module.GATE, raising=False)
    return monkeypatch


def run_main(monkeypatch, argv, *, state, node=CURRENT_NODE, cli_version=(0, 19, 2)):
    monkeypatch.setattr(module, "daemon_state", lambda *a, **k: state)
    monkeypatch.setattr(module, "current_node", lambda **k: node)
    monkeypatch.setattr(module, "cli_version", lambda *a, **k: cli_version)
    return module.main(argv)


def test_version_tuple_accepts_cli_and_daemon_forms():
    assert module.version_tuple("0.19.2") == (0, 19, 2)
    assert module.version_tuple("paseo 0.19.2") == (0, 19, 2)
    assert module.version_tuple("v1.2.3\n") == (1, 2, 3)
    assert module.version_tuple("unknown") is None
    assert module.version_tuple(None) is None


def test_healthy_daemon_has_no_stale_reasons():
    reasons = module.stale_reasons(
        healthy_state(),
        node=CURRENT_NODE,
        cli=(0, 19, 2),
        exists=lambda _: True,
    )
    assert reasons == []


def test_missing_daemon_node_binary_is_stale():
    state = healthy_state() | {"daemonNode": str(STALE_NODE)}
    reasons = module.stale_reasons(
        state, node=CURRENT_NODE, cli=(0, 19, 2), exists=lambda _: False
    )
    assert reasons == ["daemon Node binary no longer exists: " + str(STALE_NODE)]


def test_existing_but_older_node_is_stale():
    reasons = module.stale_reasons(
        healthy_state() | {"daemonNode": str(STALE_NODE)},
        node=CURRENT_NODE,
        cli=(0, 19, 2),
        exists=lambda _: True,
    )
    assert len(reasons) == 1
    assert str(STALE_NODE) in reasons[0]
    assert str(CURRENT_NODE) in reasons[0]


def test_lagging_daemon_version_is_stale():
    reasons = module.stale_reasons(
        healthy_state() | {"daemonVersion": "0.19.1"},
        node=CURRENT_NODE,
        cli=(0, 19, 2),
        exists=lambda _: True,
    )
    assert reasons == ["daemon version 0.19.1 does not match CLI 0.19.2"]


def test_unparseable_versions_do_not_invent_a_reason():
    reasons = module.stale_reasons(
        healthy_state() | {"daemonVersion": "unknown"},
        node=CURRENT_NODE,
        cli=(0, 19, 2),
        exists=lambda _: True,
    )
    assert reasons == []


def test_missing_node_report_is_not_a_restart_reason():
    reasons = module.stale_reasons(
        healthy_state() | {"daemonNode": ""},
        node=CURRENT_NODE,
        cli=(0, 19, 2),
        exists=lambda _: True,
    )
    assert reasons == []


def test_check_mode_reports_restart_needed_without_restarting(cli, monkeypatch):
    restarts = []
    monkeypatch.setattr(module, "restart", lambda *a, **k: restarts.append(a) or [])
    result = run_main(
        monkeypatch, [], state=healthy_state() | {"daemonNode": str(STALE_NODE)}
    )
    assert result == 1
    assert restarts == []


def test_check_mode_is_zero_when_daemon_matches(cli, monkeypatch):
    assert run_main(monkeypatch, [], state=healthy_state()) == 0


def test_stopped_daemon_is_never_started(cli, monkeypatch):
    restarts = []
    monkeypatch.setattr(module, "restart", lambda *a, **k: restarts.append(a) or [])
    stopped = healthy_state() | {"localDaemon": "not_ready"}
    assert run_main(monkeypatch, [], state=stopped) == 0
    assert run_main(monkeypatch, ["--apply"], state=stopped) == 1
    assert restarts == []


def test_unreadable_status_is_not_reported_as_healthy(cli, monkeypatch):
    monkeypatch.setattr(module, "daemon_state", lambda *a, **k: None)
    assert module.main([]) == 1


def test_unverifiable_node_identity_fails_without_restarting(cli, monkeypatch):
    restarts = []
    monkeypatch.setenv(module.GATE, "1")
    monkeypatch.setattr(module, "restart", lambda *a, **k: restarts.append(a) or [])
    result = run_main(
        monkeypatch, ["--apply"], state=healthy_state() | {"daemonNode": ""}
    )
    assert result == 1
    assert restarts == []


def test_apply_without_gate_refuses_and_does_not_restart(cli, monkeypatch):
    restarts = []
    monkeypatch.setattr(module, "restart", lambda *a, **k: restarts.append(a) or [])
    result = run_main(
        monkeypatch, ["--apply"], state=healthy_state() | {"daemonVersion": "0.19.1"}
    )
    assert result == 1
    assert restarts == []


def test_apply_restarts_and_verifies(cli, monkeypatch):
    calls = []
    monkeypatch.setenv(module.GATE, "1")
    monkeypatch.setattr(
        module, "restart", lambda *a, **k: calls.append("restart") or ["x -> 0"]
    )
    monkeypatch.setattr(
        module,
        "wait_for_current",
        lambda *a, **k: calls.append("wait") or healthy_state(),
    )
    result = run_main(
        monkeypatch, ["--apply"], state=healthy_state() | {"daemonVersion": "0.19.1"}
    )
    assert result == 0
    assert calls == ["restart", "wait"]


def test_apply_restarts_even_when_the_daemon_is_current(cli, monkeypatch):
    restarts = []
    monkeypatch.setenv(module.GATE, "1")
    monkeypatch.setattr(module, "restart", lambda *a, **k: restarts.append(a) or [])
    monkeypatch.setattr(module, "wait_for_current", lambda *a, **k: healthy_state())
    assert run_main(monkeypatch, ["--apply"], state=healthy_state()) == 0
    assert len(restarts) == 1


def test_apply_fails_when_daemon_does_not_converge(cli, monkeypatch):
    monkeypatch.setenv(module.GATE, "1")
    monkeypatch.setattr(module, "restart", lambda *a, **k: ["kickstart -> 0"])
    monkeypatch.setattr(module, "wait_for_current", lambda *a, **k: None)
    result = run_main(
        monkeypatch, ["--apply"], state=healthy_state() | {"daemonVersion": "0.19.1"}
    )
    assert result == 1


def test_desktop_managed_daemon_is_refused(cli, monkeypatch):
    restarts = []
    monkeypatch.setenv(module.GATE, "1")
    monkeypatch.setattr(module, "restart", lambda *a, **k: restarts.append(a) or [])
    result = run_main(
        monkeypatch,
        ["--apply"],
        state=healthy_state() | {"daemonVersion": "0.19.1", "desktopManaged": True},
    )
    assert result == 1
    assert restarts == []


def test_apply_dry_run_does_not_require_the_gate(cli, monkeypatch):
    restarts = []
    monkeypatch.setattr(module, "restart", lambda *a, **k: restarts.append(a) or [])
    result = run_main(
        monkeypatch,
        ["--apply", "--dry-run"],
        state=healthy_state() | {"daemonVersion": "0.19.1"},
    )
    assert result == 0
    assert restarts == []


def test_abbreviated_flag_is_rejected(cli):
    with pytest.raises(SystemExit) as error:
        module.main(["--ap"])
    assert error.value.code == 2


def test_launchd_label_is_discovered_from_the_managed_wrapper(tmp_path):
    agents = tmp_path / "Library/LaunchAgents"
    agents.mkdir(parents=True)
    (agents / "ai.paseo.daemon.plist").write_text(
        "<string>exec $HOME/.paseo/launchd-daemon.sh</string>"
    )
    (agents / "com.example.other.plist").write_text("<string>other</string>")
    assert module.launchd_label(tmp_path) == "ai.paseo.daemon"


def test_launchd_label_is_none_without_a_paseo_agent(tmp_path):
    assert module.launchd_label(tmp_path) is None


def test_restart_prefers_launchd_and_falls_back_to_native(tmp_path):
    agents = tmp_path / "Library/LaunchAgents"
    agents.mkdir(parents=True)
    (agents / "ai.paseo.daemon.plist").write_text("paseo daemon run")
    seen = []

    def fake_run(argv, **kwargs):
        seen.append(argv)
        return type("Result", (), {"returncode": 1 if argv[0] == "launchctl" else 0})()

    actions = module.restart(
        "/bin/paseo", home=tmp_path, platform="darwin", uid=501, run=fake_run
    )
    assert seen[0] == ["launchctl", "kickstart", "-k", "gui/501/ai.paseo.daemon"]
    assert seen[1] == ["/bin/paseo", "daemon", "restart"]
    assert actions == [
        "kickstart -k gui/501/ai.paseo.daemon -> 1",
        "daemon restart -> 0",
    ]


def test_restart_uses_native_command_without_a_found_supervisor(tmp_path):
    seen = []

    def fake_run(argv, **kwargs):
        seen.append(argv)
        return type("Result", (), {"returncode": 0})()

    module.restart(
        "/bin/paseo", home=tmp_path, platform="darwin", uid=501, run=fake_run
    )
    assert seen == [["/bin/paseo", "daemon", "restart"]]


def test_restart_uses_user_systemd_unit_when_present(tmp_path):
    units = tmp_path / ".config/systemd/user"
    units.mkdir(parents=True)
    (units / "paseo.service").write_text("ExecStart=/bin/paseo daemon run")
    seen = []

    def fake_run(argv, **kwargs):
        seen.append(argv)
        return type("Result", (), {"returncode": 0})()

    module.restart("/bin/paseo", home=tmp_path, platform="linux", uid=501, run=fake_run)
    assert seen == [["systemctl", "--user", "restart", "paseo.service"]]


def test_update_system_checks_before_applying_and_respects_the_gate():
    repo = Path(__file__).resolve().parents[3]
    content = (repo / "scripts/update-system.sh").read_text(encoding="utf-8")
    npm_lane = content.index('run_update "npm globals"')
    check = content.index(
        'paseo_daemon_state="$(python3 "$SCRIPT_DIR/configure-paseo-daemon.py" 2>&1)"'
    )
    apply = content.index(
        'run_update "Paseo daemon" python3 "$SCRIPT_DIR/configure-paseo-daemon.py" --apply'
    )
    assert npm_lane < check < apply
    assert 'elif [[ "${DOTFILES_RUN_PASEO_DAEMON_SETUP:-0}" == "1" ]]; then' in content
    assert 'warned_lanes+=("Paseo daemon")' in content


def test_daemon_targets_follow_the_service_vocabulary():
    repo = Path(__file__).resolve().parents[3]
    content = (repo / "Makefile").read_text(encoding="utf-8")
    assert "paseo-daemon-check: ## Inspect Paseo daemon Node/CLI drift" in content
    assert "paseo-daemon-restart: ## Restart the Paseo daemon" in content
    assert "paseo-daemon-apply" not in content
    services = next(
        line for line in content.splitlines() if line.startswith("services-restart:")
    )
    assert "paseo-daemon-restart" in services
