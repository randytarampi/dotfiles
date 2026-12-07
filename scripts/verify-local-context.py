#!/usr/bin/env python3
"""Owner-gated effective-context qualification for local models.

The architecture maximum, the engine's configured window, the client ceiling and
the prompt-plus-output a runtime actually admits are different numbers. This
script measures the last one against an exact local model with a real output
reserve, and records the memory and swap evidence the request leaves behind.

It is an on-demand qualification tool, not a deploy step. The default is a
preview; --apply performs local inference.
"""

import argparse
import importlib.util
import ipaddress
import json
import os
import secrets
import subprocess  # nosec B404 - fixed ps/sysctl probes, no shell.
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
sys.path.insert(0, str(SCRIPT_DIR / "lib"))

local_engines = importlib.import_module("local_engines")
paseo_http = importlib.import_module("paseo_http")

MAX_RESPONSE_BYTES = 2_000_000
SENTENCE = "The quick brown fox jumps over the lazy dog. "
DEFAULT_PROMPT_TOKENS = 200_000
DEFAULT_MAX_OUTPUT = 8192
DEFAULT_TOTAL_LIMIT = 262_144


def _endpoint():
    endpoint = local_engines.local_endpoint_for("omlx", "openai")
    if not endpoint:
        raise RuntimeError("oMLX OpenAI endpoint is unavailable")
    base_url, api_key_env = endpoint
    api_key = os.environ.get(api_key_env or "", "").strip() or None
    origin = base_url.rstrip("/")
    return f"{origin}/chat/completions", api_key, origin


def _endpoint_or_error():
    try:
        return _endpoint()
    except Exception as error:
        raise RuntimeError(f"oMLX endpoint unavailable: {error}") from error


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


def _memory_snapshot():
    """Best-effort oMLX RSS and system swap, without third-party packages."""
    result = {"omlx_rss_gib": None, "swap_used_mib": None}
    try:
        pid = subprocess.check_output(  # nosec B603 - fixed argv.
            ["pgrep", "-f", "omlx-server"], text=True, timeout=5
        ).split()[0]
        rss_kib = subprocess.check_output(  # nosec B603 - fixed argv.
            ["ps", "-o", "rss=", "-p", pid], text=True, timeout=5
        ).strip()
        if rss_kib:
            result["omlx_rss_gib"] = round(int(rss_kib) / 1024 / 1024, 2)
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        pass
    if sys.platform == "darwin":
        try:
            output = subprocess.check_output(  # nosec B603 - fixed argv.
                ["sysctl", "vm.swapusage"], text=True, timeout=5
            )
            used = output.split("used = ", 1)[1].split("M", 1)[0].strip()
            result["swap_used_mib"] = float(used)
        except (OSError, subprocess.SubprocessError, ValueError, IndexError):
            pass
    else:
        try:
            information = Path("/proc/meminfo").read_text(encoding="utf-8")
            values = {}
            for line in information.splitlines():
                key, _, value = line.partition(":")
                if key in {"SwapTotal", "SwapFree"}:
                    values[key] = int(value.split()[0])
            if "SwapTotal" in values and "SwapFree" in values:
                result["swap_used_mib"] = round(
                    (values["SwapTotal"] - values["SwapFree"]) / 1024, 2
                )
        except (OSError, ValueError, IndexError):
            pass
    return result


def _calibration_prompt(marker, repetitions):
    return build_prompt(marker, repetitions)


def _probe_request(request_fn, payload, label):
    try:
        return request_fn(payload), None
    except (OSError, ValueError, urllib.error.HTTPError) as error:
        return None, f"{label} failed: {error}"


