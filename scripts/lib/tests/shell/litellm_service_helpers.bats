#!/usr/bin/env bats

setup() {
  LIB="$(cd "$BATS_TEST_DIRNAME/../.." && pwd)/litellm_service.sh"
  export HOME="$BATS_TEST_TMPDIR/home"
  mkdir -p "$HOME"
  export LITELLM_PORT=4000
  die() {
    echo "die: $*" >&2
    return 1
  }
  # shellcheck source=/dev/null
  source "$LIB"
}

write_definition() {
  local port="$1"
  mkdir -p "$HOME/Library/LaunchAgents" "$HOME/.config/systemd/user"
  printf '%s\n' "<string>exec launch \"/x/litellm\" $port</string>" \
    >"$HOME/Library/LaunchAgents/com.litellm.proxy.plist"
  printf '%s\n' "ExecStart=/bin/bash -c 'launch \"/x/litellm\" $port'" \
    >"$HOME/.config/systemd/user/litellm.service"
}

stub_curl() {
  local body="$1" status="${2:-0}"
  mkdir -p "$BATS_TEST_TMPDIR/bin"
  cat >"$BATS_TEST_TMPDIR/bin/curl" <<EOF
#!/usr/bin/env bash
cat <<'BODY'
$body
BODY
exit $status
EOF
  chmod +x "$BATS_TEST_TMPDIR/bin/curl"
  PATH="$BATS_TEST_TMPDIR/bin:$PATH"
  export PATH
}

stub_slow_curl() {
  local body="$1" status="${2:-0}" delay="${3:-2}"
  mkdir -p "$BATS_TEST_TMPDIR/bin"
  cat >"$BATS_TEST_TMPDIR/bin/curl" <<EOF
#!/usr/bin/env bash
sleep $delay
cat <<'BODY'
$body
BODY
exit $status
EOF
  chmod +x "$BATS_TEST_TMPDIR/bin/curl"
  PATH="$BATS_TEST_TMPDIR/bin:$PATH"
  export PATH
}

stub_uname() {
  local os="$1"
  mkdir -p "$BATS_TEST_TMPDIR/bin"
  printf '#!/usr/bin/env bash\nprintf "%%s\\n" "%s"\n' "$os" \
    >"$BATS_TEST_TMPDIR/bin/uname"
  chmod +x "$BATS_TEST_TMPDIR/bin/uname"
  PATH="$BATS_TEST_TMPDIR/bin:$PATH"
  export PATH
}

now_ms() { python3 -c 'import time; print(int(time.monotonic() * 1000))'; }

@test "definition port is read from the macOS plist" {
  stub_uname Darwin
  write_definition 4321

  [ "$(litellm_service_definition_port)" = "4321" ]
}

@test "definition port is read from the Linux unit" {
  stub_uname Linux
  write_definition 4321

  [ "$(litellm_service_definition_port)" = "4321" ]
}

@test "missing definition fails the requirement check" {
  run litellm_service_require_definition

  [ "$status" -ne 0 ]
}

@test "definition port mismatch fails the requirement check" {
  write_definition 4321

  run litellm_service_require_definition

  [ "$status" -ne 0 ]
}

@test "matching definition passes the requirement check" {
  write_definition 4000

  run litellm_service_require_definition

  [ "$status" -eq 0 ]
}

@test "readiness accepts the proxy readiness body" {
  stub_curl '{"status":"healthy","db":"connected"}'

  run litellm_wait_ready 4000 2

  [ "$status" -eq 0 ]
}

@test "readiness rejects a bare success body from another listener" {
  stub_curl 'ok'

  run litellm_wait_ready 4000 1

  [ "$status" -ne 0 ]
}

@test "readiness rejects an unhealthy proxy body" {
  stub_curl '{"status":"unhealthy","db":"disconnected"}'

  run litellm_wait_ready 4000 1

  [ "$status" -ne 0 ]
}

@test "readiness requires the database state too" {
  stub_curl '{"status":"healthy"}'

  run litellm_wait_ready 4000 1

  [ "$status" -ne 0 ]
}

@test "definition lookup ignores a custom XDG_CONFIG_HOME" {
  stub_uname Linux
  export XDG_CONFIG_HOME="$BATS_TEST_TMPDIR/xdg"
  write_definition 4555

  [ "$(litellm_service_definition_port)" = "4555" ]
}

