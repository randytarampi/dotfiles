# Dotfiles Orchestration Architecture


> This document is the canonical reference for the dotfiles orchestration architecture. All changes to scripts, Makefile targets, or configure scripts must be evaluated against the principles documented here.

## Overview

The dotfiles repo uses a three-layer architecture to manage machine configuration, with project-scoped configuration as the project-facing extension of Layer 3. `make deploy` is the single command that reconciles a machine — it runs `chezmoi apply` (templates + scripts) followed by `configure-all.sh` (AI tool config generators). The OpenCode web LaunchAgent is generated and owned by that flow; its process entry point is `opencode serve --port`, and its start/stop/restart targets are the explicit `make opencode-start`, `make opencode-stop` and `make opencode-restart` commands (not `opencode service` subcommands).

### Provider-generation boundary

Optional inference providers follow this same three-layer contract: `provider_endpoints.py` defines trusted endpoints and account binding; OpenCode, Pi and Junie consume enabled routes through their respective adapters; LiteLLM exposes separately gated aliases. Hosted GitHub reviewer actions select direct providers, not the workstation's loopback LiteLLM. See [Optional inference](optional-inference.md).

## Three-Layer Architecture

```mermaid
flowchart TD
    subgraph "Layer 1: Chezmoi Templates"
        T1[dot_gitconfig.tmpl]
        T2[private_dot_ssh/config]
        T3[dot_dotfiles/shell/*.sh]
        T4[private_dot_npmrc.tmpl]
    end

    subgraph "Layer 2: Chezmoi Scripts"
        S1[run_once_01-03, 21<br/>One-time: dirs, security, perms, ACME DDNS migration]
        S2[run_onchange_04-29<br/>Hash-triggered: installs, config]
    end

    subgraph "Layer 3: Configure Scripts"
        C1[configure-opencode.py]
        C2[configure-mcps.py]
        C4[configure-all.sh]
        C5[configure-agent-guidance.py]
        C7[configure-caddy.py]
        C8[configure-skills.py]
    end

    T1 --> S2
    T2 --> S2
    S1 --> S2
    S2 --> C1
    S2 --> C2
    S2 --> C5
    S2 --> C6
    S2 --> C7
    S2 --> C8
    C4 --> C1
    C4 --> C2
    C4 --> C5
    C4 --> C6
    C4 --> C7
    C4 --> C8
```

### Layer 1: Chezmoi Templates (`dot_*`)
- Static dotfiles: gitconfig, ssh config, shell configs, npmrc, AWS credentials
- Applied by `chezmoi apply`
- Use `{{ env "VAR" }}` to pull from `~/.env`

### Layer 2: Chezmoi Scripts (`.chezmoiscripts/`)
- `run_once_01-03, 21`: One-time operations (directory creation, security hardening, SSH permissions, ACME DDNS migration)
- `run_onchange_04-29`: Hash-triggered re-runnable scripts (package installs, CLI installs, config generation; duplicate prefix slots 10 and 18 hold distinct tools)
- Bridge between templates and configure scripts
- Chezmoi sorts `run_once_*` before `run_onchange_*`, then by numeric prefix

### Layer 3: Configure Scripts (`scripts/configure-*.py`)
- Standalone idempotent config generators
- Excluded from chezmoi via `.chezmoiignore`
- Called by Layer 2 scripts AND by `configure-all.sh` (Makefile orchestration)
- Do runtime discovery (Ollama models, API keys, JetBrains paths) that templates can't
- `configure-project.py` is the unified project orchestrator. It reads `.opencode/.env` and runs selected project steps; generated secrets go to `.opencode/.env.local`.

## Execution Flow

```mermaid
sequenceDiagram
    participant User
    participant Make
    participant Chezmoi
    participant Scripts as run_onchange_*
    participant Configure as configure-all.sh

    User->>Make: make deploy
    Make->>Chezmoi: chezmoi apply
    Chezmoi->>Chezmoi: Apply templates (Layer 1)
    Chezmoi->>Scripts: Run run_once_01-03, 21
    Chezmoi->>Scripts: Run run_onchange_04-29 (if hashes changed)
    Scripts->>Configure: Call configure-*.py scripts
    Make->>Configure: configure-all.sh (always runs)
    Configure->>Configure: configure-secrets.py (secrets)
    Configure->>Configure: configure-aws.py (non-secret AWS CLI baseline)
    Configure->>Configure: configure-docker.py (non-secret Docker CLI baseline)
    Configure->>Configure: configure-jetbrains-ai.py (Junie profiles via tier registry)
    Configure->>Configure: configure-mcps.py (MCP)
    Configure->>Configure: configure-opencode.py (tier, models)
    Configure->>Configure: configure-meridian.py (plugin injection + SDK features)
    Configure->>Configure: configure-codex.py (only if CLI, profile, or explicit gate exists)
    Configure->>Configure: configure-agent-guidance.py
    Configure->>Configure: codegraph install
    Configure->>Configure: configure-codegraph.py
    Configure->>Configure: configure-skills.py
    Configure->>Configure: configure-paseo-web.py (read-only inspection; owner-only apply)
    Configure->>Configure: configure-caddy.py (opt-in)
```

### Optional Codex configuration and the core bootstrap boundary

