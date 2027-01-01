# Model and Tier Updates

> Update playbook and concise change history for coordinated model, provider and tier changes.

## 2027-01-02 — Claude Opus/Sonnet 5.6 frontline adoption

- **Change:** Replaced automatically selected `anthropic/claude-sonnet-5-5` and `anthropic/claude-opus-5-5` with `claude-sonnet-5-6` and `claude-opus-5-6` across static presets, tiers, council seats, fallback chains, Codex Meridian profiles and voice defaults. The 5.5 allowlist/rate/historical entries remain defined for explicit rollback/compatibility but are no longer auto-selected.
- **Evidence:** SOURCE VERIFIED for repository configuration and generated tier reference; [Anthropic Opus 5.6 / Sonnet 5.6 announcement](https://www.anthropic.com/claude-opus-5-6-and-sonnet-5-6) and existing models.dev rates recorded 2026-12-25 in `configs/litellm/model-rates.json`. No live Anthropic/Meridian inference receipt from this cycle.
- **Limits / compatibility:** Owner-host installed-client and gateway acceptance remains separate; 5.5 entries stay in allowlists/rates for rollback and may appear only through explicit selection.

## 2027-01-01 — Max preset, nonstandard-policy preview models, and pro mix

- **Change:** Added the explicit opt-in `max` preset/tier (Ollama Cloud + Mistral Studio + OpenAI + Anthropic) from the recorded former `max` arrangement, using canonical `mistral-large-4`; kept `pro` as the Ollama Cloud + OpenAI + Mistral mix, and `ollama` Ollama-only. Added `mistral-5-0-flash` and `mistral-5-0-nano` allowlist metadata (`data_policy: nonstandard`, `regions: global/eu`, `replaces`, `variant_map`) and a provider-agnostic opt-in (`--allow-nonstandard-data-policy-models` / `DOTFILES_ALLOW_NONSTANDARD_DATA_POLICY_MODELS=1`). When enabled and available, the generic rebalancer swaps standard Mistral models for the preview equivalents in `pro`/`max` roles, councils and fallbacks; default excludes them entirely.
- **Evidence:** SOURCE VERIFIED for repository configuration/tests; Studio `/v1/models` snapshot and bounded probes recorded in `.slim/deepwork/mistral-studio-qualification-2027-01-01/` (global/EU 71 models, US 23; both preview IDs global/EU only; large-4 and small-latest chat/tools/vision probes passed; preview catalog metadata shows 1M context and efforts low/high/max). Preview runtime inference, policy/legal acceptance, cost, tool/image acceptance on installed clients remain owner-host/UNKNOWN.
- **Limits / compatibility:** Enabling the flag explicitly accepts nonstandard data-retention/processing terms for the preview models; do not enable it implicitly. `max` is never auto-selected and requires explicit opt-in; US withholds Large 4 and previews, so Mistral-dependent presets reject US. Roll back by removing the flag or allowlist entries and regenerating; standard models remain unchanged.

## Sources and scope

Current assignments, variants, council seats and ordered fallbacks are defined in `configs/opencode/oh-my-opencode-slim.json` and reproduced by the generated reference in [tiers.md](tiers.md#generated-role-assignments). Provider allowlists own exact wire IDs; [junie.md](junie.md), [litellm.md](litellm.md), [opencode.md](opencode.md), [pi.md](pi.md) and [voice.md](voice.md) own their consumer projections. Upstream preset references are compared against `docs/presets/` in `alvinunreal/oh-my-opencode-slim`; this repository retains its own observer, librarian, three-seat council, credential and fallback contracts. This page owns the update procedure and the dated provenance trail, not a live assignment table.

## Update flow

```mermaid
flowchart LR
  A[Edit model JSONs: ollama-cloud-models.json / anthropic-models.json / openai-models.json / opencode-models.json / github-copilot-models.json] --> B[oh-my-opencode-slim.json: presets, _tiers, council]
  B --> C[scripts/lib/tier_registry.py: tier definitions, role/variant tables]
  C --> D[docs/tiers.md: generated reference, local classification]
  D --> E[README.md: tier table if present]
  E --> F[AGENTS.md: link to docs/tiers.md, do NOT duplicate the table]
  F --> G[configs/junie/model-groups.json: sync model groups]
  G --> H[make verify: lint + drift + doctor + check-hashes + dry-run]
  H --> I[make deploy: rebuild configs]
```

## Checklist

- [ ] Update the applicable model catalog(s): `configs/opencode/ollama-cloud-models.json`, `configs/opencode/anthropic-models.json`, `configs/opencode/openai-models.json`, `configs/opencode/opencode-models.json`, and/or `configs/opencode/github-copilot-models.json`. `make check-slim-invariants` fails if any model referenced in `oh-my-opencode-slim.json` is missing from its catalog — run it directly for fast feedback when adding models.
- [ ] Update `configs/opencode/oh-my-opencode-slim.json`: `presets`, `_tiers`, council entries, fallback chains, and the active preset as needed.
- [ ] Update `scripts/lib/tier_registry.py` for tier registry access, role mappings, variants, or local placeholder behavior.
- [ ] Update `scripts/configure-opencode-tier.py` when tier switch logic, cloud proxy, or role assignment overrides change.
- [ ] Update `scripts/configure-opencode.py` when provider inclusion, tier validation, or model catalog loading changes.
- [ ] Update the registry (`presets`, `_tiers`, council and fallbacks) and regenerate `docs/tiers.md` with `python3 scripts/verify-tier-docs.py --write`; do not hand-edit the generated role/council/fallback mapping. Keep qualitative tier prose and local classification rules aligned.
- [ ] Update `README.md` tier information, if a tier table or model summary is present.
- [ ] Update `AGENTS.md` links/reference entries as needed; link to `docs/tiers.md` rather than duplicating its tier table.
- [ ] Sync `configs/junie/model-groups.json` providers, groups, primary/faster models, and temperature coverage.
- [ ] Check every changed **wire ID** in the refreshed catalogue for its actual endpoint and credential scope. Keep configured IDs a curated subset of available IDs; do not copy the full catalogue. Preserve inner slashes, tags, and Ollama's distinct `:cloud`/`-cloud` installed stub names. Do not use another provider's matching leaf as evidence.
- [ ] Check all consumers of that selection: OpenCode roles/council/fallbacks and provider blocks, Pi defaults/subagents/provider models, Junie direct and LiteLLM primary/faster profiles, LiteLLM aliases, Open WebUI curated models, Codex profiles and ACP model arguments. For Claude Code, Gemini CLI, Cursor, VS Code Copilot, Copilot CLI, Cline and Antigravity, record any concrete repo-managed selectors; do not invent model IDs for native defaults. Cortex uses a separate provider catalogue.
- [ ] For each changed generated consumer, verify the installed client—not only its source JSON or catalogue—using the freshly generated config and its normal, scoped credential-delivery path. When a client reads a key from a file, explicitly leave its credential environment variable unset for the probe. Never log, persist or otherwise expose actual credential values; in-memory handling needed to prove delivery is permitted. Record the exact transmitted wire ID, provider endpoint, protocol/compatibility boundary, and auth scope for the primary and every faster/alternate/fallback selection.
- [ ] For generator fixes, first preserve an isolated whole-generator fixture that reproduces the bad output, confirm it fails before repair, then confirm it passes after repair. Run the generator again and compare generated bytes for idempotency; check service health/survival without treating catalogue success as an inference test.
- [ ] After any gateway model rename, run `scripts/generate-codex-catalogue.py --verify` and `make check-model-drift` before starting a Codex/GUI session. If verification reports drift, regenerate with the owner-authorized `--apply --replace` step, an explicit list of currently served ids and an explicit `--context-window`; `--verify` itself never writes. A catalogue generated before the rename is not evidence of a served alias.
- [ ] If introducing a `DOTFILES_*` environment variable, document it in `.env.example`.
- [ ] If adding config inputs, add their chezmoi hash triggers before verification.

## Common pitfalls

> [!WARNING]
> - Forgetting to sync `configs/junie/model-groups.json`.
> - Duplicating the tier table in `AGENTS.md` instead of linking to `docs/tiers.md`.
> - Forgetting to update `.env.example` when introducing a new `DOTFILES_*` environment variable.
> - Not running `make check-hashes` after adding config inputs.
> - Treating a checked-in allowlist, an unauthenticated 401/403, or a model-list entry as proof that an inference request works. A successful catalogue check proves membership only; test a harmless request (including image input for observer candidates) before calling a model usable.


## Verification

1. Run `make check-slim-invariants` for offline registry and tier-doc consistency, then `make check-model-drift` for live evidence. Use `python3 scripts/check-model-drift.py --json` to inspect endpoint-scoped `MATCH`, `MISSING` and `UNKNOWN` outcomes; if every required credential is available, add `--require-complete`. A default exit 0 with unknown endpoints is **not** a complete provider audit.
2. Run `make verify` (lint, drift, doctor, hash checks and dry-run). A known missing alias fails even when other endpoints return 401/403; do not suppress it with another provider's matching model leaf.
3. In the authorized runtime-validation lane, deploy/regenerate the affected clients, verify each installed client's real request path as described above, regenerate a second time and compare output bytes. Confirm managed service health before and after; if runtime access is unavailable, report the inference result as **UNKNOWN** rather than passing on catalogue evidence.
4. Run a harmless inference probe for the new primary and each materially changed alternate/fallback, using the exact configured client and credential scope. For image-capable roles, separately test image inference and observe the applicable privacy policy. Restart OpenCode if the preset, providers or plugin config changed; an already-running session retains its old configuration.

If the authorized runtime lane is unavailable or a probe fails, record **UNKNOWN** and retain the change as a draft; do not substitute catalogue evidence. Roll back by restoring the previous registry, allowlist and group versions, regenerating through the gated deploy path, and verifying user-owned files remain intact. Do not mutate service secrets or delete the generated Junie manifest to force reconciliation.

Catalogue `MATCH` means only that an exact model ID appeared in the authenticated catalogue for that endpoint and credential scope. It does **not** prove request compatibility, account entitlement, or successful inference. Missing credentials, authentication failures, inaccessible runtime, incompatible protocol, or unavailable inference remain **UNKNOWN**; an unknown result is never an acceptance pass.

## Drift check and sync

`make check-model-drift` validates checked-in model allowlists, live local Ollama models, and deployed Junie profile endpoints and model IDs. Its live Junie comparison retains complete wire IDs and endpoint/credential identity; `google/models/gemini-3.8-flash` is not interchangeable with `google/gemini-3.8-flash` in LiteLLM, even if another provider offers the same leaf. A known missing alias is drift; missing keys, 401/403 and unreachable endpoints are reported as unknown, not accepted as a pass. The offline CI invariant cannot establish live catalogue access or inference entitlement.

Successful profile generation by `scripts/generate-jetbrains-profiles.py` writes the last-sync stamp to `~/.local/share/dotfiles/model-sync-stamp`. The stamp is considered stale after 14 days. Re-run `make deploy` after any model announcement that affects your presets; `make verify` warns when the 14-day cadence has elapsed. See the [orchestration script inventory](orchestration.md#script-inventory) for the automated check.

## Local utility and decision-model qualification

Do not promote a lightweight model because its filename, advertised size or an offline score looks promising. Identify an actual invoking consumer first (for example Paseo metadata through its Pi-local orchestrator or a separately configured Hermes auxiliary task). Reuse `scripts/lib/local_engines.py`, the shared tier registry and [local-service-readiness.md](local-service-readiness.md); do not create a second model registry, generic decision daemon or cloud fallback for a local-only operation. A typed `/v1/decisions` endpoint must not be treated as Chat Completions without inspecting the installed client and server contracts.

`python3 scripts/summarize-local-utility-benchmarks.py --results /path/to/redacted-results.json` is an **offline summarizer**, not a benchmark runner. It accepts at most 1 MiB of deliberate nonsymlink JSON and reads up to **1 MiB + 1 byte** solely to detect and reject oversized input; it also rejects unexpected fields and oversized/multiline labels, sends no requests, stores no result and marks every candidate `NOT_AUTO_PROMOTED`. Input is a **top-level JSON array** of records. Required fields are `device`, `model`, `task`, `latency_ms`, `peak_gb`, `passed` and `network_egress`; `provenance` is optional and defaults to `unverified` (allowed values: `owner-reported`, `synthetic`, `unverified`). For example, a deliberately synthetic, redacted record is:

```json
[
  {"device":"fixture", "model":"local/fixture", "task":"metadata-title", "latency_ms":100, "peak_gb":1.5, "passed":true, "network_egress":false, "provenance":"synthetic"}
]
```
 The summarizer does **not** independently certify the supplied latency, correctness or egress claims; never mix provenance categories as though they were equivalent measurements.

For a real candidate, measure short metadata tasks, structured JSON and tool-dispatch tasks under 4K/8K/16K inputs; include cold/warm starts, cache retention, 1–2 concurrent consumers, thinking-token overhead, effective memory, model-unavailable/timeout cases and explicit network-egress evidence. Compare both direct-local and LiteLLM routes only where the actual consumer supports both. **Local-only failure contract:** on local 429, unavailable/missing model, timeout or daemon restart, the consumer must fail closed with a placeholder or explicit unavailable result; it must **never silently route the same workload to a cloud or paid provider**. Prove this with negative-case receipts, not only successful benchmark measurements. Record **p50/p95 latency, memory, correctness, target machine and installed model/client versions** separately from this summarizer: it does not calculate all those acceptance metrics or prove egress. Require readback and rollback before changing a real model selection. [#223](https://github.com/randytarampi/dotfiles/issues/223) closed on 9 November 2026 with an **owner-accepted no-change decision** after limited synthetic-prompt benchmarks; their individual figures are historical observations in that issue, not currently qualified replacements. Reopen only for a concrete new consumer and decisive measured benefit; **do not reopen #223 solely because another synthetic candidate benchmark passes**.

## Private model-quality evidence

Two private, offline-first producers collect external quality data. **Neither changes model selection.** The ordinary resolver stays network-free and no role or fallback assignment depends on these caches; selection integration, if any, is a separate contract.

### Artificial Analysis Free (`ARTIFICIAL_ANALYSIS_API_KEY`)

`scripts/refresh-artificial-analysis.py --probe` reads one page and writes nothing. `--refresh` reads the bounded Free pages and writes a checksummed, content-addressed snapshot under `~/.cache/dotfiles/artificial-analysis/`; `--offline` validates that private cache without network. Only the Intelligence index is stored; Coding and Agentic fields are null at the provider and are not synthesised. Schema v3 keeps `id`, `slug`, `name`, `creator_id`, `creator_name` and `intelligence` so a human can join a local route to an upstream identity; v1/v2 caches remain readable. Snapshots are valid for 30 days. A valid-JSON but non-object manifest, a bad checksum, a symlink, an unknown schema or a stale timestamp makes the source unavailable rather than raising.

### BenchLM Free (`BENCHLM_DATA_KEY`, separate key)

`scripts/refresh-benchlm-evidence.py --probe --surface coding` spends one request, reports only that the first-page schema is valid, and writes nothing. `--refresh` reads the four current surfaces (`reasoning`, `coding`, `agentic`, `overall`) with a hard request budget — 12 by default for complete coverage, 16 for `--coverage first-100` — paced at 2.1 s and failing closed on 429 with a sanitized `Retry-After` note. Only rows whose `evidenceStatus` is `supported` are kept; `maturity` is recorded as metadata and is **not** an eligibility gate. A complete refresh publishes a generation directory and writes `manifest.json` last, so an interrupted publish keeps the previous generation readable. `--offline` reads that generation and refuses a mixed, unbundled or singleton bundle.

From **5 December 2026** BenchLM Free advertises 25 rows per read and only the first 100 rows of a list. Complete mode then fails closed before any request; use `--coverage first-100`, which is explicitly incomplete, carries a distinct `-top100` scale, and cannot be treated as a complete leaderboard. Do not buy a paid tier as a workaround.

### Operating rules

- Keys are optional and stay commented in `.env.example`; caches are private (0600 files, 0700 directories) and never committed or published.
- The trusted catalogue workflow may run advisory, one-read probes with a secret. It publishes only the existing public candidate artefact; private snapshots from an Actions runner never reach this host.
- No automatic retries, no provider-score averaging across scales, and no inference that a hosted score predicts a quantized local build.
- Recovery: a failed refresh preserves the previous generation; inspect the sanitized error, restore access, and re-run deliberately. Do not delete a cache to "reset" a failure.

## Shadow comparison and read-only mapping

The evidence producers feed an **offline, read-only** comparison. It never changes a generated role, fallback chain, client configuration or deployment. `off` is the default; `shadow` is explicit and only available on the OpenCode tier generator.

```
python3 scripts/configure-opencode-tier.py --preset local --dry-run --model-evidence shadow
```

`shadow` deep-copies the qualified candidate categories, compares only distinct exact-mapped routes within one source and versioned scale, and prints an audit. It cannot alter assignments. There is no `apply` mode, and `DOTFILES_USE_MODEL_EVIDENCE_RANKING=1` is ignored rather than silently activating anything. Voice, Pi, JetBrains, LiteLLM, Claude profile and Paseo consumers do not inherit evidence ordering.

**Mapping file.** `~/.config/dotfiles/model-evidence-map.json` (or `DOTFILES_MODEL_EVIDENCE_MAP`) is a private, manually reviewed schema-v1 file:

```json
{"schema_version":1,"mappings":{"omlx/example":{"artificial-analysis":{"model_id":"aa-example","creator_id":"lab","scale":"aa-intelligence-5"}}}}
```

An entry is only used when the route, upstream model id, creator id and scale all match exactly. A hosted score is not evidence that a local quantisation behaves the same, that a tool capability exists, or that a route is free.

**Audit fields.** Per source and per category the shadow output reports qualified, tool-capable, matched, unmapped, scale-mismatch, missing-identifier and duplicate counts, plus the selected source/metric, its coverage, and the number of distinct candidates and eligible pairs. `comparable` is a count of candidate score occurrences, not pairs; the per-category `eligible_pairs` is the number that decides whether a comparison is possible, and it is potential before `quiet` suppression. A first-100 subset never orders candidates, and every seat of a route repeated across fallback seats is excluded from comparison while the seats themselves are preserved. The audit names its outcome: `no-qualified-pair`, `quiet-suppressed`, `proposed-reorder` or `same-order`. Only `same-order` means a comparison was made and the baseline already matched; the two other no-change outcomes are not evidence agreement.

**Read-only suggestions.** `python3 scripts/suggest-model-evidence-mappings.py` lists installed, post-qualification candidates with candidate upstream identities and caveats. It writes nothing, has no `--apply`, and refuses to suggest from an unfiltered inventory if live discovery or qualification yields no candidates. Artificial Analysis display labels are only applied to Artificial Analysis rows; another source with the same id cannot borrow them.

**Boundaries.** The resolver's existing capability, memory and profile gates run first, and `quiet` keeps its resource-first order. Curated `DOTFILES_CATEGORY_MODELS` / `DOTFILES_ROLE_MODELS` overrides remain authoritative. Reverting is always `--model-evidence off`; no cache or map needs deletion.

## Scheduled free-model candidate review

The weekly `Refresh model catalogues` workflow runs at 06:00 UTC on Monday and also accepts owner-only `workflow_dispatch` with a trusted immutable default-branch SHA. The dispatch preflight queries the live default-branch head and GitHub commit comparison before checkout: the supplied SHA must be identical to or an ancestor of `main`, not merely 40 hex characters. This prevents accidentally checking out unreviewed PR code with `OPENCODE_API_KEY`. An authenticated owner can post the exact comment `/refresh-model-catalogues` on [control issue #197](https://github.com/randytarampi/dotfiles/issues/197). **Issue #197 is closed as a completed work item, but remains the protected command surface.** The workflow matches the literal issue number for `issue_comment` events without requiring the issue to be open. Do not remove the closed issue or repurpose the number. The existing actor, issue-number, default-branch and immutable-SHA checks restrict the secret-bearing refresh and the WOOFBOT publishing path; a named GitHub Actions environment only requires approval if its protection rules are actually configured.

The current collector observes the OpenCode Console cross-protocol model list at `https://opencode.ai/inference/v1/models` using `OPENCODE_API_KEY`. It joins exact model IDs against the `opencode` cost records in a fresh [models.dev snapshot](https://models.dev/api.json), requiring valid numeric zero prices for every reported cost tier. Missing/invalid pricing, an empty or malformed response, or HTTP 401/403 is **unavailable** or **incomplete**, never a false zero-model success; only `available` is publishable. The key must be a Console workspace key with read-only or **Models: Read** rights.

The schema-versioned review artifact is now `artifacts/model-catalogues/free-model-candidates.json`. It has the Console source, pricing provenance, observation and expiry times, classification counts, all-zero model candidates, and `review` sets relative to the curated `configs/opencode/opencode-models.json` registry:

- `new_candidates`: zero-priced and listed, but not in curated preferences
- `already_curated`: zero-priced and already in the curated registry
- `curated_not_listed`: currently curated but absent from the Console list
- `curated_listed_not_zero`: listed but not currently zero-priced

Do not interpret `curated_not_listed` as automatic model retirement: a newer provider protocol or account entitlement may explain the difference. The `provider_coverage` map records the other configured provider families as `not_assessed`, **not** as unavailable, free, or paid. There is no additional credential or network probe for those families in this workflow.

The general `free` tier uses the separate dynamic, fresh-evidence resolver across eligible providers and curated preferences. Optional providers (Groq, Mistral, Cloudflare Workers AI and NVIDIA NIM) remain opt-in candidates; enabling a credential does not establish zero-charge entitlement, tool capability, privacy suitability or permitted production use. The `omo-slim-opencode-zen-free` preset remains OpenCode-only. The hosted discovery artifact is **not** consumed by these generators. It does not change model registries, Slim role assignments, Junie groups, Pi models, LiteLLM aliases, rate limits or any request-time admission decision. Request-time strict-free enforcement is not established: #87 closed on the account-specific admission policy and #211 closed on the default-off literal-loopback STT qualification guard, not gateway-wide interception. See [strict-free-admission.md](strict-free-admission.md).

Woofbot publishes at most one **draft** review PR for the `model-catalogue-bot/inventory` branch. The historical #200 PR is already merged; a future successful run can create a new draft if none is open, but must not overwrite an unrecognised existing branch tip. Before either a timestamp-only no-op or a branch push, publication verifies at most one open PR on that branch, with the expected default-branch base, a draft state and `woofbot-randytarampi-ca[bot]` as its author. A ready-for-review PR, unexpected author, changed base or duplicate open PR fails closed rather than being overwritten. Its only changed path relative to `main` is the renamed JSON artifact; the legacy `opencode-zen-free.json` on the old bot branch may be read as prior JSON **data** during the migration but must never be re-published. The generated PR follows `.github/PULL_REQUEST_TEMPLATE.md` and summarises newly discovered, already curated, no-longer-listed, repriced and unassessed-provider candidates. The owner verified the renamed App bot identity `woofbot-randytarampi-ca[bot]` with numeric GitHub ID `353209076` via the GitHub API on 2026-11-13. Each publishing job independently validates the minted token's App slug and that bot ID before any write. The bot authors its Conventional Commit using the matching GitHub bot noreply identity; a verified public account alone is not proof of token authentication. Source-code contributions and reviews remain attributed separately; automation never claims a CI or inference test it did not perform.

The publisher checkout uses `fetch-depth: 0`: its safety preflight compares the existing bot branch with the current default branch via a three-dot Git diff, which needs their common ancestor. A shallow one-commit checkout can fail with `no merge base` when main has advanced since the bot commit. The read-only catalogue refresh checkout remains shallow. This is a publishing correctness requirement, not an expansion of which files or refs may be executed.

**Publication concurrency and branch ownership:** Jobs targeting the single catalogue bot branch are serialized; a force-with-lease alone cannot protect subsequent PR-body edits. Before any no-op or push, the publisher verifies that the fetched branch tip differs from the current default branch by exactly one regular JSON inventory file (new or one-time legacy path). New-format tips must use the expected Woofbot author, committer and Conventional Commit subject; the specific existing #200 tip is an immutable migration exception. The Git commit identity is a safeguard against accidental overwrites, **not cryptographic proof of the app's identity**; repository branch permissions remain the ultimate control. Unknown branch edits, foreign or non-draft PRs, missing provenance, unavailable source data and base-registry drift fail closed. An owner must investigate those cases rather than overriding the bot branch or changing the source allowlist.

If Woofbot publishes a new bot commit but the subsequent PR edit fails, the next matching refresh can repair the PR title and template without rewriting the branch. Its current tip no longer contains a **distinct** previous inventory, so the repaired report explicitly says that historical delta cannot be reconstructed; it must not invent a zero-change history. The authoritative current comparison with curated preferences remains available in the JSON and draft PR.

A timestamp-only refresh preserves the bot branch and draft PR. A genuine candidate, cost, curated-registry or provider-coverage change updates the draft with the existing force-with-lease and exact-path safeguards. Only a **separately reviewed** curated configuration PR should promote a qualified model, using the usual [model update checklist](#update-flow), client-specific live inference, tool/image and cost/privacy checks, and owner sign-off. Do not auto-merge generated candidate PRs. If an additional provider is proposed for hosted discovery, first verify its *actual* listing protocol, account credential scope, trusted endpoint and price/entitlement semantics. Add it as an independent scoped producer, not by silently treating an allowlist or models.dev listing as observed account capacity.

### Publishing credentials and recovery

The `publish` job authenticates with a GitHub App, not the workflow's read-only `GITHUB_TOKEN`. To enable catalogue PR publication:

1. Install an appropriate GitHub App on `randytarampi/dotfiles` with
    **Contents: Read and write** and **Pull requests: Read and write**
    repository permissions. Confirm the installation can access this repository.
2. Under **Settings → Secrets and variables → Actions → Variables**, create the
    repository variable `WOOFBOT_GITHUB_APP_CLIENT_ID` using the App's **Client
    ID** (not its numeric App ID).
3. Under **Settings → Secrets and variables → Actions → Secrets**, create
    the **repository Actions secret** `WOOFBOT_GITHUB_APP_PRIVATE_KEY` from
    the complete PEM private key. Only the **model-catalogue** publisher uses this
    Woofbot secret; the OpenCode manual fix and review publishers instead use
    `OPENCODE_GITHUB_CLIENT_ID` and `OPENCODE_GITHUB_APP_PRIVATE_KEY` as
    documented in [agentic-review.md](agentic-review.md#secrets). The separately
    provisioned `OPENCODE_GITHUB_APP_ID` is not read by those workflows.
    No per-environment secret
    copies are required. Do not commit the key or
    copy it into ordinary Actions variables.
4. The publisher jobs still name the `model-catalogue-publish` and
    `agentic-review-fix` environments, respectively. Configure required
    reviewer/branch protections in **Settings → Environments** if approval is
    intended: a named environment does **not** itself guarantee approval.
    Approve any configured environment rules, then start a **new** workflow run.
    A manual run requires an immutable 40-hex `trusted_ref` from the default
    branch. Re-running a previous failed attempt does not automatically
    incorporate subsequent workflow changes.

Repository-scoped secrets can be referenced by **other workflows in the same repository**. The catalogue generator does not pass the Woofbot secret to its commands; the OpenCode fix generator does not receive the OpenCode App key. This is not an environment-level secret-isolation guarantee. Restrict and review workflow changes and keep GitHub App installation permissions minimal; the named environments control deployment admission only if protection rules are configured. Existing deprecated Actions credentials may remain provisioned for a separately authorized clean-up; active publishers use only the new names.

When publishing, the catalogue uses a Woofbot installation token and the agentic-review fix workflow uses a dedicated OpenCode App installation token. Both pass their respective tokens to GitHub CLI as `GH_TOKEN` and use the scoped `gh auth git-credential` helper for Git-over-HTTPS pushes. This avoids a raw `Authorization: Bearer` Git header (which previously failed at push time), keeps the token out of Git command arguments and persistent checkout credentials, and disables interactive credential prompts. No additional Woofbot permissions or cross-App secret copies are required. A successful token mint does not prove the bot branch push or draft PR creation worked; inspect both operations in Actions.

If either **Woofbot catalogue** credential is unavailable, the catalogue publisher fails its explicit preflight without printing the secret. The **OpenCode** review and manual-fix publishers have no analogous credential preflight: they rely on `actions/create-github-app-token@v3` to fail when the configured client ID or private key cannot mint an installation token. The catalogue refresh job remains read-only and its uploaded inventory artifact remains available for inspection. A successful refresh does not mean a draft PR was published.

## Free preset contract

The `free` preset is resolved dynamically from fresh catalogue and route evidence across supported providers; it is not a fixed three-provider inventory. It is intended for cross-provider resilience and selection of free-classified routes, not guaranteed capability parity or request-time spend enforcement. See [tiers.md](tiers.md#free-cross-provider-tier-free) and the [`free-preset` skill](../configs/skills/free-preset/SKILL.md).

Provider free-tier limits are external and vary over time. For example, OpenRouter limits depend on account credits and have an independent RPM limit, Gemini quotas are per project, and contributor models carry privacy caveats. Treat these as provider-specific conditions to re-check, not a complete or permanent inventory. The strict-free policy and its default-off STT probe guard do not establish universal enforcement; see [strict-free-admission.md](strict-free-admission.md).

When refreshing the preset, update the Google and OpenRouter allowlist files first, then update `presets`, `council.presets`, and `_tiers` together. These three locations must contain the same preset name. Keep fallback arrays provider-deduplicated, avoid the role primary in its fallback, and leave the council fallback empty. The repeatable workflow is in [`configs/skills/free-preset/SKILL.md`](../configs/skills/free-preset/SKILL.md).

## Optional inference provider onboarding

Candidate provider families added: Groq, Mistral, Cloudflare Workers AI and NVIDIA NIM. These model IDs establish neither tool-call compatibility nor recurring free capacity. The default cross-provider free fallback chains are unchanged pending account-level evidence; GitHub review action selection is trusted and opt-in. See [optional-inference.md](optional-inference.md) for setup, verification and rollback.

## Local model policy

- **Alias-first resolution.** oMLX serves aliases such as `qwen4`, `flint`, `embeddinggemma-2`, `cohere-transcribe`, `qwen3-tts`, `jina-reranker`, `lfm3-omni`, `d1-omni` and `mistral-5-nano`; generated local configuration names the served alias. A canonical name resolves through `/v1/models/status` or oMLX's `additional_aliases`; duplicate canonical/alias records collapse to the alias. Every `local*` preset materializes up to three best-first candidates per role into OMO-Slim's ordered `model` array. See [tiers.md](tiers.md#local-tier-local) and [omlx.md](omlx.md).
- **Profile ranking and override anchors.** `local-quiet` is resource-first; `local-loud` is quality-first over MoE code-gen, dense reasoning and the largest qualified vision candidate; neither prefers model-family names, and unqualified models never enter the ranking. A servable local role override anchors every category it can serve by default; `DOTFILES_REUSE_LOCAL_OVERRIDES=0` restores strict role scoping. Explicit category overrides remain authoritative.
- **Discovery, media and speech.** OpenCode and Pi emit one `Local discovery report` per local generation with `classified`, `roles`, `role_overrides`, `fallback_chains`, `candidate_pools` and `services`; services cover audio-input candidates, `stt`/`tts`/`sts`, embeddings, rerankers and decision models. `make local-refresh` runs the media qualification probe before regeneration; a `realtime_voice=true` model remains an audio candidate until the acoustic probe passes. Paseo and Open WebUI select the same curated gateway aliases (`cohere-transcribe` for STT, `qwen3-tts` for TTS); persisted Paseo selections outrank environment variables, and a failed probe removes the candidate. Probe timeouts are `DOTFILES_PASEO_PROBE_TIMEOUT` (default 120 s) and `DOTFILES_SPEECH_PROBE_TIMEOUT`; Open WebUI service apply remains explicit because it mutates a live service. See [paseo.md](paseo.md) and [voice.md](voice.md).
- **Embedding and model directories.** The managed Open WebUI embedding route prefers `omlx/embeddinggemma-2` through the gateway, then direct oMLX, with the Ollama collection only as explicit fallback. Its 768-dimension representation requires a frozen acknowledgement after probing; re-embed before changing it, and do not remove the fallback until then. Removing the old Ollama copies is owner-only; first verify that no generated consumer configuration still references `embeddinggemma-2:740m-mxfp8`, `lfm3-omni:2b-mxfp8`, `d1-omni:2b-mxfp8` or `strands-decider`. oMLX keeps ordered `model_dirs` (`~/.omlx/models`, then external volumes); no `HF_HOME`/`HF_HUB_CACHE` value or model file was moved. See [chat-frontend.md](chat-frontend.md) and [omlx.md](omlx.md#model-directories-and-the-shared-store-policy).
- **Acceptance.** Catalogue membership is not inference. Verify tools, images, calls, rate limits, spend and latency on the installed consumer; regenerate twice and compare bytes. The Open WebUI engine switch remains owner-gated by measured width and the acknowledgement file.

## Model change history

Newest first. Each entry records the actual domain change, its evidence with scope, and its limits/rollback. Historical model names are retained as written and are not current selections; current assignments are in the generated tier reference and the registry. Earlier detailed records are preserved at the [immutable pre-consolidation snapshot](https://github.com/randytarampi/dotfiles/blob/5d1b5e62278d33762adc7cb9a8dd607a5deab4ab/docs/model-updates.md).

### 2027-01-01 — Pro mixed-provider redefinition, upstream OMO alignment, Kimi K3.2 Flash

- **Change:** `pro` is now Ollama Cloud + OpenAI + Mistral Studio (the former `max` arrangement without Anthropic): orchestrator/librarian/council use Ollama Cloud, oracle/fixer use OpenAI, explorer/designer/observer use Mistral vision models, and council seats span all three providers. `ollama` remains Ollama Cloud-only. Existing upstream-mapped OMO presets aligned with upstream `docs/presets`: `omo-slim-thirty-dollars` designer uses `github-copilot/gemini-3.5-flash`; `omo-slim-forty-dollars` explorer/fixer variants are `xhigh`; newer `gpt-6.2-sol`/`gpt-6.3-astra`/`claude-opus-5-6` generations stay as local current-generation equivalents. `kimi-k3.2-flash` is added to the Ollama Cloud allowlist, becomes Junie `ollama-cloud-kimi` fasterModel, and is the Ollama Cloud fixer fallback in `pro`/`ollama`; `kimi-k3.1-pro` stays oracle/council and `kimi-k2.7-code` stays coding-focused fixer primary. Upstream `opencode-go` and `authors` presets use providers/models not onboarded here and are not copied.
- **Evidence:** SOURCE VERIFIED for registry, allowlists, docs and tests; Ollama model page observed 2027-01-01 (K3.2 Flash: 1M context, 335B, vision/tools/thinking/cloud, $0.30 input/$0.006 cached/$1.20 output per 1M; K2.7 Code: 256K, 1.04T, $0.95/$0.19/$4; K3.1 Pro: 1M, 2.81T, $2/$0.20/$10). Pro Mistral route inherits the Studio `/v1/models` qualification recorded for the Mistral presets (global/EU; US withholds Large 4). Installed-client inference for the new pro mix and K3.2 Flash remains owner-only.
- **Limits / compatibility:** K3.2 Flash is a Flash-tier, 335B secondary; without owner live coding/tool benchmark evidence it does not replace the coding-focused K2.7 Code primary or K3.1 Pro 3T-class reasoning seats. `pro` requires all three provider credentials and a region that serves `mistral-large-4`; US falls back to `ollama-chatgpt`. Gateway mode still requires explicit Mistral selector/full-scope consent.

### 2026-12-25 — Cloud generation refresh and local routing

- **Change:** OpenAI `gpt-6.3-astra` and Anthropic `claude-opus-5-6`/`claude-sonnet-5-6` replace the previous generation in the same seats; the previous Astra, Opus 5.5 and Sonnet 5.5 remain provider-diverse fallbacks or documented rollback ids. `claude-haiku-5-5` is unchanged. Ollama Cloud adds `nemotron-3.5-super` and the `clef-2`/`clef` decision models; `clef-2` uses `/v1/systemone` and is excluded from the chat allowlist. `minimax-m2.7` and `nemotron-3-nano:30b` were not added because they were absent from the live catalogue. Local routing, alias policy and media/speech changes are maintained under [Local model policy](#local-model-policy).
- **Evidence:** SOURCE VERIFIED — repository registry/config recorded in the immutable snapshot above; no live inference receipt is claimed.
- **Limits / compatibility:** consumer inference, tool/image support and billing remain owner-host checks; previous generations remain only where configured as fallback/rollback.

### 2026-12-15 — Installed Codex catalogue drift after the GPT-6.2 rename

- **Change:** The Codex picker offered rows from a catalogue generated 2026-11-14, four days before the GPT-6.2 migration; it still contained `openai/gpt-6-astra` and other unserved ids. A gateway-routed root using that id failed with `400 /responses: Invalid model name`. `scripts/configure-codex.py` now leaves a served root alone, repairs only an unserved gateway root to the managed sidecar model, and writes `DOTFILES_CODEX_ROOT_MODEL` only when explicitly set; it never repairs a native/hosted root and never runs without a live catalogue. `scripts/generate-codex-catalogue.py` records `generated_at`/`served_digest` when it generates; `--verify` reads the installed catalogue, compares it with the live `/v1/models` list and refuses hosted-only rows for a gateway-routed root without writing. `make check-model-drift` audits the Codex root, sidecars and catalogue.
- **Evidence:** SOURCE VERIFIED for repository code and tests; OWNER-REPORTED for the `400` failure and the `200 completed` receipts for `openai/gpt-6.2-astra` and `ollama-cloud/deepseek-v4.1-flash` on `POST /v1/responses` (recorded 2026-12-15; no independent trace retained).
- **Limits / compatibility:** GUI key inheritance, streaming/tool acceptance, rollback and offline-gateway cases remain UNQUALIFIED under [#216](https://github.com/randytarampi/dotfiles/issues/216); a two-model wire receipt does not generalise.

### 2026-11-18 — OpenAI GPT-6.2 Sol and Astra active model replacement

- **Change:** [OpenAI's GPT-6.2 announcement](https://openai.com/index/introducing-gpt-6-2-astra-sol/) superseded active Sol and Astra ids. Active roles, council seats, Junie groups, allowlists, service lanes, pricing overrides and fixtures use `gpt-6.2-sol` where `gpt-6.1-sol` was selected and `gpt-6.2-astra` where `gpt-6-astra` was selected; Terra/Luna unchanged. Earlier snapshots retain original names. The Junie `openai-gpt-6.1-sol` compatibility alias is permanent and `openai-gpt-6.2-sol` was added beside it; both resolve the `openai-sol` group because the generator deletes stale owned profiles.
- **Evidence:** SOURCE VERIFIED — OpenAI announcement and repository allowlists/groups/fixtures; owner ruling of 2026-11-07 recorded in source.
- **Limits / compatibility:** Responses/tool inference, credentials and flex/fast lane entitlements remain owner-host acceptance tasks.

### 2026-11-13 — Inkling 2 Small — Ollama Cloud candidate

- **Change:** The optional Junie `ollama-cloud-inkling` group selects the direct cloud `inkling-2-small` id; a local `:cloud` stub is not interchangeable. A `litellm-ollama-cloud-inkling` twin is emitted only when `ollama-cloud/inkling-2-small` is advertised by the authenticated gateway, with no invented `fasterModel`; no OMO-Slim, Pi or other group changes. Other new releases were reviewed and not copied into the chat allowlist.
- **Evidence:** SOURCE VERIFIED — [Ollama model page](https://ollama.com/library/inkling-2-small) and vendor pricing on 2026-11-13; catalogue membership only.
- **Limits / compatibility:** The model is opt-in and paid; image/tools/thinking/context claims are vendor-advertised and owner-host Junie/LiteLLM qualification is UNKNOWN. Roll back by removing the optional group/allowlist entry and regenerating without touching private credentials or user profiles.

### 2026-11-06 — Kimi K3.1 Pro replacement

- **Change:** Ollama's `kimi-k3.1-pro` replaces K3 in the `pro` oracle and council gamma and Junie's `ollama-cloud-kimi` primary; K2.7 Code remains the cheaper secondary, and K3 stays in the allowlist for manual rollback but not strict-free fallbacks.
- **Evidence:** SOURCE VERIFIED for repository configuration; vendor page and rates observed 2026-11-06 ([Ollama library](https://ollama.com/library/kimi-k3.1-pro), https://ollama.com/pricing). Published rates are vendor observations, not account entitlement.
- **Limits / compatibility:** Runtime inference, tool calls, latency, cost and client-config preservation remain owner-host checks; catalogue presence is not account access.

### 2026-10-13 — Haiku 5.5 adoption

- **Change:** Active Anthropic preset and Meridian profile references moved from Haiku 4.5 to `claude-haiku-5-5`; Haiku 4.5 remains a legacy catalogue entry. Flat pricing was added at $0.10 input/$0.50 output per 1M tokens up to 100K; higher >100K prompt rates were recorded only because the schema has no prompt-size tiers.
- **Evidence:** SOURCE VERIFIED — Anthropic model/pricing evidence checked 2026-10-13; runtime inference NOT RUN in the offline lane.
- **Limits / compatibility:** Model context/output/vision/tool claims are vendor statements; live inference was untested.

### 2026-10-09 — OpenRouter Ling free-route retirement

- **Change:** OpenRouter made `inclusionai/ling-3.0-flash-sante` paid and removed its `:free` variant. Free-tier selections retargeted to `nvidia/nemotron-3.5-lightning:free`; the Junie GLM group moved to Ollama Cloud (`glm-5.3`/`glm-5.3-flash`); the retired `:free` allowlist key was removed.
- **Evidence:** SOURCE VERIFIED — upstream catalogue/price observation; no independent live receipt retained (current availability UNKNOWN).
- **Limits / compatibility:** Free-tier ids churn; names are not permanent availability guarantees.

### 2026-10-02 — Active gpt-6-sol consolidation

- **Change:** Active OpenAI orchestrator and council references moved from `gpt-6-sol` to `gpt-6.1-sol`; `gpt-6-astra` remained a distinct fallback and council beta. Obsolete `gpt-6-sol` entries were removed from the OpenAI allowlist and Junie groups; the provider still listed the model, so this was policy consolidation, not retirement.
- **Evidence:** SOURCE VERIFIED for repository changes; OWNER-REPORTED OpenCode Zen probes returned "Model access is disabled" for both Sol ids; direct OpenAI inference NOT RUN because `OPENAI_API_KEY` was absent.
- **Limits / compatibility:** Catalogue presence is not entitlement; active Zen fallbacks used `big-pickle` rather than either Sol id.

### 2026-10-02 — Provider-exact active model repair

- **Change:** The `pro` fixer moved from the unserved `ollama-cloud/deepseek-v4-pro` exact id (the dated `:0813` alias and local `:cloud` stub were not interchangeable) to `ollama-cloud/kimi-k2.7-code` with `ollama-cloud/deepseek-v4.1-flash` fallback. `muse-spark-1.3-contributor-free` succeeded on text and a harmless 256-pixel red-square image; contributor image-training risk was accepted only for the Zen-free observer. `mimo-v2.6-flash-free` answered text but its image path failed/timed out and stayed text-oriented. The cross-provider `free` preset kept Google as observer and removed the broken Zen image fallback.
- **Evidence:** OWNER-REPORTED for live catalogue, probe and test-request results; SOURCE VERIFIED for repository configuration. No independent trace retained. The original `:0813` test-request receipt is preserved in the [immutable 2026-10-02 record](https://github.com/randytarampi/dotfiles/blob/5d1b5e62278d33762adc7cb9a8dd607a5deab4ab/docs/model-updates.md#L323).
- **Limits / compatibility:** Contributor-tier screenshot exposure was not extended; local vision alternatives remain; metadata image flags do not establish working image inference.

### 2026-10-01 — gpt-5.6-terra retirement from OpenAI

- **Change:** `gpt-5.6-terra` was absent from OpenAI's live catalogue but remained served by OpenCode Zen. OpenAI-side references moved per upstream oh-my-opencode-slim v3.0.1 mapping (orchestrator/council β → `gpt-6-sol`; designer/council γ → `gpt-6-luna`), with allowlist entries adjusted.
- **Evidence:** SOURCE VERIFIED — upstream mapping and repository changes; the OpenAI live-catalogue absence is a historical observation recorded here, not an independently re-run check. Live inference outcome is **UNKNOWN** (no specific receipt).
- **Limits / compatibility:** Zen availability is separate from OpenAI; this historical mapping is not current role authority.

### 2026-09-30 — Wave 4 model registry update

- **Change:** Added `claude-sonnet-5-5`, `claude-opus-5-5`, `gpt-6-luna` and `gpt-6.1-sol` to provider registries and tier candidates; older generations remained as fallbacks.
- **Evidence:** SOURCE VERIFIED — models.dev and `opencode models --refresh`; direct provider probes NOT RUN (keys absent).
- **Limits / compatibility:** Catalogue membership only; no inference qualification.

### 2026-09-28 — OpenRouter Ling model retirement

- **Change:** OpenRouter retired `inclusionai/ling-3.0-flash-fin:free`; `inclusionai/ling-3.0-flash-sante:free` replaced it across the allowlist, Junie groups, CI OpenCode catalogue and free-tier surfaces. Role topology was preserved apart from the identifier.
- **Evidence:** SOURCE VERIFIED — upstream catalogue observation; no independent receipt retained.
- **Limits / compatibility:** The replacement later became paid on 2026-10-09.

### 2026-09-12 — Ollama Cloud and OpenAI catalogue refresh

- **Change:** Ollama Cloud removed retired `glm-5.1`; `deepseek-v4.1-flash` and `nemotron-3-super` remained active. OpenAI allowlist added `gpt-6-astra` (1.05M context/128K output per developer docs). `plus` council γ moved from `gpt-5.4` to `gpt-5.6-terra`; redundant `gpt-5.4-mini` entries were removed in several chains; `gpt-6-astra` became a plus/chatgpt-anthropic orchestrator/oracle fallback head. Dedup invariants (primary-not-in-own-chain, no-repeat-in-chain) were enforced in `scripts/verify-slim-invariants.py`. Local variants were calibrated per role; oMLX CacheSettings parity, unified local pool, voice LLM (`gpt-5.4-mini` → `gpt-5.6-luna`, STT `whisper-1`), redundant ollama-chatgpt-anthropic librarian fallback removal and KV-cache unification (`OLLAMA_KV_CACHE_TYPE`: `q8_0` 8-bit, `q4_0` 4-bit, `f16`/unset untouched) landed. Model selection moved to a merged pool: Codex/ACP local winners resolve from active engines, Junie gains per-model profiles, three consumers became registry-driven with N-engine discovery, and generators call `load_env()`. ACP `--local` examples later retired on 2026-11-02; standalone Codex local profiles and Junie local groups remain. oMLX integration commits `9108204` and `d37d124`; tier-alignment commits `d59ec3e`, `0d8510a` and `858cd39` added real `size_gb`, MLX parameter parsing, MoE inference from config/`A<n>B`, equivalent-model preference for oMLX, and Pi role-override bridging.
- **Evidence:** SOURCE VERIFIED for repository commits/config; OWNER-REPORTED / vendor pricing verified 2026-09-12: Pro $20/month with $60 credits and 3 concurrent requests, Max $100/month with $300 credits and 10 concurrent, peak pricing 12:00–18:00 UTC Mon–Fri. No independent inference receipt.
- **Limits / compatibility:** Prices and quotas are vendor observations, not account entitlement; local parity and selection require host tests. The historical `gpt-6-sol`/`gpt-6.1-sol` names were later superseded by the 2026-11-18 replacement. The original TurboQuant measurement (~80 GB for three MLX models at 256k versus the 107.5 GB ceiling; fp16 ~139 GB) is preserved in the [immutable 2026-09-12 record](https://github.com/randytarampi/dotfiles/blob/5d1b5e62278d33762adc7cb9a8dd607a5deab4ab/docs/model-updates.md#L271).

### 2026-09-01 — Anthropic/Ollama Cloud equivalence alignment

The original cost-tier alignment mapped Anthropic model families to Ollama Cloud ids (OpenCode convention, without the local proxy's `:cloud` suffix):

| Anthropic | Ollama Cloud | Use |
|-----------|--------------|-----|
| `claude-fable-5-1` | `kimi-k3` | Oracle |
| `claude-opus-5` | `glm-5.3` | Council |
| `claude-sonnet-5` | `glm-5.3-flash` | Former orchestrator; now `pro` designer |
| `claude-haiku-4.5` | `gemma4:31b` | Librarian, explorer, fixer |
| `claude-sonnet-4.6` | `deepseek-v4.1-flash` | Utility |

- **Change:** Historical cost-tier mapping; current role assignments are in `configs/opencode/oh-my-opencode-slim.json` and the generated reference. The Junie `ollama-cloud-glm` group selects GLM-5.4 with GLM-5.3-Flash as its faster exception; GLM-5.3 and GLM-5.3-Flash remain manual selections. Ergo and HY4 remain independent optional groups.
- **Evidence:** SOURCE VERIFIED — historical mapping record; no live account or inference receipt.
- **Limits / compatibility:** The table is historical context, not a selection or billing policy; provider catalogue membership is not entitlement or inference compatibility.
