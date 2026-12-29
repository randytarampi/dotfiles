import json
import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]


def read(path):
    return (ROOT / path).read_text(encoding="utf-8")


def test_normal_lanes_pin_and_verify_trusted_assets_without_workspace_checkout():
    workflow = read(".github/workflows/agentic-review.yml")
    assert workflow.count('trusted_sha="${TRUSTED_REF:-${GITHUB_SHA}}"') == 3
    assert workflow.count("TRUSTED_REF: ${{ inputs.trusted_ref }}") == 3
    assert "github.workflow_sha" not in workflow
    assert (
        'description: "Required immutable 40-hex dotfiles commit containing trusted review assets"'
        in workflow
    )
    assert "required: true\n        type: string" in workflow
    assert 'required: false\n        default: ""' not in workflow
    assert "inputs.trusted_ref || github.sha" not in workflow
    assert 'trusted_sha="b144' not in workflow
    # Three trusted asset checks plus three exact PR-head checks, plus formal publisher.
    assert workflow.count("rev-parse HEAD") == 6
    assert workflow.count("verify-ci-assets.py") == 4
    assert "repository: randytarampi/dotfiles" not in workflow
    assert "ref: main" not in workflow
    # Every normal reviewer lane uses non-persistent read-only checkout credentials.
    assert "persist-credentials: true" not in workflow
    assert "contents: write" not in workflow
    assert "Configure git identity" not in workflow


def test_label_dispatch_keeps_fork_secrets_in_trusted_base_context():
    for path in (
        ".github/workflows/agent-review.yml",
        "configs/review/dispatcher-stub.yml",
    ):
        stub = read(path)
        assert "pull_request_target:" in stub
        assert "pull_request_target: # zizmor: ignore[dangerous-triggers]" in stub
        assert "never checks out or executes PR code" in stub
        assert "  pull_request:\n" not in stub
        assert "types: [labeled]" in stub
        assert "secrets: inherit" in stub
        assert "id-token: write" not in stub
        assert "issues: write" not in stub
        assert "pull-requests: write" in stub
        assert "actions/checkout@" not in stub
    reviewer = read(".github/workflows/agentic-review.yml")
    assert '$event_name == "pull_request_target"' in reviewer
    lint = read(".github/actionlint.yaml")
    assert ".github/workflows/agentic-review.yml:" in lint
    assert 'input "client-id" is not defined' in lint


def test_scheduled_runs_derive_a_nonempty_trusted_ref_from_the_commit_sha():
    workflow = read(".github/workflows/agentic-review.yml")
    assert workflow.count("TRUSTED_REF: ${{ inputs.trusted_ref }}") == 3
    assert workflow.count('trusted_sha="${TRUSTED_REF:-${GITHUB_SHA}}"') == 3
    assert "GITHUB_SHA" in workflow
    assert '[[ "${trusted_sha}" =~ ^[0-9a-f]{40}$ ]]' in workflow


def test_manifest_verification_precedes_codegraph_execution():
    workflow = read(".github/workflows/agentic-review.yml")
    assert workflow.index("verify-ci-assets.py") < workflow.index(
        "opencode run --standalone"
    )


