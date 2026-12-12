# Pi Coding Agent


Pi supports the optional Groq, Mistral, Cloudflare Workers AI and NVIDIA NIM direct provider pool when enabled and credentialed, or advertised LiteLLM aliases in proxy mode. Missing credentials omit the optional model families. See [optional-inference.md](optional-inference.md).

Pi is earendil-works' terminal coding-agent harness: multi-provider, extensible, and configured from the shared OpenCode tier registry.

## Files

| File | Purpose |
|---|---|
| `~/.pi/agent/settings.json` | Defaults, packages, skills, and subagents |
| `~/.pi/agent/models.json` | Provider and model definitions |
| `~/.pi/agent/auth.json` | Environment-variable API-key references |
| `~/.pi/agent/mcp-adapter.json` | Adapter-owned MCP servers, settings, imports, and overrides |
| `~/.pi/agent/agents/` | Custom subagents (delegation uses pi-subagents built-ins) |

Set `PI_CODING_AGENT_DIR` to override the directory. Pi maps DEFAULT to orchestrator, FAST to librarian, MEDIUM to fixer, and STRONG to oracle. Local models use the shared tier resolver; providers include Ollama, oMLX, Ollama Cloud, Meridian, OpenAI, Google, OpenRouter, and OpenCode Zen. Cloud provider models are emitted only when their API key is configured; missing dynamic providers are warned about and skipped (Ollama Cloud is always emitted, with a runtime `$OLLAMA_API_KEY` reference). Keyless-capable local engines (oMLX) are different: pi treats a provider without an `apiKey` as unauthenticated and drops it from model resolution, so `configure-pi.py` emits a literal placeholder apiKey (`"omlx"`) for engines marked `api_key_optional` when their key env var is unset — oMLX no-key mode accepts any bearer token. oMLX itself stays loopback-only in no-key mode; Caddy owns external exposure. When the key env var is set, the provider block references it (`$OMLX_API_KEY`).

Set `DOTFILES_USE_LITELLM_PROXY=1` to route through the LiteLLM gateway. This is a gateway routing switch: `DOTFILES_RUN_LITELLM_SETUP=1`, Pi's client key file, and the required exact gateway aliases must be available; missing prerequisites are errors, with no direct-provider fallback. See [LiteLLM Proxy](litellm.md) for setup and client-key requirements. Google models disable Pi's `store` compatibility field; this setting is Google-specific.

Set `DOTFILES_PI_DEFAULT_MODEL` to pin the top-level Pi default as `<provider>/<model-id>` exactly as emitted in `models.json`. LiteLLM-proxied aliases use the `litellm/omlx/<model>` gateway-alias shape. This does not alter subagent role defaults.

Two runtime notes:

- Pi does not load `~/.env` itself. The referenced variable must be exported into pi's runtime environment (for example by shell initialization) for the provider to authenticate; otherwise the provider is dropped.
- The apiKey is fixed at generation time. Switching between keyed and keyless oMLX modes requires rerunning `configure-pi.py` (i.e. `make deploy` or `DOTFILES_RUN_PI_SETUP=1 make configure`); a generated literal placeholder does not later become a `$OMLX_API_KEY` reference on its own.

The OpenCode ACP generator no longer emits `@pi--local`. Pi still supports local models through its normal tier-resolved provider configuration. The separate `~/.pi-local` generation path remains pending a user-state-safe retirement review; it is not needed by an OpenCode ACP wrapper.

The repository generates and manages `~/.pi/agent/mcp-adapter.json` as the adapter-owned MCP file. `configs/mcp/global-mcps.json` registers Pi with that `mcp_path`; `configure-mcps.py` reconciles every registered tool by default, and `configure-all.sh` invokes that reconciliation during MCP configuration.

Pi 0.87.1's startup guidance and adapter contract confirm that the adapter reads `mcp-adapter.json` for its own settings, imports, and overrides, and no longer reads Pi's `mcp.json`. The migration is complete: when MCP setup is enabled, the writer migrates an old `mcp.json` into `mcp-adapter.json`, merges both files with adapter entries winning duplicate server names, appends old-only servers, and removes the old file only after the content is accounted for. Pi's project `.pi/mcp.json` remains built-in Pi configuration; the installed adapter package provides no documented project-level adapter-file equivalent.

