"""Pure same-signer blocker ledger, reconciliation and receipt regressions."""

import hashlib
import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

MODULE = Path(__file__).resolve().parents[1] / "woofbot_review_guard.py"
spec = importlib.util.spec_from_file_location("woofbot_review_guard", MODULE)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

LOGIN = "woofbot-randytarampi-ca[bot]"
USER = {"login": LOGIN, "id": 353209076}
HEAD = "a" * 40
BASE = "b" * 40
NOW = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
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


def expected(**overrides):
    data = {
        "repository": "randytarampi/dotfiles",
        "repository_id": 123456,
        "pr_number": 489,
        "base_sha": BASE,
        "head_sha": HEAD,
        "diff_sha256": "d" * 64,
        "workflow_path": ".github/workflows/app-review.yml",
        "workflow_revision": "c" * 40,
        "run_id": 52319551026,
        "run_attempt": 1,
        "run_ref": "refs/heads/main",
        "event": "workflow_dispatch",
        "owner_login": "randytarampi",
        "owner_id": 592216,
        "signer_login": LOGIN,
        "signer_id": USER["id"],
        "policy_version": "woofbot-guard-v1",
    }
    data.update(overrides)
    return data


def receipt_for(review_obj, blockers, ctx=None, **overrides):
    ctx = ctx or expected()
    body = review_obj["body"]
    data = {
        "schema_version": 1,
        **ctx,
        "blocker_ids": sorted(blockers),
        "reason": "Verified correction with a bounded regression test.",
        "evidence_sha256": "e" * 64,
        "review_id": review_obj["id"],
        "review_state": "APPROVED",
        "review_commit_id": review_obj["commit_id"],
        "review_body_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
        "issued_at": "2026-12-28T01:05:00Z",
        "expires_at": "2026-12-29T01:05:00Z",
        "artifact_name": "woofbot-guard-receipt.json",
        "artifact_digest": "f" * 64,
    }
    data.update(overrides)
    return data


def ledger(reviews, *, receipts=(), ctx=None, verified_receipts=(), now=NOW):
    return guard.build_ledger(
        reviews,
        expected_login=LOGIN,
        expected_id=USER["id"],
        receipts=receipts,
        expected_receipt=ctx if ctx is not None else expected(),
        verified_receipts=verified_receipts,
        now=now,
    )


