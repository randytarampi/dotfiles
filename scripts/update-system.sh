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
  info "[DRY RUN] Would update: brew (macOS), apt/dnf/pacman (Linux), winget (Windows), npm globals, Paseo daemon, Plannotator, Paseo plugin updates, gated Paseo plugin reconcile, uv tools, pipx tools, gated uvx MCP cache warm, ungated Paseo plugin check, pi, opencode, skills, junie, ollama models, omlx models"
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

# shellcheck disable=SC2329
paseo_daemon_state() {
  # 0 = running, 1 = confirmed stopped, 2 = state unavailable. A stopped daemon
  # is a legitimate skip; an unreadable status is not evidence of anything, so
  # the caller warns instead of treating it as stopped.
  python3 - <<'PY'
import json
import subprocess

try:
    result = subprocess.run(
        ["paseo", "status", "--json"], capture_output=True, text=True, timeout=20
    )
    status = json.loads(result.stdout or "{}") if result.returncode == 0 else None
except (OSError, subprocess.SubprocessError, ValueError):
    raise SystemExit(2)
if not isinstance(status, dict):
    raise SystemExit(2)
state = status.get("localDaemon")
if not isinstance(state, str):
    raise SystemExit(2)
if state == "running":
    raise SystemExit(0)
if state in {"stopped", "not_running", "not running", "inactive"}:
    raise SystemExit(1)
raise SystemExit(2)
PY
}

# shellcheck disable=SC2329
paseo_stale_agent_paths() {
  # Read-only. Paseo stores each agent's MCP launch command at creation time,
  # and the shared-browser plugin records the daemon's own Node binary, which
  # on macOS is a versioned Homebrew Cellar path. Report records that still
  # point at a Cellar binary that no longer exists. Repairing them is an
  # offline, owner-run procedure (docs/paseo.md): a live daemon keeps its own
  # copy and snapshots streaming agents, so an in-place rewrite is lost or
  # races the daemon.
  local agents_dir="${PASEO_HOME:-$HOME/.paseo}/agents"
  [[ -d "$agents_dir" ]] || return 0
  python3 - "$agents_dir" <<'PY'
import json
import os
import re
import sys

AGENTS = sys.argv[1]
CELLAR = re.compile(
    r"^(?:/opt/homebrew|/usr/local|/home/linuxbrew/\.linuxbrew)"
    r"/Cellar/(?P<formula>[^/]+)/[^/]+/(?P<rest>.+)$"
)


def commands(entry):
    """Yield (server, command) from the two documented MCP locations only."""
    config = entry.get("config")
    persistence = entry.get("persistence")
    metadata = persistence.get("metadata") if isinstance(persistence, dict) else None
    for container in (config, metadata):
        if not isinstance(container, dict):
            continue
        servers = container.get("mcpServers")
        if not isinstance(servers, dict):
            continue
        for name, server in servers.items():
            if isinstance(server, dict) and isinstance(server.get("command"), str):
                yield name, server["command"]


stale = set()
unreadable = 0
for directory, _, files in os.walk(AGENTS):
    for name in files:
        if not name.endswith(".json"):
            continue
        path = os.path.join(directory, name)
        try:
            with open(path) as handle:
                document = json.load(handle)
        except (OSError, ValueError):
            unreadable += 1
            continue
        if not isinstance(document, dict):
            unreadable += 1
            continue
        # One entry per record: a record that pins the same command in both
        # documented layouts is still one file for the operator to repair.
        if any(
            CELLAR.match(command) and not os.path.exists(command)
            for _, command in commands(document)
        ):
            stale.add(os.path.relpath(path, AGENTS))

if stale:
    print(
        f"{len(stale)} Paseo agent record(s) pin a removed Homebrew Node path: "
        + ", ".join(sorted(stale))
        + "; repair offline before the next daemon start (docs/paseo.md)"
    )
if unreadable:
    print(f"{unreadable} Paseo agent record(s) unreadable", file=sys.stderr)
sys.exit(1 if unreadable else 0)
PY
}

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
      warnings=$((warnings + 1))
      warned_lanes+=("Paseo daemon")
    fi
  fi
else
  skipped_lanes+=("Paseo daemon")
fi

