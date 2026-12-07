#!/usr/bin/env python3
"""Owner-gated effective-context qualification for local models.

The architecture maximum, the engine's configured window, the client ceiling and
the prompt-plus-output a runtime actually admits are different numbers. This
script measures the last one against an exact local model with a real output
reserve, and records the memory and swap evidence the request leaves behind.

It is an on-demand qualification tool, not a deploy step. The default is a
preview; --apply performs local inference.
"""

from __future__ import annotations

import argparse
import importlib.util
import ipaddress
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
sys.path.insert(0, str(SCRIPT_DIR / "lib"))

local_engines = importlib.import_module("local_engines")
paseo_http = importlib.import_module("paseo_http")
local_capabilities = importlib.import_module("local_capabilities")
local_context_metrics = importlib.import_module("local_context_metrics")
omlx = importlib.import_module("omlx")

MAX_RESPONSE_BYTES = 2_000_000
SENTENCE = "The quick brown fox jumps over the lazy dog. "
DEFAULT_PROMPT_TOKENS = 200_000
DEFAULT_MAX_OUTPUT = 8192
DEFAULT_TOTAL_LIMIT = 262_144
MIN_PROMPT_RATIO = 0.95


@dataclass(frozen=True)
class ProbeConfig:
    model: str
    prompt_tokens: int = DEFAULT_PROMPT_TOKENS
    max_output: int = DEFAULT_MAX_OUTPUT
    total_limit: int = DEFAULT_TOTAL_LIMIT
    timeout: int = 600
    calibration_repetitions: int = 2000


@dataclass(frozen=True)
class ProbeRun:
    request: object
    memory: object
    port: int | None


@dataclass(frozen=True)
class PreparedProbe:
    request: object
    run: object
    fingerprint: str | None
    error: str | None


def _endpoint():
    endpoint = local_engines.local_endpoint_for("omlx", "openai")
    if not endpoint:
        raise RuntimeError("oMLX OpenAI endpoint is unavailable")
    base_url, api_key_env = endpoint
    api_key = os.environ.get(api_key_env or "", "").strip() or None
    origin = base_url.rstrip("/")
    return f"{origin}/chat/completions", api_key, origin


def _validate_url(url):
    parts = urllib.parse.urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"}:
        raise ValueError(f"unsupported probe scheme: {scheme or 'missing'}")
    host = parts.hostname
    if host == "localhost":
        return
    try:
        loopback = bool(host and ipaddress.ip_address(host).is_loopback)
    except ValueError:
        loopback = False
    if not loopback:
        raise ValueError("probe endpoint must be loopback")


def _post_json(url, payload, api_key, timeout):
    _validate_url(url)
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), headers=headers
    )
    with paseo_http.open_credentialed(request, timeout) as response:
        raw = response.read(MAX_RESPONSE_BYTES + 1)
    if len(raw) > MAX_RESPONSE_BYTES:
        raise ValueError("probe response exceeded the size limit")
    return json.loads(raw.decode("utf-8"))


def model_status(model, origin, status_fn=None):
    """Reuse the #445 exact-model preflight before sending a large prompt."""
    reader = omlx.get_omlx_model_status if status_fn is None else status_fn
    status = reader(model)
    if not isinstance(status, dict) or status.get("id") != model:
        return None, "model status unavailable or id mismatch"
    if status.get("model_type") not in {"llm", "vlm"}:
        return None, "model is not a chat model"
    if local_capabilities.fingerprint(status, origin) is None:
        return None, "model status cannot be fingerprinted"
    return status, None


def build_prompt(marker, repetitions):
    """Build a marker + filler prompt with a retention question at the end."""
    return (
        f"{marker}\n\n"
        + SENTENCE * repetitions
        + "\nThe short code at the very beginning of this message is a marker. "
        "Reply with that marker on the first line, then a 60-word summary of "
        "this message."
    )


def _usage(payload):
    usage = payload.get("usage") if isinstance(payload, dict) else None
    return usage if isinstance(usage, dict) else {}


def _choice(payload):
    if not isinstance(payload, dict):
        return None, None
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return None, None
    choice = choices[0]
    message = choice.get("message")
    if not isinstance(message, dict):
        return None, None
    return choice, message


def _classify_request_error(error):
    if isinstance(error, urllib.error.HTTPError):
        if 400 <= error.code < 500:
            return "refused", f"HTTP {error.code}: {error.reason}"
        return "server_error", f"HTTP {error.code}: {error.reason}"
    if isinstance(error, TimeoutError):
        return "timeout", str(error) or "request timed out"
    if isinstance(error, urllib.error.URLError):
        return "transport_error", str(error.reason)
    if isinstance(error, OSError):
        return "transport_error", str(error)
    return "malformed_response", str(error)


