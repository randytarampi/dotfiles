# OpenCode

Optional credentialed direct inference providers are described in [optional-inference.md](optional-inference.md). They are not automatically classified as free or included in strict-free fallback chains.

## Host installation and one-way v2 qualification

OpenCode is installed and qualified using the repository's official installer path (`scripts/install-opencode-v2.sh`); the managed binary is `~/.opencode/bin/opencode`. With `DOTFILES_RUN_OPENCODE_TOOLS_SETUP=1`, the script's default mode **installs only when no verified v2 CLI is present**; otherwise it checks the existing installation without updating it. For an explicit official-installer refresh, run `DOTFILES_RUN_OPENCODE_TOOLS_SETUP=1 scripts/install-opencode-v2.sh --install-latest`. The separate managed `opencode upgrade` lane can also refresh latest on its own schedule, followed by plugin-convergence checks. Brew and winget do not own this CLI. Validate the executable actually selected by the login shell, non-login process and launchd service; an installation completed on disk is not proof that the running service uses it. The shared managed binary resolver avoids relying on shell startup scripts. Do not add a global `~/.zshenv` edit merely to work around a diagnostic PATH issue.

**Owner-only Meridian bootstrap (historical macOS v2 cutover, 2 November 2026):** The owner's previously qualified sequence installed the CLI release `2.0.31`, ran `meridian setup --v2 --opencode-bin <resolved-managed-binary>`, verified persistent plugin registration and a real request, and then updated to the latest stable v2. Those version numbers and host results are historical evidence, not a declaration that the same releases are currently qualified. Before repeating this process, inspect the installed Meridian's actual support matrix; stop if its CLI host compatibility cannot be established. After a successful one-time registration, keep `DOTFILES_RUN_MERIDIAN_SETUP=0` so ordinary deploys preserve the entry without repeating an unsupported setup. See [Meridian](meridian.md).

**Preflight and acceptance:** Snapshot and restore-test user-owned OpenCode configuration, memory, Meridian state and applicable service metadata before a one-way migration. Use a single configuration writer. Verify managed CLI version/permissions, native v2 config, plugin loading, MCPs, the configured voice client, authenticated `GET /api/info`, Caddy authentication and WebSocket routing where enabled, and one actual routed request per required consumer. **Verify that no plaintext secret reaches the provider-egress boundary:** use a non-sensitive canary, inspect what a test provider actually receives, and confirm values arrive only through the `~/.env` template path rather than from a transcript or tool argument. There is no request-time redaction plugin: VibeGuard was removed on 2026-11-19, so this property rests on the secret-handling discipline in `AGENTS.md`, not on a plugin. Run a second deployment and compare state for idempotency; `make verify` and green CI alone do not establish live-host acceptance. A failed provider route, plaintext secret egress, lost memory or wrong service binary is a stop condition; restore from verified private snapshots as required, without silently reinstalling v1 or overwriting user-owned files.

**Historical host gotchas:** An inherited OTLP exporter made one instrumented `opencode --version` probe exceed Meridian's timeout; diagnose against a clean child environment rather than globally disabling telemetry. Plugin-cache `@latest` entries can be stale: inspect the actual printed plugin identities and update the specific cache, never weaken exact-match verification. Check for competing brew-managed and repository-managed Caddy instances before starting another listener. Windows official installer path and live CLI discovery were not qualified by the reported macOS cutover; verify Windows independently.

## Web Service

## OMO-Slim Marketplace Agents

Marketplace specialist activation is declared under each preset's `marketplace.agents` entry in `configs/opencode/oh-my-opencode-slim.json`; the managed roster is `alvin/debugger`, `alvin/documenter`, `alvin/fast-generic`, `alvin/validator` and `alvin/janitor` in all presets. `configs/opencode/marketplace-packages.json` owns the managed package list without version pins. `scripts/configure-opencode.py` installs missing packages at the registry latest during deploy and supports `--skip marketplace`; it does not update an already installed package. `scripts/update-opencode-marketplace.py` runs from `_dot--update-system` to update the installed managed packages, verify each package, and report the resulting versions. Activation entries stay canonical `author/name` selectors because OMO-Slim rejects a versioned selector and then invalidates the whole preset. Upstream marketplace specialists inherit the session model; explicit low-cost per-specialist routing is not claimed here and remains blocked pending a supported preset shape and route receipts. After installation or update, restart OpenCode before expecting the agents to appear in its agent registry.

