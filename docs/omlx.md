# oMLX Integration

oMLX is an Apple-Silicon MLX model server for macOS. It exposes OpenAI-compatible and Anthropic-compatible APIs, including `/v1/chat/completions`, `/v1/responses`, `/v1/messages`, embeddings, reranking, and audio endpoints. It is **not** an Ollama-wire-compatible server: it has no `/api/*` routes and no `pull` CLI. Models are MLX-converted safetensors directories under `~/.omlx/models`, managed through the Hugging Face admin UI.

## Platform and gate

The local oMLX service is supported when script 29's actual gate passes: Darwin on arm64 (Apple Silicon); script 29 skips other platforms. The Homebrew formula builds from source and is declared unconditionally in `Brewfile.dev`, alongside other development tools. The gate controls settings/service setup and consumer/provider generation. A configured remote oMLX endpoint may be consumed on other platforms when gated; that is an intentional, platform-agnostic remote-server path.

The integration gate is:

```sh
DOTFILES_RUN_OMLX_SETUP=1
```

The default is `0`. With the gate off there are no oMLX providers, routes, discovery results, or generated consumer entries; installation itself remains managed by the unconditional Brewfile entry.

## Installation and service

The formula is declared in `Brewfile.dev`:

```ruby
tap "jundot/omlx", "https://github.com/jundot/omlx"
brew "jundot/omlx/omlx"
```

