import io
import wave

import pytest

import datetime

import media_intents
import media_routes
import paired_av


def wav_bytes(seconds=2.0):
    output = io.BytesIO()
    with wave.open(output, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(16000)
        target.writeframes(b"\x00\x00" * int(seconds * 16000))
    return output.getvalue()


def routes(vision=True, acoustic=True, stt=True):
    def route(operation, name, state):
        return media_routes.MediaRoute(
            operation=operation,
            provider="local",
            model=name,
            kind="http",
            endpoint="http://localhost/v1",
            state=state,
            reason="",
            features={"image": None, "audio": None, "video": None},
        )

    return media_routes.MediaRoutes(
        stt=(
            route("stt", "asr", "available")
            if stt
            else media_routes.MediaRoute(
                operation="stt",
                provider="",
                model="",
                kind="",
                endpoint="",
                state="unsupported",
                reason="",
                features={},
            )
        ),
        tts=(),
        vision=(route("vision", "sight", "qualified"),) if vision else (),
        acoustic=(route("acoustic", "hearing", "qualified"),) if acoustic else (),
    )


def test_plan_window_clamps_and_rejects():
    window = media_intents.plan_window(100.0, start=90, duration_s=30)
    assert (window.start, window.duration) == (90.0, 10.0)
    with pytest.raises(media_intents.MediaIntentError):
        media_intents.plan_window(100.0, duration_s=61)
    with pytest.raises(media_intents.MediaIntentError):
        media_intents.plan_window(100.0, start=100)
    with pytest.raises(media_intents.MediaIntentError):
        media_intents.plan_window(0)


def test_intent_and_kind_validation():
    assert media_intents.media_kind(media_intents.Path("a.mp4")) == "video"
    assert media_intents.media_kind(media_intents.Path("a.wav")) == "audio"
    assert media_intents.media_kind(media_intents.Path("a.png")) == "image"
    with pytest.raises(media_intents.MediaIntentError):
        media_intents.media_kind(media_intents.Path("a.m3u8"))
    with pytest.raises(media_intents.MediaIntentError):
        media_intents.validate_intent("image", "dialogue")
    with pytest.raises(media_intents.MediaIntentError):
        media_intents.validate_intent("audio", "av")


def test_dry_run_plans_without_extraction_or_inference(monkeypatch, tmp_path):
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"not read")
    monkeypatch.setattr(media_intents, "probe_duration", lambda *a, **k: 100.0)
    monkeypatch.setattr(
        media_intents.media_routes, "resolve_media_routes", lambda **k: routes()
    )
    monkeypatch.setattr(
        media_intents, "extract_audio", lambda *a, **k: pytest.fail("no extraction")
    )
    monkeypatch.setattr(
        media_intents, "extract_frame", lambda *a, **k: pytest.fail("no extraction")
    )
    result = media_intents.inspect_media(
        media, intent="av", duration_s=10, dry_run=True
    )
    assert result["dry_run"] is True
    assert result["window"] == {"start": 0.0, "duration": 10.0, "file_duration": 100.0}
    assert len(result["planned"]["vision_timestamps"]) == 3
    assert len(result["planned"]["acoustic_samples"]) == 3


def test_inspect_composes_labelled_samples(monkeypatch, tmp_path):
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"not read")
    monkeypatch.setattr(media_intents, "probe_duration", lambda *a, **k: 10.0)
    monkeypatch.setattr(
        media_intents.media_routes, "resolve_media_routes", lambda **k: routes()
    )

    def extract_audio(path, window, destination, **kwargs):
        destination.write_bytes(wav_bytes(2.0))
        return destination

    def extract_frame(path, timestamp, destination, **kwargs):
        destination.write_bytes(b"png")
        return destination

    def chat_text(endpoint, body, **kwargs):
        content = body["messages"][0]["content"]
        if any(part.get("type") == "image_url" for part in content):
            return "a red cube", None
        return "a beep", None

    monkeypatch.setattr(media_intents, "extract_audio", extract_audio)
    monkeypatch.setattr(media_intents, "extract_frame", extract_frame)
    monkeypatch.setattr(
        media_intents.media_probe,
        "transcribe_http",
        lambda *a, **k: (
            "hello",
            [{"start": 0.0, "end": 0.5, "text": "hello"}],
            None,
        ),
    )
    monkeypatch.setattr(media_intents.media_probe, "chat_text", chat_text)
    result = media_intents.inspect_media(
        media, intent="av", duration_s=2.0, acoustic_samples=1
    )
    assert result["ok"] is True
    assert result["dialogue"]["text"] == "hello"
    assert result["dialogue"]["segments"] == [
        {"start": 0.0, "end": 0.5, "text": "hello"}
    ]
    assert result["vision"][0]["description"] == "a red cube"
    assert result["acoustics"][0]["description"] == "a beep"
    assert result["limitations"]
    assert "not the whole file" in result["limitations"][0]


