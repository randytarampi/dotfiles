# ChatGPT Desktop and Codex CLI: custom inference qualification

**Current status (14 December 2026):** Standalone Codex CLI's LiteLLM route is owner-reported working ([#82](https://github.com/randytarampi/dotfiles/issues/82), closed). The owner reports that the installed `com.openai.codex` desktop app, version `26.1201.41126`, exposes two surfaces labelled **ChatGPT Work** and **Codex**, with LiteLLM Proxy models visible through the `[profiles.litellm]` configuration. This is version-specific, owner-reported model-picker/route evidence, not independent proof of an authenticated GUI task, denial tests or portability. That build exposes **no separate hosted Chat surface**. The Codex configuration does not redirect ordinary hosted ChatGPT web Chat or Work sessions. [#216](https://github.com/randytarampi/dotfiles/issues/216) remains open for its specific desktop qualification and rollback evidence.

## Separate the products and consumers

- **ChatGPT Desktop Chat:** repo does not have a supported setting to replace the hosted ChatGPT model endpoint with the local LiteLLM gateway. Do not edit application internals or install a blanket TLS proxy.
- **ChatGPT Work (in the inspected Codex-branded desktop app):** the owner observed a Work-labelled surface and selectable LiteLLM models on version `26.1201.41126`. This is not a general configuration path for hosted ChatGPT Work elsewhere, and the observation does not establish all GUI inference/denial cases.
- **Codex CLI:** supports `~/.codex/config.toml`, named profiles, provider base URLs and Responses wire API. The existing `configure-codex.py` provides a local `[model_providers.litellm]` only when the owner enables `DOTFILES_RUN_CODEX_SETUP=1` and `DOTFILES_USE_LITELLM_PROXY=1`.
- **Codex within the desktop app:** LiteLLM's documented path uses `~/.codex/config.toml` and a named LiteLLM provider/Responses alias. The owner observed the named provider and model picker on the installed build; effective GUI key delivery, a recorded selected-model task, error handling and rollback remain independently **UNQUALIFIED**. CLI success does not prove GUI success; see [#216](https://github.com/randytarampi/dotfiles/issues/216).

## Standalone Codex CLI opt-in qualification

1. Set **all three gates**: `DOTFILES_RUN_CODEX_SETUP=1`,
    `DOTFILES_USE_LITELLM_PROXY=1`, and `DOTFILES_RUN_LITELLM_SETUP=1`.
    The third gate is required for the managed shell export of the private
    `codex.key`. Alternatively, provide `LITELLM_CODEX_KEY` explicitly in the
    launched Codex process after verifying the key's identity and scope.
    Provide a dedicated, valid `LITELLM_CODEX_KEY` through the existing
    private, owner-controlled
    provisioning procedure. Do not create or rotate the key in this PR.
2. Set `DOTFILES_CODEX_LITELLM_MODEL` to an **exact served** gateway alias
    that accepts `/v1/responses`, e.g. a verified alias of the form
    `openrouter/vendor/model:free`. This example is syntax, not a claim
    that a particular route is present, free or Responses-compatible.
3. Generate config with `scripts/configure-codex.py --dry-run`, inspect
    `~/.codex/config.toml` for an unmanaged-collision refusal, and only
    then approve a normal run. The profile is omitted when the model is
    unspecified; the provider and user-owned root default are separate.
4. Test in an explicitly bounded terminal session:

    ```sh
    codex --profile litellm
    ```

    Inspect `codex --help` for the installed version's exact syntax.
    Record selected model, actual `/v1/responses` request, streaming,
    tool calls, cost/usage and gateway receipt. Preserve the direct
    OpenAI default and test switch-back.
