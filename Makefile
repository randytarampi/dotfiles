.DEFAULT_GOAL := help

.PHONY: help litellm-diagnose worktree-ready
help: ## Show this help
	@awk 'BEGIN {FS = ":.*## "} /^[a-zA-Z0-9_-]+:.*## / {printf "  \033[36m%-20s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST) | sort

.PHONY: bootstrap-smoke
bootstrap-smoke: ## Run isolated Linux L0 deployment twice (no real HOME writes)
	@bash tests/bootstrap/smoke.sh

.PHONY: lint-tools
lint-tools: ## Install the pinned shellcheck, shfmt and actionlint binaries
	@bash scripts/install-lint-tools.sh

.PHONY: check-review-bundles lint lint-tools fix env drift migrate migrate-preview stamp-repo-guidance check-repo-guidance brewfile-sync brewfile-diff brewfile-cleanup categories diff dry-run deploy configure local-refresh doctor check-hashes check-ci-assets check-env-coverage check-cli-contract check-fleet-coverage check-pep604 check-categories check-slim-invariants check-model-drift check-templates check-templates-scripts check-mcp-parity check-plugin-consistency check-actionlint verify reset symlinks hooks-install test test-poison test-shell test-tier-registry caddy-setup caddy-deploy caddy-validate caddy-reload caddy-migrate opencode-start opencode-stop opencode-restart openwebui-start openwebui-stop openwebui-restart openwebui-backup openwebui-terminal-start openwebui-terminal-stop openwebui-terminal-restart openwebui-computer-start openwebui-computer-stop openwebui-computer-restart litellm-start litellm-stop litellm-restart openwebui-backup-timer-start openwebui-backup-timer-stop plannotator-restart meridian-restart ddns-restart caddy-restart ollama-env-restart omlx-restart services-restart skills-update codegraph clean-backups project-cleanup anchor-review-ref

anchor-review-ref: ## Refresh the main review dispatcher's trusted_ref from reachable origin/main
	@python3 scripts/anchor-review-ref.py $(if $(filter 1 true yes,$(DRY_RUN)),--dry-run,)

worktree-ready: ## Check or install Python tooling in an existing WORKTREE (INSTALL=1; DRY_RUN=1 previews)
	@test -n "$(WORKTREE)" || { echo "WORKTREE is required (existing dotfiles worktree path)"; exit 2; }
	@python3 scripts/verify-worktree-ready.py "$(WORKTREE)" $(if $(filter 1,$(INSTALL)),--install,) $(if $(filter 1,$(DRY_RUN)),--dry-run,) $(if $(EXPECTED_BASE),--expected-base "$(EXPECTED_BASE)",) $(if $(EXPECTED_BRANCH),--expected-branch "$(EXPECTED_BRANCH)",) $(if $(filter 1,$(ALLOW_DIRTY)),--allow-dirty,)

SHELL := /usr/bin/env bash
CHEZMOI ?= chezmoi
# Keep the executable separate from optional config arguments: HOME paths with
# spaces cannot be represented safely in a multi-word CHEZMOI variable.
CHEZMOI_CONFIG ?=
export CHEZMOI_CONFIG
# Expand the quoted *shell environment variable* at execution time, not a
# make-interpolated path: valid Windows path characters can include backticks.
CHEZMOI_CONFIG_ARG = $(if $(strip $(CHEZMOI_CONFIG)),--config "$$CHEZMOI_CONFIG")
CHEZMOI_SOURCE := $(CURDIR)
ENV_FILE ?= $(HOME)/.env
ENV_EXAMPLE ?= dot_dotfiles/shell/.env.example
LINT_TOOLS_DIR ?= $(HOME)/.local/share/dotfiles/tools
# One pinned toolchain for host, CI and every consumer: see
# scripts/lib/lint-tools.json and scripts/install-lint-tools.sh.
SHELLCHECK ?= $(shell if [ -x "$(LINT_TOOLS_DIR)/shellcheck" ]; then printf "%s" "$(LINT_TOOLS_DIR)/shellcheck"; elif command -v shellcheck >/dev/null 2>&1; then command -v shellcheck; fi)
SHFMT ?= $(shell if [ -x "$(LINT_TOOLS_DIR)/shfmt" ]; then printf "%s" "$(LINT_TOOLS_DIR)/shfmt"; elif command -v shfmt >/dev/null 2>&1; then command -v shfmt; elif command -v brew >/dev/null 2>&1 && [ -x "$$(brew --prefix)/bin/shfmt" ]; then printf "%s/bin/shfmt" "$$(brew --prefix)"; fi)
# Single formatter authority: fix and lint must resolve black identically.
# A PATH black of a different version silently reformatting source into a
# state that the Poetry-pinned lint then rejects is the regression this avoids.
POETRY_BLACK ?= poetry run black
define LOAD_ENV
set -a; [ -f "$(ENV_FILE)" ] && . "$(ENV_FILE)"; set +a
endef

