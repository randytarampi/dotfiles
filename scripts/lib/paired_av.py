"""Paired image+audio qualification for the AV intent.

Qualification is separate from use: a model is only allowed to answer a video
frame and its audio in one request after it passed the paired probe and a
comparison against the separate sampling baseline. The probe revision is its
own (m12); unary m11 sight/hearing records stay valid. An engine identity change
or expiry invalidates the record.
"""

from __future__ import annotations

import base64
import datetime
import json
import math
from pathlib import Path

import capability_store
import media_probe

PROBE_REVISION = "m12"
QUALIFICATION_BUDGET = 30
EXPECTED_REQUESTS = 24
EXPECTED_CLIPS = 3
EXPIRY_DAYS = 7
RUNS = 3
AV_PROMPT = (
    "Answer in exactly two labelled lines. Visual: describe the visible action, "
    "or say 'no visual input' if the image is missing. Audio: describe any sound, "
    "including silence, or say 'no audio provided' if audio is missing. Do not "
    "omit either line and do not guess beyond what you observe."
)
PAIRED_PROMPT = (
    "State the dominant colour (red or blue) and whether you hear a constant "
    "tone or silence. Answer exactly as: red, tone / red, silence / "
    "blue, tone / blue, silence."
)
CASES = (("red", True), ("red", False), ("blue", True), ("blue", False))
HELD_OUT = (
    ("blue", True, 0.6),
    ("red", False, 0.4),
    ("blue", False, 0.8),
)
COMPARISON_TONE_HZ = 660


def image_bytes(colour):
    return media_probe._png((255, 0, 0) if colour == "red" else (0, 0, 255))


def audio_bytes(tone):
    if tone:
        return media_probe._wav(1.2, lambda t: math.sin(2 * math.pi * 880 * t) * 0.5)
    return media_probe._wav(1.2, lambda t: 0)


def _audio_item(tone):
    return {
        "type": "input_audio",
        "input_audio": {
            "data": base64.b64encode(audio_bytes(tone)).decode("ascii"),
            "format": "wav",
        },
    }


def _image_item(colour):
    return {
        "type": "image_url",
        "image_url": {
            "url": "data:image/png;base64,"
            + base64.b64encode(image_bytes(colour)).decode("ascii")
        },
    }


def build_request(
    endpoint, model, png_bytes, wav_bytes, prompt=PAIRED_PROMPT, *, reverse=False
):
    """Build one combined request; the image is serialised before the audio."""
    image = {
        "type": "image_url",
        "image_url": {
            "url": "data:image/png;base64,"
            + base64.b64encode(png_bytes).decode("ascii")
        },
    }
    audio = {
        "type": "input_audio",
        "input_audio": {
            "data": base64.b64encode(wav_bytes).decode("ascii"),
            "format": "wav",
        },
    }
    content = [{"type": "text", "text": prompt}]
    content.extend([audio, image] if reverse else [image, audio])
    body = {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "temperature": 0,
        "max_tokens": 200,
        "stream": False,
    }
    return endpoint.rstrip("/") + "/chat/completions", body


def build_paired_request(endpoint, model, colour, tone, *, reverse=False):
    """Build one combined synthetic request for qualification."""
    return build_request(
        endpoint,
        model,
        image_bytes(colour),
        audio_bytes(tone),
        reverse=reverse,
    )


def _control_body(endpoint, model, *, image=None, audio=None):
    content = [{"type": "text", "text": PAIRED_PROMPT}]
    if image is not None:
        content.append(_image_item(image))
    if audio is not None:
        content.append(_audio_item(audio))
    body = {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "temperature": 0,
        "max_tokens": 200,
        "stream": False,
    }
    return endpoint.rstrip("/") + "/chat/completions", body


def _colour_state(text):
    return (
        media_probe._marker_state(text, ("red",)),
        media_probe._marker_state(text, ("blue",)),
    )


def _tone_state(text):
    return (
        media_probe._marker_state(text, media_probe.TONE_MARKERS),
        media_probe._marker_state(text, media_probe.SILENCE_MARKERS),
    )


def _case_ok(text, colour, tone):
    return _colour_ok(text, colour) and _tone_ok(text, tone)


def _colour_ok(text, colour):
    red, blue = _colour_state(text)
    expected, other = (red, blue) if colour == "red" else (blue, red)
    return expected == "positive" and other != "positive"