def check(reviews, *, event="APPROVE", payload=None, receipts=(), ctx=None):
    return guard.evaluate_guard(
        reviews,
        event=event,
        payload=dict(payload or PAYLOAD),
        expected_login=LOGIN,
        expected_id=USER["id"],
        receipts=receipts,
        expected_receipt=ctx if ctx is not None else expected(),
        now=NOW,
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


def test_duplicate_properties_inside_history_fail_closed():
    raw = '[{"id": 1, "id": 2, "user": {"login": "x", "id": 7}, "state": "COMMENTED"}]'
    with pytest.raises(guard.ReviewGuardError, match="duplicate JSON property"):
        guard.parse_pages(raw)


def test_missing_actor_duplicate_ids_and_forged_slug_fail_closed():
    with pytest.raises(guard.ReviewGuardError, match="missing actor"):
        guard.parse_review_chronology(
            [{"id": 10, "state": "COMMENTED", "submitted_at": "2026-12-28T00:00:00Z"}],
            expected_login=LOGIN,
            expected_id=USER["id"],
        )
    with pytest.raises(guard.ReviewGuardError, match="duplicated"):
        guard.parse_review_chronology(
            [review(10, "COMMENTED"), review(10, "COMMENTED")],
            expected_login=LOGIN,
            expected_id=USER["id"],
        )
    forged = review(10, "CHANGES_REQUESTED")
    forged["user"] = {"login": LOGIN, "id": 1}
    with pytest.raises(guard.ReviewGuardError, match="disagree"):
        guard.parse_review_chronology(
            [forged], expected_login=LOGIN, expected_id=USER["id"]
        )


def test_foreign_actor_and_dismissed_review_are_not_active_blockers():
    foreign = [
        {"id": 9, "user": {"login": "someone", "id": 7}, "state": "CHANGES_REQUESTED"}
    ]
    assert (
        guard.outstanding_blockers(
            foreign, expected_login=LOGIN, expected_id=USER["id"]
        )
        == []
    )
    assert check([review(10, "DISMISSED")]) == PAYLOAD


def test_invalid_timestamp_fails_closed():
    bad = review(10, "CHANGES_REQUESTED")
    bad["submitted_at"] = "invalid"
    with pytest.raises(guard.ReviewGuardError, match="timestamp"):
        guard.parse_review_chronology(
            [bad], expected_login=LOGIN, expected_id=USER["id"]
        )


def test_body_marker_without_verified_receipt_has_no_authority():
    marker_body = PAYLOAD["body"] + (
        "\n\n**Owner-authorized blocker supersession:** #10\n\n"
        "**Reason:** Verified correction with a bounded test.\n\n"
        "<!-- woofbot-supersedes:v2 ids=10 -->"
    )
    past = [
        review(10, "CHANGES_REQUESTED"),
        review(11, "APPROVED", body=marker_body, submitted_at="2026-12-28T01:00:00Z"),
    ]
    outcome = ledger(past)
    assert outcome["active_blockers"] == [10]
    assert any(
        "untrusted supersession marker" in issue["issue"] for issue in outcome["issues"]
    )
    with pytest.raises(guard.ReviewGuardError, match="uncleared"):
        check(past)


def test_valid_verified_receipt_clears_only_named_active_blockers():
    approval = review(
        11, "APPROVED", body="Verified fixed.", submitted_at="2026-12-28T01:00:00Z"
    )
    past = [
        review(10, "CHANGES_REQUESTED"),
        approval,
        review(12, "CHANGES_REQUESTED", submitted_at="2026-12-28T02:00:00Z"),
    ]
    valid_receipt = receipt_for(approval, [10])
    outcome = ledger(past, receipts=[valid_receipt])
    assert outcome["active_blockers"] == [12]
    assert outcome["issues"] == []


def test_trusted_receipt_replays_without_body_marker():
    blocker = review(10, "CHANGES_REQUESTED")
    approval = review(
        11, "APPROVED", body="Verified fixed.", submitted_at="2026-12-28T01:00:00Z"
    )
    outcome = ledger([blocker, approval], receipts=[receipt_for(approval, [10])])
    assert outcome["active_blockers"] == []
    assert check([blocker, approval], receipts=[receipt_for(approval, [10])]) == PAYLOAD


def test_incoming_body_cannot_pre_seed_a_supersession_marker():
    bad = {
        **PAYLOAD,
        "body": PAYLOAD["body"] + "\n\n<!-- woofbot-supersedes:v2 ids=10 -->",
    }
    with pytest.raises(guard.ReviewGuardError, match="must not contain"):
        check([review(10, "CHANGES_REQUESTED")], payload=bad)


def test_unmarked_approval_cannot_silence_older_local_blocker():
    past = [review(10, "CHANGES_REQUESTED"), review(11, "APPROVED", body="Looks fine")]
    with pytest.raises(guard.ReviewGuardError, match="uncleared"):
        check(past)


def test_dismissed_approval_and_dismissed_blocker_do_not_clear_active_blocker():
    past = [
        review(10, "CHANGES_REQUESTED"),
        review(11, "APPROVED", body=""),
        review(12, "DISMISSED"),
    ]
    assert ledger(past)["active_blockers"] == [10]
    with pytest.raises(guard.ReviewGuardError, match="uncleared"):
        check(past)


def test_receipt_validation_rejects_context_and_digest_mismatches():
    approval = review(
        11, "APPROVED", body="Verified fixed.", submitted_at="2026-12-28T01:00:00Z"
    )
    blocker = review(10, "CHANGES_REQUESTED")
    good = receipt_for(approval, [10])
    bad_overrides = [
        {"repository": "other/repo"},
        {"repository_id": 999},
        {"pr_number": 490},
        {"base_sha": "0" * 40},
        {"head_sha": "0" * 40},
        {"diff_sha256": "0" * 64},
        {"workflow_path": ".github/workflows/other.yml"},
        {"workflow_revision": "0" * 40},
        {"run_id": 1},
        {"run_attempt": 2},
        {"run_ref": "refs/heads/other"},
        {"event": "pull_request"},
        {"owner_login": "someone"},
        {"owner_id": 1},
        {"signer_login": "someone"},
        {"signer_id": 1},
        {"policy_version": "other"},
        {"reason": "Fixed the issue."},
        {"evidence_sha256": "bad"},
        {"review_state": "COMMENTED"},
        {"review_commit_id": "0" * 40},
        {"review_body_sha256": "0" * 64},
        {"issued_at": "2026-12-28T13:00:00Z"},
        {"expires_at": "2026-12-28T11:00:00Z"},
        {"artifact_name": ""},
        {"artifact_digest": "bad"},
    ]
    for override in bad_overrides:
        bad = dict(good)
        bad.update(override)
        outcome = ledger([blocker, approval], receipts=[bad])
        assert outcome["active_blockers"] == [10], override
        assert outcome["issues"], override


def test_receipt_blocker_ids_must_be_exact_sorted_complete_set():
    approval = review(
        11, "APPROVED", body="Verified fixed.", submitted_at="2026-12-28T01:00:00Z"
    )
    past = [
        review(10, "CHANGES_REQUESTED"),
        review(12, "CHANGES_REQUESTED", submitted_at="2026-12-28T00:30:00Z"),
        approval,
    ]
    good = receipt_for(approval, [10, 12])
    for bad_ids in ([10], [10, 12, 13], [12, 10], [10, 10]):
        bad = dict(good)
        bad["blocker_ids"] = bad_ids
        outcome = ledger(past, receipts=[bad])
        assert outcome["active_blockers"] == [10, 12]
        assert outcome["issues"]


def test_chronology_uses_submission_time_not_numeric_id():
    approval = review(
        10, "APPROVED", body="Looks fine.", submitted_at="2026-12-28T00:10:00Z"
    )
    blocker = review(20, "CHANGES_REQUESTED", submitted_at="2026-12-28T00:20:00Z")
    outcome = ledger([blocker, approval], receipts=[receipt_for(approval, [20])])
    assert outcome["active_blockers"] == [20]
    assert outcome["issues"]


def test_duplicate_or_unknown_receipts_fail_closed():
    approval = review(
        11, "APPROVED", body="Verified fixed.", submitted_at="2026-12-28T01:00:00Z"
    )
    good = receipt_for(approval, [])
    with pytest.raises(guard.ReviewGuardError, match="duplicated receipt"):
        ledger([approval], receipts=[good, good])
    foreign = dict(good)
    foreign["review_id"] = 99
    with pytest.raises(guard.ReviewGuardError, match="unknown or foreign"):
        ledger([approval], receipts=[foreign])


def test_legacy_malformed_marker_allows_only_exact_owner_reconciliation():
    legacy = PAYLOAD["body"] + "\n\n<!-- woofbot-supersedes:v1 ids=10 -->"
    past = [
        review(10, "CHANGES_REQUESTED"),
        review(11, "APPROVED", body=legacy, submitted_at="2026-12-28T01:00:00Z"),
    ]
    rec = {
        "blocker_ids": [10],
        "reason": "Verified input validation now precedes mutation.",
        "evidence_sha256": "e" * 64,
    }
    result = guard.evaluate_guard(
        past,
        event="APPROVE",
        payload=dict(PAYLOAD),
        expected_login=LOGIN,
        expected_id=USER["id"],
        expected_receipt=expected(),
        owner_reconciliation=rec,
        now=NOW,
    )
    assert result == PAYLOAD
    for bad in (
        {**rec, "blocker_ids": [9]},
        {**rec, "blocker_ids": [10, 11]},
        {**rec, "blocker_ids": [10, 10]},
        {**rec, "blocker_ids": [11, 10]},
        {**rec, "reason": "Fixed the issue."},
        {**rec, "evidence_sha256": "bad"},
        {**rec, "extra": True},
    ):
        with pytest.raises(guard.ReviewGuardError):
            guard.evaluate_guard(
                past,
                event="APPROVE",
                payload=dict(PAYLOAD),
                expected_login=LOGIN,
                expected_id=USER["id"],
                expected_receipt=expected(),
                owner_reconciliation=bad,
                now=NOW,
            )


def test_reconciliation_denied_without_active_blocker_or_for_comment():
    rec = {
        "blocker_ids": [],
        "reason": "Verified correction with a bounded test.",
        "evidence_sha256": "e" * 64,
    }
    with pytest.raises(guard.ReviewGuardError, match="without an active blocker"):
        guard.evaluate_guard(
            [],
            event="APPROVE",
            payload=dict(PAYLOAD),
            expected_login=LOGIN,
            expected_id=USER["id"],
            expected_receipt=expected(),
            owner_reconciliation=rec,
            now=NOW,
        )
    with pytest.raises(guard.ReviewGuardError, match="only an APPROVE"):
        guard.evaluate_guard(
            [],
            event="COMMENT",
            payload={"event": "COMMENT", "body": "Hello"},
            expected_login=LOGIN,
            expected_id=USER["id"],
            expected_receipt=expected(),
            owner_reconciliation={**rec, "blocker_ids": [10]},
            now=NOW,
        )


def test_comment_and_request_changes_remain_supported():
    for event in ("COMMENT", "REQUEST_CHANGES"):
        payload = {"event": event, "body": "<!-- woofbot-review:v1 key=1 -->"}
        assert (
            guard.evaluate_guard(
                [],
                event=event,
                payload=payload,
                expected_login=LOGIN,
                expected_id=USER["id"],
                expected_receipt=expected(),
                now=NOW,
            )
            == payload
        )


def test_payload_limits_and_event_mismatch_fail_closed():
    with pytest.raises(guard.ReviewGuardError, match="payload limit"):
        guard.evaluate_guard(
            [review(10, "CHANGES_REQUESTED")],
            event="APPROVE",
            payload={"event": "APPROVE", "body": "x" * 60_001},
            expected_login=LOGIN,
            expected_id=USER["id"],
            expected_receipt=expected(),
            owner_reconciliation={
                "blocker_ids": [10],
                "reason": "Verified correction with a bounded test.",
                "evidence_sha256": "e" * 64,
            },
            now=NOW,
        )
    with pytest.raises(guard.ReviewGuardError, match="mismatched"):
        guard.evaluate_guard(
            [],
            event="APPROVE",
            payload={"event": "COMMENT", "body": "hello"},
            expected_login=LOGIN,
            expected_id=USER["id"],
            expected_receipt=expected(),
            now=NOW,
        )
    with pytest.raises(guard.ReviewGuardError, match="unrecognized"):
        guard.evaluate_guard(
            [],
            event="MERGE",
            payload={"event": "MERGE", "body": "hello"},
            expected_login=LOGIN,
            expected_id=USER["id"],
            expected_receipt=expected(),
            now=NOW,
        )


def test_supersession_schema_types_are_strict():
    approval = review(
        11, "APPROVED", body="Verified fixed.", submitted_at="2026-12-28T01:00:00Z"
    )
    blocker = review(10, "CHANGES_REQUESTED")
    good = receipt_for(approval, [10])
    for override in (
        {"schema_version": 2},
        {"blocker_ids": ["10"]},
        {"blocker_ids": [True]},
        {"blocker_ids": [0]},
        {"issued_at": "not-a-time"},
        {"expires_at": "not-a-time"},
        {"artifact_digest": "bad"},
        {"workflow_path": 123},
    ):
        bad = {**good, **override}
        outcome = ledger([blocker, approval], receipts=[bad])
        assert outcome["active_blockers"] == [10]
        assert outcome["issues"]


def test_receipt_and_review_must_match_trusted_head():
    wrong_head = "c" * 40
    approval = review(
        11,
        "APPROVED",
        body="Verified fixed.",
        commit_id=wrong_head,
        submitted_at="2026-12-28T01:00:00Z",
    )
    blocker = review(10, "CHANGES_REQUESTED")
    outcome = ledger([blocker, approval], receipts=[receipt_for(approval, [10])])
    assert outcome["active_blockers"] == [10]
    assert any("trusted head" in issue["issue"] for issue in outcome["issues"])


def test_two_reconciliation_cycles_accept_independent_run_contexts():
    blocker_one = review(10, "CHANGES_REQUESTED")
    approval_one = review(
        11, "APPROVED", body="Verified first fix.", submitted_at="2026-12-28T01:00:00Z"
    )
    ctx_one = expected(run_id=100, run_attempt=1)
    receipt_one = receipt_for(approval_one, [10], ctx=ctx_one)
    blocker_two = review(12, "CHANGES_REQUESTED", submitted_at="2026-12-28T02:00:00Z")
    approval_two = review(
        13, "APPROVED", body="Verified second fix.", submitted_at="2026-12-28T03:00:00Z"
    )
    ctx_two = expected(run_id=200, run_attempt=2)
    receipt_two = receipt_for(approval_two, [12], ctx=ctx_two)
    outcome = ledger(
        [blocker_one, approval_one, blocker_two, approval_two],
        verified_receipts=[(receipt_one, ctx_one), (receipt_two, ctx_two)],
    )
    assert outcome["active_blockers"] == []
    assert outcome["issues"] == []


def test_expired_receipt_does_not_clear_blocker_on_replay():
    approval = review(
        11, "APPROVED", body="Verified fixed.", submitted_at="2026-12-28T01:00:00Z"
    )
    blocker = review(10, "CHANGES_REQUESTED")
    expired = receipt_for(approval, [10], expires_at="2026-12-28T11:00:00Z")
    outcome = ledger([blocker, approval], receipts=[expired])
    assert outcome["active_blockers"] == [10]
    assert any("expired" in issue["issue"] for issue in outcome["issues"])
