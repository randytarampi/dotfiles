"""Tests for the Woofbot App review payload builder."""

import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "app-review-payload.py"
SPEC = importlib.util.spec_from_file_location("app_review_payload", SCRIPT)
assert SPEC and SPEC.loader
PAYLOAD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PAYLOAD)

BODY = "\n".join(
    [
        "## Scope and head",
        "Reviewed #1 at the exact head.",
        "",
        "## Verified",
        "Ran `make verify`: exit 0.",
        "",
        "## Limits",
        "No host execution.",
    ]
)
HEAD = "a" * 40


def build(**overrides):
    values = {
        "pr_number": 1,
        "event": "COMMENT",
        "reviewer_name": "opencode",
        "reviewer_model": "litellm/ollama-cloud/deepseek-v4.1-flash",
        "reviewer_model_source": None,
        "head_sha": HEAD,
        "body": BODY,
        "comments_json": "[]",
        "changed_files": [],
        "dispatcher": "randytarampi",
        "run_url": "https://github.com/randytarampi/dotfiles/actions/runs/1",
        "idempotency_key": None,
    }
    values.update(overrides)
    return PAYLOAD.build_payload(**values)


def test_comment_payload_injects_identity_and_marker():
    payload = build()
    assert payload["commit_id"] == HEAD
    assert payload["event"] == "COMMENT"
    body = payload["body"]
    assert "<!-- woofbot-review:v1 key=1:" in body
    assert "## Review decision: COMMENT" in body
    assert (
        "**Reviewer:** opencode (`litellm/ollama-cloud/deepseek-v4.1-flash`, self-reported)"
        in body
    )
    assert "**Dispatched by:** `randytarampi`" in body
    assert "Reviewed-by: opencode" in body
    assert payload["comments"] == []


def test_comment_gets_footer_and_marker():
    comments = json.dumps(
        [
            {
                "path": "scripts/example.py",
                "line": 3,
                "side": "RIGHT",
                "body": "**ADVISORY** fix this",
            }
        ]
    )
    payload = build(comments_json=comments)
    comment = payload["comments"][0]
    assert comment["path"] == "scripts/example.py"
    assert comment["line"] == 3
    assert comment["side"] == "RIGHT"
    assert (
        "— opencode (`litellm/ollama-cloud/deepseek-v4.1-flash`, self-reported)"
        in comment["body"]
    )
    assert "<!-- woofbot-comment:v1 reviewer=opencode key=1:" in comment["body"]


def test_approve_requires_changed_files():
    with pytest.raises(PAYLOAD.PayloadError, match="changed files are required"):
        build(event="APPROVE")


def test_approve_refuses_protected_paths():
    with pytest.raises(PAYLOAD.PayloadError, match="protected control-plane"):
        build(event="APPROVE", changed_files=[".github/workflows/app-review.yml"])


def test_approve_allows_unprotected_paths():
    payload = build(event="APPROVE", changed_files=["docs/voice.md"])
    assert payload["event"] == "APPROVE"


def test_request_changes_allows_protected_paths():
    payload = build(
        event="REQUEST_CHANGES", changed_files=[".github/workflows/app-review.yml"]
    )
    assert payload["event"] == "REQUEST_CHANGES"


def test_rename_source_is_protected():
    with pytest.raises(PAYLOAD.PayloadError, match="configs/review"):
        build(
            event="APPROVE", changed_files=["docs/old.md", "configs/review/template.md"]
        )


@pytest.mark.parametrize(
    "body, message",
    [
        ("## Scope and head\n\nonly", "missing required headings"),
        ("## Scope and head\n## Verified\n", "missing required headings"),
    ],
)
def test_body_requires_template_headings(body, message):
    with pytest.raises(PAYLOAD.PayloadError, match=message):
        build(body=body)


def test_head_must_be_sha():
    with pytest.raises(PAYLOAD.PayloadError, match="40-character"):
        build(head_sha="main")


def test_event_must_be_known():
    with pytest.raises(PAYLOAD.PayloadError, match="event must be"):
        build(event="MERGE")


