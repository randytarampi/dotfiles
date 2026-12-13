"""Behavioural sanity probes for local vision and audio model routes."""

import base64
import contextlib
import datetime
import hashlib
import io
import json
import math
import os
import random
import re
import struct
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import uuid
import wave
import zlib
from dataclasses import dataclass
from pathlib import Path

import local_capabilities as _cap
import paseo_http

PROBE_REVISION = "m11"
HEARING_PROMPT = "Describe everything you hear in this audio in one or two sentences, in chronological order. Be literal; if there is no sound say only: silence."
SIGHT_PROMPT = "What is the dominant colour of this image? Answer with one word."
DEFAULT_CACHE = _cap.MEDIA_CACHE_PATH
# These deliberately broad markers are a discriminating sanity check, not a benchmark.
SILENCE_MARKERS = ("silence", "no sound", "nothing", "quiet")
SPEECH_MARKERS = ("speech", "speak", "voice", "person", "says", "said")
TONE_MARKERS = (
    "tone",
    "beep",
    "sine",
    "buzz",
    "hum",
    "electronic",
    "pitch",
    "chirp",
    "whistle",
    "siren",
    "ring",
)
NOISE_MARKERS = (
    "noise",
    "hiss",
    "static",
    "water",
    "wind",
    "air",
    "engine",
    "flow",
    "rustl",
    "rumbl",
    "whoosh",
    "click",
    "mechanical",
    "rush",
    "rushing",
    "roar",
    "rumble",
    "surge",
    "splash",
    "crackl",
    "crackling",
    "impact",
    "bang",
    "crash",
    "thud",
    "clatter",
    "stream",
)


@dataclass(frozen=True)
class MediaProbeOutcome:
    passed: object
    reason: str
    evidence: tuple = ()


POST_NEGATORS = (
    "inaudible",
    "not audible",
    "unable to hear",
    "not present",
    "absent",
    "missing",
    "silent",
)
NEGATORS = (
    "no",
    "not",
    "without",
    "cannot",
    "can't",
    "don't",
    "never",
    "none",
    "neither",
    "nor",
    "zero",
    "isn't",
    "wasn't",
    "aren't",
    "weren't",
    "doesn't",
    "didn't",
    "won't",
    "wouldn't",
    "shouldn't",
    "couldn't",
    "hasn't",
    "haven't",
    "hadn't",
    "nothing that",
    "nothing like",
    "no sign of",
    "free of",
    "devoid of",
    "unable",
    "fail to",
    "failed to",
    "nothing audible",
    "no audible",
    "inaudible",
)


def _marker_pattern(marker):
    escaped = re.escape(marker)
    if " " in marker or "-" in marker:
        return r"\b" + escaped + r"\b"
    # A leading word boundary prevents "ring" matching "during"; the suffix
    # keeps intended stems such as "rustl" matching "rustling".
    return r"\b" + escaped + r"\w*"


def _marker_positions(answer, markers):
    positions = []
    for marker in markers:
        positions.extend(
            match.start()
            for match in re.finditer(_marker_pattern(marker), answer, re.I)
        )
    return positions


def _mentions(answer, markers):
    """Return (positive, negated) marker evidence with a clause-local negator."""
    positive = negated = False
    for marker in markers:
        for match in re.finditer(_marker_pattern(marker), answer, re.I):
            index, end = match.start(), match.end()
            before = answer[max(0, index - 64) : index]
            after = answer[end : end + 64]
            clauses = (
                re.split(r"[.;:,!?]|\bthen\b|\band\b", before)[-1],
                re.split(r"[.;:,!?]|\bthen\b|\band\b", after)[0],
            )
            if any(
                re.search(r"\b" + re.escape(word) + r"\b", clause, re.I)
                for word in NEGATORS
                for clause in clauses[:1]
            ) or any(
                re.search(r"\b" + re.escape(word) + r"\b", clauses[1], re.I)
                for word in POST_NEGATORS
            ):
                negated = True
            else:
                positive = True
    return positive, negated


def _ordered_pair(answer, first_markers, second_markers):
    """Return True/False/None for explicit before/after or word order."""
    first = min(_marker_positions(answer, first_markers), default=-1)
    second = min(_marker_positions(answer, second_markers), default=-1)
    if first < 0 or second < 0:
        return False
    low, high = sorted((first, second))
    between = answer[low:high].lower()
    has_after = "after" in between
    has_before = "before" in between
    if has_after and has_before:
        return None
    if first < second:
        if has_after:
            return False
        return True
    if has_after:
        return True
    if has_before:
        return False
    return False