lint: ## Run repository lint and syntax checks
	@echo "Checking for merge conflicts..."
	@git grep -n '^<<<<<<<' -- '*.*' 2>/dev/null && { echo "Merge conflict markers found!"; exit 1; } || true
	@echo "Checking for trailing whitespace (excluding Markdown hard breaks)..."
	@git grep -I -n '[[:space:]]$$' -- '*.*' ':(exclude,glob)**/*.md' 2>/dev/null && { echo "Trailing whitespace found!"; exit 1; } || true
	@echo "Checking for large files (> 500KB)..."
	@large_files=$$(find . -type f -not -path '*/.*' -not -path './node_modules/*' -not -path './.venv/*' -not -path './bin/*' -size +500k 2>/dev/null | while IFS= read -r f; do git check-ignore -q -- "$$f" 2>/dev/null || printf '%s\n' "$$f"; done); \
	if [ -n "$$large_files" ]; then \
		echo "Large files found (> 500KB, not gitignored):"; \
		echo "$$large_files"; \
		exit 1; \
	fi
	@echo "Running shellcheck..."
	@if [ -n "$(SHELLCHECK)" ]; then \
		"$(SHELLCHECK)" --severity=warning --exclude=SC1090,SC1091,SC2148 scripts/*.sh scripts/lib/*.sh dot_dotfiles/shell/*.sh; \
	else \
		echo "shellcheck not found. Install the pinned toolchain with 'make lint-tools'."; \
		exit 1; \
	fi
	@echo "Checking shell formatting with shfmt..."
	@if [ -n "$(SHFMT)" ]; then \
		"$(SHFMT)" -i 2 -d scripts/*.sh scripts/lib/*.sh dot_dotfiles/shell/*.sh; \
	else \
		echo "shfmt not found. Install the pinned toolchain with 'make lint-tools'."; \
		exit 1; \
	fi
	@echo "Checking JSON file syntax..."
	@for f in configs/mcp/*.json configs/mcp/templates/*.json configs/iterm2/*.json configs/junie/*.json configs/opencode/*.json dot_dotfiles/shell/*.json; do \
		if [ -f "$$f" ]; then \
			python3 -m json.tool "$$f" > /dev/null || exit 1; \
		fi; \
	done
	@echo "Checking YAML file syntax..."
	@poetry run python -c 'from pathlib import Path; import yaml; paths = list(Path(".").glob("*.yaml")) + list(Path(".").glob("*.yml")) + list(Path(".chezmoidata").glob("*.yaml")) + list(Path(".chezmoidata").glob("*.yml")); [yaml.safe_load(path.read_text()) for path in paths]'
	@echo "Checking Python syntax compiler-checks..."
	@for f in scripts/*.py scripts/lib/*.py; do [ -f "$$f" ] && python3 -m py_compile "$$f" >/dev/null || exit 1; done
	@echo "Checking PEP 604 type hint compatibility..."
	@python3 scripts/check-pep604.py
	@echo "Checking heredocs in .chezmoiscripts..."
	@python3 scripts/check-heredocs.py
	@echo "Checking Python formatting with black (dry-run)..."
	@$(POETRY_BLACK) --check --diff scripts/ scripts/lib/

fix: ## Format shell and Python files and normalize non-Markdown text files
	@if [ -n "$(SHFMT)" ]; then \
		"$(SHFMT)" -i 2 -w scripts/*.sh scripts/lib/*.sh dot_dotfiles/shell/*.sh; \
	else \
		echo "shfmt not found. Install it with 'brew install shfmt' or 'winget install mvdan.shfmt'."; \
		exit 1; \
	fi
	@echo "Formatting Python with the Poetry-pinned black..."
	@$(POETRY_BLACK) scripts/ scripts/lib/ || { \
		echo "Python formatting failed or the Poetry environment is unavailable."; \
		echo "Run 'poetry install --with test,tooling' and retry; Python formatting is not optional."; \
		exit 1; \
	}
	@chmod +x scripts/*.py
	@echo "Stripping trailing whitespaces and fixing EOF newlines..."
	@python3 -c 'exec("import sys, glob, os\n" \
	"for ext in [\"*.py\", \"*.sh\", \"*.json\", \"*.tmpl\", \"*.yml\", \"*.yaml\"]:\n" \
	"    for root, dirs, files in os.walk(\".\"):\n" \
	"        if \"node_modules\" in root or \".git\" in root or \".venv\" in root: continue\n" \
	"        for f in glob.glob(os.path.join(root, ext)):\n" \
	"            if not os.path.isfile(f): continue\n" \
	"            try:\n" \
	"                with open(f, \"rb\") as file: content = file.read()\n" \
	"                lines = content.splitlines()\n" \
	"                new_lines = [line.rstrip() for line in lines]\n" \
	"                new_content = b\"\\n\".join(new_lines)\n" \
	"                if new_content and not new_content.endswith(b\"\\n\"): new_content += b\"\\n\"\n" \
	"                if new_content != content:\n" \
	"                    with open(f, \"wb\") as file: file.write(new_content)\n" \
	"                    print(\"Fixed \" + f)\n" \
	"            except Exception: pass\n")'

env: ## Load ~/.env for this make recipe only
	@$(LOAD_ENV); echo "Loaded $(ENV_FILE) for this make recipe only."

drift: ## Check ~/.env drift against .env.example (read-only)
	@python3 scripts/sync-env.py --example "$(ENV_EXAMPLE)" --env "$(ENV_FILE)" --check

stamp-repo-guidance: ## Stamp shared guidance into REPO_PATH/AGENTS.md
	@test -n "$(REPO_PATH)" || { echo "REPO_PATH is required"; exit 2; }
	@python3 scripts/configure-agent-guidance.py --repo "$(REPO_PATH)"

check-repo-guidance: ## Check shared guidance drift in REPO_PATH/AGENTS.md
	@test -n "$(REPO_PATH)" || { echo "REPO_PATH is required"; exit 2; }
	@python3 scripts/configure-agent-guidance.py --repo "$(REPO_PATH)" --check

migrate-preview: ## Preview deprecated DOTFILES_RUN_* gate migration without writing
	@python3 scripts/migrate-env-gates.py --env "$(ENV_FILE)" --dry-run

migrate: ## Apply deprecated DOTFILES_RUN_* gate migration in ~/.env, then sync new keys
	@python3 scripts/migrate-env-gates.py --env "$(ENV_FILE)" --apply
	@python3 scripts/sync-env.py --example "$(ENV_EXAMPLE)" --env "$(ENV_FILE)" --sync

brewfile-sync: ## Synchronize Brewfile and Wingetfile package manifests
	@python3 scripts/sync-brewfiles.py

brewfile-diff: ## Show package manifest differences
	@python3 scripts/sync-brewfiles.py --diff

brewfile-cleanup: ## Remove stale package manifest entries
	@python3 scripts/cleanup-brewfiles.py

clean-backups: ## Remove stale .bak files from ~/.config/opencode/
	@echo "Removing backup files from ~/.config/opencode/..."
	@rm -f ~/.config/opencode/*.bak

project-cleanup: ## Remove configure-project.py generated artifacts from a project (run from project root, or set PROJECT_ROOT)
	@python3 scripts/cleanup-project.py --workspace-root "$(PROJECT_ROOT)" $(if $(filter 1,$(FORCE)),--force) $(if $(filter 1,$(DRY_RUN)),--dry-run)
	@echo "Done."

categories: ## Show per-machine category state and toggle overrides
	@python3 scripts/show-categories.py

diff: ## Show pending chezmoi changes
	@$(LOAD_ENV); $(CHEZMOI) $(CHEZMOI_CONFIG_ARG) --source "$(CHEZMOI_SOURCE)" diff

dry-run: ## Preview chezmoi changes without applying them
	@$(LOAD_ENV); $(CHEZMOI) $(CHEZMOI_CONFIG_ARG) --source "$(CHEZMOI_SOURCE)" apply --dry-run --force

deploy: ## Apply dotfiles and run all configuration scripts
	@$(LOAD_ENV); $(CHEZMOI) $(CHEZMOI_CONFIG_ARG) --source "$(CHEZMOI_SOURCE)" apply --force
	@$(LOAD_ENV); bash scripts/configure-all.sh
	@python3 -c "import sys; sys.path.insert(0,'scripts/lib'); from model_stamp import notice_message; message = notice_message(); print(message) if message else None"

configure: ## Run all AI tool configure scripts (without chezmoi apply)
	@$(LOAD_ENV); bash scripts/configure-all.sh

local-refresh: ## Probe local capabilities and media routes, then regenerate local consumers
	@$(LOAD_ENV); python3 scripts/verify-local-capabilities.py --all --apply
	@$(LOAD_ENV); python3 scripts/detect-media.py qualify --allow-empty
	@$(LOAD_ENV); bash scripts/configure-all.sh --skip secrets,npm-packages,aws,mcps,cortex,codex,agent-guidance,codegraph,codegraph-indexes,ollama-daemon,skills,caddy,ddns,paseo-web,cleanup,meridian,context-mode,openwebui

doctor: ## Read-only drift checks: verify generated configs exist
	@$(LOAD_ENV); python3 scripts/verify-config.py

check-hashes: ## Verify hash trigger coverage in run_onchange scripts
	@python3 scripts/check-hashes.py

check-ci-assets: ## Verify CI/local-only asset hashes
	@python3 scripts/verify-ci-assets.py

check-review-bundles: ## Check review profile parity and canonical references
	@python3 scripts/generate-review-bundles.py --check

update-ci-assets: ## Regenerate configs/review/assets-manifest.json after editing CI/local-only assets
	@python3 -c "import json, hashlib; from pathlib import Path; root = Path('.'); assets = ['configs/review/compact-engineering-prompt.md', 'configs/review/code-review-prompt.md', '.github/skills/code-review/SKILL.md', 'scripts/run-local-review.sh', 'scripts/ci-codegraph.sh', 'scripts/verify-ci-assets.py', 'configs/opencode/ci/opencode.json', 'scripts/onboard-agentic-review.py']; manifest = {'assets': {a: hashlib.sha256((root / a).read_bytes()).hexdigest() for a in assets}}; Path('configs/review/assets-manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')"
	@python3 scripts/verify-ci-assets.py

check-env-coverage: ## Verify DOTFILES_* env vars are documented in .env.example
	@python3 scripts/check-env-coverage.py

check-cli-contract: ## Verify CLI interfaces match the capability manifest
	@python3 scripts/check-cli-contract.py

check-fleet-coverage: ## Verify fleet telemetry and guidance coverage
	@python3 scripts/check-fleet-coverage.py

check-pep604: ## Check for PEP 604 type hints without future annotations import
	@python3 scripts/check-pep604.py

check-categories: ## Verify Brewfile/wingetfile category registries are in sync
	@python3 scripts/check-categories.py

check-slim-invariants: ## Verify oh-my-opencode-slim fallback arrays have no dupes
	@python3 scripts/verify-slim-invariants.py
	@python3 scripts/verify-tier-docs.py

check-model-drift: ## Check deployed model configs against live catalogs
	@$(LOAD_ENV); python3 scripts/check-model-drift.py

check-templates: ## Render JSON chezmoi templates and validate output (catches Go template errors that lint misses)
	@echo "Rendering and validating JSON templates..."
	@set -e; \
	for tmpl in configs/iterm2/Default.json.tmpl dot_config/plannotator/config.json.tmpl; do \
		if [ -f "$$tmpl" ]; then \
			echo "  Rendering $$tmpl..."; \
			rendered=$$(cat "$$tmpl" | $(CHEZMOI) execute-template 2>&1) || { \
				echo "ERROR: $$tmpl failed to render:"; \
				echo "$$rendered"; \
				exit 1; \
			}; \
			if [ -z "$$rendered" ]; then \
				echo "ERROR: $$tmpl rendered to empty output"; \
				exit 1; \
			fi; \
			echo "$$rendered" | python3 -m json.tool > /dev/null || { \
				echo "ERROR: $$tmpl rendered invalid JSON"; \
				exit 1; \
			}; \
		fi; \
	done

check-templates-scripts: ## Render and lint all run_onchange shell templates
	@if [ -n "$(SHFMT)" ]; then \
		set -e; tmpdir="$$(mktemp -d)"; trap 'rm -rf "$$tmpdir"' EXIT; \
		for tmpl in .chezmoiscripts/run_onchange_*.sh.tmpl; do \
			out="$$tmpdir/$$(basename "$$tmpl" .tmpl)"; \
			$(CHEZMOI) execute-template --source "$(CURDIR)" < "$$tmpl" > "$$out"; \
			bash -n "$$out"; "$(SHELLCHECK)" --severity=error -s bash "$$out"; "$(SHFMT)" -i 2 -d "$$out"; \
		done; \
	else \
		echo "shfmt not found. Install the pinned toolchain with 'make lint-tools'."; \
		exit 1; \
	fi

check-mcp-parity: ## Verify MCP registry templates and config files are in parity
	@python3 scripts/check-mcp-parity.py

check-docs-drift: ## Check documentation reachability and link validity from AGENTS.md/README.md
	@python3 scripts/check-docs-drift.py --strict

receipt-validate: ## Validate a host acceptance receipt and require execution provenance
	@test -n "$(RECEIPT)" || { echo "RECEIPT=<path to receipt JSON> is required"; exit 2; }
	@python3 scripts/collect-bootstrap-acceptance.py --validate "$(RECEIPT)" \
		$(if $(SOURCE_SHA),--source-sha "$(SOURCE_SHA)",) --require-driver

check-plugin-consistency: ## Verify plugin arrays match between install script and config generator
	@python3 scripts/check-plugin-consistency.py

verify-iterm2: ## Verify iTerm2 config integrity (JSON, template, paths, writability)
	@python3 scripts/verify-iterm2.py

verify: lint drift check-hashes check-ci-assets check-review-bundles check-env-coverage check-cli-contract check-fleet-coverage check-pep604 check-categories check-slim-invariants check-model-drift check-templates check-templates-scripts check-mcp-parity check-docs-drift check-plugin-consistency verify-iterm2 check-actionlint test-tier-registry test test-shell doctor dry-run ## Full verification suite
	@echo "All checks passed."

.PHONY: ci-verify
ci-verify: lint drift doctor check-hashes check-ci-assets check-review-bundles check-env-coverage check-cli-contract check-fleet-coverage check-pep604 check-categories check-slim-invariants check-templates check-templates-scripts check-mcp-parity check-docs-drift check-plugin-consistency verify-iterm2 check-actionlint ## Run CI verification checks
	@echo "CI verification complete."

reset: ## Clear chezmoi script state (forces re-run of all scripts on next deploy)
	@$(CHEZMOI) state delete-bucket --bucket scriptState
	@echo "Script state cleared. Run 'make deploy' to re-run all scripts."

symlinks: ## Create symlinks for repository scripts
	@bash scripts/setup-bin-symlinks.sh "$(CURDIR)/scripts"

hooks-install: ## Install the staged commit checks (opt-in; idempotent)
	@command -v pre-commit >/dev/null 2>&1 || { echo "pre-commit not installed. Install it with 'brew install pre-commit' or 'pipx install pre-commit'."; exit 1; }
	@if [ -n "$$(git config --get core.hooksPath)" ]; then \
		echo "core.hooksPath is set to '$$(git config --get core.hooksPath)' — installing there."; \
	fi
	@pre-commit install
	@echo "Staged commit checks installed. Whole-tree formatting stays 'make fix'; full acceptance stays 'make verify'."

test: ## Run the Python test suite
	@PYTHONPATH=scripts/lib poetry run python -m pytest scripts/lib/tests/ -q
	@if compgen -G '.coverage.*' > /dev/null; then poetry run coverage combine; fi
	@poetry run coverage report
	@poetry run coverage lcov

# Deliberately hostile ambient values: proxy mode, OAuth opt-in, every client
# gate and scoped keys set to values no test may depend on. A failure under
# this environment is ambient leakage, not a product defect.
POISON_ENV = DOTFILES_USE_LITELLM_PROXY=1 DOTFILES_LITELLM_OAUTH_PROVIDERS=1 \
	DOTFILES_RUN_LITELLM_SETUP=1 DOTFILES_RUN_OPENCODE_SETUP=1 DOTFILES_RUN_PI_SETUP=1 \
	DOTFILES_RUN_JUNIE_CLI_SETUP=1 DOTFILES_BREWFILE_IGNORE=poison-pkg \
	LITELLM_OPENCODE_KEY=poison-opencode LITELLM_PI_KEY=poison-pi LITELLM_JUNIE_KEY=poison-junie

test-poison: ## Run the Python suite under a poisoned ambient environment (ambient-leak guard)
	@env $(POISON_ENV) PYTHONPATH=scripts/lib poetry run python -m pytest scripts/lib/tests/ -q

test-shell: ## Run the hermetic Bash test suite (reported separately from Python coverage)
	@bats scripts/lib/tests/shell/

test-tier-registry: ## Run tier registry unit tests
	@PYTHONPATH=scripts/lib poetry run python -m pytest scripts/lib/tests/test_tier_registry.py -q --cov-fail-under=0

qlty-check: ## Run Qlty's changed-file analysis locally (requires initialized CLI)
	@command -v qlty >/dev/null 2>&1 || { echo "qlty not installed; see https://docs.qlty.sh/cli/quickstart"; exit 1; }
	@qlty check

qlty-smells: ## Report Qlty smells on the whole repository (advisory baseline)
	@command -v qlty >/dev/null 2>&1 || { echo "qlty not installed; see https://docs.qlty.sh/cli/quickstart"; exit 1; }
	@qlty smells --all

# Qlty is opt-in while CLI plugins, local/hosted parity and Windows installation
# are qualified. Do not add these to make verify or mandatory pre-commit yet.

check-actionlint: ## Lint all GitHub Actions workflows
	@command -v actionlint >/dev/null 2>&1 || { echo "actionlint not installed (brew install actionlint)"; exit 1; }
	@actionlint .github/workflows/*.yml

caddy-migrate: ## One-time: decommission existing dedicated-user acme/ddns setup
	@bash scripts/migrate-acme-ddns.sh

# This target alone supplies the internal retry-context marker to the template.
caddy-setup: ## Retry privileged Caddy setup after an unattended chezmoi skip (interactive sudo)
	@$(LOAD_ENV); set -eu; if [ "$${DOTFILES_RUN_CADDY_SETUP:-0}" != "1" ]; then printf 'Caddy setup gate is off — skipping retry.\n'; exit 0; fi; \
		if [ "$(DRY_RUN)" = "1" ]; then printf 'Would render and run the explicit Caddy setup retry.\n'; exit 0; fi; \
		tmp="$$(mktemp "$${TMPDIR:-/tmp}/dotfiles-caddy-setup.XXXXXX")"; trap 'rm -f "$$tmp"' EXIT; \
		$(CHEZMOI) --source "$(CHEZMOI_SOURCE)" execute-template < .chezmoiscripts/run_onchange_24-install-caddy.sh.tmpl > "$$tmp"; \
		bash -n "$$tmp"; chmod 700 "$$tmp"; CADDY_EXPLICIT_RETRY=1 "$$tmp"

caddy-deploy: ## Generate Caddyfile and restart Caddy (root LaunchDaemon)
	@$(LOAD_ENV); python3 scripts/configure-caddy.py
	@rm -f "$(HOME)/Library/Application Support/Caddy/autosave.json" 2>/dev/null || true
	@sudo launchctl bootout system/com.caddy.proxy 2>/dev/null || true
	@sleep 2
	@sudo launchctl bootstrap system /Library/LaunchDaemons/com.caddy.proxy.plist

caddy-validate: ## Validate Caddyfile syntax (unprivileged; root PKI reported UNKNOWN)
	@. scripts/lib/service_result.sh; \
	if ! command -v caddy >/dev/null 2>&1; then svc_failed "caddy is not installed; cannot validate"; exit 1; fi; \
	if ! command -v brew >/dev/null 2>&1; then svc_failed "brew is required to locate the managed Caddyfile"; exit 1; fi; \
	prefix="$$(brew --prefix)" || { svc_failed "brew --prefix failed; cannot locate the managed Caddyfile"; exit 1; }; \
	if [ -z "$$prefix" ]; then svc_failed "brew returned an empty prefix; cannot locate the managed Caddyfile"; exit 1; fi; \
	config="$$prefix/etc/caddy/Caddyfile"; \
	if [ ! -f "$$config" ]; then svc_failed "no managed Caddyfile at $$config"; exit 1; fi; \
	out="$$(caddy validate --config "$$config" 2>&1)"; rc=$$?; \
	if [ "$$rc" -eq 0 ]; then svc_applied "Caddyfile validation passed"; exit 0; fi; \
	if [ -n "$$out" ]; then printf '%s\n' "$$out" >&2; fi; \
	if printf '%s' "$$out" | grep -q 'loading intermediate cert:' && \
	   printf '%s' "$$out" | grep -qE 'pki/authorities/[^[:space:]]*/intermediate\.crt: permission denied' && \
	   caddy adapt --config "$$config" >/dev/null 2>&1; then \
		svc_unknown "Caddyfile adapted, but local PKI cannot be read by this user; full validation remains unproven -- see #355"; exit 1; fi; \
	svc_failed "Caddyfile validation failed ($$config)"; exit 1

