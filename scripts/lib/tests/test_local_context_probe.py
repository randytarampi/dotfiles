"""Effective-context probe behavior, with no live inference."""

import importlib.util
import io
import sys
import urllib.error
from pathlib import Path

import pytest

import omlx

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location(
    "verify_local_context", ROOT / "scripts/verify-local-context.py"
)
probe = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = probe
SPEC.loader.exec_module(probe)


def _config(**overrides):
    values = {
        "model": "Qwen4",
        "prompt_tokens": 200000,
        "max_output": 8192,
        "total_limit": 262144,
        "calibration_repetitions": 2000,
    }
    values.update(overrides)
    return probe.ProbeConfig(**values)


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


def _memory(port=None):
    return {"omlx_pid": 123, "omlx_rss_gib": 20.0, "swap_used_mib": 0.0}


def _http_error(code, body=b""):
    return urllib.error.HTTPError(
        "http://127.0.0.1:1/v1/chat/completions",
        code,
        "HTTP error",
        hdrs=None,
        fp=io.BytesIO(body),
    )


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
        _config(),
        request_fn=request,
        memory_fn=_memory,
        marker="DEC2026-TEST",
    )

    assert result["status"] == "qualified"
    assert result["success"] is True
    assert result["prompt_tokens"] == 200000
    assert result["completion_tokens"] == 12
    assert result["total_tokens"] == 200012
    assert result["finish_reason"] == "stop"
    assert result["marker_returned"] is True
    assert result["estimated_prompt_plus_reserve"] == 208192
    assert result["observed_prompt_plus_reserve"] == 208192
    assert result["observed_total_consumed"] == 200012
    assert result["estimated_over_policy_ceiling"] is False
    assert result["observed_over_policy_ceiling"] is False
    assert result["repetitions"] == 200000
    assert result["memory_before"]["omlx_pid"] == 123
    assert len(calls) == 2
    assert calls[0]["messages"][0]["content"].startswith(result["calibration_marker"])
    assert calls[1]["messages"][0]["content"].startswith(result["qualification_marker"])
    assert result["calibration_marker"] != result["qualification_marker"]


def test_probe_marks_a_request_above_the_policy_ceiling():
    def request(payload):
        if payload["max_tokens"] == 8:
            return _response(2000, "calibration")
        return _response(200000, "DEC2026-TEST\naccepted")

    result = probe.probe_context(
        _config(total_limit=200000),
        request_fn=request,
        memory_fn=_memory,
        marker="DEC2026-TEST",
    )

    assert result["estimated_over_policy_ceiling"] is True
    assert result["observed_over_policy_ceiling"] is True
    assert result["status"] == "over_policy_accepted"
    assert result["success"] is False


def _raise_after_calibration(error):
    def request(payload):
        if payload["max_tokens"] == 8:
            return _response(2000, "calibration")
        raise error

    return request


def test_probe_reports_explicit_context_refusal_without_claiming_success():
    request = _raise_after_calibration(
        _http_error(
            400, b'{"error":"prompt too long: exceeds the maximum context length"}'
        )
    )
    result = probe.probe_context(
        _config(),
        request_fn=request,
        memory_fn=_memory,
        marker="DEC2026-TEST",
    )

    assert result["status"] == "context_refused"
    assert result["success"] is False
    assert result["error_kind"] == "context_refused"
    assert result["error_http_status"] == 400
    assert "HTTP 400" in result["error"]


def test_probe_distinguishes_authentication_and_rate_limit_http_errors():
    for code, expected in ((401, "auth_error"), (429, "rate_limited")):
        result = probe.probe_context(
            _config(),
            request_fn=_raise_after_calibration(_http_error(code)),
            memory_fn=_memory,
            marker="DEC2026-TEST",
        )
        assert result["status"] == expected
        assert result["error_http_status"] == code
        assert result["success"] is False


def test_probe_distinguishes_unrelated_400_from_context_refusal():
    result = probe.probe_context(
        _config(),
        request_fn=_raise_after_calibration(
            _http_error(400, b'{"error":"bad request"}')
        ),
        memory_fn=_memory,
        marker="DEC2026-TEST",
    )

    assert result["status"] == "http_error"
    assert result["error_http_status"] == 400


def test_probe_keeps_calibration_http_errors_out_of_the_refusal_status():
    def request(payload):
        raise _http_error(400, b'{"error":"prompt too long: maximum context length"}')

    result = probe.probe_context(
        _config(), request_fn=request, memory_fn=_memory, marker="DEC2026-TEST"
    )

    assert result["status"] == "calibration_failed"
    assert result["error_phase"] == "calibration"
    assert result["success"] is False


def test_probe_distinguishes_timeout_from_refusal():
    def request(payload):
        if payload["max_tokens"] == 8:
            return _response(2000, "calibration")
        raise TimeoutError("timed out")

    result = probe.probe_context(
        _config(), request_fn=request, memory_fn=_memory, marker="DEC2026-TEST"
    )

    assert result["status"] == "timeout"
    assert result["error_kind"] == "timeout"
    assert result["success"] is False


