#!/usr/bin/env bats

setup() {
  export REPO_ROOT="${BATS_TEST_DIRNAME%/scripts/lib/tests/shell}"
  export NO_COLOR=1
  export HOME="$BATS_TEST_TMPDIR/home"
  mkdir -p "$HOME"
  # Optional lanes must not inherit the invoking host's gates; each test opts in
  # explicitly (or exercises the skipped path) with the stubs it provides.
  export DOTFILES_RUN_PLANNOTATOR_SETUP=0
  export DOTFILES_RUN_SKILLS_SETUP=0
  export DOTFILES_RUN_PASEO_PLUGINS_SETUP=0
  export DOTFILES_RUN_PASEO_DAEMON_SETUP=0
  export DOTFILES_RUN_OMLX_SETUP=0
  export DOTFILES_RUN_OPENCODE_PLUGIN_UPDATE=0
  # The uvx-MCP cache lane resolves real packages; keep the suite off it. The
  # Makefile loads ~/.env into the environment, so this must be explicit.
  export DOTFILES_RUN_MCP_SETUP=0
}

@test "update-system skips when its gate is disabled" {
  run env -u DOTFILES_RUN_UPDATE_SYSTEM_SETUP \
    bash "$REPO_ROOT/scripts/update-system.sh"

  [ "$status" -eq 0 ]
  [[ "$output" == *"skipping system update"* ]]
}

@test "update-system dry run is side-effect free" {
  run env DOTFILES_RUN_UPDATE_SYSTEM_SETUP=1 \
    bash "$REPO_ROOT/scripts/update-system.sh" --dry-run

  [ "$status" -eq 0 ]
  [[ "$output" == *"[DRY RUN] Would update"* ]]
}

setup_managed_opencode() {
  # Whole-script stub environment: every lane tool is a recording no-op stub
  # so the real update lane runs offline. The managed opencode lives in
  # $HOME/.opencode/bin (official-installer destination) while a stale v1
  # opencode shadows the front of PATH. python3/bash/chezmoi resolve REAL
  # (later PATH dirs); curl/brew are stubbed to protect network/registry.
  local bin="$BATS_TEST_TMPDIR/stubbin"
  mkdir -p "$bin" "$HOME/.opencode/bin" "$HOME/.config/opencode"
  # The CI job installs chezmoi into the runner's original $HOME/bin. Bats
  # switches HOME to an isolated test directory, and the explicit PATH below
  # omits the runner's bin directory. Keep the real template renderer available
  # without broadening PATH or mocking away the plugin-install integration.
  local chezmoi_bin
  chezmoi_bin="$(command -v chezmoi)" || {
    printf 'chezmoi is required for the OpenCode update integration test\\n' >&2
    return 1
  }
  ln -s "$chezmoi_bin" "$bin/chezmoi"
  # Stub nvm.sh so the npm-globals lane succeeds deterministically on any
  # host (a brew-nvm on the owner machine masked this in local runs).
  mkdir -p "$HOME/.nvm"
  cat >"$HOME/.nvm/nvm.sh" <<'NVMSH'
nvm() {
  case "$1 $2" in
    "version default") printf "v22.1.0\n" ;;
    "ls"*) printf "v22.1.0\nv20.11.0\n" ;;
    *) return 0 ;;
  esac
}
NVMSH
  chmod +x "$HOME/.nvm/nvm.sh"
  local tool
  # Script 07 invokes the OMO installer via npx or bunx; never let this
  # isolated update-lane test invoke a real package manager or the network.
  for tool in brew sudo apt-get apt dpkg dnf pacman winget npm npx bunx uv pipx pi junie ollama omllx curl paseo; do
    printf '#!/bin/sh\nprintf "%%s|%%s\\n" "$(basename "$0")" "$*" >> "%s"\nexit 0\n' "$BATS_TEST_TMPDIR/calls" >"$bin/$tool"
    chmod +x "$bin/$tool"
  done
  # PATH opencode: stale v1 shadow that records any invocation.
  printf '#!/bin/sh\nprintf "opencode 1.19.5\\n"\nprintf "%%s PATHV1 %%s\\n" "$(basename "$0")" "$*" >> "%s"\nexit 0\n' "$BATS_TEST_TMPDIR/calls" >"$bin/opencode"
  chmod +x "$bin/opencode"
  # Managed v2 binary: records, answers probes and plugin checks.
  printf '#!/bin/sh\nprintf "%%s MANAGED %%s\\n" "$(basename "$0")" "$*" >> "%s"\nif [ "$1" = --version ]; then printf "opencode v2.2.5\\n"; exit 0; fi\nif [ "$1" = plugin ] && [ "$2" = check ]; then n="$3"; n="${n%%@latest}"; n="${n%%#*}"; n="${n##*/}"; printf "%%s 2.2.5 (current)\\n" "$n"; exit 0; fi\ncat >/dev/null\nexit 0\n' "$BATS_TEST_TMPDIR/calls" >"$HOME/.opencode/bin/opencode"
  chmod +x "$HOME/.opencode/bin/opencode"
  : >"$BATS_TEST_TMPDIR/calls"
}

