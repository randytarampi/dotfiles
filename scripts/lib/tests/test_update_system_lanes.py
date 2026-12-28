"""Source contract for the gated update-system lanes."""

from pathlib import Path
import json
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "scripts/update-system.sh"
PLANNOTATOR = ROOT / "scripts/update-plannotator.sh"


def content():
    return SCRIPT.read_text(encoding="utf-8")


def test_new_lanes_are_gated_and_invoked():
    text = content()
    assert (
        'run_update "Plannotator" bash "$SCRIPT_DIR/update-plannotator.sh" --strict'
        in text
    )
    assert 'if python3 "$SCRIPT_DIR/install-paseo-plugins.py" --apply; then' in text
    assert (
        'if ! python3 "$SCRIPT_DIR/configure-paseo-daemon.py" >/dev/null 2>&1; then'
        in text
    )
    # The read-only check is ungated; applying updates stays behind the gate,
    # because a candidate build runs before Paseo checks `enabled`.
    assert 'run_update "Paseo plugin check" paseo plugin update --all --check' in text
    assert 'run_update "Paseo plugin updates" paseo plugin update --all --yes' in text
    assert 'if [[ "${DOTFILES_RUN_PASEO_PLUGINS_SETUP:-0}" == "1" ]]; then' in text
    assert "paseo_daemon_state" in text
    assert "paseo_stale_agent_paths" in text
    assert (
        'run_update "skills" python3 "$SCRIPT_DIR/configure-skills.py" --update' in text
    )
    for gate in (
        "DOTFILES_RUN_PLANNOTATOR_SETUP",
        "DOTFILES_RUN_PASEO_PLUGINS_SETUP",
        "DOTFILES_RUN_SKILLS_SETUP",
    ):
        assert gate in text


def test_lane_order_follows_prerequisites():
    text = content()
    npm = text.index('run_update "npm globals"')
    daemon = text.index('run_update "Paseo daemon"')
    plugins = text.index(
        'if python3 "$SCRIPT_DIR/install-paseo-plugins.py" --apply; then'
    )
    opencode = text.index('ran_lanes+=("opencode plugins")')
    skills = text.index('run_update "skills"')
    assert npm < daemon < plugins
    assert opencode < skills


def test_dry_run_lists_the_new_lanes():
    line = next(line for line in content().splitlines() if "DRY RUN" in line)
    for lane in (
        "Plannotator",
        "Paseo plugin updates",
        "Paseo plugin check",
        "uvx MCP cache",
        "skills",
    ):
        assert lane in line