def probe_context(
    model,
    prompt_tokens,
    max_output,
    *,
    total_limit=DEFAULT_TOTAL_LIMIT,
    request_fn=None,
    timeout=600,
    calibration_repetitions=2000,
    memory_fn=_memory_snapshot,
    marker=None,
):
    """Measure one prompt-plus-output request against ``model``.

    ``request_fn`` receives the JSON payload and returns the parsed response.
    When omitted, the exact oMLX OpenAI endpoint is used.
    """
    if prompt_tokens < 1 or max_output < 1:
        raise ValueError("prompt and output budgets must be positive")
    marker = marker or "DEC2026-" + secrets.token_hex(6).upper()
    if request_fn is None:
        url, api_key, _origin = _endpoint_or_error()

        def request(payload):
            return _post_json(url, payload, api_key, timeout)

    else:
        request = request_fn

    calibration, error = _probe_request(
        request,
        {
            "model": model,
            "messages": [
                {
                    "role": "user",
                    "content": _calibration_prompt(marker, calibration_repetitions),
                }
            ],
            "max_tokens": 8,
            "stream": False,
        },
        "calibration",
    )
    if error:
        return {"model": model, "error": error}
    calibration_tokens = _usage(calibration).get("prompt_tokens") or 0
    tokens_per_rep = calibration_tokens / calibration_repetitions
    if tokens_per_rep <= 0:
        return {"model": model, "error": "calibration returned no prompt tokens"}
    repetitions = max(1, int(prompt_tokens / tokens_per_rep))
    before = memory_fn()
    started = time.monotonic()
    response, error = _probe_request(
        request,
        {
            "model": model,
            "messages": [
                {"role": "user", "content": build_prompt(marker, repetitions)}
            ],
            "max_tokens": max_output,
            "stream": False,
        },
        "context request",
    )
    elapsed = time.monotonic() - started
    after = memory_fn()
    result = {
        "model": model,
        "requested_prompt_tokens": prompt_tokens,
        "requested_max_output": max_output,
        "requested_total": prompt_tokens + max_output,
        "policy_ceiling": total_limit,
        "over_policy_ceiling": prompt_tokens + max_output > total_limit,
        "calibration_tokens_per_repetition": round(tokens_per_rep, 4),
        "repetitions": repetitions,
        "elapsed_s": round(elapsed, 2),
        "memory_before": before,
        "memory_after": after,
    }
    if error:
        result["error"] = error
        return result
    choice, message = _choice(response)
    if choice is None or message is None:
        result["error"] = "malformed response envelope"
        return result
    usage = _usage(response)
    content = message.get("content") or ""
    result.update(
        {
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "total_tokens": usage.get("total_tokens"),
            "prompt_tokens_per_s": (
                round((usage.get("prompt_tokens") or 0) / elapsed, 2)
                if elapsed
                else None
            ),
            "finish_reason": choice.get("finish_reason"),
            "marker_returned": isinstance(content, str) and marker in content,
            "content_prefix": (
                content[:160].replace("\n", " ") if isinstance(content, str) else ""
            ),
        }
    )
    return result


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
        type=int,
        default=DEFAULT_PROMPT_TOKENS,
        help="Target prompt tokens (default 200000)",
    )
    parser.add_argument(
        "--max-output",
        type=int,
        default=DEFAULT_MAX_OUTPUT,
        help="Output budget sent with the prompt (default 8192)",
    )
    parser.add_argument(
        "--total-limit",
        type=int,
        default=DEFAULT_TOTAL_LIMIT,
        help="Policy ceiling used only to label the request (default 262144)",
    )
    parser.add_argument(
        "--calibration-repetitions",
        type=int,
        default=2000,
        help="Filler repetitions used to estimate tokens (default 2000)",
    )
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument(
        "--apply", action="store_true", help="Run the probe and print a report"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Preview without probing"
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON only")
    return parser, parser.parse_args(argv)


def _validate_args(parser, args):
    if args.apply and args.dry_run:
        parser.error("--apply and --dry-run are mutually exclusive")
    if args.prompt_tokens < 1:
        parser.error("--prompt-tokens must be positive")
    if args.max_output < 1:
        parser.error("--max-output must be positive")
    if args.total_limit < 1:
        parser.error("--total-limit must be positive")
    if args.calibration_repetitions < 1:
        parser.error("--calibration-repetitions must be positive")
    if args.timeout < 1:
        parser.error("--timeout must be positive")


def _preview(args):
    requested_total = args.prompt_tokens + args.max_output
    over = requested_total > args.total_limit
    lines = [
        f"model: {args.model}",
        f"target prompt: {args.prompt_tokens} tokens",
        f"output budget: {args.max_output} tokens",
        f"requested total: {requested_total} tokens",
        f"policy ceiling: {args.total_limit} tokens",
        (
            "status: over the policy ceiling"
            if over
            else "status: within the policy ceiling"
        ),
        "preview only; use --apply to run local inference",
    ]
    print("\n".join(lines))


def _render_text(result):
    lines = [
        f"model: {result.get('model')}",
        f"requested: {result.get('requested_prompt_tokens')} prompt + "
        f"{result.get('requested_max_output')} output = "
        f"{result.get('requested_total')} tokens",
        f"policy ceiling: {result.get('policy_ceiling')} tokens",
        (
            "over policy ceiling: yes"
            if result.get("over_policy_ceiling")
            else "over policy ceiling: no"
        ),
    ]
    if result.get("error"):
        lines.append(f"error: {result['error']}")
        return "\n".join(lines)
    lines.extend(
        [
            f"measured: {result.get('prompt_tokens')} prompt + "
            f"{result.get('completion_tokens')} completion = "
            f"{result.get('total_tokens')} tokens",
            f"finish reason: {result.get('finish_reason')}",
            f"marker returned: {'yes' if result.get('marker_returned') else 'no'}",
            f"elapsed: {result.get('elapsed_s')} s",
            f"oMLX RSS after: {result.get('memory_after', {}).get('omlx_rss_gib')} GiB",
            f"swap after: {result.get('memory_after', {}).get('swap_used_mib')} MiB",
        ]
    )
    return "\n".join(lines)


def main(argv=None):
    parser, args = _parse_args(argv)
    _validate_args(parser, args)
    if not args.apply:
        _preview(args)
        return 0
    result = probe_context(
        args.model,
        args.prompt_tokens,
        args.max_output,
        total_limit=args.total_limit,
        timeout=args.timeout,
        calibration_repetitions=args.calibration_repetitions,
    )
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(_render_text(result))
    return 0 if "error" not in result and result.get("marker_returned") else 1


if __name__ == "__main__":
    sys.exit(main())
