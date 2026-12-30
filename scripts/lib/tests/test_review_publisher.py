"""Trusted publisher planning and lost-POST reconciliation tests."""

import copy
import importlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "scripts" / "lib") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts" / "lib"))

pub = importlib.import_module("review_publication")
publisher = importlib.import_module("review_publisher")

HEAD = "a" * 40
BASE = "b" * 40
NOW = datetime(2026, 12, 28, 3, 0, tzinfo=timezone.utc)
SIGNER = {"login": "opencode-randytarampi-ca[bot]", "id": 347518997}
BODY = (
    "## Scope and head\n\nReviewed exact diff.\n\n"
    "## Verified\n\nNo blocker.\n\n"
    "## Limits\n\nRuntime integration not executed."
)


def context(**overrides):
    data = {
        "repository": "randytarampi/dotfiles",
        "pr_number": 601,
        "head_sha": HEAD,
        "base_sha": BASE,
        "current_head_sha": HEAD,
        "current_base_sha": BASE,
        "policy_sha": "c" * 40,
        "diff_sha256": "d" * 64,
        "complete_inventory": True,
        "review_scope_complete": True,
        "protected_paths": False,
        "author_login": "randytarampi",
        "author_id": 592216,
        "trigger_authorized": True,
        "required_checks": {
            "ci/required": "success",
            "security/required": "success",
        },
        "ci_enforced": True,
        "early_code_approval_requested": True,
        "decision_relevant_evidence_complete": True,
        "independent_completeness_verified": True,
    }
    data.update(overrides)
    return data


def model_result(**overrides):
    data = {
        "schema_version": 1,
        "verdict": "ready",
        "facets": ["engineering"],
        "findings": [],
        "coverage": {"complete": True, "limits": []},
        "body": BODY,
        "comments": [],
        "limits": [
            {"text": "Runtime integration not executed", "decision_relevant": False}
        ],
    }
    data.update(overrides)
    return json.dumps(data)


def formal_registry():
    registry = copy.deepcopy(pub.load_registry())
    lane = next(item for item in registry["lanes"] if item["lane_id"] == "opencode")
    lane["mode"] = "formal"
    lane["qualified"] = True
    lane["capabilities"] = {
        "formal_approval": True,
        "formal_request_changes": True,
        "early_code_approval": True,
    }
    return pub.validate_registry(registry)


def dormant_registry():
    registry = copy.deepcopy(pub.load_registry())
    for lane in registry["lanes"]:
        lane["mode"] = "off"
        lane["qualified"] = False
        lane["capabilities"] = {
            "formal_approval": False,
            "formal_request_changes": False,
            "early_code_approval": False,
        }
    return pub.validate_registry(registry)


def review(number, state, *, body="", commit_id=HEAD, user=None, submitted_at=None):
    if submitted_at is None:
        submitted_at = f"2026-12-28T00:{number % 60:02d}:00Z"
    return {
        "id": number,
        "user": user or SIGNER,
        "state": state,
        "body": body,
        "commit_id": commit_id,
        "submitted_at": submitted_at,
    }


def plan(registry=None, **overrides):
    kwargs = {
        "lane_id": "opencode",
        "model_output": model_result(),
        "observed_status": "complete",
        "context": context(),
        "observed_actor_login": SIGNER["login"],
        "observed_actor_id": SIGNER["id"],
        "reviews": [],
        "history_complete": True,
        "now": NOW,
    }
    kwargs.update(overrides)
    return publisher.plan_publication(registry or formal_registry(), **kwargs)


def test_incomplete_history_and_invalid_time_fail_closed():
    with pytest.raises(publisher.PublisherError, match="incomplete"):
        plan(history_complete=False)
    with pytest.raises(publisher.PublisherError, match="aware"):
        plan(now=datetime(2026, 12, 28, 3, 0))


def test_unqualified_lane_plan_is_none():
    result = plan(registry=dormant_registry())
    assert result["action"] == "none"
    assert result["request"] is None
    assert result["idempotency_key"] is None