The LaunchAgent runs OpenCode v2 with `opencode serve --port`; launchd owns the service lifecycle. `make opencode-start`, `make opencode-stop` and `make opencode-restart` operate that LaunchAgent. Configure-all generates its plist configuration; no `opencode service` management command or `--service` flag is relied on. The web GUI is an SPA catch-all, so legacy `/health` paths returning HTML are not health evidence. Use authenticated `GET /api/info` (HTTP Basic, default username `opencode`, JSON ServerInfo). Set `OPENCODE_PASSWORD` or, as fallback, `OPENCODE_SERVER_PASSWORD`; never log the password. `OPENCODE_SERVER_PORT` selects the web port (default 4096). The shell wrapper injects a random `--port` only when a **v1** TUI binary is detected inside tmux/zellij. The v2 TUI has no such flag; ACP delegate-flow validation remains a separate installed-consumer check.

OpenCode is the primary AI agent tool in this setup. Its configuration is generated by `scripts/configure-opencode.py`, and its tiers are defined in `configs/opencode/oh-my-opencode-slim.json`; see [docs/tiers.md](tiers.md) for the full tier reference.

## Provider Presets

The `free` and `omo-slim-opencode-zen-free` presets are dynamically composed from fresh catalogue snapshots and route evidence when generated. Selection is fail-closed: missing, stale, malformed or unqualified evidence refuses the selection rather than silently substituting a paid route. These checks establish catalogue and configured-route provenance, not request-time billing, entitlement, privacy or a guarantee of zero cost. No live availability was verified by this documentation update. See [docs/tiers.md](tiers.md) and [docs/litellm.md](litellm.md) for scope and remaining gaps.

### Temporary Disablement and Recovery

Generation refuses to publish an unqualified dynamic preset; it does not automatically switch to a paid preset. Existing installed files are not retroactively repaired until configuration is regenerated. Review the generated selection and its provenance before use.

