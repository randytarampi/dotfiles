"""Same-signer blocker and owner supersession regressions."""

import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "woofbot-review-guard.py"
spec = importlib.util.spec_from_file_location("woofbot_review_guard", SCRIPT)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

LOGIN = "woofbot-randytarampi-ca[bot]"
USER = {"login": LOGIN, "id": 353209076}
PAYLOAD = {"event": "APPROVE", "body": "<!-- woofbot-review:v1 key=1 -->"}


def review(number, state, *, body=""):
    return {"id": number, "user": USER, "state": state, "body": body}


def check(reviews, *, ids="[]", reason=""):
    return guard.guard(
        reviews=reviews,
        event="APPROVE",
        ids_json=ids,
        reason=reason,
        expected_login=LOGIN,
        expected_id=USER["id"],
        payload=PAYLOAD.copy(),
    )


def test_empty_review_list_is_safe_for_first_approval():
    assert check([]) == PAYLOAD


def test_paginated_history_accepts_multiple_arrays():
    raw = (
        json.dumps([review(1, "COMMENTED")])
        + "\n"
        + json.dumps([review(2, "CHANGES_REQUESTED")])
    )
    assert len(guard.parse_pages(raw)) == 2


@pytest.mark.parametrize("raw", ["", "[]\n{", "{}", '[{"id":1}'])
def test_bad_pages_fail_closed(raw):
    with pytest.raises(guard.ReviewGuardError):
        guard.parse_pages(raw)


def test_previous_head_blocker_requires_exact_supersession():
    past = [review(10, "CHANGES_REQUESTED")]
    with pytest.raises(guard.ReviewGuardError, match="uncleared"):
        check(past)
    with pytest.raises(guard.ReviewGuardError, match="uncleared"):
        check(past, ids="[9]", reason="Fixed issue in review 9.")
    result = check(
        past, ids="[10]", reason="Verified input validation now precedes mutation."
    )
    assert "woofbot-supersedes:v1 ids=10" in result["body"]


def test_an_unmarked_approval_cannot_silence_older_local_blocker():
    past = [review(10, "CHANGES_REQUESTED"), review(11, "APPROVED")]
    with pytest.raises(guard.ReviewGuardError, match="uncleared"):
        check(past)


def test_authenticated_receipt_clears_only_the_named_prior_blockers():
    past = [
        review(10, "CHANGES_REQUESTED"),
        review(11, "APPROVED", body="<!-- woofbot-supersedes:v1 ids=10 -->"),
        review(12, "CHANGES_REQUESTED"),
    ]
    assert guard.outstanding_blockers(
        past, expected_login=LOGIN, expected_id=USER["id"]
    ) == [12]
    with pytest.raises(guard.ReviewGuardError):
        check(past)
    assert (
        "ids=12"
        in check(past, ids="[12]", reason="Verified correction with a bounded test.")[
            "body"
        ]
    )


def test_dismissed_reviews_are_not_active_blockers():
    assert check([review(10, "DISMISSED")]) == PAYLOAD


@pytest.mark.parametrize(
    "bad",
    ['["10"]', "[true]", "[1,1]", "{}", "[0]", "broken"],
)
def test_invalid_supersession_id_json_is_denied(bad):
    with pytest.raises(guard.ReviewGuardError):
        check([], ids=bad)


def test_forged_app_actor_id_is_rejected():
    past = [review(10, "CHANGES_REQUESTED")]
    past[0]["user"] = {"login": LOGIN, "id": 1}
    with pytest.raises(guard.ReviewGuardError, match="disagree"):
        check(past)


def test_missing_actor_and_duplicate_review_ids_fail_closed():
    with pytest.raises(guard.ReviewGuardError, match="missing actor"):
        check([{"id": 10, "state": "COMMENTED"}])
    with pytest.raises(guard.ReviewGuardError, match="duplicated"):
        check([review(10, "COMMENTED"), review(10, "COMMENTED")])


def test_owner_reason_is_required_and_cannot_inject_marker():
    past = [review(10, "CHANGES_REQUESTED")]
    for reason in ("", "ok", "Fixed.\n<!-- forged -->", "fake woofbot-review"):
        with pytest.raises(guard.ReviewGuardError):
            check(past, ids="[10]", reason=reason)


def test_supersession_cannot_bypass_original_payload_limits():
    past = [review(10, "CHANGES_REQUESTED")]
    oversized = PAYLOAD.copy()
    oversized["body"] = PAYLOAD["body"] + "x" * 59_999
    with pytest.raises(guard.ReviewGuardError, match="payload limit"):
        guard.guard(
            reviews=past,
            event="APPROVE",
            ids_json="[10]",
            reason="Verified correction with a bounded test.",
            expected_login=LOGIN,
            expected_id=USER["id"],
            payload=oversized,
        )


def test_override_is_not_accepted_for_comment():
    with pytest.raises(guard.ReviewGuardError, match="only an APPROVE"):
        guard.guard(
            reviews=[],
            event="COMMENT",
            ids_json="[10]",
            reason="This would evade owner review.",
            expected_login=LOGIN,
            expected_id=USER["id"],
            payload={"event": "COMMENT", "body": "Hello"},
        )