@test "opencode upgrade lane uses the managed binary, never the PATH v1" {
  setup_managed_opencode
  run env DOTFILES_RUN_UPDATE_SYSTEM_SETUP=1 DOTFILES_RUN_OPENCODE_TOOLS_SETUP=1 \
    PATH="$BATS_TEST_TMPDIR/stubbin:$HOME/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin" \
    bash "$REPO_ROOT/scripts/update-system.sh"
  if [ "$status" -ne 0 ]; then
    # DIAG7: the update lane swallowed this lane's failure on CI-only hosts;
    # print the captured output and the failure tail so the failing lane and
    # its reason are visible in the runner log. Remove once green everywhere.
    printf 'DIAG7 status=%s\n' "$status" >&3
    printf 'DIAG7 output:\n%s\n' "$output" >&3
  fi
  [ "$status" -eq 0 ]
  calls="$(cat "$BATS_TEST_TMPDIR/calls")"
  [[ "$calls" == *"MANAGED upgrade"* ]]
  [[ "$calls" == *"MANAGED --version"* ]]
  if grep -q "PATHV1 upgrade" "$BATS_TEST_TMPDIR/calls"; then
    printf 'unexpected PATH v1 upgrade\n' >&2
    return 1
  fi
  # Install-time adds ran through the managed binary (update gate still off:
  # adds + version probes only, no update rechecks by design).
  [[ "$calls" == *"MANAGED plugin add"* ]]
  if grep -q "MANAGED plugin update" "$BATS_TEST_TMPDIR/calls"; then
    printf 'unexpected plugin update with the update gate off\n' >&2
    return 1
  fi
  [[ "$output" == *"Failed (0): none"* ]]

  # Same environment with the plugin-update gate on: adds + per-spec checks
  # + updates + convergence rechecks, all managed, still no PATH v1.
  : >"$BATS_TEST_TMPDIR/calls"
  run env DOTFILES_RUN_UPDATE_SYSTEM_SETUP=1 DOTFILES_RUN_OPENCODE_TOOLS_SETUP=1 \
    DOTFILES_RUN_OPENCODE_PLUGIN_UPDATE=1 \
    PATH="$BATS_TEST_TMPDIR/stubbin:$HOME/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin" \
    bash "$REPO_ROOT/scripts/update-system.sh"
  [ "$status" -eq 0 ]
  calls="$(cat "$BATS_TEST_TMPDIR/calls")"
  [[ "$calls" == *"MANAGED plugin check"* ]]
  [[ "$calls" == *"MANAGED plugin update"* ]]
  ! grep -q "PATHV1 plugin" "$BATS_TEST_TMPDIR/calls"
}

@test "opencode lane fails closed when the managed install cannot be proved" {
  setup_managed_opencode
  rm -f "$HOME/.opencode/bin/opencode"
  # A PATH binary that cannot answer --version (rather than no binary) keeps the
  # fixture hermetic: the installer must fail closed and never run the upgrade,
  # and nothing falls through to a real opencode on the developer host.
  printf '#!/bin/sh\nexit 1\n' >"$BATS_TEST_TMPDIR/stubbin/opencode"
  chmod +x "$BATS_TEST_TMPDIR/stubbin/opencode"
  run env DOTFILES_RUN_UPDATE_SYSTEM_SETUP=1 DOTFILES_RUN_OPENCODE_TOOLS_SETUP=1 \
    PATH="$BATS_TEST_TMPDIR/stubbin:$HOME/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin" \
    bash "$REPO_ROOT/scripts/update-system.sh"

  [ "$status" -eq 1 ]
  [[ "$output" == *"opencode install/verify"* ]]
  if grep -q "PATHV1 upgrade" "$BATS_TEST_TMPDIR/calls"; then
    printf 'unexpected PATH v1 upgrade\n' >&2
    return 1
  fi
  ! grep -q "MANAGED upgrade" "$BATS_TEST_TMPDIR/calls"
}

@test "opencode lane rejects a failed version probe that prints valid-looking v2" {
  setup_managed_opencode
  cat >"$HOME/.opencode/bin/opencode" <<'SH'
#!/bin/sh
if [ "$1" = "--version" ]; then
  printf 'opencode v2.2.5\n'
  [ ! -f "$HOME/.opencode/upgrade-completed" ] || exit 7
  exit 0
fi
if [ "$1" = "upgrade" ]; then
  touch "$HOME/.opencode/upgrade-completed"
  exit 0
fi
exit 0
SH
  chmod +x "$HOME/.opencode/bin/opencode"

  run env DOTFILES_RUN_UPDATE_SYSTEM_SETUP=1 DOTFILES_RUN_OPENCODE_TOOLS_SETUP=1 \
    PATH="$BATS_TEST_TMPDIR/stubbin:$HOME/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin" \
    bash "$REPO_ROOT/scripts/update-system.sh"

  [ "$status" -eq 1 ]
  [[ "$output" == *"opencode post-upgrade probe command failed"* ]]
  [ -f "$HOME/.opencode/upgrade-completed" ]
}

@test "opencode lane records a failing managed upgrade as a failure" {
  setup_managed_opencode
  printf '#!/bin/sh\nif [ "$1" = --version ]; then printf "opencode v2.2.5\\n"; exit 0; fi\nexit 1\n' >"$HOME/.opencode/bin/opencode"
  chmod +x "$HOME/.opencode/bin/opencode"
  run env DOTFILES_RUN_UPDATE_SYSTEM_SETUP=1 DOTFILES_RUN_OPENCODE_TOOLS_SETUP=1 \
    PATH="$BATS_TEST_TMPDIR/stubbin:$HOME/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin" \
    bash "$REPO_ROOT/scripts/update-system.sh"

  [ "$status" -eq 1 ]
  [[ "$output" == *"opencode upgrade"* ]]
  if grep -q "PATHV1 upgrade" "$BATS_TEST_TMPDIR/calls"; then
    printf 'unexpected PATH v1 upgrade\n' >&2
    return 1
  fi
}