def test_missing_qualified_vision_fails_an_av_request(monkeypatch, tmp_path):
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"")
    monkeypatch.setattr(media_intents, "probe_duration", lambda *a, **k: 5.0)
    monkeypatch.setattr(
        media_intents.media_routes,
        "resolve_media_routes",
        lambda **k: routes(vision=False, stt=False, acoustic=False),
    )
    monkeypatch.setattr(
        media_intents, "extract_frame", lambda *a, **k: pytest.fail("no dispatch")
    )
    monkeypatch.setattr(
        media_intents, "extract_audio", lambda *a, **k: pytest.fail("no dispatch")
    )
    result = media_intents.inspect_media(media, intent="av")
    assert result["ok"] is False
    assert any("vision" in line for line in result["limitations"])


def test_unqualified_acoustics_fail_an_acoustics_request(monkeypatch, tmp_path):
    media = tmp_path / "clip.wav"
    media.write_bytes(b"")
    monkeypatch.setattr(media_intents, "probe_duration", lambda *a, **k: 5.0)
    monkeypatch.setattr(
        media_intents.media_routes,
        "resolve_media_routes",
        lambda **k: routes(acoustic=False, stt=False),
    )
    result = media_intents.inspect_media(media, intent="acoustics")
    assert result["ok"] is False


def test_image_vision_uses_one_frame_and_no_duration_probe(monkeypatch, tmp_path):
    image = tmp_path / "still.png"
    image.write_bytes(b"png")
    monkeypatch.setattr(
        media_intents, "probe_duration", lambda *a, **k: pytest.fail("no probe")
    )
    monkeypatch.setattr(
        media_intents.media_routes, "resolve_media_routes", lambda **k: routes()
    )

    def convert_image(path, destination, **kwargs):
        destination.write_bytes(b"png")
        return destination

    monkeypatch.setattr(media_intents, "convert_image", convert_image)
    monkeypatch.setattr(
        media_intents.media_probe,
        "chat_text",
        lambda *a, **k: ("a blue square", None),
    )
    result = media_intents.inspect_media(image, intent="vision")
    assert result["window"] is None
    assert result["vision"] == [
        {
            "timestamp": None,
            "provider": "local",
            "model": "sight",
            "state": "served",
            "description": "a blue square",
            "error": None,
        }
    ]


def test_plan_window_rejects_non_finite_values():
    for value in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(media_intents.MediaIntentError):
            media_intents.plan_window(value)
        with pytest.raises(media_intents.MediaIntentError):
            media_intents.plan_window(10.0, start=value)
        with pytest.raises(media_intents.MediaIntentError):
            media_intents.plan_window(10.0, duration_s=value)


def test_short_window_yields_one_bounded_acoustic_range():
    window = media_intents.Window(10.0, 2.0, 100.0)
    assert media_intents._acoustic_offsets(window, 3) == [(0.0, 2.0)]


