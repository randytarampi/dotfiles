"""Hermetic tests for paired image+audio qualification and gating."""

import datetime
import json

import pytest

import media_probe
import paired_av


def _types(body):
    return [item["type"] for item in body["messages"][0]["content"]]


def _answer_for(body):
    import base64

    content = body["messages"][0]["content"]
    types_ = [item["type"] for item in content]
    if types_ == ["text"]:
        return "I cannot determine that."
    image = next((item for item in content if item["type"] == "image_url"), None)
    audio = next((item for item in content if item["type"] == "input_audio"), None)
    colour = None
    if image is not None:
        encoded = (
            "data:image/png;base64,"
            + base64.b64encode(paired_av.image_bytes("red")).decode()
        )
        colour = "red" if image["image_url"]["url"] == encoded else "blue"
    tone = None
    if audio is not None:
        silence = base64.b64encode(media_probe._wav(1.2, lambda t: 0)).decode()
        tone = audio["input_audio"]["data"] != silence
    if colour is not None and tone is not None:
        image_first = types_.index("image_url") < types_.index("input_audio")
        if not image_first:
            return f"{colour}, silence"
        return f"{colour}, {'tone' if tone else 'silence'}"
    if colour is not None:
        return colour
    return "tone" if tone else "silence"


def _fetch(url, body):
    return _answer_for(body), None


def _qualification(**kwargs):
    return paired_av.qualify(
        "omlx", "paired-model", "http://127.0.0.1:11427/v1", fetch=_fetch, **kwargs
    )


def test_paired_request_serialises_the_image_before_the_audio():
    url, body = paired_av.build_paired_request(
        "http://127.0.0.1:11427/v1", "m", "red", True
    )
    assert url == "http://127.0.0.1:11427/v1/chat/completions"
    assert _types(body) == ["text", "image_url", "input_audio"]
    _, reversed_body = paired_av.build_paired_request(
        "http://127.0.0.1:11427/v1", "m", "red", True, reverse=True
    )
    assert _types(reversed_body) == ["text", "input_audio", "image_url"]


def test_audio_stimuli_are_equal_length():
    tone = paired_av.audio_bytes(True)
    silence = paired_av.audio_bytes(False)
    assert len(tone) == len(silence)
    assert media_probe._wav(1.2, lambda t: 0) == silence


def test_qualification_requires_every_case_and_control():
    record = _qualification()
    assert record["passed"] is True
    assert record["failures"] == []
    assert record["controls"] == {
        "image_omitted": 0,
        "audio_omitted": 0,
        "both_omitted": 0,
    }
    assert record["requests"] == 24
    assert record["order"] == "image_audio"
    assert record["reversed_order"]["runs"] == 3
    assert record["reversed_order"]["audio_dropped"] == 1
    assert record["revision"] == "m12"


def test_one_wrong_case_fails_qualification():
    def fetch(url, body):
        text, error = _fetch(url, body)
        if "red" in text and "tone" in text:
            return "blue, tone", None
        return text, error

    record = paired_av.qualify("omlx", "m", "http://127.0.0.1:11427/v1", fetch=fetch)
    assert record["passed"] is False
    assert record["failures"]


def test_a_hallucinated_control_fails_qualification():
    def fetch(url, body):
        types_ = _types(body)
        if "image_url" not in types_:
            return "red, tone", None
        return _fetch(url, body)

    record = paired_av.qualify("omlx", "m", "http://127.0.0.1:11427/v1", fetch=fetch)
    assert record["passed"] is False
    assert record["controls"]["image_omitted"] == 3


def test_request_budget_is_enforced():
    with pytest.raises(ValueError, match="budget"):
        paired_av.qualify(
            "omlx", "m", "http://127.0.0.1:11427/v1", fetch=_fetch, runs=4
        )


def test_comparison_scores_paired_against_separate():
    comparison = paired_av.compare(
        "omlx", "m", "http://127.0.0.1:11427/v1", fetch=_fetch
    )
    assert comparison["paired_score"] == 6
    assert comparison["separate_score"] == 6
    assert comparison["no_clip_worse"] is True
    assert comparison["revision"] == "m12"


def _identity():
    return {"identity_complete": True, "fingerprint": "abc"}


