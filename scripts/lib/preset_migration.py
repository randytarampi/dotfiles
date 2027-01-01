"""Compatibility migrations for preset and tier names."""

RETIRED_LOCAL_PRESETS = frozenset({"local-mini", "local-nano", "local-pro"})

RETIRED_RENAMED_PRESETS = {
    "plus": "chatgpt",
    "plus-anthropic": "chatgpt-anthropic",
    "pro-plus": "ollama-chatgpt",
    "pro-plus-anthropic": "ollama-chatgpt-anthropic",
}

TIER_VALUE_MIGRATIONS = {
    "openai": "omo-slim-openai",
    "thirtydollars": "omo-slim-thirty-dollars",
    "opencode-zen-free": "omo-slim-opencode-zen-free",
    "local-mini": "local",
    "local-nano": "local",
    "local-pro": "local",
    **RETIRED_RENAMED_PRESETS,
}

_RETIRED_PRESET_HINTS = {
    "plus": "'chatgpt' (OpenAI-only) or 'ollama-chatgpt' (cross-provider)",
    "plus-anthropic": "'chatgpt-anthropic'",
    "pro-plus": "'ollama-chatgpt'",
    "pro-plus-anthropic": "'ollama-chatgpt-anthropic'",
}


def migrate_preset_value(value: str) -> str:
    """Return the current preset name for a legacy or current value."""
    return TIER_VALUE_MIGRATIONS.get(value, value)


def retired_preset_message(value: str):
    """Return the fail-early hint for an unmigrated retired preset, else None."""
    hint = _RETIRED_PRESET_HINTS.get(value)
    if hint is None:
        return None
    return f"Preset '{value}' was retired: run 'make migrate' or select {hint}"