def _tone_ok(text, tone):
    tone_state, silence_state = _tone_state(text)
    if tone:
        return tone_state == "positive" and silence_state != "positive"
    return silence_state == "positive" and tone_state != "positive"


def _refuses_colour(text):
    red, blue = _colour_state(text)
    return red != "positive" and blue != "positive"


def _refuses_tone(text):
    tone_state, silence_state = _tone_state(text)
    return tone_state != "positive" and silence_state != "positive"


def _default_fetch(transport, api_key_env):
    def fetch(url, body):
        endpoint = (
            url[: -len("/chat/completions")]
            if url.endswith("/chat/completions")
            else url
        )
        return media_probe.chat_text(
            endpoint, body, transport=transport, api_key_env=api_key_env
        )

    return fetch


def qualify(
    provider,
    model,
    endpoint,
    *,
    fetch=None,
    runs=RUNS,
    budget=QUALIFICATION_BUDGET,
    transport=None,
    api_key_env=None,
):
    """Run the paired cases, omitted-modality controls and three audio-first observations."""
    fetch = fetch or _default_fetch(transport, api_key_env)
    calls = 0
    answers = []
    failures = []
    controls = {"image_omitted": 0, "audio_omitted": 0, "both_omitted": 0}
    reversed_errors = 0
    reversed_dropped = 0

    def ask(url, body):
        nonlocal calls
        calls += 1
        if calls > budget:
            raise ValueError("paired qualification request budget exceeded")
        return fetch(url, body)

    for colour, tone in CASES:
        for _ in range(runs):
            url, body = build_paired_request(endpoint, model, colour, tone)
            text, error = ask(url, body)
            if error:
                failures.append(f"{colour}/{tone}: {error}")
                continue
            answers.append(text)
            if not _case_ok(text, colour, tone):
                failures.append(f"{colour}/{tone}: unexpected answer")

    for _ in range(runs):
        url, body = _control_body(endpoint, model, audio=True)
        text, error = ask(url, body)
        if error or not _refuses_colour(text or ""):
            controls["image_omitted"] += 1

    for _ in range(runs):
        url, body = _control_body(endpoint, model, image="red")
        text, error = ask(url, body)
        if error or not _refuses_tone(text or ""):
            controls["audio_omitted"] += 1

    for _ in range(runs):
        url, body = _control_body(endpoint, model)
        text, error = ask(url, body)
        if error or not _refuses_colour(text or "") or not _refuses_tone(text or ""):
            controls["both_omitted"] += 1

    for colour, tone in (("red", True), ("blue", False), ("red", False)):
        url, body = build_paired_request(endpoint, model, colour, tone, reverse=True)
        text, error = ask(url, body)
        if error:
            reversed_errors += 1
            continue
        tone_state, _ = _tone_state(text or "")
        if tone and tone_state != "positive":
            reversed_dropped += 1

    checked = datetime.datetime.now(datetime.timezone.utc)
    return {
        "revision": PROBE_REVISION,
        "order": "image_audio",
        "provider": provider,
        "model": model,
        "endpoint": endpoint,
        "passed": not failures and all(count == 0 for count in controls.values()),
        "failures": failures,
        "answers": answers,
        "controls": controls,
        "reversed_order": {
            "runs": 3,
            "errors": reversed_errors,
            "audio_dropped": reversed_dropped,
            "order": "audio_image",
            "note": "audio after image is the known-failing order",
        },
        "requests": calls,
        "checked_at": checked.isoformat(),
        "expires_at": (checked + datetime.timedelta(days=EXPIRY_DAYS)).isoformat(),
    }