def test_plannotator_strict_mode_reports_update_failure(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    gh.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    env = {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "HOME": str(home),
        "DOTFILES_RUN_PLANNOTATOR_SETUP": "1",
    }
    strict = subprocess.run(
        ["bash", str(PLANNOTATOR), "--strict"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert strict.returncode == 1, strict.stderr
    loose = subprocess.run(
        ["bash", str(PLANNOTATOR)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert loose.returncode == 0, loose.stderr


def _run_isolated_paseo_lane(
    reconcile_code=0,
    daemon_code=0,
    gate="1",
    running=0,
    stale=0,
    update_code=0,
    scan_code=0,
):
    """Execute the actual shell lane with inert commands; no host services."""
    text = content()
    start = text.index("# `paseo plugin update` prepares")
    end = text.index('if [[ "' + "$" + '{DOTFILES_RUN_PLANNOTATOR_SETUP:-0}"', start)
    lane = text[start:end]
    harness = (
        """
set -euo pipefail
DOTFILES_RUN_PASEO_PLUGINS_SETUP="$GATE"
SCRIPT_DIR=/unused
failures=0
warnings=0
ran_lanes=()
skipped_lanes=()
failed_lanes=()
warned_lanes=()
warn() { printf 'WARN %s\\n' "$*"; }
info() { printf 'INFO %s\\n' "$*"; }
python3() {
  case "$1" in
    */configure-paseo-daemon.py) return "$DAEMON_CHECK_CODE" ;;
    */install-paseo-plugins.py) printf 'RECONCILE_CALLED\\n'; return "$RECONCILE_CODE" ;;
  esac
  return 0
}
paseo_daemon_state() { return "$RUNNING"; }
paseo_stale_agent_paths() {
  if [ "$SCAN_CODE" != 0 ]; then
    printf 'scan failed\\n'
    return 1
  fi
  if [ "$STALE" = 1 ]; then
    printf '1 Paseo agent record(s) pin a removed Homebrew Node path; repair offline\\n'
  fi
  return 0
}
paseo() { printf 'PASEO %s\\n' "$*"; return "$UPDATE_CODE"; }
run_update() {
  local lane="$1"
  shift
  if "$@"; then
    ran_lanes+=("$lane")
  else
    failures=$((failures + 1))
    failed_lanes+=("$lane")
  fi
}
"""
        + lane
        + """
printf 'RESULT failures=%s warnings=%s\\n' "$failures" "$warnings"
printf 'RESULT skipped=%s\\n' "${skipped_lanes[*]-}"
printf 'RESULT warned=%s\\n' "${warned_lanes[*]-}"
"""
    )
    return subprocess.run(
        ["bash", "-c", harness],
        env={
            "PATH": "/usr/bin:/bin",
            "GATE": gate,
            "RECONCILE_CODE": str(reconcile_code),
            "DAEMON_CHECK_CODE": str(daemon_code),
            "RUNNING": str(running),
            "STALE": str(stale),
            "UPDATE_CODE": str(update_code),
            "SCAN_CODE": str(scan_code),
        },
        capture_output=True,
        text=True,
        check=False,
    )


def test_plugin_check_runs_without_the_reconcile_gate():
    result = _run_isolated_paseo_lane(gate="0")
    assert result.returncode == 0, result.stderr
    assert "PASEO plugin update --all --check" in result.stdout
    assert "PASEO plugin update --all --yes" not in result.stdout
    assert "RESULT failures=0" in result.stdout
    assert "RESULT skipped=Paseo plugins" in result.stdout


def test_plugin_update_requires_the_gate_and_runs_after_reconcile():
    result = _run_isolated_paseo_lane(gate="1")
    assert result.returncode == 0, result.stderr
    assert "RECONCILE_CALLED" in result.stdout
    assert "PASEO plugin update --all --yes" in result.stdout
    assert result.stdout.index("RECONCILE_CALLED") < result.stdout.index(
        "PASEO plugin update --all --yes"
    )


def test_reconcile_failure_reports_without_applying_updates():
    result = _run_isolated_paseo_lane(reconcile_code=1, gate="1")
    assert "PASEO plugin update --all --yes" not in result.stdout
    assert "RESULT failures=1" in result.stdout
    assert "RESULT skipped=Paseo plugin updates" in result.stdout


def test_stateful_lanes_skip_when_daemon_is_not_current():
    result = _run_isolated_paseo_lane(daemon_code=1)
    assert "PASEO plugin update" not in result.stdout
    assert (
        "RESULT skipped=Paseo plugin check Paseo plugin updates Paseo plugins"
        in result.stdout
    )
    assert "failures=0 warnings=1" in result.stdout


def test_stateful_lanes_skip_when_daemon_is_stopped():
    result = _run_isolated_paseo_lane(running=1)
    assert "PASEO plugin update" not in result.stdout
    assert (
        "RESULT skipped=Paseo plugin check Paseo plugin updates Paseo plugins"
        in result.stdout
    )


def test_stale_agent_paths_are_reported_as_a_warning():
    result = _run_isolated_paseo_lane(stale=1, gate="0")
    assert "PASEO plugin update --all --check" in result.stdout
    assert "RESULT warned=Paseo agent paths" in result.stdout
    assert "failures=0 warnings=1" in result.stdout


def test_agent_record_scan_failure_is_a_warning_not_a_pass():
    result = _run_isolated_paseo_lane(scan_code=1, gate="0")
    assert "RESULT warned=Paseo agent paths" in result.stdout
    assert "RESULT failures=0" in result.stdout


def test_daemon_state_helper_never_reads_malformed_status_as_stopped(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    paseo = bin_dir / "paseo"
    paseo.write_text(
        "#!/bin/sh\nprintf '%s\\n' '{\"localDaemon\": [\"running\"]}'\n",
        encoding="utf-8",
    )
    paseo.chmod(0o755)
    lane = subprocess.run(
        [
            "bash",
            "-c",
            'eval "$(sed -n \'/^paseo_daemon_state()/,/^}/p\' "$1")"; paseo_daemon_state',
            "state",
            str(SCRIPT),
        ],
        env={"PATH": f"{bin_dir}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert lane.returncode == 2, (lane.returncode, lane.stdout, lane.stderr)


def test_agent_record_scan_detects_both_locations_and_never_writes(tmp_path):
    """Detection is behavioural: both documented locations, no writes."""
    home = tmp_path / "paseo"
    agents = home / "agents" / "project"
    agents.mkdir(parents=True)
    dead = "/opt/homebrew/Cellar/node/26.15.1_2/bin/node"
    config_record = agents / "config.json"
    metadata_record = agents / "metadata.json"
    unrelated = agents / "unrelated.json"
    malformed = agents / "malformed.json"
    both_record = agents / "both.json"
    config_record.write_text(
        json.dumps({"config": {"mcpServers": {"x": {"command": dead}}}}),
        encoding="utf-8",
    )
    metadata_record.write_text(
        json.dumps(
            {"persistence": {"metadata": {"mcpServers": {"y": {"command": dead}}}}}
        ),
        encoding="utf-8",
    )
    both_record.write_text(
        json.dumps(
            {
                "config": {"mcpServers": {"x": {"command": dead}}},
                "persistence": {"metadata": {"mcpServers": {"x": {"command": dead}}}},
            }
        ),
        encoding="utf-8",
    )
    unrelated.write_text(
        json.dumps({"command": dead, "config": {"mcpServers": {}}}), encoding="utf-8"
    )
    malformed.write_text(json.dumps({"persistence": "not-an-object"}), encoding="utf-8")
    before = {
        path: (path.read_bytes(), path.stat().st_mtime_ns)
        for path in (config_record, metadata_record, both_record, unrelated, malformed)
    }
    lane = subprocess.run(
        [
            "bash",
            "-c",
            'eval "$(sed -n \'/^paseo_stale_agent_paths()/,/^}/p\' "$1")"; '
            "paseo_stale_agent_paths",
            "scan",
            str(SCRIPT),
        ],
        env={"PATH": "/usr/bin:/bin", "PASEO_HOME": str(home)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert lane.returncode == 0, lane.stderr
    assert "3 Paseo agent record(s) pin a removed Homebrew Node path" in lane.stdout
    for name in ("config.json", "metadata.json", "both.json"):
        assert name in lane.stdout
    assert "unrelated.json" not in lane.stdout
    for path, snapshot in before.items():
        assert (path.read_bytes(), path.stat().st_mtime_ns) == snapshot, path


def _run_uvx_cache_lane(
    tmp_path, uvx_exit=0, gate="1", args=None, output=None, stderr_text=""
):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "configs" / "mcp").mkdir(parents=True)
    entry = {
        "name": "basic-memory",
        "type": "command",
        "command": "uvx",
        "args": args
        or [
            "--prerelease=allow",
            "--from",
            "basic-memory==1.1.0",
            "basic-memory",
            "mcp",
        ],
        "env": {"UV_OFFLINE": "1", "BASIC_MEMORY_NO_PROMOS": "1"},
    }
    (repo / "configs" / "mcp" / "basic-memory.json").write_text(
        json.dumps(entry), encoding="utf-8"
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "calls"
    stdout_file = tmp_path / "stdout"
    stderr_file = tmp_path / "stderr"
    stdout_file.write_text(
        output if output is not None else "Basic Memory version: 1.1.0\n",
        encoding="utf-8",
    )
    stderr_file.write_text(stderr_text, encoding="utf-8")
    uvx = bin_dir / "uvx"
    uvx.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "$*" >> "{calls}"\n'
        f'printf "UV_OFFLINE=%s\\n" "${{UV_OFFLINE:-unset}}" >> "{calls}"\n'
        f'printf "NO_PROMOS=%s\\n" "${{BASIC_MEMORY_NO_PROMOS:-unset}}" >> "{calls}"\n'
        f'cat "{stdout_file}"\n'
        f'cat "{stderr_file}" 1>&2\n'
        f"exit {uvx_exit}\n",
        encoding="utf-8",
    )
    uvx.chmod(0o755)
    text = content()
    start = text.index("# shellcheck disable=SC2329\nwarm_uvx_mcp_caches()")
    end = text.index("if command -v pipx >/dev/null 2>&1; then", start)
    lane = text[start:end]
    harness = (
        """
set -euo pipefail
DOTFILES_RUN_MCP_SETUP="$GATE"
SCRIPT_DIR="$REPO/scripts"
failures=0
warnings=0
ran_lanes=()
skipped_lanes=()
failed_lanes=()
warned_lanes=()
warn() { printf 'WARN %s\\n' "$*"; }
info() { printf 'INFO %s\\n' "$*"; }
"""
        + lane
        + """
printf 'RESULT ran=%s\\n' "${ran_lanes[*]-}"
printf 'RESULT skipped=%s\\n' "${skipped_lanes[*]-}"
printf 'RESULT warned=%s\\n' "${warned_lanes[*]-}"
"""
    )
    result = subprocess.run(
        ["bash", "-c", harness],
        env={
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "GATE": gate,
            "REPO": str(repo),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    recorded = calls.read_text().splitlines() if calls.exists() else []
    return result, recorded


def test_uvx_probe_runs_the_audited_argv_without_uv_offline(tmp_path):
    result, recorded = _run_uvx_cache_lane(tmp_path / "on")
    assert result.returncode == 0, result.stderr
    assert recorded[:1] == [
        "--prerelease=allow --from basic-memory==1.1.0 basic-memory --version"
    ]
    assert "UV_OFFLINE=unset" in recorded
    assert "NO_PROMOS=1" in recorded
    assert "INFO uvx MCP cache warmed: basic-memory==1.1.0" in result.stdout


def test_uvx_probe_does_not_run_when_the_gate_is_off(tmp_path):
    result, recorded = _run_uvx_cache_lane(tmp_path / "off", gate="0")
    assert recorded == []
    assert "RESULT skipped=uvx MCP cache" in result.stdout


def test_uvx_probe_refuses_an_unexpected_binary_token(tmp_path):
    result, recorded = _run_uvx_cache_lane(
        tmp_path,
        args=[
            "--prerelease=allow",
            "--from",
            "basic-memory==1.1.0",
            "--python=3.13",
            "mcp",
        ],
    )
    assert recorded == []
    assert "not the audited uvx shape" in result.stdout + result.stderr
    assert "RESULT warned=uvx MCP cache" in result.stdout


@pytest.mark.parametrize(
    "output",
    [
        "uvx 0.14.0\\n",
        "Basic Memory version: 1.1.00\\n",
        "Basic Memory version: 9.9.9\\nPin requested: 1.1.0\\n",
    ],
)
def test_uvx_probe_rejects_any_other_version_line(tmp_path, output):
    result, recorded = _run_uvx_cache_lane(tmp_path, output=output)
    assert recorded  # the probe ran
    assert "offline startup was not verified" in result.stdout + result.stderr
    assert "RESULT warned=uvx MCP cache" in result.stdout


def test_uvx_probe_accepts_stdout_without_trailing_newline(tmp_path):
    result, recorded = _run_uvx_cache_lane(
        tmp_path,
        output="Basic Memory version: 1.1.0",
        stderr_text="note: cache revalidated\n",
    )
    assert recorded
    assert "INFO uvx MCP cache warmed: basic-memory==1.1.0" in result.stdout
    assert "RESULT warned=\n" in result.stdout


def test_uvx_probe_failure_warns_without_failing_the_run(tmp_path):
    result, _ = _run_uvx_cache_lane(tmp_path, uvx_exit=1)
    assert result.returncode == 0, result.stderr
    assert "RESULT warned=uvx MCP cache" in result.stdout


def test_plannotator_strict_mode_requires_installed_version_readback(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in {
        "gh": "#!/bin/sh\nprintf 'v0.29.1\\n'\n",
        "curl": "#!/bin/sh\nprintf '#!/bin/sh\\nexit 0\\n'\n",
        "plannotator": "#!/bin/sh\nprintf 'plannotator 0.29.0\\n'\n",
    }.items():
        executable = bin_dir / name
        executable.write_text(body, encoding="utf-8")
        executable.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    env = {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "HOME": str(home),
        "DOTFILES_RUN_PLANNOTATOR_SETUP": "1",
    }
    strict = subprocess.run(
        ["bash", str(PLANNOTATOR), "--strict"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert strict.returncode == 1, strict.stdout + strict.stderr
    assert "still reports" in strict.stdout + strict.stderr
