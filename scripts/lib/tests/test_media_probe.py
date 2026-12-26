import datetime
import io
import json
import urllib.error
import wave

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
    def transport(*a):
        return (500, b"server error")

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
    def transport(*a):
        return (400, b"image modality unsupported")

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

    def fake_json(url, timeout=3, *, api_key_env=None):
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


def test_engine_identity_resolves_additional_omlx_alias(tmp_path, monkeypatch):
    import omlx

    settings = tmp_path / "model_settings.json"
    settings.write_text(
        '{"models": {"Canonical-Model": '
        '{"additional_aliases": ["served-alias", "served-alias-2"]}}}',
        encoding="utf-8",
    )
    monkeypatch.setenv("OMLX_MODEL_SETTINGS_PATH", str(settings))
    omlx._MODEL_ALIAS_CACHE["stamp"] = None
    omlx._MODEL_ALIAS_CACHE["mapping"] = {}
    omlx._MODEL_ALIAS_CACHE["aliases"] = {}
    mp._IDENTITY_CACHE.clear()
    monkeypatch.setattr(
        mp,
        "_get_json",
        lambda *args, **kwargs: {
            "models": [
                {
                    "id": "Canonical-Model",
                    "model_alias": None,
                    "model_path": "/models/model",
                    "estimated_size": 1,
                }
            ]
        },
    )
    identity = mp.engine_identity("omlx", "http://127.0.0.1:11427/v1", "served-alias-2")
    assert identity["identity_complete"] is True
    assert identity["id"] == "Canonical-Model"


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
    # A partial caller identity cannot prove a positive result, but a recorded
    # negative is retained rather than silently promoting the model.
    assert partial["vision"] is False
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


def test_negative_cache_survives_expiry_and_never_contains_audio(tmp_path):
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
        is False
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


def test_mixed_wavs_declare_the_full_concatenated_length():
    cases = dict(mp._stimuli())
    expected = 19200 + 2400 + 40000
    for name in ("tone then noise", "noise then tone"):
        with wave.open(io.BytesIO(cases[name]), "rb") as source:
            assert source.getnframes() == expected


def test_constant_both_colours_answer_fails_sight():
    result = mp.probe_sight(
        "ollama",
        "m",
        endpoint="http://localhost/v1",
        transport=scripted(["red or blue", "red or blue"]),
    )
    assert result.passed is False


def test_auth_header_requires_a_non_empty_value(monkeypatch):
    monkeypatch.setenv("OMLX_API_KEY", "token")
    assert mp.auth_headers("OMLX_API_KEY") == {"Authorization": "Bearer token"}
    monkeypatch.setenv("OMLX_API_KEY", "")
    assert mp.auth_headers("OMLX_API_KEY") == {}


def test_http_error_status_is_classified(monkeypatch):
    def raise_error(*args, **kwargs):
        raise urllib.error.HTTPError(
            "http://localhost/v1/chat/completions",
            400,
            "bad request",
            {},
            io.BytesIO(b"image modality unsupported"),
        )

    monkeypatch.setattr(mp.paseo_http, "open_credentialed", raise_error)
    assert mp.probe_sight("ollama", "m", endpoint="http://localhost/v1").passed is False


def test_identity_requires_a_model_binding():
    assert (
        mp.identity_from_record("ollama", {"digest": "abc"}, "http://localhost/v1")[
            "identity_complete"
        ]
        is False
    )
    assert (
        mp.identity_from_record(
            "ollama", {"digest": "abc", "size": 1}, "http://localhost/v1"
        )["identity_complete"]
        is False
    )
    assert (
        mp.identity_from_record(
            "ollama",
            {"digest": "abc", "size": 1},
            "http://localhost/v1",
            version="0.40",
        )["identity_complete"]
        is True
    )
    assert (
        mp.identity_from_record(
            "omlx", {"id": "m", "estimated_size": 1}, "http://localhost/v1"
        )["identity_complete"]
        is False
    )
    assert (
        mp.identity_from_record(
            "omlx",
            {"id": "m", "model_path": "/models/m", "estimated_size": 1},
            "http://localhost/v1",
        )["identity_complete"]
        is True
    )


