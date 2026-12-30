#!/usr/bin/env bash
set -euo pipefail

# configure-all.sh — Run all AI tool configure scripts in dependency order.
# Called by `make deploy` (after chezmoi apply) and `make configure`.
# Each step is gated on its DOTFILES_RUN_*_SETUP env var.

_SELF="$(readlink -f "${BASH_SOURCE[0]}" 2>/dev/null || echo "${BASH_SOURCE[0]}")"
SCRIPT_DIR="$(cd "$(dirname "$_SELF")" && pwd)"
DOTFILES_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
LIB_DIR="$SCRIPT_DIR/lib"

source "$LIB_DIR/common.sh"
source "$LIB_DIR/common_args.sh"
# shellcheck disable=SC1091
source "$LIB_DIR/litellm_service.sh"

export COMMON_USAGE="$0 [options]"
export COMMON_HELP_TEXT="Run all AI tool configure scripts in dependency order.

Each step is gated on its DOTFILES_RUN_*_SETUP environment variable.

Available flags:
  --help                          Show this help message
  --dry-run                       Preview changes without writing to the filesystem
  --skip STEP[,STEP,...]          Comma-separated steps to skip
  --preset TIER                   Override the auto-detected tier
  --mode MODE                     Configuration mode: global or project (default: global)
  --category-model C=model        Set the model for a category (e.g. code-gen=ollama/ornith-1.5:35b)
  --role-model R=M                 Set the primary model for a role (e.g. observer=ollama/model)
  --local-fallback-placeholder C=model  Deprecated alias for --category-model
  --local-fallback-role R=M       Deprecated alias for --role-model
  --local-fallback-preset TIER    Which local tier's placeholder pattern to use for local fallbacks
  --min-reasoning-embedding N     Minimum embedding_length for reasoning models (0=disabled)"
SKIP_STEPS=""
FILTERED_ARGS=()
USER_PRESET=""
PRESET_CLI=0
CONFIG_MODE="global"
LOCAL_FALLBACK_ARGS=()
LOCAL_FALLBACK_PLACEHOLDER_CLI=0
LOCAL_FALLBACK_ROLE_CLI=0
LOCAL_FALLBACK_PRESET_CLI=0
MIN_REASONING_EMBEDDING=""
MIN_REASONING_EMBEDDING_CLI=0
_value_expected=""
for arg in "$@"; do
  if [[ -n "$_value_expected" ]]; then
    case "$_value_expected" in
    skip) SKIP_STEPS="$arg" ;;
    preset)
      USER_PRESET="$arg"
      PRESET_CLI=1
      ;;
    mode) CONFIG_MODE="$arg" ;;
    category-model | local-fallback-placeholder)
      [[ "$_value_expected" == "local-fallback-placeholder" ]] && warn "Deprecated --local-fallback-placeholder; use --category-model instead"
      LOCAL_FALLBACK_ARGS+=("--category-model" "$arg")
      LOCAL_FALLBACK_PLACEHOLDER_CLI=1
      ;;
    role-model | local-fallback-role)
      [[ "$_value_expected" == "local-fallback-role" ]] && warn "Deprecated --local-fallback-role; use --role-model instead"
      LOCAL_FALLBACK_ARGS+=("--role-model" "$arg")
      LOCAL_FALLBACK_ROLE_CLI=1
      ;;
    local-fallback-preset)
      LOCAL_FALLBACK_ARGS+=("--local-fallback-preset" "$arg")
      LOCAL_FALLBACK_PRESET_CLI=1
      ;;
    min-reasoning-embedding)
      MIN_REASONING_EMBEDDING="$arg"
      MIN_REASONING_EMBEDDING_CLI=1
      ;;
    esac
    _value_expected=""
  elif [[ "$arg" == --skip=* ]]; then
    SKIP_STEPS="${arg#--skip=}"
  elif [[ "$arg" == --preset=* ]]; then
    USER_PRESET="${arg#--preset=}"
    PRESET_CLI=1
  elif [[ "$arg" == --mode=* ]]; then
    CONFIG_MODE="${arg#--mode=}"
  elif [[ "$arg" == --category-model=* || "$arg" == --local-fallback-placeholder=* ]]; then
    [[ "$arg" == --local-fallback-placeholder=* ]] && warn "Deprecated --local-fallback-placeholder; use --category-model instead"
    LOCAL_FALLBACK_ARGS+=("--category-model" "${arg#*=}")
    LOCAL_FALLBACK_PLACEHOLDER_CLI=1
  elif [[ "$arg" == --role-model=* || "$arg" == --local-fallback-role=* ]]; then
    [[ "$arg" == --local-fallback-role=* ]] && warn "Deprecated --local-fallback-role; use --role-model instead"
    LOCAL_FALLBACK_ARGS+=("--role-model" "${arg#*=}")
    LOCAL_FALLBACK_ROLE_CLI=1
  elif [[ "$arg" == --local-fallback-preset=* ]]; then
    LOCAL_FALLBACK_ARGS+=("--local-fallback-preset" "${arg#--local-fallback-preset=}")
    LOCAL_FALLBACK_PRESET_CLI=1
  elif [[ "$arg" == --min-reasoning-embedding=* ]]; then
    MIN_REASONING_EMBEDDING="${arg#--min-reasoning-embedding=}"
    MIN_REASONING_EMBEDDING_CLI=1
  elif [[ "$arg" == "--skip" ]]; then
    _value_expected="skip"
  elif [[ "$arg" == "--preset" ]]; then
    _value_expected="preset"
  elif [[ "$arg" == "--mode" ]]; then
    _value_expected="mode"
  elif [[ "$arg" == "--category-model" || "$arg" == "--local-fallback-placeholder" ]]; then
    _value_expected="$([[ "$arg" == "--category-model" ]] && printf category-model || printf local-fallback-placeholder)"
  elif [[ "$arg" == "--role-model" || "$arg" == "--local-fallback-role" ]]; then
    _value_expected="$([[ "$arg" == "--role-model" ]] && printf role-model || printf local-fallback-role)"
  elif [[ "$arg" == "--local-fallback-preset" ]]; then
    _value_expected="local-fallback-preset"
  elif [[ "$arg" == "--min-reasoning-embedding" ]]; then
    _value_expected="min-reasoning-embedding"
  else
    FILTERED_ARGS+=("$arg")
  fi