def test_probe_distinguishes_transport_failure_from_refusal():
    def request(payload):
        if payload["max_tokens"] == 8:
            return _response(2000, "calibration")
        raise OSError("connection refused")

    result = probe.probe_context(
        _config(), request_fn=request, memory_fn=_memory, marker="DEC2026-TEST"
    )

    assert result["status"] == "transport_error"
    assert result["error_kind"] == "transport_error"
    assert result["success"] is False


def test_probe_rejects_a_malformed_final_response():
    def request(payload):
        if payload["max_tokens"] == 8:
            return _response(2000, "calibration")
        return {"choices": []}

    result = probe.probe_context(
        _config(), request_fn=request, memory_fn=_memory, marker="DEC2026-TEST"
    )

    assert result["status"] == "malformed_response"
    assert result["success"] is False
    assert result["error"] == "malformed response envelope"


def test_probe_rejects_string_usage_fields_before_arithmetic():
    def request(payload):
        if payload["max_tokens"] == 8:
            return _response(2000, "calibration")
        response = _response(200000, "DEC2026-TEST")
        response["usage"]["prompt_tokens"] = "200000"
        return response

    result = probe.probe_context(
        _config(), request_fn=request, memory_fn=_memory, marker="DEC2026-TEST"
    )

    assert result["status"] == "malformed_response"
    assert result["success"] is False
    assert result["error"] == "usage fields must be integers"


def test_probe_rejects_malformed_calibration_usage():
    def request(payload):
        response = _response(2000, "calibration")
        response["usage"]["prompt_tokens"] = "2000"
        return response

    result = probe.probe_context(
        _config(), request_fn=request, memory_fn=_memory, marker="DEC2026-TEST"
    )

    assert result["status"] == "calibration_failed"
    assert result["error_phase"] == "calibration"
    assert result["success"] is False


def test_probe_rejects_undersized_prompt_accounting():
    def request(payload):
        if payload["max_tokens"] == 8:
            return _response(2000, "calibration")
        return _response(1000, "DEC2026-TEST\nshort")

    result = probe.probe_context(
        _config(), request_fn=request, memory_fn=_memory, marker="DEC2026-TEST"
    )

    assert result["status"] == "undersized"
    assert result["success"] is False
    assert result["prompt_tokens"] == 1000


def test_probe_rejects_a_non_stop_finish_reason():
    def request(payload):
        if payload["max_tokens"] == 8:
            return _response(2000, "calibration")
        return _response(200000, "DEC2026-TEST", finish_reason="length")

    result = probe.probe_context(
        _config(), request_fn=request, memory_fn=_memory, marker="DEC2026-TEST"
    )

    assert result["status"] == "failed"
    assert result["success"] is False


def test_probe_rejects_inconsistent_token_accounting():
    def request(payload):
        if payload["max_tokens"] == 8:
            return _response(2000, "calibration")
        response = _response(200000, "DEC2026-TEST")
        response["usage"]["total_tokens"] = 1
        return response

    result = probe.probe_context(
        _config(), request_fn=request, memory_fn=_memory, marker="DEC2026-TEST"
    )

    assert result["status"] == "failed"
    assert result["success"] is False


def test_probe_rejects_live_status_before_sending(monkeypatch):
    monkeypatch.setattr(
        probe,
        "_endpoint",
        lambda: (
            "http://127.0.0.1:1/v1/chat/completions",
            None,
            "http://127.0.0.1:1/v1",
        ),
    )
    monkeypatch.setattr(probe, "model_status", lambda *_: (None, "bad status"))
    result = probe.probe_context(_config())
    assert result["status"] == "failed"
    assert result["error"] == "bad status"


def test_probe_requires_positive_budgets():
    with pytest.raises(ValueError, match="positive"):
        probe.probe_context(_config(prompt_tokens=0), request_fn=lambda payload: {})


def test_model_status_accepts_a_served_alias_without_status_alias(
    tmp_path, monkeypatch
):
    settings = tmp_path / "model_settings.json"
    settings.write_text(
        '{"models": {"Qwen4-35B-A3B-oQ4h-mtp": '
        '{"additional_aliases": ["qwen4", "qwen4-35b-a3b"]}}}',
        encoding="utf-8",
    )
    monkeypatch.setenv("OMLX_MODEL_SETTINGS_PATH", str(settings))
    omlx._MODEL_ALIAS_CACHE["stamp"] = None
    omlx._MODEL_ALIAS_CACHE["mapping"] = {}
    omlx._MODEL_ALIAS_CACHE["aliases"] = {}
    status = {
        "id": "Qwen4-35B-A3B-oQ4h-mtp",
        "model_alias": None,
        "model_type": "vlm",
    }
    monkeypatch.setattr(probe.local_capabilities, "fingerprint", lambda *_: "abc")
    assert probe.model_status(
        "qwen4", "http://127.0.0.1:1/v1", None, 5, lambda _: status
    ) == (status, None)
    assert probe.model_status(
        "other", "http://127.0.0.1:1/v1", None, 5, lambda _: status
    )[1]


