"""Trusted publisher planner for independent formal review lanes.

Pure side-effect-free contract. Workflows must re-read complete history and
current PR state, mint only the lane's downscoped App token, call this planner
immediately before a serialized POST, and reconcile exact existing reviews
before any retry. No network, token or workflow activation lives here.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

import review_publication as publication
import woofbot_review_guard as guard

STATE_FOR_EVENT = {
    "APPROVE": "APPROVED",
    "REQUEST_CHANGES": "CHANGES_REQUESTED",
    "COMMENT": "COMMENTED",
}


class PublisherError(ValueError):
    """Publisher inputs, history or reconciliation state are not trusted."""


def _body_digest(body: str) -> str:
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _is_signer(review: object, login: str, numeric: int) -> bool:
    if not isinstance(review, dict):
        return False
    user = review.get("user")
    return (
        isinstance(user, dict)
        and user.get("login") == login
        and user.get("id") == numeric
    )


def idempotency_key(
    registry: dict, lane: dict, snapshot: dict, event: str, body: str
) -> str:
    payload = {
        "policy_revision": registry["policy_revision"],
        "lane_id": lane["lane_id"],
        "method": lane["method"],
        "signer_slug": lane["app"]["slug"],
        "signer_bot_id": lane["app"]["bot_id"],
        "repository": snapshot["repository"],
        "pr_number": snapshot["pr_number"],
        "head_sha": snapshot["head_sha"],
        "base_sha": snapshot["base_sha"],
        "diff_sha256": snapshot["diff_sha256"],
        "policy_sha": snapshot["policy_sha"],
        "event": event,
        "body_sha256": _body_digest(body),
    }
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def plan_publication(
    registry: dict,
    *,
    lane_id: str,
    model_output: str | None,
    observed_status: str,
    context: dict,
    observed_actor_login: str,
    observed_actor_id: int,
    reviews: list[dict],
    history_complete: bool,
    now: datetime,
) -> dict:
    """Plan one serialized publication step from complete trusted history."""
    if not isinstance(reviews, list) or type(history_complete) is not bool:
        raise PublisherError("publisher history inputs are invalid")
    if not history_complete:
        raise PublisherError("review history pagination is incomplete")
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise PublisherError("publisher requires an aware current time")
    lane = publication.lane_for(registry, lane_id)
    proposal = publication.propose_publication(
        registry,
        lane_id=lane_id,
        model_output=model_output,
        observed_status=observed_status,
        context=context,
        observed_actor_login=observed_actor_login,
        observed_actor_id=observed_actor_id,
    )
    if proposal["event"] == "NONE" or proposal["request"] is None:
        return {
            "action": "none",
            "reason": proposal["reason"],
            "request": None,
            "idempotency_key": None,
            "review_id": None,
            "proposal": proposal,
            "lane": lane_id,
            "signer": lane["app"]["bot_login"],
            "signer_id": lane["app"]["bot_id"],
        }
    request = proposal["request"]
    event = request["event"]
    state = STATE_FOR_EVENT[event]
    login = lane["app"]["bot_login"]
    numeric = lane["app"]["bot_id"]
    head = request["commit_id"]
    body_digest = _body_digest(request["body"])

    snapshot = publication.build_snapshot(registry, lane_id, context=context)
    if event == "APPROVE":
        ledger = guard.build_ledger(
            reviews,
            expected_login=login,
            expected_id=numeric,
            verified_receipts=(),
            now=now,
        )
        if ledger["active_blockers"]:
            return {
                "action": "none",
                "reason": "same-signer active blockers require verified receipt or owner reconciliation",
                "request": None,
                "idempotency_key": None,
                "review_id": None,
                "proposal": proposal,
                "lane": lane_id,
                "signer": login,
                "signer_id": numeric,
            }
    existing_same_head = [
        review
        for review in reviews
        if _is_signer(review, login, numeric)
        and review.get("commit_id") == head
        and review.get("state") == state
    ]
    exact_matches = [
        review
        for review in existing_same_head
        if isinstance(review.get("body"), str)
        and _body_digest(review["body"]) == body_digest
    ]
    key = idempotency_key(registry, lane, snapshot, event, request["body"])
    if len(exact_matches) == 1 and len(existing_same_head) == 1:
        return {
            "action": "existing",
            "reason": "identical signer review already exists at exact head",
            "request": None,
            "idempotency_key": key,
            "review_id": exact_matches[0].get("id"),
            "proposal": proposal,
            "lane": lane_id,
            "signer": login,
            "signer_id": numeric,
        }
    if existing_same_head:
        return {
            "action": "none",
            "reason": "existing or conflicting signer review at exact head; reconcile explicitly",
            "request": None,
            "idempotency_key": None,
            "review_id": existing_same_head[0].get("id"),
            "proposal": proposal,
            "lane": lane_id,
            "signer": login,
            "signer_id": numeric,
        }
    return {
        "action": "publish",
        "reason": proposal["reason"],
        "request": request,
        "idempotency_key": key,
        "review_id": None,
        "proposal": proposal,
        "lane": lane_id,
        "signer": login,
        "signer_id": numeric,
    }


def reconcile_lost_post(
    plan: dict, reviews: list[dict], *, history_complete: bool
) -> dict:
    """Classify an ambiguous POST response by exact existing review readback."""
    if not isinstance(plan, dict) or plan.get("action") not in {
        "publish",
        "existing",
        "none",
    }:
        raise PublisherError("publication plan is invalid")
    if not isinstance(reviews, list) or type(history_complete) is not bool:
        raise PublisherError("reconciliation requires complete review history")
    if not history_complete:
        raise PublisherError("review history pagination is incomplete")
    action = plan["action"]
    if action == "none":
        return {"status": "not_applicable", "retry_allowed": False}
    if action == "existing":
        return {
            "status": "already_published",
            "review_id": plan.get("review_id"),
            "retry_allowed": False,
        }
    request = plan.get("request")
    if (
        not isinstance(request, dict)
        or request.get("event") not in STATE_FOR_EVENT
        or not isinstance(request.get("body"), str)
        or not isinstance(request.get("commit_id"), str)
    ):
        raise PublisherError("publication plan request is invalid")
    state = STATE_FOR_EVENT[request["event"]]
    login = plan.get("signer")
    numeric = plan.get("signer_id")
    if not isinstance(login, str) or type(numeric) is not int:
        raise PublisherError("publication plan signer is invalid")
    digest = _body_digest(request["body"])
    same_head = [
        review
        for review in reviews
        if _is_signer(review, login, numeric)
        and review.get("commit_id") == request["commit_id"]
        and review.get("state") == state
    ]
    exact_matches = [
        review
        for review in same_head
        if isinstance(review.get("body"), str)
        and _body_digest(review["body"]) == digest
    ]
    if len(same_head) == 1 and len(exact_matches) == 1:
        return {
            "status": "already_published",
            "review_id": exact_matches[0].get("id"),
            "retry_allowed": False,
        }
    if same_head:
        return {
            "status": "ambiguous",
            "review_id": same_head[0].get("id"),
            "retry_allowed": False,
        }
    return {
        "status": "not_found",
        "retry_allowed": False,
        "note": "explicit owner reconciliation required before any retry",
    }
