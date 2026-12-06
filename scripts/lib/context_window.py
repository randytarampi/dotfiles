"""Effective local-context contract shared by Pi and OpenCode.

An architecture maximum, a server's configured window, a client ceiling and an
actual admitted request are four different numbers. Consumers must advertise
the tightest value they can prove:

1. the model's native context, when the selected engine reports it;
2. the owner's explicit per-host client ceiling;
3. a conservative fallback when native context is unknown.

This module never raises a server limit, never treats an architecture maximum
as output budget and never reads host credentials.
"""

import os

DEFAULT_CLIENT_CONTEXT_CEILING = 131072
UNKNOWN_CONTEXT_FALLBACK = 32768
MIN_OUTPUT_TOKENS = 4096
OUTPUT_RESERVE_TOKENS = 8192
MAX_OUTPUT_TOKENS = 32768
CLIENT_CONTEXT_ENV = "DOTFILES_LOCAL_CONTEXT_CEILING"


def _warn(message):
    try:
        import logger
    except Exception:  # pragma: no cover - logger import is best effort.
        return
    logger.warning(message)


def positive_int(value):
    """Return a positive int for an int-like value, else None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    text = str(value).strip()
    if not text.isdigit():
        return None
    parsed = int(text)
    return parsed if parsed > 0 else None


def configured_client_ceiling(default=DEFAULT_CLIENT_CONTEXT_CEILING, environ=None):
    """Resolve the per-host client ceiling from the environment.

    ``default`` may be None to distinguish "unset" from an explicit ceiling.
    Invalid or below-floor values fall back to the default or the safe floor
    rather than silently creating an unusable window.
    """
    environ = environ if environ is not None else os.environ
    raw = environ.get(CLIENT_CONTEXT_ENV)
    if raw is None or not str(raw).strip():
        return default
    value = positive_int(raw)
    if value is None:
        _warn(
            f"{CLIENT_CONTEXT_ENV}={raw!r} is not a positive integer; using {default}"
        )
        return default
    if value < UNKNOWN_CONTEXT_FALLBACK:
        _warn(
            f"{CLIENT_CONTEXT_ENV}={value} is below the {UNKNOWN_CONTEXT_FALLBACK}-token "
            "safe floor; using the floor"
        )
        return UNKNOWN_CONTEXT_FALLBACK
    return value


def resolve_context_window(native, ceiling):
    """Advertise min(native, ceiling), with a conservative unknown fallback."""
    native_value = positive_int(native) or UNKNOWN_CONTEXT_FALLBACK
    resolved_ceiling = positive_int(ceiling) or DEFAULT_CLIENT_CONTEXT_CEILING
    return min(native_value, resolved_ceiling)


def resolve_output_tokens(context_window, native_output=None):
    """Resolve a safe output budget from the effective context window.

    Keeps the established 8K reserve and 32K cap, and never exceeds a reported
    native output limit. A context window is not an output budget.
    """
    context = positive_int(context_window) or UNKNOWN_CONTEXT_FALLBACK
    budget = max(MIN_OUTPUT_TOKENS, context - OUTPUT_RESERVE_TOKENS)
    budget = min(MAX_OUTPUT_TOKENS, budget)
    native_limit = positive_int(native_output)
    if native_limit is not None:
        budget = min(budget, native_limit)
    return max(MIN_OUTPUT_TOKENS, budget)
