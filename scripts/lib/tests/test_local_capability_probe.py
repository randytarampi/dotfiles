"""Bounded tool/thinking probe behavior, with no live inference."""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import local_capabilities
import omlx

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location(
    "verify_local_capabilities", ROOT / "scripts/verify-local-capabilities.py"
)
probe = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(probe)


def _tool_response(reasoning=True):
    message = {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {
                "id": "call_1",
                "type": "function",
                "function": {
                    "name": "get_weather",
                    "arguments": '{"city": "Paris"}',
                },
            }
        ],
    }
    if reasoning:
        message["reasoning"] = "I should call the tool."
    return {
        "choices": [{"finish_reason": "tool_calls", "message": message}],
        "usage": {
            "completion_tokens_details": {"reasoning_tokens": 20 if reasoning else 0}
        },
    }


def _final_response(content="dotfiles7q2 Paris is 7C and clear."):
    return {
        "choices": [
            {
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": content},
            }
        ]
    }


def test_probe_qualifies_tool_and_thinking():
    responses = iter([_tool_response(), _final_response()])
    with patch.object(
        probe, "_endpoint", return_value=("http://test", None, "http://test")
    ):
        qualified, capabilities, reason = probe.probe_model(
            "Qwen4", marker="dotfiles7q2", request_fn=lambda payload: next(responses)
        )
    assert qualified is True
    assert capabilities == ["completion", "tools", "thinking"]
    assert reason == ""


def test_probe_qualifies_tools_without_thinking():
    responses = iter([_tool_response(reasoning=False), _final_response()])
    with patch.object(
        probe, "_endpoint", return_value=("http://test", None, "http://test")
    ):
        qualified, capabilities, _ = probe.probe_model(
            "Qwen4", marker="dotfiles7q2", request_fn=lambda payload: next(responses)
        )
    assert qualified is True
    assert capabilities == ["completion", "tools"]


def test_probe_rejects_prose_instead_of_tool_call():
    prose = {
        "choices": [
            {
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": "Paris is clear."},
            }
        ]
    }
    with patch.object(
        probe, "_endpoint", return_value=("http://test", None, "http://test")
    ):
        qualified, capabilities, reason = probe.probe_model(
            "Qwen4", marker="dotfiles7q2", request_fn=lambda payload: prose
        )
    assert qualified is False
    assert capabilities == []
    assert "tool call not observed" in reason


def test_probe_rejects_failed_tool_replay():
    responses = iter([_tool_response(), _final_response(content="")])
    with patch.object(
        probe, "_endpoint", return_value=("http://test", None, "http://test")
    ):
        qualified, capabilities, reason = probe.probe_model(
            "Qwen4", marker="dotfiles7q2", request_fn=lambda payload: next(responses)
        )
    assert qualified is False
    assert capabilities == ["completion"]
    assert "probe token" in reason


def test_probe_rejects_missing_probe_token():
    responses = iter([_tool_response(), _final_response(content="Paris is clear.")])
    with patch.object(
        probe, "_endpoint", return_value=("http://test", None, "http://test")
    ):
        qualified, capabilities, reason = probe.probe_model(
            "Qwen4", marker="dotfiles7q2", request_fn=lambda payload: next(responses)
        )
    assert qualified is False
    assert capabilities == ["completion"]
    assert "probe token" in reason


def test_probe_rejects_malformed_arguments():
    response = _tool_response()
    response["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"] = "{"
    with patch.object(
        probe, "_endpoint", return_value=("http://test", None, "http://test")
    ):
        qualified, capabilities, reason = probe.probe_model(
            "Qwen4", marker="dotfiles7q2", request_fn=lambda payload: response
        )
    assert qualified is False
    assert capabilities == []
    assert "tool call not observed" in reason


def test_probe_rejects_missing_call_id():
    response = _tool_response()
    response["choices"][0]["message"]["tool_calls"][0]["id"] = ""
    with patch.object(
        probe, "_endpoint", return_value=("http://test", None, "http://test")
    ):
        qualified, capabilities, _ = probe.probe_model(
            "Qwen4", marker="dotfiles7q2", request_fn=lambda payload: response
        )
    assert qualified is False
    assert capabilities == []


