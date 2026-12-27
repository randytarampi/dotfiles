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
    assert "actions" not in job["permissions"]


def test_workflow_has_bounded_execution():
    workflow = load()
    job = review_job()
    assert job["timeout-minutes"] == 15
    assert workflow["concurrency"]["group"] == "app-review-${{ inputs.pr_number }}"
    assert workflow["concurrency"]["cancel-in-progress"] is False


def test_guard_runs_before_submit_and_exposes_owner_recovery_inputs():
    workflow = load()
    inputs = triggers(workflow)["workflow_dispatch"]["inputs"]
    assert "supersede_review_ids" in inputs
    assert "supersede_reason" in inputs
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "Guard same-signer blockers and verify fresh head/base" in text
    assert text.index("Guard same-signer blockers") < text.index("Submit review")
    assert "current-review-pages.json" in text
    assert "--expected-login" in text and "353209076" in text
    assert "REVIEW_BASE_SHA" in text
    assert "head/state changed before review POST" in text
    assert "base target or base SHA changed before review POST" in text


def test_changed_file_inventory_rejects_truncation_and_keeps_renames():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert ".previous_filename // empty" in text
    assert '"$count" -ge 3000' in text
    assert "refusing APPROVE" in text


def test_review_readback_checks_actor_state_head_and_base():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "actor_login" in text and "actor_id" in text
    assert "is not the verified Woofbot App" in text
    assert "PR state/head changed during submission" in text
    assert "PR base target/SHA changed during submission" in text
    assert "inspect and reconcile that review" in text
    assert "use a new idempotency key" not in text
