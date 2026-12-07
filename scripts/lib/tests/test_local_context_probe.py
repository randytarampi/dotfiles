"""Effective-context probe behavior, with no live inference."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location(
    "verify_local_context", ROOT / "scripts/verify-local-context.py"
)
probe = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(probe)


def _response(prompt_tokens, content, finish_reason="stop", completion_tokens=12):
    return {
        "choices": [
            {
                "finish_reason": finish_reason,
                "message": {"role": "assistant", "content": content},
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


def test_build_prompt_keeps_marker_at_the_start():
    prompt = probe.build_prompt("DEC2026-TEST", 2)
    assert prompt.startswith("DEC2026-TEST")
    assert probe.SENTENCE * 2 in prompt
    assert "Reply with that marker" in prompt


def test_probe_measures_admission_and_marker_retention():
    calls = []

    def request(payload):
        calls.append(payload)
        if payload["max_tokens"] == 8:
            return _response(2000, "calibration")
        assert payload["max_tokens"] == 8192
        return _response(200000, "DEC2026-TEST\nthe summary")

    result = probe.probe_context(
        "Qwen4",
        200000,
        8192,
        request_fn=request,
        calibration_repetitions=2000,
        memory_fn=lambda: {"omlx_rss_gib": 20.0, "swap_used_mib": 0.0},
        marker="DEC2026-TEST",
    )

    assert result["prompt_tokens"] == 200000
    assert result["completion_tokens"] == 12
    assert result["total_tokens"] == 200012
    assert result["finish_reason"] == "stop"
    assert result["marker_returned"] is True
    assert result["requested_total"] == 208192
    assert result["policy_ceiling"] == 262144
    assert result["over_policy_ceiling"] is False
    assert result["repetitions"] == 200000
    assert result["memory_before"]["omlx_rss_gib"] == 20.0
    assert len(calls) == 2


def test_probe_marks_a_request_above_the_policy_ceiling():
    def request(payload):
        if payload["max_tokens"] == 8:
            return _response(2000, "calibration")
        return _response(229377, "DEC2026-TEST\naccepted")

    result = probe.probe_context(
        "Qwen4",
        229377,
        32768,
        total_limit=262144,
        request_fn=request,
        calibration_repetitions=2000,
        memory_fn=lambda: {},
        marker="DEC2026-TEST",
    )

    assert result["over_policy_ceiling"] is True
    assert result["marker_returned"] is True


def test_probe_reports_a_refused_request_without_claiming_success():
    def request(payload):
        if payload["max_tokens"] == 8:
            return _response(2000, "calibration")
        raise OSError("HTTP 400: prompt too long")

    result = probe.probe_context(
        "Qwen4",
        200000,
        8192,
        request_fn=request,
        calibration_repetitions=2000,
        memory_fn=lambda: {},
        marker="DEC2026-TEST",
    )

    assert "error" in result
    assert "prompt too long" in result["error"]
    assert "marker_returned" not in result


def test_probe_rejects_a_malformed_final_response():
    def request(payload):
        if payload["max_tokens"] == 8:
            return _response(2000, "calibration")
        return {"choices": []}

    result = probe.probe_context(
        "Qwen4",
        200000,
        8192,
        request_fn=request,
        calibration_repetitions=2000,
        memory_fn=lambda: {},
        marker="DEC2026-TEST",
    )

    assert result["error"] == "malformed response envelope"


def test_probe_requires_positive_budgets():
    try:
        probe.probe_context("Qwen4", 0, 8192, request_fn=lambda payload: {})
    except ValueError as error:
        assert "positive" in str(error)
    else:
        raise AssertionError("expected ValueError")