def test_formal_lane_plans_deterministic_approval_publication():
    first = plan()
    second = plan()
    assert first["action"] == "publish"
    assert first["request"]["event"] == "APPROVE"
    assert first["request"]["commit_id"] == HEAD
    assert len(first["idempotency_key"]) == 64
    assert first["idempotency_key"] == second["idempotency_key"]
    other = plan(context=context(pr_number=602))
    assert other["idempotency_key"] != first["idempotency_key"]


def test_existing_identical_review_is_idempotent_and_mismatch_stops():
    existing_body = plan()["request"]["body"]
    identical = review(10, "APPROVED", body=existing_body)
    result = plan(reviews=[identical])
    assert result["action"] == "existing"
    assert result["review_id"] == 10
    assert result["request"]["event"] == "APPROVE"
    different = review(11, "APPROVED", body="different body")
    mismatch = plan(reviews=[different])
    assert mismatch["action"] == "none"
    assert mismatch["review_id"] == 11
    assert mismatch["request"] is None


def test_same_signer_active_blocker_prevents_blind_approval():
    blocker = review(1, "CHANGES_REQUESTED", body="Needs validation")
    result = plan(reviews=[blocker])
    assert result["action"] == "none"
    assert "same-signer active blockers" in result["reason"]
    assert result["request"] is None


def test_wrong_actor_and_protected_path_never_plan_approval():
    wrong = plan(
        observed_actor_login="junie-randytarampi-ca[bot]", observed_actor_id=347516930
    )
    assert wrong["action"] == "none"
    protected = plan(context=context(protected_paths=True))
    assert protected["action"] == "publish"
    assert protected["request"]["event"] == "COMMENT"


def reconcile(
    plan_obj,
    reviews,
    *,
    history_complete=True,
    current_head_sha=HEAD,
    current_base_sha=BASE,
    now=NOW,
):
    return publisher.reconcile_lost_post(
        plan_obj,
        reviews,
        history_complete=history_complete,
        current_head_sha=current_head_sha,
        current_base_sha=current_base_sha,
        now=now,
    )


def test_lost_post_reconciliation_matches_exact_or_reports_ambiguous():
    planned = plan()
    assert reconcile(planned, []) == {
        "status": "not_found",
        "publication_confirmed": False,
        "eligibility": "unknown",
        "review_id": None,
        "retry_allowed": False,
        "note": "explicit owner reconciliation required before any retry",
    }
    existing = review(20, "APPROVED", body=planned["request"]["body"])
    reconciled = reconcile(planned, [existing])
    assert reconciled["status"] == "already_published"
    assert reconciled["publication_confirmed"] is True
    assert reconciled["eligibility"] == "eligible"
    assert reconciled["review_id"] == 20
    assert reconciled["retry_allowed"] is False
    conflicting = review(21, "APPROVED", body="edited body")
    ambiguous = reconcile(planned, [conflicting])
    assert ambiguous["status"] == "ambiguous"
    assert ambiguous["publication_confirmed"] is False
    assert ambiguous["review_id"] == 21
    assert ambiguous["retry_allowed"] is False
    none_plan = plan(registry=dormant_registry())
    assert reconcile(none_plan, []) == {
        "status": "not_applicable",
        "publication_confirmed": False,
        "eligibility": "unknown",
        "review_id": None,
        "retry_allowed": False,
    }


def test_existing_plan_revalidates_fresh_history_and_identity():
    planned = plan()
    body = planned["request"]["body"]
    existing = review(20, "APPROVED", body=body)
    existing_plan = plan(reviews=[existing])
    assert existing_plan["action"] == "existing"
    assert reconcile(existing_plan, [])["status"] == "not_found"
    assert reconcile(existing_plan, [])["publication_confirmed"] is False
    dismissed = review(20, "DISMISSED", body=body)
    dismissed_result = reconcile(existing_plan, [dismissed])
    assert dismissed_result["status"] == "not_eligible"
    assert dismissed_result["publication_confirmed"] is False
    assert dismissed_result["eligibility"] == "blocked"
    assert dismissed_result["retry_allowed"] is False
    with pytest.raises(
        publisher.PublisherError, match="invalid existing review identity"
    ):
        reconcile({**existing_plan, "review_id": None}, [existing])
    no_id = {
        "id": None,
        "user": SIGNER,
        "state": "APPROVED",
        "body": body,
        "commit_id": HEAD,
        "submitted_at": "2026-12-28T00:20:00Z",
    }
    with pytest.raises(ValueError, match="positive integer"):
        plan(reviews=[no_id])