def test_unknown_rerun_does_not_refresh_another_feature(tmp_path):
    path = tmp_path / "media.json"
    start = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=6)
    assert (
        mp.record_media_results(
            "ollama",
            "m",
            endpoint=COMPLETE_ID["endpoint"],
            identity=COMPLETE_ID,
            vision=outcome(False),
            now=start,
            cache_path=path,
        )
        is True
    )
    assert (
        mp.record_media_results(
            "ollama",
            "m",
            endpoint=COMPLETE_ID["endpoint"],
            identity=COMPLETE_ID,
            audio=outcome(True),
            now=start + datetime.timedelta(days=6),
            cache_path=path,
        )
        is True
    )
    result = mp.qualified_media(
        "ollama",
        "m",
        endpoint=COMPLETE_ID["endpoint"],
        identity=COMPLETE_ID,
        now=start + datetime.timedelta(days=8),
        cache_path=path,
    )
    # The failed vision check is still a rejection; only the fresh positive
    # audio evidence is admitted.
    assert result["vision"] is False
    assert result["audio"] is True


def test_untrusted_cache_file_is_ignored(tmp_path):
    path = tmp_path / "media.json"
    mp.record_media_results(
        "ollama",
        "m",
        endpoint=COMPLETE_ID["endpoint"],
        identity=COMPLETE_ID,
        vision=outcome(False),
        cache_path=path,
    )
    path.chmod(0o644)
    assert mp._cache_read(path) == {"models": {}}


def test_silence_with_an_audible_claim_fails(monkeypatch):
    monkeypatch.setattr(mp, "_stimuli", lambda: [("silence", b"x")])
    monkeypatch.setattr(mp, "load_speech_fixtures", lambda: ([], None))
    result = mp.probe_hearing(
        "ollama",
        "m",
        endpoint="http://localhost/v1",
        transport=scripted(["Nothing but a loud beep."]),
    )
    assert result.passed is False


def test_missing_required_speech_fixtures_is_unknown(monkeypatch):
    monkeypatch.setattr(mp, "_stimuli", lambda: [("tone", b"x")])
    monkeypatch.setattr(mp, "load_speech_fixtures", lambda: ([], None))
    result = mp.probe_hearing(
        "ollama",
        "m",
        endpoint="http://localhost/v1",
        transport=scripted(["A beep."]),
    )
    assert result.passed is None


def test_explicit_audio_modality_rejection_is_a_definite_failure(monkeypatch):
    monkeypatch.setattr(mp, "_stimuli", lambda: [("speech", b"x")])
    monkeypatch.setattr(mp, "load_speech_fixtures", lambda: ([], None))

    def transport(*a):
        return (400, b"audio modality unsupported")

    result = mp.probe_hearing(
        "ollama", "m", endpoint="http://localhost/v1", transport=transport
    )
    assert result.passed is False


def test_malformed_cache_shape_is_ignored(tmp_path):
    path = tmp_path / "media.json"
    path.write_text("[]")
    assert mp._cache_read(path) == {"models": {}}


def test_all_unknown_rerun_is_a_no_op(tmp_path):
    path = tmp_path / "media.json"
    mp.record_media_results(
        "ollama",
        "m",
        endpoint=COMPLETE_ID["endpoint"],
        identity=COMPLETE_ID,
        vision=outcome(False),
        cache_path=path,
    )
    before = path.read_bytes()
    assert (
        mp.record_media_results(
            "ollama",
            "m",
            endpoint=COMPLETE_ID["endpoint"],
            identity=COMPLETE_ID,
            vision=None,
            audio=None,
            cache_path=path,
        )
        is False
    )
    assert path.read_bytes() == before


def test_malformed_nested_results_fail_closed(tmp_path):
    path = tmp_path / "media.json"
    path.parent.chmod(0o700)
    payload = {
        "models": {
            "ollama/m": {
                "provider": "ollama",
                "model": "m",
                "endpoint": COMPLETE_ID["endpoint"],
                "identity": COMPLETE_ID,
                "probe_revision": mp.PROBE_REVISION,
                "results": [],
            }
        }
    }
    path.write_text(json.dumps(payload))
    path.chmod(0o600)
    result = mp.qualified_media(
        "ollama",
        "m",
        endpoint=COMPLETE_ID["endpoint"],
        identity=COMPLETE_ID,
        cache_path=path,
    )
    assert result["vision"] is None and result["audio"] is None


