"""Source contract for the gated update-system lanes."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "scripts/update-system.sh"


def content():
    return SCRIPT.read_text(encoding="utf-8")


def test_new_lanes_are_gated_and_invoked():
    text = content()
    assert 'run_update "Plannotator" bash "$SCRIPT_DIR/update-plannotator.sh"' in text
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
