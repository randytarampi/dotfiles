# AI Agent Guidance

> **This is the authoritative repository policy.** Prefer the smallest independently verifiable change that satisfies the agreed contract. Address related defects necessary for correctness; defer unrelated improvements. See `configs/review/code-review-prompt.md` for blocking/advisory findings and dispositions. For human-facing quick start, commands, and package management, see `README.md`. For deep reference material, see the `docs/` directory.
>
> **Evidence tiers and reconciliation:** a merged PR, green CI and `COMMENTED` reviews record source evidence only; issue closure requires evidence appropriate to the finite issue contract or a documented owner-accepted unsupported/no-change outcome; installed-client/operational acceptance requires owner-host receipts, and finishing a multi-PR tranche includes reconciling linked issues and affected live documentation with evidence in the same cycle. See [Source merge versus operational acceptance](docs/conventions.md#source-merge-versus-operational-acceptance). Direct-to-`main` pushes are the documented exception, not the routine path: recorded incident rationale, a focused failing/repaired test where feasible, and green post-push CI.

## Contribution attribution

Credit substantive work by humans **and** AI agents at the point of delivery. Do not erase earlier contributors when handing work to another model or agent.

- **Pre-commit attribution checkpoint:** identify who actually implemented, materially designed and reviewed the staged change; verify the executing agent's model from its own session rather than the Git author, an inherited trailer or a handoff. A ChatGPT-authored plan executed by OpenCode does **not** make ChatGPT the implementing agent; credit proven planning or review work in its actual role. After committing and before pushing, inspect **every outgoing commit message** for correct co-author/reviewer trailers and reconcile them against the PR's **Contributors and roles** section. If the model is unverified, use the documented model-free agent identity; never guess or copy another agent's model. Correct unpublished commits before sharing; for already shared/merged history, document the correction in the PR rather than rewriting commits without coordinated permission.

- **Commits:** retain the actual Git author. For each additional person or agent who materially designed, wrote or revised the committed change, add a `Co-authored-by: Name <email>` trailer when a verified or approved attribution identity is available; optionally include `(model)` after the name only when the session reliably identifies its actual model. For ChatGPT use `Co-authored-by: ChatGPT <noreply@openai.com>` by default; a verified session may use `ChatGPT (gpt-6)` or its actual model. OpenCode agents use a base identity of `Co-authored-by: opencode <opencode-agent[bot]@users.noreply.github.com>` with the model derived dynamically at commit time (e.g. `Co-authored-by: opencode (poolside/laguna-xs-2.1) <opencode-agent[bot]@users.noreply.github.com>`). Junie sessions use `Co-authored-by: Junie <junie@jetbrains.com>`; include the runtime model in parentheses only when the session actually reports it (e.g. `Co-authored-by: Junie (grok-4.6) <junie@jetbrains.com>`). For Pi sessions here, use `Co-authored-by: Pi <noreply@pi.dev>`; include the runtime model in parentheses only when the session reports it (e.g. `Co-authored-by: Pi (omlx/Ornith-1.5-35B-A3B-MLX-4bit) <noreply@pi.dev>`). Do not guess a family or version. Use the contributor's own supported name/model/email for other agents; never invent an email or impersonate a human or GitHub user. If no suitable identity is available, acknowledge the agent and contribution in the PR or document instead.
- **Reviewed-by trailers:** when a PR or code review is attributed to an agent, use `Reviewed-by: Name (model) <email>` with the same conventions. OpenCode agents derive their model at time of review; if unavailable, use the base identity `Reviewed-by: opencode <opencode-agent[bot]@users.noreply.github.com>`. For example, `Reviewed-by: Claude (anthropic/claude-opus-5-6) <claude@anthropic.com>`. When an agent session hands off to another agent, both should be acknowledged if they each contributed material review input.
- **Pull requests:** include a short **Contributors and roles** section naming significant human and agent implementers, drafters and reviewers, with the specific work each did. Co-author trailers do not replace this record. Credit reviewers for reviews; do not automatically call them code co-authors.
- **Design docs, RFCs and handoffs:** identify the actual author(s), collaborating agents, reviewers, date and their roles in a small attribution note. Preserve existing provenance when revising a document. Do not add boilerplate to every incidental note or generated file; credit substantial contributions in the parent artifact or PR.
- **Truth and consent:** attribute only work actually contributed, never claim approvals, authorship, tool execution or tests not performed, and respect a contributor's requested identity/privacy preference. If authorship is uncertain, say so rather than guessing.
- **History:** apply this prospectively. Do not rewrite existing/shared commit history merely to add credit without explicit authorization and coordination; an accurate PR acknowledgment is usually enough.
- Put all `Co-authored-by` and `Reviewed-by` trailers in one contiguous block at the end of the commit message, after one blank line from the body, with no blank lines between trailers. Remove exact duplicate trailer entries while preserving distinct contributors, models and roles; never claim unapproved approval. Keep the actual Git author unchanged.

## Documentation Conventions

`AGENTS.md` is authoritative **policy** only. Reference content lives in `docs/` and `README.md` — link, don't duplicate. When editing, check `docs/` first and link there.

**Markdown filenames:** Use lowercase kebab-case names (for example, foo-bar.md) for ordinary Markdown files, including `docs/` and GitHub issue templates. Preserve platform-required exceptions: `AGENTS.md` and `README.md`, skill entrypoints named SKILL.md, `.github/PULL_REQUEST_TEMPLATE.md`, and the plugin-owned `dot_config/opencode/oh-my-opencode-slim/orchestrator_append.md`. Do not rename an exception without verifying its consumer. Update links, scripts, workflows and other references when moving a document; review the paths and run existing documentation/consumer checks. No separate filename-casing checker is required. Details: [docs/conventions.md](docs/conventions.md#markdown-file-names).

**Markdown prose is soft-wrapped.** Keep each ordinary paragraph or list-item sentence on one physical source line instead of inserting newlines at a column limit; let the editor wrap visually. Preserve deliberate hard breaks and structural lines (headings, lists, blockquotes, tables, fenced/indented code and front matter). See [Markdown layout](docs/conventions.md#markdown-layout).

**Living guides and dated evidence.** Component guides describe the present contract; retain dates only for real measurements, versioned observations, effective-date rules, provenance, migration boundaries or model changes, and link removed history to an immutable source. See [documentation voice and single-fact ownership](docs/conventions.md#documentation-voice-and-single-fact-ownership) and [dates and retained evidence](docs/conventions.md#dates-and-retained-evidence).

The repo is a chezmoi source directory. For the full directory tree and script inventory, see [docs/orchestration.md](docs/orchestration.md). For package management details, see `README.md`.

---

## Installation

See [docs/install.md](docs/install.md) for the complete installation, upgrade, and verification flow. In normal use, `make deploy` is the canonical entrypoint. Run it twice on first setup to surface idempotency gaps.

---

## Scripting Conventions

### Boilerplate

Every script must follow this pattern:

```bash
#!/usr/bin/env bash
set -euo pipefail

# Resolve real script location (works when invoked via symlink from ~/bin/)
_SELF="$(readlink -f "${BASH_SOURCE[0]}" 2>/dev/null || echo "${BASH_SOURCE[0]}")"
SCRIPT_DIR="$(cd "$(dirname "$_SELF")" && pwd)"
LIB_DIR="$SCRIPT_DIR/lib"

source "$LIB_DIR/common.sh"
source "$LIB_DIR/common_args.sh"  # For --help, --dry-run, --no-backup support
# source "$LIB_DIR/env.sh"        # If env loading needed
# source "$LIB_DIR/tier_detect.sh" # For tier auto-detection (detect_tier)
# source "$LIB_DIR/tier_args.sh"   # For local fallback arg forwarding (build_tier_extra_args)
# Use scripts/lib/discover_models.py for Ollama discovery in Python scripts
# Use scripts/lib/ai_models.py for model prefix mappings, temperatures, and strip_provider_prefix
# Use scripts/lib/constants.py for shared constants (BASE_URLS, get_meridian_base_url, get_ollama_local_base_url, get_provider_base_url, is_meridian_configured, PROVIDER_BASE_URL_ENVS)
# Use scripts/lib/file_utils.py for backup_file() and write_text_file()
# Use scripts/lib/opencode_config.py for get_available_tiers() and build_tier_args()
# Use scripts/lib/cli_helpers.py for add_common_args(), forward_common_args(), add_local_fallback_args()
```

For Python scripts, use `cli_helpers.add_common_args(parser)` for `--dry-run` and `--no-backup`, and `cli_helpers.add_local_fallback_args(parser)` for `--local-fallback-*` flags. Use `allow_abbrev=False` in argparse to match Bash parser parity.

### Naming

- `configure-*.py/sh` — tool/environment configuration scripts
- `install-*.sh` — installation scripts (idempotent)
- `verify-*.py` — verification/check scripts
- `detect-*.py` — detection/inspection scripts
- `generate-*.py` — code/model generation scripts
- `get-*.py` — query/inspection scripts

### Structure

All scripts follow: parse args → load env → gate check → main logic → ok/die

### run_once vs run_onchange policy

- `run_once_*` is reserved for truly one-time operations only: directory creation, security hardening, permissions, and similar setup that should not repeat on every apply.
- `run_onchange_*` is the default for everything else. If a script can be re-run safely, it should usually live here with hash triggers.
- Prefer idempotent scripts so `make deploy` can invoke orchestration twice without side effects.

### Hash trigger convention

- Use `# <path>: {{ include "<path>" | sha256sum }}` comments in `.chezmoiscripts/run_onchange_*` templates.
- Add hash triggers whenever a script depends on configuration inputs, generated manifests, or config fragments.
- Run `make check-hashes` before committing to confirm every input is covered.

### Gate naming convention

- Use `DOTFILES_RUN_*_SETUP` for opt-in orchestration gates.
- Gates default to `0` and should cover one logical feature at a time.
- Document new gates in `.env.example` and in the orchestration docs.
- When splitting a gate into sub-gates, add migration entries to `scripts/migrate-env-gates.py` using the inheritance pattern so existing users' settings flow to the new sub-gates.

### CLI Capability Contract

All scripts must conform to the [CLI Capability Contract](docs/conventions.md). Key requirements:

- **Public scripts** must accept `--help` (exit 0, side-effect-free).
- **Mutator scripts** must accept `--dry-run` (skip writes, log what would be done).
- **Backup-capable scripts** must accept `--no-backup` (backup-on default; `--backup` is NOT used).
- **Tier selectors** require the canonical `--preset` flag; positional operands are rejected.
- **Irrelevant flags must be rejected** with exit code 2 (usage error), not silently accepted.
- **Exit codes**: 0 success, 1 runtime failure, 2 usage error.

Every script is registered in `scripts/lib/cli-contract.json` with its capabilities, accepted flags, and child scripts. Run `make check-cli-contract` to verify conformance.

### Arg Forwarding

Common flags (`--dry-run`, `--no-backup`) propagate parent→child via shared forwarding arrays:

- **Shell**: `COMMON_FORWARD_ARGS` array from `common_args.sh`; pass `${COMMON_FORWARD_ARGS[@]+"${COMMON_FORWARD_ARGS[@]}"}` to children that accept common flags. The `${array[@]+"..."}` pattern is required because `set -u` treats empty arrays as unset — bare `"${array[@]}"` fails with `unbound variable` when the array is empty.
- **Python**: `forward_common_args(args)` from `cli_helpers.py`; pass the returned list to child subprocess calls.
- **Capability-based**: Only forward flags the child actually accepts. A child without `--dry-run` must not receive it.

Local-fallback flags (`--local-fallback-preset/role/placeholder`) forward explicitly to children that support them.

### Env-Var Taxonomy

Environment variables follow an ownership-based taxonomy (see [docs/conventions.md](docs/conventions.md)):

- `DOTFILES_*` — repo-owned (gates, tier settings, project vars)
- Upstream-native — keep as-is (e.g. `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `AWS_*`)
- `DOTFILES_<TOOL>_*` — adapter layer for tools that need repo-managed config

One canonical name per concept. Deprecated aliases migrate one-way via `migrate-env-gates.py`. Run `make migrate-preview` to inspect changes without writing; run `make migrate` to explicitly apply them and sync documented keys in `~/.env`.

### Convention Enforcement

`make verify` enforces conventions automatically:

- `make check-cli-contract` — validates CLI surfaces against the manifest (smoke-tests `--help`, checks required flags by capability, verifies invalid flags are rejected)
- `make check-env-coverage` — validates env vars are documented in `.env.example`, tracks deprecated aliases and known alias pairs
- `make check-hashes` — validates hash trigger coverage in `run_onchange` scripts
- `make check-ci-assets` — validates hashes of CI/local-only review assets; when editing any file listed in `configs/review/assets-manifest.json`, run `make update-ci-assets` in the same step as the edit, before running verify

When adding a new script:
1. Define its capabilities in `scripts/lib/cli-contract.json`
2. Add common args via `common_args.sh` (shell) or `cli_helpers.py` (Python)
3. Test `--help`, `--dry-run`, and invalid flag rejection
4. Document any new env vars in `dot_dotfiles/shell/.env.example`
5. Run `make verify` to confirm conformance

### Three-layer architecture

- Layer 1: Chezmoi templates (`dot_*`, `private_*`) define static machine state.
- Layer 2: Chezmoi scripts bridge templates to runtime generation.
- Layer 3: Configure scripts (`scripts/configure-*.py`, `configure-all.sh`) generate runtime-dependent config.
- Project-scoped Layer 3 configuration uses `scripts/configure-project.py` with `.opencode/.env`; generated secrets go to `.opencode/.env.local`.
- Canonical reference: [docs/orchestration.md](docs/orchestration.md).
- `scripts/configure-acp-agents.py` follows the `configure-*.py` convention and is invoked by `scripts/configure-opencode.py` during OpenCode generation (after the slim config copy, before tier switching). It is gated by `DOTFILES_RUN_OPENCODE_SETUP`, writes gitignored `configs/opencode/acp-agents.json`, and its hash trigger should cover the script itself rather than the generated output to avoid circular reruns. ACP agent verification and the Tokenscope plugin are documented in [docs/opencode.md](docs/opencode.md).

### Environment Gating

Scripts that should be toggleable check `DOTFILES_RUN_*_SETUP` env vars:

```bash
if [[ "${DOTFILES_RUN_WHATEVER_SETUP:-0}" != "1" ]]; then
  info "DOTFILES_RUN_WHATEVER_SETUP='${DOTFILES_RUN_WHATEVER_SETUP:-0}' — skipping"
  exit 0
fi
```

Default is 0 (skip). Set to 1 in `~/.env` to enable.

### Logging & Output Standardization

To ensure clean, prefix-continuous, and readable logs:
- Avoid noisy, verbose line dividers like `============================================` or unnecessary trailing blank `print()` calls.
- Summary blocks or multi-line messages must be aggregated and logged in a single call to preserve prefix consistency and prevent output formatting breaks.
- In Python, compile summary lines into an array and log them with `\n`:
  ```python
  summary_lines = [
      "OpenCode configured!",
      "",
      f"Config written to: {config_dir_path}",
      f"  • opencode.json (providers, MCP servers, plugins)"
  ]
  logger.info("\n".join(summary_lines))
  ```
- In Bash, log multi-line text blocks in a single `info` or `ok` call:
  ```bash
  info "OpenCode tools installed!

  Next steps:
    1. Write config:       configure-opencode.py

  Install script complete!"
  ```

### Style Rules

- **Indent:** Follow the final matching `.editorconfig` section; Python uses 4 spaces, shell generally uses 2, and Makefile recipes use tabs.
- **Lint:** Use fast changed-file checks while iterating; run the applicable integrated `make verify` once on the intended final code state. Formatting is not a substitute for behavioural validation.
- **Homebrew-agnostic paths:** Always use `$(brew --prefix)` — never hardcode `/usr/local` or `/opt/homebrew`
- **Network failure policy:** Optional discovery may degrade to an explicit UNKNOWN state; required provisioning, authentication, validation and state-changing operations must fail closed or report partial failure truthfully. Never replace missing evidence with success.
- **Idempotency:** All `run_once_*` scripts must be safe to re-run
- **Env vars:** `DOTFILES_` prefix for dotfiles-system toggles, `DOTFILES_RUN_*` for script gates
- **Commits:** `feat/fix/refactor/chore/docs` with scopes: `dotfiles`, `brew`, `secrets`, `scripts`, `templates`, `infra`, `agents`

### Verification gotchas

Recurring validation quirks — check these before diagnosing failures:

- **Tests:** `make test` (or `PYTHONPATH=scripts/lib poetry run python -m pytest scripts/lib/tests/ -q`). Poetry owns the test environment; the Makefile sets `PYTHONPATH` because direct module imports require it.
- **Rewritten regression tests:** when applicable, mutation-check the decisive assertion: demonstrate that the pre-fix or deliberately mutated implementation fails it, then demonstrate that the fixed implementation passes. Pin exact counts/values and avoid vacuous truthy asserts (`any(... not in ...)`, recorder lists nothing appends to). Mutation evidence supplements, and never replaces, the full integrated check or normal coverage; do not claim partial targeted coverage as complete.
- **Formatting:** one formatter authority — `poetry run black`, reachable as `$(POETRY_BLACK)` in the Makefile. `make fix` and `make lint` both use it; never invoke a PATH `black`, because a different version can reformat into a state the pinned lint then rejects. `make fix` fails closed when the Poetry environment is unavailable rather than skipping formatting.
- **Commit path:** the pre-commit hooks are staged and check-only (`make hooks-install` to opt in). They validate what you staged; they never rewrite your working tree and never run whole-repo checks. Run `make fix` deliberately for whole-tree formatting, and `make verify` before declaring work done.
- **LSP noise:** import-resolution errors in `scripts/*.py` under the IDE are pre-existing runtime `PYTHONPATH` artifacts, not introduced breakage. Use `python3 -m py_compile <file>` for ground truth.
- **Known doctor warnings (pre-existing, not yours):** stale backups `AGENTS.md.bak`, `tui.json.bak`, `opencode.json.bak`; `~/.ssh/config` mode 644. A clean `make verify` still shows them.
- **Deploy aborts:** `make deploy` runs chezmoi scripts sequentially; one failure aborts before later `run_onchange` scripts. The Caddy installer now warns and skips when unattended sudo is unavailable; chezmoi can cache this skipped run, so retry it with `make caddy-setup` in an interactive terminal. See [docs/caddy.md](docs/caddy.md) for the full recovery flow. Other scripts can be checked with `bash -n <(chezmoi execute-template < .chezmoiscripts/run_onchange_XX-*.sh.tmpl)` and run standalone when necessary.
- **Checkout discipline during deploy cycles:** diagnose a failed deploy script against the checkout the deploy actually consumed. A mid-session stash pop, rebase, or branch switch silently changes the deployed source and makes known behaviour look like a new bug (recorded on the 2026-11-02 v2 cutover: two deploys re-ran the pre-fix parser after a checkout revert). Freeze the lane checkout during deploy/diagnose cycles and confirm the tip with `git log --oneline -1` per deploy retry.
- **Drift lane:** `make check-model-drift` loads `~/.env` and reports checked/skipped provider endpoints; auth failures (401/403/404) are skipped, never silent zeros.
- **Env drift duplicates count placeholders:** the `~/.env` drift check counts a commented placeholder sharing an active key's name as a duplicate (a real `MERIDIAN_API_KEY` append at the file end failed `make verify` because a commented `# MERIDIAN_API_KEY=` placeholder existed). Add new keys in their documented section by replacing the commented placeholder, never by appending a second declaration.
- **Secret file edits never enter context:** edit `~/.env` line-scoped (`sed`) after grepping key **names** only, back the file up to a session temp dir first, and never `cat` secrets into a transcript. The same discipline applies to config dumps from databases or admin APIs (e.g. `webui.db` or Open WebUI's `/openai/config`) and to any generated or tool-profile state that can embed credentials (junie/model profiles, LiteLLM client key files, auth configs, caddy auth confs): redact or omit any field whose name matches `key`, `token`, `secret`, `authorization`, or `apiKey` before printing — extract field names or checksums only. Two cutover-session leaks (an Ollama key and an embedded profile key) came from full-line or dict-body prints of generated state.
- **Gate-consistent validation:** live service validation can leave LaunchAgents running while the corresponding `~/.env` gate is `0`; doctor's stale-LaunchAgent checks flag that drift. End every validation cycle by running the service's gate-off lifecycle (or re-running `make deploy`), and `unset DOTFILES_RUN_*` exports between validation commands — gate exports leak across shell invocations.
- **launchd bootout is asynchronous:** `launchctl bootout` followed immediately by `bootstrap` can hit the teardown race and a `launchctl print` right after may still report the old state. Use the shared retry helper (`scripts/lib/openwebui_service.sh`: bootout → sleep → bootstrap → `launchctl print` loaded-check, ×3) for any new service, and verify service health after a delay, not instantly.
- **LiteLLM restart listen-wait:** after `make litellm-restart` (or `launchctl kickstart`) the proxy needs roughly 20–40 s before it listens on :4000. An immediate curl returns exit 000 with ~0.001 s — that is "not yet listening", not a failure. Wait, re-curl `/health/liveliness`, and treat repeated instant `000`s as "still booting", not errors (see [docs/litellm.md](docs/litellm.md)).
- **Runner tooling parity:** CI runners have older tooling than local (`/bin/bash` 3.2 on macOS lacks `${var^^}`; shellcheck is 0.9.x vs local 0.11). Write bash-3.2-safe shell (`tr '[:lower:]' '[:upper:]'` instead of `${var^^}`) and old-shellcheck-safe patterns; verify with the oldest supported interpreter, not just the local one.
- **Commit-path history (resolved 2026-11-19):** the hooks used to run whole-tree `make fix` plus `make lint` on every commit, which cost roughly a minute per commit, forced ≥300 s timeouts, and could strand staged-only state or auto-stash unstaged work into `~/.cache/pre-commit/patch*`. The hooks are now staged and check-only, so that timeout and patch-recovery dance is no longer needed. Keep the underlying discipline that made recovery possible: stage every file belonging to one concern, and repair a commit that missed its own tests with `git commit --fixup=<sha>` plus `GIT_SEQUENCE_EDITOR=true git rebase -i --autosquash --autostash <base>`.
- **Credential probes check non-emptiness:** an empty-string env placeholder (e.g. `OPENAI_API_KEY=''`) counts as **absent** for capability, paid-route, and pilot gating — test the value's length, never mere presence. This session's Flex service-lane gate stayed honest only because the probe checked non-emptiness while the deployed `~/.env` carried an empty placeholder.
- **Instrumented-shell OpenCode v2 version probes (owner-reported 2026-11-02 cutover):** with `OTEL_EXPORTER_OTLP_ENDPOINT` inherited by a child shell, `opencode --version` took about 3 s, exceeding Meridian's 3 s `spawnSync` probe and confusing the OMO-slim installer. Reproduce against the managed binary outside and inside the instrumented parent. For a *single diagnostic command* or deploy, remove the inherited OTLP endpoint/protocol/metric-interval variables from that child environment; do not change global telemetry configuration or unset `OTEL_SDK_DISABLED` (which may intentionally disable telemetry for another tool). If the probe still fails, inspect its exit code and elapsed time rather than treating a timeout as proof that OpenCode is missing.
- **Poetry env staleness fakes lint failures (recorded 2026-11-02):** `make lint` runs black via poetry; a stale in-project environment (older black than the `pyproject.toml`/`poetry.lock` pin) can report a correctly formatted, committed file as "would reformat". When a black diff looks wrong, compare `poetry run black --version` against the pin and resync with `poetry sync` before concluding the file is unformatted.
- **OpenCode v2 CLI is cwd/config-context sensitive:** `opencode plugin check` reports "Plugin is not configured" for globally configured plugins when run outside the project/repo context (parent-dir vs repo-cwd divergence), and rapid sequential CLI spawns inside one deploy can transiently misreport the same. Capture full logs and re-run the check from the repo cwd before diagnosing a config-writing defect.

---

## Model Tiers

Tier presets are defined in `configs/opencode/oh-my-opencode-slim.json` (source of truth), consumed via `scripts/lib/tier_registry.py`. For the full tier table, per-tier role/variant tables, local model classification, and fallback chains, see [docs/tiers.md](docs/tiers.md).

The local resolution profiles are `local-quiet` / `local` / `local-loud`; `local` is the balanced profile and evolves in place. `local-solo` is a separate standalone tier, not a fourth profile. Profile policies rank candidates at resolution time and do not promise hardware fit, latency or concurrency. Do not introduce alias machinery for profile names. If a future deprecation is approved, the only permitted alias mechanism is one explicit alias map in `tier_registry.py`, used consistently by consumers.

OpenAI service lanes are gated by `DOTFILES_USE_OPENAI_SERVICE_LANES` (default `0`) and are available only on the direct API-key route. They must not silently escalate from Flex to standard, and spend reporting must identify the tier actually served. See [docs/litellm.md](docs/litellm.md) for the operational contract.

Switch tiers with `scripts/configure-opencode-tier.py --preset <tier>`; the local profile choices are `local-quiet`, `local` and `local-loud`.

Model changes must preserve exact provider/endpoint model IDs, update every affected configured consumer and proxy alias together, and check selected IDs against refreshed provider catalogues. A missing credential, HTTP 401/403, or an unreachable catalogue is **unknown**, not evidence of availability. Follow [docs/model-updates.md](docs/model-updates.md) for the verification sequence; catalogue presence alone does not prove inference access.

---

## Secrets Management

`~/.env` is the single source of truth for all secrets. Format: `KEY='VALUE'`. Templates use `{{ env "VAR" }}` syntax.

Prefer Makefile targets (`make diff`, `make dry-run`, `make deploy`) because they load `~/.env` in the same shell process as chezmoi. Use `make drift` to report drift, `make migrate-preview` to preview migration, and `make migrate` to explicitly apply it and append newly documented keys.

No age/GPG encryption is used because this is a local-only repository. Never commit secrets.

Key template files: `dot_gitconfig.tmpl` (GIT_AUTHOR_*, GPG_SIGNING_KEY, GITHUB_USER, GH_TOKEN), `private_dot_npmrc.tmpl` (NPM_TOKEN, GH_TOKEN, allow-remote=all), `private_dot_aws/credentials.tmpl` (AWS_*), `private_dot_vuescanrc.tmpl` (VUESCAN_*), `private_dot_gnupg/gpg.conf.tmpl` (GPG_SIGNING_KEY).

---

## AI Agent Guidance Files

- `AGENTS.md` (this file) is repo-level guidance for agents working on the dotfiles repo itself. It is in `.chezmoiignore` and is NOT deployed to `~/AGENTS.md`.
- `configs/agents/home-agents.md` is the source of truth for home-level agent guidance. The script `configure-agent-guidance.py` distributes it to `~/AGENTS.md` and all configured agent locations: `~/.claude/CLAUDE.md`, `~/.gemini/GEMINI.md`, `~/.codex/AGENTS.md`, `~/.config/opencode/AGENTS.md`, `~/.cursor/AGENTS.md`, `~/.ai/AGENTS.md` (resolving `~/.junie` symlink), `~/.copilot/copilot-instructions.md`, `~/.pi/agent/AGENTS.md`, `~/.snowflake/cortex/AGENTS.md`, and `~/Documents/Cline/Rules/AGENTS.md`. `configs/agents/repo-agents-shared.md` is stamped into opted-in repository `AGENTS.md` files with `--repo PATH`.
- Deep reference material lives in `docs/` (linked throughout this file).

**Review rubric deployment:** edit the canonical `configs/skills/randy-review/` sources; regenerate the portable copies with `python3 scripts/generate-review-bundles.py --write`, then run `make check-review-bundles` and regenerate `configs/review/assets-manifest.json` with `make update-ci-assets`. The GitHub reusable workflow loads review assets from the caller's immutable `trusted_ref`, **not automatically from the new PR or current main**. Once guidance changes are merged and validated, advance the trusted dispatcher ref using `make anchor-review-ref` in a separate, tested follow-up; re-onboard downstream repositories with `scripts/onboard-agentic-review.py --repo ... --ref ...`. Locally distributed skills and repository stamps also need their normal deployment/check steps. Until the pinned refs are advanced, live workflows can continue to use the previous rubric.

When editing home-level agent guidance, edit `configs/agents/home-agents.md` first, then run `scripts/configure-agent-guidance.py` to distribute. For shared repo-level guidance, edit `configs/agents/repo-agents-shared.md` first, then run `make stamp-repo-guidance REPO_PATH=/path/to/repo`; keep repository-specific guidance below its markers. All cross-references should link to `docs/` files.

---

## Review submission

Owner-dispatched Woofbot reviews use `.github/workflows/app-review.yml`; owner-dispatched independent typed reviews use `.github/workflows/formal-review-dispatch.yml` for read-only analysis and `.github/workflows/formal-review-publish.yml` for attested publication of the same immutable artifact. The publishing GitHub App is the signing identity, not an independent reviewer; same-signer `CHANGES_REQUESTED` blockers require explicit owner recovery with complete blocker IDs, specific reason and evidence digest.

- State your actual name and model. The body and every line comment label it self-reported; the workflow separately records the authenticated dispatcher and run.
- Use `configs/review/app-review-template.md`. The body needs `## Scope and head`, `## Verified` and `## Limits`; put unchanged-file observations in the body and changed-line comments in `comments_json`. The workflow verifies the App slug/bot ID and validates every comment anchor against the exact PR diff before posting.
- Target the exact head. A push dismisses an earlier approval; re-review and re-dispatch. The workflow refuses a stale head and a duplicate idempotency key.
- `APPROVE` is an owner-authority automation record, not proof of independence. `REQUEST_CHANGES` is a real block until resolved or superseded.
- Refuse to review your own pull request. Never post as another agent or person, and never dismiss or resolve another reviewer's thread.
- The App cannot approve a change to the review gate's control plane (workflows, payload builder, template, skill); a human must review those.
- See `docs/agentic-review.md` and `configs/skills/woofbot-review/SKILL.md` for the dispatch contract.

---

## Common Tasks

Run `make help` for the full command list. For task-specific guidance, see the relevant `docs/` reference.

- Switch AI tier: `scripts/configure-opencode-tier.py --preset <tier>`
- Apply all dotfiles: `make deploy`
- Full verification: `make verify`
- Check hash coverage: `make check-hashes`
- Configure a project: `scripts/configure-project.py [--steps skills]`

Project skills are defined in category files under `configs/skills/`; the canonical cache is `~/.local/share/dotfiles/skills/`. See [docs/orchestration.md](docs/orchestration.md) for the full workflow.

---

## Deepwork Progress Files

Deepwork sessions keep progress state in `.slim/deepwork/<topic>.md` (git-local, OpenCode-readable via `.ignore`). Conventions:

- Keep **one mutable Status line** at the top of the file; update it in place instead of appending duplicate status lines.
- Phase logs are append-only history; when a session closes, the Status line is the single source of truth for "where did this leave off."
- `.slim/deepwork/` is strictly progress state — deliverables go to project paths.

## Tone and Style

Reply in the language and register the conversation is using. English prose uses Canadian English spelling; formal reports and reviews follow Canadian Press style (casual conversation stays casual). Full guidance lives in `configs/agents/home-agents.md` (distributed by `configure-agent-guidance.py`).

## Reference Docs Index

| Doc | Content |
|-----|---------|
| [docs/README.md](docs/README.md) | Documentation index: every guide grouped by task. New documents belong here |
| [docs/conventions.md](docs/conventions.md) | CLI capability contract, arg forwarding, env-var taxonomy, cross-language parity, enforcement |
| [docs/telemetry.md](docs/telemetry.md) | Per-tool telemetry opt-out dispositions, env var reference, fleet registry |
| [docs/tiers.md](docs/tiers.md) | Tier definitions, per-tier role/variant tables, local model classification, fallback chains, variant policy, Ollama Cloud models |
| [docs/model-updates.md](docs/model-updates.md) | Model update and registry maintenance guidance |
| [docs/litellm.md](docs/litellm.md) | LiteLLM proxy gateway config, keys, env contract |
| [docs/meridian.md](docs/meridian.md) | Meridian proxy, SDK feature toggles, Sonnet context tier, OpenCode/Meridian context sync |
| [docs/voice.md](docs/voice.md) | Voice plugin, tier-aware STT/TTS, dependencies, model defaults, config locations |
| [docs/junie.md](docs/junie.md) | Junie model groups ↔ Oh My OpenCode sync, mapping rules, temperature overrides, deployment |
| [docs/dcp.md](docs/dcp.md) | Context compaction thresholds, OpenCode config paths |
| [docs/adding.md](docs/adding.md) | Adding a new tier, an MCP server, configure script, gate, or hash trigger |
| [docs/orchestration.md](docs/orchestration.md) | Three-layer architecture, script inventory, gates, dependency ordering, troubleshooting |
| [docs/install.md](docs/install.md) | Full installation, upgrade, and verification instructions |
| [docs/caddy.md](docs/caddy.md) | Caddy, LAN exposure, certificates, and Plannotator integration |
| [docs/pi.md](docs/pi.md) | Pi terminal coding agent, providers, MCP, ACP, and skills |
| [docs/opencode.md](docs/opencode.md) | OpenCode configuration, ACP, Tokenscope and tmux/zellij multiplexer integration |
| [docs/agentic-review.md](docs/agentic-review.md) | Agentic PR review GitHub Actions (OpenCode/Junie/Gemini/Copilot), labels, mentions, CI MCP, codegraph caching, free preset |
| [docs/cortex.md](docs/cortex.md) | Snowflake Cortex Code specialist, MCP, ACP, and skills |
| [docs/capability-matrix.md](docs/capability-matrix.md) | Per-tool providers, MCP, ACP, skills, presets, guidance, Meridian, and local fallback support |
| [docs/history.md](docs/history.md) | Retired historical documents, immutable snapshots and the live-work-queue boundary |
| [docs/chat-frontend.md](docs/chat-frontend.md) | Unified multi-provider chat frontend (Open WebUI, implemented) — reconciler, deployment wiring, maintenance guidance |
| [docs/hardware-acceptance.md](docs/hardware-acceptance.md) | Self-hosted runner threat model, GO/NO-GO checklist and the event-contract rule; nothing registered |
| [docs/gateway-recovery.md](docs/gateway-recovery.md) | Recovering the local AI stack from a stock terminal; rehearsal NOT RUN |
| [docs/web-chat-brief.md](docs/web-chat-brief.md) | Paste-ready brief for browser chat tools with no host or repository access |
| [docs/unmanaged-clients.md](docs/unmanaged-clients.md) | LiteLLM integration reference for Cursor, Gemini CLI, Claude Desktop Cowork, and VS Code Copilot |

---

For human-facing commands, package management, platform notes, and component-specific reference, see [README.md](README.md) and the linked `docs/` files above.