def test_model_not_found_is_unknown_not_a_modality_failure():
    assert (
        mp.probe_hearing(
            "ollama",
            "m",
            endpoint="http://localhost/v1",
            transport=lambda *a: (
                400,
                b"requested model named audio-chat was not found",
            ),
        ).passed
        is None
    )


def test_plain_404_is_an_endpoint_failure_not_a_model_failure():
    assert mp._answer(404, b'{"detail":"Not Found"}') == (
        None,
        "endpoint not found",
    )


def test_404_with_a_model_field_is_still_an_endpoint_failure():
    assert mp._answer(404, b'{"detail":"Not Found","model":"asr"}') == (
        None,
        "endpoint not found",
    )


def test_404_with_a_model_field_and_url_detail_is_an_endpoint_failure():
    assert mp._answer(
        404, b'{"model":"asr","detail":"Requested URL was not found"}'
    ) == (None, "endpoint not found")


def test_404_model_field_classification_is_key_order_independent():
    payloads = (
        b'{"model":"asr","detail":"Not Found"}',
        b'{"detail":"Not Found","model":"asr"}',
    )
    for payload in payloads:
        assert mp._answer(404, payload) == (None, "endpoint not found")


def test_400_model_field_with_file_detail_is_a_modality_rejection():
    assert mp._answer(
        400,
        b'{"model":"asr","detail":"Input file not found","error":"audio is not supported"}',
    ) == (None, "unsupported modality")


def test_400_modality_classification_is_key_order_independent():
    payloads = (
        b'{"error":"audio is not supported","model":"asr","detail":"Resource not found"}',
        b'{"detail":"Resource not found","model":"asr","error":"audio is not supported"}',
    )
    for payload in payloads:
        assert mp._answer(400, payload) == (None, "unsupported modality")


def test_400_mentioning_a_model_keeps_the_modality_classification():
    assert mp._answer(400, b'{"error":"model audio-chat does not support audio"}') == (
        None,
        "unsupported modality",
    )


def test_400_modality_rejection_with_incidental_not_found_stays_modality():
    assert mp._answer(
        400, b"This model does not support audio (input file not found)"
    ) == (None, "unsupported modality")


def test_modality_rejection_during_a_speech_fixture_fails(monkeypatch):
    monkeypatch.setattr(
        mp,
        "load_speech_fixtures",
        lambda: (
            [
                ("a.wav", b"a", ["deploy", "migration", "retry"]),
                ("b.wav", b"b", ["revenue", "churn", "flat"]),
            ],
            None,
        ),
    )
    answers = [
        "Silence.",
        "A beep.",
        "Water flowing.",
        "A beep, then water flowing.",
        "Water flowing, then a beep.",
    ]

    def transport(url, body, headers, timeout):
        if answers:
            return (
                200,
                json.dumps(
                    {"choices": [{"message": {"content": answers.pop(0)}}]}
                ).encode(),
            )
        return 400, b"audio modality unsupported"

    result = mp.probe_hearing(
        "ollama", "m", endpoint="http://localhost/v1", transport=transport
    )
    assert result.passed is False
    assert "a.wav" in result.reason


def test_model_not_found_during_a_speech_fixture_is_unknown(monkeypatch):
    monkeypatch.setattr(
        mp,
        "load_speech_fixtures",
        lambda: (
            [
                ("a.wav", b"a", ["deploy", "migration", "retry"]),
                ("b.wav", b"b", ["revenue", "churn", "flat"]),
            ],
            None,
        ),
    )
    answers = [
        "Silence.",
        "A beep.",
        "Water flowing.",
        "A beep, then water flowing.",
        "Water flowing, then a beep.",
    ]

    def transport(url, body, headers, timeout):
        if answers:
            return (
                200,
                json.dumps(
                    {"choices": [{"message": {"content": answers.pop(0)}}]}
                ).encode(),
            )
        return 400, b"requested model named audio-chat was not found"

    assert (
        mp.probe_hearing(
            "ollama", "m", endpoint="http://localhost/v1", transport=transport
        ).passed
        is None
    )


