# Optional inference providers

This opt-in integration covers GroqCloud, Mistral Studio, Cloudflare **Workers AI** (not Cloudflare AI Gateway), and NVIDIA-hosted NIM. It does not guarantee zero-cost entitlement, tool support, latency or production rights. Model entries are **candidate identities**, not measured inference success.

## Hosted catalogue review versus runtime qualification

The weekly WOOFBOT candidate report is intentionally **not** an automatic free-pool enrolment path. It observes only OpenCode Console today and labels Groq, Mistral, Cloudflare and NVIDIA NIM (among other configured providers) `not_assessed`; no optional provider keys are copied to the collector. The general `free` preset uses the separate dynamic, account-scoped evidence resolver from #119. A future provider-specific collector needs a bounded, authenticated listing, exact model IDs, cost and entitlement evidence and a private, reviewed credential boundary before it can be shown as observed. Even then, catalogues only nominate review candidates; provider terms, tool/image acceptance and strict-free request-time admission remain separate owner checks. #87 and #211 closed on bounded policy and STT-probe scopes, not universal enforcement; see [strict-free-admission.md](strict-free-admission.md).

## Configure accounts and credentials

Place the selected credentials in private environment configuration (never commit values or paste them into review comments). Names are documented in `dot_dotfiles/shell/.env.example`. Use:

| Provider | Secret names | Model examples | Direct API |
|---|---|---|---|
| Groq | `GROQ_API_KEY` | `openai/gpt-oss-120b`, `openai/gpt-oss-20b` | `https://api.groq.com/openai/v1` |
| Mistral | `MISTRAL_API_KEY` | `mistral-small-latest`, `mistral-large-4` (global/EU; US withholds Large 4); previews `mistral-5-0-flash`, `mistral-5-0-nano` are opt-in nonstandard-policy models | `https://api.mistral.ai/v1` |
| Cloudflare | `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID` | `@cf/meta/llama-3.1-8b-instruct-fp8` | `https://api.cloudflare.com/client/v4/accounts/<account-id>/ai/v1` |
| NVIDIA NIM | `NVIDIA_NIM_API_KEY` | `openai/gpt-oss-20b`, `deepseek-ai/deepseek-v4-flash` | `https://integrate.api.nvidia.com/v1` |

The Cloudflare account ID must be exactly 32 hexadecimal digits. The endpoint host is constant; arbitrary URL overrides are not accepted. For NVIDIA Build, the free hosted API is intended for permitted development/testing. The unattended review workflow does not enable it unless `allow_nvidia_review: true` is explicitly set and its permitted-use terms are independently accepted.

Set a comma-separated list of provider *names*:

```dotenv
DOTFILES_OPTIONAL_INFERENCE_PROVIDERS='groq,mistral,cloudflare,nvidia-nim'
```

Omitting the setting (the default) enables no optional provider on unrelated presets; first-class `mistral`/`ollama-mistral`/`pro`/`max` presets include their Mistral direct route when `MISTRAL_API_KEY` is present. Other optional providers require their name in this selector, and explicit selection exposes only that route, preserving strict-free and manual-egress boundaries. Gateway proxy generation consumes the shared LiteLLM catalogue without a preset argument, so it requires explicit `DOTFILES_OPTIONAL_INFERENCE_PROVIDERS=mistral` (plus `MISTRAL_API_KEY`) together with `DOTFILES_LITELLM_CATALOGUE_SCOPE=full`; the default `free` scope does not silently expose Mistral or widen its egress. An unrecognised name or duplicate is an error; a missing provider key omits only that provider. For example, select `groq` when Cloudflare and NVIDIA have not been set up. Never put real values in `.env.example`. Mistral region note: Large 4 (`mistral-large-4` / alias `mistral-large-4-0`) is available on global and EU but withheld on US, so US exposes only `mistral-small-latest`; the `mistral`/`ollama-mistral`/`pro`/`max` presets reject US until a region-specific map exists.

### Nonstandard data-policy models and preview opt-in

Allowlist entries may declare `"data_policy": "nonstandard"` plus optional `"replaces"` and `"variant_map"` metadata. Nonstandard models are omitted by `provider_models()` by default. Enable them for one generation with `--allow-nonstandard-data-policy-models` on the OpenCode, OpenCode tier, Pi, LiteLLM, JetBrains/project generators, or with the provider-agnostic environment variable `DOTFILES_ALLOW_NONSTANDARD_DATA_POLICY_MODELS=1` (CLI sets this env for child generators). This is not Mistral-specific: any provider allowlist can mark a model with a policy class, and future classes map through `DATA_POLICY_ENV_FLAGS` in `scripts/lib/provider_endpoints.py` and stay excluded until their flag is enabled. Consumers that honor the shared filter include OpenCode optional/core provider blocks and gateway inventory, Pi gateway inventory and role resolution, LiteLLM optional-provider aliases, and JetBrains shared-preset registry balancing; a new allowlist consumer must call the shared `provider_models`/`filter_allowlist_models` helper rather than reading a JSON allowlist directly.