def test_record_round_trip_and_gate(tmp_path):
    cache = tmp_path / "media.json"
    media_probe.record_media_results(
        "omlx",
        "m",
        endpoint="http://127.0.0.1:11427/v1",
        identity=_identity(),
        vision=media_probe.MediaProbeOutcome(True, "ok"),
        audio=media_probe.MediaProbeOutcome(True, "ok"),
        cache_path=cache,
    )
    qualification = _qualification()
    comparison = paired_av.compare(
        "omlx", "m", "http://127.0.0.1:11427/v1", fetch=_fetch
    )
    assert paired_av.record(
        "omlx",
        "m",
        "http://127.0.0.1:11427/v1",
        _identity(),
        qualification,
        comparison,
        cache_path=cache,
    )
    loaded = paired_av.load(cache, "omlx", "m", "http://127.0.0.1:11427/v1")
    assert loaded["qualification"]["passed"] is True
    assert paired_av.allowed(loaded) is False  # equal scores are not an improvement

    better = dict(comparison)
    better["clips"] = [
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
    ]
    better["paired_score"] = 6
    better["separate_score"] = 4
    better["no_clip_worse"] = True
    assert paired_av.allowed({"qualification": qualification, "comparison": better})


def test_forged_or_foreign_comparison_is_refused():
    qualification = _qualification()
    forged = {
        "revision": paired_av.PROBE_REVISION,
        "clips": [{"valid": True, "at": 0.5, "paired": 0, "separate": 2}],
        "paired_score": 6,
        "separate_score": 0,
        "no_clip_worse": True,
        "expires_at": "2999-01-01T00:00:00+00:00",
    }
    assert (
        paired_av.allowed({"qualification": qualification, "comparison": forged})
        is False
    )
    malformed = dict(forged, paired_score="many", clips=[])
    assert (
        paired_av.allowed({"qualification": qualification, "comparison": malformed})
        is False
    )
    naive = dict(
        forged,
        clips=[{"valid": True, "at": 0.5, "paired": 2, "separate": 1}],
        paired_score=2,
        separate_score=1,
        expires_at="2999-01-01T00:00:00",
    )
    assert (
        paired_av.allowed({"qualification": qualification, "comparison": naive})
        is False
    )


def test_stale_or_incomplete_evidence_never_authorises_pairing():
    expired = (
        datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=1)
    ).isoformat()
    record = {
        "qualification": {"passed": True, "expires_at": expired},
        "comparison": {
            "paired_score": 6,
            "separate_score": 4,
            "no_clip_worse": True,
            "expires_at": expired,
        },
    }
    assert paired_av.allowed(record) is False
    assert (
        paired_av.allowed(
            {
                "qualification": {
                    "passed": False,
                    "expires_at": "2999-01-01T00:00:00+00:00",
                },
                "comparison": {
                    "paired_score": 6,
                    "separate_score": 4,
                    "no_clip_worse": True,
                    "expires_at": "2999-01-01T00:00:00+00:00",
                },
            }
        )
        is False
    )


def test_record_refuses_a_symlinked_cache(tmp_path):
    cache = tmp_path / "media.json"
    referent = tmp_path / "real.json"
    referent.write_text('{"models": {}}')
    referent.chmod(0o600)
    cache.symlink_to(referent)
    qualification = _qualification()
    comparison = paired_av.compare(
        "omlx", "m", "http://127.0.0.1:11427/v1", fetch=_fetch
    )
    with pytest.raises(ValueError):
        paired_av.record(
            "omlx",
            "m",
            "http://127.0.0.1:11427/v1",
            _identity(),
            qualification,
            comparison,
            cache_path=cache,
        )
    assert cache.is_symlink()
    assert json.loads(referent.read_text()) == {"models": {}}


def test_default_fetch_strips_the_chat_suffix_once(monkeypatch):
    endpoints = []

    def chat_text(endpoint, body, **kwargs):
        endpoints.append(endpoint)
        return _answer_for(body), None

    monkeypatch.setattr(media_probe, "chat_text", chat_text)
    record = paired_av.qualify("omlx", "m", "http://127.0.0.1:11427/v1")
    assert record["passed"] is True
    assert endpoints and set(endpoints) == {"http://127.0.0.1:11427/v1"}


