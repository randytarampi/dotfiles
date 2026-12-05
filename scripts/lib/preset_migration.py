"""Compatibility migrations for preset and tier names."""

RETIRED_LOCAL_PRESETS = frozenset({"local-mini", "local-nano", "local-pro"})

TIER_VALUE_MIGRATIONS = {
    "openai": "omo-slim-openai",
    "thirtydollars": "omo-slim-thirty-dollars",
    "opencode-zen-free": "omo-slim-opencode-zen-free",
    "local-mini": "local",
    "local-nano": "local",
    "local-pro": "local",
}


def migrate_preset_value(value: str) -> str:
    """Return the current preset name for a legacy or current value."""
    return TIER_VALUE_MIGRATIONS.get(value, value)