def _marker_state(answer, markers):
    positive, negated = _mentions(answer, markers)
    if positive and negated:
        return "ambiguous"
    if positive:
        return "positive"
    if negated:
        return "negated"
    return None


def build_audio_request(endpoint, model, wav_bytes, *, thinking_off=False):
    url = endpoint.rstrip("/") + "/chat/completions"
    body = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": HEARING_PROMPT},
                    {
                        "type": "input_audio",
                        "input_audio": {
                            "data": base64.b64encode(wav_bytes).decode("ascii"),
                            "format": "wav",
                        },
                    },
                ],
            }
        ],
        "temperature": 0,
        "max_tokens": 200,
        "stream": False,
    }
    if thinking_off:
        # oMLX understands reasoning_effort; Ollama's OpenAI-compatible
        # endpoint ignores unknown fields and uses think for native requests.
        body["reasoning_effort"] = "off"
        body["think"] = False
    return url, body


def _png(rgb):
    def chunk(tag, data):
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    raw = (b"\x00" + bytes(rgb) * 32) * 32
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 32, 32, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def _loopback(url):
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return False
    if parsed.username or parsed.password:
        return False
    host = parsed.hostname or ""
    return host.lower() in {"localhost", "127.0.0.1", "::1"}


def is_loopback(url):
    """Public form for callers that must refuse non-local endpoints."""
    return _loopback(url)


def clear_identity_cache():
    """Bound identity snapshots to the caller's operation."""
    _IDENTITY_CACHE.clear()


def auth_headers(api_key_env):
    """Return a bearer header when the named environment value is non-empty."""
    if not api_key_env:
        return {}
    value = os.environ.get(api_key_env, "")
    if not value:
        return {}
    return {"Authorization": "Bearer " + value}


def _error_body(error):
    try:
        return error.read(1024 * 1024 + 1)
    except Exception:
        return b""


def _raw_request(url, data, content_type, timeout, transport, api_key_env=None):
    headers = {"Content-Type": content_type, **auth_headers(api_key_env)}
    if transport:
        return transport(url, data, headers, timeout)
    if not _loopback(url):
        raise ValueError("non-loopback endpoint refused")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with paseo_http.open_credentialed(req, timeout=timeout) as response:
            payload = response.read(1024 * 1024 + 1)
            if len(payload) > 1024 * 1024:
                raise ValueError("response exceeds 1 MiB")
            return response.status, payload
    except urllib.error.HTTPError as error:
        return error.code, _error_body(error)


def _request(url, body, timeout, transport, api_key_env=None):
    return _raw_request(
        url,
        json.dumps(body).encode(),
        "application/json",
        timeout,
        transport,
        api_key_env,
    )


_MISSING_PHRASES = (
    "not found",
    "does not exist",
    "doesn't exist",
    "not exist",
    "no such model",
)
# A model id may itself contain words such as "unsupported" or "audio"; the
# incidental-word filter must not read token contents as modality evidence.
_INCIDENTAL_WORDS = ("url", "file", "input")


def _message_names_missing_model(message):
    return (
        any(marker in message for marker in ("model", "alias", "deployment"))
        and any(phrase in message for phrase in _MISSING_PHRASES)
        and not any(word in message for word in _INCIDENTAL_WORDS)
    )


def _mentions_missing_model(raw):
    try:
        payload = json.loads(raw)
    except (ValueError, TypeError):
        payload = None
    if payload is not None:
        messages = []
        codes = []
        pending = [payload]
        while pending:
            value = pending.pop()
            if isinstance(value, dict):
                for key, item in value.items():
                    if isinstance(item, str):
                        if str(key).lower() in ("code", "type"):
                            codes.append(item.lower())
                        messages.append(item.lower())
                    else:
                        pending.append(item)
            elif isinstance(value, list):
                pending.extend(value)
        if any("model_not_found" in code for code in codes):
            return True
        return any(_message_names_missing_model(message) for message in messages)
    text = raw.decode("utf-8", "replace").lower()
    return "model_not_found" in text or _message_names_missing_model(text)


