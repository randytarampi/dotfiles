#!/usr/bin/env bash
set -euo pipefail

_SELF="$(readlink -f "${BASH_SOURCE[0]}" 2>/dev/null || echo "${BASH_SOURCE[0]}")"
SCRIPT_DIR="$(cd "$(dirname "$_SELF")" && pwd)"
LIB_DIR="$SCRIPT_DIR/lib"

# shellcheck disable=SC1091
source "$LIB_DIR/common.sh"
# shellcheck disable=SC1091
source "$LIB_DIR/common_args.sh"
export COMMON_USAGE="$0"
export COMMON_HELP_TEXT="Update system packages and toolchains across all packagers."
export COMMON_STRICT=1
parse_common_args "$@"
set -- ${COMMON_ARGS_REMAINING[@]+"${COMMON_ARGS_REMAINING[@]}"}
if (($# > 0)); then
  printf 'Error: unexpected operand: %s\n' "$1" >&2
  exit 2
fi
# shellcheck disable=SC1091
source "$LIB_DIR/env.sh"

load_env || warn "\$HOME/.env not found, skipping env load"

if [[ "${DOTFILES_RUN_UPDATE_SYSTEM_SETUP:-0}" != "1" ]]; then
  info "DOTFILES_RUN_UPDATE_SYSTEM_SETUP='${DOTFILES_RUN_UPDATE_SYSTEM_SETUP:-0}' — skipping system update"
  exit 0
fi

if [[ "$COMMON_DRY_RUN" == "1" ]]; then
  info "[DRY RUN] Would update: brew (macOS), apt/dnf/pacman (Linux), winget (Windows), npm globals, Paseo daemon, Plannotator, Paseo plugins, uv tools, pipx tools, pi, opencode, skills, junie, ollama models, omlx models"
  exit 0
fi

failures=0
warnings=0
ran_lanes=()
skipped_lanes=()
failed_lanes=()
warned_lanes=()

run_update() {
  local lane="$1"
  shift
  if "$@"; then
    ran_lanes+=("$lane")
  else
    failures=$((failures + 1))
    failed_lanes+=("$lane")
    warn "$lane update failed"
  fi
}

# shellcheck disable=SC2329
pull_ollama_models() {
  local failed=0 model
  while IFS= read -r model; do
    [[ -z "$model" ]] && continue
    if ! ollama pull "${model}:cloud"; then
      warn "ollama pull failed: ${model}:cloud"
      failed=1
    fi
  done < <(
    PYTHONPATH="$SCRIPT_DIR/lib" python3 -m ollama_cloud_models \
      --registry "$SCRIPT_DIR/../configs/opencode/ollama-cloud-models.json" \
      --pull-list
  )
  PYTHONPATH="$SCRIPT_DIR/lib" python3 -m ollama_cloud_models \
    --registry "$SCRIPT_DIR/../configs/opencode/ollama-cloud-models.json" \
    --cleanup || failed=1
  while IFS= read -r model; do
    [[ -z "$model" ]] && continue
    if ! ollama pull "$model"; then
      warn "ollama pull failed: $model"
      failed=1
    fi
  done < <(ollama list 2>/dev/null | awk 'NR>1 && $1 !~ /(:cloud|-cloud)$/ {print $1}')
  return "$failed"
}

platform="$(uname -s)"
is_windows=0
case "$platform" in
MINGW* | MSYS* | CYGWIN*) is_windows=1 ;;
esac

if [[ "$platform" == "Darwin" ]] && command -v brew >/dev/null 2>&1; then
  run_update "brew update" brew update
  run_update "brew upgrade" brew upgrade --yes
  run_update "brew cleanup" brew cleanup
  if brew doctor >/dev/null 2>&1; then
    info "brew doctor passed"
  else
    warn "brew doctor reported issues"
    warnings=$((warnings + 1))
    warned_lanes+=("brew doctor")
  fi
  if command -v python3 >/dev/null 2>&1; then
    run_update "Brewfile sync" python3 "$SCRIPT_DIR/sync-brewfiles.py" --auto
  else
    warn "python3 not found — skipping Brewfile sync"
    skipped_lanes+=("Brewfile sync")
  fi
else
  skipped_lanes+=("brew (macOS)")
fi

if [[ "$platform" == "Linux" && "$is_windows" == "0" ]]; then
  if command -v apt-get >/dev/null 2>&1; then
    run_update "apt" bash -c 'sudo apt-get update && sudo apt-get upgrade -y'
  elif command -v dnf >/dev/null 2>&1; then
    run_update "dnf" sudo dnf upgrade -y
  elif command -v pacman >/dev/null 2>&1; then
    run_update "pacman" sudo pacman -Syu --noconfirm
  else
    info "No known Linux package manager found — skipping system packages"
    skipped_lanes+=("Linux system packages")
  fi
else
  skipped_lanes+=("Linux system packages")
fi

if [[ "$is_windows" == "1" ]] && command -v winget >/dev/null 2>&1; then
  run_update "winget" winget upgrade --all --include-unknown --silent --accept-package-agreements --accept-source-agreements
else
  skipped_lanes+=("winget")
fi

if command -v npm >/dev/null 2>&1; then
  if [[ "$is_windows" == "1" ]]; then
    run_update "npm globals" npm update -g
  else
    run_update "npm globals" python3 "$SCRIPT_DIR/update-nvm-globals.py"
  fi
else
  skipped_lanes+=("npm globals")
fi

# The daemon keeps the Node binary and CLI version it launched with; restart it
# only behind the owner gate.
if command -v paseo >/dev/null 2>&1; then
  if paseo_daemon_state="$(python3 "$SCRIPT_DIR/configure-paseo-daemon.py" 2>&1)"; then
    info "$paseo_daemon_state"
    ran_lanes+=("Paseo daemon")
  else
    paseo_daemon_code=$?
    warn "$paseo_daemon_state"
    if [[ "$paseo_daemon_code" == "2" && "${DOTFILES_RUN_PASEO_DAEMON_SETUP:-0}" == "1" ]]; then
      run_update "Paseo daemon" python3 "$SCRIPT_DIR/configure-paseo-daemon.py" --apply
    else
      warn "Paseo daemon needs attention (drift or UNKNOWN); inspect with make paseo-daemon-check before restarting"
      warned_lanes+=("Paseo daemon")
    fi
  fi
else
  skipped_lanes+=("Paseo daemon")
fi

if [[ "${DOTFILES_RUN_PASEO_PLUGINS_SETUP:-0}" == "1" ]] && command -v paseo >/dev/null 2>&1; then
  # A failed daemon refresh or UNKNOWN Node identity leaves native plugin
  # operations unsafe even when their independent gate is enabled.
  if ! python3 "$SCRIPT_DIR/configure-paseo-daemon.py" >/dev/null 2>&1; then
    warn "Paseo daemon drift or unknown identity; skipping plugin changes"
    warned_lanes+=("Paseo plugins (daemon not current)")
    skipped_lanes+=("Paseo plugins" "Paseo plugin updates")
  elif python3 "$SCRIPT_DIR/install-paseo-plugins.py" --apply; then
    ran_lanes+=("Paseo plugins")
    run_update "Paseo plugin updates" paseo plugin update --all --yes
  else
    failures=$((failures + 1))
    failed_lanes+=("Paseo plugins")
    warn "Paseo plugin reconciliation failed; skipping native plugin updates"
    skipped_lanes+=("Paseo plugin updates")
  fi
else
  skipped_lanes+=("Paseo plugins")
fi

if [[ "${DOTFILES_RUN_PLANNOTATOR_SETUP:-0}" == "1" ]]; then
  run_update "Plannotator" bash "$SCRIPT_DIR/update-plannotator.sh" --strict
else
  skipped_lanes+=("Plannotator")
fi

if command -v uv >/dev/null 2>&1; then
  run_update "uv tools" uv tool upgrade --all
else
  skipped_lanes+=("uv tools")
fi

if command -v pipx >/dev/null 2>&1; then
  run_update "pipx tools" pipx upgrade-all
else
  skipped_lanes+=("pipx tools")
fi

if command -v pi >/dev/null 2>&1; then
  run_update "pi" pi update --all
else
  skipped_lanes+=("pi")
fi

if [[ "${DOTFILES_RUN_OPENCODE_TOOLS_SETUP:-0}" == "1" ]]; then
  if ! "$SCRIPT_DIR/install-opencode-v2.sh"; then
    failures=$((failures + 1))
    failed_lanes+=("opencode install/verify")
  else
    # Managed-binary upgrade: in non-login contexts a PATH v1 must never
    # receive `opencode upgrade` (paths.sh is not sourced chezmoi-side).
    # Managed binary resolver; see scripts/lib/opencode_bin.sh.
    # shellcheck disable=SC1091  # repo lint does not feed sourced libs as inputs.
    source "$SCRIPT_DIR/lib/opencode_bin.sh"
    managed_bin="$(opencode_managed_bin)"
    if [[ -z "$managed_bin" ]]; then
      failures=$((failures + 1))
      failed_lanes+=("opencode managed binary unresolved after install/verify")
    elif ! "$managed_bin" upgrade; then
      failures=$((failures + 1))
      failed_lanes+=("opencode upgrade")
    elif ! upgraded_version_output="$("$managed_bin" --version 2>&1)"; then
      # A CLI printing a valid-looking version but exiting nonzero is not proof.
      failures=$((failures + 1))
      failed_lanes+=("opencode post-upgrade probe command failed")
    elif ! opencode_bin_output_is_stable_v2 "$upgraded_version_output"; then
      failures=$((failures + 1))
      failed_lanes+=("opencode post-upgrade probe")
    elif ! {
      # Render to a FILE, then execute the file: a stdin-executed script
      # consumes its own stdin stream and silently loses heredoc sections
      # (the per-spec plugin checks and later loop bodies) — deployed
      # chezmoi scripts run as files, so only this lane had the hazard.
      # X's must END the mktemp template: BSD mktemp (owner hosts) does not
      # substitute X's followed by a suffix and instead creates/reuses the
      # literal-named file, which intermittently fails later runs
      # ("File exists") and empties the render target.
      rendered_plugins="$(mktemp "${TMPDIR:-/tmp}/opencode-update-plugins.XXXXXX")"
      pipeline_rc=0
      DOTFILES_RUN_OPENCODE_TOOLS_SETUP=1 DOTFILES_RUN_OPENCODE_PLUGIN_UPDATE=1 \
        chezmoi execute-template --source "$(dirname "$SCRIPT_DIR")" \
        <"$SCRIPT_DIR/../.chezmoiscripts/run_onchange_07-install-opencode-plugins.sh.tmpl" \
        >"$rendered_plugins" &&
        bash "$rendered_plugins" || pipeline_rc=$?
      rm -f "$rendered_plugins" 2>/dev/null
      (exit "$pipeline_rc")
    }; then
      failures=$((failures + 1))
      failed_lanes+=("opencode plugins")
    else
      ran_lanes+=("opencode")
      ran_lanes+=("opencode plugins")
      run_update "opencode marketplace" python3 "$SCRIPT_DIR/update-opencode-marketplace.py"
    fi
  fi
else
  skipped_lanes+=("opencode")
fi

if [[ "${DOTFILES_RUN_SKILLS_SETUP:-0}" == "1" ]]; then
  run_update "skills" python3 "$SCRIPT_DIR/configure-skills.py" --update
else
  skipped_lanes+=("skills")
fi

if command -v junie >/dev/null 2>&1; then
  # The bundled JetBrains runtime's AutoUpdateService has failed its TLS
  # check against a healthy public chain (recorded 2026-11-03: PKIX with the
  # shipped runtime cacerts) while the shim's own --force path downloads the
  # channel installer through curl with system trust. One forced reinstall
  # restores an intact runtime store; after it, plain updates pass. This
  # stays a bounded single fallback: the lane still fails honestly when the
  # forced path fails too.
  if junie update; then
    ran_lanes+=("junie")
  elif junie update --force; then
    ran_lanes+=("junie")
    info "junie update recovered via forced channel reinstall"
  else
    failures=$((failures + 1))
    failed_lanes+=("junie")
    warn "junie update failed"
  fi
else
  info "junie not found — skipping"
  skipped_lanes+=("junie")
fi

if command -v ollama >/dev/null 2>&1; then
  if ollama list >/dev/null 2>&1; then
    run_update "ollama models" pull_ollama_models
  else
    warn "ollama daemon unreachable — skipping model pulls"
    skipped_lanes+=("ollama models")
  fi
else
  skipped_lanes+=("ollama models")
fi

verify_omlx_models() {
  local base_url="${OMLX_BASE_URL:-http://${OMLX_HOST:-127.0.0.1}:${OMLX_PORT:-8000}}"
  local auth_args=()
  if [[ -n "${OMLX_API_KEY:-}" ]]; then
    auth_args=(-H "Authorization: Bearer ${OMLX_API_KEY}")
  fi
  if ! curl -fsS --max-time 3 "${base_url%/}/health" "${auth_args[@]+${auth_args[@]}}" >/dev/null; then
    warn "omlx daemon unreachable — skipping model verification"
    skipped_lanes+=("omlx models")
    return 0
  fi
  if ! curl -fsS --max-time 3 "${base_url%/}/v1/models" "${auth_args[@]+${auth_args[@]}}" >/dev/null; then
    warn "omlx model catalogue unavailable — skipping model verification"
    skipped_lanes+=("omlx models")
    return 0
  fi
  if python3 "$SCRIPT_DIR/check-model-drift.py"; then
    ok "omlx models verified"
    ran_lanes+=("omlx models")
  else
    warn "omlx model drift found; re-download missing models at ${base_url%/}/admin"
    warned_lanes+=("omlx models")
  fi
  return 0
}

if [[ "${DOTFILES_RUN_OMLX_SETUP:-0}" == "1" ]]; then
  verify_omlx_models
else
  skipped_lanes+=("omlx models")
fi

summary="System update complete.\n\nRan: ${ran_lanes[*]:-none}\nSkipped: ${skipped_lanes[*]:-none}\nWarned (${warnings}): ${warned_lanes[*]:-none}\nFailed (${failures}): ${failed_lanes[*]:-none}"
if [[ "$failures" -gt 0 ]]; then
  warn "$summary"
else
  ok "$summary"
fi
if [[ "$failures" -gt 0 ]]; then
  exit 1
fi
exit 0
