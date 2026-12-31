"""Static wiring/security tests for the connected formal review workflow."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "agentic-review.yml"
DISPATCH_PATH = ROOT / ".github" / "workflows" / "formal-review-dispatch.yml"
PUBLISH_PATH = ROOT / ".github" / "workflows" / "formal-review-publish.yml"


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


def test_formal_publish_workflow_is_separate_serialized_and_attestation_bound():
    publish = load(PUBLISH_PATH)
    job = publish["jobs"]["formal_publish"]
    assert job["concurrency"]["cancel-in-progress"] is False
    assert (
        job["concurrency"]["group"]
        == "review-publish-${{ github.repository }}-${{ inputs.pr_number }}"
    )
    assert "github.ref == 'refs/heads/main'" in job["if"]
    assert "formal-review-publish.yml@refs/heads/main" in job["if"]
    raw_workflow = PUBLISH_PATH.read_text(encoding="utf-8")
    assert "WORKFLOW_REF" in raw_workflow
    assert "WORKFLOW_SHA" in raw_workflow
    assert (
        "name: formal-recovery-receipt-${{ github.run_id }}-${{ github.run_attempt }}-${{ inputs.pr_number }}-${{ inputs.lane }}"
        in raw_workflow
    )
    assert "formal-reviews/producer-attestation.json" in raw_workflow
    recovery_step = next(
        step
        for step in job["steps"]
        if step.get("name") == "Upload formal recovery receipt"
    )
    assert "hashFiles('formal-receipts/*-recovery-receipt.json')" in str(
        recovery_step["if"]
    )
    step_names = [step.get("name") for step in job["steps"]]
    mint_names = [name for name in step_names if name and name.startswith("Mint ")]
    assert step_names.index("Verify owner dispatch and trusted reference") < min(
        step_names.index(name) for name in mint_names
    )
    assert publish["permissions"] == {"actions": "read", "contents": "read"}
    inputs = triggers(publish)["workflow_dispatch"]["inputs"]
    for key in (
        "pr_number",
        "lane",
        "trusted_ref",
        "producer_run_id",
        "producer_run_attempt",
        "artifact_id",
        "artifact_digest",
        "recovery_blocker_ids",
        "recovery_reason",
        "recovery_evidence_sha256",
    ):
        assert key in inputs
    rendered = yaml.safe_dump(publish, sort_keys=True)
    raw = PUBLISH_PATH.read_text(encoding="utf-8")
    assert "formal_review_artifact_origin.py" in raw
    assert "--producer-context-file" in rendered
    assert "--attestation-file" in rendered
    assert "RULES_READBACK_TOKEN" not in rendered
    assert "ACTIONS_READ_TOKEN" in rendered
    assert "permission-administration: read" not in rendered
    assert "--input-file" in rendered
    assert "--metadata-dir" in rendered
    assert "artifact_digest" in raw
    assert "--mode plan" in rendered
    assert "--mode publish" in rendered
    assert "--completeness-adjudicated" not in rendered
    assert "--recovery-owner-login" in rendered
    assert "--recovery-blocker-ids" in rendered
    assert "--recovery-reason" in rendered
    assert "--recovery-evidence-sha256" in rendered
    assert "--recovery-artifact-sha256" in rendered
    assert "Verify owner dispatch and trusted reference" in rendered
    assert "sandbox/formal-qualification" not in rendered
    assert "formal-receipts" in rendered
    assert "permission-pull-requests: write" in rendered
    assert "permission-contents: read" in rendered
    assert "permission-checks: read" in rendered
    assert "OPENCODE_GITHUB_APP_PRIVATE_KEY" in rendered
    assert "GEMINI_GITHUB_APP_PRIVATE_KEY" in rendered
    assert "WOOFDY_GITHUB_APP_PRIVATE_KEY" in rendered
    assert "vars.WOOFDY_GITHUB_APP_CLIENT_ID" in rendered
    assert (
        "name: formal-intent-${{ github.run_id }}-${{ github.run_attempt }}-${{ inputs.pr_number }}-${{ inputs.lane }}"
        in raw
    )
    # Agentic reusable workflow no longer contains a publisher or completeness bypass.
    reusable = load()
    assert "formal_publish" not in reusable["jobs"]
    assert "formal_completeness_adjudicated" not in str(triggers(reusable))
    parse = reusable["jobs"]["parse"]
    assert "Enforce formal owner dispatch identity" in str(parse["steps"])
    assert "EVENT_SENDER_LOGIN" in str(parse["steps"])
    assert "triggering_id" in str(parse["steps"])
    assert "Formal review sender numeric identity mismatch" in str(parse["steps"])


def test_dispatch_entry_point_is_analyze_only_and_separate_workflows_exist():
    dispatch = load(DISPATCH_PATH)
    assert list(triggers(dispatch)) == ["workflow_dispatch"]
    inputs = triggers(dispatch)["workflow_dispatch"]["inputs"]
    assert set(inputs) == {"pr_number", "agents", "trusted_ref"}
    job = dispatch["jobs"]["formal_review"]
    assert (
        job["uses"] == "randytarampi/dotfiles/.github/workflows/agentic-review.yml@main"
    )
    assert job["with"]["formal_review"] is True
    assert "completeness_adjudicated" not in inputs
    assert "recovery_blocker_ids" not in inputs
    assert "OPENCODE_GITHUB_APP_PRIVATE_KEY" not in str(job["secrets"])
    assert "WOOFDY_GITHUB_APP_PRIVATE_KEY" not in str(job["secrets"])
    assert "OPENCODE_API_KEY" in str(job["secrets"])
    assert list(triggers(load(WORKFLOW_PATH))) == ["workflow_call"]
    assert list(triggers(load(PUBLISH_PATH))) == ["workflow_dispatch"]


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
        if item.get("name") == "Reject unsupported formal reviewer lanes"
    )
    assert step["if"] == "${{ inputs.formal_review }}"
    assert "AGENTS" in step["env"]
    assert "UNSUPPORTED" in step["run"]
    assert "prose summary" in step["run"]
    assert "opencode|gemini|woofdy" in step["run"]
    assert "copilot)" in step["run"]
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


def test_formal_publish_gate_rejects_bad_ref_revision_policy_before_any_mint(
    tmp_path,
):
    import os
    import subprocess

    publish = load(PUBLISH_PATH)
    step = next(
        item
        for item in publish["jobs"]["formal_publish"]["steps"]
        if item.get("name") == "Verify owner dispatch and trusted reference"
    )
    bindir = tmp_path / "bin"
    bindir.mkdir()
    gh = bindir / "gh"
    gh.write_text(
        "#!/bin/sh\n"
        'case "$*" in\n'
        '  *"/users/"*) printf "592216\\n" ;;\n'
        '  *"/git/ref/heads/main"*) printf "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\\n" ;;\n'
        "  *) exit 1 ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    base = {
        **os.environ,
        "PATH": str(bindir) + os.pathsep + os.environ.get("PATH", ""),
        "GH_TOKEN": "token",
        "GITHUB_REPOSITORY": "randytarampi/dotfiles",
        "ACTOR": "randytarampi",
        "TRIGGERING_ACTOR": "randytarampi",
        "OWNER": "randytarampi",
        "EVENT": "workflow_dispatch",
        "EVENT_SENDER_LOGIN": "randytarampi",
        "EVENT_SENDER_ID": "592216",
        "REF": "refs/heads/main",
        "WORKFLOW_REF": "randytarampi/dotfiles/.github/workflows/formal-review-publish.yml@refs/heads/main",
        "WORKFLOW_SHA": "a" * 40,
        "POLICY_REF": "a" * 40,
        "PR_NUMBER": "42",
        "PRODUCER_RUN_ID": "900",
        "PRODUCER_RUN_ATTEMPT": "1",
        "ARTIFACT_ID": "700",
        "ARTIFACT_DIGEST": "b" * 64,
    }
    ok = subprocess.run(
        ["bash", "-c", step["run"]],
        env=base,
        text=True,
        capture_output=True,
        check=False,
    )
    assert ok.returncode == 0, ok.stderr
    for mutation in (
        {"REF": "refs/heads/feature"},
        {
            "WORKFLOW_REF": "randytarampi/dotfiles/.github/workflows/app-review.yml@refs/heads/main"
        },
        {"WORKFLOW_SHA": "c" * 40},
        {"POLICY_REF": "c" * 40},
        {"TRIGGERING_ACTOR": "other"},
    ):
        env = {**base, **mutation}
        result = subprocess.run(
            ["bash", "-c", step["run"]],
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        assert result.returncode != 0, mutation
