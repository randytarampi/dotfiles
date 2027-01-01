# Model Tiers & Selection Strategy

> Deep reference for tier definitions, model classification, fallback chains, and variant policy. The registry in `configs/opencode/oh-my-opencode-slim.json` is the source of truth for current role assignments; model transition history lives in [model-updates.md](model-updates.md). For the quick summary, see the Model Tiers section in [AGENTS.md](../AGENTS.md).


**Optional provider capacity:** Groq, Mistral, Cloudflare Workers AI and NVIDIA NIM are selectable as explicitly enabled inference routes, but they are not automatically additional models in the strict-free preset. See [optional-inference.md](optional-inference.md) for exact entitlement, LiteLLM scope and fallback constraints. The Zen-only tier remains Zen-only.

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
| **pro** | Ollama Cloud + OpenAI + Mistral Studio API | Flagship mixed-provider workflow (`max` without Anthropic) |
| **max** | Ollama Cloud + Mistral Studio API + OpenAI + Anthropic | Four-provider explicit opt-in workflow (`--preset max`; never auto-selected) |
| **ollama** | Ollama Cloud only | Explicit Ollama-only preset |
| **mistral** | Mistral Studio API (`mistral-large-4` (`mistral-large-4-0` alias), `mistral-small-latest`) | Mistral-first workflow; requires `MISTRAL_API_KEY`; US rejects this preset until a region-specific map exists |
| **ollama-mistral** | Ollama Cloud + Mistral Studio API | Ollama and Mistral workflow without OpenAI |
| **ollama-chatgpt** | Ollama Cloud + OpenAI (`gpt-6.2-sol`, `gpt-6-luna`) | General development |
| **ollama-chatgpt-anthropic** | Ollama Cloud + OpenAI + Anthropic | Heavy orchestration |
| **chatgpt** | OpenAI only (`gpt-6.2-sol`, `gpt-6-luna`) | OpenAI-first workflow |
| **chatgpt-anthropic** | OpenAI + Anthropic (no Ollama Cloud) | OpenAI + Anthropic hybrid |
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

The generated block below is the single exhaustive mapping of static registry assignments, temperatures, council seats, defaults and ordered fallbacks. Local `_local:*` placeholders resolve at host generation into ordered runtime arrays; dynamic `free` presets resolve from fresh evidence. It is not a live availability, billing or inference guarantee.

<!-- BEGIN GENERATED TIER REFERENCE (generated by scripts/verify-tier-docs.py --write; do not edit) -->
### Generated tier metadata

| Tier | Default council preset | Profile |
|---|---|---|
| `anthropic` | `anthropic` | — |
| `chatgpt` | `chatgpt` | — |
| `chatgpt-anthropic` | `chatgpt-anthropic` | — |
| `cohere` | `cohere` | — |
| `free` | `free` | — |
| `local` | `local` | `balanced` |
| `local-loud` | `local-loud` | `loud` |
| `local-quiet` | `local-quiet` | `quiet` |
| `local-solo` | `local-solo` | — |
| `max` | `max` | — |
| `mistral` | `mistral` | — |
| `ollama` | `ollama` | — |
| `ollama-chatgpt` | `ollama-chatgpt` | — |
| `ollama-chatgpt-anthropic` | `ollama-chatgpt-anthropic` | — |
| `ollama-mistral` | `ollama-mistral` | — |
| `omo-slim-forty-dollars` | `omo-slim-forty-dollars` | — |
| `omo-slim-openai` | `omo-slim-openai` | — |
| `omo-slim-opencode-zen-free` | `omo-slim-opencode-zen-free` | — |
| `omo-slim-thirty-dollars` | `omo-slim-thirty-dollars` | — |
| `poolside` | `poolside` | — |
| `pro` | `pro` | — |

### Generated role assignments

