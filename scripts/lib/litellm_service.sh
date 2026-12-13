#!/usr/bin/env bash

litellm_service_domain() { printf 'gui/%s\n' "${UID:-$(id -u)}"; }
litellm_service_plist() { printf '%s\n' "$HOME/Library/LaunchAgents/com.litellm.proxy.plist"; }
litellm_require_database_url() {
  [[ -n "${LITELLM_DATABASE_URL:-}${DATABASE_URL:-}" ]] || die "LITELLM_DATABASE_URL is required when LiteLLM is enabled"
}

litellm_prisma_schema_matches() {
  local venv="$1" source_schema="$2" packaged_schema="$3" temp_dir formatted result=1
  [[ -f "$packaged_schema" ]] || return 1
  temp_dir="$(mktemp -d "${TMPDIR:-/tmp}/dotfiles-prisma.XXXXXX")" || return 1
  formatted="$temp_dir/schema.prisma"
  if cp "$source_schema" "$formatted" &&
    PATH="$venv/bin:$PATH" "$venv/bin/prisma" format --schema "$formatted" >/dev/null 2>&1 &&
    cmp -s "$formatted" "$packaged_schema"; then
    result=0
  fi
  rm -f "$formatted"
  rmdir "$temp_dir" 2>/dev/null || true
  return "$result"
}

litellm_ensure_prisma_client() {
  local venv="${1:-}" python prisma schema packaged_schema
  python="$venv/bin/python"
  prisma="$venv/bin/prisma"
  if [[ ! -x "$python" ]]; then
    printf 'LiteLLM venv Python is unavailable for Prisma client check\n' >&2
    return 1
  fi
  schema="$("$python" -c 'import site; from pathlib import Path; print(next((str(path) for root in site.getsitepackages() for path in [Path(root) / "litellm_proxy_extras" / "schema.prisma"] if path.is_file()), ""))' 2>/dev/null)" || schema=""
  if [[ -z "$schema" || ! -f "$schema" ]]; then
    printf 'LiteLLM Prisma schema is unavailable; refusing to start\n' >&2
    return 1
  fi
  if [[ ! -x "$prisma" ]]; then
    printf 'LiteLLM Prisma CLI is unavailable; refusing to start\n' >&2
    return 1
  fi
  packaged_schema="$(dirname "$(dirname "$schema")")/prisma/schema.prisma"
  if "$python" -c 'from prisma import Prisma' >/dev/null 2>&1 &&
    litellm_prisma_schema_matches "$venv" "$schema" "$packaged_schema"; then
    return 0
  fi
  if ! PATH="$venv/bin:$PATH" "$prisma" generate --schema "$schema" >/dev/null 2>&1; then
    printf 'LiteLLM Prisma client generation failed; refusing to start\n' >&2
    return 1
  fi
  if ! "$python" -c 'from prisma import Prisma' >/dev/null 2>&1; then
    printf 'LiteLLM Prisma client remains unavailable after generation; refusing to start\n' >&2
    return 1
  fi
  if ! litellm_prisma_schema_matches "$venv" "$schema" "$packaged_schema"; then
    printf 'LiteLLM Prisma client schema still mismatches after generation; refusing to start\n' >&2
    return 1
  fi
}

