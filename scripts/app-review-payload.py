#!/usr/bin/env python3
"""Build and validate a Woofbot App pull-request review payload.

The payload is GitHub's standard review object: a Markdown review body, an
event (APPROVE, REQUEST_CHANGES or COMMENT), an explicit commit ID, and
changed-line review comments. File-level observations stay in the review body
until the file-comment path is separately qualified.

This script is intentionally offline and side-effect free. The workflow runs it
from the trusted default branch; it never executes pull-request code.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

EVENTS = ("COMMENT", "REQUEST_CHANGES", "APPROVE")
SIDES = ("LEFT", "RIGHT")
REQUIRED_HEADINGS = ("## Scope and head", "## Verified", "## Limits")
PROTECTED_PREFIXES = (
    ".github/workflows/",
    ".github/actions/",
    "scripts/app-review-payload.py",
    "scripts/submit-app-review.sh",
    "configs/review/",
    "configs/skills/woofbot-review/",
    "configs/skills/randy-review/",
    ".github/skills/randy-review/",
    ".opencode/skills/randy-review/",
    ".github/skills/code-review/",
    ".opencode/skills/code-review/",
    "scripts/generate-review-bundles.py",
    "scripts/lib/review_envelope.py",
    "scripts/lib/woofbot_review_guard.py",
    "scripts/lib/app_review_guard.py",
    "scripts/lib/review_receipt_origin.py",
    "scripts/lib/formal_review_artifact_origin.py",
    "scripts/lib/review_attestation.py",
    "scripts/lib/review_rules_readback.py",
    "scripts/lib/review_stack.py",
    "scripts/lib/review_method_prompt.py",
    "scripts/lib/woofdy_setup.py",
    "scripts/lib/review_publication.py",
    "scripts/lib/review_publisher.py",
    "scripts/lib/review_formal_artifact.py",
    "scripts/lib/formal_review_runner.py",
    "scripts/lib/tests/test_review_envelope.py",
    "scripts/lib/tests/test_woofbot_review_guard.py",
    "scripts/lib/tests/test_review_publication.py",
    "scripts/lib/tests/test_review_publisher.py",
    "scripts/lib/tests/test_review_formal_artifact.py",
    "scripts/lib/tests/test_formal_review_runner.py",
    "scripts/lib/tests/test_formal_review_workflow.py",
    "scripts/lib/tests/test_generate_review_bundles.py",
    "scripts/lib/tests/test_app_review_payload.py",
    "scripts/lib/tests/test_app_review_workflow.py",
    "scripts/lib/tests/test_review_receipt_origin.py",
    "scripts/lib/tests/test_formal_review_artifact_origin.py",
    "scripts/lib/tests/test_review_admission_evidence.py",
    "scripts/lib/tests/test_woofdy_setup.py",
)
MAX_BODY_BYTES = 60_000
MAX_COMMENT_BYTES = 8_000
MAX_COMMENTS = 100
MAX_TOTAL_BYTES = 60_000
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
SAFE_KEY_RE = re.compile(r"[^A-Za-z0-9_.:-]+")
PATH_RE = re.compile(r"^(?!/)(?!.*(?:^|/)\.\.(?:/|$)).+$")
HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


class PayloadError(ValueError):
    """A review payload that must not be submitted."""


def _read(path: str | None) -> str:
    if not path:
        return ""
    if path == "-":
        return sys.stdin.read()
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise PayloadError(f"cannot read {path}: {exc}") from exc


def _safe(value: str, label: str) -> str:
    text = value.strip().replace("`", "'")
    if not text:
        raise PayloadError(f"{label} is required")
    if "\n" in text or "\r" in text:
        raise PayloadError(f"{label} must be a single line")
    return text


def _safe_key(value: str) -> str:
    key = SAFE_KEY_RE.sub("-", value.strip())
    if not key:
        raise PayloadError("idempotency key is empty")
    return key[:160]


def _comment_body(value: object, index: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PayloadError(f"comment {index}: body is required")
    body = value.strip()
    if len(body.encode("utf-8")) > MAX_COMMENT_BYTES:
        raise PayloadError(f"comment {index}: body exceeds {MAX_COMMENT_BYTES} bytes")
    return body


def parse_comments(raw: str) -> list[dict[str, object]]:
    """Validate the JSON array of changed-line comments."""
    if not raw.strip():
        return []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise PayloadError(f"comments_json is not valid JSON: {exc}") from exc
    if not isinstance(data, list):
        raise PayloadError("comments_json must be a JSON array")
    if len(data) > MAX_COMMENTS:
        raise PayloadError(f"comments_json has more than {MAX_COMMENTS} comments")

    comments: list[dict[str, object]] = []
    for index, item in enumerate(data):
        if not isinstance(item, dict):
            raise PayloadError(f"comment {index}: must be an object")
        extra = set(item) - {"path", "line", "side", "start_line", "start_side", "body"}
        if extra:
            raise PayloadError(f"comment {index}: unsupported fields {sorted(extra)}")
        path = item.get("path")
        if not isinstance(path, str) or not PATH_RE.fullmatch(path):
            raise PayloadError(
                f"comment {index}: path must be a relative repository path"
            )
        line = item.get("line")
        if not isinstance(line, int) or isinstance(line, bool) or line < 1:
            raise PayloadError(f"comment {index}: line must be a positive integer")
        side = item.get("side")
        if side not in SIDES:
            raise PayloadError(f"comment {index}: side must be LEFT or RIGHT")
        comment: dict[str, object] = {
            "path": path,
            "line": line,
            "side": side,
            "body": _comment_body(item.get("body"), index),
        }
        start_line = item.get("start_line")
        if start_line is not None:
            if (
                not isinstance(start_line, int)
                or isinstance(start_line, bool)
                or start_line < 1
            ):
                raise PayloadError(
                    f"comment {index}: start_line must be a positive integer"
                )
            if start_line > line:
                raise PayloadError(f"comment {index}: start_line must not exceed line")
            start_side = item.get("start_side", side)
            if start_side not in SIDES:
                raise PayloadError(f"comment {index}: start_side must be LEFT or RIGHT")
            comment["start_line"] = start_line
            comment["start_side"] = start_side
        elif item.get("start_side") is not None:
            raise PayloadError(f"comment {index}: start_side requires start_line")
        comments.append(comment)
    return comments


def _diff_path(value: str, prefix: str) -> str | None:
    path = value.strip().split("\t", 1)[0]
    if path == "/dev/null":
        return None
    if path.startswith(prefix):
        return path[len(prefix) :]
    return path


def parse_diff(
    text: str,
) -> tuple[dict[str, dict[str, set[int]]], dict[str, dict[str, list[tuple[int, int]]]]]:
    """Index the commentable lines and hunks in a unified PR diff.

    GitHub only accepts review comments on lines that appear in the diff.
    Context lines belong to both sides; additions are RIGHT-only and deletions
    are LEFT-only. A multi-line comment must start and end in the same hunk.
    """
    anchors: dict[str, dict[str, set[int]]] = {}
    hunks: dict[str, dict[str, list[tuple[int, int]]]] = {}
    current_path: str | None = None
    old_path: str | None = None
    new_path: str | None = None
    old_line = 0
    new_line = 0
    in_hunk = False

    for line in text.split("\n"):
        if line.startswith("diff --git "):
            current_path = None
            old_path = None
            new_path = None
            in_hunk = False
            continue
        if line.startswith("@@ "):
            if current_path is None:
                raise PayloadError("diff hunk has no file path")
            match = HUNK_RE.match(line)
            if not match:
                raise PayloadError(f"cannot parse diff hunk: {line}")
            old_start = int(match.group(1))
            old_count = int(match.group(2) or "1")
            new_start = int(match.group(3))
            new_count = int(match.group(4) or "1")
            old_line = old_start
            new_line = new_start
            in_hunk = True
            hunks[current_path]["LEFT"].append((old_start, old_start + old_count - 1))
            hunks[current_path]["RIGHT"].append((new_start, new_start + new_count - 1))
            continue
        if not in_hunk:
            if line.startswith("--- "):
                old_path = _diff_path(line[4:], "a/")
                continue
            if line.startswith("+++ "):
                new_path = _diff_path(line[4:], "b/")
                current_path = new_path or old_path
                if current_path:
                    anchors.setdefault(current_path, {"LEFT": set(), "RIGHT": set()})
                    hunks.setdefault(current_path, {"LEFT": [], "RIGHT": []})
                continue
            continue

        prefix = line[:1]
        if prefix == "+":
            anchors[current_path]["RIGHT"].add(new_line)
            new_line += 1
        elif prefix == "-":
            anchors[current_path]["LEFT"].add(old_line)
            old_line += 1
        elif prefix == " ":
            anchors[current_path]["RIGHT"].add(new_line)
            anchors[current_path]["LEFT"].add(old_line)
            new_line += 1
            old_line += 1
        elif prefix == "\\":
            continue
        else:
            in_hunk = False

    return anchors, hunks


def validate_comment_anchors(comments: list[dict[str, object]], diff_text: str) -> None:
    """Reject comments that GitHub cannot attach to the fetched PR diff."""
    if not comments:
        return
    if not diff_text.strip():
        raise PayloadError("comments require the pull-request diff; pass --diff-file")
    anchors, hunks = parse_diff(diff_text)
    for index, comment in enumerate(comments):
        path = str(comment["path"])
        side = str(comment["side"])
        line = int(comment["line"])
        if path not in anchors:
            raise PayloadError(
                f"comment {index}: path {path} is not in the PR diff; "
                "put unchanged-file observations in the review body"
            )
        if line not in anchors[path][side]:
            raise PayloadError(
                f"comment {index}: line {line} is not on the {side} side "
                f"of the PR diff for {path}"
            )
        start_line = comment.get("start_line")
        if start_line is None:
            continue
        start = int(start_line)
        start_side = str(comment.get("start_side", side))
        if start_side != side:
            raise PayloadError(
                f"comment {index}: start_side must match side for a multi-line comment"
            )
        if start not in anchors[path][start_side]:
            raise PayloadError(
                f"comment {index}: start_line {start} is not on the "
                f"{start_side} side of the PR diff for {path}"
            )
        if not any(
            low <= start <= high and low <= line <= high
            for low, high in hunks[path][side]
        ):
            raise PayloadError(
                f"comment {index}: start_line and line must be in the same diff hunk"
            )


def validate_body(body: str) -> str:
    text = body.strip()
    if not text:
        raise PayloadError("review body is required")
    if len(text.encode("utf-8")) > MAX_BODY_BYTES:
        raise PayloadError(f"review body exceeds {MAX_BODY_BYTES} bytes")
    missing = [heading for heading in REQUIRED_HEADINGS if heading not in text]
    if missing:
        raise PayloadError(
            "review body is missing required headings: " + ", ".join(missing)
        )
    return text


def validate_protected(event: str, changed_files: list[str]) -> None:
    """Refuse an App approval of the review gate's own control plane."""
    if event != "APPROVE":
        return
    if not changed_files:
        raise PayloadError("changed files are required for APPROVE")
    hits = sorted({path for path in changed_files if is_protected(path)})
    if hits:
        raise PayloadError(
            "APPROVE refused for protected control-plane paths: " + ", ".join(hits)
        )


