#!/usr/bin/env bash
set -euo pipefail

# Resolve real script location (works when invoked via symlink from ~/bin/)
_SELF="$(readlink -f "${BASH_SOURCE[0]}" 2>/dev/null || echo "${BASH_SOURCE[0]}")"
SCRIPT_DIR="$(cd "$(dirname "$_SELF")" && pwd)"
LIB_DIR="$SCRIPT_DIR/lib"

source "$LIB_DIR/common.sh"
source "$LIB_DIR/common_args.sh"

COMMON_DRY_RUN="${COMMON_DRY_RUN:-0}"

MANIFEST="$LIB_DIR/lint-tools.json"
TOOLS_DIR="${DOTFILES_LINT_TOOLS_DIR:-$HOME/.local/share/dotfiles/tools}"

usage() {
  cat <<'USAGE'
Usage: install-lint-tools.sh [--check] [--dry-run] [--help]

Install the pinned shellcheck, shfmt and actionlint binaries used by
`make lint` and CI, so every consumer runs identical versions.

Options:
  --check     Verify the installed versions match the manifest; no download.
  --dry-run   Show what would be installed.
  --help      Show this help.
USAGE
}

CHECK=0
while (($#)); do
  case "$1" in
  --check) CHECK=1 ;;
  --dry-run)
    COMMON_DRY_RUN=1
    export COMMON_DRY_RUN
    ;;
  --help | -h)
    usage
    exit 0
    ;;
  *)
    err "Unknown argument: $1"
    usage >&2
    exit 2
    ;;
  esac
  shift
done

if ! command -v python3 >/dev/null 2>&1; then
  die "python3 is required to read $MANIFEST"
fi

case "$(uname -s)" in
Darwin) os=darwin ;;
Linux) os=linux ;;
*)
  die "Unsupported operating system: $(uname -s)"
  ;;
esac
case "$(uname -m)" in
arm64 | aarch64) arch=arm64 ;;
x86_64 | amd64) arch=x86_64 ;;
*)
  die "Unsupported architecture: $(uname -m)"
  ;;
esac
platform="$os-$arch"

manifest_value() {
  python3 - "$MANIFEST" "$1" "$2" "$platform" <<'PY'
import json, sys
path, tool, field, platform = sys.argv[1:5]
data = json.load(open(path))["tools"][tool]
if field in ("version", "archive", "binary"):
    value = data[field]
else:
    value = data["platforms"][platform][field]
print(value.replace("{version}", data["version"]))
PY
}

manifest_tools() {
  python3 - "$MANIFEST" <<'PY'
import json, sys
print(" ".join(sorted(json.load(open(sys.argv[1]))["tools"])))
PY
}

sha256_of() {
  if command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$1" | awk '{print $1}'
  else
    sha256sum "$1" | awk '{print $1}'
  fi
}

installed_version() {
  case "$1" in
  shellcheck) "$TOOLS_DIR/shellcheck" --version 2>/dev/null | awk '/version:/ {print $2; exit}' ;;
  shfmt) "$TOOLS_DIR/shfmt" --version 2>/dev/null | head -1 | sed 's/^v//' ;;
  actionlint) "$TOOLS_DIR/actionlint" --version 2>/dev/null | head -1 | sed 's/^v//' ;;
  esac
}

failures=0
for tool in $(manifest_tools); do
  want="$(manifest_value "$tool" version)"
  if [[ "$CHECK" == "1" ]]; then
    have="$(installed_version "$tool" || true)"
    if [[ "$have" == "$want" ]]; then
      ok "$tool $want"
    else
      warn "$tool expected $want, found ${have:-<absent>}"
      failures=$((failures + 1))
    fi
    continue
  fi

  if [[ "$COMMON_DRY_RUN" == "1" ]]; then
    info "[dry-run] Would install $tool $want for $platform into $TOOLS_DIR"
    continue
  fi

  have="$(installed_version "$tool" || true)"
  if [[ "$have" == "$want" ]]; then
    info "$tool $want already installed"
    continue
  fi

  url="$(manifest_value "$tool" url)"
  want_sha="$(manifest_value "$tool" sha256)"
  archive="$(manifest_value "$tool" archive)"
  binary_template="$(manifest_value "$tool" binary)"

  mkdir -p "$TOOLS_DIR"
  chmod 0755 "$TOOLS_DIR"
  work="$(mktemp -d "${TMPDIR:-/tmp}/lint-tools.XXXXXX")"
  trap 'rm -rf "$work"' EXIT

  info "Downloading $tool $want ($platform)"
  curl -fsSL "$url" -o "$work/download"
  got_sha="$(sha256_of "$work/download")"
  if [[ "$got_sha" != "$want_sha" ]]; then
    die "Checksum mismatch for $tool: expected $want_sha, got $got_sha"
  fi

  bin_rel="${binary_template//\{version\}/$want}"
  case "$archive" in
  binary)
    cp "$work/download" "$work/$bin_rel"
    ;;
  tar.xz)
    tar -xJf "$work/download" -C "$work"
    ;;
  tar.gz)
    tar -xzf "$work/download" -C "$work"
    ;;
  *)
    die "Unsupported archive type for $tool: $archive"
    ;;
  esac

  if [[ ! -f "$work/$bin_rel" ]]; then
    die "$tool binary not found in archive at $bin_rel"
  fi
  cp "$work/$bin_rel" "$TOOLS_DIR/$tool.new"
  chmod 0755 "$TOOLS_DIR/$tool.new"
  mv "$TOOLS_DIR/$tool.new" "$TOOLS_DIR/$tool"

  installed="$(installed_version "$tool" || true)"
  if [[ "$installed" != "$want" ]]; then
    die "$tool installed but reports ${installed:-<nothing>} instead of $want"
  fi
  ok "$tool $want installed"
done

if [[ "$CHECK" == "1" && "$failures" -gt 0 ]]; then
  exit 1
fi
info "Pinned lint tools are available in $TOOLS_DIR"
