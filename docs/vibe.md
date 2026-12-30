# Mistral Vibe Integration

> Reference for the Mistral Vibe CLI and Desktop surfaces managed by this repository.

Mistral Vibe is Mistral's coding agent. Upstream ships it as the `vibe` CLI and a Desktop application; the CLI package also provides `vibe-acp`, the Agent Client Protocol bridge.

## Installation

- **macOS CLI:** `brew "mistral-vibe"` in `Brewfile.dev`; Homebrew provides `vibe` and `vibe-acp`.
- **macOS desktop app:** `cask "mistral-vibe-app"` in `Brewfile.desktop.dev`; it follows the normal `categories.desktop_dev` Brewfile consent.
- **Linux and Windows CLI:** `.chezmoiscripts/run_onchange_16-install-vibe.sh.tmpl` runs `uv tool install --python 3.14 mistral-vibe` when `DOTFILES_RUN_VIBE_SETUP=1`.

`DOTFILES_RUN_VIBE_SETUP` defaults to `0`. It gates the Linux and Windows installer and the configuration step described below.

## Configuration

`scripts/configure-vibe.py` runs from `scripts/configure-all.sh` when `DOTFILES_RUN_VIBE_SETUP=1`. It writes managed files under `$VIBE_HOME` (default `~/.vibe`) and records their SHA-256 digests in `$VIBE_HOME/.dotfiles-manifest.json`.

| Managed path | Purpose |
|---|---|
| `config.d/10-dotfiles-core.toml` | Advisory default: telemetry off |
| `config.d/20-dotfiles-providers.toml` | Provider endpoint notes and the local oMLX route |
| `config.d/30-dotfiles-mcps.toml` | `[[mcp_servers]]` entries projected from `configs/mcp/global-mcps.json` templates |
| `AGENTS.md` | A managed marker block that points Vibe at the repository guidance |

The script never edits `$VIBE_HOME/config.toml` or other user-owned files. It refuses symlinked targets, user-created fragments and drifted managed fragments without mutation. `--dry-run` previews writes, `--check` audits drift, `--retire` removes only unmodified managed files, `--force` overrides drift refusal after creating a backup, and `--no-backup` disables backup copies. Common flags follow the [CLI Capability Contract](conventions.md).

### Environment variables

| Variable | Default | Description |
|---|---|---|
| `DOTFILES_RUN_VIBE_SETUP` | `0` | Enable the Linux and Windows Vibe install and configuration step |
| `DOTFILES_MISTRAL_REGION` | `global` | Mistral API region: `global`, `eu` or `us`; regional routes carry +10% pricing |
| `VIBE_HOME` | `~/.vibe` | Vibe configuration directory used by `configure-vibe.py` |

### Regional endpoints

`scripts/lib/provider_endpoints.py` registers `mistral` (`https://api.mistral.ai/v1`), `mistral-eu` (`https://api.eu.mistral.ai/v1`) and `mistral-us` (`https://api.us.mistral.ai/v1`). The two regional entries carry a `1.1` price multiplier. Provider selection and routing constraints live in [docs/tiers.md](tiers.md) and [docs/optional-inference.md](optional-inference.md); regional routes fail closed rather than falling back to the global endpoint.

## Desktop surfaces

Vibe Desktop shares `$VIBE_HOME` with the CLI for Local Code sessions, so the managed fragments and local MCP projections apply there. Cloud Code and Work run in remote workspaces and use their own workspace connectors; local `$VIBE_HOME` fragments and loopback MCP endpoints do not apply. Keep credentials and local MCP definitions out of remote workspaces.

## Skills and MCP

Vibe discovers skills from `~/.agents/skills`, which `configure-skills.py` manages. `configure-vibe.py` projects MCP servers from `configs/mcp/global-mcps.json` templates into `30-dotfiles-mcps.toml`. See [docs/adding.md](adding.md) for adding an MCP server template.

## Troubleshooting

- **`vibe` not found after install:** on Linux and Windows, confirm the `uv tool dir --bin` directory is on `PATH`; on macOS, run `brew bundle` for the applicable Brewfile.
- **Managed configuration drift:** run `scripts/configure-vibe.py --check` to audit; use `--dry-run` to preview changes, and resolve user edits instead of forcing over them.
- **Regional endpoint not selected:** confirm `DOTFILES_MISTRAL_REGION` is set and reload the environment before running `make deploy`.

See also [docs/orchestration.md](orchestration.md) for the three-layer configuration model and [docs/tiers.md](tiers.md) for model and route assignments.