For Mistral, `mistral-5-0-flash` and `mistral-5-0-nano` are nonstandard-policy preview models (global/EU only; US withholds them). When enabled and region-available, the generic policy rebalancer replaces `mistral-large-4` with `mistral-5-0-flash` and `mistral-small-latest` with `mistral-5-0-nano` in `pro` and `max` role/council/fallback entries (mapping the unsupported `medium` explorer variant to `high` for Flash); with the flag off, generated presets/providers contain only the standard models. Future policy-gated entries follow the same metadata path without preset-specific code. In gateway mode this flag only controls which model aliases enter the catalogue; explicit `DOTFILES_OPTIONAL_INFERENCE_PROVIDERS=mistral` and `DOTFILES_LITELLM_CATALOGUE_SCOPE=full` remain required.

## Direct and LiteLLM modes

- **Direct** (`DOTFILES_USE_LITELLM_PROXY=0`): the selected, credentialed models are available in generated OpenCode and Pi providers. Junie model groups use their own supported OpenAI-completion endpoints.
- **Gateway** (`DOTFILES_USE_LITELLM_PROXY=1`): consumers use their separate LiteLLM client keys. The four provider alias families are published only when `DOTFILES_LITELLM_CATALOGUE_SCOPE=full` and the provider is selected and credentialed; they are never inferred to be free merely from the key. In the default `free` catalogue scope they remain withheld, since account entitlement and zero-charge status have not been verified.
- An unavailable gateway must **not** silently turn into direct provider calls. Gateway aliases have the form `litellm/groq/openai/gpt-oss-120b`, `litellm/mistral/mistral-small-latest`, `litellm/cloudflare/@cf/meta/llama-3.1-8b-instruct-fp8` or `litellm/nvidia-nim/openai/gpt-oss-20b`.
- New providers are opt-in **full-scope/evaluation candidates**, not automatically admitted to the strict-free `free` or Zen-only presets. Promotion to those fallback chains requires source-bound recurring zero-charge entitlement, verified tool/image calls and evidence expiry. Preserve the existing fail-closed dynamic-free policy.

## OpenCode GitHub review action

The reusable `.github/workflows/agentic-review.yml` accepts the trusted `workflow_call` input `inference_provider`: `free` (default), `opencode`, `groq`, `mistral`, `cloudflare`, or `nvidia-nim`. Maintainer-authorized `/opencode --pool=mistral`, `/opencode --pool=groq`, `/opencode --pool=cloudflare`, `/opencode --pool=nim` or `/opencode --pool=opencode` select an OpenCode inference pool without notifying GitHub user accounts. `/opencode` uses the `free` pool, whose configuration-time preference is Mistral, Cloudflare, Groq, then the existing OpenCode Big Pickle. A provider joins the default `free` pool when the corresponding GitHub Actions API-key secret is nonempty (Cloudflare also needs a valid `CLOUDFLARE_ACCOUNT_ID` repository variable). There are no separate `REVIEW_FREE_*` approval variables. When none of the candidate provider keys are available, the default remains Big Pickle. NIM is never automatically eligible.

**Cost risk:** `free` is the name of the review model pool, not proof that all selected providers/models are zero-cost for the configured accounts. A present key may permit billable inference and consumption beyond free quotas. Provider entitlements and billing must be checked by the account owner before enabling the key for unattended reviews. Requests specifying `--pool=<provider>` choose that provider directly, and may also be billable; treat explicit selection as an owner action. This is **not** positive proof of zero-charge entitlement; the multi-deployment route uses LiteLLM native retry/failover when at least two eligible deployments are available. NVIDIA is excluded from the automatic pool. Multiple conflicting selectors are rejected. The trusted-ref must be refreshed before new commands go live. The GitHub repository or organisation holding the caller workflow must provide the corresponding optional secrets in addition to the existing review secrets. The Cloudflare account identifier belongs in Actions **variable** `CLOUDFLARE_ACCOUNT_ID`, not a secret. NVIDIA's `--pool=nim` option also requires explicit trusted `allow_nvidia_review: true` approval and is not enabled by the dispatcher. Do not inject them into untrusted PR files.

