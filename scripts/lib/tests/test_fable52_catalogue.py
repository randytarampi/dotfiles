"""Offline contract for the optional direct Anthropic Fable 5.2 candidate.

Authenticated Messages API and client request semantics require owner-host tests.
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
FABLE = "anthropic/claude-fable-5-2"


def read_json(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def test_fable_52_exists_only_in_the_direct_anthropic_allowlist():
    anthropic = read_json("configs/opencode/anthropic-models.json")["models"]
    registry = read_json("configs/opencode/oh-my-opencode-slim.json")
    groups = read_json("configs/junie/model-groups.json")["groups"]

    assert anthropic["claude-fable-5-2"] == {"name": "claude-fable-5-2"}
    assert "claude-mythos-5-2" not in anthropic
    assert FABLE not in json.dumps(registry)
    assert "claude-fable-5-2" not in json.dumps(groups)
    assert "claude-mythos-5-2" not in json.dumps(groups)