Packages include `pi-web-access`, `pi-subagents`, `@plannotator/pi-extension`, and the repo's configured `rpiv-*` extensions. Skills are linked into `~/.pi/agent/skills` by the shared reconciler.

### Skill collision status

The repo-local `dotfiles-verify` skill uses valid folded YAML frontmatter and keeps its description below Pi's 1,024-character limit. `iamhumans` is sourced from `hoainho/iamhumans` in `configs/skills/skills.core.json`, so its skill file is external and is not edited here. Plannotator skills are likewise external (or preinstalled), and the canvas skill is outside this repository; those descriptions are therefore limitations rather than repo changes.

`npm:context-mode` ships duplicate `ctx-doctor`, `ctx-stats`, and `ctx-upgrade` skills under its package directory, while context-mode's installer already provides copies in `~/.agents/skills`. `configure-pi.py` therefore emits the `npm:context-mode` package entry with `skills: ["-pi/skills/ctx-doctor", "-pi/skills/ctx-stats", "-pi/skills/ctx-upgrade"]`, so Pi loads the user copies and skips the package duplicates. A top-level `skills` exclusion cannot do this: package resource filters are resolved relative to the package root.

### MCP exposure and the built-in extension

`pi-mcp-adapter` owns `/mcp`, so `configure-pi.py` emits `-builtin:mcp` alongside `.pi/extensions`; without that marker Pi skips the built-in MCP extension and warns on every start. The adapter's own once-per-version opt-out lives in `mcp-onboarding.json`, so dropping the marker during settings regeneration makes the warning permanent.

Pi's adapter file (`~/.pi/agent/mcp-adapter.json`) is generated from `configs/mcp/global-mcps.json` and preserves existing per-server settings on merge. GitHub, Sentry, and Context7 use `directTools: "search"`; basic-memory and codegraph stay direct. The source config carries those choices as `extra_fields` on the Pi entries so a fresh host generates the same exposure. Direct tools are re-sent on every request (~150–300 tokens each), and the 124–130-tool configuration observed on 11–12 December preceded the worst local-model loops.

### Qwen4 tool calling

`mlx-community/Qwen4-35B-A3B-oQ4e-mtp` ships no `chat_template.jinja` and no `chat_template` key; its tokenizer and chat rendering are Python (`encoding_qwen4.py`, `tokenization_qwen4.py`) and require Trust Remote Code. With `trust_remote_code: true`, the encoder accepts `tools` and emits structured `<tool_call>` output, verified against the live oMLX route on 12 December (single calls, multi-round loops, and 1/5/120 synthetic tools, including 20 KB tool results). Without the custom encoder the model sees a flat transcript and reproduces tool calls and results as `Tool:` prose instead of calling tools. Keep Trust Remote Code enabled for this model.

The 8 December session `01a254b1` shows the failure mode: 44 real tool calls over 22 minutes, then a `length` stop at 32,768 tokens after the prompt grew to ~64k tokens and a large tool result was ingested, with the output continuing the tool result as text. Fresh sessions on 9–11 December failed earlier while the `incoai` DFlash2 drafter was configured; the `exalandru/Qwen4-35B-A3B-Dflash2-MLX-4bit` drafter is stable in the 12 December retests. Treat `Tool:` echoes and 32,768-token `length` loops as model/serving degeneration, not a Pi crash; Pi writes `crashes.json` for uncaught exceptions and terminal loss.


### Package decisions

**VibeGuard retirement (19 November 2026):** The managed `npm:@xzzpig/pi-vibeguard` package and its generated config are no longer provisioned. Removing a package from generated `settings.json` is not the same as uninstalling an existing Pi package; do not assume it has unloaded on a previously provisioned host. The owner-host cleanup used `pi remove npm:@xzzpig/pi-vibeguard`. On other hosts, first inspect `pi list`, back up user-owned Pi settings, remove that exact package only when it is present and explicitly approved, then restart Pi and confirm tool interaction. Do not delete an unrecognized user-authored `vibeguard.config.json` automatically. This retirement also removes automatic request-time redaction; keep secrets out of transcripts and tools, and do not treat configuration generation alone as a no-egress test.