done
if [[ -n "$_value_expected" ]]; then
  printf 'Error: --%s requires a value\n' "${_value_expected}" >&2
  exit 2
fi
if [[ "$CONFIG_MODE" != "global" && "$CONFIG_MODE" != "project" ]]; then
  printf 'Error: --mode must be global or project\n' >&2
  exit 2
fi
IFS=',' read -ra _skip_list <<<"$SKIP_STEPS"
# ${_skip_list[@]+...} guards against bash 3.2 (macOS /bin/bash) treating an
# empty array as unset under set -u; CI runs with system bash 3.2.
for _skip in ${_skip_list[@]+"${_skip_list[@]}"}; do
  case "$_skip" in
  cleanup | npm-packages | secrets | aws | junie | mcps | opencode | pi | cortex | meridian | codex | agent-guidance | codegraph | codegraph-indexes | ollama-daemon | skills | context-mode | ddns | caddy | paseo-web | openwebui | litellm | opencode-restart | "") ;;
  *)
    printf 'Error: unknown skip step: %s\n' "$_skip" >&2
    exit 2
    ;;
  esac
done
step_skipped() { [[ ",${SKIP_STEPS}," == *",$1,"* ]]; }
_validate_retired_preset() {
  local label="$1" value="${2:-}" replacement=""
  case "$value" in
  "") return 0 ;;
  plus) replacement="'chatgpt' (OpenAI-only) or 'ollama-chatgpt' (cross-provider)" ;;
  plus-anthropic) replacement="'chatgpt-anthropic'" ;;
  pro-plus) replacement="'ollama-chatgpt'" ;;
  pro-plus-anthropic) replacement="'ollama-chatgpt-anthropic'" ;;
  *) return 0 ;;
  esac
  die "$label: Preset '$value' was retired: run 'make migrate' or select $replacement"
}
COMMON_STRICT=1 parse_common_args ${FILTERED_ARGS[@]+"${FILTERED_ARGS[@]}"}

source "$LIB_DIR/env.sh"
source "$LIB_DIR/tier_detect.sh"
source "$LIB_DIR/tier_args.sh"
# shellcheck disable=SC1091
source "$LIB_DIR/openwebui_service.sh"
# shellcheck disable=SC1091
source "$LIB_DIR/litellm_service.sh"

FAILURES=0

run_step() {
  local description="$1"
  shift
  if "$@"; then
    ok "$description"
  else
    warn "$description failed"
    FAILURES=$((FAILURES + 1))
  fi
  return 0
}

require_codex_runtime() {
  local dotfiles_dir="$1"
  if ! command -v poetry >/dev/null 2>&1; then
    die "Codex configuration requires Poetry; install Poetry and the locked production dependencies with 'poetry install --only main --no-root' in $dotfiles_dir."
  fi
  if ! poetry --directory "$dotfiles_dir" run python -c 'import tomllib' >/dev/null 2>&1; then
    if ! poetry --directory "$dotfiles_dir" run python -c 'import tomli' >/dev/null 2>&1; then
      die "Codex configuration requires the locked project TOML parser; run 'poetry install --only main --no-root' in $dotfiles_dir."
    fi
  fi
}

# Load environment for API keys and gate vars
load_env || warn "\$HOME/.env not found, skipping env load"

# Command-line values take precedence over global environment defaults.
if ((PRESET_CLI == 0)) && [[ -n "${DOTFILES_OPENCODE_TIER:-}" ]]; then
  USER_PRESET="$DOTFILES_OPENCODE_TIER"
fi
_category_models="${DOTFILES_CATEGORY_MODELS:-${DOTFILES_LOCAL_FALLBACK_PLACEHOLDERS:-}}"
if ((LOCAL_FALLBACK_PLACEHOLDER_CLI == 0)) && [[ -n "${_category_models}" ]]; then
  [[ -z "${DOTFILES_CATEGORY_MODELS:-}" ]] && warn "Deprecated DOTFILES_LOCAL_FALLBACK_PLACEHOLDERS; use DOTFILES_CATEGORY_MODELS instead"
  IFS=',' read -ra _placeholders <<<"$_category_models"
  for _placeholder in "${_placeholders[@]}"; do
    [[ -n "$_placeholder" ]] && LOCAL_FALLBACK_ARGS+=("--category-model" "$_placeholder")
  done
fi
_role_models="${DOTFILES_ROLE_MODELS:-${DOTFILES_LOCAL_FALLBACK_ROLES:-}}"
if ((LOCAL_FALLBACK_ROLE_CLI == 0)) && [[ -n "${_role_models}" ]]; then
  [[ -z "${DOTFILES_ROLE_MODELS:-}" ]] && warn "Deprecated DOTFILES_LOCAL_FALLBACK_ROLES; use DOTFILES_ROLE_MODELS instead"
  IFS=',' read -ra _roles <<<"$_role_models"
  for _role in "${_roles[@]}"; do
    [[ -n "$_role" ]] && LOCAL_FALLBACK_ARGS+=("--role-model" "$_role")
  done
fi
if ((LOCAL_FALLBACK_PRESET_CLI == 0)) && [[ -n "${DOTFILES_LOCAL_FALLBACK_PRESET:-}" ]]; then
  LOCAL_FALLBACK_ARGS+=("--local-fallback-preset" "$DOTFILES_LOCAL_FALLBACK_PRESET")
fi
if ((MIN_REASONING_EMBEDDING_CLI == 0)) && [[ -n "${DOTFILES_MIN_REASONING_EMBEDDING:-}" ]]; then
  MIN_REASONING_EMBEDDING="$DOTFILES_MIN_REASONING_EMBEDDING"
