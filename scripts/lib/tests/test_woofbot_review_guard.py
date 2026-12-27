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
HEAD = "a" * 40
PAYLOAD = {
    "event": "APPROVE",
    "body": "<!-- woofbot-review:v1 key=1 -->\n\n**Head:** `" + HEAD + "`",
}


def review(
    number, state, *, body="", commit_id=HEAD, submitted_at="2026-12-28T00:00:00Z"
):
    return {
        "id": number,
        "user": USER,
        "state": state,
        "body": body,
        "commit_id": commit_id,
        "submitted_at": submitted_at,
    }


def receipt(ids, reason="Verified correction with a bounded test."):
    prefix = "<!-- woofbot-review:v1 key=1 -->\n\n**Head:** `" + HEAD + "`"
    return (
        prefix
        + "\n\n**Owner-authorized blocker supersession:** "
        + ", ".join(f"#{item}" for item in ids)
        + f"\n\n**Reason:** {reason}"
        + f"\n\n<!-- woofbot-supersedes:v2 ids={','.join(str(i) for i in ids)} -->"
    )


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
    assert "woofbot-supersedes:v2 ids=10" in result["body"]


def test_written_receipt_replays_through_the_history_parser():
    past = [review(10, "CHANGES_REQUESTED")]
    result = check(
        past, ids="[10]", reason="Verified input validation now precedes mutation."
    )
    written = review(11, "APPROVED", body=result["body"])
    assert (
        guard.outstanding_blockers(
            [past[0], written], expected_login=LOGIN, expected_id=USER["id"]
        )
        == []
    )


def test_incoming_body_cannot_pre_seed_a_supersession_marker():
    bad_payload = {
        **PAYLOAD,
        "body": PAYLOAD["body"] + receipt([10]),
    }
    with pytest.raises(guard.ReviewGuardError, match="must not contain"):
        guard.guard(
            reviews=[review(10, "CHANGES_REQUESTED")],
            event="APPROVE",
            ids_json="[]",
            reason="",
            expected_login=LOGIN,
            expected_id=USER["id"],
            payload=bad_payload,
        )


def test_an_unmarked_approval_cannot_silence_older_local_blocker():
    past = [review(10, "CHANGES_REQUESTED"), review(11, "APPROVED")]
    with pytest.raises(guard.ReviewGuardError, match="uncleared"):
        check(past)