@test "readiness stops when a slow request exhausts the deadline" {
  stub_slow_curl 'unreachable' 7 2
  start=$(now_ms)

  run litellm_wait_ready 4000 1

  elapsed_ms=$(($(now_ms) - start))
  [ "$status" -ne 0 ]
  [ "$elapsed_ms" -lt 3500 ]
}

@test "readiness rejects a body that arrives after the deadline" {
  stub_slow_curl '{"status":"healthy","db":"connected"}' 0 2
  start=$(now_ms)

  run litellm_wait_ready 4000 1

  elapsed_ms=$(($(now_ms) - start))
  [ "$status" -ne 0 ]
  [ "$elapsed_ms" -lt 3500 ]
}

@test "readiness fails when the port never answers" {
  stub_curl 'unreachable' 7

  run litellm_wait_ready 4000 1

  [ "$status" -ne 0 ]
}

@test "deploy entry points generate config before starting the proxy" {
  ROOT="$(cd "$BATS_TEST_DIRNAME/../../../.." && pwd)"

  grep -q -- '"$CONFIGURE_SCRIPT" --config-only' \
    "$ROOT/.chezmoiscripts/run_onchange_15-litellm.sh.tmpl"
  grep -q -- 'configure-litellm.py" --config-only' "$ROOT/scripts/configure-all.sh"
  grep -q -- '--require-ready --port "${LITELLM_PORT:-4000}"' \
    "$ROOT/.chezmoiscripts/run_onchange_15-litellm.sh.tmpl"
  grep -q -- '--require-ready --port "${LITELLM_PORT:-4000}"' \
    "$ROOT/scripts/configure-all.sh"
  grep -q 'litellm_service_require_definition' \
    "$ROOT/.chezmoiscripts/run_onchange_15-litellm.sh.tmpl"
  grep -q 'litellm_service_require_definition' "$ROOT/scripts/configure-all.sh"
}

@test "symlinked Darwin definition is refused before parsing" {
  stub_uname Darwin
  mkdir -p "$HOME/Library/LaunchAgents"
  target="$BATS_TEST_TMPDIR/external.plist"
  printf '%s
' '<string>exec launch "/x/litellm" 4000</string>' >"$target"
  ln -s "$target" "$HOME/Library/LaunchAgents/com.litellm.proxy.plist"

  run litellm_service_require_definition
  [ "$status" -ne 0 ]
  [[ "$output" == *symlink* ]]
}

@test "symlinked Linux unit is refused before parsing" {
  stub_uname Linux
  mkdir -p "$HOME/.config/systemd/user"
  target="$BATS_TEST_TMPDIR/external.service"
  printf '%s
' 'ExecStart=launch "/x/litellm" 4000' >"$target"
  ln -s "$target" "$HOME/.config/systemd/user/litellm.service"

  run litellm_service_require_definition
  [ "$status" -ne 0 ]
  [[ "$output" == *symlink* ]]
}

@test "deploy writers refuse symlinked definitions before writing" {
  root="$(cd "$BATS_TEST_DIRNAME/../../../.." && pwd)"
  run grep -q 'unit path contains a symlink' "$root/.chezmoiscripts/run_onchange_15-litellm.sh.tmpl"
  [ "$status" -eq 0 ]
  run grep -q 'LaunchAgent path contains a symlink' "$root/.chezmoiscripts/run_onchange_15-litellm.sh.tmpl"
  [ "$status" -eq 0 ]
}

@test "symlinked Darwin service parent is refused" {
  stub_uname Darwin
  mkdir -p "$BATS_TEST_TMPDIR/real"
  ln -s "$BATS_TEST_TMPDIR/real" "$HOME/Library"

  run litellm_service_require_definition
  [ "$status" -ne 0 ]
  [[ "$output" == *symlink* ]]
}

@test "symlinked Linux service parent is refused" {
  stub_uname Linux
  mkdir -p "$BATS_TEST_TMPDIR/real"
  ln -s "$BATS_TEST_TMPDIR/real" "$HOME/.config"

  run litellm_service_require_definition
  [ "$status" -ne 0 ]
  [[ "$output" == *symlink* ]]
}