def is_protected(path: str) -> bool:
    return any(
        path == prefix or path.startswith(prefix) for prefix in PROTECTED_PREFIXES
    )


def parse_changed_files(text: str) -> list[str]:
    return sorted({line.strip() for line in text.splitlines() if line.strip()})


def read_changed_files(path: str | None) -> list[str]:
    return parse_changed_files(_read(path))


def _identity(name: str, model: str, model_source: str | None) -> str:
    rendered = f"{name} (`{model}`, self-reported)"
    if model_source:
        rendered += f" (model source: {model_source})"
    return rendered


def render_review_body(
    *,
    body: str,
    event: str,
    pr_number: int,
    head_sha: str,
    reviewer_name: str,
    reviewer_model: str,
    reviewer_model_source: str | None,
    dispatcher: str,
    run_url: str,
    key: str,
) -> str:
    decision = {
        "APPROVE": "APPROVE",
        "REQUEST_CHANGES": "REQUEST CHANGES",
        "COMMENT": "COMMENT",
    }[event]
    name = _safe(reviewer_name, "reviewer name")
    model = _safe(reviewer_model, "reviewer model")
    source = (
        _safe(reviewer_model_source, "reviewer model source")
        if reviewer_model_source
        else None
    )
    actor = _safe(dispatcher, "dispatcher")
    marker = (
        f"<!-- woofbot-review:v1 key={key} reviewer={_safe_key(name)} "
        f"head={head_sha} dispatcher={_safe_key(actor)} run={_safe_key(run_url)} -->"
    )
    header = [
        f"## Review decision: {decision}",
        "",
        f"**Reviewer:** {_identity(name, model, source)}",
        f"**Dispatched by:** `{actor}`",
        f"**Run:** {run_url}",
        f"**Pull request:** #{pr_number}",
        f"**Head:** `{head_sha}`",
        "",
        "---",
        "",
    ]
    footer = f"\n\n---\n\nReviewed-by: {_identity(name, model, source)}"
    return marker + "\n\n" + "\n".join(header) + body + footer


