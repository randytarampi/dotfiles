import datetime
import json

import pytest

import media_probe as mp


def scripted(answers):
    queue = list(answers)

    def transport(url, body, headers, timeout):
        text = queue.pop(0)
        return 200, json.dumps({"choices": [{"message": {"content": text}}]}).encode()

    return transport


def outcome(passed, reason="reason"):
    return mp.MediaProbeOutcome(passed, reason, ("short answer",))


def fixture_keywords():
    clips, error = mp.load_speech_fixtures()
    assert error is None and len(clips) == 2
    return [", ".join(keywords[:3]) for _, _, keywords in clips]


def test_hearing_passes_every_stimulus_and_fixture():
    first, second = fixture_keywords()
    answers = [
        "Silence.",
        "A high-pitched electronic beep.",
        "Water flowing.",
        "A beep, then water flowing.",
        "Water flowing, then a beep.",
        first,
        second,
    ]
    result = mp.probe_hearing(
        "ollama", "m", endpoint="http://localhost/v1", transport=scripted(answers)
    )
    assert result.passed is True


def test_fabricated_silence_fails():
    result = mp.probe_hearing(
        "ollama",
        "m",
        endpoint="http://localhost/v1",
        transport=scripted(["A person is speaking."]),
    )
    assert result.passed is False


def test_tone_and_noise_out_of_order_fail():
    first, second = fixture_keywords()
    answers = [
        "Silence.",
        "A beep.",
        "Water flowing.",
        "Water flowing, then a beep.",
        "Water flowing, then a beep.",
        first,
        second,
    ]
    result = mp.probe_hearing(
        "ollama", "m", endpoint="http://localhost/v1", transport=scripted(answers)
    )
    assert result.passed is False
    assert "tone then noise" in result.reason


def test_speech_hallucination_on_tone_fails():
    first, second = fixture_keywords()
    answers = [
        "Silence.",
        "A person says hello.",
        "Water flowing.",
        "A beep, then water flowing.",
        "Water flowing, then a beep.",
        first,
        second,
    ]
    result = mp.probe_hearing(
        "ollama", "m", endpoint="http://localhost/v1", transport=scripted(answers)
    )
    assert result.passed is False


def test_transport_error_is_unknown_not_a_pass():
    transport = lambda *a: (500, b"server error")  # noqa: E731
    result = mp.probe_hearing(
        "ollama", "m", endpoint="http://localhost/v1", transport=transport
    )
    assert result.passed is None


def test_sight_passes_only_when_both_colours_match():
    assert (
        mp.probe_sight(
            "ollama",
            "m",
            endpoint="http://localhost/v1",
            transport=scripted(["red", "blue"]),
        ).passed
        is True
    )
    assert (
        mp.probe_sight(
            "ollama",
            "m",
            endpoint="http://localhost/v1",
            transport=scripted(["red", "red"]),
        ).passed
        is False
    )


def test_sight_modality_rejection_is_definite_failure():
    transport = lambda *a: (400, b"image modality unsupported")  # noqa: E731
    assert (
        mp.probe_sight(
            "ollama", "m", endpoint="http://localhost/v1", transport=transport
        ).passed
        is False
    )


COMPLETE_ID = {
    "endpoint": "http://localhost:11434/v1",
    "version": "0.40.21",
    "digest": "abc123def456",
    "size": 123456,
    "identity_complete": True,
}


def test_engine_identity_uses_the_engine_root_and_is_complete(monkeypatch):
    mp._IDENTITY_CACHE.clear()
    urls = []

    def fake_json(url, timeout=3):
        urls.append(url)
        if url.endswith("/api/version"):
            return {"version": "0.40.21"}
        return {"models": [{"name": "m:1b", "digest": "abc123def456", "size": 123456}]}

    monkeypatch.setattr(mp, "_get_json", fake_json)
    identity = mp.engine_identity("ollama", "http://localhost:11434/v1", "m:1b")
    assert urls == [
        "http://localhost:11434/api/version",
        "http://localhost:11434/api/tags",
    ]
    assert identity["identity_complete"] is True
    assert identity["digest"] == "abc123def456"


def test_cache_roundtrip_requires_a_complete_matching_identity(tmp_path):
    path = tmp_path / "media.json"
    assert (
        mp.record_media_results(
            "ollama",
            "m",
            endpoint=COMPLETE_ID["endpoint"],
            identity=COMPLETE_ID,
            vision=outcome(False),
            cache_path=path,
        )
        is True
    )
    same = mp.qualified_media(
        "ollama",
        "m",
        endpoint=COMPLETE_ID["endpoint"],
        identity=COMPLETE_ID,
        cache_path=path,
    )
    assert same["vision"] is False
    assert same["checked_at"]
    partial = mp.qualified_media(
        "ollama",
        "m",
        endpoint=COMPLETE_ID["endpoint"],
        identity={"endpoint": COMPLETE_ID["endpoint"], "identity_complete": True},
        cache_path=path,
    )
    assert partial["vision"] is None
    stale = mp.qualified_media(
        "ollama",
        "m",
        endpoint=COMPLETE_ID["endpoint"],
        identity={**COMPLETE_ID, "version": "0.41.0"},
        cache_path=path,
    )
    assert stale["vision"] is None


def test_incomplete_identity_is_never_written(tmp_path):
    path = tmp_path / "media.json"
    assert (
        mp.record_media_results(
            "ollama",
            "m",
            endpoint="http://localhost/v1",
            identity={"endpoint": "http://localhost/v1", "identity_complete": False},
            vision=outcome(False),
            cache_path=path,
        )
        is False
    )
    assert not path.exists()


def test_recording_under_a_new_identity_discards_old_results(tmp_path):
    path = tmp_path / "media.json"
    mp.record_media_results(
        "ollama",
        "m",
        endpoint=COMPLETE_ID["endpoint"],
        identity=COMPLETE_ID,
        vision=outcome(False),
        cache_path=path,
    )
    new_identity = {**COMPLETE_ID, "version": "0.41.0"}
    mp.record_media_results(
        "ollama",
        "m",
        endpoint=COMPLETE_ID["endpoint"],
        identity=new_identity,
        audio=outcome(True),
        cache_path=path,
    )
    current = mp.qualified_media(
        "ollama",
        "m",
        endpoint=COMPLETE_ID["endpoint"],
        identity=new_identity,
        cache_path=path,
    )
    assert current["vision"] is None
    assert current["audio"] is True


def test_cache_expires_and_never_contains_audio(tmp_path):
    path = tmp_path / "media.json"
    old = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=8)
    mp.record_media_results(
        "ollama",
        "m",
        endpoint=COMPLETE_ID["endpoint"],
        identity=COMPLETE_ID,
        vision=outcome(False),
        now=old,
        cache_path=path,
    )
    assert (
        mp.qualified_media(
            "ollama",
            "m",
            endpoint=COMPLETE_ID["endpoint"],
            identity=COMPLETE_ID,
            cache_path=path,
        )["vision"]
        is None
    )
    text = path.read_text()
    assert "input_audio" not in text and "RIFF" not in text


def test_cached_evidence_does_not_touch_engines_without_an_entry(monkeypatch, tmp_path):
    monkeypatch.setattr(
        mp, "engine_identity", lambda *a, **k: pytest.fail("must not fetch identity")
    )
    evidence = mp.cached_media_evidence(
        "ollama", "m", endpoint="http://localhost/v1", cache_path=tmp_path / "none.json"
    )
    assert evidence["vision"] is None and evidence["audio"] is None