`pi-edit-session-in-place` was removed from the managed package list on 2026-11-03: upstream unpublished it from npm on 2026-10-31, and `pi update --all` fails while the dead entry is requested. Already-installed copies remain until manually removed; dropping the managed entry does not guarantee updates succeed on those machines. The rewind hook is not enabled. The following packages are explicitly declined: `pi-side-chat`, `pi-intercom`, `pi-messenger`, `pi-interactive-shell`, `pi-rewind-hook`, `pi-custom-compaction`, and `pi-model-switch`.

```sh
pi
DOTFILES_RUN_PI_SETUP=1 make configure
make verify
```

The managed package reconciler installs missing packages only; it does not refresh an already installed `@latest` package. To update installed Pi packages, run Pi's `pi update` command explicitly, then rerun configuration as needed.

Installation runs in phase 10 and configuration in phase 18, after OpenCode. Both are opt-in through `DOTFILES_RUN_PI_SETUP=1`.

## Project-scoped configuration

Run `scripts/configure-project.py --steps pi` or set `DOTFILES_PROJECT_PI=1` to run `configure-pi.py --mode project` in the project root. It writes `.pi/agent/settings.json`, `.pi/agent/models.json`, and `.pi/agent/auth.json` relative to the project; `auth.json` contains environment-variable references only, not secrets. Global plugin configuration seeding is skipped in project mode. These files are machine-specific, so projects may want `.pi/` in `.gitignore`. Regeneration re-syncs the tier snapshot, which can drift after a global tier switch until the project configuration is regenerated. See [docs/orchestration.md](orchestration.md) for the project configuration flow.

## Usage patterns

- Use Pi as a lightweight, scriptable terminal agent when a full OpenCode session is unnecessary.
- Switch between OpenAI, Anthropic, Ollama, and Meridian providers through Pi's generated `models.json`.
- Delegate parallel work to the pi-subagents built-ins (scout, researcher, worker, reviewer, oracle, delegate). Matching roles are pinned from the preset; new reviewer configurations inherit the Pi default model instead of the OMO visual observer's model; existing reviewer overrides are preserved.
- Pi's managed guidance includes a Pi-only delegation section rendered from `configs/agents/pi-agents.md`; other agent destinations receive only the shared home guidance.

## Model resolution

`configure-pi.py` derives every model from the preset — no hardcoded model names. The default model is the preset's `orchestrator` role; the `FAST`/`MEDIUM`/`STRONG` slots resolve through `ROLE_TO_BUILTIN` → the shared `resolve_roles_from_list()` tier resolver.

For `local*` presets, `moe_codegen_reuse=True` is passed to the resolver. When the code-gen model is MoE and vision-capable (e.g. `ornith-1.5:35b`), it serves code-gen, lightweight, and vision roles — so `researcher` and `scout` built-ins share the chosen MoE model. Pi's code `reviewer` instead inherits `subagents.defaultModel` unless an explicit user override is applied. See [docs/tiers.md](tiers.md) for the full reuse rules.

`--category-model`, `--role-model`, and `--local-fallback-preset` override resolved categories after classification; user overrides always win over MoE-reuse defaults. The resolver logs `Classified local models:` on every run, matching `configure-opencode-tier.py` and `generate-jetbrains-profiles.py`. All three consume the shared tier registry via `scripts/lib/tier_registry.py`.

`--skip mcps` is accepted for CLI parity (Pi does not configure MCPs; the flag is a no-op with an info log).

- Enable `pi-web-access` for web-backed research and use the Plannotator Pi extension for plan review.
- From OpenCode, delegate with `@pi` where ACP is configured; select local models through native OpenCode and Pi tiers.

### Effective context window

For local models, Pi advertises the minimum of the native context window (when known) and the client cap. When native context is unknown, the fallback window is 32768. The default client cap is 131072 (also the Ollama client cap when `OLLAMA_CONTEXT_LENGTH` is unset or invalid). Model `maxTokens` is derived as `max(4096, min(32768, window - 8192))`; it is not a blanket fixed value. Tier switching also passes the selected local profile family through to Pi.

