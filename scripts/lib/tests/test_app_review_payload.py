"""Tests for the Woofbot App review payload builder."""

import importlib.util
import json
import os
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "app-review-payload.py"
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
DIFF = """\
diff --git a/docs/a.md b/docs/a.md
--- a/docs/a.md
+++ b/docs/a.md
@@ -1,3 +1,4 @@
 context
-old
+new
+another
 context2
"""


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
        "diff_text": DIFF,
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
                "path": "docs/a.md",
                "line": 2,
                "side": "RIGHT",
                "body": "**ADVISORY** fix this",
            }
        ]
    )
    payload = build(comments_json=comments)
    comment = payload["comments"][0]
    assert comment["path"] == "docs/a.md"
    assert comment["line"] == 2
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


@pytest.mark.parametrize(
    "protected_path",
    [
        "scripts/woofbot-review-guard.py",
        "scripts/generate-review-bundles.py",
        "scripts/lib/tests/test_woofbot_review_guard.py",
        "scripts/lib/review_envelope.py",
        "scripts/lib/tests/test_review_envelope.py",
        "scripts/check-hashes.py",
        "scripts/anchor-review-ref.py",
        "scripts/onboard-agentic-review.py",
        "scripts/verify-ci-assets.py",
        "scripts/lib/cli-contract.json",
        "AGENTS.md",
        "configs/agents/repo-agents-shared.md",
        ".github/copilot-instructions.md",
        "configs/skills/randy-review/SKILL.md",
        ".github/skills/code-review/SKILL.md",
        ".opencode/skills/code-review/SKILL.md",
        ".github/skills/randy-review/SKILL.md",
        ".opencode/skills/randy-review/SKILL.md",
        "docs/agentic-review.md",
        "docs/agentic-review-qualification.md",
        "docs/woofbot-review-guard.md",
        "scripts/submit-app-review.sh",
        "configs/skills/woofbot-review/SKILL.md",
    ],
)
def test_approval_refuses_changes_to_review_control_plane(protected_path):
    with pytest.raises(PAYLOAD.PayloadError, match="protected"):
        build(event="APPROVE", changed_files=[protected_path])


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
                "path": "docs/a.md",
                "line": 3,
                "start_line": 2,
                "side": "RIGHT",
                "body": "**ADVISORY** range",
            }
        ]
    )
    payload = build(comments_json=comments)
    comment = payload["comments"][0]
    assert comment["start_line"] == 2
    assert comment["start_side"] == "RIGHT"


def test_diff_index_tracks_context_added_and_deleted_lines():
    anchors, hunks = PAYLOAD.parse_diff(DIFF)
    assert anchors["docs/a.md"]["RIGHT"] == {1, 2, 3, 4}
    assert anchors["docs/a.md"]["LEFT"] == {1, 2, 3}
    assert hunks["docs/a.md"]["RIGHT"] == [(1, 4)]
    assert hunks["docs/a.md"]["LEFT"] == [(1, 3)]


def test_diff_records_split_on_lf_only():
    diff = (
        "diff --git a/docs/a.md b/docs/a.md\n"
        "--- a/docs/a.md\n"
        "+++ b/docs/a.md\n"
        "@@ -1,2 +1,2 @@\n"
        "-old\n"
        "+new\fstill\n"
        " context\n"
    )
    anchors, hunks = PAYLOAD.parse_diff(diff)
    assert anchors["docs/a.md"]["RIGHT"] == {1, 2}
    assert hunks["docs/a.md"]["RIGHT"] == [(1, 2)]


def test_comment_anchor_must_be_in_diff():
    comment = {
        "path": "docs/other.md",
        "line": 1,
        "side": "RIGHT",
        "body": "x",
    }
    with pytest.raises(PAYLOAD.PayloadError, match="not in the PR diff"):
        build(comments_json=json.dumps([comment]))


def test_comment_anchor_must_be_on_the_selected_side():
    comment = {
        "path": "docs/a.md",
        "line": 4,
        "side": "LEFT",
        "body": "x",
    }
    with pytest.raises(PAYLOAD.PayloadError, match="line 4 is not on the LEFT side"):
        build(comments_json=json.dumps([comment]))


def test_comments_require_a_diff():
    comment = {
        "path": "docs/a.md",
        "line": 2,
        "side": "RIGHT",
        "body": "x",
    }
    with pytest.raises(PAYLOAD.PayloadError, match="require the pull-request diff"):
        build(comments_json=json.dumps([comment]), diff_text="")


def test_deleted_line_can_be_commented_on_the_left():
    comment = {
        "path": "docs/a.md",
        "line": 2,
        "side": "LEFT",
        "body": "x",
    }
    payload = build(comments_json=json.dumps([comment]))
    assert payload["comments"][0]["side"] == "LEFT"