caddy-reload: ## Hot-reload Caddy config
	@. scripts/lib/service_result.sh; \
	if ! command -v brew >/dev/null 2>&1; then svc_failed "brew is required to locate caddy"; exit 1; fi; \
	prefix="$$(brew --prefix)" || { svc_failed "brew --prefix failed; cannot locate managed Caddy"; exit 1; }; \
	if [ -z "$$prefix" ]; then svc_failed "brew returned an empty prefix; cannot locate managed Caddy"; exit 1; fi; \
	bin="$$prefix/bin/caddy"; config="$$prefix/etc/caddy/Caddyfile"; \
	if [ ! -x "$$bin" ]; then svc_failed "caddy is not installed at $$bin"; exit 1; fi; \
	if [ ! -f "$$config" ]; then svc_failed "no managed Caddyfile at $$config"; exit 1; fi; \
	if "$$bin" reload --force --config "$$config" 2>&1; then svc_applied "Caddy reloaded"; \
	else svc_failed "Caddy reload failed (loopback admin API unreachable or configuration invalid; use sudo $${bin} reload --force --config $${config} manually only if the endpoint is protected)"; exit 1; fi

caddy-restart: ## Restart Caddy service (system-level)
	@. scripts/lib/service_result.sh; \
	if [ "$$(uname)" = "Darwin" ]; then \
		unit="system/com.caddy.proxy"; plist="/Library/LaunchDaemons/com.caddy.proxy.plist"; \
		if [ ! -f "$$plist" ]; then svc_skip "no managed Caddy LaunchDaemon at $$plist"; exit 0; fi; \
		sudo launchctl bootout "$$unit" 2>/dev/null || true; sleep 2; \
		if sudo launchctl bootstrap system "$$plist" 2>/dev/null && launchctl print "$$unit" >/dev/null 2>&1; then \
			svc_applied "Caddy LaunchDaemon"; \
		else svc_failed "Caddy LaunchDaemon failed to reload ($$unit)"; exit 1; fi; \
	elif [ "$$(uname)" = "Linux" ]; then \
		if ! systemctl list-unit-files 2>/dev/null | grep -q '^caddy'; then svc_skip "caddy.service is not installed"; exit 0; fi; \
		if sudo systemctl restart caddy 2>/dev/null; then svc_applied "caddy.service"; \
		else svc_failed "caddy.service restart failed"; exit 1; fi; \
	else svc_skip "Caddy is unsupported on this platform"; fi