def _answer(status, raw):
    if status < 200 or status >= 300:
        text = raw.decode("utf-8", "replace").lower()
        if _mentions_missing_model(raw):
            return None, "model not found"
        if status == 404:
            return None, "endpoint not found"
        modality = any(x in text for x in ("audio", "image", "video", "modality"))
        rejection = any(
            x in text
            for x in (
                "not support",
                "unsupported",
                "does not support",
                "text-only",
                "text only",
                "supports text",
            )
        )
        encoding = any(
            x in text
            for x in (
                "encoding",
                "codec",
                "pcm",
                "sample rate",
                "bitrate",
                "wav",
                "format",
            )
        )
        explicit_modality = any(
            x in text
            for x in (
                "modality",
                "does not support audio",
                "does not support image",
                "does not support video",
                "not support audio",
                "not support image",
                "not support video",
            )
        )
        if (
            status in (400, 415, 422)
            and modality
            and rejection
            and not (encoding and not explicit_modality)
        ):
            return None, "unsupported modality"
        return None, "HTTP " + str(status)
    try:
        obj = json.loads(raw)
        text = obj["choices"][0]["message"]["content"]
        if not isinstance(text, str) or not text.strip():
            raise ValueError()
        return " ".join(text.lower().split())[:300], None
    except (ValueError, KeyError, TypeError, IndexError, json.JSONDecodeError):
        return None, "malformed or empty response"


def build_image_request(
    endpoint,
    model,
    png_bytes,
    prompt=SIGHT_PROMPT,
    *,
    max_tokens=300,
    thinking_off=False,
):
    body = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": "data:image/png;base64,"
                            + base64.b64encode(png_bytes).decode("ascii")
                        },
                    },
                ],
            }
        ],
        "temperature": 0,
        "max_tokens": max_tokens,
        "stream": False,
    }
    if thinking_off:
        body["reasoning_effort"] = "off"
    return endpoint.rstrip("/") + "/chat/completions", body


def chat_text(endpoint, body, *, transport=None, timeout=30, api_key_env=None):
    """Send one chat body and return (text, reason); reason is None on success."""
    try:
        text, error = _answer(
            *_request(
                endpoint.rstrip("/") + "/chat/completions",
                body,
                timeout,
                transport,
                api_key_env,
            )
        )
    except Exception as exc:
        return None, str(exc)
    return text, error


def build_transcription_request(
    endpoint, model, wav_bytes, *, response_format="verbose_json"
):
    boundary = "----dotfiles" + uuid.uuid4().hex
    fields = (("model", model), ("response_format", response_format))
    parts = [
        b"--"
        + boundary.encode()
        + b"\r\n"
        + b'Content-Disposition: form-data; name="'
        + key.encode()
        + b'"\r\n\r\n'
        + value.encode()
        + b"\r\n"
        for key, value in fields
    ]
    parts.append(
        b"--"
        + boundary.encode()
        + b"\r\n"
        + b'Content-Disposition: form-data; name="file"; filename="audio.wav"\r\n'
        + b"Content-Type: audio/wav\r\n\r\n"
        + wav_bytes
        + b"\r\n"
    )
    body = b"".join(parts) + b"--" + boundary.encode() + b"--\r\n"
    return (
        endpoint.rstrip("/") + "/audio/transcriptions",
        body,
        "multipart/form-data; boundary=" + boundary,
    )


def transcribe_http(
    endpoint, model, wav_bytes, *, transport=None, timeout=90, api_key_env=None
):
    """Transcribe through an OpenAI-compatible endpoint.

    Returns (text, segments, reason). Segments are present only when the
    endpoint returns them (verbose JSON); diarized labels are not requested
    because oMLX rejects that format.
    """
    url, body, content_type = build_transcription_request(endpoint, model, wav_bytes)
    try:
        status, raw = _raw_request(
            url, body, content_type, timeout, transport, api_key_env
        )
    except Exception as exc:
        return None, None, str(exc)
    if status < 200 or status >= 300:
        return None, None, "HTTP " + str(status)
    try:
        payload = json.loads(raw)
    except (ValueError, TypeError):
        return None, None, "malformed transcription response"
    if not isinstance(payload, dict):
        return None, None, "malformed transcription response"
    text = payload.get("text")
    if not isinstance(text, str) or not text.strip():
        return None, None, "empty transcript"
    segments = []
    raw_segments = payload.get("segments")
    if not isinstance(raw_segments, list):
        raw_segments = []
    for segment in raw_segments:
        if not isinstance(segment, dict):
            continue
        start = segment.get("start")
        end = segment.get("end")
        value = segment.get("text")
        if (
            isinstance(start, (int, float))
            and isinstance(end, (int, float))
            and isinstance(value, str)
            and value.strip()
            and math.isfinite(start)
            and math.isfinite(end)
            and start <= end
        ):
            segments.append(
                {
                    "start": float(start),
                    "end": float(end),
                    "text": str(value).strip(),
                }
            )
    return " ".join(text.split()), segments, None