def test_probe_url_must_be_loopback_http():
    probe._validate_url("http://127.0.0.1:11427/v1/chat/completions")
    probe._validate_url("http://localhost:11427/v1/chat/completions")
    with pytest.raises(ValueError):
        probe._validate_url("https://example.com/v1/chat/completions")
    with pytest.raises(ValueError):
        probe._validate_url("ftp://127.0.0.1/v1/chat/completions")


def test_user_messages_do_not_contain_the_replay_marker():
    payloads = []

    def request(payload):
        payloads.append(payload)
        return (
            _tool_response()
            if len(payloads) == 1
            else _final_response(content="secretmarker Paris is clear.")
        )

    with patch.object(
        probe, "_endpoint", return_value=("http://test", None, "http://test")
    ):
        qualified, _, _ = probe.probe_model(
            "Qwen4", marker="secretmarker", request_fn=request
        )
    assert qualified is True
    user_content = [
        message["content"]
        for payload in payloads
        for message in payload["messages"]
        if message["role"] == "user"
    ]
    assert user_content
    assert all("secretmarker" not in content for content in user_content)


def test_echo_only_replay_cannot_pass():
    payloads = []

    def request(payload):
        payloads.append(payload)
        if len(payloads) == 1:
            return _tool_response()
        return {
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {
                        "role": "assistant",
                        "content": payload["messages"][-1]["content"],
                    },
                }
            ]
        }

    with patch.object(
        probe, "_endpoint", return_value=("http://test", None, "http://test")
    ):
        qualified, capabilities, reason = probe.probe_model(
            "Qwen4", marker="secretmarker", request_fn=request
        )
    assert qualified is False
    assert capabilities == ["completion"]
    assert "probe token" in reason


def test_status_for_rejects_non_chat_and_incomplete_statuses():
    valid = {
        "id": "Qwen4",
        "model_type": "vlm",
        "estimated_size": 1,
        "model_context_length": 1024,
    }

    class FakeOMLX:
        def __init__(self, status):
            self.status = status

        def get_omlx_model_status(self, name):
            return self.status

    for status in (
        dict(valid, model_type="audio_stt"),
        dict(valid, model_type="embedding"),
        {k: v for k, v in valid.items() if k != "model_type"},
        dict(valid, id=""),
    ):
        with patch.object(probe, "_load_omlx", return_value=FakeOMLX(status)):
            assert probe._status_for("Qwen4", "http://omlx") is None
    with patch.object(probe, "_load_omlx", return_value=FakeOMLX(valid)):
        assert probe._status_for("Qwen4", "http://omlx") == valid


def test_status_for_accepts_the_served_alias_and_its_canonical_id():
    status = dict(
        _valid_status(),
        id="Qwen4-35B-A3B-oQ4h-mtp",
        model_alias="qwen4",
    )

    class FakeOMLX:
        def get_omlx_model_status(self, name):
            return status

    with patch.object(probe, "_load_omlx", return_value=FakeOMLX()):
        assert probe._status_for("qwen4", "http://omlx") == status
        assert probe._status_for("Qwen4-35B-A3B-oQ4h-mtp", "http://omlx") == status
        assert probe._status_for("other", "http://omlx") is None


def test_status_for_accepts_additional_configured_alias_without_status_alias(
    tmp_path, monkeypatch
):
    path = tmp_path / "model_settings.json"
    path.write_text(
        '{"models": {"Qwen4-35B-A3B-oQ4h-mtp": '
        '{"additional_aliases": ["qwen4", "qwen4-35b-a3b"]}}}',
        encoding="utf-8",
    )
    monkeypatch.setenv("OMLX_MODEL_SETTINGS_PATH", str(path))
    omlx._MODEL_ALIAS_CACHE["stamp"] = None
    omlx._MODEL_ALIAS_CACHE["mapping"] = {}
    omlx._MODEL_ALIAS_CACHE["aliases"] = {}
    status = dict(
        _valid_status(),
        id="Qwen4-35B-A3B-oQ4h-mtp",
        model_alias=None,
    )

    class FakeOMLX:
        def get_omlx_model_status(self, name):
            return status

    with patch.object(probe, "_load_omlx", return_value=FakeOMLX()):
        assert probe._status_for("qwen4", "http://omlx") == status
        assert probe._status_for("qwen4-35b-a3b", "http://omlx") == status
        assert probe._status_for("other", "http://omlx") is None


