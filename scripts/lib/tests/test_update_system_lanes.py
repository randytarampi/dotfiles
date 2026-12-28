"""Source contract for the gated update-system lanes."""

from pathlib import Path
import json
import subprocess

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
    # Plugin updates are non-destructive and ungated; reconciliation stays gated.
    assert 'run_update "Paseo plugin updates" paseo plugin update --all --yes' in text
    assert 'if [[ "${DOTFILES_RUN_PASEO_PLUGINS_SETUP:-0}" == "1" ]]; then' in text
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
    for lane in ("Plannotator", "Paseo plugin updates", "uvx MCP cache", "skills"):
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


def _run_isolated_paseo_lane(reconcile_code, daemon_code=0, gate="1", repair_code=0):
    """Execute the actual shell lane with inert commands; no host services."""
    text = content()
    start = text.index("# Plugin updates are non-destructive")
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
paseo() { printf 'PASEO_UPDATE_CALLED\\n'; }
repair_paseo_agent_node_paths() {
  if [ "$REPAIR_CODE" != 0 ]; then
    printf 'repair exploded\\n'
    return 1
  fi
  return 0
}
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
printf 'RESULT failures=%s\\n' "$failures"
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
            "REPAIR_CODE": str(repair_code),
        },
        capture_output=True,
        text=True,
        check=False,
    )


def test_plugin_update_runs_without_the_reconcile_gate():
    result = _run_isolated_paseo_lane(0, gate="0")
    assert result.returncode == 0, result.stderr
    assert "PASEO_UPDATE_CALLED" in result.stdout
    assert "RECONCILE_CALLED" not in result.stdout
    assert "RESULT failures=0" in result.stdout
    assert "RESULT skipped=Paseo plugins" in result.stdout


def test_plugin_reconcile_runs_only_with_the_gate():
    result = _run_isolated_paseo_lane(0, gate="1")
    assert result.returncode == 0, result.stderr
    assert "RECONCILE_CALLED" in result.stdout
    assert "RESULT failures=0" in result.stdout
    assert "RESULT skipped=\n" in result.stdout


def test_reconcile_failure_is_reported_without_blocking_updates():
    result = _run_isolated_paseo_lane(1, gate="1")
    assert result.returncode == 0, result.stderr
    assert "PASEO_UPDATE_CALLED" in result.stdout
    assert "RESULT failures=1" in result.stdout


def test_plugin_update_skipped_when_daemon_state_is_unverified():
    for daemon_code in (1, 2):
        result = _run_isolated_paseo_lane(0, daemon_code=daemon_code)
        assert result.returncode == 0, result.stderr
        assert "PASEO_UPDATE_CALLED" not in result.stdout
        assert "RESULT skipped=Paseo plugin updates Paseo plugins" in result.stdout


def test_agent_node_path_repair_failure_warns_without_blocking_updates():
    result = _run_isolated_paseo_lane(0, gate="0", repair_code=1)
    assert result.returncode == 0, result.stderr
    assert "PASEO_UPDATE_CALLED" in result.stdout
    assert "RESULT warned=Paseo agent node paths" in result.stdout


def test_agent_node_path_repair_rewrites_only_dead_cellar_paths(tmp_path):
    """The repair rewrites a removed Cellar command path to its stable opt path."""
    prefix = tmp_path / "brew"
    dead = prefix / "Cellar" / "node" / "26.15.1_2" / "bin" / "node"
    stable = prefix / "opt" / "node" / "bin" / "node"
    stable.parent.mkdir(parents=True)
    stable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    agents = tmp_path / "paseo" / "agents" / "project"
    agents.mkdir(parents=True)
    broken = agents / "stale.json"
    healthy = agents / "healthy.json"
    broken.write_text(
        '{"config": {"mcpServers": {"x": {"command": "%s"}}}}' % dead, encoding="utf-8"
    )
    healthy.write_text(
        '{"config": {"mcpServers": {"x": {"command": "%s"}}}}' % stable,
        encoding="utf-8",
    )
    lane = subprocess.run(
        [
            "bash",
            "-c",
            'eval "$(sed -n \'/^repair_paseo_agent_node_paths()/,/^}/p\' "$1")"; '
            "repair_paseo_agent_node_paths",
            "repair",
            str(SCRIPT),
        ],
        env={
            "PATH": "/usr/bin:/bin",
            "PASEO_HOME": str(tmp_path / "paseo"),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert lane.returncode == 0, lane.stderr
    assert "Repaired stale Node paths in 1 Paseo agent record(s)" in lane.stdout
    rewritten = broken.read_text(encoding="utf-8")
    assert str(dead) not in rewritten
    assert str(stable) in rewritten
    assert healthy.read_text(encoding="utf-8") == (
        '{"config": {"mcpServers": {"x": {"command": "%s"}}}}' % stable
    )


def _run_uvx_cache_lane(tmp_path, uvx_exit, gate="1"):
    """Execute the real uvx cache lane against a temporary config tree."""
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "configs" / "mcp").mkdir(parents=True)
    (repo / "configs" / "mcp" / "basic-memory.json").write_text(
        json.dumps(
            {
                "name": "basic-memory",
                "type": "command",
                "command": "uvx",
                "args": [
                    "--prerelease=allow",
                    "--from",
                    "basic-memory==1.0.0",
                    "basic-memory",
                    "mcp",
                ],
            }
        ),
        encoding="utf-8",
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    uvx = bin_dir / "uvx"
    uvx.write_text(
        "#!/bin/sh\nprintf 'Basic Memory version: 1.0.0\\n'\nexit %d\n" % uvx_exit,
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
    return subprocess.run(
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


def test_uvx_mcp_cache_runs_only_with_the_mcp_gate(tmp_path):
    gated_off = _run_uvx_cache_lane(tmp_path / "off", 0, gate="0")
    assert "uvx MCP cache warmed" not in gated_off.stdout
    assert "RESULT skipped=uvx MCP cache" in gated_off.stdout

    warmed = _run_uvx_cache_lane(tmp_path / "on", 0)
    assert warmed.returncode == 0, warmed.stderr
    assert "INFO uvx MCP cache warmed: basic-memory==1.0.0" in warmed.stdout
    assert "RESULT ran=uvx MCP cache" in warmed.stdout


def test_uvx_mcp_probe_failure_warns_without_failing_the_run(tmp_path):
    result = _run_uvx_cache_lane(tmp_path, 1)
    assert result.returncode == 0, result.stderr
    assert "offline start will fail" in result.stdout + result.stderr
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
