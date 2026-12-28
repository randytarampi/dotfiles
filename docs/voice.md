# Voice Plugin (opencode-voice)

> Deep reference for voice plugin configuration, tier mapping, and dependencies.

OpenCode voice support is provided by [`@renjfk/opencode-voice`](https://github.com/renjfk/opencode-voice) — a TUI-only plugin that adds voice input (STT) and output (TTS) to the OpenCode terminal interface. (The v2-era fork `@bojackduy/opencode-voice` is retired: its headless-context crash (adaptV2Context) broke TUI starts; upstream is native v2 again, and the writer removes stale entries the fork previously managed in `cli.json`.)

---

## Key Properties

- **TUI-only**: The plugin only hooks into the TUI, not the desktop app or VSCode extension
- **Configured in `cli.json`** (OpenCode v2's global TUI-client-only plugin file): written by `configure-opencode-voice.py`; the manifest-driven spec lives in `cli_plugins` in `configs/opencode/opencode-plugins.json`, and tier options are attached by the writer
- **Tier-aware**: Voice LLM endpoint and STT backend are selected based on the active preset
- **Gateway-first speech**: When `DOTFILES_USE_LITELLM_PROXY=1` and the gateway serves an audio model, STT uses the LiteLLM route (`omlx/cohere-transcribe` on this host) with the scoped client key. Direct oMLX/Ollama and OpenAI Whisper are fallbacks used only when proxying is disabled or no served audio route exists. Paseo and Open WebUI are gateway-first; when the gateway serves no speech route, complete evidence (fetched served inventory and generated-config ledger) plus `DOTFILES_USE_DIRECT_MEDIA_FALLBACK=1` selects the qualified direct oMLX route with the engine key, while the default gate of `0` refuses and names the gate. Errors, unknown inventories and unreachable engines never authorise that fallback (see [#451](https://github.com/randytarampi/dotfiles/issues/451)). OpenCode voice TTS remains local Piper because the plugin ignores HTTP TTS.

---

## Voice Config Generation

`scripts/configure-opencode-voice.py` writes `~/.config/opencode/cli.json` with a tier-aware voice plugin entry of the form `{"package": "@renjfk/opencode-voice@latest", "options": {…}}`. It merges with any pre-existing `cli.json` (including entries upstream migrates from `tui.json`, and both the entry-array and the `{plugins: [...]}` object root upstream consumes), preserves every unrelated entry, and preserves unknown option keys the user set (e.g. `sttAutoSubmit`, `ttsVoice`). It is called automatically by `configure-opencode.py` after tier switching.

Two transition guarantees:

- **Creation is deferred**: when `cli.json` does not exist yet and the tier resolution produced no voice route, the writer creates nothing — upstream's first-start migration of supported `tui.json` settings only runs while `cli.json` is absent, and an empty placeholder would strand them. The file appears once a route resolves (or on the next run after an upstream migration).
- **tui.json clean-up is conditional**: only after a successful cli.json write with a route actually installed, only the writer's own managed entries are removed (the current spec plus the previously managed `@renjfk/opencode-voice`), never unrelated keys or the file itself.

Voice capture submits speech immediately to STT; unlike the editable v1 composer flow, there is no pending transcript to edit before submission. This describes submission timing only, not verified cancellation or optional TTS behaviour.

Gateway-first routing applies before the backend column below: when proxy mode is enabled and the gateway serves an audio model, that route wins. The table describes the routes used when proxying is disabled or, with `DOTFILES_USE_DIRECT_MEDIA_FALLBACK=1`, when the gateway serves no speech route; the default gate refuses instead of silently switching engines. Turning the gate off after a direct fallback does not silently rewrite saved adapters: Paseo replaces only a header-managed private `dotfiles-voice.env`, keeping a 0600 `.bak` and refusing user-owned content; Open WebUI reports a refusal and leaves its owned audio settings for owner reconciliation rather than restoring a credential it no longer holds. Remove or reconcile the owned audio settings deliberately. Paseo's persisted `features.dictation.stt`, `features.voiceMode.stt` and `features.voiceMode.tts` outrank its daemon environment, so a stale persisted route must be reconciled explicitly; the generator refuses conflicting persisted values rather than claiming success. The shared route decision covers Paseo and Open WebUI speech; OpenCode's voice plugin keeps its own local Piper path and is outside this fallback.

| Tier | Voice LLM | STT Backend |
|------|-----------|-------------|
| **local** | Best local Ollama/oMLX model (auto-detected) | oMLX `cohere-transcribe` when served, else `qwen3-asr`; whisper-cli (local) otherwise |
| **local-solo** | Best local Ollama/oMLX model (auto-detected) | oMLX `cohere-transcribe` when served, else `qwen3-asr`; whisper-cli (local) otherwise |
| **pro** | `gemma4:31b` via Ollama Cloud | whisper-cli (local), OpenAI STT if key available |
| **pro-plus** | `gemma4:31b` via Ollama Cloud | whisper-cli (local), OpenAI STT if key available |
| **pro-plus-anthropic** | `gemma4:31b` via Ollama Cloud | whisper-cli (local), OpenAI STT if key available |
| **plus** | `gpt-6-luna` via OpenAI | OpenAI STT |
| **plus-anthropic** | `gpt-6-luna` via OpenAI | OpenAI STT |
| **anthropic** | Meridian proxy or `claude-haiku-5-5` | whisper-cli (local), OpenAI STT if key available |
| **free** | OpenAI-compatible remote endpoint; no Ollama requirement | whisper-cli (local) |
| **omo-slim-openai** | `gpt-6-luna` via OpenAI | OpenAI STT |
| **omo-slim-thirty-dollars** | `gpt-6-luna` via OpenAI | OpenAI STT |
| **omo-slim-forty-dollars** | `gpt-6-luna` via OpenAI | OpenAI STT |
| **omo-slim-opencode-zen-free** | OpenCode Zen | whisper-cli (local), OpenAI STT if key available |

**Meridian detection**: `is_meridian_configured()` from `constants.py` controls Meridian routing for voice. If it returns true, the Anthropic tier uses Meridian as the voice LLM endpoint. Otherwise it falls back to direct Anthropic API.

**Cloud STT upgrade**: In gateway mode, discovery resolves the served `audio_stt` alias through LiteLLM (for example `omlx/cohere-transcribe`, with `qwen3-asr` as the ordered fallback) and writes `sttEndpoint`/`sttModel`/`sttApiKeyEnv` for that route. If no gateway audio route is available, the configurator falls back to the direct oMLX route when the scoped gateway credential is present, then to OpenAI `/v1/audio/transcriptions` or local whisper for tiers that request them.

**Local voice model selection**: Cleanup/normalization candidates come from both local Ollama and oMLX discovery, with a resident oMLX completion model preferred; speech services are never cleanup candidates. The hearing bucket and the media route report are not cleanup sources; see [media.md](media.md). Cloud tiers respect `DOTFILES_USE_LOCAL_OLLAMA` (default: true) to control whether local models replace the cloud LLM endpoint.

**Normalization LLM selection** uses completion-capable candidates from both local engines when local selection applies, preferring a resident oMLX model and never selecting speech services. With proxy mode enabled, a locally selected cleanup model must resolve to an exact gateway-served alias and the OpenCode voice plugin must receive `LITELLM_OPENCODE_KEY` in its runtime environment; a client-key file used for catalogue inspection alone does not satisfy this runtime requirement. STT selection is separate: in gateway mode it selects the served oMLX `audio_stt` alias; otherwise it discovers a direct oMLX `audio_stt` model. `DOTFILES_USE_LOCAL_OMLX=false` opts out of the oMLX STT path.

The installed `opencode-voice` consumer (0.11.5) keeps Piper as its default TTS engine. The voice script's endpoint, model and API-key options configure LLM text normalization, not synthesis; it does not emit HTTP TTS settings and logs this limitation honestly. (The earlier 0.5.0–0.6.0 consumers registered no TTS options at all; the 0.11.5 consumer's exact synthesis surface still needs live revalidation after migration — recorded in the migration plan as a machine phase check.) Local HTTP TTS is consumed by the separate Open WebUI audio bundle; `DOTFILES_VOICE_TTS_VOICE` is its named-speaker input, defaulting to `serena` (used only for Qwen3-TTS-family models). The bundle and Paseo use the curated `audio_tts` order with the exact served alias first: `qwen3-tts` before `qwen3-tts-12hz`, canonical Qwen3-TTS checkpoints, or chatterbox. Curated order outranks discovery order and the owner's pin, so every consumer logs the same first selection; a predecessor is suppressed only while the replacement is actually served. The local speech probe allowance defaults to 120 s (`DOTFILES_SPEECH_PROBE_TIMEOUT` for Open WebUI and `DOTFILES_PASEO_PROBE_TIMEOUT` for Paseo) because a first local TTS load can exceed the short health-check timeout. Discovery or a successful probe alone does not establish a consumer outcome; see [Evidence and limits](chat-frontend.md#evidence-and-limits) for the delivered, probe-qualified and consumer-verified distinctions. Chatterbox multilingual v3 requires voice-cloning conditionals and is not default-selected. Piper cannot be configured away with this voice consumer; the config reflects its unavoidable Piper use. The detailed audio probe record is local-only session evidence and is not tracked; the committed evidence summary in [chat-frontend.md](chat-frontend.md#evidence-and-limits) records the shareable outcome and status.

### Submission and insertion behaviour on OpenCode v2 (from the 0.11.5 README)

- **Streaming dictation** inserts the completed text exactly once at finalize — the editable composer insertion path (live text appearing in the input field as you speak) is lost under v2.
- **Batch STT** inserts at the focused editable field. Immediate submission is available via the `/stt-submit` command or the `sttAutoSubmit` option (default `false`), which the writer leaves untouched so the tier selection stays opt-in for the user.

Microphone transport is an explicit policy independent of coding-tier model selection. The current transport remains the default, preserving existing behaviour; changing tiers does not implicitly change microphone transport. Pi continues to use sherpa-onnx.

With `configure-opencode-voice.py`, `--stt-transport local` or `--stt-transport openai` saves that choice across tier changes. Omitting the flag preserves the saved transport. Explicit `--stt-transport auto` reapplies `DOTFILES_USE_LITELLM_PROXY` (`1` selects OpenAI; `0` selects local); if the gate is unset, it uses the saved transport or defaults to local.

The `free` tier is explicitly excluded from Ollama Cloud fallback handling; it does not require `OLLAMA_API_KEY` or a local Ollama daemon for voice.

---

## STT/TTS Dependencies

Voice requires local STT/TTS tooling regardless of tier:

| Component | Install | Purpose |
|-----------|---------|---------|
| `whisper.cpp` | `brew install whisper.cpp` | Local speech-to-text |
| `sox` | `brew install sox` | Audio format conversion (required by whisper-cli) |
| `piper-tts` | `uv tool install piper-tts` | Required by the voice plugin's Piper-only synthesis path |
| Whisper model | Download to `~/.local/share/whisper-cpp/` | STT model file |
| Piper voice | Download to `~/.local/share/piper-voices/` | TTS voice file |

These are installed by `run_onchange_07-install-opencode-plugins.sh.tmpl` (gated on `DOTFILES_RUN_VOICE_SETUP=1`).

---

## Model Defaults

| Component | Env Var | Default | Notes |
|-----------|---------|---------|-------|
| Whisper model | `DOTFILES_WHISPER_MODEL` | `ggml-large-v3-turbo.bin` | Best balance of accuracy (1.5 GiB) |
| Piper voice | `DOTFILES_PIPER_VOICE` | `en_US-lessac-high` | Voice plugin synthesis |
| WebUI TTS voice | `DOTFILES_VOICE_TTS_VOICE` | `serena` | Named speaker, passed verbatim to local model |

Piper voice URL is constructed from components: `en_US-lessac-high` → `en/en_US/lessac/high/en_US-lessac-high.onnx`

### Local ASR and cleanup-model aliases

oMLX serves speech models under aliases. STT candidates are ranked by the curated preference `cohere-transcribe` → `qwen3-asr` (`ai_models.LOCAL_MODALITY_PREFERENCES`) before route qualification, so the alias this repository standardizes on wins on merit rather than because a model happens to be pinned or discovered first. A canonical reference such as `Qwen3-ASR-1.7B-8bit` still resolves to its served alias through `scripts/lib/omlx.py`, so an older override keeps working.

The voice cleanup LLM follows the same alias contract: it resolves through the local role pool, and the shared pool merge (oMLX wins engine-equivalent collisions, alias and canonical identity are deduplicated) is what moves it onto the oMLX `lfm3-omni` alias once Ollama's `lfm3-omni:2b-mxfp8` copy is gone. Nothing here selects a speech model that discovery did not return: a model on an unmounted volume cannot be configured, only recovered at runtime by the local preset's ordered `model` chains (see [oMLX](omlx.md)).

---

## Voice Plugin Config Locations

| File | Purpose |
|------|---------|
| `~/.config/opencode/cli.json` | Global TUI-client-only plugin config (OpenCode v2): the voice plugin entry plus its tier options. Written by `configure-opencode-voice.py`, which merges only its own entry and preserves unrelated entries and directives. Upstream migrates supported global `tui.json` settings on the first v2 TUI start when `cli.json` is absent; project-local entries are never migrated. DCP's `/dcp` panel loads from the `opencode.json` plugins manifest instead (TUI-capable plugins auto-load); see [dcp.md](dcp.md). |
| `~/.local/share/whisper-cpp/` | Whisper model directory |
| `~/.local/share/piper-voices/` | Piper voice directory |
| `~/.local/bin/piper` | Piper TTS binary (installed by `uv tool install piper-tts`) |

---

## Environment Gating

Voice deps in `run_onchange_07-install-opencode-plugins.sh.tmpl` are gated on `DOTFILES_RUN_VOICE_SETUP=1` (default: 0). The voice config writer (`configure-opencode-voice.py`) runs unconditionally — it only writes `cli.json` and always respects the active tier.

## Cross-tool voice support

| Tool | Voice support | Mechanism | Notes |
|---|---|---|---|
| opencode | Full (STT + TTS) | `@renjfk/opencode-voice` plugin (cli.json) | Tier-aware; see sections above |
| pi | STT only | `@juicesharp/rpiv-voice` plugin | TTS not available; hallucination filter configurable |
| claude | STT only | built-in `/voice` dictation | No TTS; speech-to-text only |
| codex | None | — | No voice plugin or built-in support |
| copilot | None | — | No voice plugin or built-in support |
| gemini | None | — | No voice plugin or built-in support |
| cursor | None | — | No voice plugin or built-in support |
| cline | None | — | No voice plugin or built-in support |
| junie | None | — | No voice plugin or built-in support |
| cortex | None | — | No voice plugin or built-in support |
| agy (Antigravity) | None | — | No voice plugin or built-in support |

## Sharing voice infrastructure across tools

Voice plugins are tool-specific — each tool requires its own plugin and cannot reuse another tool's voice runtime. However, the underlying services and models can be shared:

### Whisper models (STT)

Pi uses a fixed sherpa-onnx Whisper model under `~/.pi/models/whisper-base/`. The OpenCode voice plugin uses a separate whisper-cli/whisper-cpp model and format. The two runtimes cannot practically share model files due to different model formats and fixed paths.

### Piper TTS

Piper is OpenCode-only (via `@renjfk/opencode-voice`). No other tool in this repo has Piper integration. The Piper voice model is configured via `DOTFILES_PIPER_VOICE` and managed by `scripts/configure-opencode-voice.py`.

### i18n / locale

No tool in this repo has dedicated i18n plugin support beyond Pi's `@juicesharp/rpiv-i18n` plugin. Locale behaviour for all other tools falls back to the standard `LANG` and `LC_ALL` environment variables (see `dot_dotfiles/shell/.env.example`). Note: `LANG`/`LC_ALL` provide OS locale input to processes; they do not guarantee that each tool's UI is translated. Pi's i18n plugin only localizes participating `rpiv-*` extension UI.

### Why a shared inference server is not a shared voice plugin

Agent guidance (`AGENTS.md`) is plain Markdown; microphone capture, editable insertion, streaming and TTS playback are implemented in each actual client or plugin. **HTTP STT/TTS endpoints are shareable** when a client supports the correct wire protocol, voice/model IDs and authentication; the local oMLX and scoped LiteLLM routes are examples. They do **not** make an in-process Whisper/sherpa-onnx/Piper plugin automatically configurable to consume that HTTP service. Keep OpenCode Voice's Piper synthesis and Pi Voice's sherpa-onnx dependency unless the installed extension exposes an independently qualified replacement interface. [#222](https://github.com/randytarampi/dotfiles/issues/222) closed its bounded source/protocol acceptance; the installed voice routes remain consumer-specific. [#221](https://github.com/randytarampi/dotfiles/issues/221) contains the service readiness audit. The gateway-first/direct-local adapter decision source is already delivered in `scripts/lib/speech_routes.py` and called by Paseo and Open WebUI generators. [#451](https://github.com/randytarampi/dotfiles/issues/451) remains open for its enablement/default decision, gateway-error precedence, and real installed-consumer/host qualification; do not infer operational completion from source wiring.

## Cross-client local speech qualification

Use the existing typed model discovery and `scripts/lib/selected_service.py` rather than maintaining a second speech registry. `selected_service.select()` first honours an explicit override (even if its qualification is unknown), then keeps a previously selected candidate when its **current and previous** qualifications both remain in `DISCOVERED`, `PROTOCOL_PROBED` or `CONSUMER_VERIFIED`. Otherwise it ranks `CONSUMER_VERIFIED` above `PROTOCOL_PROBED` above `DISCOVERED`, then a caller-supplied preference-list index, then **lexical provider and model ID**; it does not use discovery order as a tie-break. Pinned or favourite models matter here only when an actual caller supplies that preference, and a merely `DISCOVERED` previous route is retained without claiming usable inference. Loaded or pinned status alone does not demonstrate transcription or speech output. Different Whisper GGML, sherpa-onnx, Piper, MLX and LiteLLM model representations do not share files or transport merely because they serve similar tasks.

| Consumer | STT contract | TTS contract | Credential and owner boundary |
|---|---|---|---|
| OpenCode Voice | Local whisper-cli, or the configured OpenAI-compatible `sttEndpoint`/`sttModel` with `sttApiKeyEnv` for a qualified LiteLLM/oMLX STT route | Piper-native synthesis by the configured plugin default; exact installed consumer/version still needs live revalidation | `configure-opencode-voice.py` must preserve owner-managed `~/.config/opencode/cli.json` plugin keys; HTTP STT is supported by the generator path, but HTTP TTS is not |
| Pi Voice | Installed sherpa-onnx native model | No qualified generic HTTP TTS | Pi's extension/package owner controls `~/.pi` and the separate native model state; preserve its supported path without altering model files or role profiles |
| Open WebUI | OpenAI-compatible transcription from a qualified oMLX or scoped gateway route | `audio_tts` model and supported voice ID | Reconcile only the explicitly owned audio projection/ledger with operator approval; the WebUI database, embedding/index representation and non-audio provider connections remain owner-owned ([frontend guide](chat-frontend.md)) |
| Paseo | Typed oMLX STT or an explicitly configured scoped LiteLLM audio route | Typed oMLX/gateway synthesis with approved speaker | Private `paseo.key`, `dotfiles-voice.env` and daemon environment are owner-only; require explicit approved writes and independent daemon credential readback ([Paseo guide](paseo.md)) |

**Acceptance:** inventory exact installed plugin and daemon versions, model digest, voice ID, audio format and sample rate, **input length limit**, endpoint and credential source. Record per-consumer source/config readiness separately from the installed STT/TTS outcome; generator output is not consumer proof. Paseo's private daemon credential acceptance is tracked in [#213](https://github.com/randytarampi/dotfiles/issues/213) and its consumer runbook. Run the existing `test_opencode_voice_gateway_normalization.py`, `test_voice_auth_source.py`, `test_openwebui_audio_transitions.py`, `test_configure_paseo_voice.py`, `test_paseo_audio.py` and `test_selected_service.py` fixtures, then the canonical integrated checks for actual implementation changes. On a consented host, prove one actual STT and TTS task separately for each supported consumer using a **disposable audio fixture and redacted receipt**; no real recordings or external provider calls are permitted in CI. Then test 401, **403**, 404, 429, 500, unsupported audio format or voice, absent or ambiguous model IDs, duplicate aliases, missing scoped/private credentials, timeout, gateway-down, gate-off preservation and no unintended direct, paid or cloud fallback. Do not retain personal microphone audio, install models, expose local services or overwrite preference files merely to qualify a route.

**Scoped rollback:** After a failed adapter or owner-host qualification, restore **only** the previously recorded, demonstrably managed audio route or projection with an operator-approved backup/readback; retain unrelated user settings, provider connections, WebUI database and embedding/index records, Pi extensions, installed speech models and other service listeners. Open WebUI may deliberately leave owned audio settings for operator reconciliation when no matching prior secret is available; Paseo replaces only a header-managed private `dotfiles-voice.env` after writing a 0600 backup and continues to refuse user-owned content. Turning an opt-in gate off must not silently overwrite or revoke existing owner state. If ownership, provenance, key scope or the previous configuration cannot be established, stop and request owner reconciliation rather than deleting the state to make tests pass.

A client requiring native Piper or sherpa-onnx may correctly report HTTP replacement as **not applicable**. [#222](https://github.com/randytarampi/dotfiles/issues/222) retains the source/protocol investigation and closure evidence. New fallback work belongs to [#451](https://github.com/randytarampi/dotfiles/issues/451); its implementation must prove both Open WebUI and Paseo rather than assuming a gateway configuration alone qualifies either.

Qualification fixture note: formal independent-review smoke check only.
Second qualification fixture revision for stale-approval dismissal test.