def test_cached_identity_must_be_an_object(tmp_path):
    path = tmp_path / "media.json"
    path.parent.chmod(0o700)
    path.write_text(
        json.dumps(
            {
                "models": {
                    "ollama/m": {
                        "provider": "ollama",
                        "model": "m",
                        "endpoint": COMPLETE_ID["endpoint"],
                        "identity": [],
                        "probe_revision": mp.PROBE_REVISION,
                        "results": {
                            "vision": {
                                "passed": True,
                                "expires_at": "2999-01-01T00:00:00+00:00",
                            }
                        },
                    }
                }
            }
        )
    )
    path.chmod(0o600)
    result = mp.qualified_media(
        "ollama",
        "m",
        endpoint=COMPLETE_ID["endpoint"],
        identity=COMPLETE_ID,
        cache_path=path,
    )
    assert result["vision"] is None


def test_caller_missing_engine_version_cannot_read_a_cached_pass(tmp_path):
    path = tmp_path / "media.json"
    mp.record_media_results(
        "ollama",
        "m",
        endpoint=COMPLETE_ID["endpoint"],
        identity=COMPLETE_ID,
        vision=outcome(True),
        cache_path=path,
    )
    partial = {
        "endpoint": COMPLETE_ID["endpoint"],
        "digest": COMPLETE_ID["digest"],
        "size": COMPLETE_ID["size"],
        "identity_complete": True,
    }
    assert (
        mp.qualified_media(
            "ollama",
            "m",
            endpoint=COMPLETE_ID["endpoint"],
            identity=partial,
            cache_path=path,
        )["vision"]
        is None
    )


def test_unsupported_audio_encoding_is_unknown_not_a_modality_failure(monkeypatch):
    monkeypatch.setattr(
        mp,
        "load_speech_fixtures",
        lambda: (
            [
                ("a.wav", b"a", ["deploy", "migration", "retry"]),
                ("b.wav", b"b", ["revenue", "churn", "flat"]),
            ],
            None,
        ),
    )
    answers = [
        "Silence.",
        "A beep.",
        "Water flowing.",
        "A beep, then water flowing.",
        "Water flowing, then a beep.",
    ]

    def transport(url, body, headers, timeout):
        if answers:
            return (
                200,
                json.dumps(
                    {"choices": [{"message": {"content": answers.pop(0)}}]}
                ).encode(),
            )
        return 400, b"unsupported audio encoding: expected PCM16"

    assert (
        mp.probe_hearing(
            "ollama", "m", endpoint="http://localhost/v1", transport=transport
        ).passed
        is None
    )


def test_sight_request_disables_omlx_thinking_and_allows_answer_tokens():
    captured = {}

    def transport(url, body, headers, timeout):
        import json as _json

        captured.update(_json.loads(body))
        return 200, _json.dumps({"choices": [{"message": {"content": "red"}}]}).encode()

    mp.probe_sight("omlx", "m", endpoint="http://localhost/v1", transport=transport)
    assert captured["reasoning_effort"] == "off"
    assert captured["max_tokens"] == 300

    captured.clear()
    mp.probe_sight("ollama", "m", endpoint="http://localhost/v1", transport=transport)
    assert "reasoning_effort" not in captured


def test_tone_with_a_trailing_silence_description_still_passes(monkeypatch):
    monkeypatch.setattr(mp, "_stimuli", lambda: [("tone", b"x")])
    monkeypatch.setattr(mp, "load_speech_fixtures", lambda: ([], None))
    result = mp.probe_hearing(
        "ollama",
        "m",
        endpoint="http://localhost/v1",
        transport=scripted(["A high-pitched beep, followed by silence."]),
    )
    assert result.passed is None  # missing fixtures is still unknown, not a failure


def test_unstable_actual_size_does_not_break_identity(tmp_path):
    path = tmp_path / "media.json"
    identity = {
        "endpoint": "http://127.0.0.1:11427/v1",
        "id": "m",
        "model_path": "/models/m",
        "estimated_size": 100,
        "identity_complete": True,
        "actual_size": 100,
    }
    mp.record_media_results(
        "omlx",
        "m",
        endpoint=identity["endpoint"],
        identity=identity,
        vision=outcome(True),
        cache_path=path,
    )
    current = {**identity, "actual_size": 200}
    assert (
        mp.qualified_media(
            "omlx",
            "m",
            endpoint=identity["endpoint"],
            identity=current,
            cache_path=path,
        )["vision"]
        is True
    )