| Tier | Role | Model | Variant | Temperature |
|---|---|---|---|---|
| `anthropic` | `council` | `anthropic/claude-opus-5-6` | `xhigh` | — |
| `anthropic` | `designer` | `anthropic/claude-sonnet-5-6` | `medium` | — |
| `anthropic` | `explorer` | `anthropic/claude-haiku-5-5` | `low` | — |
| `anthropic` | `fixer` | `anthropic/claude-haiku-5-5` | `high` | — |
| `anthropic` | `librarian` | `anthropic/claude-haiku-5-5` | `low` | — |
| `anthropic` | `observer` | `anthropic/claude-haiku-5-5` | `low` | — |
| `anthropic` | `oracle` | `anthropic/claude-fable-5-2` | `xhigh` | — |
| `anthropic` | `orchestrator` | `anthropic/claude-sonnet-5-6` | — | — |
| `chatgpt` | `council` | `openai/gpt-6.2-sol` | `high` | — |
| `chatgpt` | `designer` | `openai/gpt-6.1-terra` | `medium` | — |
| `chatgpt` | `explorer` | `openai/gpt-6-luna` | `low` | — |
| `chatgpt` | `fixer` | `openai/gpt-6-luna` | `medium` | — |
| `chatgpt` | `librarian` | `openai/gpt-6-luna` | `low` | — |
| `chatgpt` | `observer` | `openai/gpt-6.1-terra` | `low` | — |
| `chatgpt` | `oracle` | `openai/gpt-6.2-sol` | `high` | — |
| `chatgpt` | `orchestrator` | `openai/gpt-6.1-terra` | `high` | — |
| `chatgpt-anthropic` | `council` | `anthropic/claude-opus-5-6` | `xhigh` | — |
| `chatgpt-anthropic` | `designer` | `anthropic/claude-sonnet-5-6` | `medium` | — |
| `chatgpt-anthropic` | `explorer` | `anthropic/claude-haiku-5-5` | `low` | — |
| `chatgpt-anthropic` | `fixer` | `anthropic/claude-haiku-5-5` | `high` | — |
| `chatgpt-anthropic` | `librarian` | `openai/gpt-6-luna` | `low` | — |
| `chatgpt-anthropic` | `observer` | `anthropic/claude-haiku-5-5` | `low` | — |
| `chatgpt-anthropic` | `oracle` | `anthropic/claude-fable-5-2` | `xhigh` | — |
| `chatgpt-anthropic` | `orchestrator` | `openai/gpt-6.1-terra` | `high` | — |
| `cohere` | `council` | `cohere/command-r-plus-08-2024` | — | — |
| `cohere` | `designer` | `cohere/command-a-03-2025` | — | — |
| `cohere` | `explorer` | `cohere/command-r-08-2024` | — | — |
| `cohere` | `fixer` | `cohere/command-a-03-2025` | — | — |
| `cohere` | `librarian` | `cohere/command-r-08-2024` | — | — |
| `cohere` | `observer` | `cohere/command-r-08-2024` | — | — |
| `cohere` | `oracle` | `cohere/command-r-plus-08-2024` | — | — |
| `cohere` | `orchestrator` | `cohere/command-a-03-2025` | — | — |
| `free` | `council` | `opencode/big-pickle` | `max` | — |
| `free` | `designer` | `google/gemini-3.8-flash` | `medium` | `0.3` |
| `free` | `explorer` | `opencode/nemotron-3.5-lightning-free` | — | `0.2` |
| `free` | `fixer` | `opencode/nemotron-3.5-lightning-free` | `high` | `0.2` |
| `free` | `librarian` | `google/gemini-3.5-flash-lite` | — | `0.2` |
| `free` | `observer` | `google/gemini-3.8-flash` | `low` | `0.2` |
| `free` | `oracle` | `opencode/big-pickle` | `max` | `0.4` |
| `free` | `orchestrator` | `opencode/big-pickle` | `high` | `0.4` |
| `local` | `council` | `_local:reasoning` | `max` | — |
| `local` | `designer` | `_local:code-gen` | `medium` | — |
| `local` | `explorer` | `_local:lightweight` | `low` | — |
| `local` | `fixer` | `_local:code-gen` | `high` | — |
| `local` | `librarian` | `_local:lightweight` | `low` | — |
| `local` | `observer` | `_local:vision` | `low` | — |
| `local` | `oracle` | `_local:reasoning` | `max` | — |
| `local` | `orchestrator` | `_local:code-gen` | `medium` | — |
| `local-loud` | `council` | `_local:reasoning` | `max` | — |
| `local-loud` | `designer` | `_local:code-gen` | `medium` | — |
| `local-loud` | `explorer` | `_local:lightweight` | `low` | — |
| `local-loud` | `fixer` | `_local:code-gen` | `high` | — |
| `local-loud` | `librarian` | `_local:lightweight` | `low` | — |
| `local-loud` | `observer` | `_local:vision` | `low` | — |
| `local-loud` | `oracle` | `_local:reasoning` | `max` | — |
| `local-loud` | `orchestrator` | `_local:code-gen` | `medium` | — |
| `local-quiet` | `council` | `_local:reasoning` | `max` | — |
| `local-quiet` | `designer` | `_local:code-gen` | `medium` | — |
| `local-quiet` | `explorer` | `_local:lightweight` | `low` | — |
| `local-quiet` | `fixer` | `_local:code-gen` | `high` | — |
| `local-quiet` | `librarian` | `_local:lightweight` | `low` | — |
| `local-quiet` | `observer` | `_local:vision` | `low` | — |
| `local-quiet` | `oracle` | `_local:reasoning` | `max` | — |
| `local-quiet` | `orchestrator` | `_local:code-gen` | `medium` | — |
| `local-solo` | `council` | `_local:solo` | `max` | — |
| `local-solo` | `designer` | `_local:solo` | `medium` | — |
| `local-solo` | `explorer` | `_local:solo` | `low` | — |
| `local-solo` | `fixer` | `_local:solo` | `high` | — |
| `local-solo` | `librarian` | `_local:solo` | `low` | — |
| `local-solo` | `observer` | `_local:solo` | `low` | — |
| `local-solo` | `oracle` | `_local:solo` | `max` | — |
| `local-solo` | `orchestrator` | `_local:solo` | `medium` | — |
| `max` | `council` | `ollama-cloud/kimi-k3.1-pro` | `max` | — |
| `max` | `designer` | `anthropic/claude-sonnet-5-6` | `high` | — |
| `max` | `explorer` | `mistral/mistral-large-4` | `medium` | — |
| `max` | `fixer` | `openai/gpt-6.2-sol` | `high` | — |
| `max` | `librarian` | `ollama-cloud/deepseek-v4.1-flash` | `low` | — |
| `max` | `observer` | `mistral/mistral-small-latest` | `low` | — |
| `max` | `oracle` | `openai/gpt-6.2-sol` | `high` | — |
| `max` | `orchestrator` | `anthropic/claude-sonnet-5-6` | `max` | — |
| `mistral` | `council` | `mistral/mistral-large-4` | `high` | — |
| `mistral` | `designer` | `mistral/mistral-small-latest` | `high` | — |
| `mistral` | `explorer` | `mistral/mistral-small-latest` | `high` | — |
| `mistral` | `fixer` | `mistral/mistral-large-4` | `high` | — |
| `mistral` | `librarian` | `mistral/mistral-small-latest` | `high` | — |
| `mistral` | `observer` | `mistral/mistral-small-latest` | `high` | — |
| `mistral` | `oracle` | `mistral/mistral-large-4` | `high` | — |
| `mistral` | `orchestrator` | `mistral/mistral-large-4` | `high` | — |
| `ollama` | `council` | `ollama-cloud/glm-5.4` | `high` | — |
| `ollama` | `designer` | `ollama-cloud/glm-5.4` | `medium` | — |
| `ollama` | `explorer` | `ollama-cloud/gemma4:31b` | `low` | — |
| `ollama` | `fixer` | `ollama-cloud/kimi-k2.7-code` | `high` | — |
| `ollama` | `librarian` | `ollama-cloud/gemma4:31b` | `low` | — |
| `ollama` | `observer` | `ollama-cloud/gemma4:31b` | `low` | — |
| `ollama` | `oracle` | `ollama-cloud/kimi-k3.1-pro` | `max` | — |
| `ollama` | `orchestrator` | `ollama-cloud/deepseek-v4.1-flash` | `max` | — |
| `ollama-chatgpt` | `council` | `ollama-cloud/glm-5.4` | `high` | — |
| `ollama-chatgpt` | `designer` | `openai/gpt-6-luna` | `medium` | — |
| `ollama-chatgpt` | `explorer` | `openai/gpt-6-luna` | `low` | — |
| `ollama-chatgpt` | `fixer` | `openai/gpt-6-luna` | `medium` | — |
| `ollama-chatgpt` | `librarian` | `openai/gpt-6-luna` | `low` | — |
| `ollama-chatgpt` | `observer` | `openai/gpt-6-luna` | `low` | — |
| `ollama-chatgpt` | `oracle` | `openai/gpt-6.2-sol` | `high` | — |
| `ollama-chatgpt` | `orchestrator` | `ollama-cloud/deepseek-v4.1-flash` | `max` | — |
| `ollama-chatgpt-anthropic` | `council` | `ollama-cloud/glm-5.4` | `high` | — |
| `ollama-chatgpt-anthropic` | `designer` | `anthropic/claude-sonnet-5-6` | `medium` | — |
| `ollama-chatgpt-anthropic` | `explorer` | `anthropic/claude-haiku-5-5` | `low` | — |
| `ollama-chatgpt-anthropic` | `fixer` | `openai/gpt-6-luna` | `high` | — |
| `ollama-chatgpt-anthropic` | `librarian` | `openai/gpt-6-luna` | `low` | — |
| `ollama-chatgpt-anthropic` | `observer` | `anthropic/claude-haiku-5-5` | `low` | — |
| `ollama-chatgpt-anthropic` | `oracle` | `anthropic/claude-fable-5-2` | `xhigh` | — |
| `ollama-chatgpt-anthropic` | `orchestrator` | `anthropic/claude-sonnet-5-6` | — | — |
| `ollama-mistral` | `council` | `mistral/mistral-large-4` | `high` | — |
| `ollama-mistral` | `designer` | `mistral/mistral-small-latest` | `high` | — |
| `ollama-mistral` | `explorer` | `ollama-cloud/gemma4:31b` | `low` | — |
| `ollama-mistral` | `fixer` | `ollama-cloud/kimi-k3.1-pro` | `max` | — |
| `ollama-mistral` | `librarian` | `ollama-cloud/deepseek-v4.1-flash` | `low` | — |
| `ollama-mistral` | `observer` | `mistral/mistral-small-latest` | `high` | — |
| `ollama-mistral` | `oracle` | `mistral/mistral-large-4` | `high` | — |
| `ollama-mistral` | `orchestrator` | `ollama-cloud/kimi-k3.1-pro` | `max` | — |
| `omo-slim-forty-dollars` | `council` | `openai/gpt-6.2-sol` | `max` | — |
| `omo-slim-forty-dollars` | `designer` | `anthropic/claude-opus-5-6` | `high` | — |
| `omo-slim-forty-dollars` | `explorer` | `openai/gpt-6-luna` | `xhigh` | — |
| `omo-slim-forty-dollars` | `fixer` | `openai/gpt-6.2-sol` | `xhigh` | — |
| `omo-slim-forty-dollars` | `librarian` | `openai/gpt-6-luna` | `low` | — |
| `omo-slim-forty-dollars` | `observer` | `anthropic/claude-haiku-5-5` | `low` | — |
| `omo-slim-forty-dollars` | `oracle` | `openai/gpt-6.3-astra` | `max` | — |
| `omo-slim-forty-dollars` | `orchestrator` | `anthropic/claude-opus-5-6` | `xhigh` | — |
| `omo-slim-openai` | `council` | `openai/gpt-6.2-sol` | `high` | — |
| `omo-slim-openai` | `designer` | `openai/gpt-6-luna` | `medium` | — |
| `omo-slim-openai` | `explorer` | `openai/gpt-6-luna` | `low` | — |
| `omo-slim-openai` | `fixer` | `openai/gpt-6.2-sol` | `low` | — |
| `omo-slim-openai` | `librarian` | `openai/gpt-6-luna` | `low` | — |
| `omo-slim-openai` | `observer` | `openai/gpt-6-luna` | `low` | — |
| `omo-slim-openai` | `oracle` | `openai/gpt-6.2-sol` | `high` | — |
| `omo-slim-openai` | `orchestrator` | `openai/gpt-6.2-sol` | `medium` | — |
| `omo-slim-opencode-zen-free` | `council` | `opencode/big-pickle` | `max` | — |
| `omo-slim-opencode-zen-free` | `designer` | `opencode/deepseek-v4.1-flash-free` | `medium` | `0.3` |
| `omo-slim-opencode-zen-free` | `explorer` | `opencode/nemotron-3.5-lightning-free` | — | `0.2` |
| `omo-slim-opencode-zen-free` | `fixer` | `opencode/deepseek-v4.1-flash-free` | `high` | `0.2` |
| `omo-slim-opencode-zen-free` | `librarian` | `opencode/nemotron-3.5-lightning-free` | — | `0.2` |
| `omo-slim-opencode-zen-free` | `observer` | `opencode/nemotron-3.5-super-vl-free` | `low` | `0.2` |
| `omo-slim-opencode-zen-free` | `oracle` | `opencode/big-pickle` | `max` | `0.4` |
| `omo-slim-opencode-zen-free` | `orchestrator` | `opencode/mimo-v2.6-flash-free` | `high` | `0.4` |
| `omo-slim-thirty-dollars` | `council` | `openai/gpt-6.2-sol` | `high` | — |
| `omo-slim-thirty-dollars` | `designer` | `github-copilot/gemini-3.5-flash` | — | — |
| `omo-slim-thirty-dollars` | `explorer` | `openai/gpt-6-luna` | `low` | — |
| `omo-slim-thirty-dollars` | `fixer` | `openai/gpt-6-luna` | `medium` | — |
| `omo-slim-thirty-dollars` | `librarian` | `openai/gpt-6-luna` | `low` | — |
| `omo-slim-thirty-dollars` | `observer` | `openai/gpt-6-luna` | `low` | — |
| `omo-slim-thirty-dollars` | `oracle` | `openai/gpt-6.3-astra` | `high` | — |
| `omo-slim-thirty-dollars` | `orchestrator` | `openai/gpt-6.2-sol` | `medium` | — |
| `poolside` | `council` | `poolside/laguna-s-2.1` | — | — |
| `poolside` | `designer` | `poolside/laguna-xs-2.1` | — | — |
| `poolside` | `explorer` | `poolside/laguna-xs-2.1` | — | — |
| `poolside` | `fixer` | `poolside/laguna-s-2.1` | — | — |
| `poolside` | `librarian` | `poolside/laguna-xs-2.1` | — | — |
| `poolside` | `observer` | `poolside/laguna-xs-2.1` | — | — |
| `poolside` | `oracle` | `poolside/laguna-s-2.1` | — | — |
| `poolside` | `orchestrator` | `poolside/laguna-s-2.1` | — | — |
| `pro` | `council` | `ollama-cloud/kimi-k3.1-pro` | `max` | — |
| `pro` | `designer` | `mistral/mistral-large-4` | `high` | — |
| `pro` | `explorer` | `mistral/mistral-large-4` | `medium` | — |
| `pro` | `fixer` | `openai/gpt-6.2-sol` | `high` | — |
| `pro` | `librarian` | `ollama-cloud/deepseek-v4.1-flash` | `low` | — |
| `pro` | `observer` | `mistral/mistral-small-latest` | `high` | — |
| `pro` | `oracle` | `openai/gpt-6.2-sol` | `high` | — |
| `pro` | `orchestrator` | `ollama-cloud/deepseek-v4.1-flash` | `max` | — |