The official OpenCode GitHub App disables project-level OpenCode config and plugins on the untrusted PR checkout so the trusted read-only plan settings cannot be overridden by PR-owned code. The reviewer can still read the source.

The official OpenCode GitHub App still publishes with OIDC, using its read-only `plan` agent, trusted-ref assets, and no-push guard. A missing selected credential uses the previous `opencode/big-pickle` model. Invalid trusted input or a malformed Cloudflare account ID fails closed.

**Hosted GitHub runners cannot reach the workstation's loopback LiteLLM** without separately approved network/service deployment. The review job uses direct providers only; it does **not** automatically load your local Slim preset. With at least two eligible `free` deployments, the workflow starts a runner-local loopback LiteLLM proxy (pinned to 1.102.1) and presents the `review-free` model group to the OpenCode action. The proxy uses native LiteLLM ordered deployments, retries and cooldowns for 429 failover; the actual hosted route still needs a controlled integration probe. An explicit provider selection or a single eligible deployment has **no cross-provider fallback**.

## Fallback and 429 boundaries

The upstream Slim plugin implements `fallback.enabled`, host retry-hook model switching on v2, and separate foreground/background behaviour. LiteLLM also has its own retry/fallback capabilities. This change adds **no new 429 retry implementation**. Confirm the chosen actual consumer has a working error-to-next-model path; merely listing several models in a provider catalogue does not create it. A default GitHub review still runs one model per review request; an exhausted 429 can fail that job.

Do not deliberately create a paid fallback from `free`. For the existing Zen-only preset, do not add third-party provider routes.

## Validation, recovery, and owner checks

Run targeted provider/alias tests, `make check-slim-invariants`, `make check-env-coverage`, `make check-hashes`, `make check-ci-assets`, `make check-actionlint`, then `make verify`. Run configuration generation twice for credential-present and credential-absent cases; confirm user-owned files remain intact.

After provisioning credentials, verify an actual chat + tool call per provider in direct mode and through a scoped LiteLLM virtual key, plus Junie/Pi/OpenCode consumption. Verify modality before assigning an image-observer role, and inspect account rate-limit/billing dashboards. Confirm a genuine GitHub review publication from the official App before switching away from Big Pickle by default.

For rollback, unset `DOTFILES_OPTIONAL_INFERENCE_PROVIDERS` (or remove one name), regenerate with normal setup/deploy gates, and restore the trusted review `inference_provider` value to `opencode`. Do not delete or overwrite credential stores, existing client virtual keys or user-owned profiles.

## References

- [GroqCloud](https://console.groq.com/docs/overview)
- [Mistral Studio](https://docs.mistral.ai/)
- [Workers AI OpenAI compatibility](https://developers.cloudflare.com/workers-ai/configuration/open-ai-compatibility/)
- [Workers AI pricing](https://developers.cloudflare.com/workers-ai/platform/pricing/)
- [NVIDIA hosted NIM](https://build.nvidia.com/explore)
- [Slim fallback configuration](https://github.com/alvinunreal/oh-my-opencode-slim/blob/master/docs/configuration.md)

## Model-pool strategy (deliberately deferred)

A fully verified default `free` pool remains an extension after credentialed tool-call, licensing, cost and independent-rate-limit evidence for each account/model. The action currently has one primary `with.model`, not the local Slim orchestrator/fallback engine. The default `free` pool builds an ordered list of eligible independent routes. With more than one deployment, it boots an ephemeral runner-local LiteLLM group, so fallback is handled by LiteLLM rather than custom code. Without enough deployments, it uses the single selected model directly or Big Pickle when none qualify. **A synthetic provider-429 test and a live review publication are required before claiming operational failover.** A catalogue of names does not provide an ordered runtime fallback chain for GitHub reviews. Future work should re-use the existing evidence-qualified dynamic-free registry or explicitly configure the host's supported fallback plugin, without silently enabling paid/development-only capacity. The fallback when no preferred provider is configured remains `opencode/big-pickle`.

### Hosted pool operations

The ephemeral LiteLLM proxy binds **only** `127.0.0.1:4907` and uses a random, masked, job-scoped master key. Its generated JSON/YAML config contains only `os.environ/` credential references (not raw secrets); service output stays in runner-local temporary files and the proxy process is stopped after the native OpenCode action. Provider keys are used only on credentialed routes selected by the workflow. An absent, failed, or unready proxy fails closed; it does not fall back to unexpected charged providers. The pool uses LiteLLM 1.102.1's native `router_settings` with ranked deployments and cooldowns; avoid claiming zero-charge capacity without owner verification of the account entitlement.