def _calibrate(config, request, marker):
    try:
        response = request(
            {
                "model": config.model,
                "messages": [
                    {
                        "role": "user",
                        "content": build_prompt(marker, config.calibration_repetitions),
                    }
                ],
                "max_tokens": 8,
                "stream": False,
            }
        )
    except (OSError, ValueError) as error:
        kind, message = _classify_request_error(error)
        return None, kind, f"calibration {message}"
    prompt_tokens = _usage(response).get("prompt_tokens") or 0
    if prompt_tokens <= 0:
        return None, "malformed_response", "calibration returned no prompt tokens"
    return prompt_tokens / config.calibration_repetitions, None, None


def _request_result(config, run, repetitions, marker):
    before = run.memory(run.port)
    started = time.monotonic()
    try:
        response = run.request(
            {
                "model": config.model,
                "messages": [
                    {"role": "user", "content": build_prompt(marker, repetitions)}
                ],
                "max_tokens": config.max_output,
                "stream": False,
            }
        )
    except (OSError, ValueError) as error:
        elapsed = time.monotonic() - started
        kind, message = _classify_request_error(error)
        return (
            None,
            elapsed,
            before,
            run.memory(run.port),
            kind,
            f"context request {message}",
        )
    return (
        response,
        time.monotonic() - started,
        before,
        run.memory(run.port),
        None,
        None,
    )


def _base_result(config, calibration_marker, marker):
    estimated_total = config.prompt_tokens + config.max_output
    return {
        "model": config.model,
        "requested_prompt_tokens": config.prompt_tokens,
        "requested_max_output": config.max_output,
        "estimated_prompt_plus_reserve": estimated_total,
        "policy_ceiling": config.total_limit,
        "estimated_over_policy_ceiling": estimated_total > config.total_limit,
        "calibration_marker": calibration_marker,
        "qualification_marker": marker,
    }


def _valid_accounting(result):
    prompt = result.get("prompt_tokens")
    completion = result.get("completion_tokens")
    total = result.get("total_tokens")
    if type(prompt) is not int or type(completion) is not int:
        return False
    if type(total) is not int:
        return False
    return prompt > 0 and completion > 0 and total == prompt + completion


def _undersized(result):
    requested = result.get("requested_prompt_tokens")
    prompt = result.get("prompt_tokens")
    return bool(
        type(requested) is int
        and type(prompt) is int
        and prompt < requested * MIN_PROMPT_RATIO
    )


def _judge(result):
    if result.get("error_kind"):
        status = result["error_kind"]
    elif result.get("error"):
        status = "failed"
    elif result.get("finish_reason") != "stop":
        status = "failed"
    elif not result.get("marker_returned") or not _valid_accounting(result):
        status = "failed"
    elif _undersized(result):
        status = "undersized"
    elif result.get("observed_over_policy_ceiling"):
        status = "over_policy_accepted"
    else:
        status = "qualified"
    return status


def _finish(result, error=None, kind=None):
    if error:
        result["error"] = error
    if kind:
        result["error_kind"] = kind
    result["status"] = _judge(result)
    result["success"] = result["status"] == "qualified"
    return result


def _prepare(config, request_fn):
    if request_fn is not None:
        return PreparedProbe(
            request_fn,
            ProbeRun(request_fn, local_context_metrics.memory_snapshot, None),
            None,
            None,
        )
    try:
        url, api_key, origin = _endpoint()
    except (RuntimeError, OSError, ValueError) as error:
        return PreparedProbe(None, None, None, str(error))
    status, error = model_status(config.model, origin)
    if error:
        return PreparedProbe(None, None, None, error)
    port = urllib.parse.urlsplit(origin).port
    run = ProbeRun(
        lambda payload: _post_json(url, payload, api_key, config.timeout),
        local_context_metrics.memory_snapshot,
        port,
    )
    return PreparedProbe(
        run.request, run, local_capabilities.fingerprint(status, origin)[:12], None
    )


def _apply_response(config, result, response, elapsed, marker):
    choice, message = _choice(response)
    if choice is None or message is None:
        return "malformed response envelope"
    usage = _usage(response)
    content = message.get("content") or ""
    prompt_tokens = usage.get("prompt_tokens")
    completion_tokens = usage.get("completion_tokens")
    observed_reserve = (prompt_tokens or 0) + config.max_output
    result.update(
        {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": usage.get("total_tokens"),
            "observed_prompt_plus_reserve": observed_reserve,
            "observed_total_consumed": (prompt_tokens or 0) + (completion_tokens or 0),
            "observed_over_policy_ceiling": observed_reserve > config.total_limit,
            "end_to_end_tokens_per_s": (
                round((prompt_tokens or 0) / elapsed, 2) if elapsed else None
            ),
            "finish_reason": choice.get("finish_reason"),
            "marker_returned": isinstance(content, str) and marker in content,
            "content_prefix": (
                content[:160].replace("\n", " ") if isinstance(content, str) else ""
            ),
        }
    )
    return None