def test_apply_one_probes_with_the_served_alias(tmp_path, monkeypatch):
    status = dict(
        _valid_status(),
        id="Qwen4-35B-A3B-oQ4h-mtp",
        model_alias="qwen4",
    )
    probed = []

    def fake_probe(model_id, timeout):
        probed.append(model_id)
        return True, ["completion", "tools", "thinking"], ""

    monkeypatch.setattr(probe, "probe_model", fake_probe)
    assert probe._apply_one(status, "http://omlx", tmp_path / "cache.json", 7, 120)
    assert probed == ["qwen4"]


def test_apply_one_probes_the_selected_alias_when_status_omits_it(
    tmp_path, monkeypatch
):
    status = dict(_valid_status(), id="Qwen4-35B-A3B-oQ4h-mtp", model_alias=None)
    probed = []

    def fake_probe(model_id, timeout):
        probed.append(model_id)
        return True, ["completion", "tools", "thinking"], ""

    monkeypatch.setattr(probe, "probe_model", fake_probe)
    assert probe._apply_one(
        status,
        "http://omlx",
        tmp_path / "cache.json",
        7,
        120,
        wire_model="qwen4",
    )
    assert probed == ["qwen4"]


def test_apply_one_translates_explicit_canonical_id_to_served_alias(
    tmp_path, monkeypatch
):
    status = dict(_valid_status(), id="Qwen4-35B-A3B-oQ4h-mtp", model_alias="qwen4")
    probed = []

    def fake_probe(model_id, timeout):
        probed.append(model_id)
        return True, ["completion", "tools", "thinking"], ""

    monkeypatch.setattr(probe, "probe_model", fake_probe)
    assert probe._apply_one(
        status,
        "http://omlx",
        tmp_path / "cache.json",
        7,
        120,
        wire_model="Qwen4-35B-A3B-oQ4h-mtp",
    )
    assert probed == ["qwen4"]


def test_apply_one_prefers_advertised_alias_over_unserved_preference(
    tmp_path, monkeypatch
):
    status = dict(_valid_status(), id="Flint-Canonical", model_alias=None)
    probed = []

    def fake_probe(model_id, timeout):
        probed.append(model_id)
        return True, ["completion", "tools", "thinking"], ""

    monkeypatch.setattr(probe, "probe_model", fake_probe)
    monkeypatch.setattr(probe.omlx, "advertised_alias_for", lambda _: "flint-v1")
    assert probe._apply_one(
        status,
        "http://omlx",
        tmp_path / "cache.json",
        7,
        120,
        wire_model="Flint-Canonical",
    )
    assert probed == ["flint-v1"]


def test_invalid_status_never_runs_inference():
    args = SimpleNamespace(apply=True, model=["bad"], all=False)
    with (
        patch.object(probe, "_apply_one", side_effect=AssertionError("inferred")),
        patch.object(probe, "_load_omlx", return_value=object()),
    ):
        models = [("bad", None)]
        assert probe._run_models(args, models, "http://omlx", Path("/tmp/cache")) == 1


class _Response:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, _limit=-1):
        return self.payload


def test_post_json_parses_a_loopback_response(monkeypatch):
    payload = json.dumps({"ok": True}).encode("utf-8")
    monkeypatch.setattr(
        probe.paseo_http,
        "open_credentialed",
        lambda request, timeout: _Response(payload),
    )
    assert probe._post_json("http://127.0.0.1/v1/chat", {}, None, 1) == {"ok": True}