### Generated council seats

| Tier | Preset | Seat | Model | Variant |
|---|---|---|---|---|
| `anthropic` | `anthropic` | `alpha` | `anthropic/claude-fable-5-2` | — |
| `anthropic` | `anthropic` | `beta` | `anthropic/claude-sonnet-5-6` | — |
| `anthropic` | `anthropic` | `council` | `anthropic/claude-opus-5-6` | `xhigh` |
| `anthropic` | `anthropic` | `gamma` | `anthropic/claude-opus-5-6` | — |
| `chatgpt` | `chatgpt` | `alpha` | `openai/gpt-6.1-terra` | `high` |
| `chatgpt` | `chatgpt` | `beta` | `openai/gpt-6.2-sol` | — |
| `chatgpt` | `chatgpt` | `council` | `openai/gpt-6.2-sol` | `high` |
| `chatgpt` | `chatgpt` | `gamma` | `openai/gpt-6.3-astra` | — |
| `chatgpt-anthropic` | `chatgpt-anthropic` | `alpha` | `anthropic/claude-fable-5-2` | — |
| `chatgpt-anthropic` | `chatgpt-anthropic` | `beta` | `openai/gpt-6.1-terra` | `high` |
| `chatgpt-anthropic` | `chatgpt-anthropic` | `council` | `anthropic/claude-opus-5-6` | `xhigh` |
| `chatgpt-anthropic` | `chatgpt-anthropic` | `gamma` | `openai/gpt-6.2-sol` | — |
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
| `max` | `max` | `alpha` | `anthropic/claude-sonnet-5-6` | `max` |
| `max` | `max` | `beta` | `openai/gpt-6.2-sol` | `high` |
| `max` | `max` | `council` | `ollama-cloud/kimi-k3.1-pro` | `max` |
| `max` | `max` | `gamma` | `mistral/mistral-large-4` | `high` |
| `mistral` | `mistral` | `alpha` | `mistral/mistral-large-4` | `high` |
| `mistral` | `mistral` | `beta` | `mistral/mistral-small-latest` | `high` |
| `mistral` | `mistral` | `council` | `mistral/mistral-large-4` | `high` |
| `mistral` | `mistral` | `gamma` | `mistral/mistral-small-latest` | `high` |
| `ollama` | `ollama` | `alpha` | `ollama-cloud/deepseek-v4.1-flash` | — |
| `ollama` | `ollama` | `beta` | `ollama-cloud/glm-5.4` | `high` |
| `ollama` | `ollama` | `council` | `ollama-cloud/glm-5.4` | `high` |
| `ollama` | `ollama` | `gamma` | `ollama-cloud/kimi-k3.1-pro` | — |
| `ollama-chatgpt` | `ollama-chatgpt` | `alpha` | `ollama-cloud/deepseek-v4.1-flash` | — |
| `ollama-chatgpt` | `ollama-chatgpt` | `beta` | `openai/gpt-6.2-sol` | — |
| `ollama-chatgpt` | `ollama-chatgpt` | `council` | `ollama-cloud/glm-5.4` | `high` |
| `ollama-chatgpt` | `ollama-chatgpt` | `gamma` | `openai/gpt-6-luna` | — |
| `ollama-chatgpt-anthropic` | `ollama-chatgpt-anthropic` | `alpha` | `ollama-cloud/deepseek-v4.1-flash` | — |
| `ollama-chatgpt-anthropic` | `ollama-chatgpt-anthropic` | `beta` | `openai/gpt-6.2-sol` | — |
| `ollama-chatgpt-anthropic` | `ollama-chatgpt-anthropic` | `council` | `ollama-cloud/glm-5.4` | `high` |
| `ollama-chatgpt-anthropic` | `ollama-chatgpt-anthropic` | `gamma` | `anthropic/claude-sonnet-5-6` | — |
| `ollama-mistral` | `ollama-mistral` | `alpha` | `ollama-cloud/deepseek-v4.1-flash` | `max` |
| `ollama-mistral` | `ollama-mistral` | `beta` | `ollama-cloud/kimi-k3.1-pro` | `max` |
| `ollama-mistral` | `ollama-mistral` | `council` | `mistral/mistral-large-4` | `high` |
| `ollama-mistral` | `ollama-mistral` | `gamma` | `mistral/mistral-large-4` | `high` |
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
| `poolside` | `poolside` | `alpha` | `poolside/laguna-xs-2.1` | — |
| `poolside` | `poolside` | `beta` | `poolside/laguna-s-2.1` | — |
| `poolside` | `poolside` | `council` | `poolside/laguna-s-2.1` | — |
| `pro` | `pro` | `alpha` | `ollama-cloud/deepseek-v4.1-flash` | `max` |
| `pro` | `pro` | `beta` | `openai/gpt-6.2-sol` | `high` |
| `pro` | `pro` | `council` | `ollama-cloud/kimi-k3.1-pro` | `max` |
| `pro` | `pro` | `gamma` | `mistral/mistral-large-4` | `high` |