Under `DOTFILES_USE_LITELLM_PROXY=1`, the same effective window is advertised on the gateway entries for local-engine identities (`<engine>/<model>`) and for the bare `<model>` twin LiteLLM publishes beside every served local `<engine>/<model>` alias, where Pi's OpenAI-compatible transport reports no window and Pi would otherwise fall back to its own 128K default. Ownership comes from the served catalogue, so skipped local discovery does not affect it; the mapping assumes LiteLLM keeps emitting the namespaced alias beside each bare twin. A bare alias served by several engines takes the tightest candidate. Cloud and cloud-stub identities, known specialized name families, and engine models whose metadata reports a non-chat `model_type` or capabilities without `completion` omit the override and keep Pi's metadata. An engine that reports no context metadata — unreachable, or a model it publishes without a window — is never floored to 32768; the alias keeps Pi's default and a warning names the identity, because a failed lookup is not a measurement. A gate-off local engine is not contacted and its identifiers receive no window; if the gateway still advertises such a route, the alias stays listed with Pi's default, because the served catalogue, not the local gate, decides what Pi can select.

When engine metadata is available and identifies a chat model, the same model can appear three times: as a direct provider entry, a `litellm/<engine>/<model>` entry, and a bare `litellm/<model>` twin. All three then advertise the same effective window and the same `compat`/`thinkingLevelMap` capability contract, so preset variants such as `max` are not silently clamped on the gateway route. A failed metadata lookup breaks that equivalence: the direct entry keeps the 32768 unknown-context floor while the gateway aliases stay on Pi's default, and those aliases fall back to Pi's generic compatibility defaults. Pi's single global compaction reserve is 33% of the tightest chat-capable local model; non-chat engine entries (speech, reranker, decision) do not tighten it. OpenCode already carries the local limits into its gateway provider block; Junie profiles declare no context field, so its window stays gateway- and provider-owned.

## Context Mode

When `DOTFILES_RUN_CONTEXT_MODE_SETUP=1`, `configure-pi.py` includes the upstream `npm:context-mode` native package alongside `pi-mcp-adapter`, `pi-subagents`, Plannotator and rpiv extensions. Pi loads Context Mode's hooks and `ctx_*` tools in-process; no second MCP registration is needed. This is the same declarative package lane and existing setup gate as every other Pi extension. See [Context Mode](context-mode.md) for the full cross-agent architecture and verification.

## Managed preference defaults

Generate a detached global saved profile with `configure-pi.py --preset anthropic --profiles-only`. This offline mode reads the shared registry and writes only an unselected profile and its private provenance record. It does not inspect or change active settings, models, auth or packages. `--dry-run` writes nothing. Local presets with unresolved model placeholders are refused rather than emitted as incomplete assignments. Only preset selection, global mode and `--dry-run` apply in this mode. Explicit discovery, fallback, skip and model-override flags are usage errors (exit 2), as is `--no-backup`: exclusive creation never replaces a profile or creates a backup. Dry-run validates existing private leaf directories without creating directories or changing permissions.

The profile file is created before its provenance manifest. If manifest creation fails, the command reports a refused/partial creation and leaves the profile in place at mode `0600`; later plans refuse that unowned artifact and never adopt or delete it automatically. Do not rerun expecting automatic recovery. Inspect the orphan and any related manifest paths, then make a separate owner-controlled backup and audit the contents. Recovery is manual: manually relocate only verified orphaned artifacts and their related provenance to the private backup location, then rerun the same preset. The CLI accepts registry presets, not arbitrary output names. If ownership is uncertain, stop and preserve the files. Do not chmod or migrate existing directories automatically: new directories request `0700`, so a permissive umask cannot broaden their permissions; a more restrictive umask may cause safe refusal. Pre-existing profile/provenance leaf directories with unsafe ownership or permissions are refused unchanged. Ancestor traversal still assumes trusted, owner-controlled parents; this is not concurrent-path protection.

Manual collisions and changed generated profiles are preserved; updates require a future coordinated write boundary. Select a reviewed profile explicitly with `/subagents-load-profile <name>` and inspect `/subagents-models`. The installed loader replaces agent overrides wholesale, so a manual selection is a destructive-category action, like OpenCode's `/preset` switch. The #103/#108 guards cover generation, detached-file ownership and collision protection of the generated profiles only — they do not wrap or intercept the installed extension's manual loader. Before selecting manually, preserve custom assignments: privately snapshot/backup the relevant project and global subagent settings, then read the loaded state back with `/subagents-models` (or `/subagents-check-profile`) and compare. Project settings may shadow the global selection; the operator owns that backup-and-readback discipline. The owner has accepted this manual workflow in place of an automated coordinated loader (ruling dated 2026-10-26), so preservation of custom settings is an accepted manual discipline here, not a proven automatic guarantee. This mode does not provide automatic loading or qualify strict-free execution.

