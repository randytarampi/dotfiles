"""Regression test for the skills updater's exit status."""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import skills_manifest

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


def test_skill_lock_names_supports_dict_and_list_shapes():
    assert skills_manifest.skill_lock_names(
        {"version": 3, "skills": {"alpha": {}, "beta": {}}}
    ) == {"alpha", "beta"}
    assert skills_manifest.skill_lock_names(
        {"version": 3, "skills": ["alpha", {"name": "beta"}]}
    ) == {"alpha", "beta"}


def test_remove_stale_from_lock_file_preserves_dict_shape(tmp_path):
    lock = tmp_path / ".skill-lock.json"
    lock.write_text(
        json.dumps(
            {
                "version": 3,
                "skills": {
                    "keep": {"source": "owner/keep"},
                    "stale": {"source": "owner/stale"},
                },
            }
        ),
        encoding="utf-8",
    )
    assert skills_manifest.remove_stale_from_lock_file({"stale"}, str(lock)) == 1
    data = json.loads(lock.read_text(encoding="utf-8"))
    assert data["skills"] == {"keep": {"source": "owner/keep"}}
