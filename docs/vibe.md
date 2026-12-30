# Mistral Vibe Integration

## Overview

Mistral Vibe is Mistral's coding agent, available as:
- **CLI**: `vibe` command-line interface
- **Desktop**: Vibe Desktop application (Local Code, Cloud Code, Work)
- **ACP**: `vibe-acp` agent protocol bridge for OpenCode subagents

This document describes how the dotfiles repository manages Mistral Vibe across platforms.

## Installation

### macOS

Managed via Homebrew (gated by `DOTFILES_RUN_VIBE_SETUP`):

```bash
brew install mistral-vibe          # CLI: vibe, vibe-acp, vibe-app-server
brew install --cask mistral-vibe-app  # Desktop app
```

### Linux / Windows

Managed via `uv tool` (gated by `DOTFILES_RUN_VIBE_SETUP`):

```bash
uv tool install --python 3.14 mistral-vibe
```

Binaries are installed to `uv tool dir --bin`.

### Windows Desktop

If an official WinGet manifest is available, it will be added to the gated `wingetfile.*` category. Otherwise, use the official Mistral Desktop installer with signature verification.

### Ubuntu/Debian Desktop

Prefer the official `.deb` package over `.AppImage` to preserve Chromium sandboxing on Ubuntu 24.04+.

## Configuration

The dotfiles repository manages Vibe configuration via `scripts/configure-vibe.py`, which generates read-only fragments in `$VIBE_HOME/config.d/`:

| Fragment | Purpose |
|----------|---------|
| `10-dotfiles-core.toml` | Advisory defaults (telemetry off, approval policy) |
| `20-dotfiles-providers.toml` | Provider endpoints (regional, gateway, local) |
| `30-dotfiles-mcps.toml` | MCP server parity from `configs/mcp/global-mcps.json` |

The script also manages a marker block in `$VIBE_HOME/AGENTS.md`.

### Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `DOTFILES_RUN_VIBE_SETUP` | `0` | Enable Vibe installation and configuration |
| `DOTFILES_MISTRAL_REGION` | `global` | Mistral API region: `global`, `eu`, `us` |
| `VIBE_HOME` | `~/.vibe` | Vibe configuration directory |
| `VIBE_TOKEN_STORE` | (keyring) | Token storage: `file`, `keyring`, `memory` |

### Regional Endpoints

| Region | Endpoint | Pricing |
|--------|----------|---------|
| `global` | `https://api.mistral.ai/v1` | Standard |
| `eu` | `https://api.eu.mistral.ai/v1` | +10% |
| `us` | `https://api.us.mistral.ai/v1` | +10% |

Regional endpoints support chat completions and function calling only (no stateful Agents, Batch, or Files APIs). They fail closed — no silent fallback to `global`.

## Desktop Surfaces

### Local Code

Shares `$VIBE_HOME` configuration and engine with the CLI. Supports local MCPs, skills, and agent guidance.

### Cloud Code

Remote sandboxes. No loopback URLs or local host credentials. Uses git checkout for `AGENTS.md` and `.agents/skills`.

### Work

Owner-curated UI only. Admin-curated remote HTTPS/OAuth MCP connectors with per-function read-only permissions. No `stdio` projection.

## ACP Subagent (`@vibe`)

OpenCode can delegate to Vibe via the Agent Client Protocol. The `vibe-acp` binary is registered as an ACP agent.

### Provider Confinement

The `run-vibe-acp.py` wrapper ensures that Vibe's effective inference backend matches the active preset's allowed provider set:

| Active Preset | Allowed Vibe Backends |
|---------------|----------------------|
| `local*` | oMLX local only (zero cloud egress) |
| `ollama` | Ollama Cloud, oMLX local |
| `chatgpt` | ChatGPT OAuth, oMLX local |
| `mistral` | Mistral API/OIDC, oMLX local |
| `pro` / `max` | Any configured provider |

The wrapper verifies the effective backend via `config/read` before spawning `vibe-acp`. If the backend is outside the preset's allowed set, the wrapper refuses to launch.

### OIDC-Only Mode

For unattended ACP delegation, the wrapper verifies that Vibe is using OIDC authentication (not API keys) by checking:
- Shell environment (`MISTRAL_API_KEY` scrubbed)
- `$VIBE_HOME/.env` (no API key fallback)
- OS keyring (active OIDC session)
- `VIBE_AUTH_MECHANISM` (not set to `api_key`)

## Skills

Vibe discovers skills from `~/.agents/skills`. The dotfiles repository manages skills via `configure-skills.py`.

## MCP Servers

MCP servers are projected from `configs/mcp/global-mcps.json` via `configure-mcp-tool.py` into `$VIBE_HOME/config.d/30-dotfiles-mcps.toml`.

## Troubleshooting

### `vibe` not found after install

Check that the uv bin directory is on your PATH:

```bash
uv tool dir --bin
```

### Regional endpoint not working

Verify the region is set correctly:

```bash
echo $DOTFILES_MISTRAL_REGION
```

Regional endpoints fail closed — if the regional API is unreachable, requests will fail rather than silently falling back to `global`.

### ACP delegation blocked

The `@vibe` subagent may be blocked if the active preset doesn't allow the inferred backend. Check the active preset:

```bash
scripts/configure-opencode-tier.py --check
```