def test_loopback_rejects_userinfo_and_non_http_schemes():
    assert mp.is_loopback("http://localhost/v1")
    assert not mp.is_loopback("http://user:pass@127.0.0.1:11434/v1")
    assert not mp.is_loopback("file:///etc/passwd")
    assert not mp.is_loopback("https://remote.example/v1")


def test_negated_markers_do_not_count_as_positive_hearing(monkeypatch):
    monkeypatch.setattr(
        mp,
        "load_speech_fixtures",
        lambda: (
            [
                ("a", b"x", ["deploy", "migration", "retry"]),
                ("b", b"y", ["quarterly", "revenue", "churn"]),
            ],
            None,
        ),
    )

    def run(answers):
        return mp.probe_hearing(
            "ollama",
            "m",
            endpoint="http://localhost/v1",
            transport=scripted(answers),
        )

    # "no tone, just noise" must not pass the tone stimulus.
    tones = run(
        [
            "silence",
            "no tone, just noise",
            "noise",
            "tone then noise",
            "noise then tone",
            "deploy migration retry",
            "quarterly revenue churn",
        ]
    )
    assert tones.passed is False
    # A negated speech marker must not poison a genuine tone answer.
    tone_ok = run(
        [
            "silence",
            "No speech; only a high-pitched tone",
            "noise",
            "tone then noise",
            "noise then tone",
            "deploy migration retry",
            "quarterly revenue churn",
        ]
    )
    assert tone_ok.passed is True
    # Both positive and negated references to the same event are uninterpretable.
    ambiguous = run(
        [
            "silence",
            "tone, but no tone",
            "noise",
            "tone then noise",
            "noise then tone",
            "deploy migration retry",
            "quarterly revenue churn",
        ]
    )
    assert ambiguous.passed is None
    # Constant negators do not pass the ordered pair.
    negated_pair = run(
        [
            "silence",
            "tone",
            "noise",
            "There was no tone, then no noise.",
            "noise then tone",
            "deploy migration retry",
            "quarterly revenue churn",
        ]
    )
    assert negated_pair.passed is False


def test_audio_request_can_disable_thinking():
    url, body = mp.build_audio_request(
        "http://localhost/v1", "m", b"x", thinking_off=True
    )
    assert body["think"] is False
    assert body["reasoning_effort"] == "off"


def test_negative_media_evidence_survives_expiry_and_identity_outage(tmp_path):
    path = tmp_path / "media.json"
    identity = {
        "identity_complete": True,
        "id": "flint",
        "model_path": "/models/flint",
        "estimated_size": 123,
    }
    old = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=8)
    entry = {
        "provider": "omlx",
        "model": "flint",
        "endpoint": "http://127.0.0.1:11427/v1",
        "identity": identity,
        "probe_revision": mp.PROBE_REVISION,
        "results": {
            "vision": {
                "passed": False,
                "reason": "text-only",
                "checked_at": old.isoformat(),
                "expires_at": old.isoformat(),
            }
        },
    }
    path.write_text(json.dumps({"version": 1, "models": {"omlx/flint": entry}}))
    path.chmod(0o600)
    current = mp.qualified_media(
        "omlx",
        "flint",
        endpoint="http://127.0.0.1:11427/v1",
        identity={**identity, "identity_complete": False},
        cache_path=path,
    )
    assert current["vision"] is False
    assert "negative evidence retained" in current["reasons"]["vision"]


def test_positive_media_evidence_still_expires(tmp_path):
    path = tmp_path / "media.json"
    identity = {
        "identity_complete": True,
        "id": "qwen",
        "model_path": "/models/qwen",
        "estimated_size": 1,
    }
    old = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=8)
    entry = {
        "provider": "omlx",
        "model": "qwen",
        "endpoint": "http://127.0.0.1:11427/v1",
        "identity": identity,
        "probe_revision": mp.PROBE_REVISION,
        "results": {
            "vision": {
                "passed": True,
                "reason": "ok",
                "checked_at": old.isoformat(),
                "expires_at": old.isoformat(),
            }
        },
    }
    path.write_text(json.dumps({"version": 1, "models": {"omlx/qwen": entry}}))
    path.chmod(0o600)
    current = mp.qualified_media(
        "omlx",
        "qwen",
        endpoint="http://127.0.0.1:11427/v1",
        identity=identity,
        cache_path=path,
    )
    assert current["vision"] is None