def test_av_requires_an_acoustic_route(monkeypatch, tmp_path):
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"")
    monkeypatch.setattr(media_intents, "probe_duration", lambda *a, **k: 5.0)
    monkeypatch.setattr(
        media_intents.media_routes,
        "resolve_media_routes",
        lambda **k: routes(acoustic=False),
    )

    def extract_audio(path, window, destination, **kwargs):
        destination.write_bytes(wav_bytes(2.0))
        return destination

    def extract_frame(path, timestamp, destination, **kwargs):
        destination.write_bytes(b"png")
        return destination

    monkeypatch.setattr(media_intents, "extract_audio", extract_audio)
    monkeypatch.setattr(media_intents, "extract_frame", extract_frame)
    monkeypatch.setattr(
        media_intents.media_probe,
        "transcribe_http",
        lambda *a, **k: ("hello", None, None),
    )
    monkeypatch.setattr(
        media_intents.media_probe, "chat_text", lambda *a, **k: ("a cube", None)
    )
    result = media_intents.inspect_media(media, intent="av")
    assert result["dialogue"]["state"] == "served"
    assert result["vision"][0]["state"] == "served"
    assert result["ok"] is False
    assert any("acoustic" in line for line in result["limitations"])


def test_audio_extraction_failure_still_attempts_vision(monkeypatch, tmp_path):
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"")
    monkeypatch.setattr(media_intents, "probe_duration", lambda *a, **k: 5.0)
    monkeypatch.setattr(
        media_intents.media_routes, "resolve_media_routes", lambda **k: routes()
    )
    monkeypatch.setattr(
        media_intents,
        "extract_audio",
        lambda *a, **k: (_ for _ in ()).throw(
            media_intents.MediaRuntimeError("ffmpeg failed")
        ),
    )

    def extract_frame(path, timestamp, destination, **kwargs):
        destination.write_bytes(b"png")
        return destination

    monkeypatch.setattr(media_intents, "extract_frame", extract_frame)
    monkeypatch.setattr(
        media_intents.media_probe, "chat_text", lambda *a, **k: ("a cube", None)
    )
    result = media_intents.inspect_media(media, intent="av")
    assert result["dialogue"]["state"] == "failed"
    assert result["vision"][0]["state"] == "served"
    assert result["acoustics"] == []
    assert result["ok"] is False


def test_segments_are_clamped_and_malformed_ones_dropped(monkeypatch, tmp_path):
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"")
    monkeypatch.setattr(media_intents, "probe_duration", lambda *a, **k: 2.0)
    monkeypatch.setattr(
        media_intents.media_routes,
        "resolve_media_routes",
        lambda **k: routes(vision=False, acoustic=False),
    )

    def extract_audio(path, window, destination, **kwargs):
        destination.write_bytes(wav_bytes(2.0))
        return destination

    monkeypatch.setattr(media_intents, "extract_audio", extract_audio)
    monkeypatch.setattr(
        media_intents.media_probe,
        "transcribe_http",
        lambda *a, **k: (
            "hello",
            [
                {"start": -5, "end": 1, "text": "first"},
                {"start": 1, "end": 99, "text": "second"},
                {"start": 2, "end": 2, "text": "empty"},
                {"start": float("nan"), "end": 1, "text": "bad"},
            ],
            None,
        ),
    )
    result = media_intents.inspect_media(media, intent="dialogue", duration_s=2.0)
    assert result["dialogue"]["segments"] == [
        {"start": 0.0, "end": 1.0, "text": "first"},
        {"start": 1.0, "end": 2.0, "text": "second"},
    ]


def test_too_short_a_window_cannot_succeed_for_acoustics(monkeypatch, tmp_path):
    media = tmp_path / "clip.wav"
    media.write_bytes(b"")
    monkeypatch.setattr(media_intents, "probe_duration", lambda *a, **k: 0.25)
    monkeypatch.setattr(
        media_intents.media_routes, "resolve_media_routes", lambda **k: routes()
    )

    def extract_audio(path, window, destination, **kwargs):
        destination.write_bytes(wav_bytes(0.25))
        return destination

    monkeypatch.setattr(media_intents, "extract_audio", extract_audio)
    monkeypatch.setattr(
        media_intents.media_probe, "chat_text", lambda *a, **k: ("a beep", None)
    )
    result = media_intents.inspect_media(media, intent="acoustics")
    assert result["ok"] is False
    assert result["acoustics"] == []
    assert any("too short" in line for line in result["limitations"])


