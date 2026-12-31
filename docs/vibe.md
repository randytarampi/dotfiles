# Mistral Vibe Integration

> Reference for the Mistral Vibe CLI and Desktop surfaces managed by this repository.

Mistral Vibe is Mistral's coding agent. Upstream ships it as the `vibe` CLI and a Desktop application; the CLI package also provides `vibe-acp`, the Agent Client Protocol bridge.

## Installation

- **macOS CLI:** `brew "mistral-vibe"` in `Brewfile.dev`; Homebrew provides `vibe` and `vibe-acp`. Homebrew is the single supported macOS owner; the installer refuses to create a second owner with `uv`.
- **macOS desktop app:** `cask "mistral-vibe-app"` in `Brewfile.desktop.dev`; it follows the normal `categories.desktop_dev` Brewfile consent.
- **Linux and Windows CLI (Git Bash):** `.chezmoiscripts/run_onchange_16-install-vibe.sh.tmpl` detects an existing Homebrew or `uv tool` owner, refuses alternate unmanaged binaries, and otherwise runs `uv tool install --python 3.14 mistral-vibe` when `DOTFILES_RUN_VIBE_SETUP=1`. It confirms both `vibe` and `vibe-acp` resolve on `PATH`. Windows desktop packaging is deferred and not delivered.

`DOTFILES_RUN_VIBE_SETUP` defaults to `0`. It gates the installer and the configuration step described below.

## Configuration

`scripts/configure-vibe.py` runs from `scripts/configure-all.sh` when `DOTFILES_RUN_VIBE_SETUP=1`. It writes managed files under `$VIBE_HOME` (default `~/.vibe`) and records prior-owned SHA-256 digests in the strict `$VIBE_HOME/.dotfiles-manifest.json` manifest.

| Managed path | Purpose |
|---|---|
| `config.d/10-dotfiles-core.toml` | Advisory default: telemetry off |
| `config.d/20-dotfiles-providers.toml` | Comments-only provider endpoint reference (no active provider/region is installed) |
| `config.d/30-dotfiles-mcps.toml` | `[[mcp_servers]]` entries resolved from the `tools.vibe` entry in `configs/mcp/global-mcps.json` |
| `AGENTS.md` | A unique managed marker block that points Vibe at the repository guidance |

The script does not edit `$VIBE_HOME/config.toml` or user-owned project `.vibe/config.toml`. It preflights the whole planned write or retirement set before mutating anything, refuses symlinked or reparse ancestors and targets, rejects malformed/unknown manifest names, never auto-adopts an unowned fragment (even byte-identical), and updates from a previously owned hash only when the current file matches that ownership record. Writes and retirement use staged replacement and attempt rollback of files, directories and the manifest on failure; refused/failed transactions are reported distinctly from incomplete recovery, and unowned `AGENTS.md` bytes are left intact with unique, ordered managed markers.

- `--dry-run` previews writes or removals without writing.
- `--check` is a read-only audit and exits non-zero on missing, drifted, unowned or malformed state; it rejects `--retire` and `--force`.
- `--retire` removes only unmodified manifest-owned fragments and the managed AGENTS block; a drifted fragment blocks the whole retirement unless `--force` is given.
- `--force` permits replacing a drifted or unowned fragment during installation and retiring a drifted manifest-owned fragment; it never targets unowned paths during retirement. Required backups are preflighted to symlink-safe destinations, created atomically before mutation, and abort on failure unless `--no-backup` is explicit. Rollback restores replaced/removed files, config directory creation/mode changes and the manifest when recovery succeeds; incomplete recovery is surfaced explicitly rather than claimed as restored. AGENTS marker surgery preserves unowned bytes including CRLF line endings, and manifest-only repairs are persisted without rewriting unchanged fragments.
- `--mode project` is explicitly unsupported: Vibe project configuration is the user-owned `.vibe/config.toml`, so this generator only manages global `config.d` fragments and reports project selection as unsupported. Project MCP templates from the registry are withheld from the global fragment.
- MCP templates with unsupported runtime constructs (missing templates, multiple or stdio environment references Vibe does not interpolate, unsupported protocols) are reported and disabled in the generated fragment rather than silently dropped. HTTP headers using `${VAR}` are emitted as Vibe's static `api_key_env` auth instead of plaintext or dropped.

Common flags follow the [CLI Capability Contract](conventions.md). `make doctor` reports whether the optional `vibe`/`vibe-acp` binaries are present, incomplete or missing without reading authentication state.

### Environment variables

| Variable | Default | Description |
|---|---|---|
| `DOTFILES_RUN_VIBE_SETUP` | `0` | Enable the Vibe install and configuration steps |
| `DOTFILES_MISTRAL_REGION` | `global` | Host-generated Mistral route region: `global`, `eu` or `us` |
| `VIBE_HOME` | `~/.vibe` | Vibe configuration directory used by `configure-vibe.py` |

