# Adding New Tiers and MCP Servers

> Process documentation for extending the dotfiles AI configuration.

---

## Adding a New Tier

1. Add the tier's preset and `_tiers.<name>` block to `configs/opencode/oh-my-opencode-slim.json` — define roles, variants, skills, MCP references, council, and fallback chains. Add provider model IDs to the matching `configs/opencode/*-models.json` allowlist. For local-only tiers, use `_local:<category>` placeholders (reasoning/code-gen/lightweight/vision)
2. Update `scripts/lib/tier_registry.py` if the tier requires new shared resolution behavior. This registry is consumed by OpenCode, Junie, and Pi and is the single source of truth for tier → role → model mapping.
3. Edit `scripts/configure-opencode.py` or `.chezmoiscripts/run_onchange_16-configure-opencode.sh.tmpl` only when provider generation or tier auto-detection needs an independent update
4. Update [docs/tiers.md](tiers.md) for the tier contract; keep policy and entry-point links in `AGENTS.md` and `README.md` rather than duplicating live tier tables
5. Update `configs/opencode/anthropic-models.json` if adding new Anthropic model IDs
6. Test: `scripts/configure-opencode-tier.py --preset <tier>`, then `/preset <name>` in OpenCode

Use the required `--preset <tier>` flag; positional tier arguments are not supported. Tier details belong in [docs/tiers.md](tiers.md).

### Adding a profile to the local family

1. Add the family preset and its `_tiers` entry in `configs/opencode/oh-my-opencode-slim.json`. Keep both council surfaces in member parity: nested `council.presets` and top-level `council.presets`. Profile tiers require dict-valued councils, and each council's `default_preset` must name an available preset for that tier.
2. Add `profile.name` to `_tiers`, then update policy hooks in `scripts/lib/tier_registry.py` and `scripts/lib/tier_resolve.py` as needed. Check every consumer of the tier family.
3. Run `scripts/verify-slim-invariants.py` and the profile tests `test_tier_resolve_profiles.py` and `test_configure_opencode_tier.py`.