fi
_validate_retired_preset "DOTFILES_OPENCODE_TIER" "${USER_PRESET:-}"
_validate_retired_preset "DOTFILES_PI_TIER" "${DOTFILES_PI_TIER:-}"
_validate_retired_preset "DOTFILES_LOCAL_FALLBACK_PRESET" "${DOTFILES_LOCAL_FALLBACK_PRESET:-}"
_validate_retired_preset "DOTFILES_PROJECT_PRESET" "${DOTFILES_PROJECT_PRESET:-}"

# Clean up stale files from chezmoi renames.
# When a chezmoi source file is renamed (e.g., dcp.json → dcp.jsonc),
# chezmoi writes the new file but leaves the old one. Remove known orphans.
if ! step_skipped cleanup; then
  info "Cleaning stale chezmoi targets..."

  OPENCODE_CONFIG_DIR="$HOME/.config/opencode"

  # dcp.json was renamed to dcp.jsonc in the chezmoi source.
  # If both exist, dcp.jsonc takes precedence (DCP config.ts prefers .jsonc),
  # but the stale dcp.json causes verify-config.py to report a shadowing error.
  if [[ -f "$OPENCODE_CONFIG_DIR/dcp.json" && -f "$OPENCODE_CONFIG_DIR/dcp.jsonc" ]]; then
    if [[ "$COMMON_DRY_RUN" == "1" ]]; then
      info "Would remove stale $OPENCODE_CONFIG_DIR/dcp.json (dcp.jsonc exists)"
    else
      rm -f "$OPENCODE_CONFIG_DIR/dcp.json"
      ok "Removed stale dcp.json (superseded by dcp.jsonc)"
    fi
  fi

  # SmallCode was removed from the managed MCP registry. Remove its old config
  # directory and stale server entries left behind by merge-based MCP writers.
  SMALLCODE_CONFIG_DIR="$HOME/.config/smallcode"
  if [[ -d "$SMALLCODE_CONFIG_DIR" ]]; then
    if [[ "$COMMON_DRY_RUN" == "1" ]]; then
      info "Would remove stale $SMALLCODE_CONFIG_DIR"
    else
      rm -rf "$SMALLCODE_CONFIG_DIR"
      ok "Removed stale SmallCode configuration directory"
    fi
  fi

  if [[ "$COMMON_DRY_RUN" == "1" ]]; then
    info "Would remove stale SmallCode MCP entries from generated tool configs"
  else
    python3 - "$HOME" <<'PY'
import json
import os
import sys

home = sys.argv[1]
roots = [
    os.path.join(home, ".ai"),
    os.path.join(home, ".codex"),
    os.path.join(home, ".cursor"),
    os.path.join(home, ".gemini"),
    os.path.join(home, ".config", "opencode"),
]

def remove_smallcode(value):
    changed = False
    if isinstance(value, dict):
        for key in list(value):
            if key.lower() == "smallcode":
                del value[key]
                changed = True
            else:
                changed = remove_smallcode(value[key]) or changed
    elif isinstance(value, list):
        for item in value:
            changed = remove_smallcode(item) or changed
    return changed

for root in roots:
    if not os.path.isdir(root):
        continue
    for directory, _, filenames in os.walk(root):
        for filename in filenames:
            if not filename.endswith((".json", ".jsonc")):
                continue
            path = os.path.join(directory, filename)
            try:
                with open(path, encoding="utf-8") as handle:
                    data = json.load(handle)
                if remove_smallcode(data):
                    with open(path, "w", encoding="utf-8") as handle:
                        json.dump(data, handle, indent=2)
                        handle.write("\n")
                    print(f"Removed stale SmallCode MCP entries from {path}")
            except (OSError, ValueError):
                continue
PY
  fi
fi

info "Running full configuration pass..."

# Detect tiers (detect_tier sets $TIER, not the env var itself)
detect_tier DOTFILES_OPENCODE_TIER
if [[ -n "${USER_PRESET:-}" ]]; then TIER="$USER_PRESET"; fi
OC_TIER="$TIER"
build_tier_extra_args
OC_ARGS=(--mode "$CONFIG_MODE" ${COMMON_FORWARD_ARGS[@]+"${COMMON_FORWARD_ARGS[@]}"} ${TIER_EXTRA_ARGS[@]+"${TIER_EXTRA_ARGS[@]}"} ${LOCAL_FALLBACK_ARGS[@]+"${LOCAL_FALLBACK_ARGS[@]}"})
if [[ -n "$MIN_REASONING_EMBEDDING" ]]; then
  OC_ARGS+=("--min-reasoning-embedding" "$MIN_REASONING_EMBEDDING")
fi
JETBRAINS_ARGS=("${LOCAL_FALLBACK_ARGS[@]+"${LOCAL_FALLBACK_ARGS[@]}"}")
if [[ -n "$MIN_REASONING_EMBEDDING" ]]; then
  JETBRAINS_ARGS+=("--min-reasoning-embedding" "$MIN_REASONING_EMBEDDING")
fi

# 0.5. Reconcile npm "..." entries from the base Brewfile into the active nvm node.
#       Runs after chezmoi apply (nvm should be active on PATH here). warn-on-fail.
if [[ "$COMMON_DRY_RUN" == "1" ]]; then
  info "Skipping npm package reconciliation (dry-run mode)"
elif ! step_skipped npm-packages && [[ "${DOTFILES_RUN_PACKAGES_SETUP:-0}" == "1" ]]; then
  info "Reconciling npm packages from base Brewfile into active node..."
  run_step "npm package reconciliation" bash "$SCRIPT_DIR/install-npm-brewfile-packages.sh" "$SCRIPT_DIR/../Brewfile"
else
  info "DOTFILES_RUN_PACKAGES_SETUP not set — skipping npm package reconciliation"
fi