def test_frame_extraction_failure_keeps_the_dialogue_arm(monkeypatch, tmp_path):
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"")
    monkeypatch.setattr(media_intents, "probe_duration", lambda *a, **k: 5.0)
    monkeypatch.setattr(
        media_intents.media_routes, "resolve_media_routes", lambda **k: routes()
    )

    def extract_audio(path, window, destination, **kwargs):
        destination.write_bytes(wav_bytes(2.0))
        return destination

    monkeypatch.setattr(media_intents, "extract_audio", extract_audio)
    monkeypatch.setattr(
        media_intents,
        "extract_frame",
        lambda *a, **k: (_ for _ in ()).throw(
            media_intents.MediaRuntimeError("bad frame")
        ),
    )
    monkeypatch.setattr(
        media_intents.media_probe,
        "transcribe_http",
        lambda *a, **k: ("hello", None, None),
    )
    result = media_intents.inspect_media(media, intent="av")
    assert result["dialogue"]["state"] == "served"
    assert result["vision"] == []
    assert result["ok"] is False


def test_unverified_candidates_are_reported_not_called_unsupported(
    monkeypatch, tmp_path
):
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"")
    monkeypatch.setattr(media_intents, "probe_duration", lambda *a, **k: 5.0)
    unverified = routes()
    unverified = media_intents.media_routes.MediaRoutes(
        stt=unverified.stt,
        tts=(),
        vision=(
            media_intents.media_routes.MediaRoute(
                operation="vision",
                provider="omlx",
                model="candidate",
                kind="http",
                endpoint="http://localhost/v1",
                state="unverified",
                reason="not probed",
                features={"image": None, "audio": None, "video": None},
            ),
        ),
        acoustic=(),
    )
    monkeypatch.setattr(
        media_intents.media_routes, "resolve_media_routes", lambda **k: unverified
    )
    monkeypatch.setattr(
        media_intents, "extract_audio", lambda *a, **k: pytest.fail("no dispatch")
    )
    result = media_intents.inspect_media(media, intent="vision")
    assert result["routes"]["vision"]["state"] == "unverified"
    assert result["ok"] is False


def test_image_rejects_window_options(monkeypatch, tmp_path):
    image = tmp_path / "still.png"
    image.write_bytes(b"png")
    monkeypatch.setattr(
        media_intents.media_routes, "resolve_media_routes", lambda **k: routes()
    )
    with pytest.raises(media_intents.MediaIntentError):
        media_intents.inspect_media(image, intent="vision", start=1.0)
    with pytest.raises(media_intents.MediaIntentError):
        media_intents.inspect_media(image, intent="vision", duration_s=float("nan"))


def test_concat_manifest_is_rejected_before_ffmpeg(tmp_path):
    media = tmp_path / "playlist.mp4"
    media.write_bytes(b"ffconcat version 1.0\nfile /etc/passwd\n")
    with pytest.raises(media_intents.MediaRuntimeError, match="playlist or concat"):
        media_intents.probe_duration(media)


def test_zero_length_acoustic_sample_is_uncovered(monkeypatch, tmp_path):
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"not read")
    monkeypatch.setattr(media_intents, "probe_duration", lambda *a, **k: 10.0)
    monkeypatch.setattr(
        media_intents.media_routes, "resolve_media_routes", lambda **k: routes()
    )

    def extract_audio(path, window, destination, **kwargs):
        destination.write_bytes(wav_bytes(1.0))
        return destination

    monkeypatch.setattr(media_intents, "extract_audio", extract_audio)
    monkeypatch.setattr(media_intents, "slice_wav", lambda *_: b"")
    result = media_intents.inspect_media(
        media, intent="acoustics", duration_s=2.0, acoustic_samples=1
    )
    assert result["ok"] is False
    assert result["acoustics"][0]["state"] == "uncovered"


def paired_routes():
    def route(operation):
        return media_routes.MediaRoute(
            operation=operation,
            provider="omlx",
            model="paired",
            kind="http",
            endpoint="http://127.0.0.1:11427/v1",
            state="qualified",
            reason="",
            features={"image": None, "audio": None, "video": None},
        )

    return media_routes.MediaRoutes(
        stt=media_routes.MediaRoute(
            operation="stt",
            provider="",
            model="",
            kind="",
            endpoint="",
            state="unsupported",
            reason="",
            features={},
        ),
        tts=(),
        vision=(route("vision"),),
        acoustic=(route("acoustic"),),
    )


