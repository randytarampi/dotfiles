"""Bounded tool/thinking probe behavior, with no live inference."""

import importlib.util
from pathlib import Path
from unittest.mock import patch

import pytest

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