# ─── Service management ───────────────────────────────────────────────────────
# OpenCode Web does not pick up config changes automatically — restart is
# required after any config regeneration (opencode.json, oh-my-opencode-slim.json,
# acp-agents.json, etc.).

opencode-start: ## Start OpenCode Web service
	@$(LOAD_ENV); . scripts/lib/service_result.sh; \
	if [ "$$(uname)" = "Darwin" ]; then \
		. scripts/lib/opencode_service.sh; \
		opencode_service_start "gui/$$(id -u)" "$$HOME/Library/LaunchAgents/com.opencode.web.plist" \
			|| { svc_failed "OpenCode Web LaunchAgent did not become ready"; exit 1; }; \
		svc_healthy "OpenCode Web (/api/info)"; \
	elif [ "$$(uname)" = "Linux" ]; then \
		if ! svc_user_systemd_available; then svc_skip "no user systemd session"; \
		elif ! systemctl --user cat opencode-web >/dev/null 2>&1; then svc_skip "opencode-web unit is not installed"; \
		elif systemctl --user start opencode-web 2>/dev/null && systemctl --user is-active --quiet opencode-web; then \
			svc_applied "opencode-web"; \
		else svc_failed "opencode-web did not start"; exit 1; fi; \
	else svc_skip "OpenCode Web is unsupported on this platform"; fi