The shared `free` presets are composed dynamically from fresh catalogue and route-evidence inputs during generation. Insufficient or stale provenance refuses selection instead of falling back silently. Generated evidence is not request-time billing or entitlement enforcement, and this documentation does not claim live availability was verified. The manual profile loader does not itself refresh or validate this evidence.

`configure-pi.py` codifies defaults for these `~/.pi/agent/settings.json` keys:

| Key | Codified default |
|---|---|
| `theme` | `light/dark` |
| `tuiMode` | `fullscreen` |
| `markdown.mermaid` | `final` |
| `followUpMode` | `all` |
| `steeringMode` | `all` |
| `terminal.showTerminalProgress` | `true` |
| `showHardwareCursor` | `true` |

Precedence on regeneration: env `PI_THEME` (when non-empty) > the theme previously written in `settings.json` > the codified default. All other codified keys: a value you set in the Pi TUI wins over the codified default (so `make deploy` never reverts TUI edits), and fresh installs are seeded with the codified defaults. `lastChangelogVersion` is pi's own bookkeeping — carried over when present, never written by the repo.

## Local model timeouts

Pi has three timeout layers that affect local Ollama inference:

| Timeout | Location | Purpose | Default | Our setting |
|---|---|---|---|---:|
| `httpIdleTimeoutMs` | `~/.pi/agent/settings.json` | Undici body/headers idle timeout + fallback provider timeout | `300000` (5 min) | `900000` (15 min) |
| `retry.provider.timeoutMs` | `~/.pi/agent/settings.json` | Pi → provider HTTP request | SDK default (600000 / 10 min) | not set (SDK default) |
| `timeoutMs` (ACP) | `configs/opencode/acp-agents.json` | OpenCode → ordinary ACP agent session | `300000` (5 min) | `300000` (5 min) |

### Why `httpIdleTimeoutMs` matters

Pi's `DEFAULT_HTTP_IDLE_TIMEOUT_MS = 300_000` (5 min) governs both the Undici transport's `bodyTimeout`/`headersTimeout` and the fallback value for `retry.provider.timeoutMs` when that key is absent. The 5-minute default is too short for cold 27B Ollama model loads, causing `"Error: Request timed out."` followed by `"Aborted after 3 retry attempts"`.

We override `httpIdleTimeoutMs` to `900000` (15 min) and leave `retry.provider.timeoutMs` unset so the SDK defaults apply (OpenAI SDK: 600000ms / 10 min, Anthropic SDK: 600000ms / 10 min). The HTTP idle timeout must be ≥ the provider timeout, so 15 min > 10 min is correct.

### `OLLAMA_KEEP_ALIVE` coordination

`OLLAMA_KEEP_ALIVE` (default 5m, recommended 20m for interactive coding) controls how long Ollama keeps a model loaded **after** the last request completes. It does not affect in-progress requests — an active request keeps the model loaded regardless of keep-alive.

The timeouts serve different purposes:

- **HTTP idle timeout** must exceed the worst-case inference time (cold model load
  + token generation). 15 minutes covers cold 27B loads + long agentic generations.
- **Keep-alive** must exceed the expected idle gap between agent requests. Too short and the model unloads between turns, adding cold-load latency to every request.

Rule of thumb:

```
httpIdleTimeoutMs > cold-load time + expected generation time + safety margin
OLLAMA_KEEP_ALIVE > expected idle interval between requests
```

### Other agents

Pi is unusual in exposing `httpIdleTimeoutMs` and `retry.provider.timeoutMs`. Claude Code, Codex CLI, Gemini CLI, and Junie do not expose equivalent settings for local model calls. The normal ACP wrapper timeout is five minutes; configure each native CLI/provider timeout independently where supported.

### Recommended values

| Workload | `httpIdleTimeoutMs` | Keep-alive |
|---|---:|---:|
| Small GPU model (≤8B) | 5 min (default) | 10–20 min |
| Large GPU model (27B+) | 15 min | 20–30 min |
| CPU inference | 30–60 min | 30–60 min |
| Always-on workstation | 30–60 min | `-1` (indefinite) |