def test_post_json_rejects_bad_scheme_and_oversize(monkeypatch):
    with pytest.raises(ValueError):
        probe._post_json("ftp://127.0.0.1/v1/chat", {}, None, 1)
    monkeypatch.setattr(probe, "MAX_RESPONSE_BYTES", 4)
    monkeypatch.setattr(
        probe.paseo_http,
        "open_credentialed",
        lambda request, timeout: _Response(b"12345"),
    )
    with pytest.raises(ValueError):
        probe._post_json("http://127.0.0.1/v1/chat", {}, None, 1)


@pytest.mark.parametrize(
    ("message", "usage", "expected"),
    [
        ({"reasoning": "x"}, {}, True),
        ({"reasoning_content": "x"}, {}, True),
        ({}, {"completion_tokens_details": {"reasoning_tokens": 2}}, True),
        ({}, {"completion_tokens_details": {"reasoning_tokens": 0}}, False),
        ({}, {}, False),
    ],
)
def test_reasoning_observed(message, usage, expected):
    assert probe._reasoning_observed(message, usage) is expected


@pytest.mark.parametrize(
    "payload",
    [None, {}, {"choices": []}, {"choices": [{}]}, {"choices": ["x"]}],
)
def test_choice_rejects_bad_envelopes(payload):
    assert probe._choice(payload) == (None, None)


def test_safe_request_returns_the_error():
    def fail(_payload):
        raise OSError("down")

    assert probe._safe_request(fail, {}, "probe") == (None, "probe failed: down")


@pytest.mark.parametrize(
    "message",
    [
        {},
        {"tool_calls": []},
        {"tool_calls": [{}]},
        {"tool_calls": [{"id": "x", "function": {}}]},
        {
            "tool_calls": [
                {"id": "", "function": {"name": "get_weather", "arguments": "{}"}}
            ]
        },
        {
            "tool_calls": [
                {"id": "x", "function": {"name": "get_weather", "arguments": "{"}}
            ]
        },
        {
            "tool_calls": [
                {
                    "id": "x",
                    "function": {"name": "get_weather", "arguments": '{"city":"Rome"}'},
                }
            ]
        },
    ],
)
def test_tool_call_ok_rejects_bad_shapes(message):
    choice = {"finish_reason": "tool_calls"}
    assert probe._tool_call_ok(choice, message) is False


def test_replay_ok_requires_marker_and_stop():
    assert probe._replay_ok(
        {"finish_reason": "stop"}, {"content": "probe-token summary"}, "probe-token"
    )
    assert not probe._replay_ok(
        {"finish_reason": "length"}, {"content": "probe-token summary"}, "probe-token"
    )
    assert not probe._replay_ok(
        {"finish_reason": "stop"}, {"content": ""}, "probe-token"
    )


def _valid_status():
    return {
        "id": "Qwen4",
        "model_type": "vlm",
        "estimated_size": 1,
        "model_context_length": 1024,
    }


def test_preview_one_reports_cache_state(tmp_path, capsys):
    status = _valid_status()
    probe._preview_one(status, "http://omlx", tmp_path / "cache.json")
    output = capsys.readouterr().out
    assert "fingerprint=" in output
    assert "stale/absent" in output


def test_apply_one_records_a_qualified_result(tmp_path, monkeypatch):
    status = _valid_status()
    monkeypatch.setattr(
        probe,
        "probe_model",
        lambda model_id, timeout: (True, ["completion", "tools", "thinking"], ""),
    )
    assert probe._apply_one(status, "http://omlx", tmp_path / "cache.json", 7, 120)
    assert (tmp_path / "cache.json").exists()


def test_apply_one_retries_a_flaky_probe_and_records_the_pass(tmp_path, monkeypatch):
    status = _valid_status()
    calls = []

    def flaky(model_id, timeout):
        calls.append(model_id)
        if len(calls) == 1:
            return False, [], "tool replay did not return the probe token"
        return True, ["completion", "tools", "thinking"], ""

    monkeypatch.setattr(probe, "probe_model", flaky)
    assert probe._apply_one(status, "http://omlx", tmp_path / "cache.json", 7, 120)
    assert len(calls) == 2
    cached = probe.local_capabilities.qualified_capabilities(
        "omlx", status, endpoint="http://omlx", cache_path=tmp_path / "cache.json"
    )
    assert "thinking" in cached


