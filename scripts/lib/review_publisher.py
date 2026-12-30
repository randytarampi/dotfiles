"""Trusted publisher planner for independent formal review lanes.

Pure side-effect-free contract. Workflows must supply fresh exact head/base and
complete review history, mint only the lane's downscoped App token, call this
planner immediately before a serialized POST, and reconcile exact existing
reviews before any retry. No network, token or workflow activation lives here.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime

import review_publication as publication
import woofbot_review_guard as guard

STATE_FOR_EVENT = {
    "APPROVE": "APPROVED",
    "REQUEST_CHANGES": "CHANGES_REQUESTED",
    "COMMENT": "COMMENTED",
}
HEX40 = re.compile(r"^[0-9a-f]{40}$")


class PublisherError(ValueError):
    """Publisher inputs, history or reconciliation state are not trusted."""


def _body_digest(body: str) -> str:
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _positive_int(value: object, field: str) -> int:
    if type(value) is not int or value <= 0:
        raise PublisherError(field + " must be a positive integer")
    return value


def _hex40(value: object, field: str) -> str:
    if not isinstance(value, str) or not HEX40.fullmatch(value):
        raise PublisherError(field + " must be a 40-hex revision")
    return value


def _aware_now(now: object) -> datetime:
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise PublisherError("publisher requires an aware current time")
    return now


def _require_complete_history(reviews: object, history_complete: object) -> list:
    if not isinstance(reviews, list) or type(history_complete) is not bool:
        raise PublisherError("publisher history inputs are invalid")
    if not history_complete:
        raise PublisherError("review history pagination is incomplete")
    return reviews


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


def _base_plan(
    proposal: dict,
    lane_id: str,
    login: str,
    numeric: int,
    context: dict,
) -> dict:
    return {
        "proposal": proposal,
        "lane": lane_id,
        "signer": login,
        "signer_id": numeric,
        "head_sha": context["head_sha"],
        "base_sha": context["base_sha"],
    }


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
    verified_receipts: tuple | list = (),
    owner_reconciliation: dict | None = None,
) -> dict:
    """Plan one serialized publication step from complete trusted history."""
    review_list = _require_complete_history(reviews, history_complete)
    current_time = _aware_now(now)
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
    login = lane["app"]["bot_login"]
    numeric = lane["app"]["bot_id"]
    base = _base_plan(proposal, lane_id, login, numeric, context)
    if proposal["event"] == "NONE" or proposal["request"] is None:
        return {
            **base,
            "action": "none",
            "reason": proposal["reason"],
            "request": None,
            "idempotency_key": None,
            "review_id": None,
        }
    request = proposal["request"]
    event = request["event"]
    state = STATE_FOR_EVENT[event]
    head = request["commit_id"]
    body_digest = _body_digest(request["body"])
    snapshot = publication.build_snapshot(registry, lane_id, context=context)

    if event == "APPROVE":
        try:
            ledger = guard.build_ledger(
                review_list,
                expected_login=login,
                expected_id=numeric,
                verified_receipts=tuple(verified_receipts),
                now=current_time,
            )
        except guard.ReviewGuardError as exc:
            raise PublisherError(str(exc)) from exc
        if ledger["active_blockers"]:
            if owner_reconciliation is None:
                return {
                    **base,
                    "action": "none",
                    "reason": "same-signer active blockers require verified receipt or owner reconciliation",
                    "request": None,
                    "idempotency_key": None,
                    "review_id": None,
                }
            try:
                guard.evaluate_guard(
                    review_list,
                    event=event,
                    payload=request,
                    expected_login=login,
                    expected_id=numeric,
                    verified_receipts=tuple(verified_receipts),
                    owner_reconciliation=owner_reconciliation,
                    now=current_time,
                )
            except guard.ReviewGuardError as exc:
                raise PublisherError(str(exc)) from exc
        elif owner_reconciliation is not None:
            try:
                guard.evaluate_guard(
                    review_list,
                    event=event,
                    payload=request,
                    expected_login=login,
                    expected_id=numeric,
                    verified_receipts=tuple(verified_receipts),
                    owner_reconciliation=owner_reconciliation,
                    now=current_time,
                )
            except guard.ReviewGuardError as exc:
                raise PublisherError(str(exc)) from exc
    elif owner_reconciliation is not None:
        raise PublisherError("only an APPROVE can reconcile prior blocking reviews")

    existing_same_head = [
        review
        for review in review_list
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
        review_id = exact_matches[0].get("id")
        if type(review_id) is not int or review_id <= 0:
            return {
                **base,
                "action": "none",
                "reason": "existing review has invalid identity; reconcile explicitly",
                "request": None,
                "idempotency_key": None,
                "review_id": None,
            }
        return {
            **base,
            "action": "existing",
            "reason": "identical signer review already exists at exact head",
            "request": request,
            "idempotency_key": key,
            "review_id": review_id,
        }
    if existing_same_head:
        return {
            **base,
            "action": "none",
            "reason": "existing or conflicting signer review at exact head; reconcile explicitly",
            "request": None,
            "idempotency_key": None,
            "review_id": existing_same_head[0].get("id"),
        }
    return {
        **base,
        "action": "publish",
        "reason": proposal["reason"],
        "request": request,
        "idempotency_key": key,
        "review_id": None,
    }


def _request_fields(plan: dict) -> tuple[dict, str, str, int, str]:
    request = plan.get("request")
    if (
        not isinstance(request, dict)
        or request.get("event") not in STATE_FOR_EVENT
        or not isinstance(request.get("body"), str)
        or not isinstance(request.get("commit_id"), str)
    ):
        raise PublisherError("publication plan request is invalid")
    login = plan.get("signer")
    numeric = plan.get("signer_id")
    if not isinstance(login, str) or type(numeric) is not int or numeric <= 0:
        raise PublisherError("publication plan signer is invalid")
    head = _hex40(request["commit_id"], "request commit_id")
    _hex40(plan.get("base_sha"), "plan base_sha")
    if plan.get("head_sha") != head:
        raise PublisherError("publication plan head does not match request")
    return request, login, numeric, _body_digest(request["body"]), head


def _current_eligibility(
    plan: dict,
    reviews: list[dict],
    *,
    event: str,
    login: str,
    numeric: int,
    current_head_sha: str,
    current_base_sha: str,
    now: datetime,
    owner_reconciliation: dict | None = None,
    verified_receipts: tuple | list = (),
    confirmed_review_id: int | None = None,
) -> tuple[str, list[int]]:
    if current_head_sha != plan["head_sha"] or current_base_sha != plan["base_sha"]:
        return "stale", []
    if event != "APPROVE":
        return "unknown", []
    try:
        ledger = guard.build_ledger(
            reviews,
            expected_login=login,
            expected_id=numeric,
            verified_receipts=tuple(verified_receipts),
            now=now,
        )
    except guard.ReviewGuardError as exc:
        raise PublisherError(str(exc)) from exc
    blockers = ledger["active_blockers"]
    if not blockers:
        return "eligible", []
    if owner_reconciliation is not None and type(confirmed_review_id) is int:
        request = plan.get("request") or {}
        prior = [
            item
            for item in reviews
            if not isinstance(item, dict) or item.get("id") != confirmed_review_id
        ]
        try:
            guard.evaluate_guard(
                prior,
                event="APPROVE",
                payload=request,
                expected_login=login,
                expected_id=numeric,
                verified_receipts=tuple(verified_receipts),
                owner_reconciliation=owner_reconciliation,
                now=now,
            )
        except guard.ReviewGuardError:
            pass
        else:
            cleared = {item for item in owner_reconciliation["blocker_ids"]}
            if set(blockers) <= cleared:
                return "eligible", []
    return "blocked", blockers


def reconcile_lost_post(
    plan: dict,
    reviews: list[dict],
    *,
    history_complete: bool,
    current_head_sha: str,
    current_base_sha: str,
    now: datetime,
    owner_reconciliation: dict | None = None,
    verified_receipts: tuple | list = (),
) -> dict:
    """Classify an ambiguous POST by fresh complete history and exact identity.

    Current head/base and history are supplied by the trusted caller after
    GitHub readback; this pure module cannot fetch them itself. Publication
    existence and current merge eligibility are reported separately.
    """
    if not isinstance(plan, dict) or plan.get("action") not in {
        "publish",
        "existing",
        "none",
    }:
        raise PublisherError("publication plan is invalid")
    review_list = _require_complete_history(reviews, history_complete)
    fresh_head = _hex40(current_head_sha, "current_head_sha")
    fresh_base = _hex40(current_base_sha, "current_base_sha")
    current_time = _aware_now(now)
    action = plan["action"]
    if action == "none":
        return {
            "status": "not_applicable",
            "publication_confirmed": False,
            "eligibility": "unknown",
            "review_id": None,
            "retry_allowed": False,
        }
    request, login, numeric, digest, head = _request_fields(plan)
    state = STATE_FOR_EVENT[request["event"]]
    if action == "existing":
        review_id = plan.get("review_id")
        if type(review_id) is not int or review_id <= 0:
            raise PublisherError("invalid existing review identity")
        by_id = [
            item
            for item in review_list
            if isinstance(item, dict) and item.get("id") == review_id
        ]
        if len(by_id) != 1:
            return {
                "status": "not_found",
                "publication_confirmed": False,
                "eligibility": "unknown",
                "review_id": review_id,
                "retry_allowed": False,
                "note": "existing-plan review is absent or not unique in complete history",
            }
        same_head = [
            item
            for item in review_list
            if _is_signer(item, login, numeric)
            and item.get("commit_id") == head
            and item.get("state") == state
        ]
        exact_matches = [
            item
            for item in same_head
            if isinstance(item.get("body"), str)
            and _body_digest(item["body"]) == digest
        ]
        review = by_id[0]
        exact = (
            _is_signer(review, login, numeric)
            and review.get("commit_id") == head
            and review.get("state") == state
            and isinstance(review.get("body"), str)
            and _body_digest(review["body"]) == digest
        )
        if len(same_head) != 1 or len(exact_matches) != 1 or not exact:
            return {
                "status": "not_eligible",
                "publication_confirmed": False,
                "eligibility": "blocked",
                "review_id": review_id,
                "retry_allowed": False,
                "note": "historical review is not a unique exact current-head approval",
            }
    else:
        same_head = [
            item
            for item in review_list
            if _is_signer(item, login, numeric)
            and item.get("commit_id") == head
            and item.get("state") == state
        ]
        exact_matches = [
            item
            for item in same_head
            if isinstance(item.get("body"), str)
            and _body_digest(item["body"]) == digest
        ]
        if len(same_head) != 1 or len(exact_matches) != 1:
            if same_head:
                return {
                    "status": "ambiguous",
                    "publication_confirmed": False,
                    "eligibility": "unknown",
                    "review_id": same_head[0].get("id"),
                    "retry_allowed": False,
                }
            return {
                "status": "not_found",
                "publication_confirmed": False,
                "eligibility": "unknown",
                "review_id": None,
                "retry_allowed": False,
                "note": "explicit owner reconciliation required before any retry",
            }
    confirmed_id = _positive_int(
        exact_matches[0].get("id"), "confirmed review identity"
    )
    eligibility, blockers = _current_eligibility(
        plan,
        review_list,
        event=request["event"],
        login=login,
        numeric=numeric,
        current_head_sha=fresh_head,
        current_base_sha=fresh_base,
        now=current_time,
        owner_reconciliation=owner_reconciliation,
        verified_receipts=verified_receipts,
        confirmed_review_id=confirmed_id,
    )
    return {
        "status": "already_published",
        "publication_confirmed": True,
        "eligibility": eligibility,
        "review_id": confirmed_id,
        "blockers": blockers,
        "retry_allowed": False,
        "reason": (
            "exact publication confirmed; current eligibility blocked"
            if eligibility == "blocked"
            else "exact publication confirmed"
        ),
    }