`configure-all.sh` configures Codex only when `codex` is on PATH, `CODEX_HOME/config.toml` (default `~/.codex/config.toml`) already exists, or `DOTFILES_RUN_CODEX_SETUP=1`. An empty home with no installed Codex skips this generator, avoiding a mandatory Poetry dependency during initial core deployment. Selected clients still require the locked Poetry interpreter and TOML parser, and missing prerequisites fail before the generator touches user-owned configuration. This eligibility check does not replace the separate, narrowly scoped LiteLLM gateway setup gate in `configure-codex.py`.

### Disabled Linux service gates on an empty host

The LiteLLM and Open WebUI `run_onchange` gate-off paths disable/remove an existing Linux systemd user unit **only** when the non-symlink file matches the repository-generated **active** `[Unit] Description` and `[Service] ExecStart` directives, including the expected executable boundary and numeric port. A same-named file, commented-out directive, alternative executable, duplicated directive or suffixed path is not authorization to delete user state. On Linux, `pkill` also requires an identified managed unit; a foreign unit with a coincidentally present venv binary is preserved. Unknown units are left in place with an explicit warning, requiring manual inspection. Existing recognized unit files are disabled/removed while retaining the service's data directory. These safeguards address [#280](https://github.com/randytarampi/dotfiles/issues/280) and CodeRabbit feedback on #279, but the tests are synthetic: real owner-host service teardown remains unverified. macOS launchd semantics were not changed.

### Executed orchestration checks

For shared-data mutations, record which fields the change owns and which unrelated or native metadata must survive. Validate the result as its actual consumer interprets it, not merely by confirming generated state exists (for example, rates versus protocol mode, or a key file versus successful authentication).

For gateway/client ordering, demonstrate a stubbed fresh-state execution in which readiness and provisioning precede client writes; readiness or provisioning failure must prevent those writes. Also check repeat-run key and environment-file byte stability, and that dry-run and explicit skip remain bounded. Relevant evidence lives in [`test_gateway_orchestration.py`](../scripts/lib/tests/test_gateway_orchestration.py), [`test_configure_litellm_readiness.py`](../scripts/lib/tests/test_configure_litellm_readiness.py), and [`test_litellm_venv_patch.py`](../scripts/lib/tests/test_litellm_venv_patch.py), alongside the existing `dotfiles-verify` and verification-planning policies.

Label stubbed fresh-state traces separately from validation on a real, already-installed host: the former proves the tested orchestration path, not physical first-install behaviour on a fresh machine.

### Delegated worktree readiness preflight

Use separate dispatch fields for PR number, absolute working directory, branch, expected HEAD, base SHA, owned paths, validation owner and permissions. Record expected dirty paths and upstream divergence explicitly. Require a final receipt with actual HEAD, changed paths, merge/rebase state, checks and unfinished work; a partial run is not completion. The preflight below checks the environment, not whether a specialist fulfilled that contract.

Before handing implementation to a child in an existing checkout, run `make worktree-ready WORKTREE="/absolute/path/to/worktree"`. The helper verifies that the path is the root of this dotfiles Git project, reports its branch, HEAD and dirty paths without changing them, and checks that Poetry can import `yaml`, `pytest` and `black`. A dirty worktree is reported and refused unless the caller explicitly uses `ALLOW_DIRTY=1`; no files are cleaned, stashed or reset. Supply `EXPECTED_BASE` (a full SHA available locally) and/or `EXPECTED_BRANCH` when the task requires them; base validation never fetches remotes.

Check-only is the default and fails when tooling is missing. To explicitly prepare the target checkout, use `INSTALL=1` to run `poetry install --no-root --with tooling,test`. `INSTALL=1 DRY_RUN=1` previews that install without invoking it or writing files. The helper reports the Poetry interpreter's actual executable/version alongside the checkout's `.python-version` request and does not change pyenv/global pins. The runtime must satisfy the project's `requires-python` range and match the pin's major/minor family. Patch drift within that family is allowed with an explicit warning, including when a Homebrew-linked pyenv entry resolves to a newer patch. A family mismatch fails before dependency installation; install mode does not select a different interpreter automatically. It does not inspect environment variables or credentials. Sibling worktrees are supported only when explicitly authorized by the parent task for this dotfiles/chezmoi repository; this helper does not create nested worktrees or alter other checkouts. See [shared repository guidance](../configs/agents/repo-agents-shared.md) for lane ownership, worktree location, consent, preservation and retirement policy. This preflight does not grant sibling-worktree creation or cleanup consent; obtain approval in the lane before creating one. The existing worktree skill's nested `.slim/worktrees` location remains the default where applicable; chezmoi tasks using sibling worktrees require an explicit approved exception.

Example (replace the illustrative SHA with a locally available full commit ID):

```sh
make worktree-ready WORKTREE="/tmp/dotfiles-task" INSTALL=1 \
  EXPECTED_BASE="0123456789abcdef0123456789abcdef01234567" \
  EXPECTED_BRANCH="feature/task"
```

## Repository agent guidance

`configs/agents/repo-agents-shared.md` is the source for the common policy section stamped into repository `AGENTS.md` files. The generated section is bounded by `DOTFILES_REPO_GUIDANCE_START` and `DOTFILES_REPO_GUIDANCE_END`. Everything outside those markers is repository-owned and is preserved.

Opt a repository in by running:

```sh
make stamp-repo-guidance REPO_PATH=/path/to/repository
```

The script creates a missing `AGENTS.md`, or appends/replaces only the marked section in an existing file. Keep repository-specific guidance below the shared section. Use `make check-repo-guidance REPO_PATH=/path/to/repository` to detect drift, and `--dry-run` to preview a stamp.