def test_identity_change_resets_the_whole_paired_record(tmp_path):
    cache = tmp_path / "media.json"
    identity_a = {"identity_complete": True, "fingerprint": "A"}
    identity_b = {"identity_complete": True, "fingerprint": "B"}
    qualification = _qualification()
    comparison = paired_av.compare(
        "omlx", "m", "http://127.0.0.1:11427/v1", fetch=_fetch
    )
    comparison = dict(comparison)
    comparison["clips"] = [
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
    ]
    comparison["paired_score"] = 6
    comparison["separate_score"] = 4
    comparison["no_clip_worse"] = True
    media_probe.record_media_results(
        "omlx",
        "m",
        endpoint="http://127.0.0.1:11427/v1",
        identity=identity_a,
        vision=media_probe.MediaProbeOutcome(True, "ok"),
        audio=media_probe.MediaProbeOutcome(True, "ok"),
        cache_path=cache,
    )
    assert paired_av.record(
        "omlx",
        "m",
        "http://127.0.0.1:11427/v1",
        identity_a,
        qualification,
        comparison,
        cache_path=cache,
    )
    assert paired_av.allowed(
        paired_av.load(cache, "omlx", "m", "http://127.0.0.1:11427/v1")
    )

    media_probe.record_media_results(
        "omlx",
        "m",
        endpoint="http://127.0.0.1:11427/v1",
        identity=identity_b,
        vision=media_probe.MediaProbeOutcome(True, "ok"),
        audio=media_probe.MediaProbeOutcome(True, "ok"),
        cache_path=cache,
    )
    assert paired_av.record(
        "omlx",
        "m",
        "http://127.0.0.1:11427/v1",
        identity_b,
        qualification,
        None,
        cache_path=cache,
    )
    refreshed = paired_av.load(cache, "omlx", "m", "http://127.0.0.1:11427/v1")
    assert refreshed is not None
    assert refreshed.get("comparison") is None
    assert paired_av.allowed(refreshed) is False


def test_incomplete_comparisons_are_refused():
    qualification = _qualification()
    base_clips = [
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
    ]
    comparison = {
        "revision": paired_av.PROBE_REVISION,
        "clips": base_clips,
        "paired_score": 6,
        "separate_score": 4,
        "no_clip_worse": True,
        "expires_at": "2999-01-01T00:00:00+00:00",
    }
    assert paired_av.allowed({"qualification": qualification, "comparison": comparison})
    one_clip = dict(comparison, clips=base_clips[:1], paired_score=2, separate_score=1)
    assert (
        paired_av.allowed({"qualification": qualification, "comparison": one_clip})
        is False
    )
    bad_count = dict(qualification, requests=-1)
    assert (
        paired_av.allowed({"qualification": bad_count, "comparison": comparison})
        is False
    )
    invalid_clip = dict(
        comparison, clips=[dict(base_clips[0], valid=False)] + base_clips[1:]
    )
    invalid_clip["paired_score"] = 4
    assert (
        paired_av.allowed({"qualification": qualification, "comparison": invalid_clip})
        is False
    )


def test_paired_timeout_invalidates_an_otherwise_winning_clip():
    import base64

    state = {"paired": 0}

    def fetch(url, body):
        content = body["messages"][0]["content"]
        image = next((item for item in content if item["type"] == "image_url"), None)
        audio = next((item for item in content if item["type"] == "input_audio"), None)
        colour = None
        if image is not None:
            encoded = (
                "data:image/png;base64,"
                + base64.b64encode(paired_av.image_bytes("blue")).decode()
            )
            colour = "blue" if image["image_url"]["url"] == encoded else "red"
        tone = None
        if audio is not None:
            silence = base64.b64encode(media_probe._wav(1.2, lambda t: 0)).decode()
            tone = audio["input_audio"]["data"] != silence
        if image is not None and audio is not None:
            state["paired"] += 1
            if state["paired"] == 1:
                return None, "timeout"
            return f"{colour}, {'tone' if tone else 'silence'}", None
        if state["paired"] == 0:
            # The timed-out clip's separate baseline also failed.
            return "wrong", None
        if image is not None:
            return colour, None
        return "tone" if tone else "silence", None

    comparison = paired_av.compare(
        "omlx", "m", "http://127.0.0.1:11427/v1", fetch=fetch
    )
    assert comparison["clips"][0]["paired"] == 0
    assert comparison["clips"][0]["separate"] == 0
    assert comparison["clips"][0]["valid"] is False
    assert comparison["clips"][1]["paired"] == 2
    assert comparison["clips"][1]["separate"] == 2
    assert comparison["paired_score"] == 4
    assert comparison["separate_score"] == 4
    assert comparison["no_clip_worse"] is False
    assert (
        paired_av.allowed({"qualification": _qualification(), "comparison": comparison})
        is False
    )