def test_multiline_anchor_must_be_in_one_hunk():
    diff = """\
diff --git a/docs/a.md b/docs/a.md
--- a/docs/a.md
+++ b/docs/a.md
@@ -1,1 +1,1 @@
-old
+new
@@ -10,1 +10,1 @@
-old10
+new10
"""
    comment = {
        "path": "docs/a.md",
        "line": 10,
        "start_line": 1,
        "side": "RIGHT",
        "body": "x",
    }
    with pytest.raises(PAYLOAD.PayloadError, match="same diff hunk"):
        build(comments_json=json.dumps([comment]), diff_text=diff)


def test_multiline_anchor_start_side_must_match():
    comment = {
        "path": "docs/a.md",
        "line": 2,
        "start_line": 1,
        "start_side": "LEFT",
        "side": "RIGHT",
        "body": "x",
    }
    with pytest.raises(PAYLOAD.PayloadError, match="start_side must match side"):
        build(comments_json=json.dumps([comment]))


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


def test_cli_comment_uses_diff_file(tmp_path):
    body_file = tmp_path / "body.md"
    diff_file = tmp_path / "pr.diff"
    body_file.write_text(BODY, encoding="utf-8")
    diff_file.write_text(DIFF, encoding="utf-8")
    comments = [
        {"path": "docs/a.md", "line": 2, "side": "RIGHT", "body": "x"},
    ]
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
                "--comments-json",
                json.dumps(comments),
                "--diff-file",
                str(diff_file),
                "--check",
            ]
        )
        == 0
    )


def test_cli_comment_without_diff_exits_2(tmp_path, capsys):
    body_file = tmp_path / "body.md"
    body_file.write_text(BODY, encoding="utf-8")
    comments = [{"path": "docs/a.md", "line": 2, "side": "RIGHT", "body": "x"}]
    with pytest.raises(SystemExit) as exc:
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
                "--comments-json",
                json.dumps(comments),
                "--check",
            ]
        )
    assert exc.value.code == 2
    assert "require the pull-request diff" in capsys.readouterr().err


def test_cli_approve_accepts_changed_files_text(tmp_path):
    body_file = tmp_path / "body.md"
    body_file.write_text(BODY, encoding="utf-8")
    assert (
        PAYLOAD.main(
            [
                "--pr-number",
                "1",
                "--event",
                "APPROVE",
                "--reviewer-name",
                "opencode",
                "--reviewer-model",
                "model",
                "--head-sha",
                HEAD,
                "--body-file",
                str(body_file),
                "--changed-files",
                "docs/a.md",
                "--check",
            ]
        )
        == 0
    )