### Cross-repo stamping procedure

Use the [`make stamp-repo-guidance` target](../Makefile) with each companion repository:

```sh
make stamp-repo-guidance REPO_PATH=/Users/randytarampi/Development/randytarampi/lwip
make stamp-repo-guidance REPO_PATH=/Users/randytarampi/Development/randytarampi/slamscan
make stamp-repo-guidance REPO_PATH=/Users/randytarampi/Development/randytarampi/pseudoimage
make stamp-repo-guidance REPO_PATH=/Users/randytarampi/Development/randytarampi/pseudolocalize
make stamp-repo-guidance REPO_PATH=/Users/randytarampi/Development/randytarampi/pwa
make stamp-repo-guidance REPO_PATH=/Users/randytarampi/Development/randytarampi/me
```

The target applies the [shared guidance source](../configs/agents/repo-agents-shared.md) and rewrites only the `DOTFILES_REPO_GUIDANCE`-marked block; repo-owned prose above and below those markers is never touched.

The companion stamps predate the current shared guidance and still describe stash-based verification. Also, `slamscan`, `pseudoimage`, and `pseudolocalize` have `AGENTS.md` line 3 referring to Yarn 4.17 while their `package.json` and `.yarnrc.yml` specify 4.18.0. That stale line is repo-owned prose outside the stamped block and must be fixed separately by each repository maintainer.

## Makefile Targets

| Target | What it does | When to use |
|--------|-------------|------------|
| `make deploy` | `chezmoi apply` + `configure-all.sh` | After pulling changes, first setup |
| `make configure` | `configure-all.sh` only (no chezmoi apply) | Changed API keys, pulled new Ollama models |
| `make verify` | lint + drift + doctor + check-hashes + dry-run | Before committing |
| `make check-model-drift` | Check deployed model configs against live catalogs | After model updates or before deployment |
| `make ci-verify` | lint + drift + doctor + check-hashes (no dry-run) | CI pipeline |
| `make doctor` | Read-only drift checks (verify generated configs exist) | Diagnosing issues |
| `make check-hashes` | Hash trigger coverage audit | After adding config inputs |
| `make stamp-repo-guidance REPO_PATH=...` | Stamp shared policy into a repo's `AGENTS.md` | Opting a repo in or updating policy |
| `make check-repo-guidance REPO_PATH=...` | Check a repo's shared guidance for drift | Before committing repo guidance changes |
| `make reset` | Clear chezmoi script state | Force full re-run |
| `make diff` | Preview chezmoi changes | Before deploying |
| `make dry-run` | Dry-run chezmoi apply | Before deploying |
| `make lint` | Syntax + format checks | Before committing |
| `make drift` | Verify ~/.env matches .env.example (read-only, includes section mismatch check) | After updating secrets |
| `make migrate-preview` | Preview deprecated gate renames without writing | Before applying gate renames |
| `make migrate` | Apply deprecated gate renames + insert missing keys into correct sections | After reviewing `make migrate-preview` |
| `make opencode-start` | Start OpenCode Web LaunchAgent/Service | After config regeneration |
| `make opencode-stop` | Stop OpenCode Web LaunchAgent/Service | Before config changes |
| `make opencode-restart` | Stop + start OpenCode Web | After config regeneration |
| `make meridian-restart` | Restart Meridian proxy (launchd/systemd) | After Meridian config changes |
| `make ddns-restart` | Restart all ddns-route53 agents (launchd/systemd) | After DDNS config changes |
| `make caddy-restart` | Restart Caddy service (launchd/systemd, system-level) | Full Caddy restart |
| `make caddy-reload` | Hot-reload Caddy config without restart | After Caddyfile changes |
| `make plannotator-restart` | Restart Plannotator paste service (launchd/systemd) | Port conflict or config change |
| `make ollama-env-restart` | Re-apply Ollama daemon environment variables | After OLLAMA_* env changes |
| `make omlx-restart` | Restart the oMLX Homebrew service | After oMLX settings changes |
| `make services-restart` | All managed services: opencode + openwebui + plannotator + meridian + ddns + caddy + ollama-env + omlx + litellm | Full service restart (the gateway restarts last so it sees final engine inventories; first requests after restart may lag the documented 20–40 s listen window) |

## Design Decisions

1. **`make deploy` does everything** — one command reconciles the machine. No separate "rebuild" step.
2. **`run_onchange` for all re-runnable scripts** — 4 scripts are `run_once` (dirs, security, perms, ACME DDNS migration: 01-03, 21). Everything else is `run_onchange` with hash triggers.
3. **Opt-in gates** — `DOTFILES_RUN_*_SETUP` env vars default to `0` for fleet management (one user, multiple machines with different needs).
4. **Hash triggers** — chezmoi detects config file changes automatically via `{{ include "path" | sha256sum }}` comments.
5. **`configure-all.sh` wrapper** — sources shared libs (`common.sh`, `tier_detect.sh`), runs configure scripts in dependency order with warn-on-fail.
6. **Idempotent scripts** — safe to run twice; `make deploy` may double-execute (chezmoi + configure-all.sh). Second run is a no-op.

## Script Inventory

