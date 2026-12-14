#!/usr/bin/env bats

setup() {
  export REPO_ROOT="${BATS_TEST_DIRNAME%/scripts/lib/tests/shell}"
}

@test "tier detector precedence fixture passes" {
  run "$REPO_ROOT/scripts/lib/tests/test_tier_detect_precedence.sh"

  [ "$status" -eq 0 ]
  [[ "$output" == *"PASS: 27 tier precedence cases"* ]]
}
