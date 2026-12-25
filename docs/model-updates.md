# Model and Tier Updates

> One-page checklist for coordinated model, provider, and tier changes.

Use this playbook when adding or changing models, switching tiers, or updating provider configuration. Keep the source JSON, tier behavior, documentation, and generated configuration aligned.

## 25 December 2026: cloud generation refresh and alias-first local fallback

**Cloud catalogue and seats.** OpenAI's `gpt-6.3-astra` and Anthropic's `claude-opus-5-6` / `claude-sonnet-5-6` replace the previous generation in the same seats, following the documented refresh precedent. `gpt-6.3-astra` takes the `$30`/`$40` oracle seat, the `plus` oracle fallback and the council astra seats; `gpt-6.2-astra` remains a fallback/rollback id. Opus 5.6 takes the Anthropic council gamma/synthesizer, the `$40` orchestrator/designer and the `pro-plus-anthropic`/`anthropic` roles; Sonnet 5.6 takes the Anthropic-family orchestrator and designer seats. Opus 5.5, Sonnet 5.5 and the previous Astra remain available where the provider-diverse fallback invariant permits; elsewhere they are documented rollback ids. `claude-haiku-5-5` is unchanged because no 5.6 Haiku exists.

**Ollama Cloud.** The live `https://ollama.com/v1/models` catalogue adds `nemotron-3.5-super` and the Cloudflare `clef-2`/`clef` **decision** models. `clef-2` uses Ollama's System One `/v1/systemone` API (typed questions, probabilities, no generated text), so it is recognized by the specialized-name guard and documented, but deliberately excluded from the chat allowlist. It is never a Chat Completions seat, observer, council member or Junie group; adding it to the chat registry would expose an unrunnable model and trigger an invalid cloud pull. `minimax-m2.7` and `nemotron-3-nano:30b` appear in some models.dev snapshots but not in the live Ollama Cloud catalogue; they were not added.

**Local profile policy.** `local-quiet` is resource-first (smallest qualified model per category, one candidate) and `local-loud` is quality-first (MoE code-gen, dense reasoning, largest qualified vision). Both rank measured size, parameter count, MoE status and embedding length; no model-family names are preferred. A model that has not passed capability qualification never enters either ranking.

**Local refresh media probes.** `make local-refresh` now runs the media qualification probe before regeneration, so vision and hearing evidence is refreshed alongside tool/thinking capability evidence. A `realtime_voice=true` oMLX model is only an audio candidate until the acoustic probe passes; a failed probe removes it from the hearing bucket. Open WebUI service apply remains explicit because it mutates a live service.

**Local override anchors.** A servable local role override now anchors every category it can serve in its local preset by default, so pinning `observer=omlx/qwen4` also makes Qwen4 the code-gen/reasoning/lightweight/vision winner rather than loading Qwen4 alongside smaller profile winners. Explicit category overrides are protected. The expansion is logged, and `DOTFILES_REUSE_LOCAL_OVERRIDES=0` restores strict role scoping. This intentionally lets a large pinned model override the quiet profile's resource preference.

**Local discovery observability.** OpenCode and Pi emit one `Local discovery report` per local generation, containing `classified`, `roles`, `role_overrides`, `fallback_chains`, `candidate_pools` and a `services` section. The services section covers audio-input chat candidates, speech services (`stt`/`tts`/`sts`), embeddings, rerankers and decision models. Speech lists are ranked candidates with the first entry selected by voice; LiteLLM suppresses a curated modality predecessor at the gateway. The anchor logic applies only to local preset role categories and does not change these service assignments.

**Local aliases and runtime fallback.** oMLX serves aliases (`qwen4`, `flint`, `embeddinggemma-2`, `cohere-transcribe`, `qwen3-tts`, `jina-reranker`, `lfm3-omni`, `d1-omni`, `mistral-5-nano`), and generated local configuration now names the served alias rather than the canonical checkpoint. A canonical name resolves through `/v1/models/status`'s `model_alias` or, when the status endpoint omits it, through oMLX's `~/.omlx/model_settings.json` `additional_aliases`; the discovery record keeps `canonical_model` for dedupe and diagnostics, and duplicate canonical/alias records collapse to the alias. Local modality preferences select `cohere-transcribe` over `qwen3-asr`, `qwen3-tts` over `qwen3-tts-12hz`, `jina-reranker` over `jina-reranker-v3`/`jina-reranker-v3.5-mlx`, and `embeddinggemma-2`; an exact served alias wins a preference tie against its canonical checkpoint, and the predecessor is suppressed from the gateway catalogue only while its replacement is actually served. Every `local*` preset materializes up to three best-first candidates per role into OMO-Slim's ordered `model` array (3.0.10+), so an unmounted external-drive model or a failed load advances to the next candidate. The LiteLLM chat catalogue publishes the oMLX checkpoint in place of an engine-equivalent Ollama entry; this is what lets the Ollama copy be removed without leaving a dead gateway alias. A single candidate keeps the plain string; council seats stay single-model for diversity. An explicit local role override is a hint: canonical names promote through their alias, and an unservable name is logged and skipped so the ranked category winner remains primary. A servable local override is also an anchor by default (see above).