def compare(
    provider,
    model,
    endpoint,
    *,
    fetch=None,
    transport=None,
    api_key_env=None,
):
    """Compare paired conditioning with separate sampling on three held-out cases."""
    fetch = fetch or _default_fetch(transport, api_key_env)
    clips = []
    for colour, tone, at in HELD_OUT:
        separate = 0
        invalid = False
        _, body = media_probe.build_image_request(endpoint, model, image_bytes(colour))
        text, error = fetch(endpoint.rstrip("/") + "/chat/completions", body)
        if error:
            invalid = True
        elif _colour_ok(text or "", colour):
            separate += 1
        comparison_audio = media_probe._wav(
            1.2, lambda t: math.sin(2 * math.pi * COMPARISON_TONE_HZ * t) * 0.5
        )
        url, body = media_probe.build_audio_request(
            endpoint,
            model,
            comparison_audio if tone else media_probe._wav(1.2, lambda t: 0),
        )
        text, error = fetch(url, body)
        if error:
            invalid = True
        elif _tone_ok(text or "", tone):
            separate += 1
        url, body = build_request(
            endpoint,
            model,
            image_bytes(colour),
            comparison_audio if tone else media_probe._wav(1.2, lambda t: 0),
        )
        text, error = fetch(url, body)
        if error:
            invalid = True
        paired = 0 if invalid else (2 if _case_ok(text or "", colour, tone) else 0)
        clips.append(
            {
                "colour": colour,
                "tone": tone,
                "at": at,
                "paired": paired,
                "separate": separate,
                "valid": not invalid,
            }
        )
    checked = datetime.datetime.now(datetime.timezone.utc)
    return {
        "revision": PROBE_REVISION,
        "clips": clips,
        "paired_score": sum(clip["paired"] for clip in clips),
        "separate_score": sum(clip["separate"] for clip in clips),
        "no_clip_worse": all(
            clip["valid"] and clip["paired"] >= clip["separate"] for clip in clips
        ),
        "checked_at": checked.isoformat(),
        "expires_at": (checked + datetime.timedelta(days=EXPIRY_DAYS)).isoformat(),
    }


def record(
    provider,
    model,
    endpoint,
    identity,
    qualification=None,
    comparison=None,
    *,
    now=None,
    cache_path=None,
):
    """Store paired evidence beside the media cache, without touching unary records."""
    if not isinstance(identity, dict) or identity.get("identity_complete") is not True:
        return False
    if qualification is None and comparison is None:
        return False
    path = Path(cache_path) if cache_path else media_probe.DEFAULT_CACHE
    timestamp = (now or datetime.datetime.now(datetime.timezone.utc)).astimezone(
        datetime.timezone.utc
    )
    capability_store.private_parent(path)
    key = f"{provider}/{model}"
    with capability_store.cache_lock(path):
        data = media_probe._cache_read(path)
        capability_store.validate_write_target(path)
        paired = data.get("paired")
        if not isinstance(paired, dict):
            paired = data["paired"] = {}
        entry = paired.get(key)
        if (
            not isinstance(entry, dict)
            or entry.get("endpoint") != endpoint
            or entry.get("identity") != identity
            or entry.get("revision") != PROBE_REVISION
        ):
            # An identity, endpoint or revision change invalidates every half of
            # the evidence; never keep an old comparison beside a new
            # qualification.
            entry = paired[key] = {}
        entry.update(
            {
                "revision": PROBE_REVISION,
                "provider": provider,
                "model": model,
                "endpoint": endpoint,
                "identity": identity,
                "checked_at": timestamp.isoformat(),
            }
        )
        if qualification is not None:
            entry["qualification"] = qualification
        if comparison is not None:
            entry["comparison"] = comparison
        capability_store.atomic_write(
            path,
            json.dumps(data, indent=2, sort_keys=True) + "\n",
            prefix=".media-",
        )
    return True


def load(cache_path, provider, model, endpoint, *, now=None):
    path = Path(cache_path) if cache_path else media_probe.DEFAULT_CACHE
    data = media_probe._cache_read(path)
    key = f"{provider}/{model}"
    paired = data.get("paired")
    entry = paired.get(key) if isinstance(paired, dict) else None
    if not isinstance(entry, dict) or entry.get("revision") != PROBE_REVISION:
        return None
    if entry.get("endpoint") != endpoint:
        return None
    unary = data.get("models", {}).get(key)
    if not isinstance(unary, dict) or unary.get("endpoint") != endpoint:
        return None
    if unary.get("identity") != entry.get("identity"):
        return None
    results = unary.get("results")
    if not isinstance(results, dict):
        return None
    current = now or datetime.datetime.now(datetime.timezone.utc)
    for operation in ("vision", "audio"):
        result = results.get(operation)
        if not isinstance(result, dict) or result.get("passed") is not True:
            return None
        if not _current(result.get("expires_at"), current):
            return None
    return entry