| # | Script | Type | Purpose | Gate |
|---|--------|------|---------|------|
| 01 | setup-chezmoi | run_once | Dir creation, GPG perms | — |
| 02 | configure-macos-security | run_once | Firewall, Gatekeeper, FileVault | `DOTFILES_RUN_MACOS_SECURITY_SETUP` |
| 03 | configure-ssh-permissions | run_once | chmod ~/.ssh, keys | — |
| 04 | install-packages | run_onchange | Homebrew/Winget packages | `DOTFILES_RUN_PACKAGES_SETUP` |
| 05 | setup-bin-symlinks | run_onchange | Symlink scripts to ~/bin | — |
| 06 | install-junie-cli | run_onchange | Junie CLI + model profiles | `DOTFILES_RUN_JUNIE_CLI_SETUP` |
| 07 | install-opencode-plugins | run_onchange | OpenCode plugins (oh-my-opencode-slim dedicated installer, DCP, plannotator, tokenscope-v2, voice (cli.json)) + per-spec resolved-version checks; ordinary `make deploy` does not refresh (add/@latest dedupes and run_onchange only re-runs on hash changes); explicit update-workflow refresh with convergence proof | `DOTFILES_RUN_OPENCODE_TOOLS_SETUP`; update refresh opt-in (`DOTFILES_RUN_OPENCODE_PLUGIN_UPDATE`) |
| 08 | install-ai-cli-tools | run_onchange | Ollama Cloud model stub discovery/cleanup; CodeGraph installs through `Brewfile.dev` instead | `DOTFILES_RUN_OPENCODE_TOOLS_SETUP` |
| 09 | install-plannotator | run_onchange | Plannotator CLI (version-aware via update-plannotator.sh) | `DOTFILES_RUN_PLANNOTATOR_SETUP` |
| 10 | install-acp-adapters | run_onchange | ACP adapters for supported coding agents | `DOTFILES_RUN_OPENCODE_TOOLS_SETUP` |
| 11 | install-meridian-launchd | run_onchange | Meridian launchd plist (macOS) | `DOTFILES_RUN_MERIDIAN_SETUP` |
| 12 | configure-macos-defaults | run_onchange | macOS user preferences | `DOTFILES_RUN_MACOS_DEFAULTS_SETUP` |
| 13 | configure-iterm2 | run_onchange | iTerm2 DynamicProfiles | — |
| 14 | configure-secrets | run_onchange | .env distribution to AI dirs | `DOTFILES_RUN_SECRETS_SETUP` |
| — | configure-aws | configure-all.sh | Non-secret AWS CLI config baseline; credentials remain user-owned | `DOTFILES_RUN_AWS_CONFIG_SETUP` |
| — | [configure-docker](../scripts/configure-docker.py) | configure-all.sh | Non-secret Docker CLI config baseline; credentials remain user-owned | `DOTFILES_RUN_DOCKER_CONFIG_SETUP` |
| 15 | configure-mcp | run_onchange | MCP config generation | `DOTFILES_RUN_MCP_SETUP` |
| 15 | configure-litellm | run_onchange | Separate LiteLLM loopback gateway; after MCP and before managed clients | `DOTFILES_RUN_LITELLM_SETUP` (default `0`) |
| 16 | configure-opencode | run_onchange | OpenCode tier, models, voice | `DOTFILES_RUN_OPENCODE_SETUP` |
| 18 | configure-pi | run_onchange | Pi providers, subagents, MCP, and skills | `DOTFILES_RUN_PI_SETUP` |
| — | [context_mode_native.py](../scripts/lib/context_mode_native.py) | configure-all.sh (final step) | Upstream native hooks, MCP and bundled skills for detected Context Mode clients; skipped in project mode, `--dry-run` only plans | `DOTFILES_RUN_CONTEXT_MODE_SETUP` |
| 10, 18 | install/configure-cortex | run_onchange | Snowflake Cortex Code CLI and native config | `DOTFILES_RUN_CORTEX_SETUP` |
| 19 | configure-codegraph | run_onchange | CodeGraph MCP registration | `DOTFILES_RUN_CODEGRAPH_SETUP` |
| 20 | configure-agent-guidance | run_onchange | Agent guidance distribution | `DOTFILES_RUN_AGENT_GUIDANCE_SETUP` |
| 21 | migrate-acme-ddns | run_once | Decommission legacy ACME/DDNS setup | `DOTFILES_RUN_CADDY_SETUP` |
| 22 | install-ddns-route53 | run_onchange | ddns-route53 LaunchAgent | `DOTFILES_RUN_CADDY_SETUP` |
| 23 | install-acme | run_onchange | acme.sh install + renewal hook | `DOTFILES_RUN_CADDY_SETUP` |
| 24 | install-caddy | run_onchange | Caddy install + Caddyfile generation | `DOTFILES_RUN_CADDY_SETUP` |
| 25 | install-plannotator | run_onchange | Plannotator paste install + LaunchAgent | `DOTFILES_RUN_CADDY_SETUP` |
| 26 | install-opencode-web | run_onchange | OpenCode web LaunchAgent (`opencode serve --port`; /api/info health) | `DOTFILES_RUN_OPENCODE_WEB_SETUP` |
| 27 | configure-ollama-daemon | run_onchange | Ollama daemon env config | `DOTFILES_RUN_OLLAMA_DAEMON_SETUP` |
| 28 | configure-skills | run_onchange | Skills distribution to agent dirs | `DOTFILES_RUN_SKILLS_SETUP` |
| 29 | configure-omlx | run_onchange | oMLX nested settings generation, Metal wired-limit tuning, and service startup | `DOTFILES_RUN_OMLX_SETUP` |
| 30 | configure-openwebui | run_onchange | Open WebUI pinned venv, LaunchAgent, service env, and connection reconciliation | `DOTFILES_RUN_OPENWEBUI_SETUP` |
| 32 | openwebui-backup-timer | run_onchange | Daily Open WebUI backup LaunchAgent timer | `DOTFILES_RUN_OPENWEBUI_BACKUP_SETUP` (requires Open WebUI gate) |
| — | configure-project | manual/project | Unified project-scoped configuration (`--steps` selects work; default `opencode,codegraph,skills,jetbrains,junie`; optional `pi` via `DOTFILES_PROJECT_PI`; the `opencode` step writes root `opencode.json` only when the project overrides the global tier or sets local-fallback inputs) | project `.opencode/.env` |
| — | cleanup-project | manual/project | Removes artifacts generated by configure-project.py (root `opencode.json`, `.opencode/*` generated files, `.codegraph/`, skill symlinks, `.junie`/`.aiassistant` links, `.pi/*`, generated MCP merges); never touches user-authored files (`.opencode/.env`, `.ai/plans/`, hand-authored configs) | `make project-cleanup PROJECT_ROOT=<dir>` |
| — | update-system | manual (`_dot--update-system`) | Cross-platform system/package updater: brew (macOS), apt/dnf/pacman (Linux), winget (Windows), npm globals, Paseo daemon refresh, read-only Paseo agent Node-path scan, ungated Paseo plugin check, gated Paseo plugin reconcile and update, Plannotator CLI, uv, pipx, gated uvx MCP cache warm, pi, opencode, gated skills refresh, junie, ollama models, and gated oMLX model presence verification; Brewfile sync via sync-brewfiles.py | `DOTFILES_RUN_UPDATE_SYSTEM_SETUP` |
| — | update-plannotator | invoked by Script 09 and update-system, manual | Plannotator CLI version check + update (skips when current) | `DOTFILES_RUN_PLANNOTATOR_SETUP` |
| — | check-model-drift | verification | Checked-in and live model catalog/profile drift check | — |