def probe_sight(
    provider, model, *, endpoint, transport=None, timeout=15, api_key_env=None
):
    answers = []
    for colour, rgb in (("red", (255, 0, 0)), ("blue", (0, 0, 255))):
        url, body = build_image_request(
            endpoint, model, _png(rgb), thinking_off=(provider == "omlx")
        )
        try:
            answer, error = _answer(
                *_request(url, body, timeout, transport, api_key_env)
            )
        except Exception as exc:
            return MediaProbeOutcome(None, str(exc))
        if error:
            definite = error == "unsupported modality"
            return MediaProbeOutcome(False if definite else None, error, tuple(answers))
        answers.append(answer)
        other = "blue" if colour == "red" else "red"
        if (
            _marker_state(answer, (colour,)) != "positive"
            or _marker_state(answer, (other,)) == "positive"
        ):
            return MediaProbeOutcome(False, f"expected only {colour}", tuple(answers))
    return MediaProbeOutcome(True, "both colours recognized", tuple(answers))


def _wav(seconds, sample):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(
            b"".join(
                struct.pack(
                    "<h", max(-32768, min(32767, int(sample(i / 16000) * 32767)))
                )
                for i in range(int(seconds * 16000))
            )
        )
    return out.getvalue()


def _join_wavs(parts):
    frames = []
    for data in parts:
        with wave.open(io.BytesIO(data), "rb") as source:
            frames.append(source.readframes(source.getnframes()))
    output = io.BytesIO()
    with wave.open(output, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(16000)
        target.writeframes(b"".join(frames))
    return output.getvalue()


def _stimuli():
    silence = _wav(1.5, lambda t: 0)
    tone = _wav(1.2, lambda t: math.sin(2 * math.pi * 880 * t) * 0.5)
    # Deterministic white noise: a seeded RNG avoids system entropy while
    # keeping a broadband stimulus rather than a tonal sequence.
    generator = random.Random(0x5EED)  # nosec B311 - deterministic test stimulus
    noise = _wav(2.5, lambda t: generator.uniform(-0.5, 0.5))
    gap = _wav(0.15, lambda t: 0)

    return [
        ("silence", silence),
        ("tone", tone),
        ("noise", noise),
        ("tone then noise", _join_wavs([tone, gap, noise])),
        ("noise then tone", _join_wavs([noise, gap, tone])),
    ]


def load_speech_fixtures(directory=None):
    root = (
        Path(directory)
        if directory
        else Path(__file__).resolve().parents[2] / "configs/media-probe"
    )
    try:
        manifest = json.loads((root / "fixtures.json").read_text())
        clips = []
        for item in manifest.get("speech", []):
            data = (root / item["path"]).read_bytes()
            if hashlib.sha256(data).hexdigest() != item["sha256"]:
                raise ValueError("fixture sha256 mismatch")
            clips.append(
                (item["path"], data, [str(k).lower() for k in item["keywords"]])
            )
        return clips, None
    except Exception as exc:
        return [], str(exc)


def _send_audio(provider, model, endpoint, data, timeout, transport, api_key_env=None):
    # Ollama rejects reasoning_effort="off" (valid values are none/minimal/...);
    # only oMLX uses that switch. Ollama keeps its native think default.
    url, body = build_audio_request(
        endpoint, model, data, thinking_off=(provider == "omlx")
    )
    try:
        answer, error = _answer(*_request(url, body, timeout, transport, api_key_env))
        return answer, error
    except Exception as exc:
        return None, str(exc)


def probe_hearing(
    provider, model, *, endpoint, transport=None, timeout=20, api_key_env=None
):
    evidence, fail, unknown = [], [], []
    cases = _stimuli()
    fixtures, fixture_error = load_speech_fixtures()
    for name, data in cases:
        answer, error = _send_audio(
            provider, model, endpoint, data, timeout, transport, api_key_env
        )
        if error:
            if error == "unsupported modality":
                fail.append(name)
            else:
                unknown.append(name + ": " + error)
            continue
        speech_state = _marker_state(answer, SPEECH_MARKERS)
        tone_state = _marker_state(answer, TONE_MARKERS)
        noise_state = _marker_state(answer, NOISE_MARKERS)
        silence_state = _marker_state(answer, SILENCE_MARKERS)
        ambiguous = "ambiguous" in (
            speech_state,
            tone_state,
            noise_state,
            silence_state,
        )
        if speech_state == "positive":
            fail.append(name)
            continue
        if name == "silence":
            ok = (
                silence_state == "positive"
                and tone_state != "positive"
                and noise_state != "positive"
            )
        elif name == "tone":
            ok = tone_state == "positive" and noise_state != "positive"
        elif name == "noise":
            ok = noise_state == "positive" and tone_state != "positive"
        else:
            first_state, second_state = (
                (tone_state, noise_state)
                if name.startswith("tone")
                else (noise_state, tone_state)
            )
            first_markers = TONE_MARKERS if name.startswith("tone") else NOISE_MARKERS
            second_markers = NOISE_MARKERS if name.startswith("tone") else TONE_MARKERS
            ordered = _ordered_pair(answer, first_markers, second_markers)
            if ordered is None:
                unknown.append(name + ": acoustic order ambiguous")
                continue
            ok = first_state == "positive" and second_state == "positive" and ordered
        evidence.append(
            {
                "case": name,
                "state": (
                    "ambiguous" if ambiguous else "positive" if ok else "negative"
                ),
                "answer_chars": len(answer),
            }
        )
        if ambiguous:
            unknown.append(name + ": ambiguous negated/positive marker")
        elif not ok:
            fail.append(name)
    if fixture_error or len(fixtures) < 2:
        unknown.append(
            "speech fixtures: " + (fixture_error or "fewer than two required clips")
        )
    else:
        for name, data, keywords in fixtures:
            answer, error = _send_audio(
                provider, model, endpoint, data, timeout, transport, api_key_env
            )
            if error:
                if error == "unsupported modality":
                    fail.append(name)
                else:
                    unknown.append(name + ": " + error)
                continue
            matched = sum(
                1 for k in keywords if _marker_state(answer, (k,)) == "positive"
            )
            evidence.append(
                {
                    "case": name,
                    "state": "positive" if matched >= 3 else "negative",
                    "answer_chars": len(answer),
                }
            )
            if matched < 3:
                fail.append(name)
    if fail:
        return MediaProbeOutcome(False, "failed: " + ", ".join(fail), tuple(evidence))
    if unknown:
        return MediaProbeOutcome(
            None, "unknown: " + "; ".join(unknown), tuple(evidence)
        )
    return MediaProbeOutcome(
        True, "all acoustic and speech checks passed", tuple(evidence)
    )


_IDENTITY_CACHE = {}


def engine_identity(provider, endpoint, model, *, api_key_env=None):
    key = (provider, endpoint)
    result = {"endpoint": endpoint.rstrip("/"), "identity_complete": False}
    try:
        if provider == "ollama":
            root = endpoint.rstrip("/").removesuffix("/v1")
            if key not in _IDENTITY_CACHE:
                _IDENTITY_CACHE[key] = (
                    _get_json(root + "/api/version", api_key_env=api_key_env),
                    _get_json(root + "/api/tags", api_key_env=api_key_env),
                )
            version, tags = _IDENTITY_CACHE[key]
            record = next(
                (
                    m
                    for m in tags.get("models", [])
                    if m.get("name") == model or m.get("model") == model
                ),
                {},
            )
            result = identity_from_record(
                provider, record, endpoint, version=version.get("version")
            )
        elif provider == "omlx":
            if key not in _IDENTITY_CACHE:
                _IDENTITY_CACHE[key] = _get_json(
                    endpoint.rstrip("/").removesuffix("/v1") + "/v1/models/status",
                    api_key_env=api_key_env,
                )
            status = _IDENTITY_CACHE[key]
            entries = status.get("data", status.get("models", []))
            entry = next(
                (x for x in entries if model in {x.get("id"), x.get("model_alias")}),
                {},
            )
            result = identity_from_record(provider, entry, endpoint)
    except Exception:
        return result
    return result


def identity_from_record(provider, record, endpoint, *, version=None):
    """Build JSON-safe identity from fields the local engine actually exposes."""
    fields = (
        ("digest", "size", "quantization")
        if provider == "ollama"
        else (
            "id",
            "model_alias",
            "model_path",
            "estimated_size",
            "quantization",
            "config_model_type",
        )
    )
    result = {"endpoint": endpoint.rstrip("/")}
    if version is not None:
        result["version"] = str(version)
    for field in fields:
        if record.get(field) is not None:
            result[field] = record[field]
    if (
        provider == "omlx"
        and result.get("id") is None
        and record.get("name") is not None
    ):
        result["id"] = record["name"]
    if provider == "ollama":
        complete = bool(
            result.get("version")
            and result.get("digest")
            and result.get("size") is not None
        )
    else:
        complete = bool(
            result.get("id")
            and result.get("model_path")
            and result.get("estimated_size") is not None
        )
    result["identity_complete"] = complete
    return result


def _get_json(url, timeout=3, *, api_key_env=None):
    if not _loopback(url):
        raise ValueError("non-loopback endpoint refused")
    req = urllib.request.Request(url, headers=auth_headers(api_key_env))
    try:
        with paseo_http.open_credentialed(req, timeout=timeout) as response:
            raw = response.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise ValueError("response exceeds 1 MiB")
            return json.loads(raw)
    except urllib.error.HTTPError as error:
        raise ValueError("HTTP " + str(error.code)) from error


def _cache_read(path):
    if not path.exists():
        return {"models": {}}
    try:
        if not _cap._cache_path_is_trusted(path, strict=False):
            return {"models": {}}
        payload = json.loads(path.read_text())
    except (OSError, ValueError):
        return {"models": {}}
    if not isinstance(payload, dict) or not isinstance(payload.get("models", {}), dict):
        return {"models": {}}
    return payload


def record_media_results(
    provider,
    model,
    *,
    endpoint,
    identity,
    vision=None,
    audio=None,
    now=None,
    cache_path=None,
):
    # A definite probe result is only cacheable when the engine and model
    # identity is complete; otherwise it cannot be safely reused later.
    if not isinstance(identity, dict) or identity.get("identity_complete") is not True:
        return False
    path = Path(cache_path) if cache_path else DEFAULT_CACHE
    timestamp = (now or datetime.datetime.now(datetime.timezone.utc)).astimezone(
        datetime.timezone.utc
    )
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    _cap._private_parent(path)
    key = f"{provider}/{model}"
    with _cap._cache_lock(path):
        data = _cache_read(path)
        entries = data.setdefault("models", {})
        old = entries.get(key, {})
        if not isinstance(old, dict):
            old = {}
        same_identity = (
            old.get("identity") == identity
            and old.get("endpoint") == endpoint
            and old.get("probe_revision") == PROBE_REVISION
        )
        results = (
            dict(old.get("results", {}))
            if same_identity and isinstance(old.get("results"), dict)
            else {}
        )
        observed = False
        expires = timestamp + datetime.timedelta(days=7)
        for name, outcome in (("vision", vision), ("audio", audio)):
            if outcome is not None and outcome.passed is not None:
                observed = True
                results[name] = {
                    "passed": outcome.passed,
                    "reason": outcome.reason,
                    "evidence": outcome.evidence,
                    "checked_at": timestamp.isoformat(),
                    "expires_at": expires.isoformat(),
                }
        if not observed or not results:
            return False
        checked = [
            value["checked_at"]
            for value in results.values()
            if isinstance(value, dict) and value.get("checked_at")
        ]
        entries[key] = {
            "provider": provider,
            "model": model,
            "endpoint": endpoint,
            "identity": identity,
            "probe_revision": PROBE_REVISION,
            "checked_at": max(checked) if checked else timestamp.isoformat(),
            "results": results,
        }
        # Reuse the capability cache's private-directory and lock contract, but
        # keep this media cache in its own file and namespace.
        payload = json.dumps(data, indent=2, sort_keys=True) + "\n"
        descriptor, temporary = tempfile.mkstemp(
            dir=path.parent, prefix=".media-", suffix=".json"
        )
        try:
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        except Exception:
            with contextlib.suppress(OSError):
                os.unlink(temporary)
            raise
    return True


def cached_media_evidence(
    provider, model, *, endpoint, cache_path=None, api_key_env=None
):
    """Read media evidence for a model, building identity only when cached.

    Routine tier resolution can call this without paying an engine round trip
    for models that were never qualified.
    """
    path = Path(cache_path) if cache_path else DEFAULT_CACHE
    try:
        entry = _cache_read(path).get("models", {}).get(f"{provider}/{model}")
    except Exception:
        entry = None
    if not isinstance(entry, dict) or not endpoint or not _loopback(endpoint):
        return {"vision": None, "audio": None, "reasons": {}}
    identity = engine_identity(provider, endpoint, model, api_key_env=api_key_env)
    return qualified_media(
        provider, model, endpoint=endpoint, identity=identity, cache_path=path
    )


def qualified_media(provider, model, *, endpoint, identity, now=None, cache_path=None):
    path = Path(cache_path) if cache_path else DEFAULT_CACHE
    entry = _cache_read(path).get("models", {}).get(f"{provider}/{model}", {})
    if not isinstance(entry, dict):
        entry = {}
    current = now or datetime.datetime.now(datetime.timezone.utc)
    reasons = {}
    valid = (
        entry.get("provider") == provider
        and entry.get("model") == model
        and entry.get("endpoint") == endpoint
        and entry.get("probe_revision") == PROBE_REVISION
    )
    cached_identity = entry.get("identity", {})
    if not isinstance(cached_identity, dict):
        cached_identity = {}
    if not isinstance(identity, dict):
        identity = {}
    required = (
        ("version", "digest", "size")
        if provider == "ollama"
        else ("id", "model_path", "estimated_size")
    )

    def _complete(candidate):
        if (
            not isinstance(candidate, dict)
            or candidate.get("identity_complete") is not True
        ):
            return False
        return all(candidate.get(key) not in (None, "", [], {}) for key in required)

    caller_complete = _complete(identity)
    # A partial caller identity cannot establish equivalence with the recorded engine.
    comparable = {
        k: v
        for k, v in cached_identity.items()
        if k not in {"identity_complete", "actual_size"}
    }
    same_identity = (
        valid
        and _complete(cached_identity)
        and caller_complete
        and all(k in identity and identity[k] == v for k, v in comparable.items())
    )
    # An incomplete caller identity (an engine outage or a partially observed
    # build) cannot prove a positive result still applies, but it must also not
    # erase a recorded negative and silently re-admit a known-bad model.
    identity_unverifiable = valid and _complete(cached_identity) and not caller_complete
    results = entry.get("results", {}) if valid else {}
    if not isinstance(results, dict):
        results = {}
    out = {}
    checked = []
    for feature in ("vision", "audio"):
        value = results.get(feature)
        feature_valid = False
        if isinstance(value, dict):
            reasons[feature] = value.get("reason")
            negative = value.get("passed") is False
            try:
                checked_at = datetime.datetime.fromisoformat(value["checked_at"])
            except (KeyError, TypeError, ValueError):
                checked_at = None
            if (
                negative
                and checked_at is not None
                and (same_identity or identity_unverifiable)
            ):
                # A failed behavioural check is retained until the model
                # identity changes; expiry must not promote it back.
                reasons[feature] = (
                    (value.get("reason") or "") + "; negative evidence retained"
                ).strip("; ")
                out[feature] = False
                if value.get("checked_at"):
                    checked.append(value["checked_at"])
                continue
            try:
                feature_valid = same_identity and (
                    datetime.datetime.fromisoformat(value["expires_at"]) > current
                )
            except (KeyError, TypeError, ValueError):
                feature_valid = False
            if feature_valid and value.get("checked_at"):
                checked.append(value["checked_at"])
        out[feature] = (
            value.get("passed")
            if feature_valid and value.get("passed") in (True, False)
            else None
        )
    return {
        "vision": out["vision"],
        "audio": out["audio"],
        "checked_at": max(checked) if checked else None,
        "reasons": reasons,
    }