def test_apply_one_preserves_evidence_on_a_transport_failure(tmp_path, monkeypatch):
    status = _valid_status()
    monkeypatch.setattr(
        probe,
        "probe_model",
        lambda *a, **k: (False, [], "tool request failed: connection refused"),
    )
    monkeypatch.setattr(
        probe.local_capabilities,
        "record_result",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("overwrote evidence")),
    )
    assert probe._apply_one(status, "http://omlx", tmp_path / "cache.json", 7, 120)
    assert not (tmp_path / "cache.json").exists()


def test_apply_one_records_a_behavioral_negative_as_completed(tmp_path, monkeypatch):
    status = _valid_status()
    monkeypatch.setattr(
        probe,
        "probe_model",
        lambda *a, **k: (False, [], "tool call not observed"),
    )
    assert probe._apply_one(status, "http://omlx", tmp_path / "cache.json", 7, 120)
    assert (tmp_path / "cache.json").exists()
    assert not probe.local_capabilities.qualified_capabilities(
        "omlx", status, endpoint="http://omlx", cache_path=tmp_path / "cache.json"
    )


def test_apply_one_returns_false_when_the_cache_refuses(tmp_path, monkeypatch):
    status = _valid_status()
    monkeypatch.setattr(
        probe, "probe_model", lambda *a, **k: (True, ["completion"], "")
    )
    monkeypatch.setattr(
        probe.local_capabilities,
        "record_result",
        lambda *a, **k: (_ for _ in ()).throw(ValueError("insecure")),
    )
    assert not probe._apply_one(status, "http://omlx", tmp_path / "cache.json", 7, 120)


def test_origin_handles_missing_and_trailing_slash(monkeypatch):
    monkeypatch.setattr(probe, "local_endpoint_for", lambda *_: None)
    assert probe._origin() is None
    monkeypatch.setattr(probe, "local_endpoint_for", lambda *_: ("http://omlx/", None))
    assert probe._origin() == "http://omlx"


def test_validate_args_rejects_conflicts():
    parser, args = probe._parse_args(["--apply", "--dry-run", "--model", "x"])
    with pytest.raises(SystemExit):
        probe._validate_args(parser, args)
    parser, args = probe._parse_args(["--apply"])
    with pytest.raises(SystemExit):
        probe._validate_args(parser, args)
    parser, args = probe._parse_args(["--model", "x", "--ttl-days", "0"])
    with pytest.raises(SystemExit):
        probe._validate_args(parser, args)


def test_main_returns_one_when_the_endpoint_is_unavailable(monkeypatch):
    monkeypatch.setattr(probe, "_origin", lambda: None)
    assert probe.main(["--model", "x"]) == 1


def test_selected_models_all_filters_to_chat(monkeypatch):
    class FakeOMLX:
        def list_omlx_models(self):
            return [
                {"name": "chat", "model_type": "llm"},
                {"name": "audio", "model_type": "audio_stt"},
            ]

        def get_omlx_model_status(self, name):
            return {
                "id": name,
                "model_type": "llm" if name == "chat" else "audio_stt",
                "estimated_size": 1,
            }

    monkeypatch.setattr(probe, "_load_omlx", lambda: FakeOMLX())
    args = SimpleNamespace(model=[], all=True)
    models = probe._selected_models(args, "http://omlx")
    assert [name for name, _ in models] == ["chat"]
    assert models[0][1]["id"] == "chat"


def test_preview_uses_the_resolver_exact_match(tmp_path, capsys):
    status = _valid_status()
    cache = tmp_path / "cache.json"
    local_capabilities.record_result(
        "omlx",
        status,
        True,
        ["completion", "tools"],
        endpoint="http://omlx",
        cache_path=cache,
    )
    probe._preview_one(status, "http://omlx", cache)
    assert "cache: fresh" in capsys.readouterr().out
    probe._preview_one(status, "http://other", cache)
    assert "cache: stale/absent/unmatched" in capsys.readouterr().out