@pytest.mark.parametrize(
    ("answer", "marker"),
    [
        ("There isn't a tone.", "tone"),
        ("There wasn't any noise.", "noise"),
        ("It doesn't contain a tone.", "tone"),
        ("There is nothing that sounds like a tone.", "tone"),
        ("There is nothing like noise here.", "noise"),
        ("The clip is free of tone.", "tone"),
        ("Zero tone.", "tone"),
        ("I am unable to hear a tone.", "tone"),
        ("I am unable to hear any noise.", "noise"),
        ("I fail to detect a tone.", "tone"),
        ("I failed to identify noise.", "noise"),
        ("Nothing audible resembles a tone.", "tone"),
        ("The tone is inaudible.", "tone"),
    ],
)
def test_denial_constructions_are_negated(answer, marker):
    assert mp._marker_state(answer, [marker]) == "negated"


def test_failure_words_do_not_negate_an_unrelated_assertion():
    assert (
        mp._marker_state(
            "the deploy failed because the database migration timed out", ["deploy"]
        )
        == "positive"
    )
    assert mp._marker_state("I fail to detect a tone", ["tone"]) == "negated"


def test_a_negator_for_another_event_does_not_negate_tone():
    assert mp._marker_state("A beep with no speech.", ["beep"]) == "positive"
    assert mp._marker_state("A beep with no speech.", ["speech"]) == "negated"
    assert mp._marker_state("The tone is inaudible.", ["tone"]) == "negated"


def test_sight_rejects_a_negated_colour_answer():
    result = mp.probe_sight(
        "ollama",
        "m",
        endpoint="http://localhost/v1",
        transport=scripted(["not red", "not blue"]),
    )
    assert result.passed is False


def test_markers_match_whole_words_not_inside_unrelated_words():
    assert mp._marker_state("a hiss during the clip", mp.NOISE_MARKERS) == "positive"
    assert mp._marker_state("a hiss during the clip", mp.TONE_MARKERS) is None
    assert mp._marker_state("a rustling sound", mp.NOISE_MARKERS) == "positive"


def test_acoustic_order_uses_explicit_before_after():
    assert (
        mp._ordered_pair("a beep after the noise", mp.TONE_MARKERS, mp.NOISE_MARKERS)
        is False
    )
    assert (
        mp._ordered_pair("a beep before the noise", mp.TONE_MARKERS, mp.NOISE_MARKERS)
        is True
    )
    assert (
        mp._ordered_pair("a beep, then noise", mp.TONE_MARKERS, mp.NOISE_MARKERS)
        is True
    )
    assert (
        mp._ordered_pair("noise followed by a beep", mp.TONE_MARKERS, mp.NOISE_MARKERS)
        is False
    )


def test_empty_stored_identity_cannot_match_a_complete_caller(tmp_path):
    path = tmp_path / "media.json"
    now = datetime.datetime.now(datetime.timezone.utc)
    entry = {
        "provider": "ollama",
        "model": "m",
        "endpoint": "http://localhost/v1",
        "identity": {"identity_complete": True},
        "probe_revision": mp.PROBE_REVISION,
        "results": {
            "vision": {
                "passed": True,
                "reason": "ok",
                "checked_at": now.isoformat(),
                "expires_at": (now + datetime.timedelta(days=1)).isoformat(),
            }
        },
    }
    path.write_text(json.dumps({"version": 1, "models": {"ollama/m": entry}}))
    path.chmod(0o600)
    current = mp.qualified_media(
        "ollama",
        "m",
        endpoint="http://localhost/v1",
        identity={
            "identity_complete": True,
            "version": "0.40.0",
            "digest": "sha256:abc",
            "size": 1,
        },
        cache_path=path,
    )
    assert current["vision"] is None