### Mistral Pro subscription versus Studio API

Mistral Pro (Vibe) OIDC sign-in and the Mistral Studio API key (`MISTRAL_API_KEY`) are separate credentials, consumers and billing routes. Mistral Pro exposes its live model catalog to the Vibe CLI and `vibe-acp`; `mistral/*` routes in generated OpenCode, Pi, Junie and LiteLLM configuration require a valid Studio API key and are not qualified by a Vibe subscription alone. A cached OAuth/path or an invalid/rejected `MISTRAL_API_KEY` (HTTP 401) is not availability evidence. Do not copy an OIDC token into `MISTRAL_API_KEY` or generated configuration; re-authenticate Vibe for subscription use or provision a valid Studio key for direct API routes.

### Mistral regional endpoints

`scripts/lib/provider_endpoints.py` validates `DOTFILES_MISTRAL_REGION` with a `global` default and rejects invalid values before writes. The single canonical `mistral` provider resolves to the selected global/EU/US endpoint and drives generated Pi, OpenCode, Junie and LiteLLM optional-provider routes; canonical provider/model IDs do not change. Regional pricing uplift is informational metadata only until accounting consumes it. Vibe's own subscription/backend configuration is independent and is not constrained by these presets; `20-dotfiles-providers.toml` is comments-only. See [docs/optional-inference.md](optional-inference.md) and [docs/tiers.md](tiers.md).

## Desktop and surface boundaries

Vibe CLI and Desktop are intended upstream to share `$VIBE_HOME` for Local Code sessions, and the managed fragments are written for that contract. The following remain separate surfaces and are not claimed as verified by repository checks:

- Desktop Local Code MCP inventory and a real tool call (installed desktop receipt NOT RUN; owner-only)
- Remote Work and Cloud Code connectors, which use their own workspace configuration
- OAuth/session subscription use versus direct Mistral Studio API key billing; a subscription does not cover direct API usage
- Plugin/skills inventory beyond the documented `~/.agents/skills` discovery path
- Gateway/local routing behavior and actual installed Vibe schema acceptance beyond repository TOML/schema checks

Installed Vibe 3.2.9 schema validation confirms the generated `[[mcp_servers]]` transport/auth shape; live CLI/Desktop inventory and tool execution remain NOT RUN. Keep credentials and local MCP definitions out of remote workspaces.

## Skills and MCP

Vibe discovers skills from `~/.agents/skills`, which `configure-skills.py` manages. Vibe's `tools.vibe` entry in `configs/mcp/global-mcps.json` selects the global templates resolved into `30-dotfiles-mcps.toml`; the Vibe generator is skipped by `configure-mcps.py` because it writes a fragment format specific to Vibe. See [docs/adding.md](adding.md) for adding a provider, harness, surface or MCP template.

## ACP

`vibe-acp` is registered as the `vibe` ACP agent by `scripts/configure-acp-agents.py` whenever the binary is present on `PATH`, independently of `DOTFILES_RUN_VIBE_SETUP` and the active OpenCode preset (including strict-free and local presets). PATH presence is the explicit registration consent for automatic delegation across every preset; there is no separate registration gate. The registered entry uses the direct `vibe-acp` command with no wrapper, ask permission mode and the standard five-minute timeout.

Delegated Vibe billing, credentials, egress and model routing are determined by Vibe's own authentication and backend configuration, not by the primary OpenCode preset or its model list. A general ACP permission prompt does not guarantee Vibe's model routing or price; verify the delegated route separately. Other ACP consumers (notably Paseo) are separate integrations and are not qualified by this registration. A real ACP initialize/session, tool permission request/response, cancel/timeout and harmless delegated task on macOS and Windows remain owner-authorized runtime receipts (NOT RUN in repository checks).

## Troubleshooting

- **`vibe` not found after install:** on Linux and Windows, confirm the `uv tool dir --bin` directory is on `PATH`; on macOS, run `brew bundle` and confirm Homebrew owns `mistral-vibe`.
- **Managed configuration drift:** run `scripts/configure-vibe.py --check` to audit; use `--dry-run` to preview changes, and resolve user edits instead of forcing over them.
- **Regional endpoint not selected:** `DOTFILES_MISTRAL_REGION` controls host-generated Pi/OpenCode/Junie/LiteLLM Mistral routes, not Vibe's own provider configuration; reload the environment before running `make deploy`.

See also [docs/orchestration.md](orchestration.md) for the three-layer configuration model and [docs/tiers.md](tiers.md) for model and route assignments.