### LiteLLM client transport modes

`DOTFILES_USE_LITELLM_PROXY=0` is canonical direct routing; `=1` is gateway-only and requires the LiteLLM setup gate, client key files and exact aliases. One documented exception exists for managed speech tools: when the gateway serves no audio route, complete evidence (a fetched served inventory and the generated-config ledger) plus `DOTFILES_USE_DIRECT_MEDIA_FALLBACK=1` permits the qualified direct oMLX route. The gate defaults to `0` and refuses by name; unknown evidence, errors and unreachable engines never authorise a fallback. A direct fallback bypasses per-key model access, spend limits and the gateway request log, so keep it off unless that trade-off is accepted. Client generators map canonical model identities at the boundary through `scripts/lib/litellm_aliases.py`, not in tier materialization. The four legacy client canaries migrate with OR semantics only: any truthy old value sets the new gate to `1` only when it is absent; explicit new values win. Ollama Cloud direct mode uses the provider endpoint/key, while daemon `:cloud` pull stubs remain independent consumers and do not rewrite model identities.
| lib | model_stamp.py | library | Records model synchronization age for staleness reminders | — |

`configure-project.py` is the unified project-scoped entrypoint. `configure-jetbrains-ai.py` remains the global Junie-model path; project Junie work is delegated by the unified script. Both consume the shared tier registry via `scripts/lib/tier_registry.py`.

### Skills catalog

The skills manifest uses category files rather than a monolithic profile:

| File | Profile | Activation |
|------|---------|------------|
| `configs/skills/skills.core.json` | `core` | Always on |
| `configs/skills/skills.mattpocock.json` | `mattpocock` | Always on (no gate) |
| `configs/skills/skills.aws.json` | `aws` | `DOTFILES_RUN_SKILLS_AWS_SETUP` |
| `configs/skills/skills.mongodb.json` | `mongodb` | `DOTFILES_RUN_SKILLS_MONGODB_SETUP` |
| `configs/skills/skills.prisma.json` | `prisma` | `DOTFILES_RUN_SKILLS_PRISMA_SETUP` |

`configs/skills/skills.json` remains the index for `preinstalled` and `repo_local`. The canonical fetched-skill cache is `~/.local/share/dotfiles/skills/`, outside OpenCode discovery paths; `~/.agents/skills/` contains active discovery links.

## Gate Reference

All gates follow the `DOTFILES_RUN_*_SETUP` naming pattern and default to `0` (opt-in).

