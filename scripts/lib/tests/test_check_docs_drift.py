import subprocess
import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest


def load_script():
    path = Path(__file__).parents[2] / "check-docs-drift.py"
    spec = spec_from_file_location("check_docs_drift", path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_fenced_code_is_not_scanned_but_inline_missing_path_is(tmp_path):
    module = load_script()
    document = tmp_path / "README.md"
    document.write_text(
        "```text\n`missing/fenced.py`\n```\nThen `missing/inline.py`.\n"
    )
    references = module.extract_references(document)
    assert ("missing/inline.py", "backtick") in references
    assert ("missing/fenced.py", "backtick") not in references


def test_fenced_markdown_link_is_not_scanned(tmp_path):
    module = load_script()
    document = tmp_path / "README.md"
    document.write_text("```md\n[missing](missing.md#nope)\n```\n")
    assert module.markdown_links(document) == []


@pytest.mark.parametrize(
    ("heading", "expected"),
    [
        ("Duplicate heading", "duplicate-heading"),
        (
            "Punctuation, `inline code`, and *emphasis*!",
            "punctuation-inline-code-and-emphasis",
        ),
        ("Unicode café 東京", "unicode-café-東京"),
        ("Small — Ollama", "small--ollama"),
    ],
)
def test_github_heading_slugs(heading, expected):
    module = load_script()
    assert module.heading_slug(heading) == expected


def test_duplicate_heading_slugs_receive_suffixes(tmp_path):
    module = load_script()
    document = tmp_path / "duplicate.md"
    document.write_text("# Duplicate heading\n\n# Duplicate heading\n")
    assert module.document_anchors(document) == {
        "duplicate-heading",
        "duplicate-heading-1",
    }


def test_duplicate_headings_get_github_suffixes(tmp_path):
    module = load_script()
    document = tmp_path / "README.md"
    document.write_text("## Same\n## Same\n## Same\n", encoding="utf-8")
    assert module.document_anchors(document) == {"same", "same-1", "same-2"}


def test_retired_doc_successor_mapping_is_exact():
    module = load_script()
    assert module.RETIRED_DOCS == {
        "docs/multiplexer.md": ("docs/opencode.md", "multiplexer"),
        "docs/copilot-cli-gateway-acceptance.md": (
            "docs/unmanaged-clients.md",
            "copilot-cli-distinct-from-vs-code-copilot-chat",
        ),
        "docs/cursor-gateway-acceptance.md": ("docs/unmanaged-clients.md", "cursor"),
        "docs/vscode-gateway-acceptance.md": (
            "docs/unmanaged-clients.md",
            "vs-code-github-copilot",
        ),
        "docs/bootstrap-host-capabilities.md": (
            "docs/clean-bootstrap.md",
            "read-only-host-capability-report-contract",
        ),
        "docs/bootstrap-acceptance-receipts.md": (
            "docs/clean-bootstrap.md",
            "bootstrap-acceptance-receipts",
        ),
        "docs/local-speech-acceptance.md": (
            "docs/voice.md",
            "cross-client-local-speech-qualification",
        ),
        "docs/local-utility-models.md": (
            "docs/model-updates.md",
            "local-utility-and-decision-model-qualification",
        ),
        "docs/modernization-roadmap.md": ("docs/history.md", "retired-documents"),
        "docs/delivery-ledger-2026-11.md": ("docs/history.md", "retired-documents"),
    }


def test_retired_successors_and_anchors_exist():
    module = load_script()
    for successor, anchor in module.RETIRED_DOCS.values():
        path = module.REPO_ROOT / successor
        assert path.is_file(), successor
        assert anchor in module.document_anchors(path), (successor, anchor)


def test_current_documentation_links_anchors_retired_paths_and_reachability():
    module = load_script()
    errors = module.check_documentation(module.REPO_ROOT)
    assert errors == [], "\n".join(errors)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("[index](missing.md)", "missing.md"),
        ("[anchor](README.md#absent)", "absent"),
        (
            "[successor](docs/opencode.md#cursor)",
            "cursor",
        ),
        ("[retired](docs/multiplexer.md)", "retired"),
        (
            "[mutable](https://github.com/randytarampi/dotfiles/blob/main/docs/multiplexer.md)",
            "immutable",
        ),
    ],
)
def test_invalid_document_fixtures_fail(tmp_path, source, expected):
    module = load_script()
    (tmp_path / "README.md").write_text(source)
    errors = module.check_documentation(tmp_path, roots=(tmp_path / "README.md",))
    assert errors
    assert any(expected in error for error in errors)