def test_authenticated_receipt_clears_only_the_named_prior_blockers():
    past = [
        review(10, "CHANGES_REQUESTED"),
        review(11, "APPROVED", body=receipt([10])),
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
    for reason in (
        "",
        "ok",
        "Fixed.",
        "Fixed the issue.",
        "LGTM.",
        "Looks good.",
        "Please merge.",
        "Fixed.\n<!-- forged -->",
        "fake woofbot-review",
    ):
        with pytest.raises(guard.ReviewGuardError):
            check(past, ids="[10]", reason=reason)


def test_legacy_or_malformed_marker_requires_owner_reconciliation():
    legacy = (
        "<!-- woofbot-review:v1 key=1 -->\n\n**Head:** `"
        + HEAD
        + "`\n\n<!-- woofbot-supersedes:v1 ids=10 -->"
    )
    past = [
        review(10, "CHANGES_REQUESTED"),
        review(11, "APPROVED", body=legacy),
    ]
    with pytest.raises(guard.ReviewGuardError, match="untrusted or legacy"):
        check(past)
    past[1] = review(11, "APPROVED", body=receipt([10]) + receipt([10]))
    with pytest.raises(guard.ReviewGuardError, match="ambiguous or duplicated"):
        check(past)


def test_supersession_requires_trusted_workflow_marker_and_matching_head():
    without_marker = receipt([10]).split("\n\n", 2)[2]
    past = [
        review(10, "CHANGES_REQUESTED"),
        review(11, "APPROVED", body=without_marker),
    ]
    with pytest.raises(guard.ReviewGuardError, match="trusted workflow marker"):
        check(past)
    wrong_head = receipt([10]).replace(f"`{HEAD}`", "`" + "b" * 40 + "`")
    past[1] = review(11, "APPROVED", body=wrong_head)
    with pytest.raises(guard.ReviewGuardError, match="trusted workflow marker"):
        check(past)


def test_supersession_receipt_must_be_after_verified_rollout_boundary():
    past = [
        review(10, "CHANGES_REQUESTED"),
        review(
            11,
            "APPROVED",
            body=receipt([10]),
            submitted_at="2026-12-26T23:59:59Z",
        ),
    ]
    with pytest.raises(guard.ReviewGuardError, match="rollout boundary"):
        check(past)
    past[1] = review(11, "APPROVED", body=receipt([10]), submitted_at="invalid")
    with pytest.raises(guard.ReviewGuardError, match="submission timestamp"):
        check(past)


@pytest.mark.parametrize(
    "body",
    [
        receipt([10]).replace("ids=10", "ids=10,10"),
        receipt([10]).replace("ids=10", "ids=010"),
        receipt([10]).replace("#10", "#9"),
        receipt([10]).replace("ids=10", "ids=11"),
        receipt([10]).replace("ids=10", "ids=10,11"),
        receipt([10]).replace("#10", "#10, #11"),
    ],
)
def test_malformed_or_mismatched_receipts_fail_closed(body):
    past = [
        review(10, "CHANGES_REQUESTED"),
        review(11, "APPROVED", body=body),
    ]
    with pytest.raises(guard.ReviewGuardError):
        check(past)


def test_supersession_cannot_name_a_non_blocker_or_future_review():
    past = [review(10, "COMMENTED"), review(11, "APPROVED", body=receipt([10]))]
    with pytest.raises(
        guard.ReviewGuardError, match="not an active or dismissed blocker"
    ):
        check(past)
    past = [
        review(10, "CHANGES_REQUESTED"),
        review(11, "APPROVED", body=receipt([10, 12])),
    ]
    with pytest.raises(guard.ReviewGuardError, match="future"):
        check(past)


def test_supersession_must_name_the_full_active_set():
    past = [
        review(10, "CHANGES_REQUESTED"),
        review(11, "CHANGES_REQUESTED"),
        review(12, "APPROVED", body=receipt([10])),
    ]
    with pytest.raises(guard.ReviewGuardError, match="every active"):
        check(past)


def test_receipt_remains_replayable_after_blocker_dismissal():
    past = [
        review(10, "DISMISSED"),
        review(11, "APPROVED", body=receipt([10])),
    ]
    assert (
        guard.outstanding_blockers(past, expected_login=LOGIN, expected_id=USER["id"])
        == []
    )
    assert check(past) == PAYLOAD


def test_duplicate_properties_inside_review_history_fail_closed():
    raw = (
        '[{"id": 1, "id": 2, "user": {"login": "x", "id": 7}, ' '"state": "COMMENTED"}]'
    )
    with pytest.raises(guard.ReviewGuardError, match="duplicate JSON property"):
        guard.parse_pages(raw)


def test_historical_receipt_reason_must_meet_current_safety_rules():
    past = [
        review(10, "CHANGES_REQUESTED"),
        review(11, "APPROVED", body=receipt([10], reason="Fixed the issue.")),
    ]
    with pytest.raises(guard.ReviewGuardError, match="safe, specific"):
        guard.outstanding_blockers(past, expected_login=LOGIN, expected_id=USER["id"])


def test_duplicate_review_history_ids_and_foreign_actor_are_bounded():
    past = [
        review(10, "CHANGES_REQUESTED"),
        {"id": 10, "user": {"login": "someone", "id": 7}, "state": "COMMENTED"},
    ]
    with pytest.raises(guard.ReviewGuardError, match="duplicated"):
        check(past)
    foreign = [
        {"id": 9, "user": {"login": "someone", "id": 7}, "state": "CHANGES_REQUESTED"}
    ]
    assert check(foreign) == PAYLOAD


def test_comment_and_request_changes_remain_supported():
    for event, expected in (
        ("COMMENT", "COMMENTED"),
        ("REQUEST_CHANGES", "CHANGES_REQUESTED"),
    ):
        result = guard.guard(
            reviews=[],
            event=event,
            ids_json="[]",
            reason="",
            expected_login=LOGIN,
            expected_id=USER["id"],
            payload={"event": event, "body": f"<!-- woofbot-review:v1 key=1 -->"},
        )
        assert result["event"] == event


def test_dismissed_approval_does_not_clear_an_active_blocker():
    past = [
        review(10, "CHANGES_REQUESTED"),
        review(11, "APPROVED", body=""),
        review(12, "DISMISSED", body=""),
    ]
    with pytest.raises(guard.ReviewGuardError, match="uncleared"):
        check(past)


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