# `paseo plugin update` prepares and builds a candidate revision before it
# checks whether that plugin is enabled (Paseo 0.22.4, server plugins/index.js),
# so even a disabled plugin can execute new unsandboxed build code. Routine
# passes therefore run only the read-only `--check`; applying updates stays
# behind DOTFILES_RUN_PASEO_PLUGINS_SETUP.
if command -v paseo >/dev/null 2>&1; then
  if ! python3 "$SCRIPT_DIR/configure-paseo-daemon.py" >/dev/null 2>&1; then
    warn "Paseo daemon drift or unknown identity; skipping plugin changes"
    warnings=$((warnings + 1))
    warned_lanes+=("Paseo plugins (daemon not current)")
    skipped_lanes+=("Paseo plugin check" "Paseo plugin updates" "Paseo plugins")
  else
    paseo_state=0
    paseo_daemon_state || paseo_state=$?
    case "$paseo_state" in
    0)
      run_update "Paseo plugin check" paseo plugin update --all --check
      if stale_paths="$(paseo_stale_agent_paths 2>&1)"; then
        if [[ -n "$stale_paths" ]]; then
          warn "$stale_paths"
          warnings=$((warnings + 1))
          warned_lanes+=("Paseo agent paths")
        fi
      else
        warn "Paseo agent record scan failed: ${stale_paths:-unreadable record}"
        warnings=$((warnings + 1))
        warned_lanes+=("Paseo agent paths")
      fi
      if [[ "${DOTFILES_RUN_PASEO_PLUGINS_SETUP:-0}" == "1" ]]; then
        if python3 "$SCRIPT_DIR/install-paseo-plugins.py" --apply; then
          ran_lanes+=("Paseo plugins")
          run_update "Paseo plugin updates" paseo plugin update --all --yes
        else
          failures=$((failures + 1))
          failed_lanes+=("Paseo plugins")
          warn "Paseo plugin reconciliation failed"
          skipped_lanes+=("Paseo plugin updates")
        fi
      else
        skipped_lanes+=("Paseo plugins" "Paseo plugin updates")
      fi
      ;;
    1)
      info "Paseo daemon is stopped; skipping plugin check and updates"
      skipped_lanes+=("Paseo plugin check" "Paseo plugin updates" "Paseo plugins")
      ;;
    *)
      warn "Paseo daemon state could not be verified; skipping plugin operations"
      warnings=$((warnings + 1))
      warned_lanes+=("Paseo plugins (daemon state unknown)")
      skipped_lanes+=("Paseo plugin check" "Paseo plugin updates" "Paseo plugins")
      ;;
    esac
  fi
else
  skipped_lanes+=("Paseo plugin check" "Paseo plugin updates" "Paseo plugins")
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

# shellcheck disable=SC2329
warm_uvx_mcp_caches() {
  # Only the audited Basic Memory shape is probed: `uvx --prerelease=allow
  # --from basic-memory==<x.y.z> basic-memory mcp`. Any other argv is an error
  # rather than a guess, so a mis-parsed token cannot report a warm cache. The
  # entry's declared environment is preserved except UV_OFFLINE, which is
  # removed for this one resolution; the probe runs `<binary> --version` and
  # requires the tool's own version line, so `uvx`'s own output cannot pass.
  local entry="$SCRIPT_DIR/../configs/mcp/basic-memory.json"
  [[ -f "$entry" ]] || return 0
  command -v uvx >/dev/null 2>&1 || return 0
  python3 - "$entry" <<'PY'
import json
import os
import re
import subprocess
import sys

SHAPE = re.compile(r"basic-memory==[0-9]+\.[0-9]+\.[0-9]+", re.ASCII)
try:
    entry = json.load(open(sys.argv[1]))
except (OSError, ValueError):
    print("Basic Memory MCP entry is unreadable", file=sys.stderr)
    raise SystemExit(1)

args = [str(argument) for argument in entry.get("args") or []]
if (
    entry.get("command") != "uvx"
    or args[:2] != ["--prerelease=allow", "--from"]
    or len(args) != 5
    or args[3] != "basic-memory"
    or args[4] != "mcp"
    or not SHAPE.fullmatch(args[2])
):
    print(
        "Basic Memory MCP argv is not the audited uvx shape; refusing to guess",
        file=sys.stderr,
    )
    raise SystemExit(1)

spec, binary = args[2], args[3]
env = dict(os.environ)
env.pop("UV_OFFLINE", None)
env.update({key: str(value) for key, value in (entry.get("env") or {}).items()})
env.pop("UV_OFFLINE", None)
try:
    result = subprocess.run(
        ["uvx", "--prerelease=allow", "--from", spec, binary, "--version"],
        env=env,
        capture_output=True,
        text=True,
        timeout=240,
        check=False,
    )
except (OSError, subprocess.SubprocessError):
    print(f"Basic Memory probe could not run ({spec})", file=sys.stderr)
    raise SystemExit(1)

version = spec.split("==", 1)[1]
# Parse stdout alone: a valid line without a trailing newline must not be
# merged with a stderr notice.
reported = re.search(
    r"^Basic Memory version: ([0-9]+\.[0-9]+\.[0-9]+)$", result.stdout, re.MULTILINE
)
if result.returncode or reported is None or reported.group(1) != version:
    print(
        f"Basic Memory probe failed ({spec}); offline startup was not verified",
        file=sys.stderr,
    )
    raise SystemExit(1)
print(f"uvx MCP cache warmed: {spec}")
PY
}

if [[ "${DOTFILES_RUN_MCP_SETUP:-0}" == "1" ]]; then
  if cache_state="$(warm_uvx_mcp_caches 2>&1)"; then
    if [[ -n "$cache_state" ]]; then
      info "$cache_state"
      ran_lanes+=("uvx MCP cache")
    fi
  else
    warn "$cache_state"
    warnings=$((warnings + 1))
    warned_lanes+=("uvx MCP cache")
  fi
else
  skipped_lanes+=("uvx MCP cache")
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