def render_comment(
    comment: dict[str, object], *, name: str, model: str, key: str
) -> dict[str, object]:
    rendered = dict(comment)
    rendered["body"] = (
        f"{comment['body']}\n\n— {name} (`{model}`, self-reported)\n"
        f"<!-- woofbot-comment:v1 reviewer={_safe_key(name)} key={key} -->"
    )
    return rendered


def build_payload(
    *,
    pr_number: int,
    event: str,
    reviewer_name: str,
    reviewer_model: str,
    reviewer_model_source: str | None,
    head_sha: str,
    body: str,
    comments_json: str,
    changed_files: list[str],
    dispatcher: str,
    run_url: str,
    idempotency_key: str | None,
    diff_text: str | None = None,
) -> dict[str, object]:
    if event not in EVENTS:
        raise PayloadError("event must be COMMENT, REQUEST_CHANGES or APPROVE")
    if not SHA_RE.fullmatch(head_sha):
        raise PayloadError("head_sha must be a 40-character lowercase commit SHA")
    if pr_number < 1:
        raise PayloadError("pr_number must be positive")

    name = _safe(reviewer_name, "reviewer name")
    model = _safe(reviewer_model, "reviewer model")
    source = (
        _safe(reviewer_model_source, "reviewer model source")
        if reviewer_model_source
        else None
    )
    actor = _safe(dispatcher, "dispatcher")
    validate_body(body)
    validate_protected(event, changed_files)
    comments = parse_comments(comments_json)
    validate_comment_anchors(comments, diff_text or "")

    key = _safe_key(idempotency_key or f"{pr_number}:{head_sha}:{name}:{event}")
    rendered_body = render_review_body(
        body=body.strip(),
        event=event,
        pr_number=pr_number,
        head_sha=head_sha,
        reviewer_name=name,
        reviewer_model=model,
        reviewer_model_source=source,
        dispatcher=actor,
        run_url=run_url,
        key=key,
    )
    rendered_comments = [
        render_comment(comment, name=name, model=model, key=key) for comment in comments
    ]
    payload = {
        "commit_id": head_sha,
        "event": event,
        "body": rendered_body,
        "comments": rendered_comments,
    }
    total = len(json.dumps(payload).encode("utf-8"))
    if total > MAX_TOTAL_BYTES:
        raise PayloadError(
            f"rendered payload exceeds {MAX_TOTAL_BYTES} bytes ({total})"
        )
    return payload


