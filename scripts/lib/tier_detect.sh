#!/usr/bin/env bash

# tier_detect.sh — Shared conservative tier auto-detection.
#
# Usage:
#   source "${LIB_DIR}/tier_detect.sh"
#   detect_tier DOTFILES_OPENCODE_TIER
#   # Sets: TIER and diagnostic _has_* signals
#
# Explicit env vars count as configured direct-provider credentials only.
# PATH executables (codex/claude) are not authentication evidence, and an
# unknown/unqualified preset is never treated as ready.

_tier_detect_script_dir() {
  local source_path="${BASH_SOURCE[0]}"
  if command -v readlink >/dev/null 2>&1; then
    source_path="$(readlink -f "$source_path" 2>/dev/null || echo "$source_path")"
  fi
  cd "$(dirname "$source_path")" >/dev/null 2>&1 && pwd
}

detect_tier() {
  local override_var="${1:-DOTFILES_OPENCODE_TIER}"
  local override_value="${!override_var:-}"
  local script_dir

  TIER="local"
  _has_openai=false
  _has_anthropic=false
  _has_ollama_cloud=false
  _has_mistral=false
  _has_ollama=false
  _has_omlx=false

  if [[ -n "${OPENAI_API_KEY:-}" ]]; then
    _has_openai=true
  fi
  if [[ -n "${ANTHROPIC_API_KEY:-}" ]]; then
    _has_anthropic=true
  fi
  if [[ -n "${OLLAMA_API_KEY:-}" ]]; then
    _has_ollama_cloud=true
  fi
  if [[ -n "${MISTRAL_API_KEY:-}" ]]; then
    _has_mistral=true
  fi
  local mistral_ready=false
  if [[ "$_has_mistral" == true ]]; then
    local _mistral_region
    _mistral_region="$(printf '%s' "${DOTFILES_MISTRAL_REGION:-global}" | tr '[:upper:]' '[:lower:]' | tr -d '[:space:]')"
    [[ -z "$_mistral_region" ]] && _mistral_region="global"
    if [[ "$_mistral_region" == "global" || "$_mistral_region" == "eu" || "$_mistral_region" == "us" ]]; then
      # US lacks mistral-large-4 required by mistral/pro/ollama-mistral presets.
      if [[ "$_mistral_region" != "us" ]]; then
        mistral_ready=true
      fi
    fi
  fi

  if [[ "${DOTFILES_USE_LOCAL_OLLAMA:-1}" == "1" ]] && command -v ollama >/dev/null 2>&1 && ollama list >/dev/null 2>&1; then
    _has_ollama=true
  fi
  if [[ "${DOTFILES_RUN_OMLX_SETUP:-0}" == "1" ]] && command -v curl >/dev/null 2>&1; then
    _omlx_base="${OMLX_BASE_URL:-http://${OMLX_HOST:-127.0.0.1}:${OMLX_PORT:-8000}}"
    _omlx_auth=()
    [[ -n "${OMLX_API_KEY:-}" ]] && _omlx_auth=(-H "Authorization: Bearer ${OMLX_API_KEY}")
    if curl -fsS --max-time 2 "${_omlx_base%/}/health" "${_omlx_auth[@]+${_omlx_auth[@]}}" >/dev/null 2>&1; then
      _has_omlx=true
    fi
  fi

  local local_ollama=false local_omlx=false
  if { [[ "$_has_ollama" == true ]] && [[ "${DOTFILES_USE_LOCAL_OLLAMA:-1}" =~ ^(1|true)$ ]]; }; then
    local_ollama=true
  fi
  if { [[ "$_has_omlx" == true ]] && [[ "${DOTFILES_USE_LOCAL_OMLX:-1}" =~ ^(1|true)$ ]]; }; then
    local_omlx=true
  fi

  if [[ -n "$override_value" ]]; then
    TIER="$override_value"
    info "Tier override from ${override_var}: $TIER"
  else
    script_dir="$(_tier_detect_script_dir)"
    if command -v python3 >/dev/null 2>&1 && [[ -f "$script_dir/provider_readiness.py" ]]; then
      local helper_args=(--tier)
      [[ "$local_ollama" == true ]] && helper_args+=(--has-local-ollama)
      [[ "$local_omlx" == true ]] && helper_args+=(--has-omlx)
      TIER="$(python3 "$script_dir/provider_readiness.py" "${helper_args[@]}" 2>/dev/null || echo local)"
    else
      # Conservative shell fallback; no PATH-executable OAuth fiction.
      if [[ "$_has_ollama_cloud" == true ]] && [[ "$_has_openai" == true ]] && [[ "$_has_anthropic" == true ]]; then
        TIER="ollama-chatgpt-anthropic"
      elif [[ "$_has_ollama_cloud" == true ]] && [[ "$_has_openai" == true ]] && [[ "$_has_mistral" == true ]] && [[ "$mistral_ready" == true ]]; then
        TIER="pro"
      elif [[ "$_has_ollama_cloud" == true ]] && [[ "$_has_openai" == true ]]; then
        TIER="ollama-chatgpt"
      elif [[ "$_has_ollama_cloud" == true ]] && [[ "$_has_mistral" == true ]] && [[ "$mistral_ready" == true ]] && [[ "$_has_openai" != true ]]; then
        TIER="ollama-mistral"
      elif [[ "$_has_ollama_cloud" == true ]] && [[ "$_has_anthropic" == true ]]; then
        TIER="anthropic"
      elif [[ "$_has_ollama_cloud" == true ]]; then
        TIER="ollama"
      elif [[ "$_has_openai" == true ]] && [[ "$_has_anthropic" == true ]]; then
        TIER="chatgpt-anthropic"
      elif [[ "$_has_openai" == true ]]; then
        TIER="chatgpt"
      elif [[ "$_has_anthropic" == true ]]; then
        TIER="anthropic"
      elif [[ "$_has_mistral" == true ]] && [[ "$mistral_ready" == true ]]; then
        TIER="mistral"
      else
        TIER="local"
      fi
    fi
  fi

  if [[ "$TIER" == "local" && "$local_ollama" != true && "$local_omlx" != true ]]; then
    info "Tier fallback: local is a fail-safe default, not a ready local engine; configure a provider credential or set an explicit DOTFILES_*_TIER override"
  fi
  info "Detected tier: $TIER (ollama_cloud: $_has_ollama_cloud, openai: $_has_openai, anthropic: $_has_anthropic, mistral: $_has_mistral, ollama: $_has_ollama, omlx: $_has_omlx)"
}