| Gate | Default | Controls |
|------|---------|----------|
| `DOTFILES_RUN_MACOS_DEFAULTS_SETUP` | 0 | Script 12 (macOS user preferences) |
| `DOTFILES_RUN_MACOS_SECURITY_SETUP` | 0 | Script 02 (firewall, Gatekeeper) |
| `DOTFILES_RUN_PACKAGES_SETUP` | 0 | Script 04 (Homebrew/Winget installs) |
| `DOTFILES_RUN_JUNIE_CLI_SETUP` | 0 | Script 06 (Junie CLI install) |
| `DOTFILES_RUN_HERMES_SETUP` | 0 | Opt-in `configure-hermes.py` gateway config scaffold; also requires `DOTFILES_USE_LITELLM_PROXY=1`. Does not provision a key or change the default model/provider. |
| `DOTFILES_RUN_COPILOT_SETUP` | 0 | Standalone Copilot CLI gateway adapter; separately requires `DOTFILES_USE_LITELLM_PROXY=1` and `DOTFILES_RUN_LITELLM_SETUP=1`. Does not qualify the IDE extension. |
| `DOTFILES_RUN_OPENCODE_TOOLS_SETUP` | 0 | Scripts 07, 08 (OpenCode plugins + CLI tools) |
| `DOTFILES_RUN_OPENCODE_MEMORY_SETUP` | retired | Legacy gate ignored by current OpenCode plugin manifest; shared Basic Memory MCP follows `DOTFILES_RUN_MCP_SETUP` |
| `DOTFILES_RUN_CONTEXT_MODE_SETUP` | 0 | Opt-in `context-mode@latest` OpenCode plugin (Scripts 07 and 16); requires Node >=24.15.0; adds `ctx_execute`, `ctx_batch`, `ctx_index` and `ctx_purge` approvals plus a `ctx_upgrade` denial. See [Context Mode](context-mode.md). |
| `DOTFILES_RUN_PLANNOTATOR_SETUP` | 0 | Script 09 + update-system (Plannotator CLI refresh through its version-aware updater) |
| `DOTFILES_RUN_MERIDIAN_SETUP` | 0 | Script 11 (Meridian launchd) |
| `DOTFILES_RUN_CLAUDE_SETUP` | 0 | Standalone Claude CLI LiteLLM launcher; enable explicitly to use `scripts/claude-litellm` |
| `DOTFILES_RUN_CADDY_SETUP` | 0 | Scripts 21-25 (migration, ddns-route53, acme.sh, Caddy, Plannotator) |
| `DOTFILES_RUN_OPENCODE_WEB_SETUP` | 0 | Script 26 (OpenCode web LaunchAgent) |
| `DOTFILES_RUN_OPENCODE_SETUP` | 0 | Script 16 (OpenCode tier, models, voice) |
| `DOTFILES_RUN_MCP_SETUP` | 0 | Script 15 (`run_onchange_15-configure-mcp.sh.tmpl`, MCP config) |
| `DOTFILES_RUN_SECRETS_SETUP` | 0 | Script 14 + `configure-all.sh` (secrets distribution via configure-secrets.py; inherits from `DOTFILES_RUN_OPENCODE_SETUP`) |
| `DOTFILES_RUN_AWS_CONFIG_SETUP` | 0 | `configure-all.sh` (non-secret AWS CLI config baseline) |
| `DOTFILES_RUN_DOCKER_CONFIG_SETUP` | 0 | `configure-all.sh` (non-secret Docker CLI config baseline) |
| `DOTFILES_RUN_CODEGRAPH_SETUP` | 0 | Script 19 (CodeGraph MCP) |
| `DOTFILES_RUN_AGENT_GUIDANCE_SETUP` | 0 | Script 20 (agent guidance) |
| `DOTFILES_RUN_OLLAMA_DAEMON_SETUP` | 0 | Script 27 (Ollama daemon env config) |
| `DOTFILES_RUN_OPENWEBUI_SETUP` | 0 | Script 30 (Open WebUI venv, LaunchAgent, service env, connection reconciliation) |
| `DOTFILES_RUN_LITELLM_SETUP` | 0 | Script 15 (`run_onchange_15-litellm.sh.tmpl`, separate LiteLLM loopback gateway; independent of client proxy switches) |
| `DOTFILES_RUN_XCODE_SETUP` | 0 | Optional Xcode app-identity-checked LiteLLM credential materialization; also requires gateway setup and proxy gates. No IDE settings injection or runtime qualification. |
| `DOTFILES_RUN_CURSOR_SETUP` | 0 | Opt-in Grok Build.app / legacy Cursor.app identity-checked LiteLLM virtual key only; also requires proxy and LiteLLM setup. GUI routing remains manual and unverified. |
| `DOTFILES_RUN_OPENWEBUI_BACKUP_SETUP` | 0 | Script 32 (daily Open WebUI backup timer; requires Open WebUI gate) |
| `DOTFILES_RUN_SKILLS_SETUP` | 0 | Script 28 + `configure-all.sh` (skills distribution via configure-skills.py); update-system refreshes upstream content with `--update` |
| `DOTFILES_RUN_UPDATE_SYSTEM_SETUP` | 0 | `update-system.sh` (manual cross-platform system/package updater) |
| `DOTFILES_RUN_PASEO_DAEMON_SETUP` | 0 | update-system (Paseo daemon Node/CLI drift check; restarts a running daemon through its supervisor) |
| `DOTFILES_RUN_PASEO_PLUGINS_SETUP` | 0 | update-system reconciliation of the managed Paseo plugin registry (installs missing plugins, re-enables disabled ones) and the apply step `paseo plugin update --all --yes`; because the server builds a candidate revision before it checks `enabled`, an apply can execute new unsandboxed code, so the gate is the consent. The read-only `paseo plugin update --all --check` runs ungated. Unlisted local plugins are reported and retained, and update-system refuses all plugin operations when daemon identity is stale/UNKNOWN or the daemon is not running |
| `DOTFILES_RUN_SKILLS_AWS_SETUP` | 0 | Activate the AWS skills category globally |
| `DOTFILES_RUN_SKILLS_MONGODB_SETUP` | 0 | Activate the MongoDB skills category globally |
| `DOTFILES_RUN_SKILLS_PRISMA_SETUP` | 0 | Activate the Prisma skills category globally |
| `DOTFILES_RUN_VOICE_SETUP` | 0 | `run_onchange_07` (voice deps: whisper.cpp, sox, piper-tts, models) |
| `DOTFILES_RUN_OPENCODE_PLUGIN_UPDATE` | 0 | Script 07 opt-in refresh: runs `opencode plugin update` per installed spec in addition to the default non-mutating `opencode plugin check` (check runs always and fails closed when it cannot resolve a concrete version) |