opencode-stop: ## Stop OpenCode Web service
	@. scripts/lib/service_result.sh; \
	if [ "$$(uname)" = "Darwin" ]; then \
		. scripts/lib/opencode_service.sh; opencode_service_stop "gui/$$(id -u)"; \
		svc_applied "OpenCode Web LaunchAgent unloaded"; \
	elif [ "$$(uname)" = "Linux" ]; then \
		if ! svc_user_systemd_available; then svc_skip "no user systemd session"; \
		elif ! systemctl --user cat opencode-web >/dev/null 2>&1; then svc_skip "opencode-web unit is not installed"; \
		elif systemctl --user stop opencode-web 2>/dev/null; then svc_applied "opencode-web stopped"; \
		else svc_failed "opencode-web stop failed"; exit 1; fi; \
	else svc_skip "OpenCode Web is unsupported on this platform"; fi

opencode-restart: opencode-stop opencode-start ## Restart OpenCode Web service
	@# Each prerequisite reports SKIPPED, APPLIED, HEALTHY or FAILED; do not claim restart after a skip.

openwebui-start: ## Start Open WebUI service
	@echo "Starting Open WebUI..."
	@$(LOAD_ENV); if [ "$${DOTFILES_RUN_OPENWEBUI_SETUP:-0}" != "1" ]; then echo "Open WebUI gate is off — skipping"; exit 0; fi; \
	if [ "$$(uname)" = "Darwin" ]; then \
		. scripts/lib/openwebui_service.sh && openwebui_service_start; \
	elif [ "$$(uname)" = "Linux" ]; then \
		systemctl --user enable --now open-webui.service 2>/dev/null || echo "systemd user session unavailable — skipping"; \
	else \
		echo "Open WebUI service is unsupported on this platform — skipping"; \
	fi

