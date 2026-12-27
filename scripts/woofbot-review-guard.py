#!/usr/bin/env python3
"""Fail closed when Woofbot's shared local signer has uncleared blockers.

Called only from the owner-authenticated, trusted app-review workflow. This
script checks signed review history and does not authenticate the owner itself.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

MARKER_TOKEN = "woofbot-supersedes"  # nosec B105
RECEIPT = re.compile(
    r"\n\n\*\*Owner-authorized blocker supersession:\*\* "
    r"((?:#[1-9][0-9]*(?:, #[1-9][0-9]*)*))\n\n"
    r"\*\*Reason:\*\* ([^\r\n<>]+)\n\n"
    r"<!-- woofbot-supersedes:v2 ids=([1-9][0-9]*(?:,[1-9][0-9]*)*) -->\s*\Z"
)
RECEIPT_EPOCH = datetime(2026, 12, 27, tzinfo=timezone.utc)
GENERIC_REASON = re.compile(
    r"^(?:ok(?:ay)?|fixed|resolved|done|lgtm|approved|looks good|all good|"
    r"please merge|merge|ship it|ready|"
    r"(?:fixed|resolved|addressed|done)\s+(?:the\s+)?"
    r"(?:issue|problem|blocker|findings?|review|it))[\s.!]*$",
    re.IGNORECASE,
)
MAX_REVIEWS = 3000
MAX_BODY_BYTES = 60_000
MAX_TOTAL_BYTES = 60_000


class ReviewGuardError(ValueError):
    """Review history or the proposed supersession cannot be trusted."""


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ReviewGuardError("duplicate JSON property in review history")
        result[key] = value
    return result


def parse_pages(raw: str) -> list[dict]:
    """Accept the concatenated JSON arrays emitted by gh api --paginate."""
    decoder = json.JSONDecoder(object_pairs_hook=_unique_object)
    pos = 0
    reviews: list[dict] = []
    while pos < len(raw):
        while pos < len(raw) and raw[pos].isspace():
            pos += 1
        if pos == len(raw):
            break
        try:
            page, pos = decoder.raw_decode(raw, pos)
        except json.JSONDecodeError as exc:
            raise ReviewGuardError("invalid or truncated review history") from exc
        if not isinstance(page, list) or not all(isinstance(r, dict) for r in page):
            raise ReviewGuardError("review history must contain JSON arrays of objects")
        reviews.extend(page)
        if len(reviews) >= MAX_REVIEWS:
            raise ReviewGuardError("review history reached the safe pagination limit")
    if not raw.strip():
        raise ReviewGuardError("review history is empty or unavailable")
    return reviews


def _clean_reason(reason: str) -> str:
    clean = reason.strip()
    if (
        len(clean) < 10
        or len(clean) > 400
        or len(clean.split()) < 3
        or GENERIC_REASON.fullmatch(clean)
        or any(c in clean for c in "\r\n<>")
        or "woofbot-" in clean.lower()
    ):
        raise ReviewGuardError("supersession requires a safe, specific owner reason")
    return clean


def _supersession_ids(
    review: dict,
    *,
    pending: set[int],
    dismissed: set[int],
    seen_signer_ids: set[int],
) -> list[int]:
    """Validate a structured supersession receipt on an earlier approval."""
    body = review["body"]
    if MARKER_TOKEN not in body:
        return []
    review_id = review["id"]
    if body.count(MARKER_TOKEN) != 1:
        raise ReviewGuardError("ambiguous or duplicated supersession marker")
    commit = review.get("commit_id")
    if (
        not isinstance(commit, str)
        or "woofbot-review:v1 key=" not in body
        or f"**Head:** `{commit}`" not in body
    ):
        raise ReviewGuardError(
            "supersession receipt lacks trusted workflow marker or matching head"
        )
    submitted = review.get("submitted_at")
    try:
        submitted_at = datetime.fromisoformat(
            submitted.replace("Z", "+00:00") if isinstance(submitted, str) else ""
        )
    except ValueError as exc:
        raise ReviewGuardError(
            "supersession receipt lacks a valid submission timestamp"
        ) from exc
    if submitted_at.tzinfo is None or submitted_at < RECEIPT_EPOCH:
        raise ReviewGuardError(
            "supersession receipt predates the verified rollout boundary; "
            "owner reconciliation is required"
        )
    match = RECEIPT.search(body)
    if match is None:
        raise ReviewGuardError(
            "untrusted or legacy supersession marker requires owner reconciliation"
        )
    header_ids = [int(item) for item in re.findall(r"#([0-9]+)", match.group(1))]
    marker_ids = [int(item) for item in match.group(3).split(",")]
    if header_ids != marker_ids:
        raise ReviewGuardError("supersession header and marker IDs disagree")
    if marker_ids != sorted(marker_ids) or len(set(marker_ids)) != len(marker_ids):
        raise ReviewGuardError("supersession IDs are duplicated or unsorted")
    if any(item >= review_id for item in marker_ids):
        raise ReviewGuardError("supersession points to a future review")
    if any(item not in seen_signer_ids for item in marker_ids):
        raise ReviewGuardError("supersession names a non-Woofbot or unseen review")
    missing = sorted(pending - set(marker_ids))
    if missing:
        raise ReviewGuardError(
            "supersession does not name every active Woofbot blocker: "
            + ", ".join(str(item) for item in missing)
        )
    unexpected = sorted(set(marker_ids) - (pending | dismissed))
    if unexpected:
        raise ReviewGuardError(
            "supersession names a review that is not an active or dismissed blocker: "
            + ", ".join(str(item) for item in unexpected)
        )
    _clean_reason(match.group(2))
    return marker_ids


def outstanding_blockers(
    reviews: list[dict], *, expected_login: str, expected_id: int
) -> list[int]:
    """Collect all non-dismissed, not explicitly superseded signer blockers.

    Deliberately more conservative than GitHub's last-opinionated-review gate:
    another local model sharing Woofbot may have cleared a blocker without
    independently addressing it. Only a later authenticated App approval with
    a structured supersession receipt removes that blocker from this ledger.
    """
    signer = []
    seen: set[int] = set()
    for review in reviews:
        user = review.get("user")
        if not isinstance(user, dict):
            raise ReviewGuardError("review history contains a missing actor")
        rid = review.get("id")
        if type(rid) is not int or rid <= 0:
            raise ReviewGuardError("invalid review ID in history")
        if rid in seen:
            raise ReviewGuardError("duplicated review ID in history")
        seen.add(rid)
        login, numeric = user.get("login"), user.get("id")
        if login != expected_login and numeric != expected_id:
            continue
        if login != expected_login or numeric != expected_id:
            raise ReviewGuardError("Woofbot slug and numeric actor ID disagree")
        state = review.get("state")
        if state not in {"APPROVED", "COMMENTED", "CHANGES_REQUESTED", "DISMISSED"}:
            raise ReviewGuardError("unexpected Woofbot review state")
        if state == "APPROVED" and not isinstance(review.get("body"), str):
            raise ReviewGuardError("Woofbot approval has invalid body")
        signer.append(review)

    pending: set[int] = set()
    seen_signer_ids: set[int] = set()
    dismissed = {review["id"] for review in signer if review["state"] == "DISMISSED"}
    for review in sorted(signer, key=lambda x: x["id"]):
        rid = review["id"]
        state = review["state"]
        if state == "CHANGES_REQUESTED":
            pending.add(rid)
        if state == "APPROVED":
            for blocked in _supersession_ids(
                review,
                pending=pending,
                dismissed=dismissed,
                seen_signer_ids=seen_signer_ids,
            ):
                pending.discard(blocked)
        seen_signer_ids.add(rid)
    return sorted(pending)


def parse_ids(raw: str) -> list[int]:
    try:
        values = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ReviewGuardError("supersede_review_ids must be JSON") from exc
    if not isinstance(values, list) or any(
        type(item) is not int or item <= 0 for item in values
    ):
        raise ReviewGuardError("supersede_review_ids must be positive review IDs")
    if len(set(values)) != len(values) or len(values) > 50:
        raise ReviewGuardError("duplicated or excessive supersession IDs")
    return sorted(values)


def guard(
    *,
    reviews: list[dict],
    event: str,
    ids_json: str,
    reason: str,
    expected_login: str,
    expected_id: int,
    payload: dict,
) -> dict:
    requested = parse_ids(ids_json)
    body = payload.get("body")
    if isinstance(body, str) and MARKER_TOKEN in body:
        raise ReviewGuardError(
            "incoming review body must not contain a supersession marker"
        )
    if event not in {"APPROVE", "COMMENT", "REQUEST_CHANGES"}:
        raise ReviewGuardError("unrecognized review event")
    if event != "APPROVE" and (requested or reason.strip()):
        raise ReviewGuardError("only an APPROVE can supersede prior blocking reviews")
    if event != "APPROVE":
        return payload

    pending = outstanding_blockers(
        reviews, expected_login=expected_login, expected_id=expected_id
    )
    if requested != pending:
        raise ReviewGuardError(
            "uncleared Woofbot blockers: "
            + repr(pending)
            + "; explicit owner-bound IDs must match every outstanding blocker"
        )
    if pending:
        clean = _clean_reason(reason)
        body = payload.get("body")
        if not isinstance(body, str) or "woofbot-review:v1 key=" not in body:
            raise ReviewGuardError("missing trusted Woofbot review marker")
        if payload.get("event") != "APPROVE":
            raise ReviewGuardError("payload event does not match approval request")
        receipt = ",".join(str(item) for item in pending)
        payload["body"] = (
            body
            + "\n\n**Owner-authorized blocker supersession:** "
            + ", ".join(f"#{item}" for item in pending)
            + "\n\n**Reason:** "
            + clean
            + f"\n\n<!-- woofbot-supersedes:v2 ids={receipt} -->"
        )
    elif reason.strip():
        raise ReviewGuardError("supersession reason provided without an active blocker")
    body = payload.get("body")
    if not isinstance(body, str) or len(body.encode("utf-8")) > MAX_BODY_BYTES:
        raise ReviewGuardError("supersession makes review body exceed payload limit")
    if len(json.dumps(payload).encode("utf-8")) > MAX_TOTAL_BYTES:
        raise ReviewGuardError("supersession makes review payload exceed size limit")
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--reviews-pages-file", type=Path, required=True)
    parser.add_argument("--payload-file", type=Path, required=True)
    parser.add_argument("--event", required=True)
    parser.add_argument("--supersede-review-ids", default="[]")
    parser.add_argument("--supersede-reason", default="")
    parser.add_argument("--expected-login", required=True)
    parser.add_argument("--expected-id", type=int, required=True)
    args = parser.parse_args()
    try:
        reviews = parse_pages(args.reviews_pages_file.read_text(encoding="utf-8"))
        payload = json.loads(args.payload_file.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or payload.get("event") != args.event:
            raise ReviewGuardError("review payload is invalid or event mismatched")
        updated = guard(
            reviews=reviews,
            event=args.event,
            ids_json=args.supersede_review_ids,
            reason=args.supersede_reason,
            expected_login=args.expected_login,
            expected_id=args.expected_id,
            payload=payload,
        )
        args.payload_file.write_text(
            json.dumps(updated, indent=2) + "\n", encoding="utf-8"
        )
    except (ReviewGuardError, OSError, UnicodeError, json.JSONDecodeError) as exc:
        parser.exit(2, f"woofbot-review-guard: {exc}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