def test_valid_immutable_historical_link_passes(tmp_path):
    module = load_script()
    (tmp_path / "README.md").write_text(
        "[history](https://github.com/randytarampi/dotfiles/blob/"
        + "a" * 40
        + "/docs/multiplexer.md)\n"
    )
    assert module.check_documentation(tmp_path, roots=(tmp_path / "README.md",)) == []


@pytest.mark.parametrize(
    "retired",
    ("docs/modernization-roadmap.md", "docs/delivery-ledger-2026-11.md"),
)
def test_retired_history_path_rejects_mutable_main_link(tmp_path, retired):
    module = load_script()
    (tmp_path / "README.md").write_text(
        "[history](https://github.com/randytarampi/dotfiles/blob/main/"
        + retired
        + ")\n"
    )
    errors = module.check_documentation(tmp_path, roots=(tmp_path / "README.md",))
    assert any("must use an immutable 40-hex SHA" in error for error in errors)


@pytest.mark.parametrize(
    "retired",
    ("docs/modernization-roadmap.md", "docs/delivery-ledger-2026-11.md"),
)
def test_retired_history_path_rejects_relative_link(tmp_path, retired):
    module = load_script()
    (tmp_path / "README.md").write_text("[history](" + retired + ")\n")
    errors = module.check_documentation(tmp_path, roots=(tmp_path / "README.md",))
    assert any("retired path reintroduced" in error for error in errors)


@pytest.mark.parametrize(
    "retired",
    ("docs/modernization-roadmap.md", "docs/delivery-ledger-2026-11.md"),
)
def test_retired_history_path_accepts_immutable_link(tmp_path, retired):
    module = load_script()
    (tmp_path / "README.md").write_text(
        "[history](https://github.com/randytarampi/dotfiles/blob/"
        + "a" * 40
        + "/"
        + retired
        + ")\n"
    )
    assert module.check_documentation(tmp_path, roots=(tmp_path / "README.md",)) == []


@pytest.mark.parametrize(
    "retired",
    ("docs/modernization-roadmap.md", "docs/delivery-ledger-2026-11.md"),
)
def test_retired_history_file_must_remain_absent(tmp_path, retired):
    module = load_script()
    (tmp_path / "AGENTS.md").write_text("", encoding="utf-8")
    (tmp_path / "README.md").write_text("", encoding="utf-8")
    path = tmp_path / retired
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# Reintroduced\n", encoding="utf-8")
    errors = module.check_documentation(tmp_path)
    assert any("retired document must remain absent" in error for error in errors)


def test_document_anchors_ignore_fenced_pseudo_headings(tmp_path):
    module = load_script()
    document = tmp_path / "README.md"
    document.write_text("```\n## Fake\n```\n[link](#fake)\n", encoding="utf-8")
    assert "fake" not in module.document_anchors(document)
    errors = module.check_documentation(tmp_path, roots=(document,))
    assert any("missing fragment #fake" in error for error in errors)


def test_fence_closes_only_on_matching_length(tmp_path):
    module = load_script()
    document = tmp_path / "README.md"
    document.write_text("````\n## Fake\n```\n", encoding="utf-8")
    assert "fake" not in module.document_anchors(document)


def test_retired_file_must_remain_absent(tmp_path):
    module = load_script()
    (tmp_path / "AGENTS.md").write_text("", encoding="utf-8")
    (tmp_path / "README.md").write_text("", encoding="utf-8")
    retired = tmp_path / "docs" / "multiplexer.md"
    retired.parent.mkdir()
    retired.write_text("# Reintroduced\n", encoding="utf-8")
    errors = module.check_documentation(tmp_path)
    assert any("retired document must remain absent" in error for error in errors)


def test_non_retired_mutable_github_link_is_allowed(tmp_path):
    module = load_script()
    (tmp_path / "AGENTS.md").write_text("", encoding="utf-8")
    (tmp_path / "README.md").write_text(
        "[voice](https://github.com/randytarampi/dotfiles/blob/main/docs/voice.md)\n",
        encoding="utf-8",
    )
    assert module.check_documentation(tmp_path) == []


def test_cli_rejects_broken_docs_only_link(tmp_path):
    (tmp_path / "AGENTS.md").write_text("", encoding="utf-8")
    (tmp_path / "README.md").write_text("[bad](docs/bad.md)\n", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "bad.md").write_text(
        "[missing](missing.md)\n", encoding="utf-8"
    )
    script = Path(__file__).parents[2] / "check-docs-drift.py"
    code = f"""
import importlib.util
import sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("check_docs_drift", {str(script)!r})
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
module.REPO_ROOT = Path(sys.argv[1]).resolve()
module.DOCUMENTS = (module.REPO_ROOT / "AGENTS.md", module.REPO_ROOT / "README.md")
sys.argv = [sys.argv[0]]
raise SystemExit(module.main())
"""
    result = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "missing link target" in result.stderr
