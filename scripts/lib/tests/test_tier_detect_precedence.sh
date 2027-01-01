#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
DETECTOR="$ROOT/scripts/lib/tier_detect.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/tier-detect.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT HUP INT TERM
BIN="$TMP/bin"
mkdir -p "$BIN"

mkdir -p "$TMP/codex" "$TMP/claude"
cat >"$TMP/codex/codex" <<'STUB'
#!/bin/sh
exit 0
STUB
cat >"$TMP/claude/claude" <<'STUB'
#!/bin/sh
exit 0
STUB
cat >"$BIN/ollama" <<'STUB'
#!/bin/sh
[ "${OLLAMA_OK:-1}" = 1 ]
STUB
cat >"$BIN/curl" <<'STUB'
#!/bin/sh
[ "${OMLX_OK:-1}" = 1 ]
STUB
chmod +x "$BIN"/* "$TMP/codex/codex" "$TMP/claude/claude"

PATH="$BIN:/usr/bin:/bin"
export PATH
# shellcheck source=/dev/null
source "$DETECTOR"
info() { :; }
passed=0

check() {
  name="$1"
  expected="$2"
  shift 2
  case_path="$BIN:/usr/bin:/bin"
  for signal in "$@"; do
    case "$signal" in CLI_CODEX=1) case_path="$TMP/codex:$case_path" ;; CLI_CLAUDE=1) case_path="$TMP/claude:$case_path" ;; esac
  done
  # shellcheck disable=SC2016
  env -i PATH="$case_path" HOME="$TMP" "$@" bash -c 'source "$1"; info() { :; }; detect_tier TEST_OVERRIDE; printf "%s" "$TIER"' _ "$DETECTOR" >"$TMP/result"
  actual="$(cat "$TMP/result")"
  if [ "$actual" != "$expected" ]; then
    printf 'FAIL %s: expected %s, got %s\n' "$name" "$expected" "$actual" >&2
    exit 1
  fi
  passed=$((passed + 1))
}

check 'cloud all' ollama-chatgpt-anthropic OPENAI_API_KEY=x ANTHROPIC_API_KEY=x OLLAMA_API_KEY=x
check 'cloud pro' pro OPENAI_API_KEY=x MISTRAL_API_KEY=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa OLLAMA_API_KEY=x
check 'cloud openai' ollama-chatgpt OPENAI_API_KEY=x OLLAMA_API_KEY=x
check 'cloud mistral' ollama-mistral MISTRAL_API_KEY=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa OLLAMA_API_KEY=x
check 'cloud anthropic' anthropic ANTHROPIC_API_KEY=x OLLAMA_API_KEY=x
check 'cloud alone' ollama OLLAMA_API_KEY=x
check 'cloud pro us fallback' ollama-chatgpt OPENAI_API_KEY=x MISTRAL_API_KEY=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa OLLAMA_API_KEY=x DOTFILES_MISTRAL_REGION=us
check 'cloud mistral us fallback' ollama MISTRAL_API_KEY=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa OLLAMA_API_KEY=x DOTFILES_MISTRAL_REGION=us
check 'openai anthropic' chatgpt-anthropic OPENAI_API_KEY=x ANTHROPIC_API_KEY=x
check 'openai alone' chatgpt OPENAI_API_KEY=x
check 'anthropic alone' anthropic ANTHROPIC_API_KEY=x
check 'CLI only is not auth' local CLI_CODEX=1 CLI_CLAUDE=1 OLLAMA_API_KEY=
check 'mistral key alone' mistral MISTRAL_API_KEY=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
check 'local ollama' local
check 'default' local DOTFILES_USE_LOCAL_OLLAMA=0
check 'explicit override' custom TEST_OVERRIDE=custom OPENAI_API_KEY=x
check 'missing CLI' local DOTFILES_USE_LOCAL_OLLAMA=0
check 'ollama unavailable' local OLLAMA_OK=0
check 'omlx setup off' local DOTFILES_USE_LOCAL_OLLAMA=0 DOTFILES_RUN_OMLX_SETUP=0
check 'omlx health fails' local DOTFILES_USE_LOCAL_OLLAMA=0 DOTFILES_RUN_OMLX_SETUP=1 OMLX_OK=0
check 'ollama probe literal 1' local DOTFILES_USE_LOCAL_OLLAMA=1
check 'ollama true disables probe' local DOTFILES_USE_LOCAL_OLLAMA=true
check 'ollama 0 disables probe' local DOTFILES_USE_LOCAL_OLLAMA=0
check 'ollama selection true' local DOTFILES_USE_LOCAL_OLLAMA=1 DOTFILES_USE_LOCAL_OMLX=true
check 'omlx probe setup 1' local DOTFILES_USE_LOCAL_OLLAMA=0 DOTFILES_RUN_OMLX_SETUP=1
check 'omlx setup 0' local DOTFILES_USE_LOCAL_OLLAMA=0 DOTFILES_RUN_OMLX_SETUP=0
check 'omlx setup true disables probe' local DOTFILES_USE_LOCAL_OLLAMA=0 DOTFILES_RUN_OMLX_SETUP=true
check 'omlx selection 1' local DOTFILES_USE_LOCAL_OLLAMA=0 DOTFILES_RUN_OMLX_SETUP=1 DOTFILES_USE_LOCAL_OMLX=1
check 'omlx selection true' local DOTFILES_USE_LOCAL_OLLAMA=0 DOTFILES_RUN_OMLX_SETUP=1 DOTFILES_USE_LOCAL_OMLX=true
check 'omlx selection 0' local DOTFILES_USE_LOCAL_OLLAMA=0 DOTFILES_RUN_OMLX_SETUP=1 DOTFILES_USE_LOCAL_OMLX=0
check 'cloud beats local' chatgpt OPENAI_API_KEY=x DOTFILES_USE_LOCAL_OLLAMA=1
check 'cloud all keys US region falls back' ollama-chatgpt OPENAI_API_KEY=x OLLAMA_API_KEY=x MISTRAL_API_KEY=x DOTFILES_MISTRAL_REGION=us
check 'ollama+mistral US region falls back' ollama OLLAMA_API_KEY=x MISTRAL_API_KEY=x DOTFILES_MISTRAL_REGION=us
check 'invalid Mistral region does not select Mistral' local MISTRAL_API_KEY=x DOTFILES_MISTRAL_REGION=invalid
check 'contradictory cloud signals' ollama-chatgpt-anthropic OPENAI_API_KEY=x ANTHROPIC_API_KEY=x OLLAMA_API_KEY=x

# Pin the branch distinction that would regress if these two rules swapped.
check 'ollama-chatgpt negative regression' ollama-chatgpt OPENAI_API_KEY=x OLLAMA_API_KEY=x

# Exercise the shell fallback when python3 is unavailable (e.g. minimal PATH).
NOPY="$TMP/nopy"
mkdir -p "$NOPY"
for tool in dirname readlink tr; do
  tool_path="$(command -v "$tool" || true)"
  [[ -n "$tool_path" ]] && ln -s "$tool_path" "$NOPY/$tool"
done
check_shell_fallback() {
  name="$1"
  expected="$2"
  shift 2
  env -i PATH="$NOPY" HOME="$TMP" "$@" /bin/bash -c "source \"\$1\"; info() { :; }; detect_tier TEST_OVERRIDE; printf \"%s\" \"\$TIER\"" _ "$DETECTOR" >"$TMP/fallback-result"
  actual="$(cat "$TMP/fallback-result")"
  if [ "$actual" != "$expected" ]; then
    printf 'FAIL shell fallback %s: expected %s, got %s\n' "$name" "$expected" "$actual" >&2
    exit 1
  fi
  passed=$((passed + 1))
}
check_shell_fallback 'no-python pro' pro OPENAI_API_KEY=x MISTRAL_API_KEY=x OLLAMA_API_KEY=x
check_shell_fallback 'no-python pro US fallback' ollama-chatgpt OPENAI_API_KEY=x MISTRAL_API_KEY=x OLLAMA_API_KEY=x DOTFILES_MISTRAL_REGION=us
check_shell_fallback 'no-python ollama+mistral US fallback' ollama OLLAMA_API_KEY=x MISTRAL_API_KEY=x DOTFILES_MISTRAL_REGION=us

check_table() {
  table="$1"
  awk -F '|' '/Available signals \(first matching rule wins\)/ { in_table=1; next } in_table && /^\|---/ { next } in_table && /^\|/ { gsub(/^[[:space:]]+|[[:space:]]+$/, "", $2); gsub(/^[[:space:]]+|[[:space:]]+$/, "", $3); if ($2 != "") { print $2 "\t" $3; count++; if (count == 12) exit } }' "$table" >"$TMP/rows"
  expected_labels='Ollama Cloud + OpenAI + Anthropic
Ollama Cloud + OpenAI + Mistral, without Anthropic
Ollama Cloud + OpenAI, without Mistral or Anthropic
Ollama Cloud + Mistral, without OpenAI
Ollama Cloud + Anthropic, without OpenAI or Mistral
Ollama Cloud alone or Mistral unavailable in region
OpenAI + Anthropic, without Ollama Cloud
OpenAI alone or OpenAI + Mistral, without Ollama Cloud
Anthropic alone
Mistral alone
Eligible Ollama or gated oMLX local engine
No qualifying signals'
  expected_tiers='ollama-chatgpt-anthropic
pro
ollama-chatgpt
ollama-mistral
anthropic
ollama
chatgpt-anthropic
chatgpt
anthropic
mistral
local
local'
  index=0
  while IFS="$(printf '\t')" read -r label tier; do
    index=$((index + 1))
    expected_label="$(printf '%s\n' "$expected_labels" | sed -n "${index}p")"
    expected_tier="$(printf '%s\n' "$expected_tiers" | sed -n "${index}p")"
    if [ "$label" != "$expected_label" ] || [ "$tier" != "\`$expected_tier\`" ]; then
      printf 'FAIL docs row %s (%s): expected %s, actual %s\n' "$index" "$label" "$expected_tier" "$tier" >&2
      return 1
    fi
  done <"$TMP/rows"
  if [ "$index" -ne 12 ]; then
    printf 'FAIL docs table: expected 12 rows, actual %s\n' "$index" >&2
    return 1
  fi
}

check_table "$ROOT/docs/tiers.md"
{
  printf 'Shifted prose before the table.\n'
  cat "$ROOT/docs/tiers.md"
} >"$TMP/tiers-shifted.md"
check_table "$TMP/tiers-shifted.md"
# shellcheck disable=SC2016
sed 's/^| Ollama Cloud + OpenAI, without Mistral or Anthropic | `ollama-chatgpt` |$/| Ollama Cloud + OpenAI, without Mistral or Anthropic | `ollama-chatgpt-anthropic` |/' "$ROOT/docs/tiers.md" >"$TMP/tiers-mutated.md"
if cmp -s "$ROOT/docs/tiers.md" "$TMP/tiers-mutated.md"; then
  printf 'FAIL table mutation did not change the labelled row\n' >&2
  exit 1
fi
if check_table "$TMP/tiers-mutated.md" >"$TMP/mutation.out" 2>&1; then
  printf 'FAIL table mutation was not detected\n' >&2
  exit 1
fi
grep -F "docs row 3 (Ollama Cloud + OpenAI, without Mistral or Anthropic): expected ollama-chatgpt, actual \`ollama-chatgpt-anthropic\`" "$TMP/mutation.out" >/dev/null
printf 'PASS: %s tier precedence cases\n' "$passed"