def probe_context(config, *, request_fn=None, memory_fn=None, marker=None):
    """Measure one prompt-plus-output request against ``config.model``.

    ``request_fn`` receives the JSON payload and returns the parsed response.
    When omitted, the exact oMLX OpenAI endpoint is used and its live status is
    validated before any large prompt is sent.
    """
    if config.prompt_tokens < 1 or config.max_output < 1:
        raise ValueError("prompt and output budgets must be positive")
    calibration_marker = "CAL-" + secrets.token_hex(6).upper()
    marker = marker or "DEC2026-" + secrets.token_hex(6).upper()
    result = _base_result(config, calibration_marker, marker)
    prepared = _prepare(config, request_fn)
    if prepared.fingerprint:
        result["fingerprint"] = prepared.fingerprint
    if prepared.error:
        return _finish(result, prepared.error)
    run = ProbeRun(
        prepared.request,
        memory_fn or prepared.run.memory,
        prepared.run.port,
    )
    tokens_per_rep, error_kind, error = _calibrate(
        config, prepared.request, calibration_marker
    )
    if error_kind or error:
        return _finish(result, error, error_kind)
    repetitions = max(1, int(config.prompt_tokens / tokens_per_rep))
    response, elapsed, before, after, error_kind, error = _request_result(
        config, run, repetitions, marker
    )
    result.update(
        {
            "calibration_tokens_per_repetition": round(tokens_per_rep, 4),
            "repetitions": repetitions,
            "elapsed_s": round(elapsed, 2),
            "memory_before": before,
            "memory_after": after,
        }
    )
    if error_kind or error:
        return _finish(result, error, error_kind)
    error = _apply_response(config, result, response, elapsed, marker)
    return _finish(result, error, "malformed_response" if error else None)


def _positive_int(value):
    try:
        parsed = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"{value!r} is not an integer") from error
    if parsed < 1:
        raise argparse.ArgumentTypeError(f"{value!r} must be positive")
    return parsed


def _parse_args(argv):
    parser = argparse.ArgumentParser(
        description=(
            "Probe an exact local model's effective prompt-plus-output admission "
            "(owner-gated; preview by default)."
        ),
        allow_abbrev=False,
    )
    parser.add_argument("--model", required=True, help="Exact oMLX model id")
    parser.add_argument(
        "--prompt-tokens",
        type=_positive_int,
        default=DEFAULT_PROMPT_TOKENS,
        help="Target prompt tokens (default 200000)",
    )
    parser.add_argument(
        "--max-output",
        type=_positive_int,
        default=DEFAULT_MAX_OUTPUT,
        help="Output budget sent with the prompt (default 8192)",
    )
    parser.add_argument(
        "--total-limit",
        type=_positive_int,
        default=DEFAULT_TOTAL_LIMIT,
        help="Policy ceiling used only to label the request (default 262144)",
    )
    parser.add_argument(
        "--calibration-repetitions",
        type=_positive_int,
        default=2000,
        help="Filler repetitions used to estimate tokens (default 2000)",
    )
    parser.add_argument("--timeout", type=_positive_int, default=600)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--apply", action="store_true", help="Run the probe and print a report"
    )
    mode.add_argument("--dry-run", action="store_true", help="Preview without probing")
    return parser, parser.parse_args(argv)


def _config_from_args(args):
    return ProbeConfig(
        model=args.model,
        prompt_tokens=args.prompt_tokens,
        max_output=args.max_output,
        total_limit=args.total_limit,
        timeout=args.timeout,
        calibration_repetitions=args.calibration_repetitions,
    )


def _preview(config):
    over = config.prompt_tokens + config.max_output > config.total_limit
    lines = [
        f"model: {config.model}",
        f"target prompt: {config.prompt_tokens} tokens",
        f"output budget: {config.max_output} tokens",
        f"requested total: {config.prompt_tokens + config.max_output} tokens",
        f"policy ceiling: {config.total_limit} tokens",
        (
            "status: over the policy ceiling"
            if over
            else "status: within the policy ceiling"
        ),
        "preview only; use --apply to run local inference",
    ]
    print("\n".join(lines))


def main(argv=None):
    _, args = _parse_args(argv)
    config = _config_from_args(args)
    if not args.apply:
        _preview(config)
        return 0
    result = probe_context(config)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result.get("success") else 1


if __name__ == "__main__":
    sys.exit(main())