Ordinary `make deploy` does not refresh OpenCode plugins: `plugin add` (including `@latest`) deduplicates an already installed package, and this `run_onchange` script runs again only when its input hashes change. Explicit refresh occurs through the managed `scripts/update-system.sh` OpenCode lane, which requests plugin updates and proves convergence after the CLI update; setting `DOTFILES_RUN_OPENCODE_PLUGIN_UPDATE=1` also explicitly requests refresh. The retired `opencode-mem` plugin is absent from the managed manifest; existing user data remains untouched. VibeGuard was removed from the manifest on 2026-11-19.

## Dependency Ordering

```mermaid
graph LR
    S01[01 setup] --> S04[04 packages]
    S04 --> S05[05 symlinks]
    S05 --> S06[06 junie]
    S05 --> S07[07 opencode plugins]
    S05 --> S08[08 CLI tools]
    S05 --> S09[09 plannotator]
    S04 --> S11[11 meridian]
    S14[14 secrets] --> S1_5[1.5 junie models]
    S1_5 --> S15[15 MCP]
    S15 --> S16[16 opencode]
    S16 --> S3_5[3.5 meridian plugin]
    S16 --> S19[19 codegraph]
    S16 --> S20[20 agent guidance]
    S20 --> S27[27 ollama daemon]
    S20 --> S28[28 skills]
```

## Adding New Components

### Adding a new configure script
1. Create `scripts/configure-foo.py` (idempotent, follows naming conventions)
2. Create `run_onchange_NN-configure-foo.sh.tmpl` with hash triggers for its inputs
3. Add to `scripts/configure-all.sh` in dependency order
4. Add gate to `.env.example` if opt-in
5. Add output files to `scripts/verify-config.py` check list
6. Run `make check-hashes` to verify coverage
7. Run `make verify` to confirm

### Adding a new config input file
1. Create the file in `configs/` or `scripts/`
2. Add a hash trigger comment to the relevant `run_onchange_*` script:
   ```bash
   # configs/foo/bar.json: {{ include "configs/foo/bar.json" | sha256sum }}
   ```
3. Run `make check-hashes` to verify coverage

### Adding a new gate
1. Use `DOTFILES_RUN_*_SETUP` naming pattern
2. Document in `.env.example` with comment
3. Default to `0` (opt-in for fleet management)
4. Add to the gate reference table above

### Adding a new LaunchAgent service

New launchd-managed services (LaunchAgent on macOS, systemd user unit on Linux) should reuse the shared lifecycle helpers instead of re-implementing launchd's quirks:

1. Model the service on an existing sibling — `com.openwebui.web` (chat service) is the canonical pattern: gate-aware `run_onchange_*` template, mode-600 per-service env file for generated secrets (never secrets in the plist, argv, or `EnvironmentVariables`), and the shared lifecycle library.
2. Source `scripts/lib/openwebui_service.sh` (or a sibling helper in the same style) for the launchd lifecycle: **`bootout` is asynchronous** — the established pattern is bootout → sleep → bootstrap → `launchctl print` loaded-check, retried up to 3×, with the captured error propagated and non-zero exit on exhaustion. An immediate `bootstrap` after `bootout` races launchd's teardown, and a `launchctl print` immediately after `bootstrap` can report the previous state — verify health after a delay.
3. Wrap the service command in a scrubbed, non-login shell (`env -i HOME=... PATH=... <allowlisted non-secret vars> /bin/bash --noprofile --norc -c 'set -a; source <service env>; set +a; exec ...'`) so inherited shell environment (and provider keys) cannot reach the service; source the service env *inside* that wrapper.
4. Wire gate-off to unload/remove the agent (and on Linux, remove the systemd unit + `systemctl --user daemon-reload`) while preserving service data; end any manual validation cycle in a gate-consistent state so doctor's stale-LaunchAgent checks stay clean.
5. Reference implementations: `com.openwebui.web` (LaunchAgent + systemd user unit), `com.openwebui.terminal`, `com.litellm.proxy`, `com.dotfiles.openwebui.backup` (calendar timer).

## Gate Migrations

When gate names change (e.g., `DOTFILES_RUN_*` → `DOTFILES_RUN_*_SETUP`), the migration script `scripts/migrate-env-gates.py` renames deprecated gates in `~/.env` to the current scheme. It preserves values, inherits from predecessor gates for splits, and backs up `~/.env` first.

### Migration flow for consumers

1. `git pull`
2. `make migrate` — rename old gates to new names in `~/.env` and insert any still-missing new keys into their correct sections as commented defaults
3. Edit `~/.env` to enable new gates (set to `1`) if desired
4. `make reset` — clear orphaned chezmoi script state from renamed scripts
5. `make deploy` — full rebuild
6. `make verify` — confirm

### Adding future migrations