### Generated ordered fallbacks

| Tier | Role | Ordered fallbacks |
|---|---|---|
| `anthropic` | `oracle` | `anthropic/claude-opus-5-6` |
| `anthropic` | `orchestrator` | `anthropic/claude-opus-5-6` |
| `chatgpt` | `designer` | `openai/gpt-6-luna` |
| `chatgpt` | `explorer` | `openai/gpt-5.6-luna` |
| `chatgpt` | `fixer` | `openai/gpt-5.6-sol` |
| `chatgpt` | `librarian` | `openai/gpt-5.6-luna` |
| `chatgpt` | `observer` | `openai/gpt-6-luna` |
| `chatgpt` | `oracle` | `openai/gpt-6.3-astra` |
| `chatgpt` | `orchestrator` | `openai/gpt-6.2-sol` |
| `chatgpt-anthropic` | `council` | `anthropic/claude-sonnet-5-6` |
| `chatgpt-anthropic` | `designer` | `openai/gpt-6-luna` |
| `chatgpt-anthropic` | `explorer` | `openai/gpt-5.6-luna` |
| `chatgpt-anthropic` | `fixer` | `anthropic/claude-sonnet-5` |
| `chatgpt-anthropic` | `librarian` | `anthropic/claude-haiku-5-5` |
| `chatgpt-anthropic` | `observer` | `openai/gpt-5.6-luna` |
| `chatgpt-anthropic` | `oracle` | `openai/gpt-6.3-astra`, `anthropic/claude-sonnet-5` |
| `chatgpt-anthropic` | `orchestrator` | `openai/gpt-6.3-astra`, `anthropic/claude-sonnet-5` |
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
| `max` | `designer` | `ollama-cloud/deepseek-v4.1-flash` |
| `max` | `explorer` | `ollama-cloud/deepseek-v4.1-flash` |
| `max` | `fixer` | `ollama-cloud/deepseek-v4.1-flash` |
| `max` | `librarian` | `mistral/mistral-small-latest` |
| `max` | `observer` | `ollama-cloud/glm-5.4` |
| `max` | `oracle` | `ollama-cloud/glm-5.4` |
| `max` | `orchestrator` | `ollama-cloud/glm-5.4` |
| `mistral` | `designer` | `mistral/mistral-large-4` |
| `mistral` | `explorer` | `mistral/mistral-large-4` |
| `mistral` | `fixer` | `mistral/mistral-small-latest` |
| `mistral` | `librarian` | `mistral/mistral-large-4` |
| `mistral` | `observer` | `mistral/mistral-large-4` |
| `mistral` | `oracle` | `mistral/mistral-small-latest` |
| `mistral` | `orchestrator` | `mistral/mistral-small-latest` |
| `ollama` | `designer` | `ollama-cloud/deepseek-v4.1-flash` |
| `ollama` | `explorer` | `ollama-cloud/deepseek-v4.1-flash` |
| `ollama` | `fixer` | `ollama-cloud/kimi-k3.2-flash` |
| `ollama` | `librarian` | `ollama-cloud/deepseek-v4.1-flash` |
| `ollama` | `observer` | `ollama-cloud/glm-5.4` |
| `ollama` | `oracle` | `ollama-cloud/glm-5.4` |
| `ollama` | `orchestrator` | `ollama-cloud/glm-5.4` |
| `ollama-chatgpt` | `designer` | `ollama-cloud/glm-5.4` |
| `ollama-chatgpt` | `explorer` | `ollama-cloud/deepseek-v4.1-flash` |
| `ollama-chatgpt` | `fixer` | `ollama-cloud/kimi-k2.7-code` |
| `ollama-chatgpt` | `librarian` | `ollama-cloud/deepseek-v4.1-flash` |
| `ollama-chatgpt` | `observer` | `ollama-cloud/glm-5.4` |
| `ollama-chatgpt` | `oracle` | `ollama-cloud/glm-5.4` |
| `ollama-chatgpt` | `orchestrator` | `openai/gpt-6.2-sol` |
| `ollama-chatgpt-anthropic` | `designer` | `openai/gpt-6-luna`, `ollama-cloud/glm-5.4` |
| `ollama-chatgpt-anthropic` | `explorer` | `openai/gpt-5.6-luna`, `ollama-cloud/deepseek-v4.1-flash` |
| `ollama-chatgpt-anthropic` | `fixer` | `anthropic/claude-haiku-5-5`, `ollama-cloud/kimi-k2.7-code` |
| `ollama-chatgpt-anthropic` | `librarian` | `anthropic/claude-haiku-5-5`, `ollama-cloud/deepseek-v4.1-flash` |
| `ollama-chatgpt-anthropic` | `observer` | `openai/gpt-5.6-luna`, `ollama-cloud/glm-5.4` |
| `ollama-chatgpt-anthropic` | `oracle` | `openai/gpt-5.6-sol`, `ollama-cloud/glm-5.4` |
| `ollama-chatgpt-anthropic` | `orchestrator` | `openai/gpt-6.2-sol`, `ollama-cloud/glm-5.4` |
| `ollama-mistral` | `designer` | `ollama-cloud/glm-5.4` |
| `ollama-mistral` | `explorer` | `ollama-cloud/deepseek-v4.1-flash` |
| `ollama-mistral` | `fixer` | `ollama-cloud/kimi-k2.7-code` |
| `ollama-mistral` | `librarian` | `mistral/mistral-small-latest` |
| `ollama-mistral` | `observer` | `ollama-cloud/glm-5.4` |
| `ollama-mistral` | `oracle` | `ollama-cloud/glm-5.4` |
| `ollama-mistral` | `orchestrator` | `ollama-cloud/deepseek-v4.1-flash` |
| `omo-slim-forty-dollars` | `designer` | `openai/gpt-6.1-terra` |
| `omo-slim-forty-dollars` | `explorer` | `anthropic/claude-haiku-5-5` |
| `omo-slim-forty-dollars` | `fixer` | `anthropic/claude-sonnet-5-6` |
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
| `poolside` | `designer` | `poolside/laguna-s-2.1` |
| `poolside` | `explorer` | `poolside/laguna-s-2.1` |
| `poolside` | `fixer` | `poolside/laguna-xs-2.1` |
| `poolside` | `librarian` | `poolside/laguna-s-2.1` |
| `poolside` | `observer` | `poolside/laguna-s-2.1` |
| `poolside` | `oracle` | `poolside/laguna-xs-2.1` |
| `poolside` | `orchestrator` | `poolside/laguna-xs-2.1` |
| `pro` | `designer` | `ollama-cloud/deepseek-v4.1-flash` |
| `pro` | `explorer` | `ollama-cloud/deepseek-v4.1-flash` |
| `pro` | `fixer` | `ollama-cloud/kimi-k3.2-flash` |
| `pro` | `librarian` | `mistral/mistral-small-latest` |
| `pro` | `observer` | `ollama-cloud/glm-5.4` |
| `pro` | `oracle` | `ollama-cloud/glm-5.4` |
| `pro` | `orchestrator` | `ollama-cloud/glm-5.4` |

Role or council entries absent from this table have an empty configured fallback chain (`[]`).

<!-- END GENERATED TIER REFERENCE -->

### Measured Local Profile Contracts

