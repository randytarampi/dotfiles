"""Pure same-signer Woofbot blocker ledger, reconciliation and receipt checks.

No GitHub/network/file/CLI side effects. Workflow wiring and trusted run-origin
verification belong to the later integration slice (B0b). Callers must supply
receipts paired with externally verified origin metadata; body markers alone
never clear blockers.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone

MARKER_TOKEN = "woofbot-supersedes"  # nosec B105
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
MAX_ARTIFACT_BYTES = 100_000_000
HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
REF = re.compile(r"^refs/[A-Za-z0-9_./-]+$")
RECEIPT_SCHEMA_VERSION = 1
EVENTS = ("APPROVE", "COMMENT", "REQUEST_CHANGES")
STATES = ("APPROVED", "COMMENTED", "CHANGES_REQUESTED", "DISMISSED")

RECEIPT_KEYS = frozenset(
    {
        "schema_version",
        "blocker_ids",
        "reason",
        "evidence_sha256",
        "review_id",
        "review_state",
        "review_commit_id",
        "review_submitted_at",
        "review_body_sha256",
        "issued_at",
        "expires_at",
    }
)
VERIFICATION_KEYS = frozenset(
    {
        "artifact_id",
        "artifact_name",
        "artifact_digest",
        "artifact_size_in_bytes",
        "artifact_expired",
        "run_id",
        "run_attempt",
        "workflow_path",
        "workflow_revision",
        "run_ref",
        "event",
        "repository",
        "repository_id",
        "pr_number",
        "base_sha",
        "head_sha",
        "merge_base_sha",
        "diff_sha256",
        "owner_login",
        "owner_id",
        "rerun_actor_login",
        "rerun_actor_id",
        "publisher_job",
        "policy_version",
        "signer_login",
        "signer_id",
    }
)
RECONCILIATION_KEYS = frozenset({"blocker_ids", "reason", "evidence_sha256"})


class ReviewGuardError(ValueError):
    """Review history, receipt or reconciliation cannot be trusted."""


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ReviewGuardError("duplicate JSON property in review history")
        result[key] = value
    return result


def parse_pages(raw: str) -> list[dict]:
    """Accept concatenated JSON arrays emitted by gh api --paginate.

    The caller must obtain complete API pagination before passing pages here;
    this parser rejects malformed, duplicated-property, empty or oversized
    streams but cannot detect a syntactically valid incomplete subset.
    """
    if not isinstance(raw, str):
        raise ReviewGuardError("review history is absent")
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


def _positive_int(value: object, field: str) -> int:
    if type(value) is not int or value <= 0:
        raise ReviewGuardError(field + " must be a positive integer")
    return value


def _hex(value: object, pattern: re.Pattern[str], field: str) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ReviewGuardError(field + " has an invalid digest or revision")
    return value


def _text(value: object, field: str, *, limit: int = 400) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ReviewGuardError(field + " is missing or invalid")
    if any(ord(char) < 32 and char not in "\r\n\t" for char in value):
        raise ReviewGuardError(field + " contains control characters")
    return value


def _timestamp(value: object, field: str) -> datetime:
    if not isinstance(value, str):
        raise ReviewGuardError(field + " is missing a timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ReviewGuardError(field + " timestamp must include an offset")
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError) as exc:
        raise ReviewGuardError(field + " has an invalid timestamp") from exc


def _clean_reason(reason: object) -> str:
    if not isinstance(reason, str):
        raise ReviewGuardError("owner reconciliation requires a specific reason")
    clean = reason.strip()
    if (
        len(clean) < 10
        or len(clean) > 400
        or len(clean.split()) < 3
        or GENERIC_REASON.fullmatch(clean)
        or any(c in clean for c in "\r\n<>")
        or "woofbot-" in clean.lower()
    ):
        raise ReviewGuardError("owner reconciliation requires a safe, specific reason")
    return clean


def parse_review_chronology(
    reviews: list[dict], *, expected_login: str, expected_id: int
) -> list[dict]:
    """Validate review history and return signer reviews in API chronology."""
    if not isinstance(reviews, list):
        raise ReviewGuardError("review history must be a list")
    seen: set[int] = set()
    signer: list[tuple[datetime, int, dict]] = []
    for review in reviews:
        if not isinstance(review, dict):
            raise ReviewGuardError("review history contains a non-object review")
        rid = _positive_int(review.get("id"), "review ID")
        if rid in seen:
            raise ReviewGuardError("duplicated review ID in history")
        seen.add(rid)
        user = review.get("user")
        if not isinstance(user, dict):
            raise ReviewGuardError("review history contains a missing actor")
        login = user.get("login")
        numeric = user.get("id")
        if not isinstance(login, str) or type(numeric) is not int:
            raise ReviewGuardError("review history contains an invalid actor")
        if login != expected_login and numeric != expected_id:
            continue
        if login != expected_login or numeric != expected_id:
            raise ReviewGuardError("Woofbot slug and numeric actor ID disagree")
        state = review.get("state")
        if state not in STATES:
            raise ReviewGuardError("unexpected Woofbot review state")
        body = review.get("body")
        if not isinstance(body, str):
            raise ReviewGuardError("Woofbot review has invalid body")
        submitted = _timestamp(review.get("submitted_at"), "submitted_at")
        signer.append((submitted, rid, review))
    signer.sort(key=lambda item: (item[0], item[1]))
    groups: dict[datetime, list[dict]] = {}
    for submitted, _rid, review in signer:
        groups.setdefault(submitted, []).append(review)
    for group in groups.values():
        if len(group) > 1 and any(
            item["state"] in {"APPROVED", "CHANGES_REQUESTED"} for item in group
        ):
            raise ReviewGuardError("ambiguous same-timestamp decisive review events")
    return [item[2] for item in signer]


def _validate_verification(verification: object) -> dict:
    if not isinstance(verification, dict) or set(verification) != VERIFICATION_KEYS:
        raise ReviewGuardError("verification metadata has missing or unknown fields")
    _positive_int(verification.get("artifact_id"), "artifact ID")
    _text(verification.get("artifact_name"), "artifact name")
    _hex(verification.get("artifact_digest"), HEX64, "artifact archive digest")
    size = _positive_int(verification.get("artifact_size_in_bytes"), "artifact size")
    if size > MAX_ARTIFACT_BYTES:
        raise ReviewGuardError("artifact exceeds safe size bound")
    if type(verification.get("artifact_expired")) is not bool:
        raise ReviewGuardError("artifact expiry must be Boolean")
    if verification["artifact_expired"]:
        raise ReviewGuardError("artifact proof is expired")
    for key in (
        "run_id",
        "run_attempt",
        "repository_id",
        "pr_number",
        "owner_id",
        "rerun_actor_id",
        "signer_id",
    ):
        _positive_int(verification.get(key), "verified " + key)
    for key in ("base_sha", "head_sha", "merge_base_sha", "workflow_revision"):
        _hex(verification.get(key), HEX40, "verified " + key)
    _hex(verification.get("diff_sha256"), HEX64, "verified diff digest")
    if not isinstance(verification.get("repository"), str) or not REPO.fullmatch(
        verification["repository"]
    ):
        raise ReviewGuardError("verified repository is invalid")
    if not isinstance(verification.get("run_ref"), str) or not REF.fullmatch(
        verification["run_ref"]
    ):
        raise ReviewGuardError("verified run ref is invalid")
    for key in (
        "workflow_path",
        "event",
        "owner_login",
        "rerun_actor_login",
        "publisher_job",
        "policy_version",
        "signer_login",
    ):
        _text(verification.get(key), "verified " + key)
    if (
        verification["owner_login"] != verification["rerun_actor_login"]
        or verification["owner_id"] != verification["rerun_actor_id"]
    ):
        raise ReviewGuardError("verified rerun actor differs from original owner")
    if verification["event"] != "workflow_dispatch":
        raise ReviewGuardError("verified event is not trusted owner dispatch")
    return verification


def validate_receipt(
    receipt: object,
    *,
    review: dict,
    verification: object,
    blockers: list[int],
    now: datetime,
) -> dict:
    """Validate a canonical receipt against a separately verified origin.

    The caller must have verified the GitHub artifact identity/archive digest,
    workflow run/attempt/revision, publisher job and signer from trusted REST
    metadata. This module never trusts a caller-supplied URL or artifact name
    alone and never hashes an archive that contains this receipt.
    """
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ReviewGuardError("receipt validation requires an aware current time")
    checked = _validate_verification(verification)
    if not isinstance(receipt, dict) or set(receipt) != RECEIPT_KEYS:
        raise ReviewGuardError("receipt has missing or unknown fields")
    if type(receipt.get("schema_version")) is not int or receipt["schema_version"] != 1:
        raise ReviewGuardError("unsupported review receipt version")
    _hex(receipt.get("evidence_sha256"), HEX64, "evidence")
    _hex(receipt.get("review_body_sha256"), HEX64, "review body")
    _clean_reason(receipt.get("reason"))
    raw_blockers = receipt.get("blocker_ids")
    if (
        not isinstance(raw_blockers, list)
        or any(type(item) is not int or item <= 0 for item in raw_blockers)
        or raw_blockers != sorted(set(raw_blockers))
    ):
        raise ReviewGuardError("receipt blocker IDs are duplicated or unsorted")
    if raw_blockers != sorted(blockers):
        raise ReviewGuardError("receipt does not name the complete active blocker set")
    review_id = _positive_int(review.get("id"), "review ID")
    if receipt.get("review_id") != review_id:
        raise ReviewGuardError("receipt does not match the canonical review ID")
    if receipt.get("review_state") != "APPROVED" or review.get("state") not in {
        "APPROVED",
        "DISMISSED",
    }:
        raise ReviewGuardError(
            "receipt must bind an APPROVED or historically dismissed APPROVED review"
        )
    if receipt.get("review_commit_id") != review.get("commit_id"):
        raise ReviewGuardError("receipt does not match the review commit")
    if review.get("commit_id") != checked["head_sha"]:
        raise ReviewGuardError("review commit does not match the trusted head")
    review_submitted = _timestamp(review.get("submitted_at"), "review submitted_at")
    if (
        _timestamp(receipt.get("review_submitted_at"), "receipt review_submitted_at")
        != review_submitted
    ):
        raise ReviewGuardError("receipt does not match the review server timestamp")
    if review_submitted > now.astimezone(timezone.utc):
        raise ReviewGuardError("review timestamp is in the future")
    user = review.get("user")
    if not isinstance(user, dict):
        raise ReviewGuardError("review actor is missing")
    if (
        user.get("login") != checked["signer_login"]
        or user.get("id") != checked["signer_id"]
    ):
        raise ReviewGuardError("receipt signer does not match the review actor")
    body = review.get("body")
    if not isinstance(body, str):
        raise ReviewGuardError("review body is invalid")
    if (
        hashlib.sha256(body.encode("utf-8")).hexdigest()
        != receipt["review_body_sha256"]
    ):
        raise ReviewGuardError("receipt review body digest mismatch")
    issued = _timestamp(receipt.get("issued_at"), "issued_at")
    expires = _timestamp(receipt.get("expires_at"), "expires_at")
    if expires <= issued:
        raise ReviewGuardError("receipt expiry is not after issue time")
    if issued > now.astimezone(timezone.utc):
        raise ReviewGuardError("receipt was issued in the future")
    if now.astimezone(timezone.utc) >= expires:
        raise ReviewGuardError("receipt proof is expired")
    return receipt


def build_ledger(
    reviews: list[dict],
    *,
    expected_login: str,
    expected_id: int,
    verified_receipts: list[tuple[dict, dict]] = (),
    now: datetime | None = None,
) -> dict:
    """Build the explicit active-blocker ledger without trusting body markers."""
    ordered = parse_review_chronology(
        reviews, expected_login=expected_login, expected_id=expected_id
    )
    receipt_map: dict[int, tuple[dict, dict]] = {}
    for entry in verified_receipts:
        if not isinstance(entry, (tuple, list)) or len(entry) != 2:
            raise ReviewGuardError(
                "verified receipt must pair receipt and verification metadata"
            )
        receipt, verification = entry
        if not isinstance(receipt, dict):
            raise ReviewGuardError("receipt must be an object")
        rid = _positive_int(receipt.get("review_id"), "receipt review ID")
        if rid in receipt_map:
            raise ReviewGuardError("duplicated receipt for review")
        receipt_map[rid] = (receipt, verification)
    signer_ids = {review["id"] for review in ordered}
    if any(rid not in signer_ids for rid in receipt_map):
        raise ReviewGuardError("receipt names an unknown or foreign review")
    if receipt_map and now is None:
        raise ReviewGuardError("receipt verification context is missing")

    pending: set[int] = set()
    issues: list[dict] = []
    for review in ordered:
        rid = review["id"]
        state = review["state"]
        body = review["body"]
        if state == "CHANGES_REQUESTED":
            pending.add(rid)
        if state in {"APPROVED", "DISMISSED"} and rid in receipt_map:
            receipt, verification = receipt_map[rid]
            try:
                validate_receipt(
                    receipt,
                    review=review,
                    verification=verification,
                    blockers=sorted(pending),
                    now=now,
                )
            except ReviewGuardError as exc:
                issues.append({"review_id": rid, "issue": str(exc)})
                if MARKER_TOKEN in body:
                    issues.append(
                        {
                            "review_id": rid,
                            "issue": "untrusted supersession marker; owner reconciliation required",
                        }
                    )
            else:
                pending.clear()
        elif MARKER_TOKEN in body:
            issues.append(
                {
                    "review_id": rid,
                    "issue": "untrusted supersession marker; owner reconciliation required",
                }
            )
    return {
        "active_blockers": sorted(pending),
        "issues": issues,
        "ordered_review_ids": [review["id"] for review in ordered],
    }


def outstanding_blockers(
    reviews: list[dict],
    *,
    expected_login: str,
    expected_id: int,
    verified_receipts: list[tuple[dict, dict]] = (),
    now: datetime | None = None,
) -> list[int]:
    return build_ledger(
        reviews,
        expected_login=expected_login,
        expected_id=expected_id,
        verified_receipts=verified_receipts,
        now=now,
    )["active_blockers"]


def _validate_reconciliation(obj: object, active: list[int]) -> None:
    if not isinstance(obj, dict) or set(obj) != RECONCILIATION_KEYS:
        raise ReviewGuardError("owner reconciliation has missing or unknown fields")
    ids = obj.get("blocker_ids")
    if (
        not isinstance(ids, list)
        or any(type(item) is not int or item <= 0 for item in ids)
        or ids != sorted(set(ids))
    ):
        raise ReviewGuardError("owner reconciliation IDs are duplicated or unsorted")
    if ids != sorted(active):
        raise ReviewGuardError(
            "owner reconciliation must name every active Woofbot blocker exactly"
        )
    _clean_reason(obj.get("reason"))
    _hex(obj.get("evidence_sha256"), HEX64, "reconciliation evidence")


def evaluate_guard(
    reviews: list[dict],
    *,
    event: str,
    payload: dict,
    expected_login: str,
    expected_id: int,
    verified_receipts: list[tuple[dict, dict]] = (),
    owner_reconciliation: dict | None = None,
    now: datetime | None = None,
) -> dict:
    """Return the unchanged payload if the event may proceed, else fail closed.

    A verified receipt or explicit owner reconciliation never edits the model
    review body; the trusted publisher records the receipt separately.
    """
    if event not in EVENTS:
        raise ReviewGuardError("unrecognized review event")
    if not isinstance(payload, dict) or payload.get("event") != event:
        raise ReviewGuardError("review payload is invalid or event mismatched")
    body = payload.get("body")
    if not isinstance(body, str):
        raise ReviewGuardError("review payload body is missing")
    if MARKER_TOKEN in body:
        raise ReviewGuardError(
            "incoming review body must not contain a supersession marker"
        )
    if event != "APPROVE":
        if owner_reconciliation is not None:
            raise ReviewGuardError(
                "only an APPROVE can reconcile prior blocking reviews"
            )
        return payload
    if len(body.encode("utf-8")) > MAX_BODY_BYTES:
        raise ReviewGuardError("review body exceeds payload limit")
    if len(json.dumps(payload).encode("utf-8")) > MAX_TOTAL_BYTES:
        raise ReviewGuardError("review payload exceeds size limit")
    ledger = build_ledger(
        reviews,
        expected_login=expected_login,
        expected_id=expected_id,
        verified_receipts=verified_receipts,
        now=now,
    )
    active = ledger["active_blockers"]
    if active:
        if owner_reconciliation is None:
            raise ReviewGuardError(
                "uncleared Woofbot blockers: "
                + repr(active)
                + "; verified owner receipt or explicit reconciliation is required"
            )
        _validate_reconciliation(owner_reconciliation, active)
        return payload
    if owner_reconciliation is not None:
        raise ReviewGuardError("reconciliation provided without an active blocker")
    return payload