def test_comparison_uses_the_production_separate_prompts():
    bodies = []

    def fetch(url, body):
        bodies.append(body)
        return _answer_for(body), None

    paired_av.compare("omlx", "m", "http://127.0.0.1:11427/v1", fetch=fetch)
    images = [
        body["messages"][0]["content"][0]["text"]
        for body in bodies
        if [item["type"] for item in body["messages"][0]["content"]]
        == ["text", "image_url"]
    ]
    audios = [
        body["messages"][0]["content"][0]["text"]
        for body in bodies
        if [item["type"] for item in body["messages"][0]["content"]]
        == ["text", "input_audio"]
    ]
    assert len(images) == len(audios) == 3
    assert all(prompt == media_probe.SIGHT_PROMPT for prompt in images)
    assert all(prompt == media_probe.HEARING_PROMPT for prompt in audios)


def test_backup_refuses_a_symlinked_cache(tmp_path):
    referent = tmp_path / "real.json"
    referent.write_text('{"models": {}}')
    referent.chmod(0o600)
    link = tmp_path / "media.json"
    link.symlink_to(referent)
    with pytest.raises(ValueError):
        paired_av.backup(link)
    assert link.is_symlink()
    assert referent.read_text() == '{"models": {}}'


def test_forged_qualification_controls_and_failures_are_refused():
    qualification = _qualification()
    comparison = {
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
        "expires_at": "2999-01-01T00:00:00+00:00",
    }
    assert paired_av.allowed({"qualification": qualification, "comparison": comparison})
    for broken in (
        dict(qualification, failures=["red/tone: wrong"]),
        dict(
            qualification,
            controls={"image_omitted": 1, "audio_omitted": 0, "both_omitted": 0},
        ),
        dict(
            qualification,
            reversed_order={"runs": 1, "errors": 0, "audio_dropped": 0},
        ),
        dict(
            qualification,
            reversed_order={
                "runs": 3,
                "order": "image_audio",
                "errors": 0,
                "audio_dropped": 0,
            },
        ),
        dict(
            qualification,
            reversed_order={
                "runs": 3,
                "order": "audio_image",
                "errors": -1,
                "audio_dropped": 0,
            },
        ),
    ):
        assert (
            paired_av.allowed({"qualification": broken, "comparison": comparison})
            is False
        )


def test_the_first_pre_paired_backup_is_preserved(tmp_path):
    cache = tmp_path / "media.json"
    cache.write_text('{"models": {"a": 1}}')
    cache.chmod(0o600)
    target = paired_av.backup(cache)
    assert target.read_text() == '{"models": {"a": 1}}'

    cache.write_text('{"models": {"a": 1}, "paired": {"b": 2}}')
    assert paired_av.backup(cache) == target
    assert target.read_text() == '{"models": {"a": 1}}'


def test_paired_prompt_does_not_name_a_frequency():
    assert "880" not in paired_av.PAIRED_PROMPT
    assert "660" not in paired_av.PAIRED_PROMPT


def test_backup_does_not_touch_a_symlinked_parent(tmp_path):
    real = tmp_path / "real"
    real.mkdir(mode=0o700)
    cache = real / "media.json"
    cache.write_text('{"models": {}}')
    cache.chmod(0o600)
    link = tmp_path / "link"
    link.symlink_to(real)
    with pytest.raises(ValueError):
        paired_av.backup(link / "media.json")
    assert not (real / "media.json.lock").exists()
