"""Static wiring/security tests for the connected formal review workflow."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "agentic-review.yml"
DISPATCH_PATH = ROOT / ".github" / "workflows" / "formal-review-dispatch.yml"


def load(path=WORKFLOW_PATH):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def triggers(workflow):
    return workflow.get("on") or workflow.get(True)


def test_formal_mode_defaults_off_and_is_separate_from_comment_lane():
    workflow = load()
    inputs = triggers(workflow)["workflow_call"]["inputs"]
    formal = inputs["formal_review"]
    assert formal["type"] == "boolean"
    assert formal["default"] is False
    jobs = workflow["jobs"]
    assert "!inputs.formal_review" in jobs["opencode_publish"]["if"]
    assert "!inputs.formal_review" in jobs["notify"]["if"]
    assert "opencode-review.md" in str(jobs["opencode"]["steps"])
    assert "formal-review-prompt.md" in str(jobs["opencode"]["steps"])
    for agent in ("junie", "gemini"):
        assert f"Validate {agent.capitalize()} formal review" in str(
            jobs[agent]["steps"]
        )
        assert "junie-formal.json" in str(
            jobs[agent]["steps"]
        ) or "gemini-formal.json" in str(jobs[agent]["steps"])


def test_formal_publish_job_is_serialized_read_only_and_invokes_runner():
    workflow = load()
    job = workflow["jobs"]["formal_publish"]
    assert job["concurrency"]["cancel-in-progress"] is False
    assert "formal-publish-" in job["concurrency"]["group"]
    assert job["permissions"] == {"contents": "read"}
    assert job["if"].startswith("${{ always() && inputs.formal_review")
    assert "github.actor == github.repository_owner" in job["if"]
    assert "github.triggering_actor == github.repository_owner" in job["if"]
    assert "github.event_name == 'workflow_dispatch'" in job["if"]
    parse = workflow["jobs"]["parse"]
    assert "Enforce formal owner dispatch identity" in str(parse["steps"])
    assert "EVENT_SENDER_LOGIN" in str(parse["steps"])
    assert "triggering_id" in str(parse["steps"])
    assert "Formal review sender numeric identity mismatch" in str(parse["steps"])
    rendered = yaml.safe_dump(job, sort_keys=True)
    for lane in ("opencode", "junie", "gemini", "woofdy"):
        assert f"--lane {lane}" in rendered
        assert f"formal-reviews/{lane}-formal.json" in rendered
    assert "WOOFDY_GITHUB_APP_PRIVATE_KEY" in rendered
    assert "vars.WOOFDY_GITHUB_APP_CLIENT_ID" in rendered
    assert "woofdy" in str(workflow["jobs"]["formal_publish"]["needs"])
    assert "--trigger-authorized" in rendered
    assert "--artifact-meta" in rendered
    assert "--mode plan" in rendered
    assert "--mode publish" in rendered
    assert "--intent-file" in rendered
    assert "formal-intent" in rendered
    assert "--completeness-adjudicated" in rendered
    assert "--recovery-owner-login" in rendered
    assert "--recovery-blocker-ids" in rendered
    assert "--recovery-reason" in rendered
    assert "--recovery-evidence-sha256" in rendered
    assert "--recovery-artifact-sha256" in rendered
    assert "Verify owner dispatch and trusted reference" in rendered
    assert "sandbox/formal-qualification" in rendered
    assert "formal-receipts" in rendered
    assert "permission-pull-requests: write" in rendered
    assert "permission-contents: read" in rendered
    assert "permission-checks: read" in rendered
    assert "OPENCODE_GITHUB_APP_PRIVATE_KEY" in rendered
    assert "JUNIE_GITHUB_APP_PRIVATE_KEY" in rendered
    assert "GEMINI_GITHUB_APP_PRIVATE_KEY" in rendered
    assert "formal_completeness_adjudicated" in str(
        triggers(load())["workflow_call"]["inputs"]
    )


def test_dispatch_entry_point_only_triggers_formal_reusable_workflow():
    dispatch = load(DISPATCH_PATH)
    assert list(triggers(dispatch)) == ["workflow_dispatch"]
    job = dispatch["jobs"]["formal_review"]
    assert (
        job["uses"] == "randytarampi/dotfiles/.github/workflows/agentic-review.yml@main"
    )
    assert job["with"]["formal_review"] is True
    assert "pr_number" in job["with"]
    assert "trusted_ref" in job["with"]
    assert "OPENCODE_GITHUB_APP_PRIVATE_KEY" in str(job["secrets"])
    assert "JUNIE_GITHUB_APP_PRIVATE_KEY" in str(job["secrets"])
    assert "GEMINI_GITHUB_APP_PRIVATE_KEY" in str(job["secrets"])
    assert "WOOFDY_GITHUB_APP_PRIVATE_KEY" in str(job["secrets"])
    assert "completeness_adjudicated" in str(
        triggers(dispatch)["workflow_dispatch"]["inputs"]
    )
    assert "formal_completeness_adjudicated" in str(job["with"])
    for key in (
        "recovery_blocker_ids",
        "recovery_reason",
        "recovery_evidence_sha256",
        "recovery_artifact_sha256",
    ):
        assert key in triggers(dispatch)["workflow_dispatch"]["inputs"]
        assert key in job["with"]
        assert key in triggers(load())["workflow_call"]["inputs"]
    assert list(triggers(load(WORKFLOW_PATH))) == ["workflow_call"]


def test_formal_prompt_requires_empty_comments_until_anchors_qualified():
    prompt = (ROOT / "configs" / "review" / "formal-review-prompt.md").read_text(
        encoding="utf-8"
    )
    assert "must be `[]`" in prompt
    assert "put any line-specific observations in `findings`/`body`" in prompt


def test_formal_junie_typed_requests_fail_closed_as_unsupported():
    workflow = load()
    parse_steps = workflow["jobs"]["parse"]["steps"]
    step = next(
        item
        for item in parse_steps
        if item.get("name") == "Reject unsupported formal Junie typed requests"
    )
    assert step["if"] == "${{ inputs.formal_review }}"
    assert "AGENTS" in step["env"]
    assert "UNSUPPORTED" in step["run"]
    assert "prose summary" in step["run"]
    dispatch = load(DISPATCH_PATH)
    description = triggers(dispatch)["workflow_dispatch"]["inputs"]["agents"][
        "description"
    ]
    assert "junie formal typed is UNSUPPORTED" in description


def test_woofdy_prompt_reconciles_canonical_method_with_trusted_adapter_gates():
    workflow = load()
    step = next(
        item
        for item in workflow["jobs"]["woofdy"]["steps"]
        if item.get("name") == "Execute isolated read-only OpenCode v2"
    )
    run = step["run"]
    assert (
        "trusted adapter independently reads and enforces live required checks" in run
    )
    assert "do not declare check state or trusted adapter metadata UNKNOWN" in run
    assert "exact JSON schema and exact body headings" in run
    assert "Your entire final response must be the single strict JSON object" in run
    assert "review_method_prompt" in run


def test_canonical_formal_method_replaces_communication_section_and_binds_digest():
    import sys

    if str(ROOT / "scripts" / "lib") not in sys.path:
        sys.path.insert(0, str(ROOT / "scripts" / "lib"))
    import review_method_prompt as method

    text = method.canonical_formal_method(ROOT)
    assert "## Communication and output" not in text
    assert "## Woofdy formal output" in text
    assert "## References and portable bundles" in text
    assert "exact body headings" in text
    assert (
        "Set the JSON top-level `verdict` to the canonical Code-review verdict only"
        in text
    )
    assert "do not downgrade the top-level code-review verdict" in text
    digest = method.woofdy_prompt_bytes(ROOT)
    assert b"Formal Review Envelope output contract" in digest
    assert b"## Woofdy formal output" in digest