**Open WebUI embedding.** The managed embedding route prefers `omlx/embeddinggemma-2` through the gateway, then a direct oMLX OpenAI-compatible route, and keeps the Ollama `embeddinggemma-2:740m-mxfp8` collection only as an explicit fallback when oMLX is absent or the alias is not served. The direct route may be keyless (oMLX no-key mode); the gateway route still requires its scoped LiteLLM key. The 768-dimension representation is enforced from measured evidence, so an engine switch still needs the frozen acknowledgement and a re-embed where the store's representation changes.

**Model directories (policy only).** No model was moved and no `HF_HOME`/`HF_HUB_CACHE` value was added. oMLX keeps ordered `model_dirs` (`~/.omlx/models`, then external volumes), which is what makes a docked model usable and an undocked one absent. Tools that download from Hugging Face can share one cache root in a future change; Ollama's content-addressed blobs are not reusable by other tools, and other tools' files are not directly importable without a create step. See [omlx.md](omlx.md#model-directories-and-the-shared-store-policy).

**Paseo and Open WebUI speech consistency.** Both consumers now select the same curated gateway aliases: `cohere-transcribe` for STT and `qwen3-tts` for TTS. Paseo's persisted `features.dictation.stt`, `features.voiceMode.stt` and `features.voiceMode.tts` outrank environment variables, so a stale persisted route used to keep the previous canonical Qwen models even after oMLX renamed its alias. `configure-paseo-voice.py` now ranks candidates by the shared modality preference, probes with `DOTFILES_PASEO_PROBE_TIMEOUT` (default 120 s, because local TTS can take tens of seconds), and replaces only a header-managed private adapter after writing a 0600 `.bak`; user-owned adapter content is still refused. Open WebUI's audio projection receives the same order and the same explicit probe allowance (`DOTFILES_SPEECH_PROBE_TIMEOUT`). The `services.tts` report therefore lists `omlx/qwen3-tts` first instead of alphabetically listing `chatterbox`. This is configuration and local probe evidence, not a claim of installed-client playback.

**Acceptance.** Catalogue membership is not inference. The owner must still verify actual tool/image/tool-call behaviour, rate limits, spend and latency on the installed OpenCode/Junie/Pi/LiteLLM clients, then regenerate twice and confirm byte-identical output. Focused checks: `PYTHONPATH=scripts/lib pytest scripts/lib/tests -q`, `make check-slim-invariants`, `make check-model-drift`, `make check-hashes`, and one integrated `make verify`. The generated-config audit must show alias ids and chains, and no `embeddinggemma-2:740m-mxfp8`, `lfm3-omni:2b-mxfp8`, `d1-omni:2b-mxfp8` or `strands-decider` reference outside historical docs/tests before those Ollama models are removed.

Open WebUI's engine switch is the one owner-gated step: the managed embedding route can move to `omlx/embeddinggemma-2` only after the served width is measured with `configure-openwebui.py --probe-routes` and the acknowledgement in `~/.local/share/openwebui/data/managed-embedding.json` records the previous engine/model/width, `new_engine: "openai"`, `new_model: "omlx/embeddinggemma-2"`, `new_output_dims: 768` and `acknowledged_at`. Re-embed the store before acknowledging if its representation changes; until then the Ollama collection remains the explicit fallback and must not be removed. Rollback is restoring the previous `oh-my-opencode-slim.json`, allowlists, Junie groups, rates and generated client files; removing the local Ollama models is an owner action, not part of generation.

## 21 November 2026: private model-quality evidence producers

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

## 21 November 2026: shadow comparison and read-only mapping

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

## 13 November 2026: Inkling 2 Small — Ollama Cloud candidate

The curated Ollama Cloud catalogue now includes `inkling-2-small` ([Ollama model page](https://ollama.com/library/inkling-2-small)); the optional Junie `ollama-cloud-inkling` group selects the exact direct `https://ollama.com/v1` model ID. A local daemon's `inkling-2-small:cloud` stub is **not** the direct cloud wire ID. Junie can derive a `litellm-ollama-cloud-inkling` twin, but the generator must omit it unless the exact `ollama-cloud/inkling-2-small` alias appears in the authenticated LiteLLM catalogue. The group does not invent a `fasterModel`.

Ollama advertises image input, tool use, thinking and up to 1M tokens of context. Its published rates on 13 November 2026 are $0.30 input, $0.03 cached input and $1.00 output per million tokens ([pricing](https://ollama.com/pricing)); these are vendor rates, not account-specific entitlement or live inference evidence. The model remains **opt-in and paid**: no OMO-Slim primary, council, fallback, strict-free route, Pi default or other Junie group changes.

Other newly listed releases were reviewed but not indiscriminately copied into the cloud chat allowlist. `ripple-preview` and the 9B `mimo-v2.6` distillation are locally distributed candidates; specialized audio and decision models require a distinct consumer and protocol. Kimi K3.1 Pro, MiniMax M3.1 Flash, MiMo V2.6 Pro/Flash, Beam and Muse Spark Open are already curated. Local models should be evaluated through existing qualified Ollama/oMLX discovery rather than pinned into paid cloud routes from a generic library listing.

**Acceptance before use:** verify the exact model is visible to the owner's credential, run a harmless direct Junie task and a separate LiteLLM-twin task (only when the gateway advertises its alias), then exercise tool calls, image input, latency, accounting and error/fallback behaviour. Retain UNKNOWN status without those receipts. Roll back by removing the optional Junie group and allowlist entry, then regenerate using the normal owner-controlled deployment path without modifying private credentials or user-owned profiles.

## 6 November 2026: Kimi K3.1 Pro replacement (paid Ollama Cloud)

Ollama publishes `kimi-k3.1-pro` at https://ollama.com/library/kimi-k3.1-pro with a 1M-token context window, text/image input, tool calling and thinking. Published rates per million tokens are $2 input, $0.20 cached input and $10 output, versus Kimi K3 at $3, $0.30 and $15 respectively (https://ollama.com/pricing, 2026-11-06).

The direct Ollama Cloud ID is `kimi-k3.1-pro`; a local Ollama daemon's cloud stub may be `kimi-k3.1-pro:cloud` and is not interchangeable. Replace K3 in the `pro` oracle and council gamma and Junie's curated `ollama-cloud-kimi` primary. Keep K2.7 Code as the cheaper secondary. Retain K3 in the allowlist for manual rollback, never in strict-free fallbacks; subscription usage credits do not mean zero-charge inference.

Before promotion, verify authenticated model discovery and real tool calls from OpenCode's oracle/council, Junie primary/faster and its LiteLLM twin, with scoped credentials, latency, cost and user-config preservation. Public listing is not evidence of account-specific access. Runtime qualification remains UNKNOWN until owner-host tests are recorded.

## November 2026 model-refresh validation

The upstream `openai`, `$30`, and `$40` preset references are compared against `docs/presets/` in `alvinunreal/oh-my-opencode-slim`; this repository retains its own observer, librarian, three-seat council, credential and fallback contracts. The `$40` adaptation is deliberately named `omo-slim-forty-dollars`, with the requested spelling. No OpenAI or Anthropic consumer subscription implies API entitlement.

The static free-model entries introduced in November are *preferences only*: use the existing fresh-evidence resolver, exact upstream host, price provenance, tool/image capability and expiry checks. Do not interpret screenshots, model listings or HTTP 200 on `/models` as successful inference. An unqualified replacement must remain unavailable; never silently substitute paid or contributor-tier routes. Ollama Cloud MiMo and Kimi Junie groups likewise need authenticated primary and faster probes, including gateway twins.

Acceptance before promotion: `make check-slim-invariants`, targeted `PYTHONPATH=scripts/lib pytest scripts/lib/tests/test_model_refresh_contract.py -q`, `make check-model-drift`, `make check-hashes`, `make verify`, two idempotent generations, and installed OpenCode/Junie/Pi/LiteLLM inference with real client-scoped authentication. The exact wire model ID, endpoint, actual request protocol, tool/image support, spend and latency should be recorded for each changed primary and fallback; a catalogue `MATCH` alone remains insufficient. If the operator cannot perform host tests, report UNKNOWN and retain a draft PR.

Rollback: restore the previous registry/allowlist/group versions, regenerate through the normal gated `make deploy` path, and verify user-owned files remain intact. Do not mutate service secrets or delete the generated Junie manifest to force reconciliation.


## Optional inference provider onboarding — November 2026

Candidate provider families added: Groq, Mistral, Cloudflare Workers AI and NVIDIA NIM. These model IDs establish neither tool-call compatibility nor recurring free capacity. The default cross-provider free fallback chains are unchanged pending account-level evidence; GitHub review action selection is trusted and opt-in. See [optional-inference.md](optional-inference.md) for setup, verification and rollback.

## Update Flow

```mermaid
flowchart LR
  A[Edit model JSONs: ollama-cloud-models.json / anthropic-models.json / openai-models.json / opencode-models.json / github-copilot-models.json] --> B[oh-my-opencode-slim.json: presets, _tiers, council]
  B --> C[scripts/lib/tier_registry.py: tier definitions, role/variant tables]
  C --> D[docs/tiers.md: tier table, fallback chains, local classification]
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
- [ ] Update `docs/tiers.md` with the tier table, role/variant details, fallback chains, and local classification rules.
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
> - Forgetting to sync `configs/junie/model-groups.json` (changed 16× and often correlated with model updates).
> - Duplicating the tier table in `AGENTS.md` instead of linking to `docs/tiers.md`.
> - Forgetting to update `.env.example` when introducing a new `DOTFILES_*` environment variable.
> - Not running `make check-hashes` after adding config inputs.
> - Treating a checked-in allowlist, an unauthenticated 401/403, or a model-list entry as proof that an inference request works. A successful catalogue check proves membership only; test a harmless request (including image input for observer candidates) before calling a model usable.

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

## Verification

1. Run `make check-slim-invariants` for offline registry and tier-doc consistency, then `make check-model-drift` for live evidence. Use `python3 scripts/check-model-drift.py --json` to inspect endpoint-scoped `MATCH`, `MISSING` and `UNKNOWN` outcomes; if every required credential is available, add `--require-complete`. A default exit 0 with unknown endpoints is **not** a complete provider audit.
2. Run `make verify` (lint, drift, doctor, hash checks and dry-run). A known missing alias fails even when other endpoints return 401/403; do not suppress it with another provider's matching model leaf.
3. In the authorized runtime-validation lane, deploy/regenerate the affected clients, verify each installed client's real request path as described above, regenerate a second time and compare output bytes. Confirm managed service health before and after; if runtime access is unavailable, report the inference result as **UNKNOWN** rather than passing on catalogue evidence.
4. Run a harmless inference probe for the new primary and each materially changed alternate/fallback, using the exact configured client and credential scope. For image-capable roles, separately test image inference and observe the applicable privacy policy. Restart OpenCode if the preset, providers or plugin config changed; an already-running session retains its old configuration.

Catalogue `MATCH` means only that an exact model ID appeared in the authenticated catalogue for that endpoint and credential scope. It does **not** prove request compatibility, account entitlement, or successful inference. Missing credentials, authentication failures, inaccessible runtime, incompatible protocol, or unavailable inference remain **UNKNOWN**; an unknown result is never an acceptance pass.

## 2026-09-01: Anthropic/Ollama Cloud Equivalence Alignment

The original cost-tier alignment mapped Anthropic model families to Ollama Cloud IDs (OpenCode convention, without the local proxy's `:cloud` suffix). This table is historical context; current role assignments are defined in `configs/opencode/oh-my-opencode-slim.json` and [tiers.md](tiers.md):

| Anthropic | Ollama Cloud | Use |
|-----------|--------------|-----|
| `claude-fable-5-1` | `kimi-k3` | Oracle |
| `claude-opus-5` | `glm-5.3` | Council |
| `claude-sonnet-5` | `glm-5.3-flash` | Former orchestrator; now `pro` designer |
| `claude-haiku-4.5` | `gemma4:31b` | Librarian, explorer, fixer |
| `claude-sonnet-4.6` | `deepseek-v4.1-flash` | Utility |

Current paid Ollama Cloud selections use `deepseek-v4.1-flash` for `pro` and `pro-plus` orchestration, with `glm-5.4` in the design, synthesis and fallback seats specified by the shared registry. The `ollama-cloud-glm` Junie group selects GLM-5.4 with GLM-5.3-Flash as its faster model; Ergo and HY4 have independent optional groups. GLM-5.3 and GLM-5.3-Flash remain available for manual selection and neither is an active paid OMO-Slim preset or fallback. Junie's faster model is the deliberate exception. The old equivalence table above is historical, not a selection or billing policy. The provider catalogue is not proof of account entitlement or inference compatibility.

## Drift check & sync reminder

`make check-model-drift` validates checked-in model allowlists, live local Ollama models, and deployed Junie profile endpoints and model IDs. Its live Junie comparison retains complete wire IDs and endpoint/credential identity; `google/models/gemini-3.8-flash` is not interchangeable with `google/gemini-3.8-flash` in LiteLLM, even if another provider offers the same leaf. A known missing alias is drift; missing keys, 401/403 and unreachable endpoints are reported as unknown, not accepted as a pass. The offline CI invariant cannot establish live catalogue access or inference entitlement.

Successful profile generation by `scripts/generate-jetbrains-profiles.py` writes the last-sync stamp to `~/.local/share/dotfiles/model-sync-stamp`. The stamp is considered stale after 14 days. Re-run `make deploy` after any model announcement that affects your presets; `make verify` warns when the 14-day cadence has elapsed. See the [orchestration script inventory](orchestration.md#script-inventory) for the automated check.

## Scheduled free-model candidate review

The weekly `Refresh model catalogues` workflow runs at 06:00 UTC on Monday and also accepts owner-only `workflow_dispatch` with a trusted immutable default-branch SHA. The dispatch preflight queries the live default-branch head and GitHub commit comparison before checkout: the supplied SHA must be identical to or an ancestor of `main`, not merely 40 hex characters. This prevents accidentally checking out unreviewed PR code with `OPENCODE_API_KEY`. An authenticated owner can post the exact comment `/refresh-model-catalogues` on [control issue #197](https://github.com/randytarampi/dotfiles/issues/197). **Issue #197 is closed as a completed work item, but remains the protected command surface.** The workflow matches the literal issue number for `issue_comment` events without requiring the issue to be open. Do not remove the closed issue or repurpose the number. The existing actor, issue-number, default-branch and immutable-SHA checks restrict the secret-bearing refresh and the WOOFBOT publishing path; a named GitHub Actions environment only requires approval if its protection rules are actually configured.

The current collector observes the OpenCode Console cross-protocol model list at `https://opencode.ai/inference/v1/models` using `OPENCODE_API_KEY`. It joins exact model IDs against the `opencode` cost records in a fresh [models.dev snapshot](https://models.dev/api.json), requiring valid numeric zero prices for every reported cost tier. Missing/invalid pricing, an empty or malformed response, or HTTP 401/403 is **unavailable** or **incomplete**, never a false zero-model success; only `available` is publishable. The key must be a Console workspace key with read-only or **Models: Read** rights.

The schema-versioned review artifact is now `artifacts/model-catalogues/free-model-candidates.json`. It has the Console source, pricing provenance, observation and expiry times, classification counts, all-zero model candidates, and `review` sets relative to the curated `configs/opencode/opencode-models.json` registry:

- `new_candidates`: zero-priced and listed, but not in curated preferences
- `already_curated`: zero-priced and already in the curated registry
- `curated_not_listed`: currently curated but absent from the Console list
- `curated_listed_not_zero`: listed but not currently zero-priced

Do not interpret `curated_not_listed` as automatic model retirement: a newer provider protocol or account entitlement may explain the difference. The `provider_coverage` map records the other configured provider families as `not_assessed`, **not** as unavailable, free, or paid. There is no additional credential or network probe for those families in this workflow.

The general `free` tier already uses #119's separate dynamic, fresh-evidence resolver across eligible providers and the curated preferences from #139. Optional providers added by #142 (Groq, Mistral, Cloudflare Workers AI and NVIDIA NIM) remain opt-in candidates; enabling a credential does not establish zero-charge entitlement, tool capability, privacy suitability or permitted production use. The `omo-slim-opencode-zen-free` preset remains OpenCode-only. The hosted discovery artifact is **not** consumed by these generators. It does not change model registries, Slim role assignments, Junie groups, Pi models, LiteLLM aliases, rate limits or any request-time admission decision. Request-time strict-free enforcement remains [issue #87](https://github.com/randytarampi/dotfiles/issues/87).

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

## 2026-09-12: Ollama Cloud + OpenAI catalogue refresh

- Historical retired entry `glm-5.1` was removed from the active ollama-cloud registry; `deepseek-v4.1-flash` and `nemotron-3-super` remain active.
- Added `gpt-6-astra` to openai allowlist (flagship, 1.05M ctx/128K output, per developers.openai.com/api/docs/models).
- plus council γ: gpt-5.4 → gpt-5.6-terra. plus/plus-anthropic gpt-5.4-mini chain entries removed where OpenAI's mapped replacement (gpt-5.6-luna) equals the role primary; gpt-6-astra added as plus/plus-anthropic orchestrator/oracle fallback head. gpt-5.4-mini remains in omo-slim-* observer chains.
- Dedup invariants enforced in `scripts/verify-slim-invariants.py`: primary-not-in-own-chain, no-repeat-in-chain.
- Ollama pricing facts for the tier-alignment record: Pro $20/mo, $60 monthly credits, 3 concurrent requests; Max $100/mo, $300 monthly credits, 10 concurrent (ollama.com/pricing, verified 2026-09-12; peak pricing 12:00–18:00 UTC Mon–Fri).
- Local variant calibration (2026-09-12): the five local tiers' uniform `max` variants were replaced with policy-conformant per-role variants (librarian/explorer/observer low, designer medium, fixer high, orchestrator medium, oracle/council max retained); Qwen3.8 reasoning stays enabled.
- oMLX runtime-management parity: persisted CacheSettings now cover enablement, SSD/hot-cache sizing, write-through mode, and initial cache blocks; the update lane verifies model presence and drift rather than attempting unsupported model pulls.
- Unified local pool review: per-engine local distinctions were removed; `--local` agents and local Codex profiles are pool-driven, with per-engine provider blocks retained only for endpoint structure. This preserves an engine-agnostic local model selection path and leaves future engines to add discovery plus endpoint mapping.
- Voice LLM model refresh: `configure-opencode-voice.py` plus-tier OpenAI voice LLM model gpt-5.4-mini → `gpt-5.6-luna` (mini retired 2026-08-31; OpenAI-directed replacement; STT remains `whisper-1`). This applies unless `DOTFILES_USE_LOCAL_OLLAMA` selects the local librarian override.
- pro-plus-anthropic librarian fallback: removed `openai/gpt-5.4-mini` (retired 2026-08-31) — OpenAI's mapped replacement (`gpt-5.6-luna`) is already that role's primary, so the entry was redundant; `ollama-cloud/deepseek-v4.1-flash` fallback retained. Only remaining active slim-config `gpt-5.4-mini` references are the documented omo-slim-* observer chains.
- KV-cache type unification: `OLLAMA_KV_CACHE_TYPE` now drives both daemons from one canonical name — Ollama via the daemon env as before, oMLX via per-model TurboQuant KV mapping applied by Script 29 (`q8_0` → 8-bit, `q4_0` → 4-bit, `f16`/unset → per-model settings untouched). With TurboQuant 8-bit, all three installed MLX models fit at full 256k context concurrently (~80 GB vs the 107.5 GB engine ceiling; fp16 was infeasible at ~139 GB).
- Model-selection parity: Codex (standalone + `~/.codex-local`) and the ACP `--local` agents now resolve winners from the merged pool of all gate-active engines (omlx winners route to the engine's endpoint, e.g. `claude--local` → oMLX's Anthropic-compatible `/v1/messages`), and Junie gains one selectable profile per chat-capable pool model (`local-<provider>-<slug>.json`, `fasterModel` chained same-engine) — all registry-driven with the N-engine contract; three consumers previously called Ollama-only resolvers. Standalone `configure-codex.py`/`configure-acp-agents.py`/`generate-jetbrains-profiles.py` now `load_env()` so gate/endpoint vars resolve outside `make deploy`.
 - **2026-11-02 ACP retirement note:** The earlier `--local` ACP examples describe a historical implementation only. Current `configure-acp-agents.py` generates ordinary ACP wrappers, **not** local variants. Standalone Codex local profiles and Junie local model groups remain independently managed.
 - oMLX integration (commits `9108204` and `d37d124`): opt-in gate `DOTFILES_RUN_OMLX_SETUP`, merged local pool with Ollama collision precedence, OpenCode/Junie/Pi/ACP/Codex/voice/Caddy wiring, and live model drift checks.
 - Tier-selection alignment (commits `d59ec3e`, `0d8510a`, `858cd39`): oMLX models now classify on the same basis as Ollama models — discovery derives real `size_gb`, MLX-style names parse parameter counts (first size token wins; `4bit`/`8bit` quant suffixes never match), and MoE status infers from `A<n>B` markers when server metadata omits it, so dense-beats-MoE reasoning ordering works identically (`omlx/Qwen3.8-27B-MLX-4bit` tops reasoning; `gemma-4-12B` classifies lightweight/vision instead of Qwen misreading as lightweight). The merged pool prefers the oMLX entry for engine-equivalent models — same `(family, params)` identity, e.g. `omlx/gemma-4-12B-it-MLX-8bit` over `ollama/gemma4:12b-mxfp8` — while distinct models are kept. `DOTFILES_ROLE_MODELS` now bridges into `configure-pi.py` (mirroring `configure-opencode-tier.py`), and applied role overrides log after materialization for auditability.

## 2026-10-13 — Haiku 5.5 adoption

- Replaced active Anthropic Haiku 4.5 preset and Meridian profile references with `claude-haiku-5-5`; retained Haiku 4.5 in the provider and LiteLLM catalogues as a legacy model.
- Added the new provider catalogue entry and LiteLLM flat rates: $0.10 input/$0.50 output per 1M tokens for prompts up to 100K. Anthropic's >100K prompt rates are $0.50/$2.50 per 1M; the rates schema has no prompt-size pricing tiers, so those higher rates are recorded here only.
- Anthropic reports 1M context, 128K maximum output, vision and tools. Model and pricing evidence supplied for this update was verified 2026-10-13; runtime inference was not tested in this offline lane.

## 2026-10-09: OpenRouter Ling free-route retirement

- OpenRouter made `inclusionai/ling-3.0-flash-sante` paid (prompt $0.042/1M, completion $0.1232/1M) and removed the `:free` variant from the catalogue; no GLM-family free id remains upstream.
- The free-tier selections (slim explorer, council gamma, CI OpenCode catalogue, Junie groups) retargeted to the verified free id `nvidia/nemotron-3.5-lightning:free`; the Junie GLM group now rides Ollama Cloud (`glm-5.3`/`glm-5.3-flash`) instead of a paid OpenRouter route.
- Removed the retired `:free` key from the OpenRouter allowlist; free-scope generation maps curated keys to raw upstream spellings so only one alias per model is emitted.

## 2026-09-28: OpenRouter Ling model retirement

- OpenRouter retired `inclusionai/ling-3.0-flash-fin:free`; the verified replacement is `inclusionai/ling-3.0-flash-sante:free`.
- Updated the OpenRouter allowlist, Junie model groups, CI OpenCode catalogue, and free-tier explorer/council surfaces.
- Role topology and assignments were preserved apart from this identifier replacement; the existing Sante faster-model setting remains unchanged.

## free preset (cross-provider free tier)

The `free` preset distributes work across free offerings from three providers: OpenCode Zen free contributor models, the Google Gemini free tier, and OpenRouter models with the `:free` suffix. It is intended for cross-provider resilience and cost-free operation, not guaranteed capability parity.

Free access has practical limits. OpenRouter allows 50 requests/day with less than $10 in credits or 1,000 requests/day with at least $10 in credits, with a 20 RPM limit reported by `GET /api/v1/key`. Gemini limits are per project and there is no universal RPM/RPD table; daily quotas reset at midnight Pacific Time. OpenCode Zen contributor models should be reviewed for the applicable privacy caveat before use.

When refreshing the preset, update the Google and OpenRouter allowlist files first, then update `presets`, `council.presets`, and `_tiers` together. These three locations must contain the same preset name. Keep fallback arrays provider-deduplicated, avoid the role primary in its fallback, and leave the council fallback empty. The repeatable workflow is in [`configs/skills/free-preset/SKILL.md`](../configs/skills/free-preset/SKILL.md).


## 2026-09-30 — Wave 4 model registry update

Added `claude-sonnet-5-5`, `claude-opus-5-5`, `gpt-6-luna`, and `gpt-6.1-sol` to the provider registries and tier candidates. Evidence: models.dev + `opencode models --refresh` verified; direct provider probes unavailable (keys absent). Older generations remain in fallback chains.

## 2026-10-01 — gpt-5.6-terra retirement from OpenAI

- `gpt-5.6-terra` is absent from OpenAI's live catalog; it remains available from OpenCode Zen.
- Replaced OpenAI-side references following upstream oh-my-opencode-slim v3.0.1 bundled mapping: orchestrator/council β → `gpt-6-sol`; designer/council γ → `gpt-6-luna`.
- Kept the Zen `gpt-5.6-terra` allowlist entry and added `gpt-6-sol` to the Zen catalogue; removed terra from the OpenAI allowlist and added the OpenAI `gpt-6-sol` entry.

## 2026-10-02 — Active gpt-6-sol consolidation

- Migrated active OpenAI tier orchestrators and council references from `gpt-6-sol` to `gpt-6.1-sol`; retained `gpt-6-astra` as a distinct fallback and council beta where replacing sol would otherwise duplicate its primary.
- Removed obsolete `gpt-6-sol` entries from the OpenAI allowlist and Junie direct/LiteLLM groups. The provider catalogue still lists the model; this is policy-driven active consolidation, not provider retirement.
- OpenCode Zen lists `gpt-6-sol` and `gpt-6.1-sol`, but minimal OpenCode inference to both returned “Model access is disabled.” Active Zen fallbacks therefore use verified `big-pickle`, not either Sol model.
- Direct OpenAI inference remains unverified because `OPENAI_API_KEY` is absent. Catalogue presence does not establish entitlement.

## 2026-10-02 — Provider-exact active model repair

- The pro fixer previously requested `ollama-cloud/deepseek-v4-pro`, which the authenticated LiteLLM catalogue does not expose as that exact ID. Its dated `:0813` alias completed a test request, but the managed local Cloud stub still uses `deepseek-v4-pro:cloud`; rather than invent a variant-to-stub mapping, the pro fixer now uses verified `ollama-cloud/kimi-k2.7-code` with verified `ollama-cloud/deepseek-v4.1-flash` as fallback.
- Refreshed Zen listings no longer contain `muse-spark-1.2-contributor-free` or `mimo-v2.5-free`. `muse-spark-1.3-contributor-free` succeeded on text and a harmless 256-pixel red-square image; the user accepted contributor-tier image training risk **only** for the Zen-free observer. `mimo-v2.6-flash-free` answered text, but its image path failed or timed out and is used only for text-oriented designer/council/fixer fallbacks.
- The separate cross-provider `free` preset keeps Google as its observer. Its broken Zen image fallback was removed instead of extending contributor-tier screenshot exposure without permission; local vision alternatives remain available when installed. Catalogue presence and a metadata image flag alone do not establish working image inference.


## 2026-11-18 — OpenAI GPT-6.2 Sol and Astra active model replacement

[OpenAI's GPT-6.2 announcement](https://openai.com/index/introducing-gpt-6-2-astra-sol/) supersedes the former active Sol and Astra model IDs. Existing roles, council seats, Junie groups, provider allowlists, LiteLLM service lanes, pricing overrides and regression fixtures now use `gpt-6.2-sol` where `gpt-6.1-sol` was selected and `gpt-6.2-astra` where `gpt-6-astra` was selected. Terra/Luna selections are unchanged. Earlier historical sections and dated model snapshots intentionally retain their original model names. The Junie compatibility alias `openai-gpt-6.1-sol` is retained permanently (owner ruling, 2026-11-07) and `openai-gpt-6.2-sol` was added beside it; both resolve to the `openai-sol` group, because the generator deletes stale owned profiles and a rename would have removed a user-selectable profile. Actual Responses/tool inference, credentials and flex/fast lane entitlements remain owner-host acceptance tasks.


## 2026-12-15 — installed Codex catalogue drift after the GPT-6.2 rename

The Codex model picker had been offering rows from `~/.codex/dotfiles-litellm-models.json`, generated on 2026-11-14, four days before the GPT-6.2 migration. That snapshot still contained `openai/gpt-6-astra` and other ids the gateway no longer served, plus seven hosted-only rows. A root `model = "openai/gpt-6-astra"` with `model_provider = "litellm"` then failed every new session with `400 /responses: Invalid model name passed in model=gpt-6-astra`. The exact same failure followed a picker choice of a bare hosted name such as `gpt-5.6-sol`, which is also not a gateway alias.

The correction is deliberately two-layer:

1. **Runtime binding:** a gateway-routed root model must be an exact served alias. `scripts/configure-codex.py` now leaves a served root alone (owner picker choice preserved), repairs only an unserved gateway root to the managed `[profiles.litellm]`/sidecar model, and writes `DOTFILES_CODEX_ROOT_MODEL` when explicitly set. The repair never runs for a native/hosted root and never runs when the live catalogue is unavailable.
2. **Drift visibility:** `scripts/generate-codex-catalogue.py --verify` compares the installed catalogue with live `/v1/models`; generation records `generated_at` and `served_digest`, and refuses hosted-only rows for a gateway-routed root. `make check-model-drift` audits the Codex root, sidecars and managed catalogue alongside OpenCode, Pi and Junie.

`GET /v1/models` membership is still only a candidate signal. `openai/gpt-6.2-astra` and `ollama-cloud/deepseek-v4.1-flash` returned `200 completed` on `POST /v1/responses` in the incident receipt; that receipt does not generalise to other rows.