Catalogue availability and provenance are refreshed during generation; a catalogue listing alone does not prove inference access. Do not treat generated classification as runtime cost enforcement. Request-time admission, entitlement, privacy and paid-route-spy evidence remain outside this mechanism (issue #87).

Four upstream-inspired preset families are represented in the shared registry: [OpenAI](https://github.com/alvinunreal/oh-my-opencode-slim/blob/master/docs/presets/openai-preset.md), [$30](https://github.com/alvinunreal/oh-my-opencode-slim/blob/master/docs/presets/thirty-dollars-preset.md), [$40](https://github.com/alvinunreal/oh-my-opencode-slim/blob/master/docs/presets/forty-dollars-preset.md), and [Zen Free](https://github.com/alvinunreal/oh-my-opencode-slim/tree/master/docs/presets). The first three are selectable with the required provider credentials; Zen Free is evidence-gated and may be withheld when fresh qualifying routes are unavailable. Local deviations are documented in [docs/tiers.md](tiers.md):

| Preset | Providers | Observer | Fallback policy |
|--------|-----------|----------|-----------------|
| `omo-slim-openai` | OpenAI, with OpenCode Zen fallbacks | `openai/gpt-6-luna` | OpenCode Zen |
| `omo-slim-thirty-dollars` | OpenAI + GitHub Copilot | `openai/gpt-6-luna` | OpenCode Zen; Copilot designer may fall back to Zen Gemini |
| `omo-slim-forty-dollars` | OpenAI + Anthropic | `anthropic/claude-haiku-5-5` | Explicit OpenAI/Anthropic alternatives |
| `omo-slim-opencode-zen-free` (qualification required) | OpenCode Zen | `opencode/nemotron-3.5-super-vl-free` candidate | Empty fallback chains; selection fails closed without evidence |

All presets define an explicit observer. `image_routing: "auto"` routes image attachments to the observer; the hook strips them from the main conversation and saves them to disk, so orchestrators never receive image bytes.

OpenCode Zen uses the standard `OPENCODE_API_KEY` environment variable. The alternative is `/connect`, which stores authentication in OpenCode's `auth.json`; a key is not required for the generated provider block. GitHub Copilot authentication uses the `/connect` GitHub device flow.

The current Zen free candidates are GLM-5.3 Flash for orchestration, DeepSeek V4.1 Flash for design/fixing, and Nemotron 3.5 Super VL for observation. These names alone do not demonstrate authenticated inference, image support, or guaranteed zero cost. Earlier MiMo image probes failed or timed out; Muse contributor routes may train on submitted prompts or images and are not current defaults. Free-tier IDs churn: `x-preview-f-free` and `hy3-free` were removed between 2026-08 and 2026-09.

## ACP Agent Verification

On OpenCode v2 the agent-facing server surface is `opencode acp` (stdio Agent Client Protocol server; `--login` switches to auth login) — verified against the v2.2.5 CLI (`opencode acp --help`). ACP adapters registered through the repo's wrappers remain v1-process-compatible: external adapters keep their own auth flows, and `opencode acp` exposes OpenCode itself as an ACP server to ACP clients. Real delegate flows against the v2 binary are a machine-cutover validation item (see the migration plan's PR D list); only the legacy v1 multiplexer TUI uses a random `--port`, independently of whether v2 ACP delegate flows have been requalified.

ACP (Agent Client Protocol) agents are configured in `~/.config/opencode/acp-agents.json` (gitignored, generated by `scripts/configure-acp-agents.py`). To verify ACP agent setup:

1. **Check config**: `cat ~/.config/opencode/acp-agents.json` — should contain `acpAgents` with entries for configured agents
2. **Check merge**: ACP agents are merged into `oh-my-opencode-slim.json` during `configure-opencode.py` — verify with `grep acpAgents ~/.config/opencode/oh-my-opencode-slim.json`
3. **Restart OpenCode**: After any ACP config change, restart OpenCode for agents to load
4. **Authenticate**: Each ACP agent requires its own auth:
   - **Copilot**: `copilot auth`; the OpenCode provider uses `/connect`
   - **Cursor**: `cursor-agent login` (browser auth via Cursor account)
   - **Claude**: `claude /login` (claude-code-acp wraps claude)
   - **Codex**: OpenAI auth (codex-acp wraps codex)
   - **Gemini**: `GEMINI_API_KEY` env var or `gemini auth`
   - **Junie**: JetBrains IDE login
   - **Antigravity**: `agy auth login` (Google Sign-In via system keyring). Then enable the bridge: set `DOTFILES_RUN_ANTIGRAVITY_ACP_SETUP=1` and `make deploy`.
   - **Pi**: `pi-acp --terminal-login` for ACP registry auth. Uses `pi --mode rpc` internally. Set `PI_ACP_ENABLE_EMBEDDED_CONTEXT=true` for richer context. Gate: `DOTFILES_RUN_PI_SETUP=1`.
   - **Cortex**: Requires Snowflake account + `SNOWFLAKE.CORTEX_USER` role + `~/.snowflake/connections.toml` + `snow` CLI. Uses `cortex acp serve -c <CORTEX_CONNECTION>`. Gate: `DOTFILES_RUN_CORTEX_SETUP=1`. Graceful skip when no Snowflake connection.

5. **Local inference**: Use native OpenCode `local`, `local-loud`, `local-quiet` or `local-solo` presets. The ACP generator emits ordinary external-agent wrappers only; it no longer creates redundant `--local` variants. External CLIs retain their independently managed local model/profile support.

6. **Test**: In OpenCode, use `/agent <agent-name>` to invoke a specific ACP agent (e.g., `@gemini hello`, `@copilot explain this code`, `@pi help`, `@codex review this`)

## Fleet plugins

The current source of truth is [`configs/opencode/opencode-plugins.json`](../configs/opencode/opencode-plugins.json), consumed by the installer and `scripts/configure-opencode.py`. This list is a manifest of intended packages, not proof of versions installed on a host.

| Managed plugin | Purpose |
| --- | --- |
| `oh-my-opencode-slim@latest` | Orchestration, presets and agents |
| `@tarquinen/opencode-dcp@latest` | Dynamic context pruning |
| `context-mode@latest` (opt-in) | Local tool-output indexing, see [Context Mode](context-mode.md) |
| `@plannotator/opencode@latest` | Plan and code review |
| `@cheesecodestudio/opencode-tokenscope-v2@latest` | Token and cost reporting |

VibeGuard was removed on 2026-11-19 and `scripts/check-plugin-consistency.py` now rejects any `vibeguard` spec. Its V2 pre-tool restore hook wrote into frozen tool arguments, which aborted every tool call whose arguments contained a nested object or array (`question`, `submit_plan`, `compress`, `ctx_search`, `ast_grep_search` all failed 100% of the time). Do not reintroduce it without a freeze-safe upstream fix. The managed global generator now emits `-opencode-vibeguard.*` and `-vibeguard.*` disable directives as a cache-safe tombstone, following the same rule as the retired `opencode-mem` package. These are **not** managed installations or a replacement redaction layer. After reconfiguration, the owner should inspect `opencode plugin list`, remove the exact old VibeGuard package using `opencode plugin remove <installed-spec>` if it remains, restart OpenCode, and confirm a nested-argument tool call succeeds. Do not remove unknown project-local plugins or user-authored configurations automatically.

OpenCode's TUI-only voice plugin is `@renjfk/opencode-voice@latest`, registered via `cli_plugins` and written to `cli.json` by `scripts/configure-opencode-voice.py`; the previous `@bojackduy/opencode-voice` fork is retired. See [Voice](voice.md). `@latest` follows the manifest's floating-source policy but may require explicit cache refresh to update a warm installation. Meridian registration is managed independently of this manifest; Basic Memory is an MCP integration, not an OpenCode plugin.

### Shared local memory

The OpenCode-specific `opencode-mem` plugin has been retired from the managed v2 manifest. `basic-memory` is registered through `configs/mcp/global-mcps.json` for all supported MCP clients when `DOTFILES_RUN_MCP_SETUP=1`. It uses FastEmbed semantic retrieval with a local cross-encoder and disabled telemetry. Data under `~/.opencode-mem/data` is retained for separate owner-controlled export/import; no automatic migration is performed. See [Basic Memory](basic-memory.md).

## Observer Vision Path and Image Payloads

The OpenCode `@observer` lane routes through the LiteLLM proxy using the role model from `DOTFILES_ROLE_MODELS` (e.g. `observer=ollama/gemma4:12b-mxfp8`, bridged by `scripts/configure-opencode-tier.py`). Requirements and observed practice as of 2026-10-13:

- **Pillow is required in the LiteLLM venv** for Ollama image conversion. Without it, every image-bearing request to an `ollama/*` model fails with HTTP 500 ("ollama image conversion failed please run pip install Pillow"), and the model never sees the image. The proxy venv pins `Pillow==12.3.0` in `.chezmoiscripts/run_onchange_15-litellm.sh.tmpl`.
- **Proxy vision path validated (2026-10-13)**: a direct `/v1/chat/completions` probe through LiteLLM to `ollama/gemma4:12b-mxfp8` with an `image_url` payload transcribed a synthetic test image verbatim (text and shape colours correct). The Pillow pin plus the Ollama bridge are therefore healthy end to end.
- **Treat `@observer` image reports as unverified at OpenCode v1.19.0**: dispatching a single-image probe returned a plausible, well-formatted report whose content was hallucinated from the surrounding prompt — the image never reached the model — and a headless primary read stalled. Until this is fixed, corroboration rules apply: require verbatim strings from the payload in the report, or fall back to reading the image directly (orchestrator/`@observer`-independent probes).
- **Observe image payloads serially**: one image per `read` tool call and at most two images per `@observer` dispatch. Three-image payloads to `ollama/gemma4:12b-mxfp8` were observed to stall through the `ollama/` LiteLLM path (>180 s, no response); batch larger visual jobs across dispatches.
- **The final message must be the report**: `~/.config/opencode/oh-my-opencode-slim/observer_append.md` appends guardrails to the bundled observer prompt (verified in the installed OMO-Slim plugin source; per-agent append files load for all bundled agents on the next OpenCode run): complete plain-text report after the last read, never a pending or serialized tool call, state nothing as fact that was not seen in the payload, and partial success still emits observations plus an explicit error note. The file ships untracked — create it on new machines when the observer lane is in use.

> **Note (2026-11-03):** `opencode-mem` was retired from the managed OpenCode v2 plugin list in favour of fleet-wide Basic Memory MCP. Its data remains untouched for owner-controlled migration. Quota remains retired.

## Tokenscope

`@cheesecodestudio/opencode-tokenscope-v2` is an OpenCode plugin for analyzing token usage and costs (replaces `@ramtinj95/opencode-tokenscope`):

- **Install**: `opencode plugin add @cheesecodestudio/opencode-tokenscope-v2@latest` (canonical plugin manifest; no `--global` under the v2 warm install flow)
- **Usage**: Token usage/cost surfaces in the TUI — the v2 package's exact command surface is unverified until machine validation; current docs carry the `/tokenscope` name forward
- **Config**: Added to the `plugins` array in `opencode.json` by `scripts/configure-opencode.py`

## Multiplexer

OMO-Slim supports `tmux` and `zellij` side-by-side panes. The canonical `multiplexer` settings live in [the OMO-Slim registry](../configs/opencode/oh-my-opencode-slim.json): this repository configures `type` as `auto` (the upstream schema also supports `tmux`, `zellij`, `none`, `herdr`, `rex`, `kitty`, `wezterm`, `orca` and `cmux-tui`). `layout` supports `main-vertical` (default), `main-horizontal`, `tiled`, `even-horizontal` and `even-vertical`. `main_pane_size` accepts 20–80 percent (default 60). These values are checked against the [upstream pinned schema](https://github.com/alvinunreal/oh-my-opencode-slim/blob/c56449901e224d523a5094c20e1d750dfd3d0b85/src/config/schema.ts). The upstream OMO-Slim schema explicitly **removed** `multiplexer.zellij_pane_mode`; do not add `agent-tab` or `current-tab` to generated configuration. The repository's shell wrapper lives in [`dot_dotfiles/shell/aliases.sh`](../dot_dotfiles/shell/aliases.sh).

On current OpenCode v2, run `opencode` inside `tmux` or `zellij` normally. The wrapper does **not** inject the removed v1 TUI `--port` option for v2; subcommands such as `opencode models`, `opencode serve` and `opencode run` are passed through. Its legacy `OPENCODE_PORT` branch applies to detected v1 interactive invocations only, choosing a random port in 49152–65535 by default; an operator may use `OPENCODE_PORT=5000 opencode` inside tmux/zellij on a **v1** host. On v2, the variable does not inject a TUI port. The separate v2 web service uses `opencode serve --port` under its managed service supervisor; do not conflate that supported server flag with the retired TUI flag.

Both tmux and zellij are managed in the Homebrew package manifests; install or verify the applicable multiplexer through the normal gated package deployment. To change the pane layout or multiplexer selection, edit `configs/opencode/oh-my-opencode-slim.json` and regenerate using `scripts/configure-opencode.py` through the normal gated configuration workflow. Check the effective generated config and an actual pane session; a JSON value alone does not prove editor or terminal integration.
