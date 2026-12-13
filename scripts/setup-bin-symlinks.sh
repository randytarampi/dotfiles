#!/usr/bin/env bash
set -euo pipefail

# Compatibility entrypoint for callers that still invoke the historical path.
# Resolve the real script location without relying on GNU `readlink -f`, which
# the BSD readlink shipped with macOS does not provide.
_SELF="${BASH_SOURCE[0]}"
while [ -L "$_SELF" ]; do
  _DIR="$(cd -P "$(dirname "$_SELF")" && pwd)"
  _SELF="$(readlink "$_SELF")"
  case "$_SELF" in
  /*) ;;
  *) _SELF="$_DIR/$_SELF" ;;
  esac
done
SCRIPT_DIR="$(cd -P "$(dirname "$_SELF")" && pwd)"
exec python3 "$SCRIPT_DIR/setup-bin-symlinks.py" "$@"