def test_qualified_paired_route_sends_one_combined_request(monkeypatch, tmp_path):
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"")
    monkeypatch.setattr(media_intents, "probe_duration", lambda *a, **k: 5.0)
    monkeypatch.setattr(
        media_intents.media_routes,
        "resolve_media_routes",
        lambda **k: paired_routes(),
    )

    def extract_audio(path, window, destination, **kwargs):
        destination.write_bytes(wav_bytes(2.0))
        return destination

    monkeypatch.setattr(media_intents, "extract_audio", extract_audio)

    def extract_frame(path, timestamp, destination, **kwargs):
        destination.write_bytes(paired_av.image_bytes("red"))
        return destination

    monkeypatch.setattr(media_intents, "extract_frame", extract_frame)
    bodies = []

    def chat_text(endpoint, body, **kwargs):
        bodies.append(body)
        return "Visual: a red square.\nAudio: a steady hum.", None

    monkeypatch.setattr(media_intents.media_probe, "chat_text", chat_text)
    now = datetime.datetime.now(datetime.timezone.utc)
    expires = (now + datetime.timedelta(days=1)).isoformat()
    cache = tmp_path / "media.json"
    identity = {"identity_complete": True}
    media_intents.media_probe.record_media_results(
        "omlx",
        "paired",
        endpoint="http://127.0.0.1:11427/v1",
        identity=identity,
        vision=media_intents.media_probe.MediaProbeOutcome(True, "ok"),
        audio=media_intents.media_probe.MediaProbeOutcome(True, "ok"),
        cache_path=cache,
    )
    assert paired_av.record(
        "omlx",
        "paired",
        "http://127.0.0.1:11427/v1",
        identity,
        {
            "revision": paired_av.PROBE_REVISION,
            "order": "image_audio",
            "passed": True,
            "requests": 24,
            "failures": [],
            "controls": {
                "image_omitted": 0,
                "audio_omitted": 0,
                "both_omitted": 0,
            },
            "reversed_order": {
                "runs": 3,
                "order": "audio_image",
                "errors": 0,
                "audio_dropped": 1,
            },
            "expires_at": expires,
        },
        {
            "revision": paired_av.PROBE_REVISION,
            "clips": [
                {
                    "colour": "blue",
                    "tone": True,
                    "at": 0.6,
                    "valid": True,
                    "paired": 2,
                    "separate": 1,
                },
                {
                    "colour": "red",
                    "tone": False,
                    "at": 0.4,
                    "valid": True,
                    "paired": 2,
                    "separate": 2,
                },
                {
                    "colour": "blue",
                    "tone": False,
                    "at": 0.8,
                    "valid": True,
                    "paired": 2,
                    "separate": 1,
                },
            ],
            "paired_score": 6,
            "separate_score": 4,
            "no_clip_worse": True,
            "expires_at": expires,
        },
        cache_path=cache,
    )

    result = media_intents.inspect_media(media, intent="av", cache_path=cache)

    assert result["paired_av"]["model"] == "paired"
    assert result["vision"][0]["description"] == "a red square."
    assert result["acoustics"][0]["description"] == "a steady hum."
    assert len(bodies) == len(result["acoustics"]) > 0
    assert len(result["vision"]) == len(result["acoustics"])
    for body in bodies:
        types_ = [item["type"] for item in body["messages"][0]["content"]]
        assert types_ == ["text", "image_url", "input_audio"]


