"""Source contract for the gated update-system lanes."""

import os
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
    assert (
        'run_update "Paseo plugins" python3 "$SCRIPT_DIR/install-paseo-plugins.py" --apply'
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
    plugins = text.index('run_update "Paseo plugins"')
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
