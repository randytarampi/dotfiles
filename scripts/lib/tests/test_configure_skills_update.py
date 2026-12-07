"""Regression test for the skills updater's exit status."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace

SOURCE = Path(__file__).resolve().parents[2] / "configure-skills.py"
SPEC = importlib.util.spec_from_file_location("configure_skills_under_test", SOURCE)
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


def test_explicit_update_failure_is_reported(monkeypatch):
    monkeypatch.setattr(module, "update_all_skills", lambda dry_run=False: False)
    assert (
        module.update_from_upstream(SimpleNamespace(update=True, dry_run=False))
        is False
    )


def test_no_update_request_is_success():
    assert (
        module.update_from_upstream(SimpleNamespace(update=False, dry_run=False))
        is True
    )