def test_read_only_generation_and_scoped_publication():
    workflow = read(".github/workflows/agentic-review.yml")
    for agent in ("junie", "gemini"):
        section = re.search(rf"(?ms)^  {agent}:$(.*?)(?=^  \w)", workflow).group(1)
        assert "permissions:\n      contents: read\n" in section
        assert "issues: write" not in section
        assert "contents: write" not in section
        assert "persist-credentials: false" in section
        assert "refs/pull/{0}/head" in section
        assert "Verify exact requested PR head" in section
        assert "git rev-parse HEAD" in section
        assert "actions/upload-artifact@v7" in section
    assert 'silent_mode: "true"' in workflow
    assert "steps.junie.outputs.junie_summary" in workflow
    assert "steps.gemini.outputs.summary" in workflow
    gemini_step = workflow.split("      - id: gemini\n", 1)[1].split(
        "      - name: Save Gemini review", 1
    )[0]
    assert re.search(
        r'^          gemini_cli_version: "0[.]66[.]0"$',
        gemini_step,
        re.M,
    )
    assert re.search(
        r"^          gemini_model: .*vars[.]GEMINI_REVIEW_MODEL.*gemini-3[.]5-flash-lite.*$",
        gemini_step,
        re.M,
    )
    policy_line = next(
        line
        for line in gemini_step.splitlines()
        if line.startswith("          settings: ")
    )
    policy = json.loads(policy_line.split("settings: ", 1)[1].strip("'"))
    expected_policy = {
        "tools": {
            "core": ["ReadFileTool", "GlobTool"],
            "exclude": ["run_shell_command", "write_file", "replace", "web_fetch"],
        },
        "hooksConfig": {"enabled": False},
        "security": {"blockGitExtensions": True},
    }
    assert policy == expected_policy
    assert "GEMINI_CLI_SYSTEM_SETTINGS_PATH=" in workflow
    assert "SYSTEM_POLICY: " in workflow
    assert "gemini-system-settings.json" in workflow
    notify = workflow.split("  notify:\n", 1)[1]
    assert "permissions:\n      contents: read" in notify
    assert "steps.junie_app.outputs.token" in notify
    assert "steps.gemini_app.outputs.token" in notify
    assert "vars.JUNIE_GITHUB_APP_ID" in notify
    assert "vars.GEMINI_GITHUB_APP_ID" in notify
    assert "secrets.JUNIE_GITHUB_APP_PRIVATE_KEY" in notify
    assert "secrets.GEMINI_GITHUB_APP_PRIVATE_KEY" in notify
    assert notify.count("permission-pull-requests: write") == 2
    assert "actions/download-artifact@v8" in notify
    assert "grep -q '[^[:space:]]'" in notify
    assert "gh api --paginate" in notify
    assert "jq -rs --arg marker" in notify
    assert "app_slug" in notify
    assert "gh api --method PATCH" in notify
    assert "gh api --method POST" in notify
    assert "FALLBACK_APP_TOKEN" not in notify
    assert "github.event.comment.id || github.run_id" in workflow


def test_opencode_v2_labels_comments_and_isolated_app_publication():
    workflow = read(".github/workflows/agentic-review.yml")
    opencode = workflow.split("\n  opencode:\n", 1)[1].split(
        "\n  opencode_publish:\n", 1
    )[0]
    publisher = workflow.split("\n  opencode_publish:\n", 1)[1].split(
        "\n  junie:\n", 1
    )[0]
    assert "contents: read" in opencode
    assert "contents: write" not in opencode
    assert "id-token: write" not in opencode
    assert "persist-credentials: false" in opencode
    assert "path: review-source" in opencode
    assert "Verify exact PR head" in opencode
    assert (
        "npm install --global --allow-scripts=@opencode/cli @opencode/cli@2.6.7"
        in opencode
    )
    assert "--dangerously-allow-all-scripts" not in opencode
    assert "npm config set allow-scripts" not in opencode
    # Actions runners use direct provider endpoints; no local LiteLLM proxy.
    assert "Start runner-local LiteLLM" not in opencode
    assert "litellm[proxy]" not in opencode
    assert "review-free-litellm" not in opencode
    assert "4907" not in opencode
    # Run third-party lifecycle scripts before fetching any untrusted PR files.
    assert opencode.index("name: Install pinned OpenCode v2") < opencode.index(
        "uses: actions/checkout@v7"
    )
    assert "opencode run --standalone --archived --format json" in opencode
    assert "--agent review" in opencode
    assert '"action": "*", "resource": "*", "effect": "deny"' in opencode
    assert '"action": "read", "resource": "*", "effect": "allow"' in opencode
    assert 'config["mcp"] = {}' in opencode
    assert 'config["plugins"] = []' in opencode
    assert 'config["default_agent"] = "review"' in opencode
    assert "OPENCODE_CONFIG_DIR=" in opencode
    assert "XDG_CONFIG_HOME=" in opencode
    assert "anomalyco/opencode/github@" not in opencode
    assert "OPENCODE_GITHUB_APP_PRIVATE_KEY" not in opencode
    assert "actions/upload-artifact@v7" in opencode
    assert "contents: read" in publisher
    assert "actions/checkout@" not in publisher
    assert "OPENCODE_API_KEY" not in publisher
    assert "actions/create-github-app-token@v3" in publisher
    assert "vars.OPENCODE_GITHUB_CLIENT_ID" in publisher
    assert "client-id: ${{ vars.OPENCODE_GITHUB_CLIENT_ID }}" in publisher
    assert "secrets.OPENCODE_GITHUB_APP_PRIVATE_KEY" in publisher
    assert "permission-pull-requests: write" in publisher
    assert "opencode-randytarampi-ca" in publisher
    assert "app-id:" not in publisher
    assert "permission-contents: write" not in publisher
    assert "Require OpenCode App publisher configuration" not in publisher
    assert "EXPECTED_APP_ID" not in publisher
    assert "EXPECTED_CLIENT_ID" not in publisher
    assert 'gh api "/apps/' not in publisher
    assert '[[ "${APP_SLUG}" == opencode-randytarampi-ca ]]' in publisher
    assert "needs.opencode.outputs.head" in publisher
    assert (
        "agent-review:opencode:v2 publisher=opencode-randytarampi-ca head=" in publisher
    )
    assert "gh api --paginate" in publisher
    assert "gh api --method PATCH" in publisher
    assert "gh api --method POST" in publisher
    assert 'review-opencode" then "opencode"' in workflow
    assert 'review-all" then "junie,copilot"' in workflow
    assert 'review-gemini" then "gemini"' in workflow
    fix = read(".github/workflows/agentic-review-fix.yml")
    assert 'OPENCODE_VERSION: "2.2.5"' in fix