@pytest.mark.parametrize(
    "comment, message",
    [
        (
            {"path": "../secret", "line": 1, "side": "RIGHT", "body": "x"},
            "relative repository path",
        ),
        (
            {"path": "/etc/passwd", "line": 1, "side": "RIGHT", "body": "x"},
            "relative repository path",
        ),
        (
            {"path": "docs/a.md", "line": 0, "side": "RIGHT", "body": "x"},
            "positive integer",
        ),
        (
            {"path": "docs/a.md", "line": 1, "side": "BOTH", "body": "x"},
            "LEFT or RIGHT",
        ),
        (
            {
                "path": "docs/a.md",
                "line": 2,
                "start_line": 3,
                "side": "RIGHT",
                "body": "x",
            },
            "must not exceed",
        ),
        (
            {"path": "docs/a.md", "line": 1, "side": "RIGHT", "body": ""},
            "body is required",
        ),
        (
            {
                "path": "docs/a.md",
                "line": 1,
                "side": "RIGHT",
                "body": "x",
                "subject_type": "file",
            },
            "unsupported fields",
        ),
    ],
)
def test_comment_validation(comment, message):
    with pytest.raises(PAYLOAD.PayloadError, match=message):
        build(comments_json=json.dumps([comment]))


def test_multiline_comment_defaults_start_side():
    comments = json.dumps(
        [
            {
                "path": "scripts/example.py",
                "line": 12,
                "start_line": 10,
                "side": "RIGHT",
                "body": "**ADVISORY** range",
            }
        ]
    )
    payload = build(comments_json=comments)
    comment = payload["comments"][0]
    assert comment["start_line"] == 10
    assert comment["start_side"] == "RIGHT"


def test_comments_must_be_array():
    with pytest.raises(PAYLOAD.PayloadError, match="JSON array"):
        build(comments_json="{}")


def test_comments_must_be_valid_json():
    with pytest.raises(PAYLOAD.PayloadError, match="not valid JSON"):
        build(comments_json="[")


def test_comment_limit():
    comments = [
        {"path": f"docs/{index}.md", "line": 1, "side": "RIGHT", "body": "x"}
        for index in range(PAYLOAD.MAX_COMMENTS + 1)
    ]
    with pytest.raises(PAYLOAD.PayloadError, match="more than"):
        build(comments_json=json.dumps(comments))


def test_body_size_limit():
    with pytest.raises(PAYLOAD.PayloadError, match="exceeds"):
        build(body=BODY + "\n" + "x" * PAYLOAD.MAX_BODY_BYTES)


def test_idempotency_key_defaults_and_is_sanitized():
    payload = build()
    assert f"key=1:{HEAD}:opencode:COMMENT" in payload["body"]
    payload = build(idempotency_key="a b/c")
    assert "key=a-b-c" in payload["body"]


def test_model_source_is_rendered_when_present():
    payload = build(reviewer_model_source="session banner")
    assert "model source: session banner" in payload["body"]


def test_cli_check_mode(tmp_path, capsys):
    body_file = tmp_path / "body.md"
    body_file.write_text(BODY, encoding="utf-8")
    assert (
        PAYLOAD.main(
            [
                "--pr-number",
                "1",
                "--event",
                "COMMENT",
                "--reviewer-name",
                "opencode",
                "--reviewer-model",
                "model",
                "--head-sha",
                HEAD,
                "--body-file",
                str(body_file),
                "--check",
            ]
        )
        == 0
    )
    assert "ok" in capsys.readouterr().out


def test_cli_writes_payload(tmp_path):
    body_file = tmp_path / "body.md"
    output = tmp_path / "review.json"
    body_file.write_text(BODY, encoding="utf-8")
    assert (
        PAYLOAD.main(
            [
                "--pr-number",
                "1",
                "--event",
                "COMMENT",
                "--reviewer-name",
                "opencode",
                "--reviewer-model",
                "model",
                "--head-sha",
                HEAD,
                "--body-file",
                str(body_file),
                "--output",
                str(output),
            ]
        )
        == 0
    )
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["event"] == "COMMENT"
    assert "Reviewed-by" in payload["body"]