@pytest.mark.parametrize(
    "flag",
    [
        "--pr",
        "--event",
        "--reviewer-name",
        "--reviewer-model",
        "--reviewer-model-source",
        "--head-sha",
        "--body-file",
        "--comments-file",
        "--changed-files-file",
        "--idempotency-key",
        "--supersede-review-ids",
        "--supersede-reason",
    ],
)
def test_cli_missing_option_value_exits_2(flag):
    script = Path(__file__).resolve().parents[3] / "scripts" / "submit-app-review.sh"
    result = subprocess.run(
        ["bash", str(script), flag],
        cwd=script.parent.parent,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    assert f"{flag} requires a value" in result.stderr


def test_wrapper_approve_dry_run_does_not_create_a_temp_file(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    marker = tmp_path / "mktemp-called"
    head = "a" * 40
    gh = bin_dir / "gh"
    gh.write_text(
        """#!/usr/bin/env bash
set -euo pipefail
if [[ "$1 $2" == "repo view" ]]; then
  echo "owner/repo"
  exit 0
fi
if [[ "$*" == *"pulls/1/files"* ]]; then
  echo "docs/a.md"
  exit 0
fi
if [[ "$*" == *"pulls/1"*"head.sha"* ]]; then
  echo "$HEAD_SHA"
  exit 0
fi
echo "unexpected gh invocation: $*" >&2
exit 1
""",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    fake_mktemp = bin_dir / "mktemp"
    fake_mktemp.write_text(
        """#!/usr/bin/env bash
printf 'called\n' >> "${MKTEMP_MARKER:?}"
exit 99
""",
        encoding="utf-8",
    )
    fake_mktemp.chmod(0o755)
    body = tmp_path / "body.md"
    body.write_text(BODY, encoding="utf-8")
    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    env["MKTEMP_MARKER"] = str(marker)
    env["HEAD_SHA"] = head
    result = subprocess.run(
        [
            "bash",
            str(REPO_ROOT / "scripts" / "submit-app-review.sh"),
            "--pr",
            "1",
            "--event",
            "APPROVE",
            "--reviewer-name",
            "opencode",
            "--reviewer-model",
            "model",
            "--head-sha",
            head,
            "--body-file",
            str(body),
            "--dry-run",
        ],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "would run" in result.stdout
    assert not marker.exists()


def test_wrapper_dispatches_supersede_inputs(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "gh-args.txt"
    head = "a" * 40
    gh = bin_dir / "gh"
    gh.write_text(
        """#!/usr/bin/env bash
set -euo pipefail
if [[ "$1 $2" == "repo view" ]]; then
  echo "owner/repo"
  exit 0
fi
if [[ "$1 $2" == "workflow run" ]]; then
  printf '%s\\n' "$@" > "$GH_LOG"
  exit 0
fi
if [[ "$*" == *"pulls/1/files"* ]]; then
  echo "docs/a.md"
  exit 0
fi
if [[ "$*" == *"pulls/1"*"head.sha"* ]]; then
  echo "$HEAD_SHA"
  exit 0
fi
echo "unexpected gh invocation: $*" >&2
exit 1
""",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    body = tmp_path / "body.md"
    body.write_text(BODY, encoding="utf-8")
    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    env["HEAD_SHA"] = head
    env["GH_LOG"] = str(log)
    result = subprocess.run(
        [
            "/bin/bash",
            str(REPO_ROOT / "scripts" / "submit-app-review.sh"),
            "--pr",
            "1",
            "--event",
            "APPROVE",
            "--reviewer-name",
            "opencode",
            "--reviewer-model",
            "model",
            "--head-sha",
            head,
            "--body-file",
            str(body),
            "--supersede-review-ids",
            "[10,12]",
            "--supersede-reason",
            "Verified correction with a bounded test.",
        ],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    args = log.read_text(encoding="utf-8")
    assert "supersede_review_ids=[10,12]" in args
    assert "supersede_reason=Verified correction with a bounded test." in args


def test_wrapper_supersede_flags_require_approve_and_pair(tmp_path):
    body = tmp_path / "body.md"
    body.write_text(BODY, encoding="utf-8")
    head = "a" * 40
    script = REPO_ROOT / "scripts" / "submit-app-review.sh"
    base = [
        "bash",
        str(script),
        "--pr",
        "1",
        "--reviewer-name",
        "opencode",
        "--reviewer-model",
        "model",
        "--head-sha",
        head,
        "--body-file",
        str(body),
    ]
    unpaired = subprocess.run(
        [*base, "--event", "APPROVE", "--supersede-review-ids", "[10]"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert unpaired.returncode == 2
    assert "must be supplied together" in unpaired.stderr
    comment = subprocess.run(
        [
            *base,
            "--event",
            "COMMENT",
            "--supersede-review-ids",
            "[10]",
            "--supersede-reason",
            "Verified correction with a bounded test.",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert comment.returncode == 2
    assert "valid only with APPROVE" in comment.stderr


def test_wrapper_fails_when_changed_files_producer_fails(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    head = "a" * 40
    gh = bin_dir / "gh"
    gh.write_text(
        """#!/usr/bin/env bash
set -euo pipefail
if [[ "$1 $2" == "repo view" ]]; then
  echo "owner/repo"
  exit 0
fi
if [[ "$*" == *"pulls/1/files"* ]]; then
  echo "docs/a.md"
  exit 7
fi
if [[ "$*" == *"pulls/1"*"head.sha"* ]]; then
  echo "$HEAD_SHA"
  exit 0
fi
echo "unexpected gh invocation: $*" >&2
exit 1
""",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    body = tmp_path / "body.md"
    body.write_text(BODY, encoding="utf-8")
    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    env["HEAD_SHA"] = head
    result = subprocess.run(
        [
            "bash",
            str(REPO_ROOT / "scripts" / "submit-app-review.sh"),
            "--pr",
            "1",
            "--event",
            "APPROVE",
            "--reviewer-name",
            "opencode",
            "--reviewer-model",
            "model",
            "--head-sha",
            head,
            "--body-file",
            str(body),
            "--dry-run",
        ],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "failed to fetch changed files" in result.stderr


def test_wrapper_fails_when_diff_producer_fails(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    head = "a" * 40
    gh = bin_dir / "gh"
    gh.write_text(
        """#!/usr/bin/env bash
set -euo pipefail
if [[ "$1 $2" == "repo view" ]]; then
  echo "owner/repo"
  exit 0
fi
if [[ "$1 $2" == "pr diff" ]]; then
  printf '%s' "$PR_DIFF"
  exit 7
fi
if [[ "$*" == *"pulls/1"*"head.sha"* ]]; then
  echo "$HEAD_SHA"
  exit 0
fi
echo "unexpected gh invocation: $*" >&2
exit 1
""",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    body = tmp_path / "body.md"
    comments = tmp_path / "comments.json"
    body.write_text(BODY, encoding="utf-8")
    comments.write_text(
        json.dumps([{"path": "docs/a.md", "line": 2, "side": "RIGHT", "body": "x"}]),
        encoding="utf-8",
    )
    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    env["HEAD_SHA"] = head
    env["PR_DIFF"] = DIFF
    result = subprocess.run(
        [
            "bash",
            str(REPO_ROOT / "scripts" / "submit-app-review.sh"),
            "--pr",
            "1",
            "--event",
            "COMMENT",
            "--reviewer-name",
            "opencode",
            "--reviewer-model",
            "model",
            "--head-sha",
            head,
            "--body-file",
            str(body),
            "--comments-file",
            str(comments),
            "--dry-run",
        ],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "failed to fetch PR diff" in result.stderr