# 1. Secrets/env distribution (configure-secrets.py writes .env to AI tool dirs)
#    Bridges the gap left by run_onchange_14-configure-secrets (which can't hash ~/.env).
if [[ "$COMMON_DRY_RUN" == "1" ]]; then
  info "Skipping secrets distribution (dry-run mode)"
elif ! step_skipped secrets && [[ "${DOTFILES_RUN_SECRETS_SETUP:-0}" == "1" ]]; then
  info "Configuring secrets and AI tool .env files..."
  run_step "Secrets configuration" python3 "$SCRIPT_DIR/configure-secrets.py"
else
  info "DOTFILES_RUN_SECRETS_SETUP not set — skipping secrets distribution"
fi

# 1.1. AWS CLI config baseline (non-secret; credentials remain user-owned)
if ! step_skipped aws && [[ "${DOTFILES_RUN_AWS_CONFIG_SETUP:-0}" == "1" ]]; then
  if [[ "$COMMON_DRY_RUN" == "1" ]]; then
    run_step "AWS CLI configuration" python3 "$SCRIPT_DIR/configure-aws.py" --dry-run
  else
    run_step "AWS CLI configuration" python3 "$SCRIPT_DIR/configure-aws.py"
  fi
else
  info "DOTFILES_RUN_AWS_CONFIG_SETUP='${DOTFILES_RUN_AWS_CONFIG_SETUP:-0}' — skipping AWS CLI configuration"
fi

# 1.2. Docker CLI config baseline (non-secret; credentials remain user-owned)
if ! step_skipped docker && [[ "${DOTFILES_RUN_DOCKER_CONFIG_SETUP:-0}" == "1" ]]; then
  if [[ "$COMMON_DRY_RUN" == "1" ]]; then
    run_step "Docker CLI configuration" python3 "$SCRIPT_DIR/configure-docker.py" --dry-run
  else
    run_step "Docker CLI configuration" python3 "$SCRIPT_DIR/configure-docker.py"
  fi
else
  info "DOTFILES_RUN_DOCKER_CONFIG_SETUP='${DOTFILES_RUN_DOCKER_CONFIG_SETUP:-0}' — skipping Docker CLI configuration"
fi

# 2. MCP config (must run before opencode — opencode calls configure-mcp-tool.py)
if ! step_skipped mcps && [[ "${DOTFILES_RUN_MCP_SETUP:-0}" == "1" ]]; then
  info "Configuring MCP servers..."
  run_step "MCP configuration" python3 "$SCRIPT_DIR/configure-mcps.py" --mode global ${COMMON_FORWARD_ARGS[@]+"${COMMON_FORWARD_ARGS[@]}"}
else
  info "DOTFILES_RUN_MCP_SETUP not set — skipping MCP configuration"
fi

# Determine selected gateway consumers before the producer can tear down its service.
_gateway_clients=()
if ! step_skipped junie && dotfiles_env_truthy "${DOTFILES_RUN_JUNIE_CLI_SETUP:-0}"; then
  _gateway_clients+=(junie)
fi
if ! step_skipped opencode && dotfiles_env_truthy "${DOTFILES_RUN_OPENCODE_SETUP:-0}"; then
  _gateway_clients+=(opencode)
fi
if ! step_skipped pi && dotfiles_env_truthy "${DOTFILES_RUN_PI_SETUP:-0}"; then
  _gateway_clients+=(pi)
fi