openwebui-stop: ## Stop Open WebUI service
	@echo "Stopping Open WebUI..."
	@. scripts/lib/service_result.sh; \
	if [ "$$(uname)" = "Darwin" ]; then . scripts/lib/openwebui_service.sh && openwebui_service_stop && svc_applied "Open WebUI stopped"; \
	elif [ "$$(uname)" = "Linux" ]; then \
		if ! svc_user_systemd_available; then svc_skip "no user systemd session"; \
		elif ! systemctl --user cat open-webui.service >/dev/null 2>&1; then svc_skip "open-webui.service is not installed"; \
		elif systemctl --user stop open-webui.service 2>/dev/null; then svc_applied "open-webui stopped"; \
		else svc_failed "open-webui stop failed"; exit 1; fi; \
	else svc_skip "Open WebUI is unsupported on this platform"; fi

openwebui-stt: ## Qualify the local Open WebUI STT route (owner action; probes inference)
	@$(LOAD_ENV); python3 scripts/configure-openwebui.py --probe-stt
openwebui-tts: ## Qualify the local Open WebUI TTS route (owner action; probes inference)
	@$(LOAD_ENV); python3 scripts/configure-openwebui.py --probe-tts

openwebui-restart: ## Restart Open WebUI service
	@$(LOAD_ENV); if [ "$${DOTFILES_RUN_OPENWEBUI_SETUP:-0}" != "1" ]; then echo "Open WebUI gate is off — skipping"; exit 0; fi; \
	if [ "$$(uname)" = "Darwin" ]; then \
		. scripts/lib/openwebui_service.sh && openwebui_service_restart && echo "Open WebUI restarted."; \
	elif [ "$$(uname)" = "Linux" ]; then \
		systemctl --user restart open-webui.service 2>/dev/null || echo "systemd user session unavailable — skipping"; \
	else \
		echo "Open WebUI service is unsupported on this platform — skipping"; \
	fi

openwebui-terminal-start: ## Start the gated localhost-only Open Terminal service
	@$(LOAD_ENV); if [ "$${DOTFILES_RUN_OPENWEBUI_SETUP:-0}" != "1" ] || [ "$${DOTFILES_RUN_OPENWEBUI_TERMINAL_SETUP:-0}" != "1" ]; then echo "Open Terminal gates are off — skipping"; exit 0; fi; \
	if [ "$$(uname)" = "Darwin" ]; then . scripts/lib/openwebui_service.sh && openwebui_terminal_service_start; fi

openwebui-terminal-stop: ## Stop the Open Terminal service
	@if [ "$$(uname)" = "Darwin" ]; then . scripts/lib/openwebui_service.sh && openwebui_terminal_service_stop; fi

openwebui-terminal-restart: openwebui-terminal-stop openwebui-terminal-start ## Restart Open Terminal

openwebui-computer-start: ## Start the gated localhost-only cptr service
	@$(LOAD_ENV); if [ "$${DOTFILES_RUN_OPENWEBUI_SETUP:-0}" != "1" ] || [ "$${DOTFILES_RUN_OPENWEBUI_COMPUTER_SETUP:-0}" != "1" ]; then echo "Open WebUI Computer gates are off — skipping"; exit 0; fi; \
	if [ "$$(uname)" = "Darwin" ]; then . scripts/lib/openwebui_service.sh && openwebui_computer_service_start; fi

openwebui-computer-stop: ## Stop the cptr service
	@if [ "$$(uname)" = "Darwin" ]; then . scripts/lib/openwebui_service.sh && openwebui_computer_service_stop; fi

openwebui-computer-restart: openwebui-computer-stop openwebui-computer-start ## Restart cptr

# LiteLLM is an independent loopback gateway. It does participate in
# services-restart, so restarting "all services" interrupts every client that
# routes through it — restart it deliberately, not as a side effect.
litellm-start: ## Start LiteLLM gateway
	@$(LOAD_ENV); if [ "$${DOTFILES_RUN_LITELLM_SETUP:-0}" != "1" ]; then echo "LiteLLM gate is off — skipping"; exit 0; fi; \
	if [ "$$(uname)" = "Darwin" ]; then . scripts/lib/litellm_service.sh && litellm_service_start; elif [ "$$(uname)" = "Linux" ]; then systemctl --user start litellm.service 2>/dev/null || echo "systemd user session unavailable — skipping"; fi

litellm-stop: ## Stop LiteLLM gateway
	@. scripts/lib/service_result.sh; \
	if [ "$$(uname)" = "Darwin" ]; then . scripts/lib/litellm_service.sh && litellm_service_stop && svc_applied "LiteLLM gateway stopped"; \
	elif [ "$$(uname)" = "Linux" ]; then \
		if ! svc_user_systemd_available; then svc_skip "no user systemd session"; \
		elif ! systemctl --user cat litellm.service >/dev/null 2>&1; then svc_skip "litellm.service is not installed"; \
		elif systemctl --user stop litellm.service 2>/dev/null; then svc_applied "litellm stopped"; \
		else svc_failed "litellm stop failed"; exit 1; fi; \
	else svc_skip "LiteLLM gateway is unsupported on this platform"; fi

litellm-restart: litellm-stop litellm-start ## Restart LiteLLM gateway

litellm-diagnose: ## Diagnose LiteLLM health and authentication state
	@$(LOAD_ENV); python3 scripts/litellm-diagnose.py

openwebui-backup-timer-start: ## Start the gated Open WebUI backup timer
	@$(LOAD_ENV); if [ "$${DOTFILES_RUN_OPENWEBUI_SETUP:-0}" != "1" ] || [ "$${DOTFILES_RUN_OPENWEBUI_BACKUP_SETUP:-0}" != "1" ]; then echo "Open WebUI backup timer gates are off — skipping"; exit 0; fi; \
	if [ "$$(uname)" != "Darwin" ]; then echo "Open WebUI backup timer is macOS-only — skipping"; exit 0; fi; \
	domain="gui/$$(id -u)"; label="com.dotfiles.openwebui.backup"; \
	timer_ok=0; \
	for attempt in 1 2 3; do \
		launchctl bootout "$$domain/$$label" 2>/dev/null || true; sleep 1; \
		if launchctl bootstrap "$$domain" ~/Library/LaunchAgents/com.dotfiles.openwebui.backup.plist 2>/dev/null && launchctl print "$$domain/$$label" >/dev/null 2>&1; then timer_ok=1; break; fi; \
	done; \
	[ "$$timer_ok" = "1" ] || { echo "Backup timer failed to load after 3 attempts" >&2; exit 1; }

