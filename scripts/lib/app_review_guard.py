"""Trusted ordinary Woofbot guard integration helpers.

The ordinary app-review workflow uses the same pure blocker ledger and owner
reconciliation contract as formal publishers. No model output can choose the
event, marker trust or recovery scope; the workflow supplies the exact payload
and complete review history.
"""

from __future__ import annotations

import re
from datetime import datetime

import woofbot_review_guard as guard

REVIEW_KEY = re.compile(r"woofbot-review:v1 key=(\S+)")


class AppReviewGuardError(ValueError):
    """Ordinary Woofbot review cannot proceed without safe recovery evidence."""


def parse_blocker_ids(raw: str | None) -> list[int]:
    if raw is None or not raw.strip():
        return []
    parts = [item.strip() for item in raw.split(",")]
    if any(not re.fullmatch(r"[1-9][0-9]*", item) for item in parts):
        raise AppReviewGuardError("recovery blocker IDs must be positive integers")
    parsed = sorted({int(item) for item in parts})
    if not parsed:
        raise AppReviewGuardError("recovery blocker IDs are empty")
    return parsed


def owner_reconciliation(
    blocker_ids: str | None,
    reason: str | None,
    evidence_sha256: str | None,
) -> dict | None:
    values = (blocker_ids, reason, evidence_sha256)
    if not any(value and value.strip() for value in values):
        return None
    if not all(value and value.strip() for value in values):
        raise AppReviewGuardError(
            "owner recovery requires blocker IDs, reason and evidence digest together"
        )
    return {
        "blocker_ids": parse_blocker_ids(blocker_ids),
        "reason": reason,
        "evidence_sha256": evidence_sha256,
    }


def evaluate_payload(
    payload: dict,
    raw_reviews: str,
    *,
    expected_login: str,
    expected_id: int,
    reconciliation: dict | None = None,
    verified_receipts: tuple | list = (),
    now: datetime | None = None,
) -> int:
    if not isinstance(payload, dict) or payload.get("event") not in guard.EVENTS:
        raise AppReviewGuardError("review payload event is invalid")
    reviews = guard.parse_pages(raw_reviews)
    guard.evaluate_guard(
        reviews,
        event=payload["event"],
        payload=payload,
        expected_login=expected_login,
        expected_id=expected_id,
        owner_reconciliation=reconciliation,
        verified_receipts=tuple(verified_receipts),
        now=now,
    )
    return len(reviews)


def review_key(body: object) -> str:
    if not isinstance(body, str):
        raise AppReviewGuardError("review payload body is invalid")
    match = REVIEW_KEY.search(body)
    if not match:
        raise AppReviewGuardError("review payload is missing the Woofbot marker key")
    return match.group(1)


def duplicate_review_id(
    payload: dict,
    reviews: list[dict],
    *,
    expected_login: str,
    expected_id: int,
) -> int | None:
    body = payload.get("body")
    key = review_key(body)
    marker = "woofbot-review:v1 key=" + key + " "
    for review in reviews:
        if not isinstance(review, dict):
            continue
        user = review.get("user")
        if not isinstance(user, dict) or (
            user.get("login") != expected_login or user.get("id") != expected_id
        ):
            continue
        review_body = review.get("body")
        if isinstance(review_body, str) and marker in review_body:
            review_id = review.get("id")
            return review_id if type(review_id) is int else None
    return None