def test_paired_abstention_fails_the_public_result(monkeypatch, tmp_path):
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"")
    monkeypatch.setattr(media_intents, "probe_duration", lambda *a, **k: 5.0)
    monkeypatch.setattr(
        media_intents.media_routes,
        "resolve_media_routes",
        lambda **k: paired_routes(),
    )

    def extract_audio(path, window, destination, **kwargs):
        destination.write_bytes(wav_bytes(2.0))
        return destination

    monkeypatch.setattr(media_intents, "extract_audio", extract_audio)

    def extract_frame(path, timestamp, destination, **kwargs):
        destination.write_bytes(paired_av.image_bytes("red"))
        return destination

    monkeypatch.setattr(media_intents, "extract_frame", extract_frame)
    monkeypatch.setattr(
        media_intents.media_probe,
        "chat_text",
        lambda *a, **k: ("I cannot determine that.", None),
    )
    now = datetime.datetime.now(datetime.timezone.utc)
    expires = (now + datetime.timedelta(days=1)).isoformat()
    cache = tmp_path / "media.json"
    identity = {"identity_complete": True}
    media_intents.media_probe.record_media_results(
        "omlx",
        "paired",
        endpoint="http://127.0.0.1:11427/v1",
        identity=identity,
        vision=media_intents.media_probe.MediaProbeOutcome(True, "ok"),
        audio=media_intents.media_probe.MediaProbeOutcome(True, "ok"),
        cache_path=cache,
    )
    assert paired_av.record(
        "omlx",
        "paired",
        "http://127.0.0.1:11427/v1",
        identity,
        {
            "revision": paired_av.PROBE_REVISION,
            "order": "image_audio",
            "passed": True,
            "requests": 24,
            "failures": [],
            "controls": {
                "image_omitted": 0,
                "audio_omitted": 0,
                "both_omitted": 0,
            },
            "reversed_order": {
                "runs": 3,
                "order": "audio_image",
                "errors": 0,
                "audio_dropped": 1,
            },
            "expires_at": expires,
        },
        {
            "revision": paired_av.PROBE_REVISION,
            "clips": [
                {
                    "colour": "blue",
                    "tone": True,
                    "at": 0.6,
                    "valid": True,
                    "paired": 2,
                    "separate": 1,
                },
                {
                    "colour": "red",
                    "tone": False,
                    "at": 0.4,
                    "valid": True,
                    "paired": 2,
                    "separate": 2,
                },
                {
                    "colour": "blue",
                    "tone": False,
                    "at": 0.8,
                    "valid": True,
                    "paired": 2,
                    "separate": 1,
                },
            ],
            "paired_score": 6,
            "separate_score": 4,
            "no_clip_worse": True,
            "expires_at": expires,
        },
        cache_path=cache,
    )

    result = media_intents.inspect_media(media, intent="av", cache_path=cache)

    assert result["paired_av"]["model"] == "paired"
    assert result["vision"] and all(
        entry["state"] == "failed" for entry in result["vision"]
    )
    assert result["ok"] is False


def _seed_paired_cache(cache):
    now = datetime.datetime.now(datetime.timezone.utc)
    expires = (now + datetime.timedelta(days=1)).isoformat()
    identity = {"identity_complete": True}
    media_intents.media_probe.record_media_results(
        "omlx",
        "paired",
        endpoint="http://127.0.0.1:11427/v1",
        identity=identity,
        vision=media_intents.media_probe.MediaProbeOutcome(True, "ok"),
        audio=media_intents.media_probe.MediaProbeOutcome(True, "ok"),
        cache_path=cache,
    )
    paired_av.record(
        "omlx",
        "paired",
        "http://127.0.0.1:11427/v1",
        identity,
        {
            "revision": paired_av.PROBE_REVISION,
            "order": "image_audio",
            "passed": True,
            "requests": 24,
            "failures": [],
            "controls": {
                "image_omitted": 0,
                "audio_omitted": 0,
                "both_omitted": 0,
            },
            "reversed_order": {
                "runs": 3,
                "order": "audio_image",
                "errors": 0,
                "audio_dropped": 1,
            },
            "expires_at": expires,
        },
        {
            "revision": paired_av.PROBE_REVISION,
            "clips": [
                {
                    "colour": "blue",
                    "tone": True,
                    "at": 0.6,
                    "valid": True,
                    "paired": 2,
                    "separate": 1,
                },
                {
                    "colour": "red",
                    "tone": False,
                    "at": 0.4,
                    "valid": True,
                    "paired": 2,
                    "separate": 2,
                },
                {
                    "colour": "blue",
                    "tone": False,
                    "at": 0.8,
                    "valid": True,
                    "paired": 2,
                    "separate": 1,
                },
            ],
            "paired_score": 6,
            "separate_score": 4,
            "no_clip_worse": True,
            "expires_at": expires,
        },
        cache_path=cache,
    )