openwebui-backup-timer-stop: ## Stop the Open WebUI backup timer
	@if [ "$$(uname)" != "Darwin" ]; then echo "Open WebUI backup timer is macOS-only — skipping"; exit 0; fi; \
	launchctl bootout "gui/$$(id -u)/com.dotfiles.openwebui.backup" 2>/dev/null || true

openwebui-backup: ## Snapshot Open WebUI data and retain the five newest backups
	@$(LOAD_ENV); if [ "$${DOTFILES_RUN_OPENWEBUI_SETUP:-0}" != "1" ]; then echo "Open WebUI gate is off — skipping backup"; exit 0; fi; \
	set -e -o pipefail; umask 077; backup_dir="$$HOME/.local/share/openwebui/backups"; data_dir="$$HOME/.local/share/openwebui/data"; \
	mkdir -p "$$backup_dir"; chmod 700 "$$backup_dir"; stage="$$(mktemp -d "$$backup_dir/.stage.XXXXXX")"; \
	trap 'rm -rf "$$stage"' EXIT; mkdir -p "$$stage/data"; \
	tar -cf - -C "$$HOME/.local/share/openwebui" --exclude='data/webui.db' --exclude='data/webui.db-wal' --exclude='data/webui.db-shm' data | tar -xf - -C "$$stage"; \
	if [ -f "$$data_dir/webui.db" ]; then command -v sqlite3 >/dev/null 2>&1 || { echo "sqlite3 is required for a live-safe Open WebUI backup" >&2; exit 1; }; sqlite3 "$$data_dir/webui.db" ".backup '$$stage/data/webui.db'"; fi; \
	archive="$$backup_dir/$$(date +%Y%m%d-%H%M%S).tar.gz"; tar -czf "$$archive" -C "$$stage" data; \
	for old in $$(ls -1t "$$backup_dir"/*.tar.gz 2>/dev/null | tail -n +6); do rm -f "$$old"; done; \
	echo "Open WebUI backup written: $$archive (manual integrity check: sqlite3 <extracted>/data/webui.db 'PRAGMA integrity_check;')"

meridian-restart: ## Restart Meridian proxy service
	@. scripts/lib/service_result.sh; \
	if [ "$$(uname)" = "Darwin" ]; then \
		unit="gui/$$(id -u)/com.meridian.proxy"; plist="$$HOME/Library/LaunchAgents/com.meridian.proxy.plist"; \
		launchctl bootout "$$unit" 2>/dev/null || true; sleep 1; \
		if launchctl bootstrap "gui/$$(id -u)" "$$plist" 2>/dev/null && launchctl print "$$unit" >/dev/null 2>&1; then \
			svc_applied "Meridian proxy"; \
		else svc_failed "Meridian proxy failed to reload ($$unit)"; exit 1; fi; \
	elif [ "$$(uname)" = "Linux" ]; then \
		if ! svc_user_systemd_available; then svc_skip "no user systemd session"; \
		elif ! systemctl --user cat meridian-proxy >/dev/null 2>&1; then svc_skip "meridian-proxy unit is not installed"; \
		elif systemctl --user restart meridian-proxy 2>/dev/null; then svc_applied "meridian-proxy"; \
		else svc_failed "meridian-proxy restart failed"; exit 1; fi; \
	else svc_skip "Meridian proxy is unsupported on this platform"; fi

ddns-restart: ## Restart all ddns-route53 services
	@. scripts/lib/service_result.sh; \
	if [ "$$(uname)" = "Darwin" ]; then \
		found=0; failed=0; \
		for plist in "$$HOME"/Library/LaunchAgents/com.crazymax.ddns-route53.*.plist; do \
			[ -f "$$plist" ] || continue; found=1; \
			label=$$(basename "$$plist" .plist); unit="gui/$$(id -u)/$$label"; \
			launchctl bootout "$$unit" 2>/dev/null || true; sleep 1; \
			if launchctl bootstrap "gui/$$(id -u)" "$$plist" 2>/dev/null && launchctl print "$$unit" >/dev/null 2>&1; then \
				svc_applied "$$label"; \
			else svc_failed "$$label failed to reload"; failed=1; fi; \
		done; \
		if [ "$$found" = "0" ]; then svc_skip "no ddns-route53 LaunchAgents installed"; fi; \
		[ "$$failed" = "0" ] || exit 1; \
	elif [ "$$(uname)" = "Linux" ]; then \
		if ! svc_user_systemd_available; then svc_skip "no user systemd session"; \
		elif ! systemctl --user list-unit-files 'ddns-route53-*' --no-legend 2>/dev/null | grep -q '^ddns-route53-'; then svc_skip "no ddns-route53 units installed"; \
		elif systemctl --user restart 'ddns-route53-*' 2>/dev/null; then svc_applied "ddns-route53 services"; \
		else svc_failed "ddns-route53 restart failed"; exit 1; fi; \
	else svc_skip "ddns-route53 restart is unsupported on this platform"; fi

ollama-env-restart: ## Re-apply Ollama daemon environment variables
	@. scripts/lib/service_result.sh; \
	if [ "$$(uname)" = "Darwin" ]; then \
		unit="gui/$$(id -u)/com.dotfiles.ollama-env"; \
		if ! launchctl print "$$unit" >/dev/null 2>&1; then svc_skip "$$unit is not loaded"; \
		elif launchctl kickstart -k "$$unit" 2>/dev/null; then svc_applied "Ollama daemon environment re-applied"; \
		else svc_failed "Ollama daemon environment re-apply failed"; exit 1; fi; \
	elif [ "$$(uname)" = "Linux" ]; then \
		if systemctl list-unit-files 2>/dev/null | grep -q ollama.service; then \
			sudo systemctl restart ollama 2>/dev/null || { svc_failed "system ollama restart failed (sudo denied or unit error)"; exit 1; }; \
			svc_applied "system ollama"; \
		elif systemctl --user list-unit-files 2>/dev/null | grep -q ollama.service; then \
			systemctl --user restart ollama 2>/dev/null || { svc_failed "user ollama restart failed"; exit 1; }; \
			svc_applied "user ollama"; \
		else svc_skip "ollama.service is not installed"; fi; \
	else svc_skip "Ollama environment re-apply is unsupported on this platform"; fi

omlx-restart: ## Restart the oMLX Homebrew service
	@if brew services list 2>/dev/null | grep -qE '^omlx[[:space:]]'; then \
		brew services restart omlx; \
	else \
		echo "omlx not installed or not a brew service — skipping"; \
	fi

# Plannotator uses a fixed port (19432 for portal, 19433 for paste backend).
# Multiple OpenCode sessions can conflict on the same port. This target
# clears the paste backend port so a fresh session can bind.
plannotator-restart: ## Restart Plannotator paste service
	@. scripts/lib/service_result.sh; \
	if [ "$$(uname)" = "Darwin" ]; then \
		unit="gui/$$(id -u)/com.plannotator.paste"; plist="$$HOME/Library/LaunchAgents/com.plannotator.paste.plist"; \
		if [ ! -f "$$plist" ]; then svc_skip "no managed Plannotator paste LaunchAgent at $$plist"; \
		else \
			launchctl bootout "$$unit" 2>/dev/null || true; \
			freed=0; \
			for i in 1 2 3 4 5; do \
				if ! lsof -ti:19433 >/dev/null 2>&1; then freed=1; break; fi; \
				sleep 1; \
			done; \
			if [ "$$freed" != "1" ]; then \
				holder=$$(lsof -nP -iTCP:19433 -sTCP:LISTEN 2>/dev/null | awk 'NR==2 {print $$1" (pid "$$2")"}'); \
				svc_failed "port 19433 is still held by $${holder:-an unidentified process}; refusing to kill a process the service manager does not own"; exit 1; \
			fi; \
			if launchctl bootstrap "gui/$$(id -u)" "$$plist" 2>/dev/null && launchctl print "$$unit" >/dev/null 2>&1; then \
				svc_applied "Plannotator paste service"; \
			else svc_failed "Plannotator paste service failed to reload ($$unit)"; exit 1; fi; \
		fi; \
	elif [ "$$(uname)" = "Linux" ]; then \
		if ! svc_user_systemd_available; then svc_skip "no user systemd session"; \
		elif ! systemctl --user cat plannotator-paste >/dev/null 2>&1; then svc_skip "plannotator-paste unit is not installed"; \
		elif systemctl --user restart plannotator-paste 2>/dev/null; then svc_applied "plannotator-paste"; \
		else svc_failed "plannotator-paste restart failed"; exit 1; fi; \
	else svc_skip "Plannotator paste service is unsupported on this platform"; fi

services-restart: opencode-restart openwebui-restart plannotator-restart meridian-restart ddns-restart caddy-restart ollama-env-restart omlx-restart litellm-restart paseo-daemon-restart ## Restart all services

skills-update: ## Update all skills from upstream via `skills` CLI
	@$(LOAD_ENV); python3 scripts/configure-skills.py --update
	@echo "Skills updated."

codegraph: ## Batch-initialize CodeGraph indexes in all git repos under ~/Development
	@$(LOAD_ENV); python3 scripts/configure-codegraph.py
	@echo "CodeGraph indexes configured."

# Explicit remote-access controls; never part of automatic deploy.
.PHONY: tailnet-opencode-check tailnet-opencode-apply
tailnet-opencode-check: ## Inspect Tailscale/OpenCode Serve without writes
	@$(LOAD_ENV); python3 scripts/configure-tailnet-opencode.py

tailnet-opencode-apply: ## Explicitly expose authenticated OpenCode to the tailnet (gate required)
	@$(LOAD_ENV); python3 scripts/configure-tailnet-opencode.py --apply

.PHONY: paseo-tailnet-check paseo-tailnet-apply
paseo-tailnet-check: ## Inspect Paseo tailnet readiness without writes
	@$(LOAD_ENV); python3 scripts/configure-paseo-tailnet.py

paseo-tailnet-apply: ## Configure Paseo listener on tailnet after password set (gate required)
	@$(LOAD_ENV); python3 scripts/configure-paseo-tailnet.py --apply

.PHONY: paseo-plugins-check paseo-plugins-apply
paseo-plugins-check: ## Preview Paseo plugin setup and optional prerequisites
	@$(LOAD_ENV); python3 scripts/install-paseo-plugins.py --dry-run

paseo-plugins-apply: ## Explicit, owner-gated plugin installation; never automatic
	@$(LOAD_ENV); python3 scripts/install-paseo-plugins.py --apply

.PHONY: paseo-web-check paseo-web-apply
paseo-web-check: ## Inspect Paseo bundled Web UI / Caddy prerequisites without editing native config
	@$(LOAD_ENV); python3 scripts/configure-paseo-web.py

paseo-web-apply: ## Owner-only Paseo Web UI reconciliation after a quiescent backup (issue #173)
	@$(LOAD_ENV); python3 scripts/configure-paseo-web.py --apply

.PHONY: paseo-hermes-check paseo-hermes-apply
paseo-hermes-check: ## Check Hermes ACP integration without writes
	@$(LOAD_ENV); python3 scripts/configure-paseo-hermes.py

paseo-hermes-apply: ## Opt-in Hermes ACP provider registration into Paseo
	@$(LOAD_ENV); python3 scripts/configure-paseo-hermes.py --apply

.PHONY: paseo-daemon-check paseo-daemon-restart
paseo-daemon-check: ## Inspect Paseo daemon Node/CLI drift without restarting it
	@$(LOAD_ENV); python3 scripts/configure-paseo-daemon.py

paseo-daemon-restart: ## Restart the Paseo daemon through its supervisor (gate required)
	@. scripts/lib/service_result.sh; $(LOAD_ENV); if [ "$${DOTFILES_RUN_PASEO_DAEMON_SETUP:-0}" != "1" ]; then svc_skip "Paseo daemon gate is off"; \
	elif ! command -v paseo >/dev/null 2>&1; then svc_skip "Paseo CLI is not installed"; \
	elif python3 scripts/configure-paseo-daemon.py --apply; then svc_applied "Paseo daemon"; \
	else svc_failed "Paseo daemon restart failed"; exit 1; fi