The former `local-mini`, `local-nano` and `local-pro` aliases are retired runtime inputs under [#380](https://github.com/randytarampi/dotfiles/issues/380). The explicit migration mapping in `scripts/lib/preset_migration.py` retains their one-way conversion to `local`. Do not reintroduce runtime aliases. For project-local selectors, preview and explicitly update only the affected selector after taking a private backup; the global environment migration is not a project migration.

---

## Adding an MCP Server

1. Create `configs/mcp/templates/<server>.json` — MCP config JSON for the server
2. Add entry in `configs/mcp/global-mcps.json` — register which AI tools should receive this server config
3. Test with a single tool: `scripts/configure-mcp-tool.py --dry-run <tool>` (`<tool>` is a registry key like `cursor`, `claude_desktop`, `vscode`; keep the default redaction when reviewing or sharing output)
4. Regenerate all configs: `scripts/configure-mcps.py`

Notes:
- `sentry.json` passes `SENTRY_ACCESS_TOKEN` via `env`, not CLI args — don't expose tokens in command strings

### Formats

Each tool in `global-mcps.json` declares a `format` that `configure-mcp-tool.py` uses to render and merge the config. Choose based on the target app's schema:

| Format | Output shape | Merge behavior | Used by |
|---|---|---|---|
| `json-mcpServers` | `{"mcpServers": {name: {command, args, env, [headers], [enabled]}}}` | Overwrite entire file | ai, air, cursor, junie (dedicated MCP-only files) |
| `json-mcpServers-merge` | Same as `json-mcpServers` | Per-server merge; preserves other keys and unselected registrations | claude, claude_desktop |
| `json-servers` | `{"servers": {name: {type: stdio\|http, command, args, env, url, headers}}}` | Per-server merge in `servers` | vscode (VS Code `servers` schema) |
| `toml-mcpServers` | `[mcp_servers.NAME]` blocks | Regex strip + append | codex |
| `opencode-internal` | `{"mcp": {name: {type, command, environment, headers, enabled}}}` | Deep-merge `mcp` key | opencode |
| `json-settings-merge` | `{"mcpServers": {...}}` | Top-level JSON merge | gemini |
| `json-mcpServers-http` | `{"mcpServers": {...}}` | Per-server merge in `mcpServers` | copilot |
| `json-mcpServers-antigravity` | `{"mcpServers": {...}}` | Per-server merge in `mcpServers` | agy |

Use `json-mcpServers-merge` (not `json-mcpServers`) when the target file is a shared app config that contains other top-level keys (e.g. `claude_desktop_config.json` has `coworkUserFilesPath`, `preferences`). The plain `json-mcpServers` format overwrites the entire file and would clobber those keys. The four shared-namespace formats now retain unselected registrations, even when their names happen to match a repository template: name matching is **not** proof of earlier ownership. Potentially stale name matches are warned about but require explicit manual retirement. A currently generated name still replaces the same-name entry; only `basic-memory` has a separate fail-closed customization guard. Customized `github` or `sentry` entries may still be overwritten (a pre-existing limitation, not repaired by this change). `json-settings-merge` (Gemini) remains a top-level replacement. Non-atomic writes, backup/symlink handling and TOML retirement are separate [#359](https://github.com/randytarampi/dotfiles/issues/359) work. Review existing user-owned registrations before any real deployment.

### Retiring a managed MCP server

Remove the server from `configs/mcp/global-mcps.json` and delete its templates first. Normal deployment then **preserves and warns** about exact legacy signatures in client configs. Run `DOTFILES_RETIRE_MCP_SERVERS=1 make deploy` once to remove only entries whose transport and fields still match the retired managed shape; entries with custom headers, environment or other fields are preserved. Verify the affected client files, then unset the variable. The Idea and Xcode retirement in [PR #463](https://github.com/randytarampi/dotfiles/pull/463) follows this path.

### Per-tool constraints

Some tools cannot consume the full template set. Check the target app's documented schema before adding a template to a tool:

- **Claude Desktop** (`claude_desktop_config.json`) is **stdio-only**. Its parser is gated by a Zod schema that rejects `url`/`type`/`transport` fields; passing them causes the app to silently destroy the entire `mcpServers` block and strip `preferences` keys on save (see anthropics/claude-code#37286). Remote MCP for Claude Desktop is managed via the Connectors UI or the `mcp-remote` stdio bridge, not the config file.
- **ChatGPT Desktop** has no local MCP config file — MCP is configured via workspace/UI connectors. Do not add it to `global-mcps.json`.
- **VS Code** uses the `servers` top-level key (not `mcpServers`) with an explicit `type: stdio|http` field — use the `json-servers` format. It supports both stdio and HTTP servers.

---

## Manual Maintenance Helpers

These scripts are useful when you want to refresh runtime-generated files without waiting for a full orchestration pass:

- `scripts/configure-secrets.py` — resolves secrets and `.env`-derived paths; called by `configure-all.sh`, but also useful as a standalone refresh step
- `scripts/configure-meridian.py` — refreshes Meridian proxy config for OpenCode
- `scripts/configure-jetbrains-ai.py` — regenerates JetBrains AI model profiles, dirs, and symlinks (MCPs are generated separately by the `mcps` step)

See [docs/orchestration.md](orchestration.md) for the three-layer architecture and when to use these helpers.

---

## Hash Triggers

Use the standard chezmoi hash comment to make `run_onchange_*` scripts re-run when inputs change:

```bash
# <path>: {{ include "<path>" | sha256sum }}
```

Add hash triggers whenever a configure script depends on:
- config fragments in `configs/`
- generated manifests or templates in `scripts/`
- any other file whose contents affect generated output

If a generated artifact is stale after a pull, check the relevant hash trigger first. Then run `make check-hashes` and, if needed, `make reset && make deploy`.

### CI/local-only review assets

Review/CI-only assets (`.github/workflows/` helpers, `scripts/ci-*.sh`, `scripts/run-local-review.sh`, `configs/review/*`, `configs/opencode/ci/*`, `scripts/onboard-agentic-review.py`) must **not** get `run_onchange_16` hash triggers — they don't affect local OpenCode configuration, and attaching them causes false local re-runs. Track them in `configs/review/assets-manifest.json` instead (checked by `make check-ci-assets`; regenerate with `make update-ci-assets` after editing any listed asset).

See [docs/orchestration.md](orchestration.md) for the canonical hash-trigger policy.

---

## Adding a New Configure Script

1. Create `scripts/configure-foo.py` — keep it idempotent and follow the `configure-*` naming pattern
2. Create `run_onchange_NN-configure-foo.sh.tmpl` with hash triggers for its inputs
3. Add the script to `scripts/configure-all.sh` in dependency order
4. Add a `DOTFILES_RUN_*_SETUP` gate to `.env.example` if the script is opt-in
5. Add the generated output files to `scripts/verify-config.py`
6. Run `make check-hashes` to verify coverage
7. Run `make verify` to confirm the new script fits the orchestration flow

**Gate renames:** When renaming a gate, add a migration entry to `scripts/migrate-env-gates.py` `MIGRATIONS` list. See [docs/orchestration.md](orchestration.md) "Gate Migrations" section.

### Adding a service-lane gate or environment variable

Document new variables in `dot_dotfiles/shell/.env.example` and ensure `make check-env-coverage` passes. Register script capabilities and accepted flags in `scripts/lib/cli-contract.json`; irrelevant flags must remain rejected as usage errors. Follow [docs/conventions.md](conventions.md) for the CLI contract and run the relevant environment-coverage and CLI-contract checks.

## Adding a Skills Category

Create `configs/skills/skills.<name>.json` with a unique profile and its skill entries. Omit `gate` for always-on categories such as `core` and `mattpocock`. For opt-in categories, add the corresponding category skills setup gate to `dot_dotfiles/shell/.env.example` and the gate table in [orchestration.md](orchestration.md). Add the category file to the hash triggers in `.chezmoiscripts/run_onchange_28-configure-skills.sh.tmpl`, then run `make check-hashes` and `make verify`.

## Project-Scoped Skills and Configuration

Create `.opencode/.env` in a project and select categories independently of global gates:

```bash
DOTFILES_PROJECT_SKILL_PROFILES=core,aws,mongodb
DOTFILES_PROJECT_SKILLS=plannotator-review
DOTFILES_PROJECT_SKIP_SKILLS=handoff
```

Run `scripts/configure-project.py --steps skills`. CLI flags override the project file. Selected skills are symlinked from the canonical cache into `.opencode/skills/`, and stale project links are removed.

`.opencode/.env` is user-authored project configuration and is never overwritten. Generated secrets go to `.opencode/.env.local` (gitignored), loaded after `.env`. See [project-env.example](project-env.example) for the complete template.

`configure-project.py` supports `opencode`, `tier`, `codegraph`, `mcps`, `skills`, `jetbrains`, `junie`, `acp-agents`, and `secrets` steps. Defaults to `opencode,codegraph,skills,jetbrains,junie`; use `--steps` to run any subset, `DOTFILES_PROJECT_STEPS` to override the default set from `.opencode/.env`, or the per-step `DOTFILES_PROJECT_*` variables to opt individual default steps out (set them false-y, e.g. `DOTFILES_PROJECT_JUNIE=0`). JetBrains and Junie project work delegates to the existing scripts.

All configure scripts use the `--skip STEP[,STEP...]` umbrella where applicable; use it to omit named steps such as `mcps`. `configure-all.sh` also accepts `--local-fallback-preset`, `--role-model`, `--category-model`, `--preset`, `--mode`, and `--min-reasoning-embedding`.

## Adding a new agent tool

When adding a new agent tool to the fleet:

1. **Fleet registry**: Add an entry to `scripts/lib/fleet-registry.json` with telemetry disposition, voice support, i18n mechanism, and guidance path.
2. **Telemetry**: If the tool supports a local opt-out, add env vars to `dot_dotfiles/shell/.env.example` (uncommented if effective). Document the disposition in `docs/telemetry.md`.
3. **Guidance**: If the tool reads instruction files, add its path to `AGENT_FILES` in `scripts/configure-agent-guidance.py` and to the path list in `scripts/verify-config.py`.
4. **Capability matrix**: Add a row to the table in `docs/capability-matrix.md` including the new Telemetry, Voice, and i18n columns.
5. **Verify**: Run `make check-fleet-coverage` to confirm the registry matches the actual repo state, then `make verify` for full validation.

---

## Provider / Harness / Surface Onboarding Checklist

When adding a new AI provider, coding agent, or toolchain to the fleet, follow this checklist to ensure first-class support consistent with existing providers (ChatGPT, Claude, Ollama, Mistral).

### 1. Provider (API/Subscription)

- [ ] Add provider entry to `scripts/lib/provider_endpoints.py` with trusted HTTPS origins and a validated region resolver when the provider has regional origins
- [ ] Add model allowlist to `configs/opencode/<provider>-models.json` (the path consumed by `provider_models()`)
- [ ] Add provider to `OPTIONAL_INFERENCE_PROVIDERS` if opt-in; preserve canonical provider/model IDs across direct and gateway consumers
- [ ] Register gateway client in `scripts/lib/litellm_config.py` `CLIENT_REGISTRY` (if using LiteLLM)
- [ ] Document endpoints, routing constraints, regional/cost evidence and explicit unsupported consumer cells in the relevant guide (`docs/tiers.md`, `docs/optional-inference.md`, `docs/litellm.md`)
- [ ] Verify model IDs against the live provider catalogue before promoting them to presets; an unavailable catalogue or credential is unknown, not availability evidence
- [ ] Record credential, entitlement and route/cost evidence separately from configuration presence; paid routes never auto-select from an unknown entitlement

### 2. Harness (CLI/Coding Agent)

- [ ] Add package to the appropriate `Brewfile*` / `wingetfile.*` / chezmoi installer; detect one package owner and refuse duplicate ownership
- [ ] Add `DOTFILES_RUN_<TOOL>_SETUP` gate (default `0`) in `.env.example`
- [ ] Create `scripts/configure-<tool>.py` for config generation (if needed), with preflighted transactional writes, strict ownership manifest, symlink/reparse rejection and negative ownership tests
- [ ] Add `verify-config.py` detection for `make doctor` distinguishing missing optional binary from configured-but-unusable, without printing auth state
- [ ] Document installation in `docs/<tool>.md`; separate verified behavior from NOT RUN/owner-only surfaces and explicitly defer unsupported platforms

### 3. Surface (Desktop/App/ACP)

- [ ] Document Desktop/IDE surfaces in `docs/<tool>.md` and label unverified installed-surface behavior as NOT RUN/owner-only
- [ ] Register any ACP agent in `scripts/configure-acp-agents.py` only when the direct command is the supported contract; do not add a wrapper or confinement layer
- [ ] Add a consumer-specific MCP registry entry in `configs/mcp/global-mcps.json` (with explicit global/project scope and template selection); reuse the canonical `configure-mcp-tool.py` resolver or document the custom fragment renderer and format
- [ ] Add skills via `configure-skills.py` and agent guidance via `configure-agent-guidance.py`
- [ ] Verify MCP transport/auth projection against the consumer's actual schema; use secure environment references where supported and report disabled/unsupported entries

### 4. Verification

- [ ] Run `make verify` — all checks pass
- [ ] Run targeted positive and negative tests for new scripts (ownership, traversal, symlink/junction, partial failure, unsupported entries)
- [ ] Document operational receipts (metering, auth flows, route/cost evidence) in the PR description; live requests remain owner-only and require separate auth/terms checks