def test_paired_plan_reports_the_paired_timestamps(monkeypatch, tmp_path):
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"")
    monkeypatch.setattr(media_intents, "probe_duration", lambda *a, **k: 5.0)
    monkeypatch.setattr(
        media_intents.media_routes,
        "resolve_media_routes",
        lambda **k: paired_routes(),
    )
    cache = tmp_path / "media.json"
    _seed_paired_cache(cache)

    plan = media_intents.plan_inspection(media, intent="av", cache_path=cache)

    assert plan["planned"]["paired_av"] is True
    assert (
        len(plan["planned"]["vision_timestamps"])
        == len(plan["planned"]["acoustic_samples"])
        > 0
    )


def test_paired_empty_audio_is_recorded_uncovered(monkeypatch, tmp_path):
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"")
    monkeypatch.setattr(media_intents, "probe_duration", lambda *a, **k: 5.0)
    monkeypatch.setattr(
        media_intents.media_routes,
        "resolve_media_routes",
        lambda **k: paired_routes(),
    )

    def extract_audio(path, window, destination, **kwargs):
        destination.write_bytes(wav_bytes(0))
        return destination

    monkeypatch.setattr(media_intents, "extract_audio", extract_audio)

    def extract_frame(path, timestamp, destination, **kwargs):
        destination.write_bytes(paired_av.image_bytes("red"))
        return destination

    monkeypatch.setattr(media_intents, "extract_frame", extract_frame)
    calls = []
    monkeypatch.setattr(
        media_intents.media_probe,
        "chat_text",
        lambda *a, **k: calls.append(1) or ("a red square", None),
    )
    cache = tmp_path / "media.json"
    _seed_paired_cache(cache)

    result = media_intents.inspect_media(media, intent="av", cache_path=cache)

    assert result["paired_av"]["model"] == "paired"
    assert result["vision"] and all(
        entry["state"] == "served" for entry in result["vision"]
    )
    assert result["acoustics"] and all(
        entry["state"] == "uncovered" for entry in result["acoustics"]
    )
    assert result["ok"] is False
    assert calls


def test_paired_answer_missing_a_visual_arm_is_failed(monkeypatch, tmp_path):
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"")
    monkeypatch.setattr(media_intents, "probe_duration", lambda *a, **k: 5.0)
    monkeypatch.setattr(
        media_intents.media_routes,
        "resolve_media_routes",
        lambda **k: paired_routes(),
    )

    def extract_audio(path, window, destination, **kwargs):
        destination.write_bytes(wav_bytes(2.0))
        return destination

    monkeypatch.setattr(media_intents, "extract_audio", extract_audio)

    def extract_frame(path, timestamp, destination, **kwargs):
        destination.write_bytes(paired_av.image_bytes("red"))
        return destination

    monkeypatch.setattr(media_intents, "extract_frame", extract_frame)
    monkeypatch.setattr(
        media_intents.media_probe,
        "chat_text",
        lambda *a, **k: (
            "Visual: I cannot see the image.\nAudio: a steady tone.",
            None,
        ),
    )
    cache = tmp_path / "media.json"
    _seed_paired_cache(cache)

    result = media_intents.inspect_media(media, intent="av", cache_path=cache)

    assert result["vision"] and all(
        entry["state"] == "failed" for entry in result["vision"]
    )
    assert result["ok"] is False


def test_paired_answer_requires_both_labelled_arms():
    assert media_intents._paired_answer_ok(
        "Visual: A red square; no visual movement.\nAudio: A steady hum."
    )
    assert not media_intents._paired_answer_ok(
        "A red square fills the frame; no visual movement occurs, and a steady hum is audible."
    )
    assert not media_intents._paired_answer_ok(
        "Visual: a red square.\nAudio: no audio was provided."
    )
    assert not media_intents._paired_answer_ok(
        "Visual: no visual input.\nAudio: a steady hum."
    )
    assert not media_intents._paired_answer_ok(
        "Visual: I cannot see the image.\nAudio: a tone."
    )
