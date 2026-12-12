#!/usr/bin/env bash
set -euo pipefail

# Compatibility entrypoint for callers that still invoke the historical path.
# Resolve the real script location so a symlinked invocation still finds the
# Python implementation next to this file.
_SELF="$(readlink -f "${BASH_SOURCE[0]}" 2>/dev/null || echo "${BASH_SOURCE[0]}")"
SCRIPT_DIR="$(cd "$(dirname "$_SELF")" && pwd)"
exec python3 "$SCRIPT_DIR/setup-bin-symlinks.py" "$@"