@pytest.mark.parametrize(
    ("reported", "npm_exit", "expected_success"),
    [
        ("2.6.7", 0, True),
        ("v2.6.7", 0, True),
        ("opencode 2.6.7", 0, True),
        ("opencode v2.6.7", 0, True),
        ("opencode v2.3.0", 0, False),
        ("opencode v2.6.6", 0, False),
        ("opencode v1.19.5", 0, False),
        ("", 0, False),
        ("opencode v2.6.7", 1, False),
    ],
)
def test_opencode_pinned_installer_accepts_only_expected_version(
    tmp_path, reported, npm_exit, expected_success
):
    """Exercise the actual Actions install step with isolated CLI stubs."""
    workflow = yaml.safe_load(read(".github/workflows/agentic-review.yml"))
    install = next(
        step["run"]
        for step in workflow["jobs"]["opencode"]["steps"]
        if step.get("name") == "Install pinned OpenCode v2"
    )
    bindir = tmp_path / "bin"
    bindir.mkdir()
    npm = bindir / "npm"
    npm.write_text(
        '#!/bin/sh\nprintf "%s\\n" "$@" > "$INSTALL_ARGS_FILE"\n'
        'exit "$MOCK_NPM_EXIT"\n',
        encoding="utf-8",
    )
    npm.chmod(0o755)
    cli = bindir / "opencode"
    cli.write_text(
        '#!/bin/sh\n[ "$1" = "--version" ] || exit 64\n'
        'printf "%s\\n" "$MOCK_OPENCODE_VERSION"\n',
        encoding="utf-8",
    )
    cli.chmod(0o755)
    env = {
        **os.environ,
        "PATH": str(bindir) + os.pathsep + os.environ.get("PATH", ""),
        "INSTALL_ARGS_FILE": str(tmp_path / "npm-args"),
        "MOCK_NPM_EXIT": str(npm_exit),
        "MOCK_OPENCODE_VERSION": reported,
    }
    result = subprocess.run(
        ["bash", "-c", install],
        cwd=tmp_path,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert (result.returncode == 0) is expected_success, result.stderr + result.stdout
    assert (tmp_path / "npm-args").read_text().splitlines() == [
        "install",
        "--global",
        "--allow-scripts=@opencode/cli",
        "@opencode/cli@2.6.7",
    ]
    if npm_exit == 0:
        assert "Installed OpenCode CLI version:" in result.stdout
    if npm_exit == 0 and not expected_success:
        assert "Unexpected OpenCode CLI version" in result.stderr


def test_opencode_review_runner_attaches_diff_and_rubric_as_text():
    """OpenCode v2 --file imports text files into the model input."""
    workflow = yaml.safe_load(read(".github/workflows/agentic-review.yml"))
    runner = next(
        step["run"]
        for step in workflow["jobs"]["opencode"]["steps"]
        if step.get("name") == "Execute isolated read-only OpenCode v2"
    )
    assert "--file review-diff.patch --file review-rubric.md" in runner
    assert "The full diff and trusted rubric are attached as text" in runner
    assert "Do NOT output tool requests" in runner
    publisher = workflow["jobs"]["opencode_publish"]["steps"]
    check = next(
        step["run"]
        for step in publisher
        if step.get("name")
        == "Verify exact head and nonempty review before minting App token"
    )
    assert 'grep -Eq "^## ' in check
    assert "[[:blank:]]*$" in check
    assert "review/opencode-review.md" in check
    assert "for heading in Verdict Findings Evidence" in check


@pytest.mark.parametrize(
    ("kind", "expected_success", "expected_error"),
    [
        ("complete", True, ""),
        ("tool_json", False, "textual tool request"),
        ("no_headings", False, "structured review"),
        ("no_evidence", False, "Evidence"),
        ("disallowed_tool", False, "disallowed review tool"),
        ("event_error", False, "inference error"),
        ("no_start", False, "Missing, incomplete"),
        ("synthetic_only", False, "Missing, incomplete"),
    ],
)
def test_opencode_review_validator_rejects_nonreviews(
    tmp_path, kind, expected_success, expected_error
):
    """Exercise the actual inline output validator, not a reimplementation."""
    workflow = yaml.safe_load(read(".github/workflows/agentic-review.yml"))
    runner = next(
        step["run"]
        for step in workflow["jobs"]["opencode"]["steps"]
        if step.get("name") == "Execute isolated read-only OpenCode v2"
    )
    code = runner.split("python3 - <<'PY'\n", 1)[1].split("\nPY", 1)[0]
    good = (
        "## Verdict\n"
        "INCONCLUSIVE: the selected hunks need a downstream consumer check.\n\n"
        "## Findings\n"
        "- No verified blocking issue; test a real consumer before merging.\n\n"
        "## Evidence\n"
        "- Examined the supplied review-diff.patch and review-rubric.md; no host validation.\n"
    )
    if kind == "tool_json":
        text = json.dumps(
            {
                "name": "read",
                "parameters": {
                    "path": "review-diff.patch",
                    "offset": 1,
                    "limit": 2000,
                    "explanation": "Please read this file before I can make a decision.",
                },
            }
        )
    elif kind == "no_headings":
        text = "This is a preliminary step and I need to read the diff. " * 4
    elif kind == "no_evidence":
        text = good.split("## Evidence", 1)[0]
    else:
        text = good
    events = []
    if kind != "no_start":
        events.append({"type": "step_start"})
    if kind == "event_error":
        events.append(
            {"type": "error", "error": {"message": "provider rejected request"}}
        )
    if kind == "disallowed_tool":
        events.append({"type": "tool_use", "part": {"tool": "bash"}})
    events.append(
        {"type": "text", "part": {"text": text, "synthetic": kind == "synthetic_only"}}
    )
    (tmp_path / "opencode-review.jsonl").write_text(
        "\n".join(json.dumps(event) for event in events) + "\n",
        encoding="utf-8",
    )
    env = {**os.environ, "RUNNER_TEMP": str(tmp_path), "REVIEWED_HEAD": "e" * 40}
    result = subprocess.run(
        ["python3", "-c", code],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert (result.returncode == 0) is expected_success, result.stderr
    if expected_success:
        assert (tmp_path / "opencode-review.md").read_text() == good.strip() + "\n"
        assert (tmp_path / "opencode-review-head.txt").read_text() == "e" * 40 + "\n"
    else:
        assert expected_error in result.stderr
        assert not (tmp_path / "opencode-review.md").exists()


def test_ci_opencode_custom_provider_packages_match_v2_contract():
    """V2 accepts aisdk: AI SDK locators; the legacy internal path hides models."""
    config = json.loads(read("configs/opencode/ci/opencode.json"))
    workflow = read(".github/workflows/agentic-review.yml")
    package = config["providers"]["opencode"]["package"]
    assert package == "aisdk:@ai-sdk/openai-compatible"
    assert workflow.count('"package": "aisdk:@ai-sdk/openai-compatible"') == 1
    assert '"npm": "@ai-sdk/openai-compatible"' not in workflow
    assert 'config.setdefault("provider", {})[name]' not in workflow
    assert "@opencode/ai/providers/openai-compatible" not in workflow


def test_multiline_review_outputs_keep_closers_on_their_own_line():
    workflow = read(".github/workflows/agentic-review.yml")
    # Bodies may lack a trailing newline (printf '%s'); always force a newline
    # before the GITHUB_OUTPUT / GITHUB_ENV closer so Actions can parse it.
    assert workflow.count("printf '\\n%s\\n'") >= 4
    assert "printf '%s' \"${JUNIE_REVIEW}\"" in workflow
    assert "printf '%s' \"${GEMINI_SUMMARY}\"" in workflow


def test_dispatcher_is_read_only_and_fix_lane_is_manual_and_allowlisted():
    dispatcher = read("configs/review/dispatcher-stub.yml")
    generated = read(".github/workflows/agent-review.yml")
    fix = read(".github/workflows/agentic-review-fix.yml")
    copilot = read(".github/workflows/copilot-setup-steps.yml")
    assert "contents: read" in dispatcher
    assert "contents: read" in generated
    assert "workflow_dispatch:" in fix
    assert "inputs.trusted_ref" in fix
    assert "github.repository_owner == 'randytarampi'" in fix
    assert "github.actor == github.repository_owner" in fix
    assert "contents: write" in fix
    assert "secrets: inherit" not in fix
    assert "160000" in fix
    assert "environment: agentic-review-fix" in fix
    assert "needs: generate" in fix
    assert "actions/upload-artifact@v7" in fix
    assert "gh pr create --draft" in fix
    assert "trusted_ref" in copilot
    assert 'trusted_sha="b144' not in copilot


def test_copilot_setup_has_a_pinned_default_for_automatic_runs():
    copilot = read(".github/workflows/copilot-setup-steps.yml")
    dispatcher = read(".github/workflows/agent-review.yml")
    pin = re.search(r"(?m)^\s*trusted_ref: ([0-9a-f]{40})$", dispatcher).group(1)
    assert "workflow_dispatch:" in copilot
    assert f"default: {pin}" in copilot
    assert "required: false" in copilot
    assert f"TRUSTED_REF: ${{{{ inputs.trusted_ref || '{pin}' }}}}" in copilot
    assert 'trusted_sha="${TRUSTED_REF}"' in copilot
    assert '[[ "${trusted_sha}" =~ ^[0-9a-f]{40}$ ]]' in copilot
    assert "Authorization: Basic ${git_auth}" in copilot
    assert "inputs.trusted_ref || github.sha" not in copilot
    assert 'trusted_sha="${TRUSTED_REF:-${GITHUB_SHA}}"' not in copilot
    assert (
        "push:\n    paths:\n      - .github/workflows/copilot-setup-steps.yml"
        in copilot
    )
    assert (
        "pull_request:\n    paths:\n      - .github/workflows/copilot-setup-steps.yml"
        in copilot
    )


def test_manual_fix_uses_read_only_cli_generation_and_exact_patch_inputs():
    fix = read(".github/workflows/agentic-review-fix.yml")
    generator, publisher = fix.split("  publish:", 1)
    assert "opencode run --auto" in generator
    # OpenCode v2 run does not accept the legacy --dir flag. The runner's
    # working-directory selects the checked-out PR workspace instead.
    assert "working-directory: ${{ github.workspace }}" in generator
    assert "opencode run --auto --model opencode/big-pickle" in generator
    assert ' --dir "${GITHUB_WORKSPACE}"' not in generator
    assert "anomalyco/opencode/github" not in generator
    assert "use_github_token" not in generator
    assert (
        'OPENCODE_VERSION: "2.2.5"' in generator
        or "OPENCODE_VERSION: '2.2.5'" in generator
    )
    assert (
        'curl -fsSL https://opencode.ai/v2/install | bash -s -- --version "${OPENCODE_VERSION}"'
        in generator
    )
    assert 'export PATH="$HOME/.opencode/bin:$PATH"' in generator
    assert 'printf \'%s/.opencode/bin\\n\' "${HOME}" >> "${GITHUB_PATH}"' in generator
    assert "command -v opencode" in generator
    assert "opencode --version" in generator
    assert 'escaped_version="${OPENCODE_VERSION//./\\\\.}"' in generator
    assert 'version_pattern="(^|[^0-9])${escaped_version}([^0-9]|$)"' in generator
    assert '[[ "${version_output}" =~ ${version_pattern} ]]' in generator
    assert "git commit" not in generator
    assert "git push" not in generator
    assert "gh pr create" not in generator
    assert "base_sha" in generator
    assert "git rev-parse HEAD" in generator
    assert "allowed_paths" in generator
    assert "is_allowed_path" in generator
    assert ".github/*|configs/*|scripts/*|docs/*" not in fix
    assert "git ls-files --others --exclude-standard" in generator
    assert "git add -N" in generator
    assert "git diff --binary" in generator
    assert "agentic-review-bot/${GITHUB_RUN_ID}" in publisher
    assert "^agentic-review-bot/[0-9]+$" in publisher
    assert "git apply --name-only" in publisher
    assert "is_allowed_path" in publisher
    assert "gh pr list --head" in publisher
    assert "gh pr edit" in publisher
    assert "gh pr create --draft" in publisher
    assert "git ls-remote --heads origin" in publisher
    assert "BOT_BRANCH_EXPECTED_TIP" in publisher
    assert 'if [[ "${BOT_BRANCH_EXISTS}" == "true" ]]; then' in publisher
    assert (
        '--force-with-lease="refs/heads/${publish_branch}:${BOT_BRANCH_EXPECTED_TIP}"'
        in publisher
    )


def test_generated_companion_passes_the_same_immutable_sha_to_the_reusable_workflow():
    trusted_sha = "0123456789abcdef0123456789abcdef01234567"
    generated = read("configs/review/dispatcher-stub.yml").replace(
        "__REF__", trusted_sha
    )
    assert f"agentic-review.yml@{trusted_sha}" in generated
    assert f"trusted_ref: {trusted_sha}" in generated
    assert generated.count(trusted_sha) == 3
    reusable = read(".github/workflows/agentic-review.yml")
    assert "trusted_ref:" in reusable
    assert "type: string" in reusable
    incompatible = generated.replace(
        f"trusted_ref: {trusted_sha}", "trusted_ref: deadbeef"
    )
    pin_match = re.search(r"agentic-review\.yml@([0-9a-f]{40})", incompatible)
    trusted_match = re.search(r"trusted_ref: ([0-9a-f]+)", incompatible)
    assert pin_match and trusted_match
    pin = pin_match.group(1)
    trusted = trusted_match.group(1)
    assert pin != trusted


def test_manual_fix_uses_opencode_app_publisher_credentials():
    workflow = read(".github/workflows/agentic-review-fix.yml")
    generate, publish = workflow.split("  publish:\n", 1)
    assert "OPENCODE_GITHUB_CLIENT_ID" not in generate
    assert "OPENCODE_GITHUB_APP_PRIVATE_KEY" not in generate
    assert "environment: agentic-review-fix" in publish
    assert "client-id: ${{ vars.OPENCODE_GITHUB_CLIENT_ID }}" in publish
    assert "private-key: ${{ secrets.OPENCODE_GITHUB_APP_PRIVATE_KEY }}" in publish
    assert "app-id:" not in publish
    assert "secrets.APP_ID" not in publish
    assert "permission-contents: write" in publish
    assert "permission-pull-requests: write" in publish
    assert "GH_TOKEN: ${{ steps.publish.outputs.token }}" in publish
    assert "PUBLISH_APP_SLUG: ${{ steps.publish.outputs.app-slug }}" in publish
    assert "Unexpected OpenCode App slug for manual fix publisher" in publish
    assert "Require OpenCode App fix publisher configuration" not in publish
    assert "EXPECTED_APP_ID" not in publish
    assert "EXPECTED_CLIENT_ID" not in publish
    assert 'gh api "/apps/' not in publish
    assert '[[ "${PUBLISH_APP_SLUG}" == opencode-randytarampi-ca ]]' in publish
    assert 'bot_id="$(gh api "/users/${PUBLISH_APP_SLUG}[bot]" --jq .id)"' in publish
    assert '[[ "${bot_id}" =~ ^[1-9][0-9]*$ ]]' in publish
    assert 'publisher_login="${PUBLISH_APP_SLUG}[bot]"' in publish
    assert 'git config user.name "${publisher_login}"' in publish
    assert (
        "${OPENCODE_BOT_USER_ID}+${publisher_login}@users.noreply.github.com" in publish
    )
    assert "353209076" not in publish
    assert "agentic-review-bot[bot]@users.noreply.github.com" not in publish


def test_manual_fix_push_uses_scoped_github_cli_app_credentials():
    workflow = read(".github/workflows/agentic-review-fix.yml")
    generate, publish = workflow.split("  publish:\n", 1)
    helper = "git -c credential.helper='!gh auth git-credential' push"
    assert "gh auth git-credential" not in generate
    assert publish.count(helper) == 2
    assert "GH_TOKEN: ${{ steps.publish.outputs.token }}" in publish
    assert 'GIT_TERMINAL_PROMPT: "0"' in publish
    assert "persist-credentials: false" in publish
    assert "http.extraheader" not in publish
    assert "Authorization: Bearer" not in publish


def test_actions_review_uses_direct_providers_and_junie_formal_branch():
    workflow = read(".github/workflows/agentic-review.yml")
    assert "litellm" not in workflow.lower()
    assert "review-free" not in workflow
    assert 'description: "Direct provider: free (default selection)' in workflow
    assert '("opencode", "HAS_OPENCODE_KEY")' in workflow
    assert '("cloudflare", "HAS_CLOUDFLARE_KEY")' in workflow
    assert "No free review provider credential available" in workflow
    assert "register_runtime_provider(requested, model, base, key, model)" in workflow
    junie = workflow.split("\n  junie:\n", 1)[1].split("\n  gemini:\n", 1)[0]
    assert "Fetch PR head ref for Junie working branch" in junie
    assert "refs/pull/${PR_NUMBER}/head:refs/remotes/origin/${head_ref}" in junie
    assert (
        "base_branch: ${{ inputs.formal_review && steps.pr_head_ref.outputs.head_ref || '' }}"
        in junie
    )
    assert (
        "attach_github_context_to_custom_prompt: ${{ inputs.formal_review && 'false' || 'true' }}"
        in junie
    )


def _run_opencode_config_step(tmp_path, overrides):
    workflow = yaml.safe_load(read(".github/workflows/agentic-review.yml"))
    step = next(
        step["run"]
        for step in workflow["jobs"]["opencode"]["steps"]
        if step.get("name") == "Configure read-only OpenCode v2 review agent"
    )
    trusted = tmp_path / "trusted"
    config_dir = trusted / "configs" / "opencode" / "ci"
    config_dir.mkdir(parents=True)
    (config_dir / "opencode.json").write_text(
        json.dumps(
            {
                "model": "opencode/big-pickle",
                "providers": {
                    "opencode": {
                        "models": {"big-pickle": {"name": "big-pickle"}},
                        "package": "aisdk:@ai-sdk/openai-compatible",
                        "settings": {"baseURL": "https://opencode.ai/zen/v1"},
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    runner = tmp_path / "runner"
    runner.mkdir()
    genv = tmp_path / "github_env"
    gout = tmp_path / "github_output"
    genv.write_text("")
    gout.write_text("")
    env = {
        **os.environ,
        "TRUSTED_DOTFILES": str(trusted),
        "RUNNER_TEMP": str(runner),
        "GITHUB_ENV": str(genv),
        "GITHUB_OUTPUT": str(gout),
        "REVIEW_INFERENCE_PROVIDER": "free",
        "REVIEW_ALLOW_NVIDIA": "false",
        "HAS_GROQ_KEY": "false",
        "HAS_MISTRAL_KEY": "false",
        "HAS_CLOUDFLARE_KEY": "false",
        "HAS_NVIDIA_NIM_KEY": "false",
        "HAS_OPENCODE_KEY": "false",
        "CLOUDFLARE_ACCOUNT_ID": "",
    }
    env.update(overrides)
    result = subprocess.run(
        ["bash", "-c", step], env=env, text=True, capture_output=True, check=False
    )
    config_path = runner / "opencode-review-config.json"
    config = json.loads(config_path.read_text()) if config_path.exists() else None
    return result, config, gout.read_text()


def test_opencode_direct_provider_selection_is_deterministic_and_fails_closed(tmp_path):
    failed, config, _ = _run_opencode_config_step(
        tmp_path / "explicit-groq",
        {
            "REVIEW_INFERENCE_PROVIDER": "groq",
            "HAS_GROQ_KEY": "false",
            "HAS_OPENCODE_KEY": "true",
        },
    )
    assert failed.returncode != 0
    assert "groq provider credential unavailable" in failed.stderr
    assert config is None

    ok, config, output = _run_opencode_config_step(
        tmp_path / "free-opencode",
        {
            "REVIEW_INFERENCE_PROVIDER": "free",
            "HAS_OPENCODE_KEY": "true",
            "HAS_MISTRAL_KEY": "true",
            "HAS_CLOUDFLARE_KEY": "true",
            "CLOUDFLARE_ACCOUNT_ID": "invalid",
        },
    )
    assert ok.returncode == 0, ok.stderr
    assert config["model"] == "opencode/big-pickle"
    assert "selected_provider=opencode" in output

    bad_cf, config, _ = _run_opencode_config_step(
        tmp_path / "free-cloudflare-invalid",
        {
            "REVIEW_INFERENCE_PROVIDER": "free",
            "HAS_CLOUDFLARE_KEY": "true",
            "CLOUDFLARE_ACCOUNT_ID": "invalid",
        },
    )
    assert bad_cf.returncode != 0
    assert "Invalid Cloudflare account ID" in bad_cf.stderr
    assert config is None

    missing_cf, _, _ = _run_opencode_config_step(
        tmp_path / "explicit-cloudflare-missing",
        {"REVIEW_INFERENCE_PROVIDER": "cloudflare"},
    )
    assert missing_cf.returncode != 0
    assert "Cloudflare provider credential unavailable" in missing_cf.stderr

    no_nvidia, _, _ = _run_opencode_config_step(
        tmp_path / "nvidia-no-approval",
        {
            "REVIEW_INFERENCE_PROVIDER": "nvidia-nim",
            "HAS_NVIDIA_NIM_KEY": "true",
            "REVIEW_ALLOW_NVIDIA": "false",
        },
    )
    assert no_nvidia.returncode != 0
    assert "explicit development-use approval" in no_nvidia.stderr

    no_free, _, _ = _run_opencode_config_step(tmp_path / "no-free", {})
    assert no_free.returncode != 0
    assert "No free review provider credential available" in no_free.stderr


def test_junie_formal_ref_fetch_step_verifies_exact_pr_head(tmp_path):
    workflow = yaml.safe_load(read(".github/workflows/agentic-review.yml"))
    step = next(
        step["run"]
        for step in workflow["jobs"]["junie"]["steps"]
        if step.get("name") == "Fetch PR head ref for Junie working branch"
    )
    bindir = tmp_path / "bin"
    bindir.mkdir()
    gh = bindir / "gh"
    gh.write_text("#!/bin/sh\nprintf 'feature/test\n'\n", encoding="utf-8")
    gh.chmod(0o755)
    git = bindir / "git"
    git.write_text(
        '#!/bin/sh\nprintf "%s\n" "$*" >> "$GIT_LOG"\n'
        'if [ "$1" = "rev-parse" ]; then printf "%s\n" "$MOCK_HEAD_SHA"; fi\n',
        encoding="utf-8",
    )
    git.chmod(0o755)
    gout = tmp_path / "out"
    gout.write_text("")
    log = tmp_path / "git.log"
    env = {
        **os.environ,
        "PATH": str(bindir) + os.pathsep + os.environ.get("PATH", ""),
        "GH_TOKEN": "token",
        "GITHUB_REPOSITORY": "randytarampi/dotfiles",
        "PR_NUMBER": "520",
        "HEAD_SHA": "a" * 40,
        "MOCK_HEAD_SHA": "a" * 40,
        "GIT_LOG": str(log),
        "GITHUB_OUTPUT": str(gout),
    }
    result = subprocess.run(
        ["bash", "-c", step], env=env, text=True, capture_output=True, check=False
    )
    assert result.returncode == 0, result.stderr
    calls = log.read_text()
    assert (
        "fetch --depth=1 origin refs/pull/520/head:refs/remotes/origin/feature/test"
        in calls
    )
    assert "head_ref=feature/test" in gout.read_text()
