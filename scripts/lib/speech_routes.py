"""Ordered speech-route decision for managed tools (#451).

The ladder is deliberately evidence-driven:

1. a local model served by the LiteLLM gateway;
2. the direct local engine, only when the gateway offers no speech route, the
   evidence is complete, and the owner enabled the fallback gate;
3. a hosted model, only when no engine on this machine has a model for the job.

Anything unknown - an unreachable or malformed inventory, a missing generated
configuration ledger, rejected credentials, timeouts, redirects or a failed
probe - fails closed. An unreachable engine is reported as unreachable, never
as absent. See the owner decisions recorded in the Wave 2 plan.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

GATE = "DOTFILES_USE_DIRECT_MEDIA_FALLBACK"
DEFAULT_CONFIG = "~/.local/share/litellm/config.yaml"


@dataclass(frozen=True)
class RouteDecision:
    stage: str
    endpoint: str | None = None
    key_reference: str | None = None
    reason: str = ""


def gate_enabled(environ=None):
    return (environ if environ is not None else os.environ).get(GATE, "0") == "1"


def local_audio_ids(models, operation=None):
    """Return the local engine's audio model ids, optionally for one operation."""
    types = {
        "stt": {"audio_stt"},
        "tts": {"audio_tts"},
    }.get(operation, {"audio_stt", "audio_tts"})
    return tuple(
        sorted(
            {
                str(item["name"])
                for item in models or []
                if isinstance(item, dict)
                and item.get("name")
                and item.get("model_type") in types
            }
        )
    )


def _matches(alias, local_ids, providers=()):
    if alias in local_ids:
        return True
    if "/" not in alias:
        return False
    prefix, name = alias.split("/", 1)
    return name in local_ids and (not providers or prefix in providers)


def served_audio_aliases(served, local_ids, providers=()):
    """Filter a served inventory to aliases in a local engine namespace."""
    if served is None:
        return None
    return tuple(
        sorted(
            alias
            for alias in served
            if isinstance(alias, str) and _matches(alias, local_ids, providers)
        )
    )


def ledger_audio_aliases(entries, local_ids):
    """Filter a schema-valid generated-config ledger to speech aliases."""
    if entries is None:
        return None
    aliases = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        name = entry.get("model_name")
        params = entry.get("litellm_params")
        if not isinstance(name, str) or not isinstance(params, dict):
            continue
        binding = params.get("model")
        if isinstance(binding, str):
            binding = binding.split("/", 1)[-1]
        if _matches(name, local_ids) or (
            isinstance(binding, str) and binding in local_ids
        ):
            aliases.append(name)
    return tuple(sorted(set(aliases)))


def read_ledger_audio_aliases(local_ids, config_path=None):
    """Read the generated-config ledger; None when it is missing or unreadable.

    The lenient previous-entries reader returns an empty list for a missing or
    malformed ledger, which would turn unknown evidence into a known-empty one
    and authorise a fallback. Parse the ledger strictly here instead.
    """
    import json

    from litellm_config import previous_entries_ledger_path

    path = Path(config_path or DEFAULT_CONFIG).expanduser()
    try:
        ledger = previous_entries_ledger_path(path)
        if not ledger.is_file():
            return None
        if path.is_file() and path.stat().st_mtime > ledger.stat().st_mtime:
            return None
        entries = json.loads(ledger.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError):
        return None
    if not isinstance(entries, list):
        return None
    if not all(
        isinstance(entry, dict)
        and isinstance(entry.get("model_name"), str)
        and entry.get("model_name")
        and isinstance(entry.get("litellm_params"), dict)
        and isinstance(entry["litellm_params"].get("model"), str)
        and entry["litellm_params"].get("model")
        for entry in entries
    ):
        return None
    return ledger_audio_aliases(entries, local_ids)


def choose_route(
    operation,
    *,
    proxy_mode,
    gate_on,
    gateway_speech=None,
    gateway_config_audio=None,
    local_ids=(),
    direct_endpoint=None,
    direct_key_reference=None,
    direct_reachable=True,
    allow_hosted=False,
    hosted_available=False,
    hosted_endpoint=None,
    hosted_key_reference=None,
):
    """Return the route decision for one speech operation.

    ``gateway_speech`` and ``gateway_config_audio`` are the served and
    generated-config aliases naming a local audio model; ``None`` means the
    evidence could not be established, which never authorises a fallback.
    """
    if not proxy_mode:
        if not direct_reachable:
            return RouteDecision(
                "refused",
                reason="local engine unreachable; not treated as absent",
            )
        if local_ids:
            return RouteDecision(
                "direct",
                direct_endpoint,
                direct_key_reference,
                "no gateway configured; direct local route",
            )
        if allow_hosted and hosted_available:
            if not gate_on:
                return RouteDecision(
                    "refused",
                    reason=f"no local model for {operation}; set {GATE}=1 to allow hosted routes",
                )
            return RouteDecision(
                "hosted",
                hosted_endpoint,
                hosted_key_reference,
                "no local model on this machine",
            )
        return RouteDecision(
            "refused", reason=f"no local model on this machine for {operation}"
        )

    if gateway_speech:
        # Positive served evidence is authoritative even when the generated
        # ledger could not be read.
        return RouteDecision("gateway", reason="gateway serves a speech route")
    if gateway_config_audio:
        # Positive generated-config evidence blocks a fallback; the consumer's
        # own qualification decides whether the served route works.
        return RouteDecision("gateway", reason="generated config lists a speech route")
    if gateway_speech is None or gateway_config_audio is None:
        return RouteDecision(
            "refused",
            reason="gateway speech inventory unavailable; refusing direct fallback",
        )
    if not gate_on:
        return RouteDecision(
            "refused",
            reason=f"gateway serves no speech route; set {GATE}=1 for the direct local fallback",
        )
    if not direct_reachable:
        return RouteDecision(
            "refused", reason="local engine unreachable; not treated as absent"
        )
    if local_ids:
        return RouteDecision(
            "direct",
            direct_endpoint,
            direct_key_reference,
            "gateway serves no speech route; gated direct fallback",
        )
    if allow_hosted and hosted_available:
        return RouteDecision(
            "hosted",
            hosted_endpoint,
            hosted_key_reference,
            "no local speech model",
        )
    return RouteDecision("refused", reason=f"no local speech model for {operation}")
