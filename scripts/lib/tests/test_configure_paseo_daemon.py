"""Paseo daemon refresh tests: pure decisions, no live daemon."""

import importlib.util
import plistlib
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
        "pid": 100,
        "startedAt": "before",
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
    assert result == 2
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
    (agents / "anything.plist").write_bytes(
        plistlib.dumps(
            {
                "Label": "ai.paseo.daemon",
                "ProgramArguments": ["sh", "-c", "exec $HOME/.paseo/launchd-daemon.sh"],
            }
        )
    )
    (agents / "com.example.other.plist").write_bytes(
        plistlib.dumps({"Label": "other", "ProgramArguments": ["/usr/bin/true"]})
    )
    assert module.launchd_label(tmp_path) == "ai.paseo.daemon"


def test_launchd_label_is_none_without_a_paseo_agent(tmp_path):
    assert module.launchd_label(tmp_path) is None


def test_launchd_label_skips_malformed_plists(tmp_path):
    agents = tmp_path / "Library/LaunchAgents"
    agents.mkdir(parents=True)
    (agents / "com.opencode.web.plist").write_text(
        "<plist><string>a && b</string></plist>"
    )
    assert module.launchd_label(tmp_path) is None
    (agents / "ai.paseo.daemon.plist").write_bytes(
        plistlib.dumps(
            {"Label": "ai.paseo.daemon", "ProgramArguments": ["paseo", "daemon run"]}
        )
    )
    assert module.launchd_label(tmp_path) == "ai.paseo.daemon"


def test_restart_prefers_launchd_and_falls_back_to_native(tmp_path):
    agents = tmp_path / "Library/LaunchAgents"
    agents.mkdir(parents=True)
    (agents / "ai.paseo.daemon.plist").write_bytes(
        plistlib.dumps(
            {"Label": "ai.paseo.daemon", "ProgramArguments": ["paseo", "daemon run"]}
        )
    )
    seen = []

    def fake_run(argv, **kwargs):
        seen.append(argv)
        return type("Result", (), {"returncode": 1 if argv[0] == "launchctl" else 0})()

    with pytest.raises(ValueError, match="exit 1"):
        module.restart(
            "/bin/paseo", home=tmp_path, platform="darwin", uid=501, run=fake_run
        )
    assert seen == [["launchctl", "kickstart", "-k", "gui/501/ai.paseo.daemon"]]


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
    assert (
        'if [[ "$paseo_daemon_code" == "2" && "${DOTFILES_RUN_PASEO_DAEMON_SETUP:-0}" == "1" ]]; then'
        in content
    )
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


def test_expected_node_uses_cli_shebang_not_hardcoded_homebrew(cli, tmp_path):
    executable = tmp_path / "paseo"
    executable.write_text("#!/usr/bin/env node\nconsole.log('paseo')\n")
    node = tmp_path / "node"
    node.write_text("")
    expected = module.current_node(
        paseo=str(executable),
        which=lambda command: str(node),
        exists=lambda path: Path(path).exists(),
    )
    assert expected == node.resolve()
    executable.write_text("#!/bin/sh\nexec some-custom-wrapper\n")
    assert module.current_node(paseo=str(executable)) is None


@pytest.mark.parametrize("value", [None, "", "bad"])
def test_missing_or_unparseable_daemon_version_is_unknown(value):
    state = healthy_state() | {"daemonVersion": value}
    status, _ = module.classify_state(
        state,
        node=CURRENT_NODE,
        cli=(0, 19, 2),
    )
    assert status == "unknown"


def test_missing_cli_version_and_node_are_unknown(cli, monkeypatch):
    state = healthy_state()
    assert module.classify_state(state, node=None, cli=(0, 19, 2))[0] == "unknown"
    assert module.classify_state(state, node=CURRENT_NODE, cli=None)[0] == "unknown"
    assert run_main(monkeypatch, [], state=state, node=None) == 1
    assert run_main(monkeypatch, [], state=state, cli_version=None) == 1


