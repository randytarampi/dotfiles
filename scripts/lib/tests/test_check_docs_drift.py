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