def _run_url(explicit: str | None) -> str:
    if explicit:
        return explicit
    server = os.environ.get("GITHUB_SERVER_URL", "").rstrip("/")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    run = os.environ.get("GITHUB_RUN_ID", "")
    if server and repo and run:
        return f"{server}/{repo}/actions/runs/{run}"
    return "local"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pr-number", required=True, type=int)
    parser.add_argument("--event", required=True, choices=EVENTS)
    parser.add_argument("--reviewer-name", required=True)
    parser.add_argument("--reviewer-model", required=True)
    parser.add_argument("--reviewer-model-source", default=None)
    parser.add_argument("--head-sha", required=True)
    parser.add_argument("--body-file", default=None, help="Defaults to REVIEW_BODY")
    parser.add_argument(
        "--comments-json", default=None, help="Defaults to COMMENTS_JSON"
    )
    parser.add_argument(
        "--changed-files-file",
        default=None,
        help="Newline-separated changed paths (both sides of a rename); required for APPROVE",
    )
    parser.add_argument(
        "--changed-files",
        default=None,
        help="Newline-separated changed paths supplied inline; overrides --changed-files-file",
    )
    parser.add_argument(
        "--diff-file",
        default=None,
        help="Unified PR diff used to validate comment anchors; '-' reads stdin",
    )
    parser.add_argument(
        "--dispatcher", default=None, help="Defaults to GITHUB_TRIGGERING_ACTOR"
    )
    parser.add_argument("--run-url", default=None)
    parser.add_argument("--idempotency-key", default=None)
    parser.add_argument(
        "--output", default=None, help="Write JSON here instead of stdout"
    )
    parser.add_argument(
        "--check", action="store_true", help="Validate only; do not emit the payload"
    )
    args = parser.parse_args(argv)

    body = (
        _read(args.body_file) if args.body_file else os.environ.get("REVIEW_BODY", "")
    )
    comments_json = (
        args.comments_json
        if args.comments_json is not None
        else os.environ.get("COMMENTS_JSON", "")
    )
    changed_files = (
        parse_changed_files(args.changed_files)
        if args.changed_files is not None
        else read_changed_files(args.changed_files_file)
    )
    diff_text = _read(args.diff_file)
    dispatcher = (
        args.dispatcher
        or os.environ.get("GITHUB_TRIGGERING_ACTOR")
        or os.environ.get("GITHUB_ACTOR")
        or os.environ.get("USER")
        or "local-operator"
    )
    try:
        payload = build_payload(
            pr_number=args.pr_number,
            event=args.event,
            reviewer_name=args.reviewer_name,
            reviewer_model=args.reviewer_model,
            reviewer_model_source=args.reviewer_model_source,
            head_sha=args.head_sha,
            body=body,
            comments_json=comments_json,
            changed_files=changed_files,
            dispatcher=dispatcher,
            run_url=_run_url(args.run_url),
            idempotency_key=args.idempotency_key,
            diff_text=diff_text,
        )
    except PayloadError as exc:
        parser.exit(2, f"app-review-payload: {exc}\n")
    if args.check:
        print("ok")
        return 0
    rendered = json.dumps(payload, indent=2) + "\n"
    if args.output:
        Path(args.output).write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
