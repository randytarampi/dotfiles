"""Effective local-context contract shared by Pi and OpenCode.

An architecture maximum, a server's configured window, a client ceiling and an
actual admitted request are four different numbers. Consumers must advertise
the tightest value they can prove:

1. the model's native context, when the selected engine reports it;
2. the owner's explicit per-host client ceiling;
3. a configured backend server cap, such as ``OLLAMA_CONTEXT_LENGTH``;
4. a conservative fallback when native context is unknown.

This module never raises a server limit, never treats an architecture maximum
as output budget and never reads host credentials.
"""

import os

DEFAULT_CLIENT_CONTEXT_CEILING = 131072
UNKNOWN_CONTEXT_FALLBACK = 32768
MIN_CLIENT_CONTEXT_CEILING = 2048
OUTPUT_RESERVE_TOKENS = 8192
MAX_OUTPUT_TOKENS = 32768
CLIENT_CONTEXT_ENV = "DOTFILES_LOCAL_CONTEXT_CEILING"
OLLAMA_CONTEXT_ENV = "OLLAMA_CONTEXT_LENGTH"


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
    Invalid nonpositive or nonnumeric values warn and fall back to the
    default. Viable small ceilings (8K, 16K) are honoured; a positive value
    below the usable minimum is rejected rather than silently increased.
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
    if value < MIN_CLIENT_CONTEXT_CEILING:
        raise ValueError(
            f"{CLIENT_CONTEXT_ENV}={value} is below the usable "
            f"{MIN_CLIENT_CONTEXT_CEILING}-token minimum"
        )
    return value


def ollama_server_cap(environ=None, default=DEFAULT_CLIENT_CONTEXT_CEILING):
    """Resolve the configured Ollama daemon context cap.

    ``OLLAMA_CONTEXT_LENGTH`` is a server setting, not a client preference. A
    missing or invalid value keeps the documented client default.
    """
    environ = environ if environ is not None else os.environ
    value = positive_int(environ.get(OLLAMA_CONTEXT_ENV))
    return value if value is not None else default


def resolve_context_window(native, ceiling):
    """Advertise min(native, ceiling), with a conservative unknown fallback."""
    native_value = positive_int(native) or UNKNOWN_CONTEXT_FALLBACK
    resolved_ceiling = positive_int(ceiling) or DEFAULT_CLIENT_CONTEXT_CEILING
    return min(native_value, resolved_ceiling)


def resolve_local_context(
    native,
    client_ceiling=None,
    server_cap=None,
    default_ceiling=DEFAULT_CLIENT_CONTEXT_CEILING,
):
    """Advertise the tightest of native, client ceiling and server cap.

    An explicit client ceiling never wins over a smaller configured server
    cap. When neither cap is supplied the documented default applies.
    """
    # The per-client default applies even when the daemon has a larger cap.
    # Only an explicit positive client setting may raise that default.
    client_cap = positive_int(client_ceiling) or positive_int(default_ceiling)
    server_limit = positive_int(server_cap)
    caps = [cap for cap in (client_cap, server_limit) if cap is not None]
    ceiling = min(caps) if caps else DEFAULT_CLIENT_CONTEXT_CEILING
    return resolve_context_window(native, ceiling)


def resolve_output_tokens(context_window, native_output=None):
    """Resolve a safe output budget from the effective context window.

    Reserves 8K when the context is large enough; for short windows it leaves
    at least half the window for input. A reported native output cap is always
    an upper bound and is never raised to a preferred minimum.
    """
    context = positive_int(context_window) or UNKNOWN_CONTEXT_FALLBACK
    reserve = min(OUTPUT_RESERVE_TOKENS, max(0, context // 2))
    budget = max(1, context - reserve)
    budget = min(MAX_OUTPUT_TOKENS, budget)
    native_limit = positive_int(native_output)
    if native_limit is not None:
        budget = min(budget, native_limit)
    return max(1, budget)
