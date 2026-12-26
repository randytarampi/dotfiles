# Model Tiers & Selection Strategy

> **25 December 2026 model refresh:** GPT-6.3 Astra replaces GPT-6.2 Astra in the same seats; Claude Opus 5.6 and Sonnet 5.6 replace 5.5. The previous generations remain as fallbacks or documented rollback ids. Ollama Cloud gains the `clef-2`/`clef` decision models (catalogue only, never chat seats) and `nemotron-3.5-super`. Local presets now resolve to oMLX served aliases and materialize ordered runtime fallback chains. Consumer acceptance remains required.

> **18 November 2026 model refresh:** GPT-6.2 Sol replaces GPT-6.1 Sol; GPT-6.2 Astra replaces GPT-6 Astra in the same roles. Terra and Luna are unchanged. Consumer acceptance remains required.


**Optional provider capacity:** Groq, Mistral, Cloudflare Workers AI and NVIDIA NIM are selectable as explicitly enabled inference routes, but they are not automatically additional models in the strict-free preset. See [optional-inference.md](optional-inference.md) for exact entitlement, LiteLLM scope and fallback constraints. The Zen-only tier remains Zen-only.

> Deep reference for tier definitions, model classification, fallback chains, and variant policy. For the quick summary, see the Model Tiers section in [AGENTS.md](../AGENTS.md).

---

## Preset Switching

Use `/preset <name>` to switch models at runtime. **Runtime-safe fields only:**
- `model`, `temperature`, `variant`, `options`

Changing `prompt`, `skills`, `mcps`, or `displayName` requires an OpenCode restart. Define presets properly in `oh-my-opencode-slim.json` for persistent configuration.

---

## Tier Definitions

The tier count is derived from the tier registry in `configs/opencode/oh-my-opencode-slim.json` (source of truth), consumed via `scripts/lib/tier_registry.py`:

| Tier | Providers | Best For |
|------|-----------|----------|
| **pro** | Ollama Cloud only (`glm-5.4` synthesizer) | Daily coding, budget mode |
| **pro-plus** | Ollama Cloud + OpenAI (`gpt-6.2-sol`, `gpt-6-luna`) | General development |
| **pro-plus-anthropic** | Ollama Cloud + OpenAI + Anthropic | Heavy orchestration |
| **plus** | OpenAI only (`gpt-6.2-sol`, `gpt-6-luna`) | OpenAI-first workflow |
| **plus-anthropic** | OpenAI + Anthropic (no Ollama Cloud) | OpenAI + Anthropic hybrid |
| **anthropic** | Anthropic only | Anthropic-first workflow |
| **omo-slim-openai** | OpenAI (fallbacks: OpenCode Zen) | OpenAI-first workflow |
| **omo-slim-thirty-dollars** | OpenAI + GitHub Copilot (fallbacks: OpenCode Zen) | Low-cost OpenAI workflow with Copilot designer |
| **omo-slim-forty-dollars** | OpenAI + Anthropic | Upstream-inspired dual-subscription preset (canonical upstream spelling) |
| **omo-slim-opencode-zen-free** | Fresh qualifying OpenCode upstream routes, direct or proxied | Dynamic, capability-checked selection; no request-time cost guarantee |
| **cohere** | Cohere Direct (`cohere_chat` wire via LiteLLM; Command family) | Anthropic-alternative orchestration — trial-capped (1,000 calls/month), see [Cohere Tier](#cohere-tier-cohere) |
| **poolside** | Poolside Direct (`openai`-compatible wire via LiteLLM; Laguna 2.1 family) | Code-specialized workflow — free when served by Poolside itself |
| **free** | Fresh routes qualifying under the free-classification policy | Dynamic, capability-checked selection; no request-time cost guarantee |
| **local** | Local Ollama + oMLX under the gate (reasoning + code-gen + lightweight + vision) | Balanced offline/air-gapped |
| **local-solo** | Local Ollama + oMLX under the gate (single omnicapable model) | Maximum per-request quality, single-model simplicity |
| **local-quiet** | Local profile — resource-first ranking | Picks the smallest qualified model per category (one candidate) using measured size, with no hardware or latency guarantee |
| **local-loud** | Local profile — quality-first ranking | Picks MoE code-gen, dense reasoning and the largest qualified vision candidate by measured size; no hardware-fit, latency or concurrency guarantee |

These profile tiers share the same placeholder map: orchestrator/designer/fixer use `_local:code-gen`, oracle/council use `_local:reasoning`, librarian/explorer use `_local:lightweight`, and observer uses `_local:vision`. Profile policy ranks and admits discovered models at resolution time; the placeholders remain the source-configuration contract. `configure-opencode-tier.py` materializes every local preset in the deployed Slim config, not just the active one, so the OMO-Slim preset picker and editor show and run real model IDs after a runtime switch. Each preset is resolved with its own profile, and every named council definition is retained. Inactive presets are left as placeholders only when local discovery fails, is skipped for a dynamic-free switch, or returns no usable local models. OMO-Slim 3.0.10 resolves an unnamed council from `council.default_preset`; its runtime `/preset` switch does not update that field, so either regenerate the tier with `configure-opencode-tier.py --preset <name>` or name the council explicitly.

**Alias-first local identities.** oMLX serves *aliases*, not canonical checkpoint names: the served ids are `qwen4`, `flint`, `embeddinggemma-2`, `cohere-transcribe`, `jina-reranker`, `lfm3-omni`, `d1-omni`, `mistral-5-nano` and friends. Generated OpenCode, Junie, Pi and LiteLLM entries prefer an alias advertised by `/v1/models`; if the server advertises only a canonical spelling, that first advertised spelling is used rather than inventing an alias. A canonical checkpoint name still resolves through `/v1/models/status`'s `model_alias` and the configured `additional_aliases`, so an older override or generated file keeps working; the resolver maps it to a served spelling before availability checks. The canonical id is retained in discovery for dedupe, diagnostics and this advertised-name fallback.

**Runtime fallback chains.** OMO-Slim 3.0.10 accepts an agent `model` as an ordered array and advances to the next entry when a model fails or its model directory unmounts. Local presets materialize up to three best-first candidates from the same ranked category pool, with the resolved primary at the head. A role with one servable candidate keeps the historical plain string (an array of one cannot advance), and council seats (alpha/beta/gamma) intentionally stay single-model so diversity is not collapsed. An explicit local `DOTFILES_ROLE_MODELS` or `--role-model` entry is a **hint**, not a hard dependency: a canonical name is promoted through its alias when the alias is servable, while an unservable name is logged and skipped so the ranked category winner remains primary. A model that was not discovered at generation time cannot appear in the chain; fallback covers runtime loss, not absence at generation.

Quiet, balanced (`local`) and loud are resolution-time ranking policies over the same `_local:<category>` placeholders. They rank only models that already passed capability qualification, and they use measured attributes (`size_gb`, parameter count, MoE status, embedding length) rather than model-family names. They do not guarantee hardware fit, latency or concurrency (see Measured Local Profile Contracts below).

The loud council aims for three distinct residents: dense reasoning alpha, MoE code-gen beta and secondary code-gen gamma via the indexed `_N` placeholder grammar. Quiet's documented posture remains two residents; balanced resolution is unchanged and remains the strict-equality anchor.

<!-- BEGIN GENERATED TIER REFERENCE (generated by scripts/verify-tier-docs.py --write; do not edit) -->
### Generated role assignments

| Tier | Role | Model | Variant |
|---|---|---|---|
| `anthropic` | `council` | `anthropic/claude-opus-5-6` | `xhigh` |
| `anthropic` | `designer` | `anthropic/claude-sonnet-5-6` | `medium` |
| `anthropic` | `explorer` | `anthropic/claude-haiku-5-5` | `low` |
| `anthropic` | `fixer` | `anthropic/claude-haiku-5-5` | `high` |
| `anthropic` | `librarian` | `anthropic/claude-haiku-5-5` | `low` |
| `anthropic` | `observer` | `anthropic/claude-haiku-5-5` | `low` |
| `anthropic` | `oracle` | `anthropic/claude-fable-5-2` | `xhigh` |
| `anthropic` | `orchestrator` | `anthropic/claude-sonnet-5-6` | — |
| `cohere` | `council` | `cohere/command-r-plus-08-2024` | — |
| `cohere` | `designer` | `cohere/command-a-03-2025` | — |
| `cohere` | `explorer` | `cohere/command-r-08-2024` | — |
| `cohere` | `fixer` | `cohere/command-a-03-2025` | — |
| `cohere` | `librarian` | `cohere/command-r-08-2024` | — |
| `cohere` | `observer` | `cohere/command-r-08-2024` | — |
| `cohere` | `oracle` | `cohere/command-r-plus-08-2024` | — |
| `cohere` | `orchestrator` | `cohere/command-a-03-2025` | — |
| `free` | `council` | `opencode/big-pickle` | `max` |
| `free` | `designer` | `google/gemini-3.8-flash` | `medium` |
| `free` | `explorer` | `opencode/nemotron-3.5-lightning-free` | — |
| `free` | `fixer` | `opencode/nemotron-3.5-lightning-free` | `high` |
| `free` | `librarian` | `google/gemini-3.5-flash-lite` | — |
| `free` | `observer` | `google/gemini-3.8-flash` | `low` |
| `free` | `oracle` | `opencode/big-pickle` | `max` |
| `free` | `orchestrator` | `opencode/big-pickle` | `high` |
| `local` | `council` | `_local:reasoning` | `max` |
| `local` | `designer` | `_local:code-gen` | `medium` |
| `local` | `explorer` | `_local:lightweight` | `low` |
| `local` | `fixer` | `_local:code-gen` | `high` |
| `local` | `librarian` | `_local:lightweight` | `low` |
| `local` | `observer` | `_local:vision` | `low` |
| `local` | `oracle` | `_local:reasoning` | `max` |
| `local` | `orchestrator` | `_local:code-gen` | `medium` |
| `local-loud` | `council` | `_local:reasoning` | `max` |
| `local-loud` | `designer` | `_local:code-gen` | `medium` |
| `local-loud` | `explorer` | `_local:lightweight` | `low` |
| `local-loud` | `fixer` | `_local:code-gen` | `high` |
| `local-loud` | `librarian` | `_local:lightweight` | `low` |
| `local-loud` | `observer` | `_local:vision` | `low` |
| `local-loud` | `oracle` | `_local:reasoning` | `max` |
| `local-loud` | `orchestrator` | `_local:code-gen` | `medium` |
| `local-quiet` | `council` | `_local:reasoning` | `max` |
| `local-quiet` | `designer` | `_local:code-gen` | `medium` |
| `local-quiet` | `explorer` | `_local:lightweight` | `low` |
| `local-quiet` | `fixer` | `_local:code-gen` | `high` |
| `local-quiet` | `librarian` | `_local:lightweight` | `low` |
| `local-quiet` | `observer` | `_local:vision` | `low` |
| `local-quiet` | `oracle` | `_local:reasoning` | `max` |
| `local-quiet` | `orchestrator` | `_local:code-gen` | `medium` |
| `local-solo` | `council` | `_local:solo` | `max` |
| `local-solo` | `designer` | `_local:solo` | `medium` |
| `local-solo` | `explorer` | `_local:solo` | `low` |
| `local-solo` | `fixer` | `_local:solo` | `high` |
| `local-solo` | `librarian` | `_local:solo` | `low` |
| `local-solo` | `observer` | `_local:solo` | `low` |
| `local-solo` | `oracle` | `_local:solo` | `max` |
| `local-solo` | `orchestrator` | `_local:solo` | `medium` |
| `omo-slim-forty-dollars` | `council` | `openai/gpt-6.2-sol` | `max` |
| `omo-slim-forty-dollars` | `designer` | `anthropic/claude-opus-5-6` | `high` |
| `omo-slim-forty-dollars` | `explorer` | `openai/gpt-6-luna` | `low` |
| `omo-slim-forty-dollars` | `fixer` | `openai/gpt-6.2-sol` | `high` |
| `omo-slim-forty-dollars` | `librarian` | `openai/gpt-6-luna` | `low` |
| `omo-slim-forty-dollars` | `observer` | `anthropic/claude-haiku-5-5` | `low` |
| `omo-slim-forty-dollars` | `oracle` | `openai/gpt-6.3-astra` | `max` |
| `omo-slim-forty-dollars` | `orchestrator` | `anthropic/claude-opus-5-6` | `xhigh` |
| `omo-slim-openai` | `council` | `openai/gpt-6.2-sol` | `high` |
| `omo-slim-openai` | `designer` | `openai/gpt-6-luna` | `medium` |
| `omo-slim-openai` | `explorer` | `openai/gpt-6-luna` | `low` |
| `omo-slim-openai` | `fixer` | `openai/gpt-6.2-sol` | `low` |
| `omo-slim-openai` | `librarian` | `openai/gpt-6-luna` | `low` |
| `omo-slim-openai` | `observer` | `openai/gpt-6-luna` | `low` |
| `omo-slim-openai` | `oracle` | `openai/gpt-6.2-sol` | `high` |
| `omo-slim-openai` | `orchestrator` | `openai/gpt-6.2-sol` | `medium` |
| `omo-slim-opencode-zen-free` | `council` | `opencode/big-pickle` | `max` |
| `omo-slim-opencode-zen-free` | `designer` | `opencode/deepseek-v4.1-flash-free` | `medium` |
| `omo-slim-opencode-zen-free` | `explorer` | `opencode/nemotron-3.5-lightning-free` | — |
| `omo-slim-opencode-zen-free` | `fixer` | `opencode/deepseek-v4.1-flash-free` | `high` |
| `omo-slim-opencode-zen-free` | `librarian` | `opencode/nemotron-3.5-lightning-free` | — |
| `omo-slim-opencode-zen-free` | `observer` | `opencode/nemotron-3.5-super-vl-free` | `low` |
| `omo-slim-opencode-zen-free` | `oracle` | `opencode/big-pickle` | `max` |
| `omo-slim-opencode-zen-free` | `orchestrator` | `opencode/mimo-v2.6-flash-free` | `high` |
| `omo-slim-thirty-dollars` | `council` | `openai/gpt-6.2-sol` | `high` |
| `omo-slim-thirty-dollars` | `designer` | `google/models/gemini-3.5-flash` | — |
| `omo-slim-thirty-dollars` | `explorer` | `openai/gpt-6-luna` | `low` |
| `omo-slim-thirty-dollars` | `fixer` | `openai/gpt-6-luna` | `medium` |
| `omo-slim-thirty-dollars` | `librarian` | `openai/gpt-6-luna` | `low` |
| `omo-slim-thirty-dollars` | `observer` | `openai/gpt-6-luna` | `low` |
| `omo-slim-thirty-dollars` | `oracle` | `openai/gpt-6.3-astra` | `high` |
| `omo-slim-thirty-dollars` | `orchestrator` | `openai/gpt-6.2-sol` | `medium` |
| `plus` | `council` | `openai/gpt-6.2-sol` | `high` |
| `plus` | `designer` | `openai/gpt-6.1-terra` | `medium` |
| `plus` | `explorer` | `openai/gpt-6-luna` | `low` |
| `plus` | `fixer` | `openai/gpt-6-luna` | `medium` |
| `plus` | `librarian` | `openai/gpt-6-luna` | `low` |
| `plus` | `observer` | `openai/gpt-6.1-terra` | `low` |
| `plus` | `oracle` | `openai/gpt-6.2-sol` | `high` |
| `plus` | `orchestrator` | `openai/gpt-6.1-terra` | `high` |
| `plus-anthropic` | `council` | `anthropic/claude-opus-5-6` | `xhigh` |
| `plus-anthropic` | `designer` | `anthropic/claude-sonnet-5-6` | `medium` |
| `plus-anthropic` | `explorer` | `anthropic/claude-haiku-5-5` | `low` |
| `plus-anthropic` | `fixer` | `anthropic/claude-haiku-5-5` | `high` |
| `plus-anthropic` | `librarian` | `openai/gpt-6-luna` | `low` |
| `plus-anthropic` | `observer` | `anthropic/claude-haiku-5-5` | `low` |
| `plus-anthropic` | `oracle` | `anthropic/claude-fable-5-2` | `xhigh` |
| `plus-anthropic` | `orchestrator` | `openai/gpt-6.1-terra` | `high` |
| `poolside` | `council` | `poolside/laguna-s-2.1` | — |
| `poolside` | `designer` | `poolside/laguna-xs-2.1` | — |
| `poolside` | `explorer` | `poolside/laguna-xs-2.1` | — |
| `poolside` | `fixer` | `poolside/laguna-s-2.1` | — |
| `poolside` | `librarian` | `poolside/laguna-xs-2.1` | — |
| `poolside` | `observer` | `poolside/laguna-xs-2.1` | — |
| `poolside` | `oracle` | `poolside/laguna-s-2.1` | — |
| `poolside` | `orchestrator` | `poolside/laguna-s-2.1` | — |
| `pro` | `council` | `ollama-cloud/glm-5.4` | `high` |
| `pro` | `designer` | `ollama-cloud/glm-5.4` | `medium` |
| `pro` | `explorer` | `ollama-cloud/gemma4:31b` | `low` |
| `pro` | `fixer` | `ollama-cloud/kimi-k2.7-code` | `high` |
| `pro` | `librarian` | `ollama-cloud/gemma4:31b` | `low` |
| `pro` | `observer` | `ollama-cloud/gemma4:31b` | `low` |
| `pro` | `oracle` | `ollama-cloud/kimi-k3.1-pro` | `max` |
| `pro` | `orchestrator` | `ollama-cloud/deepseek-v4.1-flash` | `max` |
| `pro-plus` | `council` | `ollama-cloud/glm-5.4` | `high` |
| `pro-plus` | `designer` | `openai/gpt-6-luna` | `medium` |
| `pro-plus` | `explorer` | `openai/gpt-6-luna` | `low` |
| `pro-plus` | `fixer` | `openai/gpt-6-luna` | `medium` |
| `pro-plus` | `librarian` | `openai/gpt-6-luna` | `low` |
| `pro-plus` | `observer` | `openai/gpt-6-luna` | `low` |
| `pro-plus` | `oracle` | `openai/gpt-6.2-sol` | `high` |
| `pro-plus` | `orchestrator` | `ollama-cloud/deepseek-v4.1-flash` | `max` |
| `pro-plus-anthropic` | `council` | `ollama-cloud/glm-5.4` | `high` |
| `pro-plus-anthropic` | `designer` | `anthropic/claude-sonnet-5-6` | `medium` |
| `pro-plus-anthropic` | `explorer` | `anthropic/claude-haiku-5-5` | `low` |
| `pro-plus-anthropic` | `fixer` | `openai/gpt-6-luna` | `high` |
| `pro-plus-anthropic` | `librarian` | `openai/gpt-6-luna` | `low` |
| `pro-plus-anthropic` | `observer` | `anthropic/claude-haiku-5-5` | `low` |
| `pro-plus-anthropic` | `oracle` | `anthropic/claude-fable-5-2` | `xhigh` |
| `pro-plus-anthropic` | `orchestrator` | `anthropic/claude-sonnet-5-6` | — |

### Generated council seats

| Tier | Preset | Seat | Model | Variant |
|---|---|---|---|---|
| `anthropic` | `anthropic` | `alpha` | `anthropic/claude-fable-5-2` | — |
| `anthropic` | `anthropic` | `beta` | `anthropic/claude-sonnet-5-6` | — |
| `anthropic` | `anthropic` | `council` | `anthropic/claude-opus-5-6` | `xhigh` |
| `anthropic` | `anthropic` | `gamma` | `anthropic/claude-opus-5-6` | — |
| `cohere` | `cohere` | `alpha` | `cohere/command-a-03-2025` | — |
| `cohere` | `cohere` | `beta` | `cohere/command-r-08-2024` | — |
| `cohere` | `cohere` | `council` | `cohere/command-r-plus-08-2024` | — |
| `cohere` | `cohere` | `gamma` | `cohere/command-r-plus-08-2024` | — |
| `free` | `free` | `alpha` | `opencode/big-pickle` | — |
| `free` | `free` | `beta` | `google/gemini-3.8-flash` | — |
| `free` | `free` | `council` | `opencode/big-pickle` | `max` |
| `free` | `free` | `gamma` | `opencode/nemotron-3.5-lightning-free` | — |
| `local` | `local` | `alpha` | `_local:reasoning` | — |
| `local` | `local` | `beta` | `_local:code-gen` | — |
| `local` | `local` | `council` | `_local:reasoning` | `max` |
| `local` | `local` | `gamma` | `_local:lightweight` | — |
| `local-loud` | `local-loud` | `alpha` | `_local:reasoning` | — |
| `local-loud` | `local-loud` | `beta` | `_local:code-gen` | — |
| `local-loud` | `local-loud` | `council` | `_local:reasoning` | `max` |
| `local-loud` | `local-loud` | `gamma` | `_local:code-gen_2` | — |
| `local-quiet` | `local-quiet` | `alpha` | `_local:reasoning` | — |
| `local-quiet` | `local-quiet` | `beta` | `_local:code-gen` | — |
| `local-quiet` | `local-quiet` | `council` | `_local:reasoning` | `max` |
| `local-quiet` | `local-quiet` | `gamma` | `_local:lightweight` | — |
| `local-solo` | `local-solo` | `alpha` | `_local:solo` | — |
| `local-solo` | `local-solo` | `beta` | `_local:solo` | — |
| `local-solo` | `local-solo` | `council` | `_local:solo` | `max` |
| `local-solo` | `local-solo` | `gamma` | `_local:solo` | — |
| `omo-slim-forty-dollars` | `omo-slim-forty-dollars` | `alpha` | `openai/gpt-6.3-astra` | `max` |
| `omo-slim-forty-dollars` | `omo-slim-forty-dollars` | `beta` | `anthropic/claude-opus-5-6` | `max` |
| `omo-slim-forty-dollars` | `omo-slim-forty-dollars` | `council` | `openai/gpt-6.2-sol` | `max` |
| `omo-slim-forty-dollars` | `omo-slim-forty-dollars` | `gamma` | `openai/gpt-6-luna` | `low` |
| `omo-slim-openai` | `omo-slim-openai` | `alpha` | `openai/gpt-6.2-sol` | — |
| `omo-slim-openai` | `omo-slim-openai` | `beta` | `openai/gpt-6.3-astra` | — |
| `omo-slim-openai` | `omo-slim-openai` | `council` | `openai/gpt-6.2-sol` | `high` |
| `omo-slim-openai` | `omo-slim-openai` | `gamma` | `openai/gpt-6-luna` | — |
| `omo-slim-opencode-zen-free` | `omo-slim-opencode-zen-free` | `alpha` | `opencode/big-pickle` | — |
| `omo-slim-opencode-zen-free` | `omo-slim-opencode-zen-free` | `beta` | `opencode/mimo-v2.6-flash-free` | — |
| `omo-slim-opencode-zen-free` | `omo-slim-opencode-zen-free` | `council` | `opencode/big-pickle` | `max` |
| `omo-slim-opencode-zen-free` | `omo-slim-opencode-zen-free` | `gamma` | `opencode/deepseek-v4.1-flash-free` | — |
| `omo-slim-thirty-dollars` | `omo-slim-thirty-dollars` | `alpha` | `openai/gpt-6.2-sol` | — |
| `omo-slim-thirty-dollars` | `omo-slim-thirty-dollars` | `beta` | `openai/gpt-6.3-astra` | — |
| `omo-slim-thirty-dollars` | `omo-slim-thirty-dollars` | `council` | `openai/gpt-6.2-sol` | `high` |
| `omo-slim-thirty-dollars` | `omo-slim-thirty-dollars` | `gamma` | `openai/gpt-6-luna` | — |
| `plus` | `plus` | `alpha` | `openai/gpt-6.1-terra` | `high` |
| `plus` | `plus` | `beta` | `openai/gpt-6.2-sol` | — |
| `plus` | `plus` | `council` | `openai/gpt-6.2-sol` | `high` |
| `plus` | `plus` | `gamma` | `openai/gpt-6.3-astra` | — |
| `plus-anthropic` | `plus-anthropic` | `alpha` | `anthropic/claude-fable-5-2` | — |
| `plus-anthropic` | `plus-anthropic` | `beta` | `openai/gpt-6.1-terra` | `high` |
| `plus-anthropic` | `plus-anthropic` | `council` | `anthropic/claude-opus-5-6` | `xhigh` |
| `plus-anthropic` | `plus-anthropic` | `gamma` | `openai/gpt-6.2-sol` | — |
| `poolside` | `poolside` | `alpha` | `poolside/laguna-xs-2.1` | — |
| `poolside` | `poolside` | `beta` | `poolside/laguna-s-2.1` | — |
| `poolside` | `poolside` | `council` | `poolside/laguna-s-2.1` | — |
| `pro` | `pro` | `alpha` | `ollama-cloud/deepseek-v4.1-flash` | — |
| `pro` | `pro` | `beta` | `ollama-cloud/glm-5.4` | `high` |
| `pro` | `pro` | `council` | `ollama-cloud/glm-5.4` | `high` |
| `pro` | `pro` | `gamma` | `ollama-cloud/kimi-k3.1-pro` | — |
| `pro-plus` | `pro-plus` | `alpha` | `ollama-cloud/deepseek-v4.1-flash` | — |
| `pro-plus` | `pro-plus` | `beta` | `openai/gpt-6.2-sol` | — |
| `pro-plus` | `pro-plus` | `council` | `ollama-cloud/glm-5.4` | `high` |
| `pro-plus` | `pro-plus` | `gamma` | `openai/gpt-6-luna` | — |
| `pro-plus-anthropic` | `pro-plus-anthropic` | `alpha` | `ollama-cloud/deepseek-v4.1-flash` | — |
| `pro-plus-anthropic` | `pro-plus-anthropic` | `beta` | `openai/gpt-6.2-sol` | — |
| `pro-plus-anthropic` | `pro-plus-anthropic` | `council` | `ollama-cloud/glm-5.4` | `high` |
| `pro-plus-anthropic` | `pro-plus-anthropic` | `gamma` | `anthropic/claude-sonnet-5-6` | — |

### Generated ordered fallbacks

| Tier | Role | Ordered fallbacks |
|---|---|---|
| `anthropic` | `oracle` | `anthropic/claude-opus-5-5` |
| `anthropic` | `orchestrator` | `anthropic/claude-opus-5-5` |
| `cohere` | `designer` | `cohere/command-r-plus-08-2024` |
| `cohere` | `explorer` | `cohere/command-a-03-2025` |
| `cohere` | `fixer` | `cohere/command-r-plus-08-2024` |
| `cohere` | `librarian` | `cohere/command-a-03-2025` |
| `cohere` | `observer` | `cohere/command-a-03-2025` |
| `cohere` | `oracle` | `cohere/command-r-08-2024` |
| `cohere` | `orchestrator` | `cohere/command-r-plus-08-2024` |
| `free` | `designer` | `opencode/big-pickle` |
| `free` | `explorer` | `opencode/big-pickle` |
| `free` | `fixer` | `opencode/mimo-v2.6-flash-free` |
| `free` | `librarian` | `google/gemini-3.8-flash` |
| `free` | `oracle` | `google/gemini-3.8-flash` |
| `free` | `orchestrator` | `google/gemini-3.8-flash` |
| `omo-slim-forty-dollars` | `designer` | `openai/gpt-6.1-terra` |
| `omo-slim-forty-dollars` | `explorer` | `anthropic/claude-haiku-5-5` |
| `omo-slim-forty-dollars` | `fixer` | `anthropic/claude-sonnet-5-5` |
| `omo-slim-forty-dollars` | `librarian` | `anthropic/claude-haiku-5-5` |
| `omo-slim-forty-dollars` | `observer` | `openai/gpt-6.1-terra` |
| `omo-slim-forty-dollars` | `oracle` | `anthropic/claude-fable-5-2` |
| `omo-slim-forty-dollars` | `orchestrator` | `openai/gpt-6.1-terra` |
| `omo-slim-openai` | `designer` | `opencode/nemotron-3.5-lightning-free` |
| `omo-slim-openai` | `explorer` | `opencode/nemotron-3.5-lightning-free` |
| `omo-slim-openai` | `fixer` | `opencode/nemotron-3.5-lightning-free` |
| `omo-slim-openai` | `librarian` | `opencode/nemotron-3.5-lightning-free` |
| `omo-slim-openai` | `observer` | `openai/gpt-5.6-luna` |
| `omo-slim-openai` | `oracle` | `google/gemini-3.8-flash` |
| `omo-slim-openai` | `orchestrator` | `opencode/big-pickle` |
| `omo-slim-thirty-dollars` | `designer` | `opencode/nemotron-3.5-super-vl-free` |
| `omo-slim-thirty-dollars` | `explorer` | `opencode/nemotron-3.5-lightning-free` |
| `omo-slim-thirty-dollars` | `fixer` | `opencode/nemotron-3.5-lightning-free` |
| `omo-slim-thirty-dollars` | `librarian` | `opencode/nemotron-3.5-lightning-free` |
| `omo-slim-thirty-dollars` | `observer` | `openai/gpt-5.6-luna` |
| `omo-slim-thirty-dollars` | `oracle` | `opencode/big-pickle` |
| `omo-slim-thirty-dollars` | `orchestrator` | `opencode/big-pickle` |
| `plus` | `designer` | `openai/gpt-6-luna` |
| `plus` | `explorer` | `openai/gpt-5.6-luna` |
| `plus` | `fixer` | `openai/gpt-5.6-sol` |
| `plus` | `librarian` | `openai/gpt-5.6-luna` |
| `plus` | `observer` | `openai/gpt-6-luna` |
| `plus` | `oracle` | `openai/gpt-6.3-astra` |
| `plus` | `orchestrator` | `openai/gpt-6.2-sol` |
| `plus-anthropic` | `council` | `anthropic/claude-sonnet-5-6` |
| `plus-anthropic` | `designer` | `openai/gpt-6-luna` |
| `plus-anthropic` | `explorer` | `openai/gpt-5.6-luna` |
| `plus-anthropic` | `fixer` | `anthropic/claude-sonnet-5` |
| `plus-anthropic` | `librarian` | `anthropic/claude-haiku-5-5` |
| `plus-anthropic` | `observer` | `openai/gpt-5.6-luna` |
| `plus-anthropic` | `oracle` | `openai/gpt-6.3-astra`, `anthropic/claude-sonnet-5` |
| `plus-anthropic` | `orchestrator` | `openai/gpt-6.3-astra`, `anthropic/claude-sonnet-5` |
| `poolside` | `designer` | `poolside/laguna-s-2.1` |
| `poolside` | `explorer` | `poolside/laguna-s-2.1` |
| `poolside` | `fixer` | `poolside/laguna-xs-2.1` |
| `poolside` | `librarian` | `poolside/laguna-s-2.1` |
| `poolside` | `observer` | `poolside/laguna-s-2.1` |
| `poolside` | `oracle` | `poolside/laguna-xs-2.1` |
| `poolside` | `orchestrator` | `poolside/laguna-xs-2.1` |
| `pro` | `designer` | `ollama-cloud/deepseek-v4.1-flash` |
| `pro` | `explorer` | `ollama-cloud/deepseek-v4.1-flash` |
| `pro` | `fixer` | `ollama-cloud/deepseek-v4.1-flash` |
| `pro` | `librarian` | `ollama-cloud/deepseek-v4.1-flash` |
| `pro` | `observer` | `ollama-cloud/glm-5.4` |
| `pro` | `oracle` | `ollama-cloud/glm-5.4` |
| `pro` | `orchestrator` | `ollama-cloud/glm-5.4` |
| `pro-plus` | `designer` | `ollama-cloud/glm-5.4` |
| `pro-plus` | `explorer` | `ollama-cloud/deepseek-v4.1-flash` |
| `pro-plus` | `fixer` | `ollama-cloud/kimi-k2.7-code` |
| `pro-plus` | `librarian` | `ollama-cloud/deepseek-v4.1-flash` |
| `pro-plus` | `observer` | `ollama-cloud/glm-5.4` |
| `pro-plus` | `oracle` | `ollama-cloud/glm-5.4` |
| `pro-plus` | `orchestrator` | `openai/gpt-6.2-sol` |
| `pro-plus-anthropic` | `designer` | `openai/gpt-6-luna`, `ollama-cloud/glm-5.4` |
| `pro-plus-anthropic` | `explorer` | `openai/gpt-5.6-luna`, `ollama-cloud/deepseek-v4.1-flash` |
| `pro-plus-anthropic` | `fixer` | `anthropic/claude-haiku-5-5`, `ollama-cloud/kimi-k2.7-code` |
| `pro-plus-anthropic` | `librarian` | `anthropic/claude-haiku-5-5`, `ollama-cloud/deepseek-v4.1-flash` |
| `pro-plus-anthropic` | `observer` | `openai/gpt-5.6-luna`, `ollama-cloud/glm-5.4` |
| `pro-plus-anthropic` | `oracle` | `openai/gpt-5.6-sol`, `ollama-cloud/glm-5.4` |
| `pro-plus-anthropic` | `orchestrator` | `openai/gpt-6.2-sol`, `ollama-cloud/glm-5.4` |

<!-- END GENERATED TIER REFERENCE -->

### Measured Local Profile Contracts

| Hardware / path | Measured evidence |
|-----------------|-------------------|
| M3 Max 128GB, Mellum2-12B | 32K, 64K and 131072; exact results below |
| M3 Max 128GB, Ornith-1.5-35B | 131072: TTFT 225.95 s, peak 23.59 GB ([M3 Max artifact](https://omlx.ai/my/f7eb660385d723465a8befb0ccd33b2ebeed0b78d6e8aa8d6c9b99dced9f1531)) |
| M5 Pro 48GB, Ornith-1.5-35B | Measured to 64K only; 128K unverified ([M5 Pro artifact](https://omlx.ai/my/4b5e53c6eea9410263de24d08b9dbf2d7f68f5674d46f0a7cab62b664d60540a)) |
| Other hardware / model paths | UNKNOWN |

> [!NOTE]
> When both `OLLAMA_API_KEY` and `ANTHROPIC_API_KEY` are set (but not `OPENAI_API_KEY`), auto-detection returns `pro-plus-anthropic`. The tier name implies OpenAI is also present, but the preset works correctly without it — Ollama Cloud handles orchestrator and Anthropic handles oracle.

Benchmark rows use oMLX Auto except the Ollama endpoint comparisons, which use `http://127.0.0.1:11434/v1` (External OpenAI-compatible endpoint); all use Code (Mixed), tg128. On 2026-10-17, Ornith-1.5-35B MLX 4-bit at 131072 on M3 Max measured TTFT 225.95 s / 26.4 tok/s / 23.59 GB peak; M5 Pro 35B was measured to 64K only. `gemma4:12b-mxfp8` and `qwen3.8:27b-mlx` via the Ollama endpoint were slower, with architecture-confounded comparisons. The full `bench-m3max-m5pro.md` is a local-only session artifact and is not in this repository.

| Model / host | Context and observed results |
|---|---|
| M3 Max Mellum2-12B-A2.5B-Instruct-6bit | 32K: TTFT 25.13 s / tg 76.5 / 10.28 GB; 64K: TTFT 59.62 s / tg 53.9 / 10.97 GB; 131072: TTFT 148.71 s / tg 35.9 / 12.66 GB |
| M5 Pro Mellum2-12B-A2.5B-Instruct-6bit | 32K: TTFT 11.42 s / tg 66.5 / 10.29 GB; 64K: TTFT 28.50 s / tg 48.3 / 10.98 GB; 131072: TTFT 74.95 s / tg 31.5 / 12.68 GB |
| M3 Max `gemma4:12b-mxfp8` via Ollama | 131072 (actual pp132535): TTFT 462.45 s / tg 35.1 / pp 286.6; requested pp 1024 → actual ≈1091 |
| M3 Max `qwen3.8:27b-mlx` via Ollama | 131072 (actual pp118737): TTFT 883.74 s / tg 14.0 / pp 134.4 |
| M5 Pro `gemma4:12b-mxfp8` via Ollama | 131072 (actual pp132538): TTFT 269.49 s / tg 15.2 |
| M5 Pro `qwen3.8:27b-mlx` via Ollama | Measured to 64K only (actual pp63016): TTFT 176.85 s / tg 22.0 |

The M3 Max Ornith-35B 131072 run is verified by its linked artifact; M5 Pro Ornith-35B has no 131072 row and remains unverified at that context. These measurements do not establish guarantees for other hosts or concurrent loads. q8 KV-cache settings describe cache precision, not model weight quantization.

### OpenAI Service Lanes (Flex/Fast)

OpenAI service-lane aliases are opt-in through `DOTFILES_USE_OPENAI_SERVICE_LANES` (default `0`) and are published only on the genuine direct `OPENAI_API_KEY` route, never OAuth or ChatGPT routes. Lane pricing starts from curated `gpt-6.2-sol` rates: Flex is 0.5× and Fast is 2×, with cached-input rate fields preserved. Spend reports identify the tier actually served. There is no automatic Flex-to-standard fallback. For lane configuration and operational details, see [docs/litellm.md](litellm.md).

Cloud presets (pro, pro-plus, pro-plus-anthropic) use `deepseek-v4.1-flash`, `gemma4:31b`, `glm-5.4`, `kimi-k3.1-pro`, and `kimi-k2.7-code` as active Ollama Cloud assignments. `nemotron-3-ultra` is no longer used by these tiers; remaining catalogue entries are legacy or catalogue-only. The `plus` preset uses OpenAI models exclusively. The `plus-anthropic` preset uses OpenAI and Anthropic models without Ollama Cloud. The `anthropic` preset uses only Anthropic models. The `local` preset uses reasoning + code-gen + lightweight + vision for a balanced 3-party council. The `local-solo` preset uses a single omnicapable model (completion+thinking+tools+vision) for all roles, with council diversity from variants rather than different models. Legacy local-pro, local-mini and local-nano names are **rejected at runtime** as of the [#380](https://github.com/randytarampi/dotfiles/issues/380) removal. Global persisted selectors migrate one-way to `local` through the shared migration mapping (`make migrate-preview`, then an explicitly authorized `make migrate`). For project selectors (`DOTFILES_PROJECT_PRESET`, `DOTFILES_PROJECT_LOCAL_FALLBACK_PRESET`), preview and back up the applicable `.opencode/.env` or `.opencode/.env.local` and explicitly replace the retired literal with `local`; update exported selectors or CLI arguments likewise. The project entry point rejects these three retired values before configuration writes. Other historical preset migrations are unchanged.

Every preset defines an explicit observer. `image_routing: "auto"` routes image attachments to the observer: the hook strips images from the main conversation and saves them to disk, so orchestrators never receive image bytes and accumulated-image payloads stay out of the main conversation (mitigating [anomalyco/opencode#43119](https://github.com/anomalyco/opencode/issues/43119)). Observers may be Ollama Cloud models.

### OpenAI Tier (`omo-slim-openai`)

OpenAI-only preset adopted from [upstream oh-my-opencode-slim](https://github.com/alvinunreal/oh-my-opencode-slim/blob/master/docs/presets/openai-preset.md), with local cross-provider fallbacks:

| Role | Model | Variant |
|------|-------|---------|
| orchestrator | `gpt-6.2-sol` | medium |
| oracle | `gpt-6.2-sol` | high |
| librarian | `gpt-6-luna` | low |
| explorer | `gpt-6-luna` | low |
| designer | `gpt-6-luna` | medium |
| fixer | `gpt-6.2-sol` | low |
| observer | `openai/gpt-6-luna` | low |
| council | `gpt-6.2-sol` | high (α sol, β 6.3 astra, γ luna) |

Fallbacks cross to OpenCode Zen (`big-pickle` for orchestrator/oracle, nemotron-3.5-lightning-free elsewhere); Zen Sol inference is disabled, so `big-pickle` is the verified alternative when OpenAI quota is exhausted. The explicit observer uses `openai/gpt-6-luna`.

### Thirtydollars Tier (`omo-slim-thirty-dollars`)

Same OpenAI anchors as `omo-slim-openai`, with the Copilot Gemini designer — adopted from [upstream oh-my-opencode-slim](https://github.com/alvinunreal/oh-my-opencode-slim/blob/master/docs/presets/thirty-dollars-preset.md), with local cross-provider fallbacks:

| Role | Model | Variant |
|------|-------|---------|
| orchestrator | `openai/gpt-6.2-sol` | medium |
| oracle | `openai/gpt-6.3-astra` | high |
| librarian / explorer | `openai/gpt-6-luna` | low |
| designer | `google/models/gemini-3.5-flash` | — |
| fixer | `openai/gpt-6-luna` | medium |
| observer | `openai/gpt-6-luna` | low |
| council | `openai/gpt-6.2-sol` | high (α sol, β 6.3 astra, γ luna) |

Designer fallback: `opencode/nemotron-3.5-super-vl-free` (Zen free vision model, dodging Copilot quota). The explicit observer uses `openai/gpt-6-luna`. Requires GitHub Copilot auth via `/connect`.


### Forty Dollars Tier (`omo-slim-forty-dollars`)

Adapted from [upstream's $40 preset](https://github.com/alvinunreal/oh-my-opencode-slim/blob/master/docs/presets/forty-dollars-preset.md) without copying upstream credentials, transport assumptions, or the old two-seat-only council shape. The selector uses the canonical spelling from the upstream `forty-dollars-preset.md`. This is **not** a claim that ChatGPT Plus/Claude Pro subscriptions confer usable direct API keys: both actual routes require valid provider authentication, and ChatGPT OAuth/Meridian entitlement remains a separate concern.

| Role | Model | Variant |
|---|---|---|
| orchestrator / designer | `anthropic/claude-opus-5-6` | xhigh / high |
| oracle | `openai/gpt-6.3-astra` | max |
| librarian / explorer | `openai/gpt-6-luna` | low |
| fixer | `openai/gpt-6.2-sol` | high |
| observer | `anthropic/claude-haiku-5-5` | low |
| council | `openai/gpt-6.2-sol` | max; seats 6.3 Astra / Opus 5.6 / Luna |

Fallbacks stay within the OpenAI/Anthropic provider boundary; no paid entitlement or real consumer inference has been demonstrated in this repository change.

### November 2026 experimental and capability notes

- `plus` now prefers `gpt-6.1-terra` (high) for orchestration, (medium) for design and (low) for observation, with Sol reserved for oracle and synthesis. Its three council seats are Terra / Sol / Astra. The `plus-anthropic` orchestrator likewise uses Terra; the existing Anthropic specialization remains.
- `omo-slim-openai` follows upstream's Sol/medium orchestrator and Sol/low fixer, while preserving this repository's librarian, observer and gateway fallback conventions. `omo-slim-thirty-dollars` follows upstream's Astra oracle and Sol/medium orchestrator, preserving the existing working Copilot designer ID instead of blindly adopting a different Copilot wire spelling.
- The Zen-free static *preferences* now name GLM-5.3-Flash Free for orchestration, DeepSeek V4.1 Flash Free for designer/fixer, and Nemotron 3.5 Super VL Free for observation. These are **candidates**, not verified requests. Dynamic materialization still requires fresh endpoint-scoped provenance, free classification, role capabilities and expiry; do not select them from Console screenshots alone. Images and confidential data must not go to contributor endpoints without explicit acceptance.
- MiMo V2.6 Pro/Flash and the Kimi K3.1 Pro/K2.7 Code paired groups are selectable from Junie only where the exact Ollama Cloud wire IDs and credentials qualify. `fasterModel` means a cheaper/smaller option, not proven latency. LiteLLM twins are generated only when authenticated aliases exist.
- The `pro` oracle and council gamma now select the published Ollama Cloud Kimi K3.1 Pro endpoint in place of K3; `pro-plus`, `pro-plus-anthropic`, local and Anthropic-only defaults remain unchanged pending task-level probes. Catalogue availability is not proof of successful inference.
- **Owner validation:** verify provider catalogue IDs and actual inference on OpenCode/Junie/Pi/LiteLLM, including tools, image input, rate limits, spending, and a rollback by restoring the previous preset. No host-specific inference, credential, or CI verification is claimed here.

### Cohere Tier (`cohere`)

Direct Cohere-hosted Command family, generated from the live Cohere catalogue and served through the LiteLLM gateway as `cohere_chat/` lanes (`api.cohere.ai/compatibility/v1` is the OpenCode-facing surface). Tier trial keys are limited to 1,000 API calls/month — entries are eligible-for-free with visible cap and fallthrough, not guaranteed zero-cost. Verified against the live catalogue at wire-up (22 Oct 2026); requires `COHERE_API_KEY`:

| Role | Model | Variant |
|------|-------|---------|
| orchestrator | `cohere/command-a-03-2025` | — |
| designer / fixer | `cohere/command-a-03-2025` | — |
| oracle | `cohere/command-r-plus-08-2024` | — |
| council | `cohere/command-r-plus-08-2024` | (α A, β R, γ R+) |
| librarian / explorer | `cohere/command-r-08-2024` | — |
| observer | `cohere/command-r-08-2024` | — |

Fallback chains (one sibling cohort model per role, `configs/opencode/oh-my-opencode-slim.json` `_tiers.cohere.fallback`): orchestrator/designer/fixer → `cohere/command-r-plus-08-2024`, oracle → `cohere/command-r-08-2024`, librarian/explorer/observer → `cohere/command-a-03-2025`. OpenRouter-hosted Cohere alternatives did not confirm in the live OpenRouter catalogue at wire-up time, so chains stay direct-hosted; revisit when OpenRouter confirms them.

### Poolside Tier (`poolside`)

Direct Poolside-hosted Laguna 2.1 family (`openai`-compatible wire via LiteLLM, `api_base https://inference.poolside.ai/v1`). Poolside-served models classify as free per the server-of-record rule; that classification is not a request-time cost guarantee. Requires `POOLSIDE_API_KEY`:

| Role | Model | Variant |
|------|-------|---------|
| orchestrator | `poolside/laguna-s-2.1` | — |
| librarian / explorer / designer / observer | `poolside/laguna-xs-2.1` | — |
| oracle / fixer / council | `poolside/laguna-s-2.1` | (α XS, β S) |

Fallback chains: each role falls back to the other Laguna size (`_tiers.poolside.fallback` — XS roles → `poolside/laguna-s-2.1`, S roles, including orchestrator → `poolside/laguna-xs-2.1`). OpenRouter-hosted `:free` twins are included in free-tier catalogue composition by default; set `DOTFILES_LITELLM_INCLUDE_OPENROUTER_FREE_TWINS=0` to exclude them. They are OpenRouter routes, not Poolside-server-of-record routes.

### OpenCode Zen Free Tier (`omo-slim-opencode-zen-free`)

This preset is dynamically composed from fresh catalogue snapshots and route evidence at generation time; it is not a static archived selection. Missing, stale, malformed or unqualified evidence causes selection to fail closed rather than silently substituting a paid route. Free classification is provenance and catalogue policy metadata, not a request-time zero-charge guarantee. This update does not assert that live catalogues or routes were verified. `opencode/big-pickle` is a dated owner-authorized always-free exception (2026-10-27), not a name-based rule:

| Role | Model | Variant / Temp |
|------|-------|----------------|
| orchestrator | `mimo-v2.6-flash-free` | high, temp 0.4 |
| oracle | `big-pickle` | max, temp 0.4 |
| librarian / explorer | `nemotron-3.5-lightning-free` | default variant, temp 0.2 |
| designer | `deepseek-v4.1-flash-free` | medium, temp 0.3 |
| fixer | `deepseek-v4.1-flash-free` | high, temp 0.2 |
| observer | `nemotron-3.5-super-vl-free` | low, temp 0.2 |
| council | `big-pickle` | max (α big-pickle, β mimo-v2.6-flash-free, γ deepseek-v4.1-flash-free) |

The configured fallback chains for this preset are empty (`[]`). The new free-model entries are **candidate preferences**, not evidence of authenticated inference, free billing or actual tool/image support. The dynamic-free resolver requires fresh endpoint-scoped classification and capability evidence before adopting them.

Historical probes of MiMo 2.6 image requests failed or timed out; it is no longer assigned to designer/council. Muse is a Meta **contributor tier** that may train on supplied data; it is no longer selected here. Do not send confidential code or screenshots to contributor routes without explicit acceptance (see [docs/opencode.md](opencode.md)).

### Free Cross-Provider Tier (`free`)

The `free` preset is dynamically composed from fresh catalogue snapshots and route evidence at generation time. It selects qualifying candidates across supported providers, with upstream-deduplicated role fallbacks. Refresh IDs through the [`free-preset` skill](../configs/skills/free-preset/SKILL.md). Missing, stale, malformed or unqualified evidence refuses selection; it does not silently exempt or replace a route. This is not request-time billing or entitlement enforcement: [#87](https://github.com/randytarampi/dotfiles/issues/87) closed only its pure E1.0 policy contract with no account-qualified route, while [#211](https://github.com/randytarampi/dotfiles/issues/211) remains open for trusted account evidence, real pre-send guards and paid-egress denial tests. No live availability is asserted here. The owner-approved E1.0 account-specific admission contract and current UNKNOWN candidate matrix are in [strict-free-admission.md](strict-free-admission.md); the dependent [#211](https://github.com/randytarampi/dotfiles/issues/211) must still guard the real request boundary.

**Scheduled discovery is advisory.** The WOOFBOT `free-model-candidates.json` draft lists observed OpenCode candidates and curated deltas, while recording other supported providers as `not_assessed`. It does not replace the runtime evidence resolver, which requires fresh provider/credential-bound routes and role capability checks across provider boundaries. Nor does it guarantee no-charge inference; request-time enforcement is tracked in [#211](https://github.com/randytarampi/dotfiles/issues/211), not the closed E1.0 policy-only [#87](https://github.com/randytarampi/dotfiles/issues/87).

Its explicit observer is `google/gemini-3.8-flash`. The former Zen MiMo image fallback was removed after live image probes failed; local vision alternatives are appended when available. It does not send this preset's observer images to a contributor-tier model.

| Role | Model | Variant / Temp |
|------|-------|----------------|
| orchestrator | `big-pickle` | high, temp 0.4 |
| oracle | `big-pickle` | max, temp 0.4 |
| librarian | `gemini-3.5-flash-lite` | temp 0.2 |
| explorer | `opencode/nemotron-3.5-lightning-free` | temp 0.2 |
| designer | `gemini-3.8-flash` | medium, temp 0.3 |
| fixer | `nemotron-3.5-lightning-free` | high, temp 0.2 |
| observer | `gemini-3.8-flash` | low, temp 0.2 |
| council | `big-pickle` | max |

### Pro Tier (`pro`)

Ollama Cloud budget preset using the approved Anthropic-to-Ollama Cloud cost-tier alignment:

Both `pro` and `pro-plus` now select `deepseek-v4.1-flash` as the orchestrator at the existing `max` reasoning effort. This changes only their primary orchestration model: specialist assignments, council seats and orchestrator fallback chains remain unchanged. The promotion is a source configuration change, not evidence of installed-client capability or superior task outcomes.

| Role | Model | Variant |
|------|-------|---------|
| orchestrator | `deepseek-v4.1-flash` | max |
| oracle | `kimi-k3.1-pro` | max |
| librarian | `gemma4:31b` | low |
| explorer | `gemma4:31b` | low |
| designer | `glm-5.4` | medium |
| fixer | `kimi-k2.7-code` | high |
| observer | `gemma4:31b` | low |
| council | `glm-5.4` | high |

Kimi K3.1 Pro replaces K3 in the oracle and council-gamma seats. Ollama's published pricing is $2 input / $0.20 cached / $10 output per million tokens, versus K3 at $3 / $0.30 / $15. Ollama advertises 1M context, text/image input and tools, but installed OpenCode inference and gateway twins still require authenticated checks. K3 remains catalogued for manual rollback; it is not a strict-free or automatic fallback.

Fallbacks are provider-deduplicated and retain one best alternative per role. The `pro` observer is `gemma4:31b`; the `pro-plus` observer is `openai/gpt-6-luna`, both with low variant. Pro fallbacks are `glm-5.4` for orchestrator/oracle, `deepseek-v4.1-flash` for librarian/explorer/designer, `deepseek-v4.1-flash` for fixer, and `glm-5.4` for observer.

### Pro-Plus Tier (`pro-plus`)

| Role | Model | Variant |
|------|-------|---------|
| orchestrator | `deepseek-v4.1-flash` | max |
| oracle | `gpt-6.2-sol` | high |
| librarian / explorer | `gpt-6-luna` | low |
| designer | `gpt-6-luna` | medium |
| fixer | `gpt-6-luna` | medium |
| observer | `gpt-6-luna` | low |
| council | `glm-5.4` | high |

Council seats are α `ollama-cloud/deepseek-v4.1-flash`, β `openai/gpt-6.2-sol`, and γ `openai/gpt-6-luna` (model-default variants). Fallbacks are `openai/gpt-6.2-sol` for orchestrator, `ollama-cloud/glm-5.4` for oracle, `ollama-cloud/deepseek-v4.1-flash` for librarian/explorer, `ollama-cloud/kimi-k2.7-code` for fixer, and `ollama-cloud/glm-5.4` for designer/observer.

### Pro-Plus-Anthropic Tier (`pro-plus-anthropic`)

| Role | Model | Variant |
|------|-------|---------|
| orchestrator | `claude-sonnet-5-6` | — |
| oracle | `claude-fable-5-2` | xhigh |
| librarian | `gpt-6-luna` | low |
| explorer | `claude-haiku-5-5` | low |
| designer | `claude-sonnet-5-6` | medium |
| fixer | `gpt-6-luna` | high |
| observer | `claude-haiku-5-5` | low |
| council | `glm-5.4` | high |

Council seats are α `ollama-cloud/deepseek-v4.1-flash`, β `openai/gpt-6.2-sol`, and γ `anthropic/claude-sonnet-5-6` (model-default variants). Fallbacks follow the configured cross-provider chains: `gpt-6.2-sol` then `ollama-cloud/glm-5.4` for orchestrator; Sol then `ollama-cloud/glm-5.4` for oracle; Haiku 5.5 then `ollama-cloud/deepseek-v4.1-flash` for librarian; Luna then `ollama-cloud/deepseek-v4.1-flash` for explorer; Haiku 5.5 then `ollama-cloud/kimi-k2.7-code` for fixer; Luna then `ollama-cloud/glm-5.4` for designer; and Luna then `ollama-cloud/glm-5.4` for observer.

### Anthropic Tier (`anthropic`)

Anthropic-only preset with no OpenAI or Ollama Cloud providers:

| Role | Model | Variant |
|------|-------|---------|
| orchestrator | `claude-sonnet-5-6` | — |
| oracle | `claude-fable-5-2` | xhigh |
| librarian | `claude-haiku-5-5` | low |
| explorer | `claude-haiku-5-5` | low |
| designer | `claude-sonnet-5-6` | medium |
| fixer | `claude-haiku-5-5` | high |
| observer | `claude-haiku-5-5` | low |

Council agent is defined inside each preset's agent list; alpha `claude-fable-5-2`, beta `claude-sonnet-5-6`, gamma `claude-opus-5-6`. Council synthesizer uses `claude-opus-5-6` with xhigh variant. Orchestrator uses `claude-sonnet-5-6` (swapped from opus for cost optimization). The configured orchestrator/oracle rollback is the previous Opus generation (`claude-opus-5-5`); other roles have empty fallback arrays, and local Ollama/oMLX models are appended automatically unless `--no-local-fallbacks` is passed.

Fable 5.2 migration acceptance is separate from catalogue and configuration checks. Follow the [migration guide](https://platform.claude.com/docs/en/models/fable-5-2/migration-guide): use adaptive thinking, supported effort and automatic or disabled tool selection; do not send sampling overrides, manual/disabled thinking or assistant prefills. On the exact installed client and authenticated route, exercise an unchanged-history tool continuation, changed earlier messages/system/tools, compaction, interrupted streams and model/account switches. Distinguish invalid requests from entitlement and transport failures; do not repeatedly retry a permanent 400. Qualify Junie through Meridian's translated Messages request, not just its profile field, and check LiteLLM accounting and the account's required retention policy. The 5.1 manual rollback may require a fresh session or supported history reconstruction. No live acceptance is implied by these selectors.

### Plus-Anthropic Tier (`plus-anthropic`)

OpenAI + Anthropic preset with no Ollama Cloud providers:

| Role | Model | Variant |
|------|-------|---------|
| orchestrator | `openai/gpt-6.1-terra` | high |
| oracle | `anthropic/claude-fable-5-2` | xhigh |
| librarian | `openai/gpt-6-luna` | low |
| explorer | `anthropic/claude-haiku-5-5` | low |
| designer | `anthropic/claude-sonnet-5-6` | medium |
| fixer | `anthropic/claude-haiku-5-5` | high |
| observer | `anthropic/claude-haiku-5-5` | low |
| council | `anthropic/claude-opus-5-6` | xhigh |

Council agent is defined inside each preset's agent list; alpha `claude-fable-5-2`, beta `gpt-6.1-terra` (high), gamma `gpt-6.2-sol`. Council synthesizer uses `claude-opus-5-6` with xhigh variant; its configured council fallback is `anthropic/claude-sonnet-5-6`. Fallback chains mix OpenAI + Anthropic models per role — local Ollama/oMLX models are appended automatically unless `--no-local-fallbacks` is passed.

### Plus Tier (`plus`)

OpenAI-only preset with Terra orchestration and design, and Sol oracle and council synthesis:

| Role | Model | Variant |
|------|-------|---------|
| orchestrator | `openai/gpt-6.1-terra` | high |
| oracle | `openai/gpt-6.2-sol` | high |
| librarian / explorer | `openai/gpt-6-luna` | low |
| designer | `openai/gpt-6.1-terra` | medium |
| fixer | `openai/gpt-6-luna` | medium |
| observer | `openai/gpt-6.1-terra` | low |
| council | `openai/gpt-6.2-sol` | high (α terra, β sol, γ 6.3 astra) |

The **primary oracle is `openai/gpt-6.2-sol`**, not Astra. If the oracle fails, its configured fallback is `openai/gpt-6.3-astra`. Separately, the Terra orchestrator falls back to Sol, and Terra designer/observer fall back to Luna. Other chains are defined per role in `oh-my-opencode-slim.json`.

Local-tier oracle/council variants retain `max`. Qwen4's native effort protocol needs installed-client verification; abstract registry variants are not automatically translated.

### Local Tier (`local`)

Balanced offline preset using reasoning + code-gen + lightweight + vision:

| Role | Placeholder | Variant | Resolves to |
|------|-------------|---------|-------------|
| orchestrator | `_local:code-gen` | medium | Best local code-gen model |
| oracle | `_local:reasoning` | max | Best local reasoning model |
| librarian | `_local:lightweight` | low | Best local lightweight model |
| explorer | `_local:lightweight` | low | Best local lightweight model |
| designer | `_local:code-gen` | medium | Best local code-gen model |
| fixer | `_local:code-gen` | high | Best local code-gen model |
| observer | `_local:vision` | low | Best local vision-capable lightweight model |

Council synthesizer: `_local:reasoning`, max. Individual councillors α `_local:reasoning`, β `_local:code-gen`, γ `_local:lightweight`: no variant override (model default). Best for balanced offline use with 3-party council diversity across model categories.

Resolved local values are oMLX served aliases when the pool prefers oMLX (`omlx/qwen4`, `omlx/flint`, …), or the corresponding Ollama tag on an Ollama-only host. Each role also materializes an ordered runtime chain of up to three servable candidates (see [Runtime fallback chains](#tier-definitions)). If a configured override, an alias, or an external-drive model is unavailable, OMO-Slim advances to the next chain entry instead of failing the role.

### Local-Solo Tier (`local-solo`)

Single-model preset using one omnicapable model for all roles:

| Role | Placeholder | Variant | Resolves to |
|------|-------------|---------|-------------|
| orchestrator | `_local:solo` | medium | Best local solo model |
| oracle | `_local:solo` | max | Best local solo model |
| librarian | `_local:solo` | low | Best local solo model |
| explorer | `_local:solo` | low | Best local solo model |
| designer | `_local:solo` | medium | Best local solo model |
| fixer | `_local:solo` | high | Best local solo model |
| observer | `_local:solo` | low | Best local solo model |

Council synthesizer: `_local:solo`, max. Individual councillors α `_local:solo`, β `_local:solo`, γ `_local:solo`: no variant override (model default). If no four-capability solo candidate exists, the resolver may use a text-only code-gen fallback for the solo placeholder. This is degraded text operation, not a qualified visual route. Use `local` with a separately eligible observer or an explicit owner override before image work. Solo is manual-only and, like `local`, materializes an ordered fallback chain from the solo candidate pool when more than one omnicapable model is servable.

> [!NOTE]
> Solo models require all four capabilities: completion + thinking + tools + vision. This maximizes per-request quality but needs enough VRAM. Users with limited VRAM should use `local`.

### MoE Code-Gen Reuse Across Tools

For every `local*` tier, OpenCode (via `configure-opencode-tier.py`), Junie (via `generate-jetbrains-profiles.py`), and Pi (via `configure-pi.py`) pass `moe_codegen_reuse=True` to `resolve_roles_from_list`. When the selected code-gen model is MoE and vision-capable (for example, `ornith-1.5:35b` or the oMLX alias `qwen4`), one model serves code-gen, lightweight, and vision roles; OMO-Slim's runtime chain for a reused role still carries the next-ranked candidates from that role's own category, so a failed reuse model can fall through without reloading the same model. Thus librarian, explorer, and observer — along with Pi's researcher and scout built-ins — use the same MoE model. Pi's code reviewer inherits the configured Pi default in fresh configurations (existing reviewer overrides are preserved). It is not a vision agent.

In Junie's local groups, `fasterModel: _local:lightweight` consequently resolves to the code-gen model under reuse, so primary and faster model can be the same. This is intentional: it minimizes the number of loaded models.

The optional `--min-reasoning-embedding N` filter is forwarded consistently to OpenCode, Junie, and Pi, excluding reasoning models with thinner embeddings than `N`. It can also be set with `DOTFILES_MIN_REASONING_EMBEDDING`.

---

## Local Model Classification

**Optional source-neutral evidence ranking:** The evidence adapters are research tools until measured host acceptance; prefer the native `DOTFILES_CATEGORY_MODELS` and `DOTFILES_ROLE_MODELS` override controls for stable fleets. If an API credential is absent or expired, local role resolution is still offline and keeps the original heuristic order. See [model-updates.md](model-updates.md#21-november-2026-shadow-comparison-and-read-only-mapping).  Run `python3 scripts/configure-opencode-tier.py --preset local --dry-run --model-evidence shadow`; only `off|shadow` is shipped, and it cannot alter generated assignments. Shared voice/local-engine discovery is never implicitly re-ranked. A shadow outcome of `no-qualified-pair` may indicate missing snapshots, mismatched scales or insufficient exact mappings, while `same-order` means a comparison was made and agreed with the baseline; the diagnostics show the outcome, counts and the chosen source/metric, without publishing scores.  The former `DOTFILES_USE_MODEL_EVIDENCE_RANKING=1` is ignored. Use owner-reviewed, exact model identities in private `~/.config/dotfiles/model-evidence-map.json` (override via `DOTFILES_MODEL_EVIDENCE_MAP`). Artificial Analysis Free contributes its versioned **Intelligence** score to reasoning only: its Coding and Agentic fields are now always null. Additional benchmark evidence is read offline from `~/.cache/dotfiles/model-evidence/sources/<source>.json`, each with a source, metric, scale, timestamp and observed model IDs. The resolver prioritizes task-specific evidence; never mixes scales, assumes that a hosted checkpoint equals a quantized local copy, or treats scores as proof of inference capability or cost-free entitlement. Unmatched models retain their positions; `quiet` remains resource-first. See [model-updates.md](model-updates.md).

Placeholders are resolved by `scripts/lib/tier_registry.py` (consuming `oh-my-opencode-slim.json` presets) using model name heuristics, size rules, `ollama show` parameter counts, capability-aware classification, and density-aware sorting:
- **reasoning**: models containing `r1`, `reasoning`, `deep-think`, `think`, `qwq`, `reflection`
- **code-gen**: name-qualified families include legacy `coder`, `code`, `devstral`, `codestral`, `laguna`, `ornith`, `mellum` plus Qwen4, Flint, Inkling, ERNIE, DeepSeek, Hy4, GLM, Qwen3, Agents, Glimmer, Hy3 and North. Newly included families require selected-engine completion, thinking and tools metadata. Explicit tool denial overrides conflicting evidence; inferred tool support from oMLX model typing alone is unknown for these families. An owner-run [local capability probe](omlx.md#owner-qualified-tool-and-thinking-capabilities) can supply exact, expiring evidence when engine metadata is incomplete; it accepts the served alias or the canonical id and is not inferred support. Missing evidence stays fail-closed: the model is not admitted to the role. A candidate with completion, tools and vision but no thinking is observer-only. Family matching uses the model basename; established coder and Qwen3.x policy is retained. Actual inference still needs host tests.
- **lightweight**: models containing `mini`, `small`, `tiny`, `phi`, `gemma:2`, `gemma3`, `smol`
- **vision**: vision-capable lightweight models, plus newly admitted families with selected-engine completion, tools and vision; the latter need not support thinking
- **audio**: any classified chat model that also has the `audio` capability (from `ollama show` or oMLX typing) and `completion`. `audio` means the model accepts audio input in a chat completion (hearing); tool support is not required. Speech services carry `stt`/`tts`, resolve through the speech-service discovery, and never enter this bucket.
- **solo**: models with all four capabilities (`completion` + `thinking` + `tools` + `vision`), purely capability-based (no name heuristics), sorted by density-aware key (dense > MoE, then embedding_length, then param count)

Indexed placeholders (`_local:<category>_2`) resolve to the second-best model in a category, ensuring council diversity. For example, `_local:code-gen_2` gives a different model from `_local:code-gen` when multiple code-gen models are available, or falls back to the second-best reasoning model if code-gen only has one entry.

Additional classification rules (applied after name heuristics):
- **Size rule**: models with `ollama list` SIZE < 12 GB are classified as `lightweight`
- **`ollama show` parameter-based**: unclassified models (≥ 12 GB, no name heuristic match) are classified via `ollama show` parameter count — parameters ≥ 7B → reasoning, parameters < 7B → code-gen (not lightweight)
- **oMLX parity**: oMLX-served models classify on the same basis as Ollama models — discovery carries real `size_gb` (from the server's `estimated_size`), MLX-style names (`Qwen3.8-27B-MLX-4bit`) parse through the same first-size-token rule as colon tags (`qwen3.8:27b-mlx` → 27; quant suffixes like `4bit`/`8bit` never match), and MoE status is read from the model's own `config.json` expert counts (`num_experts`, `n_routed_experts`, `num_local_experts`, including nested `text_config`) when server metadata omits it, with an `A<n>B` name-marker fallback, so density-aware sorting works identically. The merged local pool prefers the oMLX entry for engine-equivalent models — same normalized `(family, params)` identity, e.g. `omlx/gemma-4-12B-it-MLX-8bit` over `ollama/gemma4:12b-mxfp8` — while distinct models from both engines are kept. Discovery records the **served alias** as `name` and keeps the canonical checkpoint id as `canonical_model`, so the pool never carries an alias and its canonical form twice: an explicit canonical override resolves through `/v1/models/status`'s `model_alias`, and canonical ids remain available for dedupe and diagnostics. A canonical checkpoint that is still visible but no longer aliased remains usable under its canonical id.
- **Service modalities**: `embedding`, `reranker`, `decision`, and speech-service (`audio_stt`/`audio_tts`) models are service types, never chat seats. Curated local preferences select `cohere-transcribe` over `qwen3-asr` for STT, `qwen3-tts` over `qwen3-tts-12hz` for TTS, `jina-reranker` over `jina-reranker-v3`/`jina-reranker-v3.5-mlx` for reranking, and `embeddinggemma-2` for embeddings. The exact served alias outranks its canonical checkpoint in ties, so `omlx/qwen3-tts` and `omlx/jina-reranker` are logged and emitted first. When the preferred replacement is actually served, its duplicate canonical spelling is suppressed from the generated gateway catalogue so client selection cannot drift back; the distinct `qwen3-asr` checkpoint stays published as the STT fallback when the replacement is Cohere, while other preferred replacements suppress their predecessor only when it is actually served. When the replacement is absent, the predecessor stays published as the last resort. Paseo and Open WebUI consume the same gateway speech aliases; their persisted speech routes must match or the generators refuse drift. `clef-2`/`clef` are decision models on Ollama's System One API, not Chat Completions models, and must never be assigned a chat role.
- **Capability filtering**: after initial classification, each category is filtered by required capabilities parsed from `ollama show`:
  - `reasoning` requires `thinking` + `tools`
  - `code-gen`: established name-qualified models retain their permissive completion contract; newly admitted families require selected-engine completion, thinking and tools; models classified via size/fallback rules require thinking and completion
  - `lightweight` requires `tools`
  - `vision` requires tools and vision; newly admitted families also require completion
  - `audio` requires `completion` + `audio`; tools are not required for hearing. It is not limited to the lightweight bucket.
  - `solo` requires `completion` + `thinking` + `tools` + `vision` (no name heuristics)
- **Media evidence**: a fresh failed sight result removes `vision` from the candidate's capabilities, so it leaves the `vision` and `solo` candidate buckets; a passed result never adds a missing capability. A degraded text-only fallback can still assign the model by design. Acoustic evidence does not change tier selection. See [media.md](media.md).
- **Cross-category promotion**: models name-heuristically routed to `code-gen` but with `thinking` + `tools` capabilities are also added to the `reasoning` bucket. This lets dense coding/general models (e.g. `qwen3.6:27b-coding-nvfp4`) serve as `reasoning_2`/`reasoning_3` when their embedding and density justify it, without losing their primary category assignment. Lightweight models are **not** promoted — they are small by definition and should not serve as reasoning models when larger models are available.
- **Density-aware sorting** (reasoning + solo only): after capability filtering, models are sorted by `(non_lightweight_first, dense_first, embedding_length, param_count)` descending. Lightweight-origin models sort last so a 9B lightweight model never outranks a 35B for deep reasoning. Among non-lightweight models, dense (non-MoE) models rank above MoE models of equal or larger parameter count, and higher embedding dimensions rank above lower. This prevents thin-embedding MoE models from outranking denser models for deep reasoning. `code-gen` and `lightweight` keep the param-count sort (MoE breadth helps code-gen diversity).
- **Embedding hard filter** (optional): `--min-reasoning-embedding N` (or `DOTFILES_MIN_REASONING_EMBEDDING=N` env var) excludes models with `embedding_length < N` from reasoning roles entirely. Default `0` = disabled. Models with unknown embedding_length are never filtered out. Useful to hard-exclude MoE models with very thin embeddings (e.g. `--min-reasoning-embedding 3200`).
- **Code-gen reuse**: if no code-gen model is found via name heuristic, the reasoning model is reused for code-gen roles
- **MoE code-gen reuse**: when `moe_codegen_reuse` is enabled for local* presets and the chosen code-gen model is MoE, it also serves librarian, explorer, and (when vision-capable) observer roles to minimize loaded models
- **Vision fallback**: if no vision-capable model exists, the best lightweight model is used with a warning
- **Indexed placeholders**: `_local:<category>_2` resolves to the second-best model in a category (e.g., `_local:code-gen_2` for council gamma diversity)

**Runtime warnings**: `configure-opencode-tier.py` warns when council councillors resolve to the same model (limited diversity), and reports total distinct models available across categories. These warnings are generated from the shared tier registry via `scripts/lib/tier_registry.py`.

Switch tier: `scripts/configure-opencode-tier.py --preset <tier>` (pro, pro-plus, pro-plus-anthropic, plus, plus-anthropic, anthropic, omo-slim-openai, omo-slim-thirty-dollars, omo-slim-forty-dollars, omo-slim-opencode-zen-free, cohere, poolside, free, local-quiet, local, local-loud, local-solo)

Local Ollama and, when enabled, oMLX models form the multi-provider local pool; oMLX wins engine-equivalent collisions by normalized identity, comparing the served alias **and** its canonical checkpoint id so an aliased oMLX model replaces the Ollama copy. oMLX metadata supplies context from `max_model_len`, and unknown model types fail closed rather than entering chat roles. Provider-prefixed assignments use `ollama/<model>` or `omlx/<model>`.

Default preset: auto-detected by `scripts/lib/tier_detect.sh` from provider access hints and healthy, opted-in local engines. An explicit `DOTFILES_OPENCODE_TIER` overrides detection. A CLI executable on `PATH` counts as a provider access *hint*, not proof of an authenticated session or usable API entitlement. The order below is authoritative for the shared shell detector:

| Available signals (first matching rule wins) | Selected preset |
|---|---|
| Ollama Cloud + OpenAI + Anthropic | `pro-plus-anthropic` |
| Ollama Cloud + OpenAI | `pro-plus` |
| Ollama Cloud + Anthropic | `pro-plus-anthropic` |
| Ollama Cloud alone | `pro` |
| OpenAI + Anthropic, without Ollama Cloud | `plus-anthropic` |
| OpenAI alone | `plus` |
| Anthropic alone | `anthropic` |
| Eligible Ollama or gated oMLX local engine | `local` |
| No qualifying signals | `pro` |

**Probe versus selection:** `scripts/lib/tier_detect.sh` sets `_has_ollama=true` only when `DOTFILES_USE_LOCAL_OLLAMA` is exactly `1` (default), the `ollama` executable is on PATH and `ollama list` succeeds. The later `local` selection condition accepts `1` or `true`, but `true` alone cannot pass the earlier Ollama probe. The detector sets `_has_omlx=true` when `DOTFILES_RUN_OMLX_SETUP=1`, `curl` is available and the configured oMLX `/health` request succeeds; this health signal does **not** depend on `DOTFILES_USE_LOCAL_OMLX`. Only the later `local` selection condition additionally requires `DOTFILES_USE_LOCAL_OMLX=1` or `true` (default `1`). Cloud provider signals take precedence over either local engine. Explicit tier overrides bypass auto-detection; their actual runtime eligibility is a separate configuration concern. Local-solo is manual-only (set via `DOTFILES_OPENCODE_TIER`). Legacy local-pro, local-mini and local-nano names are **rejected at runtime** as of the [#380](https://github.com/randytarampi/dotfiles/issues/380) removal. Global persisted selectors migrate one-way to `local` through the shared migration mapping (`make migrate-preview`, then an explicitly authorized `make migrate`). For project selectors (`DOTFILES_PROJECT_PRESET`, `DOTFILES_PROJECT_LOCAL_FALLBACK_PRESET`), preview and back up the applicable `.opencode/.env` or `.opencode/.env.local` and explicitly replace the retired literal with `local`; update exported selectors or CLI arguments likewise. The project entry point rejects these three retired values before configuration writes. Other historical preset migrations are unchanged.

### Model Classification Summary Table

| Role Category | Name Patterns | Required Capabilities | Fallback Priority |
|---------------|---------------------------------------------------------------|----------------------|-------------------|
| reasoning | `r1`, `reasoning`, `deep-think`, `think`, `qwq`, `reflection` | `thinking` + `tools` | oracle |
| code-gen | `coder`, `code`, `coding`, `devstral`, `codestral`, `laguna`, `ornith` | `thinking` + `completion` (name-qualified bypass) | orchestrator, fixer, designer |
| lightweight | `mini`, `small`, `tiny`, `phi`, `smol` | `tools` | librarian, explorer |
| vision | subset of lightweight with `vision` capability | `tools` + `vision` | observer |
| audio | classified chat models with `audio` (audio-input) capability | `completion` + `audio` | — |

> [!TIP]
> `reasoning` and `solo` use density-aware sorting: dense (non-MoE) models outrank MoE models, and higher `embedding_length` wins ties. Use `--min-reasoning-embedding N` to hard-exclude thin-embedding MoE models. `code-gen` and `lightweight` keep the param-count sort.

---

## Fallback Chains

There are two fallback mechanisms, and they are deliberately separate:

- **`_tiers.<tier>.fallback` chains** are the source-of-truth provider fallbacks for cloud tiers (orchestrator, oracle, librarian, explorer, fixer, designer). The `anthropic` tier has orchestrator and oracle entries; the `plus-anthropic` tier mixes OpenAI + Anthropic; `omo-slim-openai`/`omo-slim-thirty-dollars` fall back to OpenCode Zen; `omo-slim-opencode-zen-free` configures none; `free` uses cross-provider OpenCode Zen + Google fallbacks. Entries within one chain use distinct providers (invariant 7 in [scripts/verify-slim-invariants.py](../scripts/verify-slim-invariants.py)).
- **Ordered `model` arrays** are the local runtime fallback. Every `local*` preset's source `_tiers.fallback` stays empty; instead `configure-opencode-tier.py` materializes up to three servable, best-first candidates per role into the preset's `model` array. OMO-Slim 3.0.10 advances to the next entry on failure. A single-candidate role remains a string, and council seats (alpha/beta/gamma) remain single-model for diversity. This covers a model or its external model directory disappearing at runtime; it cannot cover a model absent when the preset was generated.

---

## Local Ollama Fallback Policy

For cloud tiers, discovered local Ollama/oMLX models are appended to the `_tiers` fallback chains by default; use `--no-local-fallbacks` to omit them. For local presets the same discovery pool instead feeds the materialized runtime `model` arrays described above, and `--no-local-fallbacks` is ignored.

### Fallback Preset Selection (`--local-fallback-preset`)

By default, non-local tiers use the `local` tier's placeholder definitions to determine which local model categories to append to fallback chains. Use `--local-fallback-preset` to specify a different tier whose placeholders drive fallback selection:

```bash
```

For local tiers, `--local-fallback-preset` defaults to the current tier. For non-local tiers, it defaults to `local`.

### Category Overrides (`--category-model`)

Use `--category-model` to override which model fills a specific placeholder category slot, without changing the entire preset. This is a category→model override applied before role-level overrides:

```bash
# Use a specific model for the vision placeholder
scripts/configure-opencode-tier.py --category-model vision=omlx/lfm3-omni --preset pro-plus

# Multiple overrides
scripts/configure-opencode-tier.py --category-model vision=omlx/lfm3-omni --category-model reasoning=omlx/qwen4 --preset pro-plus
```

Format: `--category-model <category>=<model>` where the left side is one of `reasoning`, `code-gen`, `lightweight`, `vision` and the right side is a model name (e.g., `omlx/qwen4`).

### Role Model Overrides (`--role-model`)

Use `--role-model` to replace the primary model for a specific agent role. This is a role-level override applied after category overrides:

```bash
scripts/configure-opencode-tier.py --role-model observer=omlx/lfm3-omni --preset pro-plus
```

Format: `--role-model <role>=<model>` or `--role-model <role>@<pattern>=<model>` where role is one of `orchestrator`, `oracle`, `librarian`, `explorer`, `fixer`, `designer`, `observer`; patterns are tier-name globs matched against the requested `--preset`, such as `orchestrator@local*=ollama/model`. Unscoped entries continue to apply to every preset.

When switching to a cloud preset, local-role diagnostics and fallback chains show the unmodified local discovery mapping if a scoped override does not match the requested preset. An override selector is matched **once** against the canonical requested preset, not against a separate `--local-fallback-preset` used for model discovery. The matching selector is then consumed as a plain role override in Pi and voice where the resolution preset can differ; a nonmatching scoped override never becomes active merely because its target model happens to match the discovery result. Multiple matching overrides for one role retain their original input order, so the last matching assignment wins, as with unscoped overrides. The active-role log always reports the actual model regardless of skipped scoped entries.

Role and category overrides set the role's primary model; local fallback appending then adds alternatives. For a local preset, an explicit local role override is a hint rather than a hard dependency: a canonical checkpoint name is promoted through its served alias when that alias is servable, while an unservable name is logged and dropped so the ranked category winner remains primary.

**Local override anchoring (default).** In a local preset, a servable local role override is also a **loaded-set anchor**: the generator adds it as the primary for every category it can serve — code-gen provenance, completion+thinking+tools for reasoning, tools for lightweight, tools+vision for vision, and all four for solo — before role mapping. This prevents loading a smaller profile winner alongside the pinned model. Explicit category overrides are protected and still win. For example, `observer=omlx/qwen4` makes `local-quiet` use Qwen4 for orchestrator, oracle, librarian, explorer, designer, fixer and observer; the smaller Mellum models remain only as fallback-chain alternatives. The expansion is logged as `Local override … anchors categories: …`. Set `DOTFILES_REUSE_LOCAL_OVERRIDES=0` to disable anchoring and keep role overrides strictly role-scoped.

### Override Order

Overrides are applied in this order:
1. **Discovery**: local Ollama/oMLX models are discovered and classified; oMLX served aliases carry their canonical checkpoint id
2. **Category overrides** (`--category-model`): remap which category fills each placeholder slot
3. **Local override anchors**: for local presets, each servable local role override fills every compatible, non-protected category in that preset
4. **Role model overrides** (`--role-model`): replace which model fills each role's primary slot; for local presets, canonical names resolve to served aliases and unservable hints are skipped
5. **Fallback append/chains**: cloud tiers append matching local models to their fallback arrays; local presets materialize ordered `model` arrays from the same ranked pools

### Multi-Model Fallback Appending

When local models are appended to fallback chains, all indexed variants matching the role's category are included — not just the single best model. For example, if both `reasoning` and `reasoning_2` placeholders are populated, both models appear in the oracle fallback chain.

### Environment Variable Forwarding

The OpenCode configure script forwards these env vars to `configure-opencode.py`:
- `DOTFILES_LOCAL_FALLBACK_PRESET` → `--local-fallback-preset`
- `DOTFILES_CATEGORY_MODELS` → comma-separated `--category-model` args (e.g. `reasoning=code-gen,vision=lightweight`)
- `DOTFILES_ROLE_MODELS` → comma-separated `--role-model` args (e.g. `observer=omlx/lfm3-omni` or `orchestrator@local*=omlx/qwen4`, matched against the requested `--preset`); unscoped entries apply to every preset.
- `DOTFILES_REUSE_LOCAL_OVERRIDES` → `1` (default) lets a local preset's servable role override anchor every compatible category; `0` disables the expansion.

---

## Project Presets (Orthogonal to Global Tier)

`configure-project.py --preset <tier>` writes a **self-sufficient** project `opencode.json`. It derives the set of providers the preset references (via `get_preset_providers()` in `scripts/lib/opencode_config.py`) and emits a `provider` block for each — `openai`, `anthropic`, `ollama-cloud`, `ollama`, `opencode`, and/or `github-copilot` — rather than relying on the global `~/.config/opencode/opencode.json` to define them.

This makes project presets **orthogonal** to the global tier: a project using `--preset anthropic` works whether the global tier is `pro-plus-anthropic` (a superset) or `pro` (which globally disables Anthropic). The project config also resets `disabled_providers: []` so an unrelated global tier's `disabled_providers` cannot suppress the project's providers.

> [!NOTE]
> A project `opencode.json` is written only when the project actually overrides global defaults: a preset that differs from the active global tier (`preset` key in `~/.config/opencode/oh-my-opencode-slim.json`), or any `--local-fallback-*` inputs. Runs with no preset (or a same-tier preset) skip the file entirely and inherit the global config as-is. Per-key overrides (a single `model`, plugin, or permission) remain available as hand-authored minimal `opencode.json` files, which OpenCode merges over global.

> [!IMPORTANT]
> If you run `configure-opencode-tier.py` alone in a project (skipping the `opencode` step), the project-root `opencode.json` is not refreshed and may be missing providers the preset references. Always run `configure-project.py` (default steps include `opencode`) when switching to a preset orthogonal to the global tier.

---

## Ollama Cloud Models

Ollama Cloud presets use `deepseek-v4.1-flash`, `gemma4:31b`, `glm-5.4`, `kimi-k3.1-pro`, and `kimi-k2.7-code` — the exact set varies by tier and is defined in `oh-my-opencode-slim.json`. The live catalogue also carries `nemotron-3.5-super` and the `clef-2`/`clef` decision models; `clef-2` is **not** a Chat Completions model and is deliberately absent from the chat allowlist. Never assign it a chat seat, observer or council role. Ollama Cloud Pro accounts have a 3-slot concurrency limit (3 concurrent requests per account, regardless of how many distinct models are used). Model lists are not hardcoded in generated provider configuration; each gateway's `/v1/models` endpoint is the discovery source.

> [!IMPORTANT]
> All presets define an explicit observer, and observers may use Ollama Cloud models. `image_routing: "auto"` routes image attachments to the observer: the hook strips them from the main conversation and saves files to disk, so orchestrators never receive image bytes and accumulated-image payloads stay out of the main conversation (mitigating [anomalyco/opencode#43119](https://github.com/anomalyco/opencode/issues/43119)). Ollama Cloud catalog modalities are preserved for observer sessions.

## OpenAI Models (gpt-6 Generation)

The gpt-6 generation is the current OpenAI model line. Active roles vary by tier: `plus` uses Terra (high) for orchestration and Sol (high) for the oracle/synthesizer, while upstream-inspired OpenAI tiers use Sol for orchestration and the `$30`/`$40` tiers use Astra 6.3 for the oracle. Council members and designers have separate per-tier assignments:

| Model | Role | Description |
|-------|------|-------------|
| `gpt-6.3-astra` | Flagship | Current highest-capability reasoning/coding model (1.05M context, 128K max output); primary oracle in the `$30`/`$40` tiers and council astra seat. |
| `gpt-6.2-astra` | Previous flagship | Previous-generation Astra (same context and output caps); retained as a fallback/rollback id, not the `plus` primary oracle. |
| `gpt-6.2-sol` | Flagship | Oracle and council synthesizer for `plus`; orchestrator in upstream-inspired OpenAI presets. |
| `gpt-6.1-terra` | Efficient reasoning | `plus` and `plus-anthropic` orchestrator (high), `plus` designer (medium) and observer (low); Terra council seats use high. |
| `gpt-6-luna` | Efficient | Librarian/explorer/fixer and other tier-specific designer, observer and council roles. |
| `gpt-5.6-sol` | Legacy flagship | Retained only where explicitly configured as a degraded fallback; current oracle and council primaries use newer models. |
| `gpt-5.6-luna` | Legacy lightweight | Retained only where explicitly configured as a degraded fallback; current librarian, explorer, and fixer primaries use `gpt-6-luna`. |
| `gpt-5.6-terra` | Retired from OpenAI | Absent from OpenAI's live catalog (2026-10-01); Zen still serves it. OpenAI references have migrated to gpt-6.2-sol or gpt-6-luna by role. |

**Fallback chain**: `plus` Terra orchestrator falls back to `gpt-6.2-sol`, while its Sol oracle falls back to `gpt-6.3-astra`; `pro-plus` orchestrator falls back to `gpt-6.2-sol`, while `pro-plus-anthropic` uses `gpt-6.2-sol` before its retained Ollama Cloud fallback. The `omo-slim-openai` and `omo-slim-thirty-dollars` orchestrators fall back to verified Zen `big-pickle`; `omo-slim-opencode-zen-free` has empty configured fallback chains. Legacy gpt-5.5 references were curated out on 2026-10-26 (ChatGPT OAuth verification returns DEFERRED-entitlement; consumer retirement announced 2026-10-14); gpt-5.6-sol/luna references remain where explicitly configured. The remaining omo-slim-* observer and fixer fallbacks were retargeted off gpt-5.4-mini/gpt-5.3-codex on 2026-10-08 (gateway-unserved ids).

gpt-5.4 and gpt-5.4-mini were retired from Codex with ChatGPT sign-in on 2026-08-31 (OpenAI-directed replacement: gpt-5.4→gpt-5.6-terra, gpt-5.4-mini→gpt-5.6-luna). OpenAI API-key authentication is unaffected. As of 2026-10-01, gpt-5.6-terra is absent from OpenAI's live catalog and has been retired there; OpenCode Zen continues to serve it. Its OpenAI-side assignments have moved to gpt-6.2-sol/luna. The gpt-5.6-sol and gpt-5.6-luna entries remain legacy references.

## Catalog Churn Management

Model catalogs are not stable. Two churn classes have bitten this repo already:

- **Free-tier churn** (fast): OpenCode Zen removed `x-preview-f-free` and `hy3-free` from its free catalog between 2026-08 and 2026-09, mid-changeset. Free IDs are promotional and disappear without notice — treat every `-free` reference as having a short expected lifespan.
- **Paid-generation churn**: model families get replaced (gpt-5.5 → gpt-5.6, glm-5.2 → glm-5.4). Anchored tiers survive because the replacement follows the same role profile; the danger is referencing a removed ID directly.

### Detection

The LiteLLM generator defaults to a **free catalogue scope** (`DOTFILES_LITELLM_CATALOGUE_SCOPE=free`): it enumerates curated catalogue selections plus OpenRouter `:free` ids. This catalogue scope is distinct from the disabled `free` preset and does not enable its selector choices or prove request-time cost. Set the scope to `full` to enumerate whole live catalogues (≈758 entries) instead of the free-scope set (≈180–220).

1. `make check-model-drift` — validates slim.json references against checked-in allowlists, probes live local Ollama and deployed Junie profile endpoints, and warns when the sync stamp is >14 days old (run as part of `make verify`; excluded from `ci-verify` because it needs live endpoints).
2. `opencode models <provider> --refresh` — the only authoritative view of a provider's *current* catalog (models.dev pages and OpenCode's local cache lag; both have shown stale IDs).
3. `make deploy` prints a staleness notice when the model-sync stamp is missing or old (written by `generate-jetbrains-profiles.py` on real runs).

### Replacement procedure (when a referenced ID disappears)

1. Confirm the exact model ID against the live catalogue for its provider (`opencode models <provider> --refresh`); a 401/403 or unavailable endpoint is **unknown**, not a match. Keep inner slashes and distinguish direct-provider IDs from LiteLLM aliases and local `:cloud`/`-cloud` stubs.
2. Match the role's capability profile, not just the name tier: context window, output cap, vision input, tool/reasoning support. Verify real inference, especially image input for observers. (Historical/retired example: `ling-3.0-flash-fin-free` had a 32K output cap and text-only input; MiMo 2.6 advertised image input but failed live probes, whereas Muse 1.3 accepted a harmless image.)
3. Update in lockstep: `oh-my-opencode-slim.json` (preset + fallbacks + council), the provider allowlist JSON, Junie/Pi/LiteLLM mappings, tier-registry tests, and the tier docs; see the complete [model update checklist](model-updates.md#checklist).
4. Re-run `make check-slim-invariants test-tier-registry check-model-drift`, inspect `check-model-drift.py --json` for unknowns, and dry-run `configure-opencode.py` for the affected preset. A matching catalogue listing still needs a harmless inference probe.
5. Record the churn event in [docs/model-updates.md](model-updates.md) (dated) — the removal history is the evidence base for judging how much trust a free tier deserves.

### Stability expectations by tier class

| Class | Tiers | Churn exposure | Policy |
|-------|-------|----------------|--------|
| Paid anchored | anthropic, omo-slim-openai, plus, plus-anthropic, pro-plus*, omo-slim-thirty-dollars | Low — generations replace each other, IDs persist | Re-anchor only on announced deprecations |
| Ollama Cloud | pro, pro-plus (ollama-cloud roles) | Medium — library tags evolve (`:cloud` aliases, dated variants) | Prefer stable aliases over dated tags; `check-model-drift` catches removals |
| Free/promotional | omo-slim-opencode-zen-free, free | High — IDs vanish without notice | Expect periodic re-anchoring; cross-provider fallbacks keep the tiers usable when free IDs die |

**Design rules that keep churn survivable** (already enforced):

- Invariant 1 keeps a primary out of its own chain, invariant 3 prevents repeats within a chain, and invariant 7 permits at most one fallback entry per provider. Local presets instead materialize ordered `model` arrays (also checked for duplicates and admission) so a failed local model can advance without a provider-diverse chain.
- Free-tier roles degrade to paid capacity rather than breaking.
- `muse-spark-1.3-contributor-free` and other contributor tiers may train on prompts, images and completions upstream — documented in the tier section above and [docs/opencode.md](opencode.md); treat contributor presets as non-confidential workflows.

## Council Synthesizers

The `council` key in each tier's `_tiers` block of `oh-my-opencode-slim.json` defines councillor presets and the council synthesizer model per tier. There is no separate council fallback key — synthesizer availability follows the provider:

- **pro**: synthesizer `glm-5.4` (high variant)
- **pro-plus**: synthesizer `glm-5.4` (high variant)
- **pro-plus-anthropic**: synthesizer `glm-5.4` (high variant)
- **plus**: synthesizer `gpt-6.2-sol` (high variant)
- **plus-anthropic**: synthesizer `claude-opus-5-6` (xhigh variant)
- **anthropic**: synthesizer `claude-opus-5-6` (xhigh variant)
- **omo-slim-openai / omo-slim-thirty-dollars**: synthesizer `gpt-6.2-sol` (high variant; councillors α sol, β 6.3 astra, γ luna)
- **omo-slim-opencode-zen-free**: synthesizer `big-pickle` (max variant; councillors α big-pickle, β mimo-v2.6-flash-free, γ deepseek-v4.1-flash-free)
- **free**: synthesizer `big-pickle` (max variant; councillors α big-pickle, β gemini-3.8-flash, γ nemotron-3.5-lightning-free)

Councillors are defined per tier under `council.presets` in `oh-my-opencode-slim.json` and applied automatically by `configure-opencode-tier.py`.

---

## Variant Policy

Variants control reasoning effort per agent role. They are set in `oh-my-opencode-slim.json` and passed through to the model provider. Valid variants: `low`, `medium`, `high`, `max`, `xhigh` (and no variant = model default).

**Role → variant conventions:**

| Role | Variant | Rationale |
|------|---------|-----------|
| orchestrator | model/tier-specific; Terra uses `high` | Coordination uses each preset's configured effort; Terra orchestration explicitly needs high |
| oracle | `max` or `xhigh` | Strategic advisor, needs deepest reasoning |
| council | same as oracle; GLM-5.4 councils use `high` | Configured as a preset agent; GLM-5.4 forces thinking, so its council synthesizer/councillor use `high` to control deliberation spend even when the oracle is `max` |
| librarian | `low` | Lookup/search, lightweight |
| explorer | `low` | Pattern matching, lightweight |
| designer | `medium` | Needs balance of creativity and precision |
| fixer | `high` (code-specialized) or `low` (general) | Execution focused |
| observer | `low` or none | Visual extraction, lightweight |

**Model-specific variant notes:**

| Model | Default behavior | Oracle variant | Notes |
|-------|-----------------|----------------|-------|
| `nemotron-3-ultra` | retired | — | Replaced in cloud council seats by `deepseek-v4.1-flash` |
| `minimax-m3` | standard | `low` | Vision+reasoning; last-resort fallback for observer |
| `claude-opus-5-6` | `high` | `xhigh` | Current Opus; defaults to high reasoning; anthropic council gamma/synthesizer (xhigh), anthropic-opus profile, `$40` orchestrator/designer |
| `claude-opus-5-5` | `high` | `xhigh` | Previous Opus; retained as the anthropic orchestrator/oracle rollback and a manually selectable legacy option |
| `claude-opus-4-8` | `high` | `xhigh` | Legacy model retained as a degraded fallback |
| `claude-opus-4-6` | standard | — | Legacy model retained in registry only; no active Anthropic preset roles |
| `claude-sonnet-5-6` | standard | — | Current Sonnet; orchestrator (no variant), designer (medium), anthropic/pro-plus-anthropic council beta or gamma (no variant), plus-anthropic council fallback |
| `claude-sonnet-5-5` | standard | — | Previous Sonnet; retained as a fallback/rollback id |
| `claude-fable-5-2` | adaptive thinking | `xhigh` | Oracle and council alpha; Fable 5.1 remains a manually selectable legacy option. Avoid non-default sampling and forced tool choice; check installed client requests. |
| `claude-haiku-4-5` | standard | `low/high` | Legacy model retained in the catalogue; no active preset roles |
| `claude-haiku-5-5` | standard | `low/high` | 1M context, 128K max output; librarian/explorer/observer use low, fixer uses high |
| `claude-sonnet-4-6` | standard | `high` | Legacy model used by anthropic-sonnet profile; no active Anthropic preset roles |
| `deepseek-v4-pro` | standard | `max` | Installed Cloud stub remains managed, but the bare direct LiteLLM alias is absent; no active tier role uses it. |
| `gpt-5.6-terra` | retired | — | Absent from OpenAI's live catalog since 2026-10-01; still served by OpenCode Zen |
| `gpt-6.1-terra` | standard | `high` | High for `plus`/`plus-anthropic` orchestrators and Terra council seats; `medium` for designer, `low` for observer |
| `gpt-6.2-sol` | standard | `high` | Current `plus` oracle and council synthesizer; upstream OpenAI orchestrator; gpt-5.6-sol remains a retained legacy fallback |
| `gpt-6-luna` | standard | `high` | Primary efficient/high-volume generation; librarian/explorer use low, fixer uses high; gpt-5.6-luna remains a retained legacy fallback |
| `gpt-5.6-sol` | standard | `high` | Retained legacy flagship fallback generation |
| `gpt-5.6-luna` | standard | `high` | Retained legacy efficient/high-volume fallback generation |
| `deepseek-v4-flash` | retired | — | Historical catalogue entry; removed from active registry |
| `glm-5.4` | standard | `high` | Active paid Ollama Cloud design, council synthesis and fallback model; GLM 5.3/Flash remain manually selectable from its catalogue. Z.ai documents a 744B Loop Transformer, `thinking.type` as `enabled`-only, and recommends `reasoning_effort: max`; output is $4.40/1M. Council synthesis and the GLM councillor now use `high` by owner decision to reduce deliberation spend; `max` remains available for targeted escalation. |
| `glm-5.2` | legacy manual | — | Retained for explicit model selection; no active paid preset role or automatic fallback |
| `glm-5.3` | legacy manual | — | Retained for explicit model selection; no active paid OMO-Slim preset or automatic fallback |
| `glm-5.3-flash` | legacy manual | — | Retained for explicit model selection and the Junie `ollama-cloud-glm` faster exception; no active paid OMO-Slim fallback |
| `kimi-k3.1-pro` | max | max | Reasoning effort defaults to max; council gamma uses max or no variant |
| `kimi-k2.6` | standard | none | Legacy model retained as a degraded fallback; upstream uses no variant for observer, `medium` for designer |
| `kimi-k2.7-code` | standard | none | Active pro-tier fixer and fallback in the other cloud presets; mandatory thinking (cannot disable) |
| `gpt-5.5` | retired | — | Flagship retired from the consumer API 2026-10-14; ChatGPT OAuth verification returns DEFERRED (entitlement). Preset β/γ and plus fixer/designer references retargeted to `gpt-5.6-sol` on 2026-10-26 |
| `gpt-6.3-astra` | standard | — | Current Astra; primary oracle in `omo-slim-thirty-dollars` and `omo-slim-forty-dollars`; council astra seats; `plus` oracle fallback; not the `plus` primary oracle |
| `gpt-6.2-astra` | standard | — | Previous-generation Astra retained as a fallback/rollback id |
| `deepseek-v4.1-flash` | standard | — | Active Ollama Cloud council/fallback model |
| `glm-5.1` | retired | — | Historical catalogue entry; removed from active registry |
| `nemotron-3-super` | standard | — | 120B total/12B active MoE; catalogue-only addition |
| `gpt-5.4` | standard | `high` | Retired from Codex (ChatGPT auth) 2026-08-31; plus council γ re-anchored to gpt-6-luna per OpenAI guidance; API-key use unaffected |
| `gpt-5.4-mini` | standard | `high` | Retired from Codex (ChatGPT auth) 2026-08-31; removed from plus librarian/explorer/observer chains and pro-plus-anthropic librarian fallback (OpenAI's mapped replacement gpt-5.6-luna is already those roles' primary); no longer referenced by slim fallbacks (retargeted to gpt-5.6-luna, 2026-10-08); API-key use unaffected |
| `gpt-5.4-nano` | standard | `high` | Legacy nano; now a degraded fallback when gpt-5.6-luna is unavailable |