def test_mixed_wav_segments_keep_the_requested_order():
    cases = dict(mp._stimuli())
    with wave.open(io.BytesIO(cases["tone then noise"]), "rb") as source:
        tone_then_noise = source.readframes(source.getnframes())
    with wave.open(io.BytesIO(cases["tone"]), "rb") as source:
        tone = source.readframes(source.getnframes())
    with wave.open(io.BytesIO(cases["noise then tone"]), "rb") as source:
        noise_then_tone = source.readframes(source.getnframes())
    assert tone_then_noise[: len(tone)] == tone
    assert noise_then_tone[-len(tone) :] == tone


def test_transcription_request_is_multipart_with_model_and_format():
    url, body, content_type = mp.build_transcription_request(
        "http://localhost/v1", "asr", b"RIFF"
    )
    assert url.endswith("/audio/transcriptions")
    assert content_type.startswith("multipart/form-data; boundary=")
    for needle in (
        b'name="model"',
        b"asr",
        b'name="response_format"',
        b"verbose_json",
        b'name="file"',
        b"RIFF",
    ):
        assert needle in body


def test_transcribe_http_parses_segments_and_reports_status_errors():
    responses = [
        (
            200,
            json.dumps(
                {
                    "text": "hello world",
                    "segments": [{"start": 0, "end": 1.0, "text": "hello"}],
                }
            ).encode(),
        ),
        (400, b"bad request"),
    ]

    def transport(url, body, headers, timeout):
        return responses.pop(0)

    text, segments, error = mp.transcribe_http(
        "http://localhost/v1", "asr", b"x", transport=transport
    )
    assert text == "hello world"
    assert segments == [{"start": 0.0, "end": 1.0, "text": "hello"}]
    assert error is None
    text, segments, error = mp.transcribe_http(
        "http://localhost/v1", "asr", b"x", transport=transport
    )
    assert text is None and segments is None and error == "HTTP 400"


def test_transcribe_http_sends_the_provider_bearer(monkeypatch):
    monkeypatch.setenv("OMLX_API_KEY", "token")
    captured = {}

    def transport(url, body, headers, timeout):
        captured.update(headers)
        return 200, b'{"text": "hi"}'

    mp.transcribe_http(
        "http://localhost/v1",
        "asr",
        b"x",
        transport=transport,
        api_key_env="OMLX_API_KEY",
    )
    assert captured["Authorization"] == "Bearer token"


def test_transcribe_http_rejects_a_non_object_payload():
    def transport(*a):
        return 200, b"[]"

    text, segments, error = mp.transcribe_http(
        "http://localhost/v1", "asr", b"x", transport=transport
    )
    assert text is None and segments is None and "malformed" in error


def test_transcribe_http_drops_non_finite_and_reversed_segments():
    payload = {
        "text": "ok",
        "segments": [
            {"start": float("nan"), "end": 1, "text": "bad"},
            {"start": 2, "end": 1, "text": "reversed"},
            {"start": 0, "end": 1, "text": "good"},
        ],
    }

    def transport(*a):
        return 200, json.dumps(payload).encode()

    text, segments, error = mp.transcribe_http(
        "http://localhost/v1", "asr", b"x", transport=transport
    )
    assert text == "ok" and error is None
    assert segments == [{"start": 0.0, "end": 1.0, "text": "good"}]


def test_numeric_segments_value_is_malformed_not_a_traceback():
    def transport(*a):
        return 200, json.dumps({"text": "hi", "segments": 5}).encode()

    text, segments, error = mp.transcribe_http(
        "http://localhost/v1", "asr", b"x", transport=transport
    )
    assert text == "hi" and segments == [] and error is None


def test_400_model_id_words_do_not_override_missing_model():
    assert mp._answer(400, b'{"error":"Model unsupported-audio not found"}') == (
        None,
        "model not found",
    )


def test_no_such_model_wording_is_restored():
    assert mp._answer(400, b'{"error":"No such model: unsupported-audio"}') == (
        None,
        "model not found",
    )


def test_incidental_words_inside_model_ids_do_not_defeat_missing_model():
    assert mp._answer(
        400, b'{"error":"Model unsupported-audio-profile not found"}'
    ) == (None, "model not found")


def test_incidental_input_inside_a_model_id_is_not_incidental():
    assert mp._answer(400, b'{"error":"Model unsupported-audio-input not found"}') == (
        None,
        "model not found",
    )
