"""Tests for portable review prompt generation and divergence detection."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest


@pytest.fixture
def generator():
    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location(
        "generate_review_bundles", root / "generate-review-bundles.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_generated_profiles_include_canonical_method_and_all_references(generator):
    outputs = generator.generated()

    assert set(outputs) == {
        generator.PROMPT,
        generator.GITHUB,
        generator.OPENCODE,
        generator.COMPACT,
        generator.EXPLICIT_GITHUB,
        generator.EXPLICIT_OPENCODE,
        generator.NATIVE,
    }
    assert len(outputs[generator.COMPACT]) <= generator.COMPACT_LIMIT
    assert "Engineering review" in outputs[generator.COMPACT]
    assert "Mentoring and review-method development" not in outputs[generator.COMPACT]
    assert "Claims audit" not in outputs[generator.COMPACT]
    for name in generator.FACETS:
        reference = (generator.REFERENCES / f"{name}.md").read_text().strip()
        for target in (
            generator.PROMPT,
            generator.EXPLICIT_GITHUB,
            generator.EXPLICIT_OPENCODE,
        ):
            assert reference in outputs[target]
    for target in (generator.GITHUB, generator.OPENCODE, generator.NATIVE):
        assert "## Engineering review (facet: engineering)" not in outputs[target]
        assert (
            "Distribute Randy's transferable engineering judgment"
            not in outputs[target]
        )
        assert "reviewer's native or vendor-specific criteria" in outputs[target]
        assert "failed or unknown required check" in outputs[target].lower()
        assert "code-review verdict" in outputs[target].lower()
        assert "final merge readiness" in outputs[target].lower()


def test_explicit_and_generic_skill_paths_and_names_do_not_collide(generator):
    outputs = generator.generated()
    assert outputs[generator.GITHUB].startswith("---\nname: code-review\n")
    assert outputs[generator.OPENCODE].startswith("---\nname: code-review\n")
    for target in (generator.EXPLICIT_GITHUB, generator.EXPLICIT_OPENCODE):
        assert outputs[target].startswith("---\nname: randy-review\n")
        assert "GENERATED EXPLICIT CANONICAL COPY" in outputs[target]
    assert generator.GITHUB != generator.EXPLICIT_GITHUB
    assert generator.OPENCODE != generator.EXPLICIT_OPENCODE
    assert outputs[generator.GITHUB] == outputs[generator.OPENCODE]
    assert outputs[generator.EXPLICIT_GITHUB] == outputs[generator.EXPLICIT_OPENCODE]
    assert outputs[generator.NATIVE].startswith(
        "# Generic reviewer safety and evidence contract"
    )
    assert (generator.ROOT / "configs/skills/randy-review/SKILL.md").is_file()
    assert not (generator.ROOT / "configs/skills/code-review").exists()
    guide = (generator.ROOT / "docs/agentic-review.md").read_text(encoding="utf-8")
    assert "single place reviewers get their rubric from" not in guide
    assert "there is no longer one generic rubric for every client" in guide


def test_code_ready_and_final_merge_ready_are_distinct(generator):
    outputs = generator.generated()
    for key in (
        generator.COMPACT,
        generator.PROMPT,
        generator.EXPLICIT_GITHUB,
        generator.EXPLICIT_OPENCODE,
    ):
        review = outputs[key].lower()
        assert "code-review verdict" in review
        assert "final merge readiness" in review or "final merge-readiness" in review
        assert "required" in review and "pending" in review
        assert "failed" in review and "unknown" in review
        assert "qualified" in review
        assert "partial" in review or "stale" in review
    engineering = (generator.REFERENCES / "engineering.md").read_text().lower()
    for term in (
        "unknown",
        "failed",
        "pending",
        "qualified",
        "partial",
        "advisory-only",
        "stale",
        "regardless of whether the reviewer considers",
        "the authenticated trusted publisher",
    ):
        assert term in engineering
    skill = generator.SOURCE.read_text().lower()
    assert "any failed or unknown required check forbids code-review ready" in skill
    assert "regardless of relevance" in skill
    assert "partial" in skill and "stale" in skill


def test_missing_canonical_method_marker_is_rejected(generator, tmp_path, monkeypatch):
    source = tmp_path / "SKILL.md"
    source.write_text("# Not a review method\n")
    monkeypatch.setattr(generator, "SOURCE", source)

    with pytest.raises(ValueError, match="one common method marker"):
        generator.generated()


def test_check_bundles_catches_missing_stale_and_oversize(
    generator, tmp_path, monkeypatch
):
    monkeypatch.setattr(generator, "ROOT", tmp_path)
    monkeypatch.setattr(generator, "COMPACT_LIMIT", 5)
    output = {generator.COMPACT: "too many characters", "existing.md": "new"}
    (tmp_path / "existing.md").write_text("old")

    errors = generator.check_bundles(output, {"existing.md": "bad"})

    assert any("exceeds" in error for error in errors)
    assert any("out of sync" in error for error in errors)
    assert any("Manifest" in error for error in errors)


def test_write_bundles_keeps_unrelated_manifest_entries(
    generator, tmp_path, monkeypatch
):
    monkeypatch.setattr(generator, "ROOT", tmp_path)
    manifest = tmp_path / "manifest.json"
    monkeypatch.setattr(generator, "MANIFEST", manifest)
    data = {"assets": {"known.md": "old", "unrelated.md": "preserve"}}

    generator.write_bundles({"known.md": "new", "untracked.md": "other"}, data)

    assert (tmp_path / "known.md").read_text() == "new"
    assert (tmp_path / "untracked.md").read_text() == "other"
    stored = json.loads(manifest.read_text())
    assert stored["assets"]["unrelated.md"] == "preserve"
    assert stored["assets"]["known.md"] != "old"
    assert "untracked.md" not in stored["assets"]
    assert generator.check_bundles({"known.md": "new"}, stored["assets"]) == []


def test_check_mode_returns_failure_on_divergence(generator, tmp_path, monkeypatch):
    manifest = tmp_path / "manifest.json"
    manifest.write_text('{"assets": {"out.md": "incorrect"}}')
    monkeypatch.setattr(generator, "ROOT", tmp_path)
    monkeypatch.setattr(generator, "MANIFEST", manifest)
    monkeypatch.setattr(generator, "generated", lambda: {"out.md": "expected"})
    monkeypatch.setattr(sys, "argv", ["generator", "--check"])

    assert generator.main() == 1


def test_write_mode_regenerates_content(generator, tmp_path, monkeypatch):
    manifest = tmp_path / "manifest.json"
    manifest.write_text('{"assets": {"out.md": "old"}}')
    monkeypatch.setattr(generator, "ROOT", tmp_path)
    monkeypatch.setattr(generator, "MANIFEST", manifest)
    monkeypatch.setattr(generator, "generated", lambda: {"out.md": "expected"})
    monkeypatch.setattr(sys, "argv", ["generator", "--write"])

    assert generator.main() == 0
    assert (tmp_path / "out.md").read_text() == "expected"
    assert json.loads(manifest.read_text())["assets"]["out.md"] != "old"


def test_dry_run_previews_without_writing(generator, tmp_path, monkeypatch):
    manifest = tmp_path / "manifest.json"
    manifest.write_text('{"assets": {"out.md": "old"}}')
    monkeypatch.setattr(generator, "ROOT", tmp_path)
    monkeypatch.setattr(generator, "MANIFEST", manifest)
    monkeypatch.setattr(generator, "generated", lambda: {"out.md": "expected"})
    monkeypatch.setattr(sys, "argv", ["generator", "--write", "--dry-run"])

    assert generator.main() == 0
    assert not (tmp_path / "out.md").exists()
    assert json.loads(manifest.read_text())["assets"]["out.md"] == "old"


def test_update_ci_assets_delegates_generated_assets_to_generator():
    makefile = (Path(__file__).resolve().parents[3] / "Makefile").read_text(
        encoding="utf-8"
    )
    section = makefile.split("update-ci-assets:", 1)[1].split("\n\n", 1)[0]
    assert "scripts/generate-review-bundles.py --write" in section
    assert "configs/review/code-review-prompt.md" not in section
    assert ".github/skills/code-review/SKILL.md" not in section