5. Test Codex inside **ChatGPT Desktop** independently ([#216](https://github.com/randytarampi/dotfiles/issues/216)). Inspect effective
    app version, selected model/provider and requests. If it does not
    honour the CLI profile, record UNSUPPORTED or UNKNOWN, not a fabricated
    desktop launcher or inference override.

## P0 ChatGPT Desktop Codex-panel acceptance ledger (#216)

**Current claim:** Codex CLI is owner-reported working with LiteLLM. That does not establish the **Codex panel inside ChatGPT Desktop** uses a custom profile; ordinary ChatGPT Chat and Work remain separate hosted consumers. [LiteLLM's desktop Codex guide](https://docs.litellm.ai/docs/proxy/client_setup/codex_chatgpt_desktop) documents the shared ~/.codex/config.toml and warns that GUI apps may not inherit shell-exported virtual keys. It illustrates the private ~/.codex/.env path; this repo has not qualified a managed owner-preserving delivery for that file.

### Read-only checks before any owner-approved GUI change

1. Record exact ChatGPT Desktop and Codex versions. Use the app's available **Settings → Agent configuration** controls (if present), or inspect the user-owned `~/.codex/config.toml` read-only. The **Codex IDE extension** documents a separate **Codex Settings → Open config.toml** menu; do not assume that menu exists in ChatGPT Desktop. Inspect identifiers without copying secrets. Do not change the root model or provider merely because a named profile exists.
2. Inspect the current managed model_providers.litellm block, wire_api=responses, exact served alias and profiles.litellm. The CLI and GUI may disagree on what a named profile means; compare selected effective settings rather than generated text alone.
3. Inspect **only presence, ownership and restrictive mode** of the dedicated key in the runtime GUI environment; do not print the value, write a new ~/.codex/.env automatically or assume a shell export reaches the Desktop app.
4. With explicit owner consent, select the gateway model inside the Codex panel and run a harmless read-only task that actually issues a Responses request. Capture a redacted LiteLLM virtual-key request receipt, streaming result and tool handling. If the GUI can't select the profile, record UNKNOWN/UNSUPPORTED; do not force the root default as a workaround.
5. Exercise unavailable gateway, denied credential and unsupported model; verify no undocumented direct or paid fallback. Restore hosted mode without modifying Chat, Work, account/subscription settings, local history or Codex CLI defaults.

| Consumer | Evidence needed | Status as of 2026-11-07 |
|---|---|---|
| Codex CLI | Owner's working LiteLLM experience; not repeated | OWNER-REPORTED |
| Codex in ChatGPT Desktop | GUI-selected model, Responses/tool request and scoped gateway receipt | UNKNOWN |
| Ordinary ChatGPT Chat | No supported custom inference endpoint through Codex config | NOT ROUTABLE BY THIS PROFILE |
| ChatGPT Work | No supported custom inference endpoint through Codex config | NOT ROUTABLE BY THIS PROFILE |

**Handoff:** keep existing model registry and dedicated credential; no new Desktop-only provider catalogue, TLS interception, public gateway listener or app internals edits. Current claim remains restricted to source/profile readiness until the owner submits a versioned GUI receipt. Separate the successful desktop task from account and privacy boundary testing.

## Negative matrix

- Missing/unsafe/rotated key; missing gateway, invalid exact model alias; `/v1/responses` unsupported; malformed/unmanaged `config.toml` collision; gate-off mode; hosted/default mode unaffected; no hidden billed fallback; no shell/GitHub credentials accidentally written into Codex config.
- Existing model-specific `model_reasoning_effort`, marketplace, plugin, desktop settings, MCP and other user-owned sections must survive. Run generation twice and compare bytes/permissions.
- For each surface, record VERIFIED / OWNER-REPORTED / NOT RUN / UNKNOWN / UNSUPPORTED and a concrete provider/model/gateway receipt. No ChatGPT app internal files or private settings should be modified.

## Reviewer handoff

Run `pytest -q scripts/lib/tests/test_configure_codex.py`, `make check-env-coverage`, `make verify`, then inspect exact-head GitHub CI. The owner reports the installed Codex CLI gateway route working (2026-11-07, not independently replayed); recheck the CLI only after a relevant change or regression. A static TOML profile still does not qualify the desktop GUI; #216 is the independent acceptance task.

**Upgrade:** without an explicit model, this change retires an older managed `[profiles.litellm]` and emits a warning. If you depend on the existing profile, set `DOTFILES_CODEX_LITELLM_MODEL` to its still-served alias before regeneration. Review the private config backup before rollback.

**Rollback:** unset `DOTFILES_CODEX_LITELLM_MODEL` and regenerate the marked profile with an approved backup. Never delete private Codex configuration, tokens, history or existing sessions automatically.

**Attribution:** Original ChatGPT (GPT-6) drafting, 2026-11-03. No actual ChatGPT Desktop operation, Codex CLI inference or owner credentials were exercised **by that drafting session**. The subsequent owner-reported Codex CLI success on 2026-11-07 is recorded above; Desktop remains unverified.

## 2026-11-09 receipts (issue #216 route state)

**#216 remains OPEN.** The owner reports that the ChatGPT Desktop Codex panel displays entries from its **static generated catalogue**. Displaying an entry is not proof that the LiteLLM gateway serves its slug or that a GUI task selected it. Separate authenticated **gateway-wire** receipts on `POST /v1/responses` with the dedicated `codex.key` returned `status=completed` for `gemma4:12b-mxfp8` and `ollama/glm-5.3-flash:cloud`; these do not establish GUI inference or tool-call acceptance. **Confirmed catalogue drift:** panel slugs `glm-5.3-flash:cloud`, `kimi-k3:cloud` and `qwen3.8:27b-mlx` disagree with served IDs `ollama/glm-5.3-flash:cloud`, `ollama/kimi-k3:cloud` and `Qwen3.8-27B-4bit`. Hosted ChatGPT-plan models such as `gpt-6-astra`/`gpt-5.6-*` are not gateway routes. The owner observed 400 failures for misnamed slugs. Next engineering slice: correct the existing catalogue generator to emit exact served IDs **without rewriting owner-selected settings**, add denial/absence tests, then obtain one actual owner-operated Codex-panel task and missing-key/offline-gateway case. Ordinary Chat and Work remain hosted and unaffected.


## 2026-11-12: repository-owned Codex catalogue generator — #216 first slice

**Correction to the earlier "existing catalogue generator" assumption:** the host's `~/.codex/ollama-launch-models.json` is **not generated by this repository**; it is owned by the Ollama/Codex launch integration. This source slice creates a separate, opt-in repo-owned producer. Do not hand-edit its original slugs or overwrite Ollama's launch files.

Run `scripts/generate-codex-catalogue.py` with **explicit exact LiteLLM-served IDs** and a deliberately selected context budget. The tool makes a **read-only, loopback-only** authenticated `GET http://127.0.0.1:4000/v1/models`, loading `~/.local/share/litellm/clients/codex.key` in-process from a private owner-owned file. It prints no key or full model-inventory payload. Model IDs must match the actual `data[].id` string exactly; no automatic `ollama/` stripping or Qwen slug transformation. A served alias is a **picker candidate**, not proof of `/v1/responses`, tool support, cost or Desktop acceptance.

Example (these are historical gateway-wire IDs, **re-verify against the current served list**):

```sh
python3 scripts/generate-codex-catalogue.py \
  --model 'ollama/glm-5.3-flash:cloud' \
  --model 'Qwen3.8-27B-4bit' \
  --context-window 65536 --dry-run
```

With explicit owner permission, `DOTFILES_RUN_CODEX_SETUP=1 DOTFILES_USE_LITELLM_PROXY=1` and `--apply`, write only `~/.codex/dotfiles-litellm-models.json` (0600). Same bytes are idempotent; different content requires explicit `--replace --apply` and creates a private unique backup first. Unmanaged, symlinked, group-readable or foreign-owned files are refused. The script does not modify `config.toml`, existing native/Ollama catalogues, the root provider, GUI settings, key files or hosted login. It does not run automatically during deployment.

**Next consumer PR (separate, after exact installed schema validation):** wire this output into an *opt-in* Codex LiteLLM profile or explicitly owner-selected ChatGPT Desktop Codex route. Confirm which `model_catalog_json` scopes the installed version honours before changing any TOML. Do not set a global `model_catalog_json` by default: upstream Ollama/Codex integration and Codex issue reports document a risk of replacing the native ChatGPT model picker. Preserve native hosted models, restored profiles, and Ollama-managed launch sessions. Qualify the generated entries using actual `/v1/responses` tool/stream tasks, provider and billing scope; then test the Desktop picker and a harmless GUI Codex task independently. Do not claim an inference-success guarantee from a `/v1/models` entry.

**Evidence:** repo-owned producer, strict ID/ownership/loopback tests and exact-head CI are source checks; installed Codex Desktop GUI, protocol compatibility, supervised process credentials and runtime model availability remain **NOT RUN** until the owner-authorized validation pass. Implementation and review: ChatGPT (GPT-6). No host-owned state was changed during PR construction.

## 2026-11-14: opt-in launch-hosted rows in the Codex catalogue

The owner reports that the installed Ollama launch integration publishes `~/.codex/ollama-launch-models.json` containing rows with `supported_in_api: false` for app-hosted ChatGPT models. These are **not** LiteLLM models and must not be represented as paid-free gateway routes. Conversely, `supported_in_api: true` launch entries are not automatically qualified for the scoped LiteLLM key; continue selecting gateway entries using exact `GET /v1/models` IDs and an explicitly chosen context budget.

For an *owner-approved*, local catalogue update, `scripts/generate-codex-catalogue.py --include-launch-hosted ~/.codex/ollama-launch-models.json` can append the existing launch catalogue's explicitly false-hosted rows **without adding provider routing information**. The file must be owner-controlled, non-symlinked, regular, within 1 MiB and not group/world-writable; imported rows must have safe, unique IDs, a display name and **exact** `supported_in_api: false`, with no explicit provider or API credential/endpoint fields. Overlap with gateway entries and more than 40 combined entries refuse the entire operation. The original launcher-owned catalogue remains untouched. The CLI flag is opt-in; omitting it preserves the previous gateway-only result. The existing two setup gates, private managed catalogue, `--apply`/`--replace` and backup rules still apply. Preview does not install or switch an active Desktop profile.

**Evidence boundary:** the team reports that a 35-row local catalogue (28 qualified gateway candidates + seven app-hosted entries) was written and Desktop relaunched; this is owner/team-reported, not independently exercised by this reviewer. A launcher-produced `supported_in_api: false` marker is not proof that a particular installed ChatGPT build will accept or execute that row as hosted; only an actual GUI task and a model-picker/credential negative check establish it. The `model_catalog_json` file is a Codex/Work panel consumer, **not** a supported way to redirect ordinary ChatGPT Chat through LiteLLM. Do not claim that hosted rows use the scoped gateway key or share its spend policy.

**Switching and rollback:** `omlx launch codex_app` or Ollama launch can rewrite the root `model_provider`, `model` and `model_catalog_json` values; a well-formed generated file does not automatically restore them. First save the existing root `config.toml` and selected model list privately, then opt into the intended provider and restore that backup if the GUI does not route as expected. Do not hand-edit or delete launch-managed files. Keep [#216](https://github.com/randytarampi/dotfiles/issues/216) open until the real provider/key attribution, unsupported model, gateway-offline and hosted-profile preservation tests are recorded.


## 2026-11-15: gated Codex v2 sidecars and Desktop mode limitations

The owner reports an installed Codex/ChatGPT Desktop 26.1111-family build that rejects the old in-root `[profiles.<name>]` selector/table layout and accepts named sidecar profiles at `~/.codex/<name>.config.toml`. Opt in only when that consumer is confirmed: set `DOTFILES_CODEX_PROFILES_V2=1` together with the existing Codex configuration gate. The default remains `0` and preserves the legacy generation path for other builds. With the v2 gate on, `scripts/configure-codex.py` removes **only** its marked legacy profile block and generates managed sidecars (`meridian`, `ollama-cloud`, `copilot`, `local`, and `litellm` only with an explicitly qualified model/provider). This operation does not choose a root provider, change the owner's root `model`/`model_provider`/`model_catalog_json`, or rewrite launcher-managed catalogues. Each sidecar must contain **top-level TOML** (`model`, `model_provider`, etc.), not a nested `[profiles.<name>]` table; this is a consumer schema requirement for Codex 0.134.0+. If an unowned legacy root `profile` selector or `[profiles.*]` table remains, v2 generation refuses before writing and requires a separate owner-approved manual migration; it never discards those entries to make a status check green. Keep private backups of `config.toml` and the original sidecars before owner-approved deployment.

Sidecar ownership is recorded in the owner-private `~/.codex/.dotfiles-codex-profiles.json`, schema 1, with the SHA-256 of each generated sidecar. A matching manifest entry and file digest permit re-generation or stale removal with a private backup; missing, modified, insecure, symlinked or foreign-owned sidecars refuse. The manifest is written **last** after successful file operations, and neither a matching filename nor a generated header is ownership proof. The generator preflights all candidate and stale profile paths *before* editing the root file, and compares the newly requested sidecars with recorded digests to detect changed desired models. A partial disk failure can leave a privately backed-up sidecar updated while the old manifest remains; this intentionally fails closed on the next run. Use the private backup and ownership manifest to recover with explicit consent rather than deleting or taking over the file.

**Owner-reported acceptance:** four/five v2 sidecars and a digest manifest were adopted on the local host, the root settings survived, and Codex/Work model selections completed. Those reports do not independently prove arbitrary host portability, a clean rollback, wrong-key denial, offline-gateway refusal or stable operation after Ollama/oMLX launch modes rewrite root Codex settings. [Issue #216](https://github.com/randytarampi/dotfiles/issues/216) remains open until versioned, separately attributed consumer and negative-case receipts are recorded.

**Observed Chat surface boundary, not a licensed workaround:** the owner reports that this installed Desktop build hides ordinary Chat while a custom root provider is selected; launching a hosted-default integration restores the hosted Chat view. An experimental direct OpenAI OAuth JWT to LiteLLM returned 401, and enabling LiteLLM's JWT feature reportedly required an Enterprise licence on a throwaway instance. A licence would at most change LiteLLM's token-validation capability, **not** prove the Desktop can show Chat and route its hosted default chain under a third-party root or authorise forwarding OpenAI account tokens. Do not purchase a licence for this speculative workaround, intercept ChatGPT authentication, or configure a new JWT trust path on the live gateway without an independently supported client design, security review, consent and owner acceptance. Revisit when an installed vendor release explicitly supports coexistence.



## 2026-12-15: catalogue-drift 400 receipt and negative-case record (#216)

**Observed failure.** Three `2026-12-08` Codex rollouts (`01a254aa…`, `01a254ac…`, `01a254ae…`, CLI `0.174.0`, originator `IntelliJ Air`) ran with `model_provider = "litellm"` and requested `openai/gpt-6-astra` on every turn. First turn returned `400 /responses: Invalid model name passed in model=gpt-6-astra`. Reproduced against the live gateway with the scoped `codex.key`; `openai/gpt-6.2-astra` and `ollama-cloud/deepseek-v4.1-flash` returned `200 completed` on `POST /v1/responses` with list input. This is LiteLLM rejecting an unknown alias, not a credential, plan or GUI-transport failure.

**Catalogue condition.** The installed `~/.codex/dotfiles-litellm-models.json` was generated 2026-11-14 and never refreshed. Of its 28 gateway rows, nine were no longer served (`openai/gpt-6-astra`, `openai/gpt-6.1-sol`, `github-copilot/gpt-4o`, six local-omlx rows); seven hosted-only rows shared the picker; 40 currently served ids were absent, including `openai/gpt-6.2-astra`. Choosing a bare hosted row (`gpt-5.6-sol`, `gpt-5.6-terra`, `gpt-5.6-luna`, `gpt-5.5`) under the gateway root produced the same 400, which is why non-Astra models appeared to fail too.

**Correction in this change.** `generate-codex-catalogue.py` now records `generated_at`/`served_digest`, supports `--verify`, and refuses hosted-only rows for a gateway-routed root. `configure-codex.py` repairs only an unserved gateway root (or applies an explicit `DOTFILES_CODEX_ROOT_MODEL`), leaving served owner selections untouched. `check-model-drift.py` audits the Codex root, managed sidecars and managed catalogue next to OpenCode, Pi and Junie. Root default was restored to `ollama-cloud/deepseek-v4.1-flash`.

**#216 stays OPEN.** This supplies the invalid-alias negative receipt and the catalogue-drift correction; GUI key inheritance, streaming/tool acceptance, rollback and offline-gateway cases remain unqualified.
