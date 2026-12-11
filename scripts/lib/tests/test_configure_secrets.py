import importlib.util
import sys
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[2]
SCRIPT = REPO_ROOT / "scripts/configure-secrets.py"
SPEC = importlib.util.spec_from_file_location("configure_secrets", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
configure_secrets = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(configure_secrets)


def test_dry_run_summary_does_not_reference_removed_intellij_fields(
    tmp_path, monkeypatch
):
    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")
    target = tmp_path / "target"
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DOTFILES_ENV_FILE", str(env_file))
    for key in (
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "SENTRY_AUTH_TOKEN",
        "SHORTCUT_API_TOKEN",
        "MDB_MCP_API_CLIENT_ID",
        "MDB_MCP_API_CLIENT_SECRET",
        "BETTERSTACK_API_TOKEN",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(configure_secrets.shutil, "which", lambda _name: None)
    monkeypatch.setattr(
        sys,
        "argv",
        ["configure-secrets.py", "--target", str(target), "--dry-run"],
    )

    configure_secrets.main()

    assert not target.exists()
