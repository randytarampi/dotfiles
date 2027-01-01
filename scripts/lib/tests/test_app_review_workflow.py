"""Security regression tests for the Woofbot App review workflow."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = ROOT / ".github" / "workflows" / "app-review.yml"


def load():
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def triggers(workflow):
    return workflow.get("on") or workflow.get(True)


def review_job():
    return load()["jobs"]["review"]


def workflow_steps():
    return review_job()["steps"]


def test_dispatch_only_owner_gate_and_environment():
    workflow = load()
    assert list(triggers(workflow)) == ["workflow_dispatch"]
    assert "pull_request" not in workflow
    job = review_job()
    assert job["environment"] == "woofbot"
    gate = job["if"]
    for condition in (
        "vars.WOOFBOT_REVIEW_ENABLED == 'true'",
        "github.ref == 'refs/heads/main'",
        "github.triggering_actor == github.repository_owner",
        "github.actor == github.repository_owner",
    ):
        assert condition in gate
    assert workflow["permissions"] == {"contents": "read"}
    assert job["permissions"] == {
        "actions": "read",
        "contents": "read",
        "pull-requests": "read",
    }


def test_checkout_is_pinned_to_the_trusted_commit_without_credentials():
    checkouts = [
        step
        for step in workflow_steps()
        if str(step.get("uses", "")).startswith("actions/checkout@")
    ]
    assert len(checkouts) == 1
    checkout = checkouts[0]
    assert (
        checkout["uses"] == "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1"
    )
    assert checkout["with"]["ref"] == "${{ github.sha }}"
    assert checkout["with"]["persist-credentials"] is False
    assert "${{ inputs." not in checkout["with"]["ref"]


def test_app_token_is_pinned_and_scoped_to_pull_requests():
    app = next(step for step in workflow_steps() if step.get("id") == "app")
    assert (
        app["uses"]
        == "actions/create-github-app-token@f418cff399f7aef4c2f0ad47e25ca7a6abbdd6fc"
    )
    assert app["with"]["app-id"] == "${{ vars.WOOFBOT_GITHUB_APP_ID || '5638618' }}"
    assert app["with"]["private-key"] == "${{ secrets.WOOFBOT_GITHUB_APP_PRIVATE_KEY }}"
    assert app["with"]["permission-pull-requests"] == "write"
    permission_keys = {key for key in app["with"] if key.startswith("permission-")}
    assert permission_keys == {"permission-pull-requests"}


def test_app_identity_is_verified_before_any_write():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "Verify review App identity" in text
    assert 'expected_slug="woofbot-randytarampi-ca"' in text
    assert 'expected_bot_id="353209076"' in text
    assert 'gh api "/users/${APP_SLUG}[bot]" --jq .id' in text
    assert text.index("Verify review App identity") < text.index("Submit review")
    assert text.index("Verify review App identity") < text.index("Refuse self-review")


def test_diff_is_fetched_and_validated_before_submission():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "Fetch PR diff" in text
    assert "Accept: application/vnd.github.v3.diff" in text
    assert "--diff-file pr.diff" in text
    assert "head changed while reading the PR diff" in text
    assert text.index("Checkout trusted default branch") < text.index("Fetch PR diff")


def test_run_steps_do_not_interpolate_review_body_or_comments():
    for step in workflow_steps():
        run = step.get("run", "")
        assert "${{ inputs.body }}" not in run
        assert "${{ inputs.comments_json }}" not in run


def test_default_token_cannot_write_or_mint_identity():
    job = review_job()
    assert job["permissions"]["contents"] == "read"
    assert job["permissions"]["pull-requests"] == "read"
    assert "id-token" not in job["permissions"]
    assert job["permissions"]["actions"] == "read"


def test_workflow_has_bounded_execution():
    workflow = load()
    job = review_job()
    assert job["timeout-minutes"] == 15
    assert (
        workflow["concurrency"]["group"]
        == "review-publish-${{ github.repository }}-${{ inputs.pr_number }}"
    )
    names = [step.get("name") for step in job["steps"]]
    assert "Record durable Woofbot publication intent" in names
    assert "Submit review" in names
    assert workflow["concurrency"]["cancel-in-progress"] is False


def _guard_fixture():
    import json
    import sys

    if str(ROOT / "scripts" / "lib") not in sys.path:
        sys.path.insert(0, str(ROOT / "scripts" / "lib"))
    import app_review_guard as app_guard
    import woofbot_review_guard as guard

    signer = {"login": "woofbot-randytarampi-ca[bot]", "id": 353209076}
    payload = {
        "commit_id": "a" * 40,
        "event": "APPROVE",
        "body": "## Scope and head\n\nReviewed.\n\n## Verified\n\nOk.\n\n## Limits\n\nNone.\n",
        "comments": [],
    }
    review = {
        "id": 44,
        "user": signer,
        "state": "CHANGES_REQUESTED",
        "body": "Needs a fix",
        "commit_id": "9" * 40,
        "submitted_at": "2026-12-29T02:00:00Z",
    }
    return app_guard, guard, signer, payload, json.dumps([review])


def test_ordinary_woofbot_guard_requires_exact_owner_reconciliation():
    from datetime import datetime, timezone

    app_guard, guard, signer, payload, raw = _guard_fixture()
    try:
        app_guard.evaluate_payload(
            payload,
            raw,
            expected_login=signer["login"],
            expected_id=signer["id"],
            now=datetime(2026, 12, 29, 3, 0, tzinfo=timezone.utc),
        )
    except guard.ReviewGuardError as exc:
        assert "uncleared Woofbot blockers" in str(exc)
    else:
        raise AssertionError("active blocker must refuse ordinary approval")

    reconciliation = {
        "blocker_ids": [44],
        "reason": "Blocker repaired and verified in exact fixture head",
        "evidence_sha256": "e" * 64,
    }
    count = app_guard.evaluate_payload(
        payload,
        raw,
        expected_login=signer["login"],
        expected_id=signer["id"],
        reconciliation=reconciliation,
        now=datetime(2026, 12, 29, 3, 0, tzinfo=timezone.utc),
    )
    assert count == 1
    try:
        app_guard.evaluate_payload(
            payload,
            raw,
            expected_login=signer["login"],
            expected_id=signer["id"],
            reconciliation={**reconciliation, "blocker_ids": [999]},
            now=datetime(2026, 12, 29, 3, 0, tzinfo=timezone.utc),
        )
    except guard.ReviewGuardError as exc:
        assert "name every active Woofbot blocker" in str(exc)
    else:
        raise AssertionError("partial blocker set must fail closed")


def test_ordinary_woofbot_guard_duplicate_key_and_input_validation():
    import json

    app_guard, _guard, signer, payload, raw = _guard_fixture()
    payload = dict(payload)
    payload["body"] = (
        "## Scope and head\n\nReviewed.\n\n## Verified\n\nOk.\n\n## Limits\n\nNone.\n"
        "<!-- woofbot-review:v1 key=fixture-key reviewer=oracle -->\n"
    )
    reviews = json.loads(raw)
    reviews.append(
        {
            "id": 55,
            "user": signer,
            "state": "APPROVED",
            "body": "<!-- woofbot-review:v1 key=fixture-key reviewer=oracle -->",
            "commit_id": payload["commit_id"],
            "submitted_at": "2026-12-29T02:01:00Z",
        }
    )
    assert (
        app_guard.duplicate_review_id(
            payload,
            reviews,
            expected_login=signer["login"],
            expected_id=signer["id"],
        )
        == 55
    )
    assert app_guard.owner_reconciliation("", "", "") is None
    try:
        app_guard.owner_reconciliation("44", "", "")
    except app_guard.AppReviewGuardError as exc:
        assert "together" in str(exc)
    else:
        raise AssertionError("partial recovery inputs must fail")
    assert app_guard.parse_blocker_ids("50,44,44") == [44, 50]
    try:
        app_guard.parse_blocker_ids("0")
    except app_guard.AppReviewGuardError:
        pass
    else:
        raise AssertionError("invalid blocker ID must fail")


def test_app_review_workflow_wires_guard_recovery_and_receipt():
    workflow = load()
    inputs = triggers(workflow)["workflow_dispatch"]["inputs"]
    for key in (
        "recovery_blocker_ids",
        "recovery_reason",
        "recovery_evidence_sha256",
    ):
        assert key in inputs
    steps = workflow_steps()
    names = [step.get("name") for step in steps]
    assert "Guard same-signer blockers and refuse duplicate review" in names
    assert "Write Woofbot recovery receipt" in names
    guard_step = next(
        step
        for step in steps
        if step.get("name") == "Guard same-signer blockers and refuse duplicate review"
    )
    assert "woofbot_review_guard" in guard_step["run"]
    assert "app_review_guard" in guard_step["run"]
    assert "RECOVERY_BLOCKER_IDS" in guard_step["env"]
    receipt_step = next(
        step for step in steps if step.get("name") == "Write Woofbot recovery receipt"
    )
    assert "woofbot-recovery-receipt.json" in receipt_step["run"]
    assert "guard.RECEIPT_KEYS" in receipt_step["run"]


def test_validate_base_allows_only_default_or_verified_stacked_chain():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "scripts/lib/review_stack.py" in text
    assert '--repository "$GITHUB_REPOSITORY"' in text
    assert '--base "$base"' in text
    assert '--default "$default_branch"' in text
    assert "neither ${default_branch} nor a unique open stacked PR chain" in text