| Hardware / path | Measured evidence |
|-----------------|-------------------|
| M3 Max 128GB, Mellum2-12B | 32K, 64K and 131072; exact results below |
| M3 Max 128GB, Ornith-1.5-35B | 131072: TTFT 225.95 s, peak 23.59 GB ([M3 Max artifact](https://omlx.ai/my/f7eb660385d723465a8befb0ccd33b2ebeed0b78d6e8aa8d6c9b99dced9f1531)) |
| M5 Pro 48GB, Ornith-1.5-35B | Measured to 64K only; 128K unverified ([M5 Pro artifact](https://omlx.ai/my/4b5e53c6eea9410263de24d08b9dbf2d7f68f5674d46f0a7cab62b664d60540a)) |
| Other hardware / model paths | UNKNOWN |

> [!NOTE]
> When both `OLLAMA_API_KEY` and `ANTHROPIC_API_KEY` are set (but not `OPENAI_API_KEY`), auto-detection returns `ollama-chatgpt-anthropic`. The tier name implies OpenAI is also present, but the preset works correctly without it — Ollama Cloud handles orchestrator and Anthropic handles oracle.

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

Cloud presets use `deepseek-v4.1-flash`, `gemma4:31b`, `glm-5.4`, `kimi-k3.1-pro`, `kimi-k3.2-flash`, and `kimi-k2.7-code` as Ollama Cloud assignments. `pro` mixes Ollama Cloud, OpenAI and Mistral Studio; `ollama` stays Ollama Cloud-only; `ollama-chatgpt` and `ollama-chatgpt-anthropic` remain OpenAI/Anthropic mixes. `kimi-k3.2-flash` is the new fast Flash tier: it is the Junie `ollama-cloud-kimi` faster model and the Ollama Cloud fallback for the `pro`/`ollama` fixers, while `kimi-k2.7-code` retains the coding-focused primary fixer role and `kimi-k3.1-pro` stays the 3T-class oracle/council choice pending live coding benchmarks. `nemotron-3-ultra` is no longer used by these tiers; remaining catalogue entries are legacy or catalogue-only. The `chatgpt` preset uses OpenAI models exclusively. The `chatgpt-anthropic` preset uses OpenAI and Anthropic models without Ollama Cloud. The `anthropic` preset uses only Anthropic models. The `local` preset uses reasoning + code-gen + lightweight + vision for a balanced 3-party council. The `local-solo` preset uses a single omnicapable model (completion+thinking+tools+vision) for all roles, with council diversity from variants rather than different models. Legacy local-pro, local-mini and local-nano names are **rejected at runtime** as of the [#380](https://github.com/randytarampi/dotfiles/issues/380) removal. Global persisted selectors migrate one-way to `local` through the shared migration mapping (`make migrate-preview`, then an explicitly authorized `make migrate`). For project selectors (`DOTFILES_PROJECT_PRESET`, `DOTFILES_PROJECT_LOCAL_FALLBACK_PRESET`), preview and back up the applicable `.opencode/.env` or `.opencode/.env.local` and explicitly replace the retired literal with `local`; update exported selectors or CLI arguments likewise. The project entry point rejects these three retired values before configuration writes. The provider-named rename also migrates `plus` → `chatgpt`, `plus-anthropic` → `chatgpt-anthropic`, `pro-plus` → `ollama-chatgpt` and `pro-plus-anthropic` → `ollama-chatgpt-anthropic` through `make migrate`; an unmigrated retired selector fails early with a migration hint instead of silently aliasing at runtime.

Every preset defines an explicit observer. `image_routing: "auto"` routes image attachments to the observer: the hook strips images from the main conversation and saves them to disk, so orchestrators never receive image bytes and accumulated-image payloads stay out of the main conversation (mitigating [anomalyco/opencode#43119](https://github.com/anomalyco/opencode/issues/43119)). Observers may be Ollama Cloud models.

### OpenAI Tier (`omo-slim-openai`)

OpenAI-only preset adopted from [upstream oh-my-opencode-slim](https://github.com/alvinunreal/oh-my-opencode-slim/blob/master/docs/presets/openai-preset.md), with local cross-provider fallbacks. The observer is explicit. Zen Sol inference is disabled, so Zen `big-pickle` is the verified alternative when OpenAI quota is exhausted. Role assignments, variants and fallbacks are in the generated reference.

### Thirtydollars Tier (`omo-slim-thirty-dollars`)

Same OpenAI anchors as `omo-slim-openai`, with the Copilot Gemini designer — adopted from [upstream oh-my-opencode-slim](https://github.com/alvinunreal/oh-my-opencode-slim/blob/master/docs/presets/thirty-dollars-preset.md). Requires GitHub Copilot auth via `/connect`. Keep the working Copilot designer ID; do not change a Copilot wire spelling without evidence. The generated reference owns the role and fallback mapping.

### Forty Dollars Tier (`omo-slim-forty-dollars`)

Adapted from [upstream's $40 preset](https://github.com/alvinunreal/oh-my-opencode-slim/blob/master/docs/presets/forty-dollars-preset.md) without copying upstream credentials, transport assumptions, or the old two-seat-only council shape. The selector uses the canonical spelling from the upstream `forty-dollars-preset.md`. This is **not** a claim that ChatGPT Plus/Claude Pro subscriptions confer usable direct API keys: both actual routes require valid provider authentication, and ChatGPT OAuth/Meridian entitlement remains a separate concern. Fallbacks stay within the OpenAI/Anthropic provider boundary; no paid entitlement or real consumer inference is claimed. Roles, seats and fallbacks are in the generated reference.

### Current selection constraints

- `plus` and `chatgpt-anthropic` use Terra orchestration; the generated reference owns the exact roles, council seats and fallbacks. Do not infer assignments from model names.
- `omo-slim-openai` keeps explicit observer and gateway fallback conventions. `omo-slim-thirty-dollars` keeps the working Copilot designer ID instead of changing a Copilot wire spelling without evidence.
- The Zen-free static preferences are **candidates**, not verified requests. Dynamic materialization requires fresh endpoint-scoped provenance, free classification, role capabilities and expiry; do not select them from Console screenshots alone. Images and confidential data must not go to contributor endpoints without explicit acceptance. See the generated reference for current static selections.
- MiMo V2.6 Pro/Flash and Kimi K3.1 Pro/K3.2 Flash groups are selectable from Junie only where the exact Ollama Cloud wire IDs and credentials qualify. K2.7 Code remains the coding-focused rollback/catalogue option, not the faster hint. `fasterModel` is a selection hint, not proven latency. LiteLLM twins are generated only for authenticated aliases.
- Catalogue availability is not inference evidence. Verify provider wire IDs, tools, image input, rate limits, spending and rollback on the exact installed consumer before claiming qualification.

### Cohere Tier (`cohere`)

Direct Cohere-hosted Command family, generated from the live Cohere catalogue and served through the LiteLLM gateway as `cohere_chat/` lanes (`api.cohere.ai/compatibility/v1` is the OpenCode-facing surface). Tier trial keys are limited to 1,000 API calls/month — entries are eligible-for-free with visible cap and fallthrough, not guaranteed zero-cost. Requires `COHERE_API_KEY`. Live-catalogue verification was recorded at wire-up (22 Oct 2026); current roles, seats and fallbacks are in the generated reference. OpenRouter-hosted Cohere alternatives did not confirm in the live OpenRouter catalogue at wire-up time, so chains stay direct-hosted; revisit when OpenRouter confirms them.

### Poolside Tier (`poolside`)

Direct Poolside-hosted Laguna 2.1 family (`openai`-compatible wire via LiteLLM, `api_base https://inference.poolside.ai/v1`). Poolside-served models classify as free per the server-of-record rule; that classification is not a request-time cost guarantee. Requires `POOLSIDE_API_KEY`. Current roles, seats and ordered fallbacks are in the generated reference. OpenRouter-hosted `:free` twins are included in free-tier catalogue composition by default; set `DOTFILES_LITELLM_INCLUDE_OPENROUTER_FREE_TWINS=0` to exclude them. They are OpenRouter routes, not Poolside-server-of-record routes.

### OpenCode Zen Free Tier (`omo-slim-opencode-zen-free`)

This preset is dynamically composed from fresh catalogue snapshots and route evidence at generation time; it is not a static archived selection. Missing, stale, malformed or unqualified evidence causes selection to fail closed rather than silently substituting a paid route. Free classification is provenance and catalogue policy metadata, not a request-time zero-charge guarantee. This documentation does not assert that live catalogues or routes were verified. `opencode/big-pickle` is a dated owner-authorized always-free exception (2026-10-27), not a name-based rule. The configured fallback chains for this preset are empty (`[]`); current static roles, seats and temperatures are in the generated reference.

MiMo 2.6 image probes failed or timed out, so it is not assigned to designer or council. Muse is a Meta **contributor tier** that may train on supplied data; it is not selected here. Do not send confidential code or screenshots to contributor routes without explicit acceptance (see [docs/opencode.md](opencode.md)).

### Free Cross-Provider Tier (`free`)

The `free` preset is dynamically composed from fresh catalogue snapshots and route evidence at generation time. It selects qualifying candidates across supported providers, with upstream-deduplicated role fallbacks. Refresh IDs through the [`free-preset` skill](../configs/skills/free-preset/SKILL.md). Missing, stale, malformed or unqualified evidence refuses selection; it does not silently substitute paid capacity. This is not request-time billing or entitlement enforcement: [#87](https://github.com/randytarampi/dotfiles/issues/87) closed on the pure account-specific admission policy, and [#211](https://github.com/randytarampi/dotfiles/issues/211) closed on the default-off, literal-loopback LiteLLM STT qualification probe guard, not gateway-wide interception. Ordinary clients can still issue unguarded direct requests, and there is no universal request-time zero-spend guarantee. No live availability is asserted here. See [strict-free-admission.md](strict-free-admission.md) and [strict-free-executor.md](strict-free-executor.md).

**Scheduled discovery is advisory.** The WOOFBOT `free-model-candidates.json` draft lists observed OpenCode candidates and curated deltas, while recording other supported providers as `not_assessed`. It does not replace the runtime evidence resolver, which requires fresh provider/credential-bound routes and role capability checks across provider boundaries. Nor does it guarantee no-charge inference; #87 and #211 are closed on their bounded scopes, not as universal enforcement.

Current static roles, seats, temperatures and the empty fallback chain are in the generated reference. The observer is explicit; local vision alternatives are appended when available, and contributor-tier observer routes are excluded. MiMo is not the image fallback.

### Pro Tier (`pro`)

Mixed Ollama Cloud + OpenAI + Mistral Studio preset: the former `max` arrangement without Anthropic. Orchestration and council/support use Ollama Cloud, oracle/fixer use OpenAI, and explorer/designer/observer use Mistral vision models; council seats span Ollama Cloud, OpenAI and Mistral. It requires `OLLAMA_API_KEY`, `OPENAI_API_KEY`, and a Mistral Studio route available in the selected `DOTFILES_MISTRAL_REGION` (US withholds `mistral-large-4`, so `pro` is rejected on US until a region-specific map exists). The registry and generated reference define current assignments, council seats and fallbacks; a source selection is not installed-client capability evidence. Kimi K3.1 Pro remains the Ollama Cloud council model; Kimi K3.2 Flash is the fast fallback in the fixer chain while K3 remains catalogued for manual rollback.

### Max Tier (`max`)

Four-provider explicit opt-in preset combining Ollama Cloud, Mistral Studio, OpenAI and Anthropic (the former `max` arrangement). It is never auto-selected by `tier_detect.sh`; select it explicitly with `--preset max` or `DOTFILES_OPENCODE_TIER=max`. It requires `OLLAMA_API_KEY`, `MISTRAL_API_KEY` (with an allowed region and model), `OPENAI_API_KEY`, and an Anthropic or Meridian route, and is rejected on US while `mistral-large-4` is unavailable. Registry, generated reference and fallbacks own the exact assignments.

#### Nonstandard-data-policy models (Mistral previews)

Model allowlists may mark entries with `"data_policy": "nonstandard"` (currently `mistral-5-0-flash` and `mistral-5-0-nano`). These models are excluded by default because their data-retention/processing terms may differ from the configured standard routes. Opt in for one generation with `--allow-nonstandard-data-policy-models` on OpenCode/Pi/tier/LiteLLM/JetBrains generators or the provider-agnostic environment variable `DOTFILES_ALLOW_NONSTANDARD_DATA_POLICY_MODELS=1`. When allowed and available in the selected region, allowlist `replaces`/`variant_map` metadata rebalances `pro` and `max` roles, councils and fallbacks to the preview variants (for example Large 4 -> Mistral 5 Flash and Small Latest -> Mistral 5 Nano); with the flag off, generated configurations omit those models entirely. The mechanism is generic to any provider/allowlist entry that uses the shared provider-policy filter and to future policy classes, not Mistral-specific. Preview entries are global/EU only.

### Pro-Plus Tier (`ollama-chatgpt`)

Ollama Cloud + OpenAI preset. Roles, variants, council seats and ordered fallbacks are in the generated reference; source selection is not installed-client or inference evidence.

### Pro-Plus-Anthropic Tier (`ollama-chatgpt-anthropic`)

Ollama Cloud + OpenAI + Anthropic preset. Roles, variants, council seats and ordered fallbacks are in the generated reference; source selection is not installed-client or inference evidence.

### Anthropic Tier (`anthropic`)

Anthropic-only preset with no OpenAI or Ollama Cloud providers. Current roles, variants, seats and fallback identities are in the generated reference; other local Ollama/oMLX models are appended automatically unless `--no-local-fallbacks` is passed.

Fable 5.2 migration acceptance is separate from catalogue and configuration checks. Follow the [migration guide](https://platform.claude.com/docs/en/models/fable-5-2/migration-guide): use adaptive thinking, supported effort and automatic or disabled tool selection; do not send sampling overrides, manual/disabled thinking or assistant prefills. On the exact installed client and authenticated route, exercise an unchanged-history tool continuation, changed earlier messages/system/tools, compaction, interrupted streams and model/account switches. Distinguish invalid requests from entitlement and transport failures; do not repeatedly retry a permanent 400. Qualify Junie through Meridian's translated Messages request, not just its profile field, and check LiteLLM accounting and the account's required retention policy. The rollback identity in the generated reference may require a fresh session or supported history reconstruction. No live acceptance is implied by these selectors.

### Plus-Anthropic Tier (`chatgpt-anthropic`)

OpenAI + Anthropic preset with no Ollama Cloud providers. Roles, variants, seats and ordered fallbacks are in the generated reference; local Ollama/oMLX models are appended automatically unless `--no-local-fallbacks` is passed.

### Plus Tier (`plus`)

OpenAI-only preset with Terra orchestration and design, and Sol oracle and council synthesis. The generated reference owns the exact role, seat and fallback mapping; do not infer the primary oracle from model names. Other chains are defined per role in `oh-my-opencode-slim.json`.

### Local Tier (`local`)

Balanced offline preset using reasoning + code-gen + lightweight + vision. Placeholders, roles, variants and seats are in the generated reference; individual councillors use model-default variants. Best for balanced offline use with 3-party council diversity across model categories.

Resolved local values are oMLX served aliases when the pool prefers oMLX (`omlx/qwen4`, `omlx/flint`, …), or the corresponding Ollama tag on an Ollama-only host. Each role also materializes an ordered runtime chain of up to three servable candidates (see [Runtime fallback chains](#tier-definitions)). If a configured override, an alias, or an external-drive model is unavailable, OMO-Slim advances to the next chain entry instead of failing the role.

Local-tier oracle/council variants retain `max`. Qwen4's native effort protocol needs installed-client verification; abstract registry variants are not automatically translated.

### Local-Solo Tier (`local-solo`)

Single-model preset using one omnicapable model for all roles. Placeholder, roles, variants and seats are in the generated reference; individual councillors use model-default variants. If no four-capability solo candidate exists, the resolver may use a text-only code-gen fallback for the solo placeholder. This is degraded text operation, not a qualified visual route. Use `local` with a separately eligible observer or an explicit owner override before image work. Solo is manual-only and, like `local`, materializes an ordered fallback chain from the solo candidate pool when more than one omnicapable model is servable.

> [!NOTE]
> Solo models require all four capabilities: completion + thinking + tools + vision. This maximizes per-request quality but needs enough VRAM. Users with limited VRAM should use `local`.

### MoE Code-Gen Reuse Across Tools

For every `local*` tier, OpenCode (via `configure-opencode-tier.py`), Junie (via `generate-jetbrains-profiles.py`), and Pi (via `configure-pi.py`) pass `moe_codegen_reuse=True` to `resolve_roles_from_list`. When the selected code-gen model is MoE and vision-capable (for example, `ornith-1.5:35b` or the oMLX alias `qwen4`), one model serves code-gen, lightweight, and vision roles; OMO-Slim's runtime chain for a reused role still carries the next-ranked candidates from that role's own category, so a failed reuse model can fall through without reloading the same model. Thus librarian, explorer, and observer — along with Pi's researcher and scout built-ins — use the same MoE model. Pi's code reviewer inherits the configured Pi default in fresh configurations (existing reviewer overrides are preserved). It is not a vision agent.

In Junie's local groups, `fasterModel: _local:lightweight` consequently resolves to the code-gen model under reuse, so primary and faster model can be the same. This is intentional: it minimizes the number of loaded models.

The optional `--min-reasoning-embedding N` filter is forwarded consistently to OpenCode, Junie, and Pi, excluding reasoning models with thinner embeddings than `N`. It can also be set with `DOTFILES_MIN_REASONING_EMBEDDING`.

---

## Local Model Classification

**Optional source-neutral evidence ranking:** The evidence adapters are research tools until measured host acceptance; prefer the native `DOTFILES_CATEGORY_MODELS` and `DOTFILES_ROLE_MODELS` override controls for stable fleets. If an API credential is absent or expired, local role resolution is still offline and keeps the original heuristic order. See [model-updates.md](model-updates.md#shadow-comparison-and-read-only-mapping).  Run `python3 scripts/configure-opencode-tier.py --preset local --dry-run --model-evidence shadow`; only `off|shadow` is shipped, and it cannot alter generated assignments. Shared voice/local-engine discovery is never implicitly re-ranked. A shadow outcome of `no-qualified-pair` may indicate missing snapshots, mismatched scales or insufficient exact mappings, while `same-order` means a comparison was made and agreed with the baseline; the diagnostics show the outcome, counts and the chosen source/metric, without publishing scores.  The former `DOTFILES_USE_MODEL_EVIDENCE_RANKING=1` is ignored. Use owner-reviewed, exact model identities in private `~/.config/dotfiles/model-evidence-map.json` (override via `DOTFILES_MODEL_EVIDENCE_MAP`). Artificial Analysis Free contributes its versioned **Intelligence** score to reasoning only: its Coding and Agentic fields are now always null. Additional benchmark evidence is read offline from `~/.cache/dotfiles/model-evidence/sources/<source>.json`, each with a source, metric, scale, timestamp and observed model IDs. The resolver prioritizes task-specific evidence; never mixes scales, assumes that a hosted checkpoint equals a quantized local copy, or treats scores as proof of inference capability or cost-free entitlement. Unmatched models retain their positions; `quiet` remains resource-first. See [model-updates.md](model-updates.md).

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

Switch tier: `scripts/configure-opencode-tier.py --preset <tier>` (max, pro, ollama, mistral, ollama-mistral, ollama-chatgpt, ollama-chatgpt-anthropic, chatgpt-anthropic, anthropic, omo-slim-openai, omo-slim-thirty-dollars, omo-slim-forty-dollars, omo-slim-opencode-zen-free, cohere, poolside, free, local-quiet, local, local-loud, local-solo)

Local Ollama and, when enabled, oMLX models form the multi-provider local pool; oMLX wins engine-equivalent collisions by normalized identity, comparing the served alias **and** its canonical checkpoint id so an aliased oMLX model replaces the Ollama copy. oMLX metadata supplies context from `max_model_len`, and unknown model types fail closed rather than entering chat roles. Provider-prefixed assignments use `ollama/<model>` or `omlx/<model>`.

Default preset: conservatively auto-detected by `scripts/lib/tier_detect.sh` using the shared `scripts/lib/provider_readiness.py` selector and healthy, opted-in local engines. An explicit `DOTFILES_OPENCODE_TIER` overrides detection. Only explicit environment credentials count as configured direct-provider signals; a CLI executable on `PATH`, an OAuth cache filename or a key-format heuristic is not authentication, entitlement or model-acceptance evidence. Unknown or newly proposed candidate presets are not assumed ready. Mistral is a first-class preset family (`mistral`, `ollama-mistral`, and `pro`) selected only when `MISTRAL_API_KEY` is configured for the required Studio route (or an explicit gateway opt-in); unrelated presets do not gain a Mistral provider or route implicitly. In gateway proxy mode the shared LiteLLM catalogue still requires explicit `DOTFILES_OPTIONAL_INFERENCE_PROVIDERS=mistral` and `DOTFILES_LITELLM_CATALOGUE_SCOPE=full`; the default free scope is never silently widened. US region withholds `mistral-large-4`, so `mistral`/`ollama-mistral`/`pro` readiness is false on US until a region-specific model map exists; global and EU are supported. See [optional-inference.md](optional-inference.md). The order below is authoritative:

| Available signals (first matching rule wins) | Selected preset |
|---|---|
| Ollama Cloud + OpenAI + Anthropic | `ollama-chatgpt-anthropic` |
| Ollama Cloud + OpenAI + Mistral, without Anthropic | `pro` |
| Ollama Cloud + OpenAI, without Mistral or Anthropic | `ollama-chatgpt` |
| Ollama Cloud + Mistral, without OpenAI | `ollama-mistral` |
| Ollama Cloud + Anthropic, without OpenAI or Mistral | `anthropic` |
| Ollama Cloud alone or Mistral unavailable in region | `ollama` |
| OpenAI + Anthropic, without Ollama Cloud | `chatgpt-anthropic` |
| OpenAI alone or OpenAI + Mistral, without Ollama Cloud | `chatgpt` |
| Anthropic alone | `anthropic` |
| Mistral alone | `mistral` |
| Eligible Ollama or gated oMLX local engine | `local` |
| No qualifying signals | `local` |

**Probe versus selection:** `scripts/lib/tier_detect.sh` sets `_has_ollama=true` only when `DOTFILES_USE_LOCAL_OLLAMA` is exactly `1` (default), the `ollama` executable is on PATH and `ollama list` succeeds. The later `local` selection condition accepts `1` or `true`, but `true` alone cannot pass the earlier Ollama probe. The detector sets `_has_omlx=true` when `DOTFILES_RUN_OMLX_SETUP=1`, `curl` is available and the configured oMLX `/health` request succeeds; this health signal does **not** depend on `DOTFILES_USE_LOCAL_OMLX`. Only the later `local` selection condition additionally requires `DOTFILES_USE_LOCAL_OMLX=1` or `true` (default `1`). Cloud provider signals take precedence over either local engine. A configured credential is still CONFIGURED, not QUALIFIED: live authentication, entitlement and model acceptance remain separate owner receipts. Never auto-select a paid `max` tier or an unqualified candidate preset. Explicit tier overrides bypass auto-detection; their actual runtime eligibility is a separate configuration concern. **Behaviour change for existing subscription-only installs:** Codex/Claude PATH binaries no longer count as auto-detection credentials; set an explicit override such as `DOTFILES_OPENCODE_TIER=chatgpt`, `anthropic` or `ollama-chatgpt-anthropic` (or the corresponding `DOTFILES_PI_TIER`) on installations that rely on provider OAuth instead of direct keys. The no-signal `local` selection is a fail-safe default, not a readiness claim (`is_preset_ready("local", {})` is false); the detector logs the unavailable-local fallback and active local switches in OpenCode and Pi refuse to create or overwrite configuration with unresolved `_local:`/`ollama/no-model-available` placeholders when no local models are discovered. Local-solo is manual-only (set via `DOTFILES_OPENCODE_TIER`). Legacy local-pro, local-mini and local-nano names are **rejected at runtime** as of the [#380](https://github.com/randytarampi/dotfiles/issues/380) removal. Global persisted selectors migrate one-way to `local` through the shared migration mapping (`make migrate-preview`, then an explicitly authorized `make migrate`). For project selectors (`DOTFILES_PROJECT_PRESET`, `DOTFILES_PROJECT_LOCAL_FALLBACK_PRESET`), preview and back up the applicable `.opencode/.env` or `.opencode/.env.local` and explicitly replace the retired literal with `local`; update exported selectors or CLI arguments likewise. The project entry point rejects these three retired values before configuration writes. The provider-named rename also migrates `plus` → `chatgpt`, `plus-anthropic` → `chatgpt-anthropic`, `pro-plus` → `ollama-chatgpt` and `pro-plus-anthropic` → `ollama-chatgpt-anthropic` through `make migrate`; an unmigrated retired selector fails early with a migration hint instead of silently aliasing at runtime.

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

- **`_tiers.<tier>.fallback` chains** are the source-of-truth provider fallbacks for cloud tiers (orchestrator, oracle, librarian, explorer, fixer, designer). The `anthropic` tier has orchestrator and oracle entries; the `chatgpt-anthropic` tier mixes OpenAI + Anthropic; `omo-slim-openai`/`omo-slim-thirty-dollars` fall back to OpenCode Zen; `omo-slim-opencode-zen-free` configures none; `free` uses cross-provider OpenCode Zen + Google fallbacks. Entries within one chain use distinct providers (invariant 7 in [scripts/verify-slim-invariants.py](../scripts/verify-slim-invariants.py)).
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
scripts/configure-opencode-tier.py --category-model vision=omlx/lfm3-omni --preset ollama-chatgpt

# Multiple overrides
scripts/configure-opencode-tier.py --category-model vision=omlx/lfm3-omni --category-model reasoning=omlx/qwen4 --preset ollama-chatgpt
```

Format: `--category-model <category>=<model>` where the left side is one of `reasoning`, `code-gen`, `lightweight`, `vision` and the right side is a model name (e.g., `omlx/qwen4`).

### Role Model Overrides (`--role-model`)

Use `--role-model` to replace the primary model for a specific agent role. This is a role-level override applied after category overrides:

```bash
scripts/configure-opencode-tier.py --role-model observer=omlx/lfm3-omni --preset ollama-chatgpt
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

This makes project presets **orthogonal** to the global tier: a project using `--preset anthropic` works whether the global tier is `ollama-chatgpt-anthropic` (a superset) or `pro` (which globally disables Anthropic). The project config also resets `disabled_providers: []` so an unrelated global tier's `disabled_providers` cannot suppress the project's providers.

> [!NOTE]
> A project `opencode.json` is written only when the project actually overrides global defaults: a preset that differs from the active global tier (`preset` key in `~/.config/opencode/oh-my-opencode-slim.json`), or any `--local-fallback-*` inputs. Runs with no preset (or a same-tier preset) skip the file entirely and inherit the global config as-is. Per-key overrides (a single `model`, plugin, or permission) remain available as hand-authored minimal `opencode.json` files, which OpenCode merges over global.

> [!IMPORTANT]
> If you run `configure-opencode-tier.py` alone in a project (skipping the `opencode` step), the project-root `opencode.json` is not refreshed and may be missing providers the preset references. Always run `configure-project.py` (default steps include `opencode`) when switching to a preset orthogonal to the global tier.

---

## Ollama Cloud Models

The registry and generated reference define active Ollama Cloud assignments; the live catalogue is the discovery source, not proof of inference. The catalogue carries `nemotron-3.5-super` and the `clef-2`/`clef` decision models; `clef-2` is **not** a Chat Completions model and is deliberately absent from the chat allowlist. Never assign it a chat seat, observer or council role. Ollama Cloud Pro accounts have a 3-slot concurrency limit (3 concurrent requests per account, regardless of how many distinct models are used). Model lists are not hardcoded in generated provider configuration; each gateway's `/v1/models` endpoint is the discovery source.

> [!IMPORTANT]
> All presets define an explicit observer, and observers may use Ollama Cloud models. `image_routing: "auto"` routes image attachments to the observer: the hook strips them from the main conversation and saves files to disk, so orchestrators never receive image bytes and accumulated-image payloads stay out of the main conversation (mitigating [anomalyco/opencode#43119](https://github.com/anomalyco/opencode/issues/43119)). Ollama Cloud catalog modalities are preserved for observer sessions.

## OpenAI Models (gpt-6 Generation)

The gpt-6 generation is the current OpenAI model line; exact roles and variants are in the generated reference. `gpt-6.3-astra` is the current flagship; `gpt-6.2-astra`, `gpt-6.1-terra`, `gpt-6.2-sol` and `gpt-6-luna` are current family members; `gpt-5.6-sol`, `gpt-5.6-luna` and `gpt-5.6-terra` remain legacy or retired where explicitly configured (see [model-updates.md](model-updates.md)). Sol tool and function calls require the Responses API; on Chat Completions, function calling is supported only with `reasoning_effort=none`. Historical retirements and fallback retargeting are recorded in [model-updates.md](model-updates.md).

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
| Paid anchored | anthropic, omo-slim-openai, plus, chatgpt-anthropic, ollama-chatgpt*, omo-slim-thirty-dollars | Low — generations replace each other, IDs persist | Re-anchor only on announced deprecations |
| Ollama Cloud | pro, ollama-chatgpt (ollama-cloud roles) | Medium — library tags evolve (`:cloud` aliases, dated variants) | Prefer stable aliases over dated tags; `check-model-drift` catches removals |
| Free/promotional | omo-slim-opencode-zen-free, free | High — IDs vanish without notice | Expect periodic re-anchoring; cross-provider fallbacks keep the tiers usable when free IDs die |

**Design rules that keep churn survivable** (already enforced):

- Invariant 1 keeps a primary out of its own chain, invariant 3 prevents repeats within a chain, and invariant 7 permits at most one fallback entry per provider. Local presets instead materialize ordered `model` arrays (also checked for duplicates and admission) so a failed local model can advance without a provider-diverse chain.
- Free-tier selection fails closed when evidence is missing or unqualified; it does not silently substitute paid capacity. Ordinary clients remain outside the shipped STT probe guard, so no universal zero-spend guarantee is implied.
- `muse-spark-1.3-contributor-free` and other contributor tiers may train on prompts, images and completions upstream — documented in the tier section above and [docs/opencode.md](opencode.md); treat contributor presets as non-confidential workflows.

## Council Synthesizers

The `council` key in each tier's `_tiers` block of `oh-my-opencode-slim.json` defines councillor presets and the council synthesizer model per tier. Exact seats, variants, default presets and any configured `fallback.council` chain are in the generated reference; when no chain is configured, synthesizer availability follows the provider. `configure-opencode-tier.py` applies them automatically.

## Variant Policy

Variants control reasoning effort per agent role. They are set in `oh-my-opencode-slim.json` and passed through to the model provider. Valid variants: `low`, `medium`, `high`, `max`, `xhigh` (and no variant = model default).

**Role → variant conventions:**

| Role | Variant | Rationale |
|------|---------|-----------|
| orchestrator | model/tier-specific; Terra uses `high` | Coordination uses each preset's configured effort; Terra orchestration explicitly needs high |
| oracle | configured per preset; often `max` or `xhigh`, `high` in `plus` and `ollama-chatgpt` | Strategic advisor; effort follows the preset's own contract |
| council | configured per preset; GLM-5.4 councils use `high` | Configured as a preset agent; GLM-5.4 forces thinking, so its council synthesizer/councillor use `high` to control deliberation spend even when the oracle uses `max` |
| librarian | `low` | Lookup/search, lightweight |
| explorer | `low` | Pattern matching, lightweight |
| designer | `medium` | Needs balance of creativity and precision |
| fixer | configured per preset; `high` for code-specialized cloud tiers, `medium` for `plus`, `ollama-chatgpt` and `omo-slim-thirty-dollars`, `low` where configured | Execution focused; follow the preset's actual contract |
| observer | `low` or none | Visual extraction, lightweight |

**Model-specific notes:**

- `claude-fable-5-2` uses adaptive thinking (`xhigh`); avoid non-default sampling and forced tool choice, and check installed client requests and the migration acceptance above.
- `kimi-k3.1-pro` defaults to `max`; `kimi-k3.2-flash` is the fast multimodal Flash-tier secondary; `kimi-k2.7-code` has mandatory thinking that cannot be disabled; `kimi-k2.6` is a retained legacy fallback.
- `glm-5.4` forces thinking; council synthesis and the GLM councillor use `high` to reduce deliberation spend, with `max` available for targeted escalation.
- `gpt-6.2-sol` tool and function calls require the Responses API; on Chat Completions use `reasoning_effort=none`.
- Retired or legacy models remain only where the catalogues or registry explicitly retain them; see [model-updates.md](model-updates.md).