def test_confirmed_publication_eligibility_separates_later_blockers_and_staleness():
    planned = plan()
    body = planned["request"]["body"]
    approval = review(20, "APPROVED", body=body)
    blocker = review(30, "CHANGES_REQUESTED", body="New blocker")
    blocked = reconcile(planned, [approval, blocker])
    assert blocked["status"] == "already_published"
    assert blocked["publication_confirmed"] is True
    assert blocked["eligibility"] == "blocked"
    assert blocked["blockers"] == [30]
    stale_head = reconcile(planned, [approval], current_head_sha="f" * 40)
    assert stale_head["status"] == "already_published"
    assert stale_head["publication_confirmed"] is True
    assert stale_head["eligibility"] == "stale"
    stale_base = reconcile(planned, [approval], current_base_sha="f" * 40)
    assert stale_base["eligibility"] == "stale"
    existing_plan = plan(reviews=[approval])
    blocked_existing = reconcile(existing_plan, [approval, blocker])
    assert blocked_existing["publication_confirmed"] is True
    assert blocked_existing["eligibility"] == "blocked"


def test_invalid_plan_reconciliation_fails_closed():
    with pytest.raises(publisher.PublisherError, match="plan is invalid"):
        reconcile({"action": "other"}, [])
    planned = plan()
    with pytest.raises(publisher.PublisherError, match="signer is invalid"):
        reconcile({**planned, "signer": None}, [])
    with pytest.raises(publisher.PublisherError, match="incomplete"):
        reconcile(planned, [], history_complete=False)
    with pytest.raises(publisher.PublisherError, match="current_head_sha"):
        reconcile(planned, [], current_head_sha="bad")


def test_reconciliation_requires_complete_history_and_unique_match():
    planned = plan()
    existing = review(20, "APPROVED", body=planned["request"]["body"])
    duplicate = review(22, "APPROVED", body=planned["request"]["body"])
    ambiguous = reconcile(planned, [existing, duplicate])
    assert ambiguous["status"] == "ambiguous"
    assert ambiguous["retry_allowed"] is False
    conflict = review(23, "APPROVED", body="other")
    mixed = reconcile(planned, [existing, conflict])
    assert mixed["status"] == "ambiguous"


def test_existing_match_requires_same_policy_snapshot():
    planned = plan()
    existing = review(20, "APPROVED", body=planned["request"]["body"])
    changed_policy = plan(
        context=context(policy_sha="f" * 40),
        reviews=[existing],
    )
    assert changed_policy["action"] == "none"
    assert changed_policy["request"] is None
    blocker = review(1, "CHANGES_REQUESTED", body="Needs validation")
    with_blocker = plan(reviews=[blocker, existing])
    assert with_blocker["action"] == "none"
    assert "same-signer active blockers" in with_blocker["reason"]
    duplicates = plan(reviews=[existing, review(22, "APPROVED", body=existing["body"])])
    assert duplicates["action"] == "none"


def test_non_approval_events_report_unknown_merge_eligibility():
    planned = plan(context=context(protected_paths=True))
    assert planned["action"] == "publish"
    assert planned["request"]["event"] == "COMMENT"
    existing = review(20, "COMMENTED", body=planned["request"]["body"])
    result = reconcile(planned, [existing])
    assert result["status"] == "already_published"
    assert result["publication_confirmed"] is True
    assert result["eligibility"] == "unknown"
    assert result["retry_allowed"] is False