if [[ "$COMMON_DRY_RUN" != "1" ]] && ! step_skipped litellm &&
  dotfiles_env_truthy "${DOTFILES_USE_LITELLM_PROXY:-0}" &&
  [[ ${#_gateway_clients[@]} -gt 0 ]] &&
  [[ "${DOTFILES_RUN_LITELLM_SETUP:-0}" != "1" ]]; then
  die "Selected gateway clients require DOTFILES_RUN_LITELLM_SETUP=1; refusing LiteLLM teardown"
fi

# The Python producer still requires literal 1. Do not start or tear down
# a service for a textual true spelling which its generator would skip.
if [[ "$COMMON_DRY_RUN" != "1" ]] && ! step_skipped litellm &&
  dotfiles_env_truthy "${DOTFILES_RUN_LITELLM_SETUP:-0}" &&
  [[ "${DOTFILES_RUN_LITELLM_SETUP:-0}" != "1" ]]; then
  die "DOTFILES_RUN_LITELLM_SETUP must be 1 for provisioning; refusing service mutation"
fi

# 2.5. Start and provision LiteLLM before gateway-only clients are emitted.
# Keep bounded readiness consistent with the service template's 30 x 2 s boot window.
if ! step_skipped litellm; then
  if [[ "$COMMON_DRY_RUN" == "1" ]]; then
    info "Skipping LiteLLM configuration (dry-run mode)"
  elif [[ "${DOTFILES_RUN_LITELLM_SETUP:-0}" == "1" ]]; then
    litellm_require_database_url
    litellm_service_env_sync "$HOME/.local/share/litellm/service.env" || die "LiteLLM service environment failed"
    python3 "$SCRIPT_DIR/configure-litellm.py" --config-only || die "LiteLLM configuration failed"
    litellm_service_env_sync "$HOME/.local/share/litellm/service.env" || die "LiteLLM provider environment failed"
    if ! python3 "$SCRIPT_DIR/configure-litellm-venv.py"; then
      if dotfiles_env_truthy "${DOTFILES_USE_LITELLM_PROXY:-0}"; then die "LiteLLM listing/rates patch failed; refusing gateway-only client configuration"; fi
      warn "LiteLLM listing/rates patch failed"
    fi
    if [[ "$(uname)" == "Darwin" ]]; then
      litellm_service_require_definition
      litellm_service_restart || die "LiteLLM service restart failed"
      if ! litellm_wait_ready "${LITELLM_PORT:-4000}" 60; then
        if dotfiles_env_truthy "${DOTFILES_USE_LITELLM_PROXY:-0}"; then
          die "LiteLLM readiness failed; refusing gateway-only client configuration"
        fi
        warn "LiteLLM is still starting; configuration will retry on a later deploy"
      fi
    elif [[ "$(uname)" == "Linux" ]] && command -v systemctl >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1; then
      systemctl --user daemon-reload || die "systemd user daemon-reload failed"
      litellm_service_require_definition
      unit_path="$HOME/.config/systemd/user/litellm.service"
      if ! effective_unit="$(systemctl --user show litellm.service -p FragmentPath --value 2>/dev/null)"; then
        die "systemctl could not report the LiteLLM unit path; refusing restart"
      fi
      if [[ -n "$effective_unit" && "$effective_unit" != "$unit_path" ]]; then
        die "systemd resolves LiteLLM to $effective_unit, not $unit_path; remove or relocate $effective_unit and run make deploy"
      fi
      if [[ -z "$effective_unit" ]]; then
        if ! load_state="$(systemctl --user show litellm.service -p LoadState --value 2>/dev/null)"; then
          die "systemctl could not report the LiteLLM load state; refusing restart"
        fi
        if [[ "$load_state" == "not-found" ]]; then
          die "systemd does not know $unit_path; run make deploy to install the managed unit"
        fi
      fi
      systemctl --user restart litellm.service || die "LiteLLM service restart failed"
      if ! litellm_wait_ready "${LITELLM_PORT:-4000}" 60; then
        if dotfiles_env_truthy "${DOTFILES_USE_LITELLM_PROXY:-0}"; then die "LiteLLM readiness failed; refusing gateway-only client configuration"; fi
        warn "LiteLLM is still starting; configuration will retry on a later deploy"
      fi
    elif dotfiles_env_truthy "${DOTFILES_USE_LITELLM_PROXY:-0}"; then
      die "LiteLLM readiness check requires a supported service supervisor"
    fi
  else
    if [[ "$(uname)" == "Darwin" ]]; then
      litellm_service_stop
      rm -f "$(litellm_service_plist)"
      pkill -f "$HOME/.local/share/litellm/venv/bin/litellm" 2>/dev/null || true
    fi
    info "DOTFILES_RUN_LITELLM_SETUP='${DOTFILES_RUN_LITELLM_SETUP:-0}' — skipping LiteLLM"
  fi
else
  info "Skipping LiteLLM configuration (--skip litellm)"
fi

if [[ "${DOTFILES_RUN_LITELLM_SETUP:-0}" == "1" ]] &&
  dotfiles_env_truthy "${DOTFILES_USE_LITELLM_PROXY:-0}" &&
  [[ "$COMMON_DRY_RUN" != "1" ]] && ! step_skipped litellm; then
  python3 "$SCRIPT_DIR/configure-litellm.py" --require-ready --port "${LITELLM_PORT:-4000}" || die "LiteLLM key provisioning/readiness failed; refusing gateway-only client configuration"
fi

# 2.6. Client authorisation is independent of service mutation. The Junie,
# OpenCode and Pi steps below decide to run on their own, so a skipped LiteLLM
# service step must not skip the proof that the clients it would write are
# safe. This is read-only: it never generates, reloads or restarts.
if dotfiles_env_truthy "${DOTFILES_USE_LITELLM_PROXY:-0}" && [[ "$COMMON_DRY_RUN" != "1" ]] &&
  [[ ${#_gateway_clients[@]} -gt 0 ]]; then
  # Every selected client must authorise with its own scoped key before any of
  # their writers run. The CLI authorises the selected set; a single generic
  # key override cannot stand in for multiple identities.
  _gateway_client_args=()
  for _gateway_client in "${_gateway_clients[@]}"; do
    _gateway_client_args+=(--client "$_gateway_client")
  done
  if ! route_reason="$(python3 "$SCRIPT_DIR/reconcile-litellm-routes.py" ${_gateway_client_args[@]+"${_gateway_client_args[@]}"} 2>&1)"; then
    die "Gateway route preflight failed ($route_reason); refusing to generate gateway-only client configuration. For an installed managed launcher, regenerate with 'make configure' after correcting the gates/report. If the launcher is missing, install it with 'make deploy'. Restart alone does not regenerate the projection."
  fi
fi

# Refresh Junie only after gateway readiness and client-key provisioning.
if [[ "$COMMON_DRY_RUN" == "1" ]]; then
  info "Skipping Junie model refresh (dry-run mode)"
elif ! step_skipped junie && dotfiles_env_truthy "${DOTFILES_RUN_JUNIE_CLI_SETUP:-0}"; then
  info "Refreshing Junie model profiles (DOTFILES_RUN_JUNIE_CLI_SETUP=1)..."
  run_step "Junie model profiles refreshed" python3 "$SCRIPT_DIR/configure-jetbrains-ai.py" --skip dirs ${JETBRAINS_ARGS[@]+"${JETBRAINS_ARGS[@]}"}
else
  info "DOTFILES_RUN_JUNIE_CLI_SETUP='${DOTFILES_RUN_JUNIE_CLI_SETUP:-0}' — skipping junie models refresh"
fi

# Track OpenCode success separately to gate the service restart.
OC_SUCCESS=0

# 3. OpenCode config (tier, models, voice — creates oh-my-opencode-slim.json)
if ! step_skipped opencode && dotfiles_env_truthy "${DOTFILES_RUN_OPENCODE_SETUP:-0}"; then
  info "Configuring OpenCode (tier=$OC_TIER)..."
  _failures_before="$FAILURES"
  run_step "OpenCode configuration" python3 "$SCRIPT_DIR/configure-opencode.py" --preset "$OC_TIER" --skip mcps "${OC_ARGS[@]}"
  if [[ "$FAILURES" -eq "$_failures_before" ]]; then
    OC_SUCCESS=1
  fi
else
  info "DOTFILES_RUN_OPENCODE_SETUP not set — skipping OpenCode configuration"
fi

# 3.1. Pi config (reads DOTFILES_PI_TIER if set, falls back to the OpenCode tier)
if ! step_skipped pi && dotfiles_env_truthy "${DOTFILES_RUN_PI_SETUP:-0}"; then
  PI_TIER="${DOTFILES_PI_TIER:-$OC_TIER}"
  info "Configuring Pi (tier=$PI_TIER)..."
  run_step "Pi configuration" python3 "$SCRIPT_DIR/configure-pi.py" --preset "$PI_TIER" "${OC_ARGS[@]}"
else
  info "DOTFILES_RUN_PI_SETUP not set — skipping Pi configuration"
fi

# 3.2. Cortex Code configuration (Snowflake specialist)
if ! step_skipped cortex && [[ "${DOTFILES_RUN_CORTEX_SETUP:-0}" == "1" ]]; then
  info "Configuring Cortex Code..."
  run_step "Cortex configuration" python3 "$SCRIPT_DIR/configure-cortex.py" ${COMMON_FORWARD_ARGS[@]+"${COMMON_FORWARD_ARGS[@]}"}
else
  info "DOTFILES_RUN_CORTEX_SETUP not set — skipping Cortex configuration"
fi
# 3.3. Mistral Vibe configuration (config.d fragments and MCP projection)
if ! step_skipped vibe && [[ "${DOTFILES_RUN_VIBE_SETUP:-0}" == "1" ]]; then
  info "Configuring Mistral Vibe..."
  run_step "Vibe configuration" python3 "$SCRIPT_DIR/configure-vibe.py" ${COMMON_FORWARD_ARGS[@]+"${COMMON_FORWARD_ARGS[@]}"}
else
  info "DOTFILES_RUN_VIBE_SETUP=${DOTFILES_RUN_VIBE_SETUP:-0} — skipping Mistral Vibe configuration"
fi

# 3.5. Configure Meridian proxy plugin (must run after OpenCode; injects plugin into opencode.json)
if [[ "$COMMON_DRY_RUN" == "1" ]]; then
  info "Skipping Meridian configuration (dry-run mode)"
elif ! step_skipped meridian && [[ "${DOTFILES_RUN_MERIDIAN_SETUP:-0}" == "1" ]]; then
  info "Configuring Meridian plugin (DOTFILES_RUN_MERIDIAN_SETUP=1)..."
  run_step "Meridian configuration" python3 "$SCRIPT_DIR/configure-meridian.py"
else
  info "DOTFILES_RUN_MERIDIAN_SETUP='${DOTFILES_RUN_MERIDIAN_SETUP:-0}' — skipping meridian"
fi

# 3.6. Configure Codex CLI provider (must run after MCP config which also writes to config.toml)
# An empty host should not need Poetry solely for an absent, unrequested client.
# Keep the legacy managed profile and the explicit gateway opt-in observable:
# installed Codex, an existing config.toml, or DOTFILES_RUN_CODEX_SETUP=1
# still requires the locked runtime (and fails before mutation when absent).
codex_configuration_requested() {
  [[ "${DOTFILES_RUN_CODEX_SETUP:-0}" == "1" ]] ||
    command -v codex >/dev/null 2>&1 ||
    [[ -f "${CODEX_HOME:-$HOME/.codex}/config.toml" ]]
}
if [[ "$COMMON_DRY_RUN" == "1" ]]; then
  info "Skipping Codex configuration (dry-run mode)"
elif step_skipped codex; then
  info "Skipping Codex configuration (--skip codex)"
elif codex_configuration_requested; then
  info "Configuring Codex CLI provider..."
  require_codex_runtime "$DOTFILES_DIR"
  run_step "Codex configuration" poetry --directory "$DOTFILES_DIR" run python "$SCRIPT_DIR/configure-codex.py"
else
  info "Codex CLI absent, no profile or explicit setup gate — skipping Codex configuration (Poetry not required)"
fi

# 7. Agent guidance distribution (writes ~/AGENTS.md and 6 other agent files)
if ! step_skipped agent-guidance && [[ "${DOTFILES_RUN_AGENT_GUIDANCE_SETUP:-0}" == "1" ]]; then
  info "Distributing agent guidance..."
  if [[ "$COMMON_DRY_RUN" == "1" ]]; then
    run_step "Agent guidance" python3 "$SCRIPT_DIR/configure-agent-guidance.py" --dry-run
  else
    run_step "Agent guidance" python3 "$SCRIPT_DIR/configure-agent-guidance.py"
  fi
else
  info "DOTFILES_RUN_AGENT_GUIDANCE_SETUP not set — skipping agent guidance distribution"
fi

# 7.5. CodeGraph MCP config (modifies opencode.json — must run after OpenCode)
#      Runs AFTER agent guidance (step 7) so that codegraph install's marker-fenced
#      CODEGRAPH guidance block in agent files is not clobbered by configure-agent-guidance.py.
if ! step_skipped codegraph && [[ "${DOTFILES_RUN_CODEGRAPH_SETUP:-0}" == "1" ]]; then
  if command -v codegraph >/dev/null 2>&1; then
    if [[ "$COMMON_DRY_RUN" == "1" ]]; then
      info "Skipping CodeGraph configuration (dry-run mode)"
    else
      info "Configuring CodeGraph MCP..."
      # CodeGraph 1.6.2 rewrites Codex's config.toml and removes adjacent
      # ownership comments. Codex MCP and guidance are managed separately here.
      _codex_home="$(mktemp -d "${TMPDIR:-/tmp}/dotfiles-codegraph-codex.XXXXXX")"
      trap 'rm -rf -- "$_codex_home"' EXIT
      _real_codex_home="${CODEX_HOME:-$HOME/.codex}"
      if [[ -f "$_real_codex_home/AGENTS.md" ]]; then
        cp "$_real_codex_home/AGENTS.md" "$_codex_home/AGENTS.md"
      fi
      if CODEX_HOME="$_codex_home" codegraph install -y --target auto --location global; then
        ok "CodeGraph configuration"
        if [[ -f "$_codex_home/AGENTS.md" ]]; then
          mkdir -p "$_real_codex_home"
          cp "$_codex_home/AGENTS.md" "$_real_codex_home/AGENTS.md"
        fi
      else
        warn "CodeGraph configuration failed"
        FAILURES=$((FAILURES + 1))
      fi
      rm -rf -- "$_codex_home"
      trap - EXIT
      # Normalize the MCP block to the installed host's expected shape
      # (native v2 servers wrapper on v2 hosts; flat v1 map on v1 hosts;
      # scripts/lib/normalize_mcp_json.py)
      python3 "$SCRIPT_DIR/lib/normalize_mcp_json.py" ||
        warn "CodeGraph MCP normalization failed — opencode.json may contain a stale 'mcp.servers' wrapper"
    fi
  else
    warn "codegraph CLI not found — skipping CodeGraph MCP configuration"
  fi
else
  info "DOTFILES_RUN_CODEGRAPH_SETUP not set — skipping CodeGraph configuration"
fi

# 7.6. CodeGraph per-project indexes (batch init .codegraph/ in git repos under ~/Development)
#      Runs AFTER agent guidance (step 7) and codegraph install (step 7.5), so that
#      the marker-fenced CODEGRAPH guidance block is already preserved in agent files.
if ! step_skipped codegraph-indexes && [[ "${DOTFILES_RUN_CODEGRAPH_INDEX_SETUP:-0}" == "1" ]]; then
  if command -v codegraph >/dev/null 2>&1; then
    info "Indexing CodeGraph for git repos..."
    if [[ "$COMMON_DRY_RUN" == "1" ]]; then
      run_step "CodeGraph indexing" python3 "$SCRIPT_DIR/configure-codegraph.py" --dry-run
    else
      run_step "CodeGraph indexing" python3 "$SCRIPT_DIR/configure-codegraph.py"
    fi
  else
    warn "codegraph CLI not found — skipping CodeGraph indexing"
  fi
else
  info "DOTFILES_RUN_CODEGRAPH_INDEX_SETUP not set — skipping CodeGraph indexing"
fi

# 7.7. Ollama daemon env config (launchctl/systemd/setx — applies OLLAMA_* tuning vars)
if ! step_skipped ollama-daemon && [[ "${DOTFILES_RUN_OLLAMA_DAEMON_SETUP:-0}" == "1" ]]; then
  info "Configuring Ollama daemon env vars (DOTFILES_RUN_OLLAMA_DAEMON_SETUP=1)..."
  # This is a chezmoi script (run_onchange_27), not a Python configure script.
  # configure-all.sh doesn't re-run it — chezmoi apply handles it.
  # This step exists in configure-all.sh for documentation/consistency.
  ok "Ollama daemon env config handled by chezmoi (run_onchange_27)"
else
  info "DOTFILES_RUN_OLLAMA_DAEMON_SETUP='${DOTFILES_RUN_OLLAMA_DAEMON_SETUP:-0}' — skipping Ollama daemon env config"
fi

# 7b. Skills distribution (manifest-driven reconcile via `skills` CLI + symlinks to all agent dirs)
if ! step_skipped skills && [[ "${DOTFILES_RUN_SKILLS_SETUP:-0}" == "1" ]]; then
  info "Distributing skills..."
  if [[ "$COMMON_DRY_RUN" == "1" ]]; then
    run_step "Skills distribution" python3 "$SCRIPT_DIR/configure-skills.py" --dry-run
  else
    run_step "Skills distribution" python3 "$SCRIPT_DIR/configure-skills.py"
  fi
else
  info "DOTFILES_RUN_SKILLS_SETUP not set — skipping skills distribution"
fi

# 8a. DDNS
if [[ "$COMMON_DRY_RUN" == "1" ]]; then
  info "Skipping DDNS configuration (dry-run mode)"
elif ! step_skipped ddns && [[ "${DOTFILES_RUN_DDNS_SETUP:-${DOTFILES_RUN_CADDY_SETUP:-0}}" == "1" ]]; then
  info "Configuring ddns-route53..."
  run_step "ddns-route53 configuration" python3 "$SCRIPT_DIR/configure-ddns.py"
fi

# 8a-1. Read-only Paseo Web UI inspection (before Caddy routes); see #173.
if [[ "$COMMON_DRY_RUN" == "1" ]]; then
  info "Skipping Paseo Web UI configuration (dry-run mode)"
elif ! step_skipped paseo-web && [[ "${DOTFILES_RUN_PASEO_WEB_SETUP:-0}" == "1" ]]; then
  run_step "Paseo Web UI inspection (owner-only apply)" python3 "$SCRIPT_DIR/configure-paseo-web.py" ${COMMON_FORWARD_ARGS[@]+"${COMMON_FORWARD_ARGS[@]}"}
else
  info "DOTFILES_RUN_PASEO_WEB_SETUP='${DOTFILES_RUN_PASEO_WEB_SETUP:-0}' — skipping Paseo Web UI configuration"
fi

# 8b. Caddy config (LAN exposure front door)
if [[ "$COMMON_DRY_RUN" == "1" ]]; then
  info "Skipping Caddy configuration (dry-run mode)"
elif ! step_skipped caddy && [[ "${DOTFILES_RUN_CADDY_SETUP:-0}" == "1" ]]; then
  info "Configuring Caddy..."
  _caddyfile=""
  _caddy_before=""
  if command -v brew >/dev/null 2>&1; then
    _caddyfile="$(brew --prefix)/etc/caddy/Caddyfile"
    [[ -f "$_caddyfile" ]] && _caddy_before="$(shasum -a 256 "$_caddyfile" | cut -d' ' -f1)"
  fi
  run_step "Caddy configuration" python3 "$SCRIPT_DIR/configure-caddy.py" ${COMMON_FORWARD_ARGS[@]+"${COMMON_FORWARD_ARGS[@]}"}
  if [[ -n "$_caddyfile" && -f "$_caddyfile" ]]; then
    _caddy_after="$(shasum -a 256 "$_caddyfile" | cut -d' ' -f1)"
    if [[ "$_caddy_before" != "$_caddy_after" ]]; then
      if caddy validate --config "$_caddyfile"; then
        caddy reload --force --config "$_caddyfile" || warn "Caddy reload failed"
      else
        warn "Caddy validation failed; skipping reload"
      fi
    fi
  fi
fi

# 8c. Open WebUI connection reconciliation (deployment wiring is handled by chezmoi script 30)
if [[ "$COMMON_DRY_RUN" == "1" ]]; then
  info "Skipping Open WebUI reconciliation (dry-run mode)"
elif step_skipped openwebui; then
  # Explicit --skip is a true no-op: never touch a working deployment.
  info "Skipping Open WebUI reconciliation (--skip openwebui)"
elif [[ "${DOTFILES_RUN_OPENWEBUI_SETUP:-0}" == "1" ]]; then
  info "Reconciling Open WebUI connections..."
  run_step "Open WebUI service environment" openwebui_service_env_sync "$HOME/.local/share/openwebui/service.env"
  if [[ "$(uname)" == "Darwin" ]]; then
    run_step "Open WebUI service restart" openwebui_service_restart
    run_step "Open WebUI service health" openwebui_service_wait_healthy
  fi
  run_step "Open WebUI reconciliation" python3 "$SCRIPT_DIR/configure-openwebui.py"
  run_step "Open WebUI MCP registration" python3 "$SCRIPT_DIR/configure-openwebui.py" --reconcile-mcp
  run_step "Open WebUI catalogue reconciliation" python3 "$SCRIPT_DIR/configure-openwebui.py" --reconcile-catalogue
  if [[ "${DOTFILES_RUN_OPENWEBUI_TERMINAL_SETUP:-0}" != "1" ]]; then
    DOTFILES_RUN_OPENWEBUI_TERMINAL_SETUP=0 run_step "Open Terminal registration removal" python3 "$SCRIPT_DIR/configure-openwebui.py" --reconcile-terminal
    if [[ "$(uname)" == "Darwin" ]]; then
      openwebui_terminal_service_stop
      pkill -f "$HOME/.local/share/openwebui/venv/bin/open-terminal" 2>/dev/null || true
      rm -f "$(openwebui_terminal_service_plist)"
    fi
  fi
  if [[ "${DOTFILES_RUN_OPENWEBUI_COMPUTER_SETUP:-0}" != "1" ]]; then
    if [[ "$(uname)" == "Darwin" ]]; then
      openwebui_computer_service_stop
      pkill -f "$HOME/.local/share/cptr/venv/bin/cptr" 2>/dev/null || true
      rm -f "$(openwebui_computer_service_plist)"
    fi
  fi
else
  DOTFILES_RUN_OPENWEBUI_TERMINAL_SETUP=0 run_step "Open Terminal registration removal" python3 "$SCRIPT_DIR/configure-openwebui.py" --reconcile-terminal
  if [[ "$(uname)" == "Darwin" ]]; then
    openwebui_terminal_service_stop
    pkill -f "$HOME/.local/share/openwebui/venv/bin/open-terminal" 2>/dev/null || true
    rm -f "$(openwebui_terminal_service_plist)"
    openwebui_computer_service_stop
    pkill -f "$HOME/.local/share/cptr/venv/bin/cptr" 2>/dev/null || true
    rm -f "$(openwebui_computer_service_plist)"
  fi
  if [[ "$(uname)" == "Darwin" ]]; then
    openwebui_service_stop
    pkill -f "$HOME/.local/share/openwebui/venv/bin/open-webui serve" 2>/dev/null || true
    rm -f "$(openwebui_service_plist)"
  fi
  info "DOTFILES_RUN_OPENWEBUI_SETUP='${DOTFILES_RUN_OPENWEBUI_SETUP:-0}' — skipping Open WebUI reconciliation"
fi

# 9. Restart OpenCode Web to pick up config changes (opencode.json, acp-agents.json, etc.)
#     Only restart if the OpenCode config step succeeded.
if [[ "$COMMON_DRY_RUN" == "1" ]]; then
  info "Skipping service restart (dry-run mode)"
elif ! step_skipped opencode-restart && dotfiles_env_truthy "${DOTFILES_RUN_OPENCODE_SETUP:-0}" && [[ "$OC_SUCCESS" == "1" ]]; then
  info "Restarting OpenCode Web to pick up config changes..."
  if [[ "$(uname)" == "Darwin" ]]; then
    launchctl bootout "gui/$(id -u)/com.opencode.web" 2>/dev/null || true
    sleep 1
    launchctl bootstrap "gui/$(id -u)" ~/Library/LaunchAgents/com.opencode.web.plist 2>/dev/null || true
    launchctl kickstart -k "gui/$(id -u)/com.opencode.web" 2>/dev/null || true
  else
    systemctl --user restart opencode-web 2>/dev/null || true
  fi
  ok "OpenCode Web restarted."
elif dotfiles_env_truthy "${DOTFILES_RUN_OPENCODE_SETUP:-0}" && [[ "$OC_SUCCESS" == "0" ]]; then
  warn "Skipping OpenCode Web restart (config step failed or was skipped)"
fi

# Final phase: the earlier MCP, Codex and skills writers may rewrite native
# agent files. Reconcile upstream Context Mode hooks and bundled skills only
# after every other config writer has finished.
if [[ "$CONFIG_MODE" == "global" ]] && ! step_skipped context-mode &&
  [[ "${DOTFILES_RUN_CONTEXT_MODE_SETUP:-0}" == "1" ]]; then
  _context_mode_args=()
  if [[ "$COMMON_DRY_RUN" == "1" ]]; then
    _context_mode_args+=(--dry-run)
  fi
  run_step "Context Mode native client setup" python3 "$LIB_DIR/context_mode_native.py" ${_context_mode_args[@]+"${_context_mode_args[@]}"}
fi

if [[ "$FAILURES" -gt 0 ]]; then
  warn "Configuration complete with $FAILURES failures"
  exit 1
fi

ok "Configuration complete!"
exit 0