litellm_service_env_sync() {
  local service_env="${1:-$HOME/.local/share/litellm/service.env}" tmp
  local LITELLM_MASTER_KEY="" LITELLM_PORT="" DISABLE_ADMIN_UI="" DATABASE_URL="" LITELLM_DATABASE_URL="" LITELLM_LOCAL_MODEL_COST_MAP="" SSL_CERT_FILE=""
  # Projection of litellm_config.APP_KEYS; parity is enforced by a regression test.
  local -a managed_client_keys=(
    LITELLM_OPENCODE_KEY LITELLM_PI_KEY LITELLM_PASEO_KEY LITELLM_OPENWEBUI_KEY LITELLM_JUNIE_KEY
    LITELLM_CODEX_KEY LITELLM_CLAUDE_KEY LITELLM_COPILOT_CLI_KEY
    LITELLM_JETBRAINS_KEY LITELLM_VSCODE_KEY LITELLM_CURSOR_KEY LITELLM_XCODE_KEY
  )
  local key
  for key in "${managed_client_keys[@]}"; do
    local "$key="
  done
  local GITHUB_COPILOT_TOKEN_DIR="" GITHUB_COPILOT_ACCESS_TOKEN_FILE="" GITHUB_COPILOT_API_KEY_FILE="" CHATGPT_TOKEN_DIR="" CHATGPT_AUTH_FILE=""
  local config_path
  config_path="$(dirname "$service_env")/config.yaml"
  # Provider credentials are exactly what the generated config references via
  # os.environ/<KEY>, so new providers need no edits here. Before the first
  # config write, fall back to the bootstrap set captured historically.
  local -a provider_keys=()
  if [[ -f "$config_path" ]]; then
    local ref
    while IFS= read -r ref; do
      [[ -n "$ref" ]] || continue
      case "$ref" in
      LITELLM_MASTER_KEY | LITELLM_PORT | DISABLE_ADMIN_UI | DATABASE_URL) continue ;;
      esac
      local managed=0
      for key in "${managed_client_keys[@]}"; do
        if [[ "$ref" == "$key" ]]; then
          managed=1
          break
        fi
      done
      [[ "$managed" == "1" ]] || provider_keys+=("$ref")
    done < <(
      grep -o 'os\.environ/[A-Z][A-Z0-9_]*' "$config_path" 2>/dev/null |
        sed 's|os\.environ/||' | sort -u
    )
  fi
  if [[ ! -f "$config_path" ]]; then
    provider_keys=(
      OMLX_API_KEY MERIDIAN_API_KEY OPENAI_API_KEY ANTHROPIC_API_KEY
      GEMINI_API_KEY OPENROUTER_API_KEY OPENCODE_API_KEY OLLAMA_API_KEY
    )
  fi
  mkdir -p "$(dirname "$service_env")"
  # Provider names are discovered from config.yaml; shadow each one locally
  # before sourcing either env file so values cannot persist in caller scope.
  local key
  for key in ${provider_keys[@]+"${provider_keys[@]}"}; do
    case "$key" in
    [A-Z][A-Z0-9_]*) local "$key" ;;
    *) continue ;;
    esac
  done
  local env_LITELLM_MASTER_KEY="" env_LITELLM_PORT="" env_DISABLE_ADMIN_UI="" env_DATABASE_URL="" env_LITELLM_DATABASE_URL="" env_LITELLM_LOCAL_MODEL_COST_MAP="" env_SSL_CERT_FILE=""
  local env_GITHUB_COPILOT_TOKEN_DIR="" env_GITHUB_COPILOT_ACCESS_TOKEN_FILE="" env_GITHUB_COPILOT_API_KEY_FILE="" env_CHATGPT_TOKEN_DIR="" env_CHATGPT_AUTH_FILE=""
  if [[ -f "$HOME/.env" ]]; then
    # shellcheck disable=SC1091
    source "$HOME/.env"
  fi
  env_LITELLM_MASTER_KEY="$LITELLM_MASTER_KEY"
  env_LITELLM_PORT="$LITELLM_PORT"
  env_DISABLE_ADMIN_UI="$DISABLE_ADMIN_UI"
  env_LITELLM_LOCAL_MODEL_COST_MAP="$LITELLM_LOCAL_MODEL_COST_MAP"
  env_DATABASE_URL="$DATABASE_URL"
  env_LITELLM_DATABASE_URL="$LITELLM_DATABASE_URL"
  env_GITHUB_COPILOT_TOKEN_DIR="$GITHUB_COPILOT_TOKEN_DIR"
  env_GITHUB_COPILOT_ACCESS_TOKEN_FILE="$GITHUB_COPILOT_ACCESS_TOKEN_FILE"
  env_GITHUB_COPILOT_API_KEY_FILE="$GITHUB_COPILOT_API_KEY_FILE"
  env_CHATGPT_TOKEN_DIR="$CHATGPT_TOKEN_DIR"
  env_CHATGPT_AUTH_FILE="$CHATGPT_AUTH_FILE"
  env_SSL_CERT_FILE="$SSL_CERT_FILE"
  # Capture provider credentials from ~/.env, then clear them so values
  # sourced from service.env below can never win; the captured HOME values
  # are restored afterwards.
  for key in ${provider_keys[@]+"${provider_keys[@]}"}; do
    case "$key" in
    [A-Z][A-Z0-9_]*) ;;
    *) continue ;;
    esac
    eval "local env_${key}=\"\${${key}-}\""
    unset "$key"
  done
  unset GITHUB_COPILOT_TOKEN_DIR GITHUB_COPILOT_ACCESS_TOKEN_FILE GITHUB_COPILOT_API_KEY_FILE CHATGPT_TOKEN_DIR CHATGPT_AUTH_FILE
  if [[ -f "$service_env" ]]; then
    # shellcheck disable=SC1090
    source "$service_env"
  fi
  for key in ${provider_keys[@]+"${provider_keys[@]}"}; do
    case "$key" in
    [A-Z][A-Z0-9_]*) unset "$key" ;;
    *) continue ;;
    esac
  done
  if [[ -n "$env_LITELLM_MASTER_KEY" ]]; then LITELLM_MASTER_KEY="$env_LITELLM_MASTER_KEY"; fi
  if [[ -n "$env_LITELLM_PORT" ]]; then LITELLM_PORT="$env_LITELLM_PORT"; fi
  if [[ -n "$env_DISABLE_ADMIN_UI" ]]; then DISABLE_ADMIN_UI="$env_DISABLE_ADMIN_UI"; fi
  if [[ -n "$env_DATABASE_URL" ]]; then DATABASE_URL="$env_DATABASE_URL"; fi
  if [[ -n "$env_LITELLM_DATABASE_URL" ]]; then DATABASE_URL="$env_LITELLM_DATABASE_URL"; fi
  GITHUB_COPILOT_TOKEN_DIR="$env_GITHUB_COPILOT_TOKEN_DIR"
  GITHUB_COPILOT_ACCESS_TOKEN_FILE="$env_GITHUB_COPILOT_ACCESS_TOKEN_FILE"
  GITHUB_COPILOT_API_KEY_FILE="$env_GITHUB_COPILOT_API_KEY_FILE"
  CHATGPT_TOKEN_DIR="$env_CHATGPT_TOKEN_DIR"
  CHATGPT_AUTH_FILE="$env_CHATGPT_AUTH_FILE"
  SSL_CERT_FILE="$env_SSL_CERT_FILE"
  for key in ${provider_keys[@]+"${provider_keys[@]}"}; do
    case "$key" in
    [A-Z][A-Z0-9_]*) ;;
    *) continue ;;
    esac
    eval "if [[ -n \"\$env_${key}\" ]]; then ${key}=\"\$env_${key}\"; fi"
  done
  LITELLM_PORT="${LITELLM_PORT:-4000}"
  # DB-free deployments cannot complete a UI login (it mints a DB-backed
  # session key), so the Admin UI is disabled by default to avoid a
  # confusing "Not connected to DB!" login error. The default always resets
  # to True unless LITELLM_DISABLE_ADMIN_UI overrides it. Set
  # LITELLM_DISABLE_ADMIN_UI=False in ~/.env to re-enable it.
  if [[ -n "${LITELLM_DISABLE_ADMIN_UI:-}" ]]; then
    DISABLE_ADMIN_UI="$LITELLM_DISABLE_ADMIN_UI"
  else
    DISABLE_ADMIN_UI="True"
  fi
  # The scrubbed launchd environment may not reach the public model cost map;
  # the bundled map avoids that remote-fetch stall class. It does not address
  # the separately measured /v1/models latency, which is associated with the
  # pinned Prisma sync-fallback path. Serve the bundled map unless overridden.
  # The captured env_ value survives service.env re-sourcing (the same name is
  # persisted, so an uncaptured read would be clobbered).
  if [[ -n "$env_LITELLM_LOCAL_MODEL_COST_MAP" ]]; then
    LITELLM_LOCAL_MODEL_COST_MAP="$env_LITELLM_LOCAL_MODEL_COST_MAP"
  else
    LITELLM_LOCAL_MODEL_COST_MAP="True"
  fi
  DEFAULT_MAX_LRU_CACHE_SIZE=4096
  if [[ -z "$LITELLM_MASTER_KEY" ]]; then
    command -v openssl >/dev/null 2>&1 || return 1
    local payload
    if ! payload="$(openssl rand -hex 32)" || [[ -z "$payload" ]]; then
      return 1
    fi
    LITELLM_MASTER_KEY="sk-${payload}"
  fi
  if [[ "$LITELLM_MASTER_KEY" != sk-* || ${#LITELLM_MASTER_KEY} -lt 16 ]]; then
    printf 'Invalid LiteLLM master key (masked): <set:%s>\n' "${#LITELLM_MASTER_KEY}" >&2
    return 1
  fi
  # A file-backed client key remains canonical when an older synchronizer
  # dropped its service.env entry. Reject differences rather than rotate a
  # valid consumer secret or silently replace user-owned material.
  local client_dir
  client_dir="$(dirname "$service_env")/clients"
  local client client_file file_value
  local private_mode
  if [[ -e "$client_dir" || -L "$client_dir" ]]; then
    if [[ -L "$client_dir" || ! -d "$client_dir" || ! -O "$client_dir" ]]; then
      printf 'Unsafe LiteLLM client directory path or ownership\n' >&2
      return 1
    fi
    private_mode="$(stat -c %a "$client_dir" 2>/dev/null || stat -f %Lp "$client_dir" 2>/dev/null)" || return 1
    if [[ "$private_mode" != "700" ]]; then
      printf 'Unsafe LiteLLM client directory permissions (expected 0700)\n' >&2
      return 1
    fi
  fi
  for key in "${managed_client_keys[@]}"; do
    client="${key#LITELLM_}"
    client="${client%_KEY}"
    client="$(printf '%s' "$client" | tr '[:upper:]_' '[:lower:]-')"
    client_file="$client_dir/$client.key"
    if [[ -L "$client_file" || (-e "$client_file" && ! -f "$client_file") ]]; then
      printf 'Unsafe LiteLLM client key path: %s\n' "$client" >&2
      return 1
    fi
    if [[ -f "$client_file" ]]; then
      if [[ ! -O "$client_file" || ! -r "$client_file" ]]; then
        printf 'Unsafe LiteLLM client key ownership or readability: %s\n' "$client" >&2
        return 1
      fi
      private_mode="$(stat -c %a "$client_file" 2>/dev/null || stat -f %Lp "$client_file" 2>/dev/null)" || return 1
      if [[ "$private_mode" != "600" ]]; then
        printf 'Unsafe LiteLLM client key permissions (expected 0600): %s\n' "$client" >&2
        return 1
      fi
      file_value="$(<"$client_file")"
      if [[ -n "$file_value" ]]; then
        if [[ -n "${!key}" && "${!key}" != "$file_value" ]]; then
          printf 'LiteLLM client key conflict: %s (service.env vs client file)\n' "$client" >&2
          return 1
        fi
        printf -v "$key" '%s' "$file_value"
      fi
    fi
  done
  # Optional SSL_CERT_FILE passthrough (set in ~/.env for corporate TLS
  # interception such as Cloudflare WARP). A broken value would break httpx's
  # TLS context for every upstream, so fail closed before writing service.env.
  if [[ -n "$SSL_CERT_FILE" ]]; then
    # httpx resolves this path in the service process, not in the caller's
    # shell. Refuse relative paths and malformed PEM before publishing the
    # service environment; a BEGIN marker alone is not a parseable CA.
    if [[ "$SSL_CERT_FILE" != /* || ! -f "$SSL_CERT_FILE" || ! -r "$SSL_CERT_FILE" ]]; then
      printf 'LiteLLM SSL_CERT_FILE must be an absolute readable file\n' >&2
      return 1
    fi
    if ! command -v openssl >/dev/null 2>&1 ||
      ! openssl x509 -in "$SSL_CERT_FILE" -noout >/dev/null 2>&1; then
      printf 'LiteLLM SSL_CERT_FILE is not a parseable X.509 PEM certificate\n' >&2
      return 1
    fi
  fi
  umask 077
  tmp="$(mktemp "${service_env}.tmp.XXXXXXXX")" || return 1
  {
    printf 'LITELLM_MASTER_KEY=%q\n' "$LITELLM_MASTER_KEY"
    printf 'LITELLM_PORT=%q\n' "$LITELLM_PORT"
    printf 'DISABLE_ADMIN_UI=%q\n' "$DISABLE_ADMIN_UI"
    printf 'LITELLM_LOCAL_MODEL_COST_MAP=%q\n' "$LITELLM_LOCAL_MODEL_COST_MAP"
    printf 'DEFAULT_MAX_LRU_CACHE_SIZE=%q\n' "$DEFAULT_MAX_LRU_CACHE_SIZE"
    [[ -n "$SSL_CERT_FILE" ]] && printf 'SSL_CERT_FILE=%q\n' "$SSL_CERT_FILE"
    [[ -n "$GITHUB_COPILOT_TOKEN_DIR" ]] && printf 'GITHUB_COPILOT_TOKEN_DIR=%q\n' "$GITHUB_COPILOT_TOKEN_DIR"
    [[ -n "$GITHUB_COPILOT_ACCESS_TOKEN_FILE" ]] && printf 'GITHUB_COPILOT_ACCESS_TOKEN_FILE=%q\n' "$GITHUB_COPILOT_ACCESS_TOKEN_FILE"
    [[ -n "$GITHUB_COPILOT_API_KEY_FILE" ]] && printf 'GITHUB_COPILOT_API_KEY_FILE=%q\n' "$GITHUB_COPILOT_API_KEY_FILE"
    [[ -n "$CHATGPT_TOKEN_DIR" ]] && printf 'CHATGPT_TOKEN_DIR=%q\n' "$CHATGPT_TOKEN_DIR"
    [[ -n "$CHATGPT_AUTH_FILE" ]] && printf 'CHATGPT_AUTH_FILE=%q\n' "$CHATGPT_AUTH_FILE"
    if [[ -n "$DATABASE_URL" ]]; then printf 'DATABASE_URL=%q\n' "$DATABASE_URL"; fi
    for key in ${provider_keys[@]+"${provider_keys[@]}"}; do
      case "$key" in
      [A-Z][A-Z0-9_]*) ;;
      *) continue ;;
      esac
      eval "if [[ -n \"\${${key}-}\" ]]; then printf '${key}=%q\\n' \"\${${key}}\"; fi"
    done
    for key in "${managed_client_keys[@]}"; do
      [[ -n "${!key}" ]] && printf '%s=%q\n' "$key" "${!key}"
    done
  } >"$tmp"
  chmod 600 "$tmp"
  if [[ -f "$service_env" ]] && cmp -s "$tmp" "$service_env"; then
    chmod 600 "$service_env"
    rm -f "$tmp"
  else mv "$tmp" "$service_env"; fi
}

litellm_service_stop() {
  local plist
  plist="$(litellm_service_plist)"
  [[ -f "$plist" ]] || return 0
  launchctl bootout "$(litellm_service_domain)/com.litellm.proxy" 2>/dev/null || true
}

litellm_service_start() {
  local domain plist bootstrap_ok=0 output
  LITELLM_SERVICE_ERROR=""
  domain="$(litellm_service_domain)"
  plist="$(litellm_service_plist)"
  [[ -f "$plist" ]] || {
    LITELLM_SERVICE_ERROR="LiteLLM plist missing: $plist"
    printf '%s\n' "$LITELLM_SERVICE_ERROR" >&2
    return 1
  }
  for _ in 1 2 3; do
    litellm_service_stop
    sleep 2
    if output="$(launchctl bootstrap "$domain" "$plist" 2>&1)" && launchctl print "$domain/com.litellm.proxy" >/dev/null 2>&1; then
      bootstrap_ok=1
      break
    fi
  done
  if [[ "$bootstrap_ok" != "1" ]]; then
    LITELLM_SERVICE_ERROR="Failed to bootstrap com.litellm.proxy after 3 attempts: $output"
    printf '%s\n' "$LITELLM_SERVICE_ERROR" >&2
    return 1
  fi
  launchctl kickstart -k "$domain/com.litellm.proxy" >/dev/null 2>&1 || true
  launchctl print "$domain/com.litellm.proxy" >/dev/null 2>&1
}

litellm_service_restart() { litellm_service_start; }

litellm_service_definition_symlinked() {
  local definition ancestors=()
  if [[ "$(uname)" == "Darwin" ]]; then
    definition="$(litellm_service_plist)"
    ancestors=("$HOME/Library" "$HOME/Library/LaunchAgents")
  else
    # Match the writer in run_onchange_15: it always writes under $HOME/.config.
    definition="$HOME/.config/systemd/user/litellm.service"
    ancestors=("$HOME/.config" "$HOME/.config/systemd" "$HOME/.config/systemd/user")
  fi
  [[ -L "$definition" ]] && return 0
  local ancestor
  for ancestor in "${ancestors[@]}"; do
    [[ -L "$ancestor" ]] && return 0
  done
  return 1
}

litellm_service_definition_port() {
  local definition
  if [[ "$(uname)" == "Darwin" ]]; then
    definition="$(litellm_service_plist)"
  else
    definition="$HOME/.config/systemd/user/litellm.service"
  fi
  litellm_service_definition_symlinked && return 0
  [[ -f "$definition" ]] || return 0
  sed -n 's/.*launch "[^"]*" \([0-9][0-9]*\).*/\1/p' "$definition" | head -1
}

litellm_service_require_definition() {
  local configured="${LITELLM_PORT:-4000}" defined definition
  if [[ "$(uname)" == "Darwin" ]]; then
    definition="$(litellm_service_plist)"
  else
    definition="$HOME/.config/systemd/user/litellm.service"
  fi
  if litellm_service_definition_symlinked; then
    die "LiteLLM service definition path contains a symlink; remove it and run make deploy"
  fi
  defined="$(litellm_service_definition_port)"
  if [[ -z "$defined" ]]; then
    die "LiteLLM service definition is missing or has no managed port; reinstall it with 'chezmoi state delete-bucket --bucket=scriptState && make deploy' (this re-runs the chezmoi scripts)"
  fi
  if [[ "$defined" != "$configured" ]]; then
    die "LiteLLM service definition was generated for port $defined but LITELLM_PORT is $configured; reinstall it with 'chezmoi state delete-bucket --bucket=scriptState && make deploy'"
  fi
}

litellm_now_ms() { python3 -c 'import time; print(int(time.monotonic() * 1000))'; }

# Poll the proxy's own readiness body, not just an HTTP 200 from any listener.
litellm_wait_ready() {
  local port="$1" timeout_seconds="${2:-60}" deadline_ms now_ms remaining_ms budget_ms budget_s body
  deadline_ms=$(($(litellm_now_ms) + timeout_seconds * 1000))
  while true; do
    now_ms=$(litellm_now_ms)
    remaining_ms=$((deadline_ms - now_ms))
    ((remaining_ms > 0)) || return 1
    budget_ms=$((remaining_ms < 3000 ? remaining_ms : 3000))
    budget_s=$(printf '%d.%03d' $((budget_ms / 1000)) $((budget_ms % 1000)))
    if body="$(curl -fsS --max-time "$budget_s" "http://127.0.0.1:${port}/health/readiness" 2>/dev/null)" &&
      printf '%s' "$body" | python3 -c 'import json, sys
try:
    payload = json.load(sys.stdin)
except ValueError:
    raise SystemExit(1)
raise SystemExit(
    0
    if payload.get("status") == "healthy" and payload.get("db") == "connected"
    else 1
)'; then
      if (($(litellm_now_ms) <= deadline_ms)); then return 0; fi
    fi
    now_ms=$(litellm_now_ms)
    remaining_ms=$((deadline_ms - now_ms))
    if ((remaining_ms > 1000)); then sleep 1; fi
  done
}
