"""Read-only composition of local speech and multimodal route discovery."""

import dataclasses
import os
import shutil

import local_engines
import media_probe
import tier_resolve
from ai_models import is_ollama_decision_model_name

SPEECH_TYPES = {"audio_stt", "audio_tts", "audio_sts"}
NON_CHAT_TYPES = SPEECH_TYPES | {
    "embedding",
    "reranker",
    "decision",
    "conversion",
    "unknown",
}
NON_CHAT_CAPABILITIES = {"stt", "tts", "embedding", "reranker", "decision"}


@dataclasses.dataclass(frozen=True)
class MediaRoute:
    operation: str
    provider: str
    model: str
    kind: str
    endpoint: str
    state: str
    reason: str
    features: dict


@dataclasses.dataclass(frozen=True)
class MediaRoutes:
    stt: object
    tts: tuple
    vision: tuple
    acoustic: tuple

    def as_dict(self):
        return dataclasses.asdict(self)


def _route(
    operation, provider, model, kind, endpoint, state, reason, vision=None, audio=None
):
    return MediaRoute(
        operation,
        provider,
        model,
        kind,
        endpoint or "",
        state,
        reason,
        {"image": vision, "audio": audio, "video": None},
    )


def _loopback_endpoint(endpoint_info):
    if not endpoint_info or not endpoint_info[0]:
        return None
    return endpoint_info if media_probe.is_loopback(endpoint_info[0]) else None


def resolve_media_routes(*, now=None, cache_path=None):
    media_probe.clear_identity_cache()
    stt = None
    omlx_allowed = os.environ.get(
        "DOTFILES_USE_LOCAL_OMLX", "1"
    ).strip().lower() not in {"0", "false", "no", "off"}
    omlx_endpoint = local_engines.local_endpoint_for("omlx", "openai")
    if omlx_endpoint and not media_probe.is_loopback(omlx_endpoint[0]):
        omlx_allowed = False
    omlx_audio = local_engines.audio_models("omlx") if omlx_allowed else []
    for model in omlx_audio:
        if model.get("model_type") == "audio_stt":
            endpoint = _loopback_endpoint(
                local_engines.local_endpoint_for("omlx", "openai")
            )
            if endpoint:
                stt = _route(
                    "stt",
                    "omlx",
                    model["name"],
                    "http",
                    endpoint[0],
                    "available",
                    "oMLX speech recognition model discovered",
                )
                break
    if stt is None and shutil.which("whisper-cli"):
        stt = _route(
            "stt",
            "local",
            "whisper-cli",
            "cli",
            "",
            "available",
            "whisper-cli is available on PATH",
        )
    if stt is None:
        stt = _route(
            "stt", "", "", "", "", "unsupported", "no local speech-to-text engine found"
        )
    tts_endpoint = omlx_endpoint[0] if omlx_endpoint else ""
    tts = tuple(
        _route(
            "tts",
            "omlx",
            m["name"],
            "http",
            tts_endpoint,
            "available",
            "speech-service model discovered; informational in v1",
        )
        for m in omlx_audio
        if m.get("model_type") == "audio_tts"
    )
    vision, acoustic = [], []
    models = []
    for provider in local_engines.active_engines():
        endpoint_info = _loopback_endpoint(
            local_engines.local_endpoint_for(provider, "openai")
        )
        if not endpoint_info:
            continue
        discovery = local_engines.iter_engine_discovery(provider)
        if discovery.status != "ok_models":
            continue
        for record in discovery.records:
            entry = dict(record)
            entry["provider"] = provider
            models.append(entry)
    seen = set()
    size_by_key = {
        (m.get("provider", "ollama"), m.get("name", "")): m.get("size_gb", 0)
        for m in models
    }
    for m in models:
        provider, name = m.get("provider", "ollama"), m.get("name", "")
        if (
            not name
            or (provider, name) in seen
            or m.get("model_type") in NON_CHAT_TYPES
            or set(m.get("capabilities", []) or []) & NON_CHAT_CAPABILITIES
            or is_ollama_decision_model_name(name)
        ):
            continue
        seen.add((provider, name))
        details = tier_resolve.get_model_details(name, provider)
        caps = set(m.get("capabilities", []) or []) | set(
            details.get("capabilities", []) or []
        )
        if caps & NON_CHAT_CAPABILITIES:
            continue
        endpoint_info = _loopback_endpoint(
            local_engines.local_endpoint_for(provider, "openai")
        )
        if not endpoint_info:
            continue
        endpoint = endpoint_info[0]
        cached = media_probe.cached_media_evidence(
            provider,
            name,
            endpoint=endpoint,
            cache_path=cache_path,
            api_key_env=endpoint_info[1] if endpoint_info else None,
        )
        common = dict(provider=provider, model=name, kind="http", endpoint=endpoint)
        if "vision" in caps and cached["vision"] is not False:
            vision.append(
                _route(
                    "vision",
                    state="qualified" if cached["vision"] is True else "unverified",
                    reason=cached["reasons"].get(
                        "vision", "requires behavioural qualification"
                    ),
                    vision=cached["vision"],
                    audio=cached["audio"],
                    **common,
                )
            )
        if "audio" in caps and cached["audio"] is not False:
            acoustic.append(
                _route(
                    "acoustic",
                    state="qualified" if cached["audio"] is True else "unverified",
                    reason=cached["reasons"].get(
                        "audio", "requires behavioural qualification"
                    ),
                    vision=cached["vision"],
                    audio=cached["audio"],
                    **common,
                )
            )

    def route_sort_key(route):
        return (
            route.state != "qualified",
            -size_by_key.get((route.provider, route.model), 0),
        )

    key = route_sort_key
    return MediaRoutes(
        stt,
        tuple(sorted(tts, key=lambda x: x.model)),
        tuple(sorted(vision, key=key)),
        tuple(sorted(acoustic, key=key)),
    )
