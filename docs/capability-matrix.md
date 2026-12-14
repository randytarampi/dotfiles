# Agent Tool Capability Matrix


Optional inference: OpenCode, Pi, Junie and LiteLLM support explicitly credentialed Groq, Mistral, Cloudflare Workers AI and NVIDIA NIM routes; GitHub's OpenCode review workflow provides trusted single-model selection with the existing Big Pickle default. This does not imply that other tools have runtime 429 fallback. See [optional-inference.md](optional-inference.md).

This matrix records the supported integration surface for each agent. “Native” means the tool consumes the configuration directly; “adapter” means an ACP bridge or compatibility layer is used. **Owner report (2026-11-07):** LiteLLM is working in Codex CLI, Junie, IntelliJ, Xcode, Paseo, OpenCode and Pi; this report is not an independent route/denial test. **2026-11-09 closeout:** Hermes had a real gateway one-shot task; new Junie groups were visible in the installed runtime picker, but a selected-group inference task was NOT RUN. Source delivery, gateway-wire proof and installed-consumer proof remain distinct. Client-family behaviour is documented in the corresponding client guides; the [modernization roadmap](modernization-roadmap.md) remains a temporary navigation entry point until its tracked-file retirement is approved. [GitHub issues](https://github.com/randytarampi/dotfiles/issues?q=is%3Aissue%20is%3Aopen) are the live work queue.

| Tool | Providers | MCP | ACP | Skills | Presets | Guidance | Meridian | Local Fallback | Telemetry | Voice | i18n |
|---|---|---|---|---|---|---|---|---|---|---|---|
| opencode | OpenAI, Anthropic, Ollama/oMLX/Ollama Cloud, OpenCode Zen, GitHub Copilot, Meridian | native OpenCode config; global registry template | native `opencode acp` | yes, `~/.config/opencode/skills` | yes, registry-derived tiers (17) | yes | yes | native tiers incl. `local-solo` | not collected | full (STT+TTS) | env-vars |
| OpenCode Desktop | not configured by this repository — the cask is a managed optional install whose runtime is independent of the CLI configuration | not assessed | not assessed | not assessed | not assessed | not assessed | not assessed | not assessed | not collected | not assessed | not assessed |
| codex | OpenAI, Ollama and oMLX via `config.toml` profiles | TOML adapter from global registry | `codex-acp` adapter | yes, `~/.codex/skills` | pool-driven local profile | yes | yes, through provider URL/profile | Native local model profiles (no ACP variant) | env var + config | none | env-vars |
| hermes | Owner-host 2026-11-09: selected `dotfiles-litellm` provider with served `ollama-cloud/glm-5.3-flash`; one plain `hermes -z` task returned `READY` via `/chat/completions` with scoped credential (#217 closed) | not assessed | Paseo ACP adapter in repo; host behaviour unverified | not assessed | not assessed | not assessed | not assessed | selected model qualified for one-shot chat; separate auxiliary vision/web-summary tasks NOT RUN | not assessed | not assessed | not assessed |
| junie | JetBrains/cloud, OpenAI, Meridian, Ollama, oMLX; Cohere/Poolside groups and guarded LiteLLM twins delivered (#232) | native shared `~/.ai/mcp/mcp.json` | `junie --acp true` | yes, `~/.ai/skills` (`~/.junie` symlink) | model groups; installed Junie 4020.6 lists `custom:litellm-cohere` and `custom:litellm-poolside`; actual group task NOT RUN (#83 closed with owner-accepted deferral) | yes; no verified redaction hooks (UNKNOWN) | no direct Meridian integration | Native local model groups (no ACP variant) | IDE setting | none | env-vars |
| pi | OpenAI, Anthropic, Ollama/oMLX/Ollama Cloud, Meridian | adapter-owned `~/.pi/agent/mcp-adapter.json` via `pi-mcp-adapter` | `pi-acp` | yes, `~/.pi/agent/skills` | subagents | yes, `~/.pi/agent/AGENTS.md` | yes, as a `models.json` provider | Pi tier-resolved local providers (no ACP variant) | env var + config | stt-only | plugin; optional UI extension |
| cortex | Snowflake Cortex only | native Cortex MCP (`cortex mcp add`) | native `cortex acp serve` | yes, `~/.snowflake/cortex/skills` | no | yes, `~/.snowflake/cortex/AGENTS.md` | no | N/A | no local opt-out | none | env-vars |
| claude | Anthropic and compatible `ANTHROPIC_BASE_URL` endpoints | native Claude configuration | `claude-agent-acp` adapter | yes, `~/.claude/skills` | settings | yes | via environment/provider URL | Native CLI endpoint overrides (no ACP variant) | env var | stt-only | env-vars |
| Claude Desktop | Anthropic or explicitly applied third-party gateway (Chat/Cowork/Code) | not assessed | not assessed | not assessed | not assessed | not assessed | not assessed | not assessed | not assessed | not assessed | not assessed |
| Claude CLI | Anthropic-compatible endpoints; standalone LiteLLM CLI wrapper | native Claude configuration | `claude-agent-acp` adapter (separate from standalone CLI wrapper) | yes, `~/.claude/skills` | settings | yes | via environment/provider URL | Native CLI endpoint overrides (no ACP variant) | env var | stt-only | env-vars |
| copilot | GitHub Copilot; owner-reported functioning opt-in `scripts/copilot-litellm` launcher; native BYOK UNSUPPORTED on installed CLI 1.0.105 (#218 not planned) | MCP: `~/.copilot/mcp-config.json`; no native `providers.json` capability observed in installed 1.0.105 | Copilot ACP adapter | yes, `~/.copilot/skills` | no | yes | no | Native custom-provider route versioned UNSUPPORTED; existing launcher retained, not a verified native fallback | no local opt-out | none | env-vars |
| gemini | Google Gemini / environment-configured providers | native/config varies by CLI | `gemini --acp` adapter | yes, `~/.gemini/skills` | no | yes | no | No repo-managed local fallback; native local support UNKNOWN | env var | none | env-vars |
| cursor | Cursor-configured providers; installed `cursor-agent 2026.08.11-e8db854` rejected scoped LiteLLM key before egress, Desktop is server-origin (#219 owner-accepted UNSUPPORTED) | native `~/.cursor/mcp.json` | `cursor-agent acp` | yes, `~/.cursor/skills` | no | yes | no | No approved private LiteLLM route; no public ingress authorized | no local opt-out | none | env-vars |
| cline | Cline-configured providers | native/config varies by extension | `cline --acp` | yes, shared skill distribution | no | yes | no | N/A | env var (Cline OTel) | none | env-vars |
| agy | Antigravity-configured providers | native `~/.gemini/config/mcp_config.json` | native `agy-acp` bridge | yes, `~/.gemini/antigravity-cli/skills` | no | yes | no | N/A | no local opt-out | none | env-vars |

Standalone Codex CLI has an opt-in LiteLLM gateway profile with `DOTFILES_CODEX_LITELLM_MODEL` and is owner-reported working ([#82](https://github.com/randytarampi/dotfiles/issues/82), closed). In the owner's `com.openai.codex` desktop build `26.1201.41126`, the surfaces labelled **ChatGPT Work** and **Codex** reportedly display LiteLLM Proxy models via `[profiles.litellm]`; this is **owner-reported picker/route evidence**, not independent proof of a selected GUI inference task, key-denial test or rollback. The same build exposes no separate hosted Chat surface. The shared `~/.codex/config.toml` does not redirect ordinary hosted ChatGPT web Chat or Work sessions. [#216](https://github.com/randytarampi/dotfiles/issues/216) tracks the outstanding desktop qualification. See [ChatGPT Desktop surface qualification](chatgpt-desktop.md).

Claude Desktop has a secret-free export scaffold (`scripts/export-claude-desktop-gateway.py`). The owner also wrote a backed-up native gateway configuration and relaunched the installed app; an independent dedicated-key `/v1/messages` gateway-wire request succeeded, but the third-party inference panel **failed to load**. Chat, Cowork and Code GUI tasks are all **NOT RUN**; [#209](https://github.com/randytarampi/dotfiles/issues/209) closed on 16 November 2026; this is not evidence that native Desktop Chat, Cowork or Code inference succeeded. This is not Claude CLI acceptance. Other independent tool families are [Gemini #210](https://github.com/randytarampi/dotfiles/issues/210) (closed with an owner-accepted, version-specific Gemini-native gateway limitation), [Hermes #217](https://github.com/randytarampi/dotfiles/issues/217) (closed after a selected gateway chat task; auxiliary tasks not separately proven), [Copilot CLI #218](https://github.com/randytarampi/dotfiles/issues/218) and [Cursor #219](https://github.com/randytarampi/dotfiles/issues/219) (both closed with owner-accepted versioned unsupported native routes), and [VS Code #220](https://github.com/randytarampi/dotfiles/issues/220) (closed with its documented version-specific unsupported native endpoint and acceptance limits).

## Context Mode

Context Mode is an opt-in, default-off native context-management layer (`DOTFILES_RUN_CONTEXT_MODE_SETUP=0`), not a replacement for DCP, Basic Memory, CodeGraph or Context7. Source integration is recorded here; no installed-host acceptance has been run. See [Context Mode](context-mode.md).

| Client | Managed surface | Registration path |
|---|---|---|
| opencode | `context-mode@latest` plugin; DCP keeps automatic compaction ownership | manifest + generator; `ctx_*` approvals emitted unconditionally |
| pi | `npm:context-mode` native package | `configure-pi.py` package list |
| claude-code, codex, gemini, qwen, copilot-cli, vscode, kiro, zcode, omp | upstream hooks, MCP and bundled skills | `scripts/lib/context_mode_native.py` after every other config writer |
| claude desktop, codex desktop, cursor, junie, jetbrains/intellij, antigravity, cline, cortex, open-webui, omlx | none; their existing providers, MCP, skills and guidance stay authoritative | not a native upstream Context Mode target; do not fake it with a generic MCP entry |

## Tier families and service lanes

- The registry contains 17 tiers: three local resolution profiles (`local-quiet`, `local`, `local-loud`) plus standalone `local-solo`; see [tiers.md](tiers.md) for the canonical table. The verifier derives the count from the registry.
- OpenCode also supports `local-solo`, selected with `scripts/configure-opencode-tier.py --preset`. Junie and Pi receive the selected family through their generators.
- OpenAI Flex/Fast lane aliases are gated by `DOTFILES_USE_OPENAI_SERVICE_LANES` (default `0`). Clients receive aliases only when the gate is enabled and the genuine direct OpenAI API-key route is active. See [LiteLLM Proxy](litellm.md#openai-service-lanes-flexfast).
- Pi's local effective context window is capped at the minimum of native context, when known, and client cap; unknown native context has a 32768 fallback floor. The default client cap is 131072. See [Pi](pi.md#effective-context-window).

## Local-service fleet disposition

| Tool | Local chat service use | Audio service use | Unsupported disposition |
|---|---|---|---|
| OpenCode | Ollama and gated oMLX via shared tier selection | Voice plugin: whisper-cli/OpenAI STT and optional discovered oMLX STT; Piper TTS | — |
| Junie | Ollama/oMLX via generated model profiles | Unsupported | No Junie voice integration |
| Pi | Ollama/oMLX providers and tier selection | sherpa-onnx STT | TTS unsupported |
| Codex | Ollama/oMLX through generated provider profiles | Unsupported | No voice integration |
| Open WebUI | Registry-managed local engine connections | Audio settings managed by the reconciler; task configuration is not managed (planned) | — |
| Paseo | OpenCode/Pi/other agent sessions are separate consumers; no implication that Paseo uses LiteLLM for every modality | Owner-qualified STT/TTS HTTP route and persisted overrides now use **direct loopback oMLX**, not the earlier LiteLLM relay | Actual in-app dictation/voice task and daemon consumption remain **NOT RUN** ([#222](https://github.com/randytarampi/dotfiles/issues/222)) |
| Hermes | Owner-verified selected LiteLLM chat one-shot task on `ollama-cloud/glm-5.3-flash` | Auxiliary voice/vision/web-summary consumers not independently qualified | #217 closed on bounded chat route proof, not a tool or all-auxiliary guarantee |
| Other listed agents | No generated local service consumer unless their row explicitly says otherwise | Unsupported | See each tool's local-fallback and voice cells above |

| AMD local service | Disposition |
|---|---|
| Ollama via Vulkan | Planned; serving and discovery verification only. Not benchmarked. |

## Local media routes

All configured tools share one capability vocabulary and one inspection command rather than per-tool audio semantics. `scripts/detect-media.py routes --json` reports speech-to-text, text-to-speech, vision and acoustic routes with `qualified`, `unverified`, `available` or `unsupported` state; `qualify` writes the identity-bound media cache, and `inspect-media.py` composes bounded dialogue, visual and acoustic observations. Metadata is discovery only, and v1 selects no cloud fallback or gateway alias. Projected skill availability varies by tool and session; the local command remains the fallback interface, and a session that can use neither the skill nor the command must not improvise a substitute. See [media.md](media.md).

## Configuration notes

- Providers use each tool's native environment/config format. The OpenCode tier registry is reused by Pi, Junie, and local fallback generation where useful.
- `configs/mcp/global-mcps.json` contains templates for the eleven registry targets. The Pi template is present in each target; Cortex MCP remains deliberately native and is not merged into the global registry.
- `scripts/configure-acp-agents.py` detects installed ACP commands with `shutil.which` and generates ordinary wrappers only. It does **not** emit `--local` ACP variants. Local model selection remains with each supported native client/provider/profile; Gemini has no repo-managed local fallback.
- `scripts/configure-skills.py` reconciles the canonical store into all target directories, including Pi, Cortex, Antigravity, and Junie's resolved `~/.ai`.
- Meridian is an OpenCode plugin and provider endpoint. Pi consumes it through its generated `models.json`; tools marked “no” have no direct Meridian wiring. No router layer sits between clients and LiteLLM, and Mozart's retirement left no additional per-tool ACP target.
- Xcode's LiteLLM integration is credential-only: an installed, identity-checked app and all three opt-in gates permit a private `xcode.key`. IDE consumption, effective authentication and routed inference remain UNKNOWN. Keys are per client, not per operating system; see [litellm.md](litellm.md).
- `scripts/configure-hermes.py` registers the opt-in `providers.dotfiles-litellm` when `DOTFILES_RUN_HERMES_SETUP=1` and `DOTFILES_USE_LITELLM_PROXY=1`; the separate owner-selected active-model option preserves unrelated provider state. On 2026-11-09 the owner session selected the served `ollama-cloud/glm-5.3-flash` alias, provided the scoped Hermes credential through the installed provider entry/Settings (this build did not use `key_env` at request time), and completed one `hermes -z` chat task through the gateway. This does **not** qualify each auxiliary route, tool call or denial case; retain the private pre-flip backup for rollback. See [#217](https://github.com/randytarampi/dotfiles/issues/217).