History: the tap and its upstream repository were temporarily removed upstream in September 2026 (a moderation takedown, later reversed); the formula briefly lived outside the Brewfile during the removal. As of 2026-09-22 the repository is restored and the Brewfile entry is active again. If the tap ever disappears again, the installed bundle persists in `/opt/homebrew/Cellar/omlx` and reinstall/upgrade is a manual step (see the repository's release page; the service plist is `~/Library/LaunchAgents/sh.brew.omlx.plist`, binary `/opt/homebrew/opt/omlx/bin/omlx`).

`run_onchange_29-configure-omlx.sh.tmpl` writes and merges `~/.omlx/settings.json`, then starts the service with `brew services`. The persisted settings use the nested oMLX schema: `server`, `model`, `memory`, `scheduler`, `cache`, `auth`, and `huggingface`. The Homebrew service plist does not inherit `~/.env`, so API authentication is persisted as `auth.api_key` when configured. The settings file and backups use 0600 permissions.

```sh
make omlx-restart
make services-restart
```

## Environment variables

| Variable | Default | Purpose |
|----------|---------|---------|
| `DOTFILES_RUN_OMLX_SETUP` | `0` | Enable oMLX installation wiring, service, and consumers. |
| `OMLX_HOST` | `127.0.0.1` | Bind host for the server. |
| `OMLX_PORT` | `8000` | Bind port for the server (upstream default). |
| `OMLX_BASE_URL` | — | Endpoint override; origin only, without `/v1`. |
| `OMLX_MODEL_DIR` | `$HOME/.omlx/models` | MLX model directory. |
| `OMLX_MEMORY_GUARD` | `balanced` | Memory tier; `off` sets `prefill_memory_guard=false`, other tiers set `memory_guard_tier`. The oMLX service may also carry tier `custom` with a positive `memory_guard_custom_ceiling_gb` (set service-side); the doctor check accepts it. |
| `OMLX_SSD_CACHE_DIR` | `$HOME/.omlx/cache` | Persistent SSD KV-cache directory. |
| `OMLX_MAX_CONCURRENT_REQUESTS` | `8` | Scheduler concurrency. |
| `OMLX_MAX_AUDIO_UPLOAD_SIZE` | — | Audio upload limit; use an explicit unit such as `128MB` because oMLX treats unitless values as bytes. Invalid values are warned about and preserved at write time; the doctor flags the error. |
| `OMLX_API_KEY` | _(unset)_ | Intentionally unset on deployed machines: with no key oMLX sets
  `skip_api_key_verification` and binds loopback only, so it is reached solely through Caddy's `/omlx/*` route. Set it to restore external server aliases +
  per-key auth. |
| `OMLX_HF_ENDPOINT` | — | Optional Hugging Face endpoint; persisted when set. |
| `OMLX_LOG_LEVEL` | `info` | CLI/environment input; persisted as `server.log_level`. |
| `DOTFILES_APPLY_OMLX_WIRED_LIMIT` | `0` | Apply the wired limit and install a boot LaunchDaemon when `DOTFILES_RUN_OMLX_SETUP=1`. |
| `OMLX_WIRED_LIMIT_MB` | unset | Optional Metal wired limit in MB; when unset, falls back to the script default of 40960 MB. `configure-omlx-wired-limit.py` is a no-op by default; with `DOTFILES_RUN_OMLX_SETUP=1` and the apply gate unset it only reports; applying additionally requires `DOTFILES_APPLY_OMLX_WIRED_LIMIT=1`. Targets above 90% of physical RAM are refused. |

`OMLX_BASE_URL` takes precedence over `OMLX_HOST`/`OMLX_PORT`. Its value is an origin such as `http://127.0.0.1:8000`; consumers append `/v1` themselves.

### Env-authoritative vs admin-UI-managed keys

`merge_omlx_settings` (Script 29) writes a fixed set of **env-authoritative** keys into `~/.omlx/settings.json`; all other keys are preserved from the on-disk file and remain **admin-UI-managed** (tuned in the dashboard).

**Env-authoritative** (the repo `~/.env` value wins on every deploy): `server.host`, `server.port`, `server.log_level`, `memory.*`, `scheduler.max_concurrent_requests`, `cache.*`, `mcp.expose_tools`, and `model.model_dirs` (via `OMLX_MODEL_DIR`).

**Admin-UI-managed** (preserved as-is): `mcp.config_path`, `huggingface.endpoint`, per-model `model_settings.json` (TurboQuant KV), and any oMLX key not listed above.

**No-API-key mode (loopback only):** when `OMLX_API_KEY` is unset, the writer also forces `server.skip_api_key_verification = true` and restricts `server.server_aliases` to `["127.0.0.1", "localhost"]` with empty `server.cors_origins`, so the admin UI and API are reachable only through Caddy's `/omlx/*` route — never directly on an external alias. Restoring `OMLX_API_KEY` re-enables external server aliases and per-key auth (both then admin-UI-managed).

### Cache parity

The oMLX `CacheSettings` block is the MLX equivalent of Ollama cache tuning. MLX has no global KV-cache quantization knob, but TurboQuant KV is per-model (`~/.omlx/model_settings.json`, engine-construction field — reload/restart to apply). `OLLAMA_KV_CACHE_TYPE` drives both daemons from one canonical name: `q8_0` enables TurboQuant at 8 bits, `q4_0` at 4 bits, and `f16`/unset leaves per-model settings untouched (admin-UI managed). For a requested q8/q4 policy, the sync seeds settings for every discovered model ID, including newly installed models, and is idempotent. Discovery failure (`None`) is distinct from a successful empty catalogue: failure does not seed settings. The sync preserves `turboquant_skip_last=true` by default, leaving the last layer uncompressed as a quality safeguard. The doctor reports `applied X of Y discovered models`; when discovery is unavailable, it reports `UNKNOWN`, and with no requested q8/q4 policy it reports a neutral status. Persistent SSD and optional hot-cache settings provide the comparable residency and reuse controls. The service plist does not inherit `~/.env`, so these values are persisted in `~/.omlx/settings.json`.

| Environment variable | Settings key | Default |
|----------------------|--------------|---------|
| `OMLX_CACHE_ENABLED` | `cache.enabled` | `true` |
| `OMLX_SSD_CACHE_DIR` | `cache.ssd_cache_dir` | `~/.omlx/cache` |
| `OMLX_SSD_CACHE_MAX_SIZE` | `cache.ssd_cache_max_size` | `auto` |
| `OMLX_HOT_CACHE_MAX_SIZE` | `cache.hot_cache_max_size` | `0` (disabled) |
| `OMLX_HOT_CACHE_WRITE_THROUGH` | `cache.hot_cache_write_through` | `false` |
| `OMLX_INITIAL_CACHE_BLOCKS` | `cache.initial_cache_blocks` | `256` |

### Wired-limit lifecycle

Behaviour is staged: with `DOTFILES_RUN_OMLX_SETUP` unset or `0` (the default) the utility exits before reading RAM or the wired limit; with the setup gate `1` and `DOTFILES_APPLY_OMLX_WIRED_LIMIT` unset or `0` it reports current state without changing anything; with both gates `1` it applies. `OMLX_WIRED_LIMIT_MB` overrides its computed target; values above 90% of physical RAM are refused. An applied value is installed in a boot LaunchDaemon. To revert, disable the apply gate, remove/unload the LaunchDaemon and restore the prior sysctl value. Reboot is not a rollback while the boot LaunchDaemon remains installed. This is per-host tuning, not a universal 40960 MB recommendation: 16 GB hosts refuse that value under the safety guard, and M3/M5 hardware needs vary.

### MCP

oMLX can act as an MCP aggregator: it loads MCP servers from an `mcp.json` (configured in the dashboard under Settings → MCP, persisted as `mcp.config_path`) and serves them at `/v1/mcp/tools`, `/v1/mcp/servers`, and `/v1/mcp/execute`. There are two independent consumers of that backend:

- The dashboard Chat UI is its own MCP client: it fetches `/v1/mcp/tools` and executes calls via `/v1/mcp/execute` directly. It does **not** depend on the expose toggle, so configuring the Config Path gives Chat UI tools without exposing anything to API clients.
- API clients receive backend MCP tools merged into completions only when `mcp.expose_tools` is true (the upstream default is `true`).

The repository pins `mcp.expose_tools = false` in the managed settings writer (unconditional — a first-run file or an admin flip converges back to off): every fleet consumer (OpenCode, Codex, ACP, Junie, Pi, Gemini) already runs its own MCP client, and backend-merged tools would duplicate entries and muddle tool selection on every completion. Escape hatch: `OMLX_MCP_EXPOSE_TOOLS=1`. `mcp.config_path` stays admin-UI-managed — set it in the dashboard to a file such as `~/.omlx/mcp.json` (format: `{"servers": {...}}`, Claude Desktop `mcpServers` also accepted; requires a server restart). Security: the Caddy LAN route blocks `/admin*` and `/v1/mcp/*` (`scripts/lib/local_engines.py`), so MCP execution stays loopback-only.

## Provider integration

### Engine-agnostic local pool

“Local” means the combined pool of all models served by configured local engines; selection does not distinguish Ollama from oMLX. Adding another engine such as LM Studio requires a discovery module plus one `LOCAL_ENGINES` registry entry covering its endpoint, metadata, audio, and Caddy contracts, plus hash triggers, tests, and any relevant allowlists; consumers iterate those registry contracts and remain unchanged. Model drift checking is also automatically covered by the registry dispatch. Namespaced model IDs retain their publisher prefix through metadata lookup and per-model profiles; tools and vision still require runtime qualification. Per-engine app pinning belongs to that engine's launcher, for example `omlx launch codex`, `omlx launch claude`, or `omlx launch hermes`. Generated provider blocks remain separate because each endpoint needs its own base URL.

| Tool | oMLX integration |
|------|------------------|
| OpenCode | Gated, reachable provider for all tier classes; uses `omlx/<id>` references. |
| Tier resolution | Merged `_local` pool; oMLX wins engine-equivalent bare-name collisions. |
| Junie | One selectable profile per chat-capable pool model (`local-<provider>-<slug>.json`), generated registry-driven with an OpenAI-compatible endpoint; `fasterModel` chains to the same engine's next-ranked model. |
| Pi | oMLX provider alongside Ollama; native `max_model_len` context is used. |
| ACP agents | Ordinary ACP wrappers inherit their CLI configuration; no additional `--local` variants are emitted. |
| Codex | Pool-driven winner per profile plus one provider per gate-active engine — `codex --model <any-id>` resolves against the engine's `base_url`, so every pool model is selectable without re-configuring. Pin an app with the engine's own launcher. |
| Voice | oMLX `audio_stt` is selected below explicit OpenAI STT tiers; `DOTFILES_USE_LOCAL_OMLX=false` opts out. TTS remains Piper and Pi voice is unchanged. |

### Alias contract

oMLX serves **aliases**, not canonical checkpoint ids. `/v1/models` lists exactly what a client may request (`qwen4`, `flint`, `cohere-transcribe`, `jina-reranker`, `embeddinggemma-2`, `lfm3-omni`, `d1-omni`, `mistral-5-nano`, …), while `/v1/models/status` additionally reports the canonical `id` behind each alias. A checkpoint can have several `additional_aliases` in `~/.omlx/model_settings.json`; all of them resolve to the same canonical status entry, and generated configurations prefer the curated owner alias (`flint`, `qwen4`, …). `/v1/models/status` may omit `model_alias` for newer multi-alias records, so discovery also reads `additional_aliases`. When `OMLX_BASE_URL` points at another oMLX instance, set `OMLX_MODEL_SETTINGS_PATH` to that instance's `model_settings.json`; otherwise status-only aliasing is the only resolution available. Generated configurations, Junie profiles, LiteLLM aliases, the managed Open WebUI embedding route and this documentation all speak the alias vocabulary. The LiteLLM chat catalogue also drops an Ollama entry when an oMLX checkpoint has the same normalized identity, so removing the local Ollama copy cannot leave a dead gateway alias; `scripts/lib/omlx.py` maps a canonical id back to its served alias (`served_alias_for`, `resolve_served_alias`, `canonical_model_id`, `served_alias_index`). An older `DOTFILES_ROLE_MODELS` entry, a prior-ledger LiteLLM row or a hand-written tier reference therefore keeps resolving instead of breaking.

Curated modality preference, not discovery order, decides locally served modalities: `cohere-transcribe` before `qwen3-asr`, `jina-reranker` before `jina-reranker-v3-mlx`, `embeddinggemma-2` for embeddings, `d1-omni` for decisions (`ai_models.LOCAL_MODALITY_PREFERENCES`). LiteLLM publishes the alias id and drops a duplicate canonical spelling of the same STT checkpoint **only while its replacement alias is actually served**; the distinct `qwen3-asr` checkpoint stays published as the STT fallback, because Cohere can be listed while still failing qualification. Other curated predecessors are suppressed only while their replacement is served (`ai_models.LOCAL_MODALITY_PREDECESSORS`), so a catalogue outage can never remove the last usable modality.

Anthropic family aliases such as `claude-opus`, `claude-sonnet` and `claude-haiku` are protocol compatibility names for an underlying local checkpoint, not independent chat models. Local discovery skips rows carrying `anthropic_family_tier` so they neither duplicate the underlying model nor enter capability probes; an ordinary checkpoint with one of those names is not hidden unless oMLX flags it as a family alias. This filter assumes oMLX advertises the underlying checkpoint separately (as it does on this host); if a future server exposes only the family alias, verify that the underlying route appears before relying on local discovery.

### Runtime fallback chains

OMO-Slim 3.0.10 accepts an agent `model` as an ordered array and advances to the next entry when a model fails. The four local presets (`local`, `local-quiet`, `local-loud`, `local-solo`) therefore carry up to three models per role, best first, built from the ranked qualified category pool. A role with one servable candidate keeps the historical plain string, because an array of one cannot advance. Council seats keep a single primary each so councillor diversity is never collapsed into a fallback family.

An explicit `DOTFILES_ROLE_MODELS`/`--role-model` entry is a **hint**: it is resolved canonical→alias and promoted to the head of the chain when it is servable, and otherwise logged and dropped in favour of the ranked winner. The caveat is structural: a model that is absent at generation time — a `/Volumes/dock` model on an unmounted drive, for instance — cannot be in a chain, because the generator can only order what discovery returned. That is exactly why chains come from the discovered pool rather than from a static list.

## Caddy

When enabled, `/omlx/*` is a read-only reverse proxy to the local oMLX service. Administrative and mutating endpoints are blocked. The route is gated by `DOTFILES_RUN_OMLX_SETUP=1`. With no `OMLX_API_KEY` configured, oMLX binds loopback only and skips its own API key, so Caddy is the sole external entry point and carries `basic_auth` for `lan`/`public` access modes.

## Capability mapping

### Typed discovery and audio endpoint evidence

Discovery uses typed `model_type` metadata where available: LLM/VLM entries receive chat capabilities, speech-service types receive `stt`/`tts`, and embedding/reranker/unknown types are excluded from chat role pools. `audio` on a chat model means it accepts audio input in a chat completion and can be asked about it (hearing); it never denotes a speech service. This is classification, not proof that every advertised operation works end to end. Behavioural qualification, its identity-bound cache and route inspection are documented in [media.md](media.md); a model that fails the sight check loses its vision candidacy, and a model that fails the acoustic check loses its hearing candidacy, even when this table grants it.

Audio-service reality check: the benchmark artifact records measured oMLX inference runs for chat models only; its Ollama comparison rows use the Ollama OpenAI-compatible endpoint. These rows do not prove an oMLX STT or TTS operation. An audio endpoint is PROVEN only when its request/response operation has been exercised against that endpoint; metadata-discovered STT/TTS entries alone are ASSERTED capability, not end-to-end service evidence. The original benchmark was a host-local, untracked deepwork artifact, not a file accessible in a clean checkout. These measurements cannot be independently reproduced from this document; run protocol-specific probes on the target host.

| oMLX metadata | Repository capability |
|---------------|-----------------------|
| `model_type=llm` or `vlm` | `completion` and optimistic `tools` |
| `thinking_default` or `enable_thinking` | `thinking` |
| `model_type=vlm` | `vision` |
| `realtime_voice=true` | `audio` hearing candidate; the acoustic probe must pass, and a failed probe removes it |
| `model_type=audio_stt` | `stt` (speech to text service) |
| `model_type=audio_tts` | `tts` (text to speech service) |
| `model_type=audio_sts` | No chat capability; speech-to-speech service type with no routed consumer yet |
| `embedding`, `reranker`, or unknown type | Fail-closed: excluded from chat role pools |
| Missing `is_moe` metadata | Read the model's own `config.json` expert counts (`num_experts`, `n_routed_experts`, `num_local_experts`, including nested `text_config`); fall back to an `A#B` name marker, otherwise treated as dense. |

Tool support is optimistic for language and vision models because their served API is tool-capable; this has a documented false-positive risk when upstream metadata does not expose an override field.

### Effective context and client ceilings

Four different numbers are involved in long-context support: the model's architecture maximum, the server's configured window, the per-client ceiling and the prompt-plus-output the runtime actually admits. Dotfiles never treats an architecture maximum as an advertised effective window.

`DOTFILES_LOCAL_CONTEXT_CEILING` sets the per-host client ceiling used by Pi (`contextWindow`/`maxTokens`) and OpenCode (`limit.context`/`limit.output`). It defaults to 131,072 and floors unknown native context at 32,768; it can only lower a model's reported native window, never raise it. Output keeps an 8K reserve and a 32K cap. Set a higher value only after an owner-host request demonstrates that the selected engine and available memory admit it; server settings, residency and concurrency remain owner-owned.

On 6 December 2026 a 128 GB M3 Max admitted a 262,167-token prompt to `Qwen4-35B-A3B-oQ4e-mtp` (1 output token, 178 s, about 643 prompt tokens/s, no swap), while the oMLX global sampling setting remained at 32,768. That is dated evidence for one model on one host, not a fleet guarantee or a reason to raise a default.

The client path needs separate evidence. OpenCode's native auto-compaction is disabled so DCP remains the sole automatic compactor, and OpenCode can still accept an oversized single attachment instead of refusing it. Pi has its own compaction settings and its overflow recovery must be qualified per host. Use the on-demand probe to measure the model/server admission path:

```bash
scripts/verify-local-context.py --model <exact-omlx-id> \
  --prompt-tokens 167232 --max-output 32768 --total-limit 200000 --apply
scripts/verify-local-context.py --model <exact-omlx-id> \
  --prompt-tokens 229376 --max-output 32768 --total-limit 262144 --apply
```

The first row is a 200,000-total ceiling with the full 32,768 output cap, so its prompt budget is 167,232 tokens. Keep that arithmetic explicit: the ceiling is total context, not prompt capacity. The probe reports prompt, completion and total tokens, elapsed time, finish reason, marker retention, oMLX RSS and swap. It does not prove that a client refused or compacted an over-cap request; record that client path separately. It never runs during deployment and does not change configuration.

A row qualifies only when the measured prompt reaches at least 95% of the requested prompt tokens, the prompt/completion/total accounting is internally consistent, and the response stops with the qualification marker. The validated origin is checked before the authenticated status preflight, rejecting non-loopback hosts, userinfo, query and fragment. An explicit context-limit rejection is `context_refused`; authentication, rate limiting, other HTTP errors, calibration failures, timeout, transport failure and malformed responses remain distinct non-success statuses.

### Owner-qualified tool and thinking capabilities

oMLX 0.8.5 can report `thinking_default: null` and no tool fields even when a model does call tools and emit reasoning. Strict admission treats that as unknown rather than inferring support from the model type. An owner can bridge the gap with the on-demand probe:

```bash
scripts/verify-local-capabilities.py --model <served-alias-or-canonical-id> --apply
scripts/verify-local-capabilities.py --all --apply
make local-refresh   # probe chat capabilities and media routes, then regenerate local consumers
```

The probe performs a two-turn tool call and a reasoning check, then writes a private, expiring cache at `~/.local/share/dotfiles/local-capabilities/cache.json` (mode 0600). An entry is consumed only for the exact provider, endpoint origin, model id and observed status fingerprint that was probed; negative results are retained for diagnosis but never admitted, and entries expire after seven days by default. Remove the cache to return every consumer to metadata-only admission. The probe never runs during deployment, and the cache is not committed. That is deliberate: a probe loads the model and performs real inference, so making it automatic would turn deterministic configuration generation into a host-dependent benchmark (minutes of latency and memory pressure for a large model) and could change a preset because a probe happened to run. The safe default is the opposite: missing thinking or tool evidence is treated as unknown and the model is **not** admitted to the role, rather than assigned on the strength of its file type. The explicit, cached probe is the bridge when the owner has decided the model should be eligible.

The alias is the request spelling: `--model qwen4` matches the served alias and probes with it, while `--model Qwen4-35B-A3B-oQ4h-mtp` still matches the canonical status id. A behavioural miss is retried once; a transport failure preserves the last good entry rather than overwriting it with a false negative. `make local-refresh` runs the full probe and then regenerates the local consumers. Prefer this evidence-based path over a static capability override.

The probe writes evidence; it does not regenerate clients. Apply it with the affected generator (`configure-opencode-tier.py --preset <tier>`, `configure-pi.py`, or `make configure`) and confirm the resulting role map. Removing or expiring the cache does not revoke already persisted assignments; regenerate again to return to the previous selection. Recommended owner sequence: snapshot the generated JSON, probe without regeneration and confirm it is unchanged, regenerate and confirm the newly eligible exact routes, delete/expire the cache without regeneration and confirm the persisted config is unchanged, then regenerate and confirm the previous selections return. A final `make verify` on the intended tree closes the loop.

## oMLX and Ollama parity

| Capability | oMLX | Ollama |
|------------|------|--------|
| SSD-persistent KV cache | Yes | Not this integration's default |
| Continuous batching | Yes | Yes |
| Anthropic API | Yes | No direct `/v1/messages` surface |
| Audio endpoints | Yes | Not assumed by this integration |
| Admin UI | Yes | No equivalent used here |
| Pull CLI | No; use HF/admin management | Yes |
| `/api/*` routes | No | Yes |
| GGUF ecosystem / Modelfile | No | Yes |
| Windows and Linux | No | Yes |

## Model management

Keep oMLX and Ollama model sets **disjoint**. Both services can coexist under the oMLX gate, but duplicating large models increases memory contention on a 128 GB workstation. oMLX models are MLX safetensors directories, not GGUF files:

```text
~/.omlx/models/<model>/config.json
~/.omlx/models/<model>/*.safetensors
```

Download and manage models through the admin UI at `http://<OMLX_HOST>:<OMLX_PORT>/admin` or the supported Hugging Face workflow. The repository does not pull models or manage model directories.

## Model directories and the shared-store policy

`model.model_dirs` is an ordered list, and the ordering is the behaviour: oMLX resolves a model name against the first root that has it.

```text
~/.omlx/models              # internal, always present
/Volumes/dock/.omlx/models  # external; its models vanish when the volume is unmounted
/Volumes/bag/.omlx/models
```

`model_fallback: true` is server-side only. It lets oMLX fall back between *its own* roots; it cannot help a client that already named a model which is no longer discoverable. Local presets therefore carry runtime chains (above) instead of trusting a single name.

No single store is reusable by every tool. `huggingface_hub`, `mlx-lm`, Transformers and most downloaders honour `HF_HOME`/`HF_HUB_CACHE`, and oMLX can serve a Hugging Face cache snapshot path directly (its S3 tokenizer is registered that way), but Ollama's content-addressed blobs are not reusable by other tools, and another tool's files are not importable into Ollama without an explicit create step. The policy is therefore:

- keep one model root per engine (`~/.omlx/models`, `~/.ollama`) plus the current ordered external roots;
- use `hf download --local-dir` when a tool needs a plain model directory, and symlink only where the consumer actually follows symlinks;
- **do not move model files** and **do not set `HF_HOME`** as part of a generated configuration change; a storage migration needs its own archive/restore plan and explicit approval.

Adopting a shared Hugging Face cache root is a separate decision, not a side effect of a model refresh.

## Not managed

- The oMLX menu-bar app and native app lifecycle.
- Cluster or multi-Mac mode (experimental).
- Custom Metal kernels, which require full Xcode tooling.
- `omlx launch <tool>` integrations; repository configure scripts supersede them.
- The embeddings API beyond the single managed consumer: the Open WebUI embedding route requests the `embeddinggemma-2` alias over the OpenAI-compatible endpoint (gateway alias `omlx/embeddinggemma-2`), and nothing else in this repository calls `/v1/embeddings`. That direct route is credential-optional: a loopback oMLX running with `skip_api_key_verification=true` needs no `OMLX_API_KEY`, and the WebUI `openai` engine then receives the `none` placeholder the local modality catalogue uses for keyless upstreams. Only the LiteLLM gateway route requires a key.

Existing installs: persisted `server.port` wins when `OMLX_PORT` is unset; align via `OMLX_PORT=<your port>`.

## Splash (external engine)

oMLX 0.7.1rc1 launches Splash — an external Metal engine serving Qwen3.8 and Qwen3.6 models with DFlash2 speculative decoding — as a separate process on the same model list, API and dashboard; vision checkpoints accept images. The brewfile installs it from `incoai/tap` next to the oMLX tap. Splash-served models appear in discovery with upstream's own typing (batched engine records); the specialized-name guard keeps non-chat entries out of chat candidates. Install notes: the formula is `incoai/tap/splash` (`/opt/homebrew`-agnostic via the shared Brewfile flow).