def test_model_status_get_lookup_accepts_settings_alias(tmp_path, monkeypatch):
    settings = tmp_path / "model_settings.json"
    settings.write_text(
        '{"models": {"Qwen4-35B-A3B-oQ4h-mtp": '
        '{"additional_aliases": ["qwen4", "qwen4-35b-a3b"]}}}',
        encoding="utf-8",
    )
    monkeypatch.setenv("OMLX_MODEL_SETTINGS_PATH", str(settings))
    omlx._MODEL_ALIAS_CACHE["stamp"] = None
    omlx._MODEL_ALIAS_CACHE["mapping"] = {}
    omlx._MODEL_ALIAS_CACHE["aliases"] = {}
    omlx._STATUS_CACHE.clear()
    monkeypatch.setattr(
        probe,
        "_get_json",
        lambda *args, **kwargs: {
            "models": [
                {
                    "id": "Qwen4-35B-A3B-oQ4h-mtp",
                    "model_alias": None,
                    "model_type": "vlm",
                }
            ]
        },
    )
    monkeypatch.setattr(probe.local_capabilities, "fingerprint", lambda *_: "abc")
    status, error = probe.model_status("qwen4", "http://127.0.0.1:1/v1", None, 5)
    assert error is None
    assert status["id"] == "Qwen4-35B-A3B-oQ4h-mtp"


def test_model_status_rejects_id_type_and_fingerprint_mismatches(monkeypatch):
    status = {"id": "Qwen4", "model_type": "llm"}

    monkeypatch.setattr(probe.local_capabilities, "fingerprint", lambda *_: "abc")
    assert probe.model_status(
        "Qwen4", "http://127.0.0.1:1/v1", None, 5, lambda _: status
    ) == (status, None)

    assert probe.model_status(
        "other", "http://127.0.0.1:1/v1", None, 5, lambda _: status
    )[1]
    assert probe.model_status(
        "Qwen4",
        "http://127.0.0.1:1/v1",
        None,
        5,
        lambda _: {"id": "Qwen4", "model_type": "x"},
    )[1]
    monkeypatch.setattr(probe.local_capabilities, "fingerprint", lambda *_: None)
    assert probe.model_status(
        "Qwen4", "http://127.0.0.1:1/v1", None, 5, lambda _: status
    )[1]


def test_external_endpoint_override_blocks_status_and_inference(monkeypatch):
    calls = []
    monkeypatch.setenv("OMLX_API_KEY", "dummy-key")
    monkeypatch.setattr(
        probe.local_engines,
        "local_endpoint_for",
        lambda *_: ("https://example.com/v1", "OMLX_API_KEY"),
    )
    monkeypatch.setattr(
        probe,
        "model_status",
        lambda *args, **kwargs: calls.append(args) or (None, "no"),
    )

    result = probe.probe_context(_config())

    assert calls == []
    assert result["status"] == "failed"
    assert "loopback" in result["error"]
    assert result["success"] is False


def test_validate_url_accepts_loopback_and_rejects_external_hosts():
    probe._validate_url("http://127.0.0.1:11427/v1/chat/completions")
    probe._validate_url("http://localhost:11427/v1/chat/completions")
    with pytest.raises(ValueError, match="loopback"):
        probe._validate_url("https://example.com/v1/chat/completions")
    with pytest.raises(ValueError, match="userinfo"):
        probe._validate_url("http://user:pass@127.0.0.1:11427/v1/chat/completions")
    with pytest.raises(ValueError, match="query or fragment"):
        probe._validate_url("http://127.0.0.1:11427/v1/chat/completions?token=x")


def test_preview_includes_budget_and_preview_only(capsys):
    probe._preview(_config())
    preview = capsys.readouterr().out
    assert "requested total: 208192 tokens" in preview
    assert "preview only" in preview


def test_main_dry_run_returns_zero(capsys):
    assert probe.main(["--model", "Qwen4", "--dry-run"]) == 0
    assert "preview only" in capsys.readouterr().out


def test_main_apply_returns_success_only_for_qualified(monkeypatch, capsys):
    monkeypatch.setattr(
        probe, "probe_context", lambda config: {"success": True, "status": "qualified"}
    )
    assert probe.main(["--model", "Qwen4", "--apply"]) == 0
    assert "qualified" in capsys.readouterr().out

    monkeypatch.setattr(
        probe,
        "probe_context",
        lambda config: {"success": False, "status": "over_policy_accepted"},
    )
    assert probe.main(["--model", "Qwen4", "--apply"]) == 1


def test_main_rejects_conflicting_modes():
    with pytest.raises(SystemExit):
        probe.main(["--model", "Qwen4", "--apply", "--dry-run"])
