# Agentic Review on GitHub

Agentic PR review for this repo and downstream repos (`me`, `pwa`, `pseudoimage`, `pseudolocalize`, `lwip`, `slamscan`), built on a pinned OpenCode v2 CLI, official Junie and Gemini GitHub Actions, and GitHub Copilot's native reviewer. All reviewer triggers are opt-in (labels or mentions) — nothing runs on every push.

The shared review prompt lives in `configs/review/code-review-prompt.md` and is used by the GitHub Actions and local review lanes; [Review method and asset provenance](#review-method-and-asset-provenance) records the current pins and deferred method-separation work.

## Review authority and current status

- **Reviewer versus signer.** An agent reviewer (OpenCode, Junie, Gemini or Copilot) supplies analysis; the publishing GitHub App is the signing identity. The review body states the self-reported reviewer name/model, while the workflow separately records the authenticated dispatcher and run. An App `APPROVE` on the ordinary owner-dispatch route is an owner-authority automation record, **not independent analysis or proof of independence**; independent formal lanes use their own dedicated App signatures and require qualification/activation before credit.
- **Owner-only formal review and protected paths.** The owner-dispatched `.github/workflows/app-review.yml` route keeps protected-path refusals, exact-head/base checks, anchor validation, actor/base/head readback and owner recovery guard wiring (see [Woofbot App review submissions](#woofbot-app-review-submissions)). The separate owner-dispatched `.github/workflows/formal-review-dispatch.yml` path runs typed formal reviews with original/triggering-owner identity gates, immutable `trusted_ref` policy checkout, method/prompt binding, body-only output, same-signer blocker recovery and recovery receipts; registry lanes remain `off`/unqualified until Push B activation. A 2026-12-28 readback recorded `vars.WOOFBOT_REVIEW_ENABLED=true` and production `main` governed by layered active rulesets: `main-technical-integrity` (`30713641`: deletion/non-fast-forward, PR requirement, `ci/required` + `security/required` from integration `15368`, no bypass actors) and `main-review-governance` (`30713643`: one approval, stale dismissal, explicit owner User `592216` pull-request-only bypass). Re-verify live settings rather than treating this snapshot as permanent. Protected control-plane changes require human review; owner bypass is manual recovery with documented independent assessment, not App approval.
- **Exact-head and check evidence.** `app-review.yml` admits an open PR whose base ref is the repository default branch at the exact requested head, refuses duplicate keys and active same-signer blockers unless complete owner recovery inputs are supplied, and post-verifies App actor login/id, state, `commit_id`, current head and base SHA. It does **not** query required check statuses or verify effective rulesets; read those from GitHub at decision time. A push dismisses an earlier approval; re-review and re-dispatch on the new head. `formal-review-dispatch.yml` is analyze-only; `formal-review-publish.yml` publishes the same immutable artifact from an owner dispatch after verifying producer run/attempt/artifact origin, repo/owner/numeric identity, exact PR/diff/inventory, method/prompt/policy metadata, effective branch-rule readback and review-specific owner attestation; pre-POST state, rules and complete history must match.
- **Qualification status.** The owner-ratified [qualification runbook](agentic-review-qualification.md) and evidence retained in #267 cover ruleset layering, OpenCode/Gemini clean approvals and blocker vetoes, ordinary Woofbot regression and same-signer activation, Junie checkout fix, and recovery guard refusal/authorized formal recovery code. Junie formal typed output is UNSUPPORTED with the current upstream action; Junie remains off. OpenCode, Gemini and Woofdy are registered with independent Apps and qualified canonical/native methods; their formal registry rows are enabled only for individually proven lanes, with owner-authorized analyze/publish attestation, effective-rule readback and verified-recovery replay wired. Real low-risk canary acceptance and any downstream rollout remain separate owner checkpoints; #267 stays open until owner acceptance.
- **Merged source and remaining proposals.** #488/#491/#490/#515/#516/#517/#518/#519/#522/#525/#526/#527/#528/#529/#530 are merged source and wiring: neutral/canonical method separation, pure envelope/guard, signer registry, connected formal publisher, direct provider runtime, prompt comments[], Junie checkout, formal owner recovery, ordinary Woofbot guard/recovery, original+triggering owner gates, and standalone receipt-origin adapter. #489 is closed superseded at `94fdda62` (never merge). Woofdy is registered as an independent canonical-method lane with its own App; its clean approval and blocker veto qualified on disposable fixtures and its registry row is enabled with the proven lanes. Canary and downstream rollout remain pending. See [review-publication.md](review-publication.md) and [woofbot-review-guard.md](woofbot-review-guard.md).

## Reviewer lineup

| Reviewer | Action | Trigger | Secret | Job |
|---|---|---|---|---|
| GitHub Copilot | native reviewer | add as reviewer, or `review-copilot` label | none | broad correctness; reads `AGENTS.md` and repo MCP/skills |
| OpenCode | pinned `@opencode/cli@2.6.7` + dedicated OpenCode App publisher | authorised `review-opencode` label or `/oc <prompt>` / `/opencode <prompt>` PR conversation comment | qualified model credentials and repository-scope OpenCode App key | v2 standalone review, strict read-only tools, exact PR-head binding and idempotent App publication |
| Junie | `JetBrains/junie-github-action@v1` | `@junie-agent <prompt>` mention, or `review-junie` label | `JUNIE_API_KEY` | shared review method (custom-prompt mode with GitHub context attached) |
| Gemini | `google-github-actions/run-gemini-cli@v0` | `@gemini-cli /review` mention, or `review-gemini` label | `GEMINI_API_KEY` | behavior regressions, missing tests, operational risk |
| Copilot auto-request | REST job in the reusable workflow | `review-copilot` label | none | requests `copilot-pull-request-reviewer[bot]` |

`review-all` requests Junie and Copilot on a label event. The standalone Gemini reviewer is explicitly opt-in via `review-gemini` or an authorised Gemini command because its model's free-tier quota can be exhausted independently. A specifically requested Gemini review still fails visibly on HTTP 429/503. GitHub requires triage or higher access to apply labels. The dispatcher handles label events with `pull_request_target: labeled` in trusted base-branch context so fork PRs retain repository secrets. It checks the actual event's actor, action, label and PR against the forwarded event, not the PR author's `author_association`. Fork PR code is never checked out or executed by that privileged dispatcher; the separate reviewer job checks out the head as untrusted review data. Thus a human maintainer can label a bot-authored or external PR; bot-sent or mismatched events remain excluded. For **fork PR labels**, only the isolated OpenCode v2 reviewer and token-free Copilot request are enabled. Junie, Gemini and `review-all` label dispatch are intentionally skipped for forks because their hosted actions are not qualified to process fork-authored code with model secrets in a privileged base-context workflow. Authorised comment triggers retain their existing contract; this is not proof that their separate fork paths are safe. The v2 reviewer supports both authorised `review-opencode` label events and `/opencode` or `/oc` PR conversation comments through the same validated parser; the publisher refuses stale heads. Other reviewers retain their current opt-in label/mention support. See [GitHub's label permissions](https://docs.github.com/en/issues/using-labels-and-milestones-to-track-work/managing-labels#applying-a-label).

## Labels

- `review-opencode` — request a real OpenCode v2 read-only review of the current PR head. The publisher is the dedicated `opencode-randytarampi-ca` GitHub App (installation token, not the retired OpenCode OIDC action). Re-labelling the same head updates the existing App-owned head-specific comment.
- `review-junie` — Junie code review
- `review-gemini` — Gemini review
- `review-copilot` — request Copilot as reviewer
- `review-all` — Junie and Copilot only on authorised label events; does not include OpenCode or quota-limited Gemini

## Mentions

- `/oc <prompt>` or `/opencode <prompt>` — OpenCode treats the text as the primary task, with the shared review prompt as guidance
- `@junie-agent <prompt>` — Junie answers the ad-hoc task with GitHub context
- `@gemini-cli <prompt>` — Gemini treats the text as the primary task, with the shared review prompt as guidance

Mention text (minus the trigger token) is passed as the primary task. Labels select the legacy standard review prompt from `configs/review/code-review-prompt.md` at the workflow's pinned `trusted_ref`. All three agentic lanes (OpenCode, Junie, Gemini) still load that legacy shared method at their current pins — Junie receives it as prompt text since it executes on JetBrains' backend and sees no local files. Repository skill discovery now carries neutral generic guidance in `.github/skills/code-review/SKILL.md` and an explicit canonical method in `.github/skills/randy-review/SKILL.md`; Copilot also reads its own repository instructions, and runtime cutover remains unqualified (see Review method and asset provenance below).

## How it works

- `.github/workflows/agent-review.yml` — stable dispatcher stub for this repo. It declares trigger events and permissions, forwards raw event JSON, and filters bot senders in defence in depth. Trigger parsing is centralized in the reusable workflow, so parser improvements arrive through the dotfiles ref. Because the ref is immutable, downstream callers must be re-onboarded whenever the trusted workflow revision advances; the onboarding script writes the new ref and matching `trusted_ref` and Copilot setup default together.
- `.github/workflows/agentic-review.yml` — reusable `workflow_call` workflow. Its first `parse` job handles dispatcher-mode event JSON and direct passthrough calls. Downstream repos carry only the stable stub installed from `configs/review/dispatcher-stub.yml`:

  ```yaml
  jobs:
    review:
      uses: randytarampi/dotfiles/.github/workflows/agentic-review.yml@<immutable-40-hex-sha>
      with:
        agents: "opencode,junie,gemini,copilot"
        trusted_ref: <same-immutable-40-hex-sha>
      secrets: inherit
  ```

  To adopt elsewhere, run `scripts/onboard-agentic-review.py --repo <path> --ref <40-hex-sha>`. It installs the stable stub and writes the same immutable SHA into the reusable workflow `uses:` pin, `trusted_ref`, and Copilot setup default; mutable refs such as `@main` are not accepted. Re-onboarding is required whenever the trusted workflow revision advances, as well as when trigger events or permissions change. The CI OpenCode lane runs the explicitly selected model with all three provider keys available. The repo's local fallback policy is a runtime plugin concern and is not part of the CI config. OpenCode, Junie, and Gemini stage the trusted dotfiles commit identified by the caller-provided immutable `trusted_ref` and verify its asset manifest before using prompts, configuration, skills, or `ci-codegraph.sh`. Copilot setup uses a baked-in immutable 40-character dotfiles SHA for automatic runs and accepts an optional manual-dispatch override; PR content never participates in prompt-file loading.
- Security posture: minimal per-job permissions, bot-sender filtering, and trusted review assets from an immutable SHA. OpenCode v2 runs with `contents: read` and without `id-token: write`, repository write permissions, a publisher App private key or an App token. Its v2-native `permissions` deny all tools except file discovery, and its runtime uses a trusted configuration outside the nested untrusted PR checkout. A separate publication job obtains a short-lived OpenCode App token and can only comment on PRs. No untrusted PR checkout or inference-provider credentials are present in that publisher job. Only authenticated human labelers and explicitly authorised PR commenters may request it. Junie and Gemini use read-only `github.token` and pass their results to the separate `notify` publisher. The manual fix lane remains separate, explicitly gated and owner-authenticated, generation-read-only, bound to the `agentic-review-fix` environment (requiring approval only when environment protection rules are configured), validates paths and gitlinks, then publishes only the exact-path allowlist on a unique `agentic-review-bot/<run-id>` branch and opens or updates an idempotent draft PR. It is dotfiles-only and is not installed by the onboarding script. The Copilot lane stays orchestration-only — Junie may commit and push only through the separate, owner-dispatched fix lane; the normal Junie review lane is read-only. Copilot's own write-back is governed by repo Settings → Copilot → Agent permissions, not by this workflow.

### Action version policy

External actions, including third-party actions, use verified floating major tags (`@vN`). Major tags can move; this intentionally accepts compatible upstream changes in exchange for updates without manual SHA churn. The repository-scoped `zizmor.yml` ref-pin policies and offline action-ref tests enforce this choice, and weekly Dependabot updates remain enabled.

The owned dispatcher is the sole exception: it invokes this repository's reusable review workflow at `@main`. Its `trusted_ref` remains a 40-character immutable commit verified against the review-asset manifest. The scoped Zizmor exception is guarded by the test that restricts that `@main` use to the dispatcher only.

## Manual fix lane

`agentic-review-fix.yml` is deliberately not distributed by `scripts/onboard-agentic-review.py`; it is a dotfiles-only, `workflow_dispatch` lane. The owner must provide:

- `base_sha`: an existing 40-hex repository commit. Both jobs check out and verify this exact commit.
- `allowed_paths`: a newline-separated list of exact repository-relative paths. The generator inventories tracked changes, deletions, and untracked files, rejects anything outside this set, and includes approved untracked files in the uploaded patch. The publisher repeats the exact-path and mode `160000` checks before applying and staging it.
- `trusted_ref`: an immutable 40-hex dotfiles commit containing the verifier.

The generator runs `opencode run` directly with a read-only token and only edits its workspace. It installs OpenCode 2.2.5 through the official pinned install script (https://opencode.ai/v2/install with `--version`) and verifies both its executable and reported version; it does not commit, push, or create a PR. After any configured `agentic-review-fix` environment approval, the publisher creates the unique `agentic-review-bot/<run-id>` branch. On reruns it records the current remote tip and uses an exact-ref `--force-with-lease` update; a changed tip fails closed. It updates an existing open draft PR for that head or creates one when absent.

The manual fix publisher uses the dedicated [OpenCode GitHub App](https://github.com/apps/opencode-randytarampi-ca), with Actions variable `OPENCODE_GITHUB_CLIENT_ID` and secret `OPENCODE_GITHUB_APP_PRIVATE_KEY` (the separately provisioned numeric `OPENCODE_GITHUB_APP_ID` variable is not read by these workflows). It requires **Contents: write** and **Pull requests: write**. The separate model-catalogue publisher **continues using Woofbot** with its own `WOOFBOT_*` credentials; do not change the catalogue identity or share its key with OpenCode. No environment-secret duplicates are needed for the OpenCode publisher. See [catalogue publishing credentials](model-updates.md#publishing-credentials-and-recovery) for the separate Woofbot setup. The private key is not passed into the read-only generator job, but repository-scoped secrets can be referenced by other repository workflows; an environment's approval rules (when configured) gate publisher admission, not access to this secret elsewhere.

## Secrets

Set per repo (Settings → Secrets and variables → Actions):

- `OPENCODE_API_KEY` — OpenCode Zen (used by the OpenCode job and its cross-provider fallbacks)
- `JUNIE_API_KEY` — Junie backend token (from junie.jetbrains.com/cli)
- `GEMINI_API_KEY` — Google AI Studio.
- Optional Actions **variable** `GEMINI_REVIEW_MODEL` sets the standalone Gemini review model. The default is `gemini-3.5-flash-lite`, with Gemini CLI pinned to `0.66.0` in the reusable workflow. These are testable defaults, **not** a free-tier guarantee. A project-specific 429 or 503 still fails the explicitly requested Gemini job and its notifier; see issue #106. The workflow supplies a read-only Gemini tool configuration because the upstream action invokes `--yolo` on PR data: only `ReadFileTool` and `GlobTool` are enabled, while shell execution, edits, and web fetch are explicitly excluded. Workspace hooks are disabled and Git-sourced extensions blocked using settings supported by the pinned Gemini CLI. Validate this behaviour with the pinned CLI in an actual untrusted-PR smoke test; this does not establish immunity to malicious project-level Gemini policies or other injection surfaces.
- `OPENROUTER_API_KEY` — OpenRouter (consumed by OpenCode's `free` fallback chains in CI; also usable by Junie BYOK if preferred)

- **OpenCode publisher setup (required separately in dotfiles and every downstream calling repository):** Install the [dedicated GitHub App](https://github.com/apps/opencode-randytarampi-ca) on that repository, with **Pull requests: write** permission. The workflows consume Actions variable `OPENCODE_GITHUB_CLIENT_ID` and the complete private-key PEM in Actions secret `OPENCODE_GITHUB_APP_PRIVATE_KEY`. You may keep the numeric `OPENCODE_GITHUB_APP_ID` variable provisioned, but it is not read or compared against `EXPECTED_APP_ID`. The v3 token action uses `client-id` and the returned App slug is checked against `opencode-randytarampi-ca`; no separate credential-existence preflight or GitHub App metadata ID comparison runs. Incorrect or missing credentials will cause token creation to fail. Do not expose the private key to read-only inference or reuse the retired composite-action/OIDC flow. `secrets: inherit` forwards only credentials configured at the **calling** repository, not credentials from dotfiles. Missing credentials fail closed.
- Junie and Gemini publication uses **separate installed GitHub Apps**. On a successful requested reviewer job, `notify` first obtains a short-lived installation token through `actions/create-github-app-token@v3`, using `vars.JUNIE_GITHUB_APP_ID` / `secrets.JUNIE_GITHUB_APP_PRIVATE_KEY` or the matching `GEMINI_*` credentials. **The nonempty review-body check occurs later in the publication step**, so an empty successful artifact may still mint an App token but cannot publish a comment. The notifier requires a nonempty action-returned `app-slug` and uses the derived `<slug>[bot]` identity to match existing comments; it does **not** independently verify that slug against an expected App identity. Review generation jobs retain `contents: read` only. Missing App configuration, foreign marker ownership, GitHub API failures and empty model output fail visibly; unrequested events do not start publication.
- OpenCode uses pinned **`@opencode/cli@2.6.7`**, `opencode run --standalone --archived --format json --agent review`, with an immutable trusted asset checkout. GitHub Actions runners connect directly to each configured provider; no local LiteLLM proxy/router is installed. For `inference_provider=free`, the workflow selects one direct provider deterministically (OpenCode Big Pickle when the Zen key is present, otherwise Mistral, Cloudflare or Groq) and an explicit provider input bypasses that selection. The model job checks out the exact PR **head** under `review-source/` while launching OpenCode from the parent directory, so untrusted project `.opencode` plugins and runtime configurations are not loaded. The default-deny v2 `permissions` permit only `read`, `glob`, and `grep`; MCP, external directory access, tool execution, editing and delegation remain denied. The action records a textual review and the checked SHA in an artifact. The separate publisher validates the SHA twice, authenticates as OpenCode through `actions/create-github-app-token@v3`, verifies its returned App slug, refuses foreign markers, and creates or updates only an App-owned `<!-- agent-review:opencode:v2 publisher=opencode-randytarampi-ca head=... -->` PR comment. Failed inference, missing output or stale PR head fails visibly, never producing a success-shaped fake review. This replaces the upstream **retired** OpenCode GitHub composite action; no issue-comment spoofing or label-to-comment bridge is used. The model job is not independently proven live until a controlled labelled and comment-triggered run publishes a non-empty, head-specific review with observable enforcement of forbidden tools.

- Junie formal `workflow_dispatch` runs fetch the PR head branch into `origin/<head_ref>` and pass it as `base_branch`, because the action treats a plain `workflow_dispatch` as non-PR and its silent mode checks out `origin/<base_branch>`; this avoids the missing-`origin/main` prepare failure while reviewing the exact PR head.
- Junie's `silent_mode: "true"` exposes its `junie_summary` for the separate `notify` job. The notifier uses each reviewer App's token and immutable marker ownership to update its own existing comment, or create one if no conflicting marker exists. Copilot uses its native reviewer. The earlier `github-actions[bot]` smoke receipts are historical, not the current Junie/Gemini publication implementation. Avoid PAT-backed user publishing and duplicate marker ownership.


**Identity cutover:** New reviews use `<!-- agent-review:opencode:v2 publisher=opencode-randytarampi-ca head=<SHA> -->`, separate from historical Woofbot-authored `<!-- agent-review:opencode:v2 head=<SHA> -->` comments. Existing Woofbot comments retain their author and remain unchanged; a first dedicated-App review for an already-reviewed head creates one new comment, while subsequent same-head OpenCode requests update that new comment. The manual fix workflow is dotfiles-only and additionally requires Contents write. Configure the App in each downstream repository before promoting its dispatcher change.

## Woofbot App review submissions

`.github/workflows/app-review.yml` is a **dispatch-only** workflow that submits one GitHub pull-request review as the Woofbot App. The App is the signing identity; the reviewer name and model are self-reported, and the authenticated dispatcher and run link are recorded separately. An App `APPROVE` is an owner-authority automation record, **not independent analysis**; use a separate human reviewer where independence is required.

`can_approve_pull_request_reviews` is disabled so the default `GITHUB_TOKEN` cannot approve. Other PR-write users or apps can still satisfy the generic approval rule; the App is the normal automated approver, not a Woofbot-specific gate. Current live enablement and ruleset readback are recorded under [Review authority and current status](#review-authority-and-current-status).

Controls:

- The workflow requires `github.ref == refs/heads/main`, the original actor and rerun initiator to be `github.repository_owner`, an exact PR head, an open PR based on `main`, and `vars.WOOFBOT_REVIEW_ENABLED == 'true'`.
- The App key remains a repository-level secret by owner decision. The `woofbot` and `model-catalogue-publish` environments are restricted to the `main` deployment branch, but a repository secret is readable by any workflow in the repo; the `main`/owner guards are code-level, not a key boundary. Environment-secret migration is deferred hardening.
- Key-bearing actions are SHA-pinned; the default `GITHUB_TOKEN` is read-only; the workflow never checks out or executes PR code.
- After minting the App token, the workflow verifies the returned App slug is exactly `woofbot-randytarampi-ca` and its bot user ID is `353209076`; another installed App fails closed before any review write.
- The workflow fetches the PR diff and validates every changed-line comment's path, side, line and same-hunk range before posting. A comment on an unchanged file, noncanonical path or line outside the hunk is rejected; put that observation in the body instead.
- `APPROVE` is refused when the PR changes the protected control plane: `.github/workflows/`, `.github/actions/`, `scripts/app-review-payload.py`, `scripts/submit-app-review.sh`, `scripts/generate-review-bundles.py`, `configs/review/`, `configs/skills/woofbot-review/`, `configs/skills/randy-review/`, the generated `.github/skills/` and `.opencode/skills/` review projections, or the review policy modules/tests under `scripts/lib/`. `COMMENT` and `REQUEST_CHANGES` remain allowed; a human must review control-plane changes.
- Admission and readback: the workflow requires an open PR on the repository default branch at the exact requested head, rechecks the current head while reading files/diff, passes an explicit `commit_id`, and verifies the submitted review state, `commit_id` and current head. It does not query required checks or read back the review actor/base SHA; record those from GitHub separately. A push invalidates an earlier approval; re-review and re-dispatch on the new head.
- Idempotency: the review body carries a marker keyed by PR, head, reviewer and event; a duplicate key is refused. After a lost response, inspect and reconcile the existing review and current head before retrying; do not mint a new key blindly.

Inputs: `pr_number`, `event`, `reviewer_name`, `reviewer_model`, `reviewer_model_source`, `head_sha`, `body`, `comments_json`, and optional `idempotency_key`. The body uses `configs/review/app-review-template.md` and must include `## Scope and head`, `## Verified` and `## Limits`; changed-line comments are a JSON array in `comments_json`. File-level observations go in the body. File-level comments and thread replies are deferred until the GitHub API path is verified in a sandbox.

The workflow submits one REST review and reads it back to verify state, `commit_id` and current head. Owner-dispatched review history is recorded in GitHub review history; inspect it for current usage rather than relying on a copied count. Copilot, Greptile and Qlty comment or run checks; CodeRabbit can request changes. Use GitHub's effective merge decision; the App never dismisses or resolves another reviewer's review or thread.

## MCP servers in CI

The OpenCode CI config `configs/opencode/ci/opencode.json` mirrors the local default MCP set, minus local-only servers:

| Server | Type | Notes |
|---|---|---|
| `context7` | remote | anonymous; no secret |
| `github` | remote | `Authorization: Bearer {env:GITHUB_TOKEN}` |
| `grep` | remote (`https://mcp.grep.app`) | the `gh_grep` MCP; anonymous |
| `codegraph` | local (`codegraph serve --mcp`) | binary installed by `scripts/ci-codegraph.sh` |
| `sentry` | excluded | no secret in CI scope |

For the repo **Settings → Copilot → MCP servers** UI (no API for this — manual, per repo), the config blocks need explicit `type` fields; Copilot's schema accepts `local`/`stdio`/`http`/`sse` and rejects typos like `sdio` (verified live 2026-09-05):

```json
{
  "codegraph": { "type": "stdio", "command": "codegraph serve --mcp", "tools": ["*"] },
  "context7": { "type": "http", "url": "https://mcp.context7.com/mcp", "tools": ["resolve-library-id", "get-library-docs"] },
  "grep": { "type": "http", "url": "https://mcp.grep.app", "tools": ["*"] },
  "github": { "type": "http", "url": "https://api.githubcopilot.com/mcp", "tools": ["*"] }
}
```

`scripts/ci-codegraph.sh` installs `@colbymchenry/codegraph` (npm), skips if `codegraph` is already on `PATH`, then runs `codegraph sync` (falling back to `codegraph index`). The `.codegraph/` index is cached with `actions/cache`, keyed per-repo by source revision.

## Codegraph for GitHub Copilot

Copilot code review runs in an ephemeral GitHub Actions environment, so the same local-command MCP pattern works there:

1. `.github/workflows/copilot-setup-steps.yml` (workflow_dispatch) installs codegraph and warms the shared `.codegraph/` cache. Copilot uses this to customize its review/agent environment.
2. MCP servers are configured in **repo Settings → Copilot → MCP servers** (GitHub-managed; not a committed file). Add `codegraph` as a `local` server with command `codegraph serve --mcp` and explicitly allowlisted read-only tools. Remote servers (context7, grep) need no install.
3. Any MCP secrets must use the `COPILOT_MCP_*` prefix (Agents secrets).

Copilot code review also reads repo instructions (`AGENTS.md`, `REVIEW.md`) natively; keep review posture guidance there for the Copilot lane.

## Review method and asset provenance

The canonical review method lives in `configs/skills/randy-review/`; `configs/review/code-review-prompt.md` is its portable full prompt, and `.github/skills/randy-review/SKILL.md` and `.opencode/skills/randy-review/SKILL.md` are its explicitly named generated projections for repository skill discovery. Generic `.github/skills/code-review/SKILL.md` and `.opencode/skills/code-review/SKILL.md` and `configs/review/native-code-review-prompt.md` carry only the neutral safety and evidence contract; they do not prescribe Randy's method. The local runner still reads `configs/review/code-review-prompt.md` until the separate cutover, and pinned reusable workflows still load that legacy prompt from their immutable `trusted_ref` checkout. CI jobs stage the prompt and assets from the immutable `trusted_ref` checkout and verify `configs/review/assets-manifest.json` before use; generated copies must be regenerated from the canonical source rather than hand-edited: the repository keeps the explicitly named `randy-review` projections alongside the neutral generic skills, so there is no longer one generic rubric for every client.

The self-dispatcher `.github/workflows/agent-review.yml` is the intended exception to immutable action pins: it calls the reusable workflow at `@main` while pinning review assets with `trusted_ref` (currently `13f8f7a7dd6ca84e8218dc486add731f8785c9ac`, the same default/fallback in `.github/workflows/copilot-setup-steps.yml`; verify the workflow files for the live value). That pin is an immutable earlier commit and does not track `main`; it predates newer main-only documentation such as the Phase A qualification runbook until anchored, and a green local test or newer main commit does not change what pinned workflows load. `make anchor-review-ref` advances the dispatcher `trusted_ref` and Copilot setup default/automatic-run fallback together. Downstream repositories receive matching immutable `uses:` and `trusted_ref` pins from `scripts/onboard-agentic-review.py --ref <40-hex-sha>`; never run the onboarding generator against this repository's `@main` self-dispatcher. Re-onboard downstream consumers after advancing the shared revision.

Submission mechanics are separate from the review method: `configs/skills/woofbot-review/SKILL.md` documents the Woofbot review contract, identity, template and dispatch inputs without changing this rubric. Rollback: restore the previous reviewed `trusted_ref`/onboarding pins or revert the source change under owner authority, preserving prior heads and avoiding force-rewrites of shared refs.

**Method and publication provenance.** The canonical method lives in `configs/skills/randy-review/`; generic projections carry only the neutral contract. Pinned reusable workflows still load their legacy prompt from the immutable `trusted_ref` checkout and the local runner still reads `configs/review/code-review-prompt.md` until separately migrated; installed-client discovery is not qualified for a full switch. The formal typed path now binds artifact metadata to exact head/base/diff, policy SHA, producer lane, registry method ID/revision and trusted prompt digest; OpenCode/Gemini use neutral native guidance plus the typed output constraint; Woofdy uses the assembled canonical method with the trusted formal override and its independent App. Production formal activation and canary remain pending; production layered rulesets and 29-30 December evidence are recorded in [agentic-review-qualification.md](agentic-review-qualification.md).


## The `free` preset

`configs/opencode/oh-my-opencode-slim.json` gained a cross-provider free tier:

- orchestrator `opencode/big-pickle`
- oracle `opencode/big-pickle`
- librarian `google/gemini-3.5-flash-lite`
- explorer `openrouter/nvidia/nemotron-3.5-lightning:free`
- designer `google/gemini-3.8-flash`
- fixer `opencode/nemotron-3.5-lightning-free`

Fallback chains cross providers (zen → google → openrouter), so a rate-limited free tier falls through to the next provider. Each provider consumes its own key, which is why all three keys are set in CI secrets. Rate-limit realities: OpenRouter caps `:free` models at 50 requests/day under $10 credits (1000/day at or above, 20 RPM); Gemini limits are per-project (see AI Studio); Zen free models have no published fixed limits (and contributor models carry privacy caveats). Refresh procedure: [`configs/skills/free-preset/SKILL.md`](../configs/skills/free-preset/SKILL.md) and [docs/model-updates.md](model-updates.md).

## Cron extension pattern

The reusable workflow accepts an `agents` and `prompt` input, so scheduled jobs can call it with arbitrary prompts. Scheduled workflows run with the reusable workflow's declared permissions (`contents: read`); push-capable cron runs would require permission changes and are a future extension, not a current capability. A scheduled caller is a thin workflow:

```yaml
on:
  schedule:
    - cron: "0 12 * * 1"
jobs:
  weekly:
    uses: randytarampi/dotfiles/.github/workflows/agentic-review.yml@<immutable-40-hex-sha>
    with:
      agents: "opencode"
      trusted_ref: <same-immutable-40-hex-sha>
      prompt: "Weekly repository hygiene pass: stale branches, failing CI, dependency drift."
    secrets: inherit
```

## Known limitations

The native OpenCode action, Junie and Gemini use different execution and publication paths. Trust, tool and shell restrictions are scoped by the checked-in workflow and the exact installed CLI/action versions; a documented restriction is not evidence that a live agent refused a forbidden operation. Verify actual permissions and publication separately when changing a reviewer.

## Publication acceptance and known limitations

OpenCode v2 publishes **only** through the separate OpenCode App installation-token job. Its stable marker includes the reviewed head SHA; repeat requests for the same head update the existing comment, while a changed head generates a separate review. Validate publisher provenance and current-head equality rather than treating a passing parser or a green inference job as acceptance. The reviewer cannot push from its read-only GitHub token and has v2 permission rules denying shell/edit/execute/subagent tools, but real tool-denial and no-push receipts remain required.

Junie and Gemini require successful model execution, nonempty review artifacts and the correct reviewer App installation token in `notify`. Failed models, missing App installation and foreign marker ownership must not produce misleading success or duplicate comments. Copilot requests a native review and gets no redundant status comment. Unrequested events do not publish. Gemini's App-authored review and repeat-update acceptance remain **NOT VERIFIED** under [issue #106](https://github.com/randytarampi/dotfiles/issues/106); OpenCode's unrelated OIDC publication proof does not close that issue.

Before promotion, test a controlled PR with both owner-applied `review-opencode` and an authorised `/opencode` comment: exact-head model inference, valid OpenCode App installation, non-empty comment, repeat-request update-in-place, stale-head refusal and forbidden tool denials. Separately exercise missing credentials, rate limits and unauthorised label/comment events. The source-level tests alone cannot prove those operational paths.

OpenCode, Junie and Gemini check out the PR head ref and compare the checked-out SHA with the live PR head before model execution. This guards against an incorrect starting snapshot; verify the head has not changed before accepting the published review. Advancing the immutable `trusted_ref` in dispatchers and re-onboarding downstream consumers is a separate rollout step after merge and runtime validation.

## Predictability

Junie and Gemini normal review lanes are read-only: they do not commit, push, or alter the checkout. Any write-capable automation uses an explicit owner-gated workflow, a named environment (whose approval restrictions must be separately configured), exact path checks, and a GitHub App installation token. A repository-scoped secret is not restricted to that environment.

## Copilot lane prerequisites

The Copilot lane only requests `copilot-pull-request-reviewer[bot]` via the REST API — it does not (and cannot) enable Copilot review for a repo. The mechanism is officially documented and works in eligible repositories (GitHub's own `awesome-copilot` uses it), but it can return 200 while silently leaving `requested_reviewers` empty. Verified causes, in order of likelihood:

1. **Plan gate** — Copilot Code review requires Copilot Pro, Pro+, or Max. **Copilot Free does not include code review** for personal repositories ("Copilot is enabled" is a different control from having code review).
2. Reviewer spelling — the raw REST field needs exactly `copilot-pull-request-reviewer[bot]` (not `@copilot`, `Copilot`, or the un-suffixed form, which succeed while dropping the reviewer).
3. Org policy/plan gates for organisation repositories; native triggers are reviewer assignment, PR labels, and in-PR comments — a plain `@copilot` issue comment is not a documented trigger.

Diagnostic: run the request with an eligible personal token (`gh pr edit <pr> --add-reviewer @copilot`), then poll `requested_reviewers` — a 200 with an empty result means eligibility, not the workflow.

## Local pre-push review

Run the same trusted prompt locally before pushing:

```sh
scripts/run-local-review.sh [--staged|--base <ref>] [--model <id>]
```

The default model is read from the `free` preset at runtime. The runner reviews the working-tree diff against `HEAD` by default, supports staged or base-ref diffs, and works with local Ollama through configured tier fallbacks. It never pushes or mutates repository files.

The default model requires usable OpenCode authentication and configuration. For an explicitly local review, use for example: `scripts/run-local-review.sh --model ollama/qwen3.8:27b-mlx`.

## Onboard another repo

Run `scripts/onboard-agentic-review.py --repo <path> --ref <ref>` to install the stable dispatcher stub and Copilot setup workflow. The helper is idempotent, creates backups when replacing existing workflows (disable with `--no-backup`), and supports `--dry-run` and `--workflows-only`. The shared prompt and skills are checked out automatically from `randytarampi/dotfiles`; manually create secrets and labels, then configure Copilot Settings → MCP servers as described above.

The supplied immutable SHA seeds the Copilot workflow's automatic default; manual dispatch accepts an optional override.

> **Dispatcher pinning:** The self-dispatcher intentionally calls the reusable workflow at `@main` (a test-guarded exception) while `trusted_ref` pins review assets to an immutable commit; `.github/workflows/copilot-setup-steps.yml` carries the matching default and automatic-run fallback. Check both workflow files for current values. Run `make anchor-review-ref` to fetch `origin/main` and advance `trusted_ref` and the Copilot default/fallback together; the fetched commit must be reachable from local `main`, and fetch/ancestry failure stops without writing. Use `make anchor-review-ref DRY_RUN=1` to preview; dry-run does not fetch or modify refs and fails with guidance when the remote commit is not already available. Never use the onboarding generator to update this repository's dispatcher.

### Downstream recovery and acceptance

For `me`, `pwa`, `pseudoimage`, `pseudolocalize`, `lwip` and `slamscan`, use `scripts/onboard-agentic-review.py --repo <path> --ref <verified-40-hex-main-sha> --dry-run` before applying any file writes. Re-check the target repo's current workflow and worktree; never manually duplicate a stale dispatcher. The caller must pin a matching immutable `uses` reference and `trusted_ref`, pass `event_json` and `secrets: inherit`, and grant only `contents: read` and `pull-requests: write` in the caller, with narrower permissions inside the reviewer and publisher jobs. The self-dispatcher in dotfiles deliberately follows `@main` while pinning trusted assets separately; do not use the downstream generator against this repository.

GitHub Actions **variables** (such as reviewer model or App IDs) and **secrets** (provider keys or App private keys) must be inventoried and provisioned independently for each repository. `secrets: inherit` within a reusable workflow does not transfer credentials between independent repositories. Do not copy variables indiscriminately or publish secret values. Verify the reviewer App is actually installed with the required permissions.

An owner-controlled disposable PR should exercise a real authorised review through parser, model execution, separate App publication and a correct PR-head reference. Also prove unauthorised and bot-sent events skip, while human-authorised labels on bot-authored PRs run; a label-only `review-opencode` event starts the v2 reviewer and publishes a head-specific OpenCode App comment, while authorised `review-junie`, `review-gemini`, `review-copilot` and `review-all` labels dispatch their selected reviewers. Verify missing/ineligible Apps, failure on 429/503 and empty model output, no unintended push, and repeat invocation semantics. `startup_failure`, a successful parser with skipped jobs or green CI without a published review is not operational acceptance. For background and attribution, refer to the closed historical PR discussions rather than a dated, potentially stale rollout handoff.

## What this does not cover

- PR-Agent (optional fourth reviewer) — add later as another job on the same labels if wanted.
- Automatic downstream rollout after changing the trusted workflow — each destination still needs an independently reviewed caller PR and owner-supplied credentials.
- The OpenCode v2 reviewer requires the dedicated OpenCode App installed on each calling repository with two Actions ID variables and the private-key secret, plus sufficient PR-comment permission. The publisher (not the reviewer) obtains a short-lived App token. Do not grant the reviewer `id-token: write` or repository write permissions.

### OpenCode v2 input, fork labels and authentication

The active OpenCode job uses the pinned v2 CLI, not the retired `anomalyco/opencode/github` composite action. It stages `review-rubric.md` from the immutable trusted assets and `review-diff.patch` from the requested PR. The model is asked to follow that rubric and inspect the PR head checked out under `review-source/`. A read-only GitHub token, isolated v2 configuration and a deny-by-default tool allowlist protect review generation; actual hosted tool-permission enforcement still requires a live acceptance check.

Owner-applied `review-*` labels trigger the dispatcher through `pull_request_target: labeled` **on the trusted base branch**. This keeps publisher and model secrets available when the PR comes from a fork, while no fork-authored code executes in the privileged dispatcher. The model job treats the fork checkout as untrusted data and starts the CLI from its parent. Re-onboard downstream repositories that still use `pull_request: labeled`: the old caller cannot guarantee secrets for fork PRs, and a source-only test cannot prove the new hosted path.

The separate `opencode_publish` job performs another exact-head check before and after minting a short-lived OpenCode GitHub App installation token. It publishes only its App-owned head-specific PR comment. There is **no** native OpenCode App OIDC exchange and **no** placeholder Git HTTP authentication header in the v2 reviewer. This replaces both retired compatibility techniques rather than carrying them forward.

### Independent reviewer requests and Junie checkout

Separate review-request comments no longer cancel each other merely because both target one PR. Workflow concurrency uses the triggering comment's unique ID (or run identity for non-comment triggers). Junie and Gemini check out and verify the requested PR head, rather than the default branch or PR merge ref. A reviewer run succeeds only with actual output and an authenticated publisher; no-op dispatcher runs are not evidence of review publication.


## Publication history and evidence limits

- **Junie and Gemini publication.** Earlier smoke runs ([PR #98](https://github.com/randytarampi/dotfiles/pull/98), [PR #102](https://github.com/randytarampi/dotfiles/pull/102), [PR #105](https://github.com/randytarampi/dotfiles/pull/105)) exercised the retired `github-actions[bot]` publisher and the dedicated Junie App; dedicated Junie publication and same-comment update succeeded on #105 ([run 40123686460](https://github.com/randytarampi/dotfiles/actions/runs/40123686460), [run 40125515479](https://github.com/randytarampi/dotfiles/actions/runs/40125515479)). Gemini model/App comment publication remains **NOT VERIFIED** due to 503/429 quota failures and is recorded in the closed historical follow-up [issue #106](https://github.com/randytarampi/dotfiles/issues/106), which is not proof of Gemini publication; earlier `github-actions[bot]` receipts are historical, not the current publisher.
- **OpenCode publisher cutover.** The retired native OIDC/composite flow was replaced by the dedicated OpenCode App publisher and the head-specific marker above. Historical statements that the OpenCode OIDC integration remained in use are superseded; do not reuse OIDC smoke proof as current publication evidence.
- The full October/November diary, including the earlier permission failure and cutover receipts, is preserved in the [immutable 5d1b5e62 snapshot](https://github.com/randytarampi/dotfiles/blob/5d1b5e62278d33762adc7cb9a8dd607a5deab4ab/docs/agentic-review.md), with original attribution and negative cases retained there.
- Current limits remain: model success, a parser pass, a green CI job or a successful token mint is not publication acceptance; verify the published review identity, exact head/base, tool-denial/no-push behaviour and missing-credential/rate-limit negatives separately.

## Release checkpoint receipt

Use this compact receipt for each candidate head. Refresh it when the head or target main changes; an old green result is not evidence for the new tree.

| Field | Required evidence |
|---|---|
| Candidate | PR number and full reviewed HEAD SHA, recorded separately |
| Parent/base | Exact parent and fetched target-main SHAs; intended landing order |
| Residual delta | Changed paths and which concern owns each; distinguish already-landed work |
| Decisive check | Actual user entrypoint, isolated inputs, expected side effects and negative/no-touch case |
| Local verification | Exact command, exit and retained output; normal coverage; PASS/FAIL/BLOCKED/NOT RUN separately |
| Remote verification | Check runs **and** legacy statuses, including Qlty/Coveralls, on that exact SHA |
| Review disposition | Blocking findings fixed with evidence, explicitly amended, or still open; skipped bots are not approvals |
| Host boundary | Authorized host actions, remaining consent gates and CONFIG-ONLY/PROVISIONED/LIVE-VERIFIED status |
| Delivery | Intended remote ref, original/new SHAs, publication permission and actual outcome; human merge authority remains separate |

Run the existing `make worktree-ready` preflight from [orchestration.md](orchestration.md#delegated-worktree-readiness-preflight) rather than inventing another environment bootstrap. After parent PRs land, compare the aggregate against current main and the exact surviving parents. Prefer rebuilding an integration view from those reviewed parents plus its genuine residual delta over repeatedly replaying stale aggregate merge history. Preserve the previous head as a recovery reference; branch/worktree operations still need the existing permissions, and no checked-out user branch may be advanced behind its worktree.

Attribution: ChatGPT, based on the owner-requested reflection of this session's handoff, rebase and verification failures (2026-10-31); complements the earlier Phase II retrospective and preserves its provenance.

## Review-operation lessons

The lessons below complement, rather than override, `AGENTS.md`, the shared agent guidance, and the PR template.

- **Define observable acceptance before coding.** Name the actual client and protocol, expected effective configuration, owner-held state, side effects, negative cases, and evidence needed to call a transport usable. Installing an app, generating a key and running a real inference task are separate milestones.
- **Keep a single integration steward.** Shared client registries, key writers, gate names, environment templates and doctor rules must change as one contract. Rebase each narrow PR after its predecessor lands; test the combined state.
- **Test the user entrypoint.** A successful helper unit test does not prove a `make` target, generated LaunchAgent, GUI environment, or real client reads it. Isolate `HOME` and `PATH`; test malformed input, absent installation, gate-off conditions, symlink/permissions failures, no-touch refusal and idempotence.
- **Make evidence labels explicit.** Record targeted tests, full `make verify`, exact-head required CI, Qlty, owner-reported deployment, and independently observed live gateway requests separately. Do not upgrade UNKNOWN to PASS.
- **Apply a stop budget.** After two failed repair attempts in the same subsystem, inspect logs, reset the test seam or ask for a bounded scope decision rather than stacking speculative commits. Run the project formatter and executable contract before pushing a patch that changes a public script.
- **Preserve user-owned state.** Prefer dry-run, private backup, compare-and-swap and explicit refusal to destructive reconciliation; verify real producer to consumer readback and deploy twice only with authorization.
- **Close review findings deliberately.** Mark each as fixed with decisive evidence, owner-declined, tracked follow-up, advisory or still open. A green bot check is not a substitute for this review ledger.

## Staged explicit reviewer-method separation (not yet a live cutover)

The review-bundle generator now prepares explicit `.github/skills/randy-review/SKILL.md` and `.opencode/skills/randy-review/SKILL.md` projections, plus a neutral `configs/review/native-code-review-prompt.md` and generic `code-review` skills. The generated projections and neutral/canonical prompts are wired into the current review workflows; existing reviewer workflows still attach the legacy `configs/review/code-review-prompt.md` at their trusted asset pin, and the local default runner still uses it. Merging changes automatically discoverable repository skill files for Copilot (`.github/skills/code-review/SKILL.md`) and for any client loading project `.opencode/skills/code-review/SKILL.md`; preserving the pinned workflow prompt does not guarantee every client is unchanged. Owner-host discovery probe (28 Dec): Copilot CLI 1.0.112 `copilot skill list --json` loads project `.github/skills/code-review` (neutral description) and `.github/skills/randy-review` (explicit canonical, overriding the personal `randy-review` entry); Gemini CLI 0.74.1 `gemini skills list` is unchanged and resolves global `~/.agents/skills/{code-review,randy-review}` symlinks to the user skill cache (no project `.agents/skills` path here); OpenCode v2.6.7 lists the project `.opencode` directory as a config source and its session skill list loads the repository `code-review` description; Junie 26.12.2 exposes `--skill-default-locations`/`--skill-location` but no read-only skill listing, so its actual lookup remains **NOT VERIFIED**. Full adapter qualification and installed-user cleanup remain **NOT DONE**. Do **not** call OpenCode, Junie, Gemini or Copilot native-method qualified until their adapters, effective skill discovery and pinned asset migrations are tested. Explicit `randy-review` invocation remains available and is the intended future Woofdy method. This staging does not change model credentials, GitHub App approval permissions, the current `review-all` label or downstream trusted pins.
