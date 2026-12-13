"""Compose bounded, evidence-labelled local media inspection.

Every observation is tied to a declared window or sample. The module never
generalises samples to whole-file claims, never sends media to a non-loopback
endpoint, and only dispatches vision/acoustic models that passed qualification.
"""

import dataclasses
import io
import math
import re
import os
import shutil
import subprocess  # nosec B404 - fixed argv lists, no shell
import tempfile
import wave
from pathlib import Path

import media_probe
import media_routes
import paired_av
from local_engines import local_endpoint_for

DEFAULT_WINDOW_S = 30.0
MAX_WINDOW_S = 60.0
DEFAULT_VISION_FRAMES = 3
DEFAULT_ACOUSTIC_SAMPLES = 3
ACOUSTIC_SAMPLE_S = 4.0
MAX_VISION_FRAMES = 6
MAX_ACOUSTIC_SAMPLES = 3
VISION_PROMPT = (
    "Describe what is visible in this image in one or two sentences. Be literal; "
    "do not guess."
)
VIDEO_SUFFIXES = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".ogv"}
AUDIO_SUFFIXES = {".wav", ".mp3", ".m4a", ".flac", ".aiff", ".aif", ".caf", ".ogg"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
INTENTS = ("dialogue", "acoustics", "vision", "av")


class MediaIntentError(Exception):
    """Unusable input, intent or inspection plan (usage error)."""


class MediaRuntimeError(Exception):
    """A local dependency or extraction step failed (runtime error)."""


def media_kind(path):
    suffix = path.suffix.lower()
    if suffix in IMAGE_SUFFIXES:
        return "image"
    if suffix in AUDIO_SUFFIXES:
        return "audio"
    if suffix in VIDEO_SUFFIXES:
        return "video"
    raise MediaIntentError(f"unsupported media extension: {suffix or '(none)'}")


def validate_intent(kind, intent):
    if intent not in INTENTS:
        raise MediaIntentError(f"unknown intent: {intent}")
    if kind == "image" and intent != "vision":
        raise MediaIntentError("image input supports only the vision intent")
    if kind == "audio" and intent not in ("dialogue", "acoustics"):
        raise MediaIntentError("audio input supports dialogue or acoustics")
    return intent


@dataclasses.dataclass(frozen=True)
class Window:
    start: float
    duration: float
    file_duration: float


def plan_window(file_duration, start=None, duration_s=None):
    try:
        file_duration = float(file_duration)
        start = 0.0 if start is None else float(start)
        duration = DEFAULT_WINDOW_S if duration_s is None else float(duration_s)
    except (TypeError, ValueError) as exc:
        raise MediaIntentError("window values must be numbers") from exc
    if not all(math.isfinite(value) for value in (file_duration, start, duration)):
        raise MediaIntentError("window values must be finite")
    if file_duration <= 0:
        raise MediaIntentError("could not determine a positive media duration")
    if start < 0:
        raise MediaIntentError("start must be zero or greater")
    if duration <= 0 or duration > MAX_WINDOW_S:
        raise MediaIntentError(f"duration must be between 0 and {MAX_WINDOW_S:g} s")
    if start >= file_duration:
        raise MediaIntentError("start is at or beyond the end of the media")
    return Window(start, min(duration, file_duration - start), file_duration)


def _run(command, *, timeout):
    try:
        result = subprocess.run(  # nosec B603 - fixed argv lists, absolute local paths
            command, capture_output=True, text=True, timeout=timeout, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MediaRuntimeError(str(exc)) from exc
    if result.returncode:
        detail = (result.stderr or result.stdout or "").strip().splitlines()
        raise MediaRuntimeError(detail[-1] if detail else f"exit {result.returncode}")
    return result.stdout


_DEMUXERS = {
    ".3gp": "mov",
    ".flac": "flac",
    ".jpeg": "image2",
    ".jpg": "image2",
    ".m4a": "mov",
    ".m4v": "mov",
    ".mkv": "matroska",
    ".mov": "mov",
    ".mp3": "mp3",
    ".mp4": "mov",
    ".ogg": "ogg",
    ".opus": "ogg",
    ".png": "image2",
    ".wav": "wav",
    ".webm": "webm",
    ".webp": "image2",
}


def _demuxer_for(path):
    suffix = Path(path).suffix.lower()
    demuxer = _DEMUXERS.get(suffix)
    if demuxer is None:
        raise MediaRuntimeError(
            f"unsupported media container for {suffix or 'a suffixless file'}"
        )
    return demuxer


def _reject_indirection(path):
    """Refuse playlists/concat manifests before FFmpeg can resolve them."""
    candidate = Path(path)
    if candidate.suffix.lower() in {".ffconcat", ".m3u", ".m3u8", ".pls"}:
        raise MediaRuntimeError("playlist or concat input is not supported")
    try:
        head = candidate.open("rb").read(128)
    except OSError as exc:
        raise MediaRuntimeError(str(exc)) from exc
    stripped = head.lstrip().lower()
    if stripped.startswith(b"ffconcat") or stripped.startswith(b"#extm3u"):
        raise MediaRuntimeError("playlist or concat input is not supported")


def probe_duration(path, *, timeout=30):
    _reject_indirection(path)
    if not shutil.which("ffprobe"):
        raise MediaRuntimeError("ffprobe is not available on PATH")
    output = _run(
        [
            "ffprobe",
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-f",
            _demuxer_for(path),
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(Path(path).resolve()),
        ],
        timeout=timeout,
    )
    try:
        return float(output.strip())
    except ValueError as exc:
        raise MediaRuntimeError("ffprobe returned no duration") from exc


def extract_audio(path, window, destination, *, timeout=60):
    _reject_indirection(path)
    if not shutil.which("ffmpeg"):
        raise MediaRuntimeError("ffmpeg is not available on PATH")
    _run(
        [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            f"{window.start:.3f}",
            "-t",
            f"{window.duration:.3f}",
            "-protocol_whitelist",
            "file",
            "-f",
            _demuxer_for(path),
            "-i",
            str(Path(path).resolve()),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            "-y",
            str(destination),
        ],
        timeout=timeout,
    )
    return destination


def extract_frame(path, timestamp, destination, *, timeout=30):
    _reject_indirection(path)
    if not shutil.which("ffmpeg"):
        raise MediaRuntimeError("ffmpeg is not available on PATH")
    _run(
        [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            f"{timestamp:.3f}",
            "-protocol_whitelist",
            "file",
            "-f",
            _demuxer_for(path),
            "-i",
            str(Path(path).resolve()),
            "-frames:v",
            "1",
            "-y",
            str(destination),
        ],
        timeout=timeout,
    )
    if not destination.is_file() or destination.stat().st_size == 0:
        raise MediaRuntimeError(f"ffmpeg produced no frame at {timestamp:.3f}s")
    return destination


def convert_image(path, destination, *, timeout=30):
    _reject_indirection(path)
    """Normalise an image to PNG so the request MIME type is truthful."""
    if not shutil.which("ffmpeg"):
        raise MediaRuntimeError("ffmpeg is not available on PATH")
    _run(
        [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-protocol_whitelist",
            "file",
            "-f",
            _demuxer_for(path),
            "-i",
            str(Path(path).resolve()),
            "-frames:v",
            "1",
            "-y",
            str(destination),
        ],
        timeout=timeout,
    )
    return destination


def _wav_seconds(wav_bytes):
    with wave.open(io.BytesIO(wav_bytes), "rb") as source:
        rate = source.getframerate() or 1
        return source.getnframes() / rate


def slice_wav(wav_bytes, start_s, duration_s):
    with wave.open(io.BytesIO(wav_bytes), "rb") as source:
        rate = source.getframerate()
        width = source.getsampwidth()
        channels = source.getnchannels()
        start = max(0, int(start_s * rate))
        frames = source.getnframes()
        source.setpos(min(start, frames))
        data = source.readframes(max(0, min(int(duration_s * rate), frames - start)))
    output = io.BytesIO()
    with wave.open(output, "wb") as target:
        target.setnchannels(channels)
        target.setsampwidth(width)
        target.setframerate(rate)
        target.writeframes(data)
    return output.getvalue()


def _whisper_model_path():
    value = os.environ.get("DOTFILES_WHISPER_MODEL", "ggml-large-v3-turbo.bin")
    candidate = Path(value).expanduser()
    if not candidate.is_absolute():
        candidate = Path.home() / ".local" / "share" / "whisper-cpp" / candidate.name
    return candidate if candidate.is_file() else None


def transcribe_cli(wav_path, *, timeout=120):
    binary = shutil.which("whisper-cli")
    model = _whisper_model_path()
    if not binary:
        return None, None, "whisper-cli is not available on PATH"
    if model is None:
        return None, None, "the configured whisper model file is missing"
    try:
        output = _run(
            [binary, "-m", str(model), "-f", str(wav_path), "-nt", "-np"],
            timeout=timeout,
        )
    except MediaRuntimeError as exc:
        return None, None, str(exc)
    text = " ".join(output.split())
    return (text, None, None) if text else (None, None, "empty transcript")


def _window_segments(segments, window):
    """Validate provider segments and clamp them to the declared window."""
    output = []
    for segment in segments or []:
        if not isinstance(segment, dict):
            continue
        start = segment.get("start")
        end = segment.get("end")
        text = segment.get("text")
        if (
            not isinstance(start, (int, float))
            or not isinstance(end, (int, float))
            or not isinstance(text, str)
            or not all(math.isfinite(value) for value in (start, end))
        ):
            continue
        start = max(0.0, min(window.duration, float(start)))
        end = max(start, min(window.duration, float(end)))
        if end <= start:
            continue
        output.append(
            {
                "start": round(window.start + start, 3),
                "end": round(window.start + end, 3),
                "text": text,
            }
        )
    return output


def _pick(routes):
    return next((route for route in routes if route.state == "qualified"), None)


def _best_route(routes):
    """Report the best discovery state; dispatch still uses _pick."""
    qualified = _pick(routes)
    if qualified is not None:
        return qualified
    return routes[0] if routes else None


def _auth_env(provider):
    endpoint = local_endpoint_for(provider, "openai")
    return endpoint[1] if endpoint else None


def _route_summary(route):
    if route is None:
        return None
    return {
        "provider": route.provider,
        "model": route.model,
        "kind": route.kind,
        "endpoint": route.endpoint,
        "state": route.state,
    }


def _vision_timestamps(window, count):
    count = max(1, min(int(count), MAX_VISION_FRAMES))
    return [
        round(window.start + window.duration * (index + 1) / (count + 1), 3)
        for index in range(count)
    ]


def _acoustic_offsets(window, count):
    if window.duration < 0.5:
        return []
    count = max(1, min(int(count), MAX_ACOUSTIC_SAMPLES))
    length = min(ACOUSTIC_SAMPLE_S, window.duration)
    step = window.duration / (count + 1)
    seen = set()
    offsets = []
    for index in range(count):
        offset = max(
            0.0, min(window.duration - length, step * (index + 1) - length / 2)
        )
        key = (round(offset, 3), round(offset + length, 3))
        if key in seen:
            continue
        seen.add(key)
        offsets.append((offset, length))
    return offsets


def _plan(
    path,
    kind,
    window,
    routes,
    *,
    intent,
    vision_frames,
    acoustic_samples,
    paired=False,
):
    vision = _best_route(routes.vision)
    acoustic = _best_route(routes.acoustic)
    stt = getattr(routes, "stt", None)
    plan = {
        "path": str(path),
        "kind": kind,
        "intent": intent,
        "dry_run": True,
        "window": None if window is None else dataclasses.asdict(window),
        "routes": {
            "stt": _route_summary(stt if stt and stt.state == "available" else None),
            "vision": _route_summary(vision),
            "acoustic": _route_summary(acoustic),
        },
        "planned": {"vision_timestamps": [], "acoustic_samples": []},
        "limitations": [],
    }
    if window is not None:
        offsets = _acoustic_offsets(window, acoustic_samples)
        if intent in ("vision", "av"):
            if paired:
                plan["planned"]["paired_av"] = True
                plan["planned"]["vision_timestamps"] = [
                    round(window.start + offset + length / 2, 3)
                    for offset, length in offsets
                ]
            else:
                plan["planned"]["vision_timestamps"] = _vision_timestamps(
                    window, vision_frames
                )
        if intent in ("acoustics", "av"):
            plan["planned"]["acoustic_samples"] = [
                [
                    round(window.start + offset, 3),
                    round(window.start + offset + length, 3),
                ]
                for offset, length in offsets
            ]
            if not offsets:
                plan["limitations"].append(
                    "The window is too short for an acoustic sample."
                )
        plan["limitations"].append(
            f"Observations would cover {window.duration:.1f} s from "
            f"{window.start:.1f} s, not the whole file ({window.file_duration:.1f} s)."
        )
    return plan


def plan_inspection(
    path,
    *,
    intent,
    start=None,
    duration_s=None,
    vision_frames=DEFAULT_VISION_FRAMES,
    acoustic_samples=DEFAULT_ACOUSTIC_SAMPLES,
    cache_path=None,
    now=None,
):
    path = Path(path).expanduser().resolve()
    kind = media_kind(path)
    validate_intent(kind, intent)
    if kind == "image" and (start is not None or duration_s is not None):
        raise MediaIntentError("image input does not support --start or --duration")
    if not path.is_file():
        raise MediaIntentError(f"media file not found: {path}")
    window = None
    if kind != "image":
        window = plan_window(probe_duration(path), start=start, duration_s=duration_s)
    routes = media_routes.resolve_media_routes(now=now, cache_path=cache_path)
    paired = False
    if intent == "av":
        vision = _pick(routes.vision)
        acoustic = _pick(routes.acoustic)
        if (
            vision is not None
            and acoustic is not None
            and (vision.provider, vision.model) == (acoustic.provider, acoustic.model)
        ):
            record = paired_av.load(
                cache_path, vision.provider, vision.model, vision.endpoint
            )
            paired = paired_av.allowed(record)
    return _plan(
        path,
        kind,
        window,
        routes,
        intent=intent,
        vision_frames=vision_frames,
        acoustic_samples=acoustic_samples,
        paired=paired,
    )


PAIRED_REFUSALS = ("cannot determine", "can't determine", "unable to determine")
PAIRED_MISSING_VISUAL = (
    "cannot see",
    "can't see",
    "unable to see",
    "no image",
    "image is missing",
    "image unavailable",
    "no visual input",
    "visual input is missing",
    "no image provided",
    "image is not provided",
    "the image was not provided",
    "image was not provided",
    "cannot access the image",
)
PAIRED_MISSING_AUDIO = (
    "cannot hear",
    "can't hear",
    "unable to hear",
    "no audio provided",
    "audio is missing",
    "audio unavailable",
    "no input audio",
    "no audio was provided",
    "audio was not provided",
)


def _paired_observations(text):
    """Return (visual, audio) only when both labelled arms are present."""
    if not isinstance(text, str) or not text.strip():
        return None
    visual = re.search(r"(?is)\bvisual\s*:\s*(.+?)(?=\n\s*(?:audio|sound)\s*:|$)", text)
    audio = re.search(r"(?is)\b(?:audio|sound)\s*:\s*(.+)$", text)
    if not visual or not audio:
        return None
    visual_text = visual.group(1).strip()
    audio_text = audio.group(1).strip()
    if not visual_text or not audio_text:
        return None
    visual_lower = visual_text.lower()
    audio_lower = audio_text.lower()
    if any(marker in visual_lower for marker in PAIRED_REFUSALS):
        return None
    if any(marker in visual_lower for marker in PAIRED_MISSING_VISUAL):
        return None
    if any(marker in audio_lower for marker in PAIRED_REFUSALS):
        return None
    if any(marker in audio_lower for marker in PAIRED_MISSING_AUDIO):
        return None
    return visual_text, audio_text


def _paired_answer_ok(text):
    return _paired_observations(text) is not None


def inspect_media(
    path,
    *,
    intent,
    start=None,
    duration_s=None,
    vision_frames=DEFAULT_VISION_FRAMES,
    acoustic_samples=DEFAULT_ACOUSTIC_SAMPLES,
    cache_path=None,
    transport=None,
    now=None,
    dry_run=False,
):
    path = Path(path).expanduser().resolve()
    kind = media_kind(path)
    validate_intent(kind, intent)
    if kind == "image" and (start is not None or duration_s is not None):
        raise MediaIntentError("image input does not support --start or --duration")
    if not path.is_file():
        raise MediaIntentError(f"media file not found: {path}")
    window = None
    if kind != "image":
        window = plan_window(probe_duration(path), start=start, duration_s=duration_s)
    routes = media_routes.resolve_media_routes(now=now, cache_path=cache_path)
    paired_route = None
    paired_record = None
    if intent == "av":
        vision_choice = _pick(routes.vision)
        acoustic_choice = _pick(routes.acoustic)
        if (
            vision_choice is not None
            and acoustic_choice is not None
            and (vision_choice.provider, vision_choice.model)
            == (acoustic_choice.provider, acoustic_choice.model)
        ):
            paired_record = paired_av.load(
                cache_path,
                vision_choice.provider,
                vision_choice.model,
                vision_choice.endpoint,
            )
            if paired_av.allowed(paired_record):
                paired_route = vision_choice
    plan = _plan(
        path,
        kind,
        window,
        routes,
        intent=intent,
        vision_frames=vision_frames,
        acoustic_samples=acoustic_samples,
        paired=paired_route is not None,
    )
    if dry_run:
        return plan
    vision_route = _pick(routes.vision)
    acoustic_route = _pick(routes.acoustic)
    stt_route = routes.stt if routes.stt.state == "available" else None
    result = {
        "path": plan["path"],
        "kind": kind,
        "intent": intent,
        "window": plan["window"],
        "dry_run": False,
        "routes": plan["routes"],
        "dialogue": None,
        "vision": [],
        "acoustics": [],
        "limitations": list(plan["limitations"]),
        "ok": True,
    }
    needs_dialogue = intent in ("dialogue", "av")
    needs_vision = intent in ("vision", "av")
    needs_acoustics = intent in ("acoustics", "av")
    if needs_dialogue and stt_route is None:
        result["ok"] = False
        result["limitations"].append("No local speech-to-text route is available.")
    if needs_vision and vision_route is None:
        result["ok"] = False
        result["limitations"].append(
            "No qualified local vision route is available; candidate routes were "
            "not dispatched."
        )
    if needs_acoustics and acoustic_route is None:
        result["ok"] = False
        result["limitations"].append(
            "No qualified local acoustic route is available; acoustics were not sampled."
        )
    with tempfile.TemporaryDirectory(prefix="dotfiles-media-") as workdir:
        workdir = Path(workdir)
        audio_wav = None
        wav_bytes = None
        audio_error = None
        serve_dialogue = needs_dialogue and stt_route is not None
        serve_acoustics = needs_acoustics and acoustic_route is not None
        acoustic_offsets = (
            _acoustic_offsets(window, acoustic_samples)
            if serve_acoustics and window is not None
            else []
        )
        if needs_acoustics and acoustic_route is not None and not acoustic_offsets:
            result["ok"] = False
            result["limitations"].append(
                "The window is too short for an acoustic sample."
            )
        if kind != "image" and (serve_dialogue or serve_acoustics):
            try:
                audio_wav = extract_audio(path, window, workdir / "window.wav")
                wav_bytes = audio_wav.read_bytes()
            except MediaRuntimeError as exc:
                audio_error = str(exc)
                result["ok"] = False
                result["limitations"].append(f"Audio extraction failed: {audio_error}")
        serve_paired = bool(
            paired_route is not None
            and needs_vision
            and needs_acoustics
            and window is not None
            and audio_error is None
            and wav_bytes is not None
            and bool(acoustic_offsets)
        )
        if serve_dialogue and audio_error is None:
            try:
                if stt_route.kind == "http":
                    text, segments, error = media_probe.transcribe_http(
                        stt_route.endpoint,
                        stt_route.model,
                        wav_bytes,
                        transport=transport,
                        api_key_env=_auth_env(stt_route.provider),
                    )
                else:
                    text, segments, error = transcribe_cli(audio_wav)
            except (MediaRuntimeError, OSError) as exc:
                text, segments, error = None, None, str(exc)
            result["dialogue"] = {
                "provider": stt_route.provider,
                "model": stt_route.model,
                "state": "served" if text else "failed",
                "text": text,
                "segments": _window_segments(segments, window),
                "error": error,
            }
            if not text:
                result["ok"] = False
        elif serve_dialogue and audio_error is not None:
            result["dialogue"] = {
                "provider": stt_route.provider,
                "model": stt_route.model,
                "state": "failed",
                "text": None,
                "segments": [],
                "error": audio_error,
            }
        if not serve_paired and needs_vision and vision_route is not None:
            timestamps = (
                [] if kind == "image" else _vision_timestamps(window, vision_frames)
            )
            if kind == "image":
                try:
                    frames = [(0.0, convert_image(path, workdir / "image.png"))]
                except MediaRuntimeError as exc:
                    frames = []
                    result["ok"] = False
                    result["limitations"].append(f"Image decoding failed: {exc}")
            else:
                frames = []
                for index, timestamp in enumerate(timestamps):
                    try:
                        frame = extract_frame(
                            path, timestamp, workdir / f"frame-{index}.png"
                        )
                    except MediaRuntimeError as exc:
                        result["ok"] = False
                        result["limitations"].append(
                            f"Frame extraction failed at {timestamp:.1f}s: {exc}"
                        )
                        continue
                    frames.append((timestamp, frame))
            for timestamp, frame_path in frames:
                description, error = media_probe.chat_text(
                    vision_route.endpoint,
                    media_probe.build_image_request(
                        vision_route.endpoint,
                        vision_route.model,
                        frame_path.read_bytes(),
                        VISION_PROMPT,
                        max_tokens=300,
                        thinking_off=(vision_route.provider == "omlx"),
                    )[1],
                    transport=transport,
                    api_key_env=_auth_env(vision_route.provider),
                )
                result["vision"].append(
                    {
                        "timestamp": None if kind == "image" else timestamp,
                        "provider": vision_route.provider,
                        "model": vision_route.model,
                        "state": "served" if description else "failed",
                        "description": description,
                        "error": error,
                    }
                )
                if not description:
                    result["ok"] = False
        if serve_paired:
            result["paired_av"] = {
                "provider": paired_route.provider,
                "model": paired_route.model,
                "revision": paired_av.PROBE_REVISION,
            }
            for index, (offset, length) in enumerate(acoustic_offsets):
                sample = slice_wav(wav_bytes, offset, length)
                actual_length = _wav_seconds(sample) if len(sample) > 44 else 0
                if actual_length <= 0:
                    if vision_route is not None:
                        frame_timestamp = window.start + offset + length / 2
                        try:
                            frame = extract_frame(
                                path,
                                frame_timestamp,
                                workdir / f"paired-vision-{index}.png",
                            )
                        except MediaRuntimeError as exc:
                            result["ok"] = False
                            result["limitations"].append(
                                f"Paired frame extraction failed at {frame_timestamp:.1f}s: {exc}"
                            )
                        else:
                            _, body = media_probe.build_image_request(
                                vision_route.endpoint,
                                vision_route.model,
                                frame.read_bytes(),
                                VISION_PROMPT,
                                max_tokens=300,
                                thinking_off=(vision_route.provider == "omlx"),
                            )
                            description, error = media_probe.chat_text(
                                vision_route.endpoint,
                                body,
                                transport=transport,
                                api_key_env=_auth_env(vision_route.provider),
                            )
                            result["vision"].append(
                                {
                                    "timestamp": round(frame_timestamp, 3),
                                    "provider": vision_route.provider,
                                    "model": vision_route.model,
                                    "state": "served" if description else "failed",
                                    "description": description,
                                    "error": error,
                                }
                            )
                            if not description:
                                result["ok"] = False
                    result["acoustics"].append(
                        {
                            "start": round(window.start + offset, 3),
                            "end": round(window.start + offset, 3),
                            "provider": paired_route.provider,
                            "model": paired_route.model,
                            "state": "uncovered",
                            "description": None,
                            "error": "no audio available in this window",
                        }
                    )
                    result["ok"] = False
                    continue
                midpoint = (
                    window.start
                    + offset
                    + (actual_length / 2 if actual_length > 0 else length / 2)
                )
                try:
                    frame = extract_frame(
                        path, midpoint, workdir / f"paired-{index}.png"
                    )
                except MediaRuntimeError as exc:
                    result["ok"] = False
                    result["limitations"].append(
                        f"Paired frame extraction failed at {midpoint:.1f}s: {exc}"
                    )
                    continue
                url, body = paired_av.build_request(
                    paired_route.endpoint,
                    paired_route.model,
                    frame.read_bytes(),
                    sample,
                    prompt=paired_av.AV_PROMPT,
                )
                text, error = media_probe.chat_text(
                    paired_route.endpoint,
                    body,
                    transport=transport,
                    api_key_env=_auth_env(paired_route.provider),
                )
                observations = _paired_observations(text)
                state = "served" if observations else "failed"
                visual_text, audio_text = observations or (text, text)
                result["vision"].append(
                    {
                        "timestamp": round(midpoint, 3),
                        "provider": paired_route.provider,
                        "model": paired_route.model,
                        "state": state,
                        "description": visual_text,
                        "error": error,
                    }
                )
                result["acoustics"].append(
                    {
                        "start": round(window.start + offset, 3),
                        "end": round(window.start + offset + max(actual_length, 0), 3),
                        "provider": paired_route.provider,
                        "model": paired_route.model,
                        "state": state,
                        "description": audio_text,
                        "error": error,
                    }
                )
                if state != "served":
                    result["ok"] = False
            result["limitations"].append(
                "Paired AV observations come from one image+audio request per "
                "acoustic sample; the image-before-audio order was qualified."
            )
        if (
            not serve_paired
            and serve_acoustics
            and audio_error is None
            and wav_bytes is not None
        ):
            for offset, length in acoustic_offsets:
                sample = slice_wav(wav_bytes, offset, length)
                actual_length = _wav_seconds(sample) if len(sample) > 44 else 0
                if actual_length <= 0:
                    result["acoustics"].append(
                        {
                            "start": round(window.start + offset, 3),
                            "end": round(
                                window.start + offset + max(actual_length, 0), 3
                            ),
                            "provider": acoustic_route.provider,
                            "model": acoustic_route.model,
                            "state": "uncovered",
                            "description": None,
                            "error": "no audio available in this window",
                        }
                    )
                    result["ok"] = False
                    continue
                _, body = media_probe.build_audio_request(
                    acoustic_route.endpoint, acoustic_route.model, sample
                )
                description, error = media_probe.chat_text(
                    acoustic_route.endpoint,
                    body,
                    transport=transport,
                    api_key_env=_auth_env(acoustic_route.provider),
                )
                result["acoustics"].append(
                    {
                        "start": round(window.start + offset, 3),
                        "end": round(window.start + offset + actual_length, 3),
                        "provider": acoustic_route.provider,
                        "model": acoustic_route.model,
                        "state": "served" if description else "failed",
                        "description": description,
                        "error": error,
                    }
                )
                if not description:
                    result["ok"] = False
    if intent == "av" and paired_route is None:
        result["limitations"].append(
            "Audio and visual observations come from separate samples of the same "
            "window; they are not frame-accurate alignment."
        )
    return result
