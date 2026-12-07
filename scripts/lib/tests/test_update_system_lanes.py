"""Source contract for the gated update-system lanes."""

from pathlib import Path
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
    assert 'elif python3 "$SCRIPT_DIR/install-paseo-plugins.py" --apply; then' in text
    assert (
        'if ! python3 "$SCRIPT_DIR/configure-paseo-daemon.py" >/dev/null 2>&1; then'
        in text
    )
    assert 'run_update "Paseo plugin updates" paseo plugin update --all --yes' in text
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
        'elif python3 "$SCRIPT_DIR/install-paseo-plugins.py" --apply; then'
    )
    opencode = text.index('ran_lanes+=("opencode plugins")')
    skills = text.index('run_update "skills"')
    assert npm < daemon < plugins
    assert opencode < skills


def test_dry_run_lists_the_new_lanes():
    line = next(line for line in content().splitlines() if "DRY RUN" in line)
    for lane in ("Plannotator", "Paseo plugins", "skills"):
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


def _run_isolated_paseo_lane(reconcile_code, daemon_code=0):
    """Execute the actual shell lane with inert commands; no host services."""
    text = content()
    start = text.index('if [[ "' + "$" + '{DOTFILES_RUN_PASEO_PLUGINS_SETUP:-0}"')
    end = text.index('if [[ "' + "$" + '{DOTFILES_RUN_PLANNOTATOR_SETUP:-0}"', start)
    lane = text[start:end]
    harness = (
        """
set -euo pipefail
DOTFILES_RUN_PASEO_PLUGINS_SETUP=1
SCRIPT_DIR=/unused
failures=0
ran_lanes=()
skipped_lanes=()
failed_lanes=()
warned_lanes=()
warn() { :; }
python3() {
  case "$1" in
    */configure-paseo-daemon.py) return "$DAEMON_CHECK_CODE" ;;
    *) return "$RECONCILE_CODE" ;;
  esac
}
paseo() { printf 'PASEO_UPDATE_CALLED\n'; }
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
printf 'RESULT failures=%s skipped=%s\n' "$failures" "${skipped_lanes[*]-}"
"""
    )
    return subprocess.run(
        ["bash", "-c", harness],
        env={
            "PATH": "/usr/bin:/bin",
            "RECONCILE_CODE": str(reconcile_code),
            "DAEMON_CHECK_CODE": str(daemon_code),
        },
        capture_output=True,
        text=True,
        check=False,
    )


def test_plugin_update_skipped_after_reconcile_failure():
    result = _run_isolated_paseo_lane(1)
    assert result.returncode == 0, result.stderr
    assert "PASEO_UPDATE_CALLED" not in result.stdout
    assert "RESULT failures=1 skipped=Paseo plugin updates" in result.stdout


def test_plugin_update_runs_only_after_successful_reconciliation():
    result = _run_isolated_paseo_lane(0)
    assert result.returncode == 0, result.stderr
    assert "PASEO_UPDATE_CALLED" in result.stdout
    assert "RESULT failures=0 skipped=" in result.stdout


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


def test_plugin_update_skipped_when_daemon_state_is_unverified():
    for daemon_code in (1, 2):
        result = _run_isolated_paseo_lane(0, daemon_code=daemon_code)
        assert result.returncode == 0, result.stderr
        assert "PASEO_UPDATE_CALLED" not in result.stdout
        assert "RESULT failures=0 skipped=Paseo plugins" in result.stdout