def test_desktop_managed_check_is_unknown(cli, monkeypatch):
    state = healthy_state() | {"desktopManaged": True}
    assert run_main(monkeypatch, [], state=state) == 1


def test_supervisor_lookup_refuses_multiple_matching_units(tmp_path):
    agents = tmp_path / "Library/LaunchAgents"
    agents.mkdir(parents=True)
    for name in ("first", "second"):
        (agents / f"{name}.plist").write_bytes(
            plistlib.dumps({"Label": name, "ProgramArguments": ["paseo", "daemon run"]})
        )
    with pytest.raises(ValueError, match="multiple"):
        module.launchd_label(tmp_path)


def test_restart_refuses_all_nonzero_results(tmp_path):
    def failed(argv, **kwargs):
        return type("Result", (), {"returncode": 1})()

    with pytest.raises(ValueError, match="exit 1"):
        module.restart("/bin/paseo", home=tmp_path, platform="linux", run=failed)


def test_freshness_requires_changed_supervisor_or_worker_identity():
    state = healthy_state()
    assert not module.fresh_instance(state, state.copy())
    assert module.fresh_instance(state, state | {"pid": 101})
    assert not module.fresh_instance(state, state | {"workerPid": 102})
    assert not module.fresh_instance({}, state)


def test_native_windows_import_and_restart_refusal(tmp_path):
    # The module has already imported on Linux/macOS; this exercises the
    # cross-platform branch without calling unavailable os.getuid().
    with pytest.raises(ValueError, match="unsupported"):
        module.restart("/bin/paseo", home=tmp_path, platform="win32")


def test_main_uses_os_home_for_supervisor_not_paseo_data(cli, monkeypatch, tmp_path):
    observed = []
    monkeypatch.setenv(module.GATE, "1")
    monkeypatch.setenv("PASEO_HOME", "/unrelated/paseo-data")
    monkeypatch.setattr(module.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(
        module, "restart", lambda *a, **k: observed.append(k["home"]) or ["ok"]
    )
    monkeypatch.setattr(
        module,
        "wait_for_current",
        lambda *a, **k: healthy_state() | {"pid": 101},
    )
    assert run_main(monkeypatch, ["--apply"], state=healthy_state()) == 0
    assert observed == [tmp_path]


def test_wait_requires_a_fresh_identity_even_when_versions_match(monkeypatch):
    before = healthy_state()
    monkeypatch.setattr(module, "daemon_state", lambda *a, **k: before)
    assert (
        module.wait_for_current(
            "/bin/paseo",
            node=CURRENT_NODE,
            cli=(0, 19, 2),
            before=before,
            attempts=1,
            interval=0,
            sleep=lambda _: None,
        )
        is None
    )
    changed = before | {"pid": 101}
    monkeypatch.setattr(module, "daemon_state", lambda *a, **k: changed)
    assert (
        module.wait_for_current(
            "/bin/paseo",
            node=CURRENT_NODE,
            cli=(0, 19, 2),
            before=before,
            attempts=1,
            interval=0,
            sleep=lambda _: None,
        )["pid"]
        == 101
    )


def test_failed_restart_cannot_report_applied(cli, monkeypatch):
    monkeypatch.setenv(module.GATE, "1")

    def fail_restart(*args, **kwargs):
        raise ValueError("restart command returned exit 1")

    monkeypatch.setattr(module, "restart", fail_restart)
    monkeypatch.setattr(
        module, "wait_for_current", lambda *a, **k: pytest.fail("must not poll")
    )
    assert run_main(monkeypatch, ["--apply"], state=healthy_state()) == 1


def test_status_declares_cli_node_without_guessing_another_install(tmp_path):
    cli_node = tmp_path / "node"
    cli_node.write_text("")
    assert module.current_node(state={"cliNode": str(cli_node)}) == cli_node.resolve()
    assert module.current_node(state={"cliNode": str(tmp_path / "absent")}) is None