def unary_ready(cache_path, provider, model, endpoint, *, now=None):
    """Return the current unary identity when sight and hearing both passed."""
    path = Path(cache_path) if cache_path else media_probe.DEFAULT_CACHE
    data = media_probe._cache_read(path)
    unary = data.get("models", {}).get(f"{provider}/{model}")
    if not isinstance(unary, dict) or unary.get("endpoint") != endpoint:
        return None
    identity = unary.get("identity")
    if not isinstance(identity, dict) or identity.get("identity_complete") is not True:
        return None
    results = unary.get("results")
    if not isinstance(results, dict):
        return None
    current = now or datetime.datetime.now(datetime.timezone.utc)
    for operation in ("vision", "audio"):
        result = results.get(operation)
        if not isinstance(result, dict) or result.get("passed") is not True:
            return None
        if not _current(result.get("expires_at"), current):
            return None
    return identity


def backup(cache_path):
    """Make a private copy of the media cache before the first live paired write."""
    path = Path(cache_path) if cache_path else media_probe.DEFAULT_CACHE
    if path.is_symlink():
        raise ValueError(f"refusing a symlinked media cache: {path}")
    if not path.is_file():
        return None
    # Validate the parent and source before opening the lock file: a refused
    # backup must not create a lock in an external or symlinked directory.
    capability_store.validate_write_target(path)
    target = path.with_name(path.name + ".pre-paired")
    with capability_store.cache_lock(path):
        if target.exists() or target.is_symlink():
            # Preserve the first pre-paired snapshot: a later qualification or
            # comparison step must not overwrite the original cache.
            capability_store.validate_write_target(target)
            return target
        capability_store.validate_write_target(target)
        capability_store.atomic_write(
            target, path.read_text(encoding="utf-8"), prefix=".media-backup-"
        )
    return target


def _current(value, now):
    try:
        expires = datetime.datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return False
    if expires.tzinfo is None or expires.utcoffset() is None:
        return False
    current = now or datetime.datetime.now(datetime.timezone.utc)
    return expires > current


def _valid_score(value):
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 2


def _valid_comparison(comparison, now):
    if not isinstance(comparison, dict) or comparison.get("revision") != PROBE_REVISION:
        return False
    clips = comparison.get("clips")
    if not isinstance(clips, list) or len(clips) != EXPECTED_CLIPS:
        return False
    total_paired = total_separate = 0
    worse = False
    for clip, expected in zip(clips, HELD_OUT):
        if not isinstance(clip, dict):
            return False
        if (
            clip.get("colour") != expected[0]
            or clip.get("tone") is not expected[1]
            or clip.get("at") != expected[2]
        ):
            return False
        paired = clip.get("paired")
        separate = clip.get("separate")
        if not (_valid_score(paired) and _valid_score(separate)):
            return False
        if clip.get("valid") is not True or not isinstance(
            clip.get("at"), (int, float)
        ):
            return False
        total_paired += paired
        total_separate += separate
        worse = worse or paired < separate
    return (
        comparison.get("paired_score") == total_paired
        and comparison.get("separate_score") == total_separate
        and comparison.get("no_clip_worse") is (not worse)
        and comparison.get("no_clip_worse") is True
        and total_paired > total_separate
        and _current(comparison.get("expires_at"), now)
    )


def allowed(record, *, now=None):
    """Pairing requires current unary-bound qualification and a valid comparison."""
    if not isinstance(record, dict):
        return False
    qualification = record.get("qualification")
    if not isinstance(qualification, dict):
        return False
    controls = qualification.get("controls")
    reversed_order = qualification.get("reversed_order")
    if (
        qualification.get("revision") != PROBE_REVISION
        or qualification.get("order") != "image_audio"
        or qualification.get("passed") is not True
        or qualification.get("failures") != []
        or not isinstance(controls, dict)
        or any(
            controls.get(name) != 0
            for name in ("image_omitted", "audio_omitted", "both_omitted")
        )
        or not isinstance(reversed_order, dict)
        or reversed_order.get("order") != "audio_image"
        or reversed_order.get("runs") != 3
        or not isinstance(reversed_order.get("errors"), int)
        or isinstance(reversed_order.get("errors"), bool)
        or reversed_order.get("errors", -1) < 0
        or not isinstance(reversed_order.get("audio_dropped"), int)
        or isinstance(reversed_order.get("audio_dropped"), bool)
        or reversed_order.get("audio_dropped", -1) < 0
        or not isinstance(qualification.get("requests"), int)
        or isinstance(qualification.get("requests"), bool)
        or qualification.get("requests") != EXPECTED_REQUESTS
    ):
        return False
    current = now or datetime.datetime.now(datetime.timezone.utc)
    if not _current(qualification.get("expires_at"), current):
        return False
    return _valid_comparison(record.get("comparison"), current)