To add a new gate rename in the future:
1. Add a tuple to `MIGRATIONS` in `scripts/migrate-env-gates.py`: `(old_key, new_key, inherit_from)` — `inherit_from` is the key to inherit value from if the new key is absent (use `None` if no inheritance).
2. Update `dot_dotfiles/shell/.env.example` with the new gate name.
3. Run `make migrate-preview` to preview, then `make migrate` to apply.
4. Run `make check-hashes` and `make verify` to confirm.

The `MIGRATIONS` list is the single source of truth for gate rename history.

## Troubleshooting

| Symptom | Diagnosis | Fix |
|---------|-----------|-----|
| Config didn't update after `git pull` | Hash trigger missing or chezmoi state stale | `make check-hashes`, then `make reset && make deploy` |
| Script never runs | Gate not set in `~/.env` | Check `~/.env` for `DOTFILES_RUN_*_SETUP=1`, run `make migrate` |
| Double execution of configure scripts | Expected — chezmoi + configure-all.sh both run | Scripts are idempotent; second run is a no-op |
| `make deploy` is slow (30+ seconds) | All configure scripts running | This is expected for full rebuild. Use `make diff` to preview |
| `configure-all.sh` fails on tier detection | `tier_detect.sh` needs `common.sh` | `configure-all.sh` sources both — if error, check lib paths |
| `make doctor` reports missing files | Gate enabled but configure script didn't run | Run `make configure` to regenerate, then `make doctor` again |

## Opt-in I2 section migration for user-owned ~/.env (#86)

The canonical `dot_dotfiles/shell/.env.example` declares section ownership. The existing `make migrate` / `scripts/migrate-env-gates.py` continue to own retired-key renames and missing-placeholder synchronization. A **separate** `python3 scripts/migrate-env-sections.py` command previews relocation of active, literal-only, template-known assignments into their canonical sections. It never interprets shell statements, prints values, adds or removes effective keys or changes the default deploy path. Unknown keys, unrelated comments and opt-in switches remain untouched.

1. Prepare a separately owned, private `~/.env` backup and confirm the existing file is mode 0600, a single regular file, with an owned non-world-writable parent and no symlink in its path. Avoid printing full lines or tokens to a terminal, PR or chat.
2. Run `python3 scripts/migrate-env-sections.py --dry-run` (preview is also the default). Review only **key names and destination section headings**. The command refuses nonliteral shell statements, duplicate active names, ambiguous attached comments, mixed/newline-less files and unsupported quoting rather than guessing.
3. In an owner-approved **quiescent** maintenance window with no concurrent shell, editor or UI writer on `~/.env`, run `python3 scripts/migrate-env-sections.py --apply`. It first creates `~/.env.i2.bak` with O_EXCL and mode 0600, rechecks the original file's identity/bytes immediately before atomic replacement, and refuses a pre-existing backup. That final recheck is best-effort drift detection, not cross-process compare-and-swap: a writer landing inside the final window can still be overwritten, which is exactly why the window must be quiescent; the tool never automatically restores the backup. No `--no-backup` mode is provided.
4. Review the resulting file privately; compare effective values and run `make check-env-coverage`, the existing gate-migration preview and `make verify` before explicitly deploying. Run the new command twice to prove a second invocation is a no-op. Do not automatically source the file while reviewing.
5. On failure after creating a backup, do **not** automatically restore an old snapshot over a concurrently changed file; stop and reconcile current bytes/owner state. The owner alone chooses recovery from the retained private backup.

This migration intentionally rejects complex shell syntax, attached hand-written comments and non-private files. Such cases remain manual, not an excuse to loosen the parser. No automatic `make deploy`, `make migrate` or user home changes are introduced by this P2 PR.

## Nightly integration stabilization (#212)

The schedule-only [nightly integration workflow](../.github/workflows/nightly-integration.yml) runs configuration-only OpenCode, MCP and agent-guidance gates in fresh homes. Installer, service, CodeGraph unavailable-prerequisite, security-hardening and system-default gates are not scheduled. Every enabled matrix gate must produce its own `gate=...` / `result=...` receipt; the report parser treats missing, malformed, skipped, cancelled and failed receipts as **DEGRADED**, never as PASS. The machine-readable `nightly-aggregate-report` artifact and GitHub job summary show outcomes even while per-gate jobs retain `continue-on-error: true` during stabilization.

This is **not** a PR-required check or operational paging system. Owner decisions recorded **2026-11-08**: (1) stabilization threshold — **seven consecutive `schedule`-triggered runs**, each with three PASS gate receipts. The successful corrected `workflow_dispatch` run `42506251225` is a pre-window qualification baseline, **not** a scheduled observation; manual dispatches neither count toward nor interrupt the scheduled streak. The seven-run count begins with the first qualifying scheduled run after that baseline; (2) notification mechanism — **a failed nightly run is the intended alert**: the report job exits non-zero on any non-PASS aggregate, after writing the GitHub step summary and JSON report (the aggregate artifact upload uses `if: always()`). GitHub Actions then marks the run failed; actual notification delivery depends on the intended recipient's GitHub notification settings and requires an owner-confirmed receipt; (3) allow-failure on the individual gate jobs remains until the seven-run window completes, with removal in a separate reviewed PR. Before changing the gate-job failure policy, record all seven schedule-event run links, their per-gate receipts, exclusions, and a confirmed notification recipient. Do not claim those conditions were met merely because the reporter changed.
