#!/usr/bin/env python3
"""Owner-gated tool and thinking qualification for local models.

The strict local admission path refuses to infer tool or thinking support from
engine type alone. This script performs a bounded two-turn tool call plus a
reasoning check against exact installed oMLX models and records the result in a
private, expiring cache. The resolver consumes only exact, fresh,
endpoint-and-fingerprint-matching entries; removing the cache restores
metadata-only mode.

The probe never runs during deployment. Default action is a preview; --apply
performs local inference and writes the cache.
"""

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
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
sys.path.insert(0, str(SCRIPT_DIR / "lib"))

local_capabilities = importlib.import_module("local_capabilities")
omlx = importlib.import_module("omlx")
logger = importlib.import_module("logger")
paseo_http = importlib.import_module("paseo_http")
local_endpoint_for = importlib.import_module("local_engines").local_endpoint_for

MAX_RESPONSE_BYTES = 2_000_000
DEFAULT_PROBE_ATTEMPTS = 2
TOOL = {
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": "Get current weather for a city",
        "parameters": {
            "type": "object",
            "properties": {"city": {"type": "string"}},
            "required": ["city"],
        },
    },
}


def _load_omlx():
    return omlx


def _endpoint():
    endpoint = local_endpoint_for("omlx", "openai")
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


def _reasoning_observed(message, usage):
    if not isinstance(message, dict):
        return False
    if message.get("reasoning") or message.get("reasoning_content"):
        return True
    details = (
        usage.get("completion_tokens_details") if isinstance(usage, dict) else None
    )
    return bool(isinstance(details, dict) and details.get("reasoning_tokens"))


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


def _safe_request(request, payload, label):
    try:
        return request(payload), None
    except (OSError, ValueError) as error:
        return None, f"{label} failed: {error}"


def _tool_call_ok(choice, message):
    calls = message.get("tool_calls")
    if not isinstance(calls, list) or not calls or not isinstance(calls[0], dict):
        return False
    call = calls[0]
    function = call.get("function")
    if not isinstance(function, dict):
        return False
    if not isinstance(call.get("id"), str) or not call.get("id"):
        return False
    try:
        arguments = json.loads(function.get("arguments") or "{}")
    except (json.JSONDecodeError, TypeError):
        return False
    return (
        choice.get("finish_reason") == "tool_calls"
        and function.get("name") == TOOL["function"]["name"]
        and isinstance(arguments, dict)
        and arguments.get("city") == "Paris"
    )


def _replay_ok(choice, message, marker):
    content = message.get("content")
    return (
        choice.get("finish_reason") == "stop"
        and isinstance(content, str)
        and bool(content.strip())
        and marker.lower() in content.lower()
    )


def probe_model(model_id, *, request_fn=None, timeout=120, marker=None):
    """Run the bounded tool-and-reasoning probe for one exact model.

    Returns ``(qualified, capabilities, reason)``. ``qualified`` means the
    two-turn tool contract completed; ``thinking`` is added only when reasoning
    output or reasoning token accounting was observed.
    """
    try:
        url, api_key, _origin = _endpoint_or_error()
    except RuntimeError as error:
        return False, [], str(error)
    request = request_fn or (lambda payload: _post_json(url, payload, api_key, timeout))
    marker = marker or secrets.token_hex(8)
    tool_result = {
        "city": "Paris",
        "temp_c": 7,
        "conditions": "clear",
        "probe_token": marker,
    }
    messages = [
        {
            "role": "user",
            "content": "Call get_weather for Paris. Do not answer in prose.",
        }
    ]
    started = time.monotonic()
    first, error = _safe_request(
        request,
        {
            "model": model_id,
            "messages": messages,
            "tools": [TOOL],
            "tool_choice": "auto",
            "max_tokens": 256,
            "stream": False,
        },
        "tool request",
    )
    if error:
        return False, [], error
    choice, message = _choice(first)
    if choice is None:
        return False, [], "malformed first response envelope"
    if not _tool_call_ok(choice, message):
        return False, [], "tool call not observed"
    first_reasoning = _reasoning_observed(message, first.get("usage"))
    tool_call = message["tool_calls"][0]
    messages.extend(
        [
            message,
            {
                "role": "tool",
                "tool_call_id": tool_call["id"],
                "content": json.dumps(tool_result),
            },
            {
                "role": "user",
                "content": (
                    "Use only the tool result above. Reply with its probe_token "
                    "and a one-line summary. Do not use any token from this "
                    "instruction."
                ),
            },
        ]
    )
    second, error = _safe_request(
        request,
        {"model": model_id, "messages": messages, "max_tokens": 1024, "stream": False},
        "tool replay",
    )
    if error:
        return False, ["completion"], error
    replay_choice, replay_message = _choice(second)
    if replay_choice is None:
        return False, ["completion"], "malformed replay response envelope"
    if not _replay_ok(replay_choice, replay_message, marker):
        return False, ["completion"], "tool replay did not return the probe token"
    reasoning_ok = first_reasoning or _reasoning_observed(
        replay_message, second.get("usage")
    )
    capabilities = ["completion", "tools"]
    if reasoning_ok:
        capabilities.append("thinking")
    logger.info(
        "Probe passed in %.1fs: tools%s",
        time.monotonic() - started,
        " + thinking" if reasoning_ok else " (no reasoning observed)",
    )
    return True, capabilities, ""


def _status_for(name, origin):
    engine = _load_omlx()
    status = engine.get_omlx_model_status(name)
    if not isinstance(status, dict):
        return None
    # oMLX serves aliases; /v1/models/status returns the canonical ``id`` and
    # may omit ``model_alias`` for newer multi-alias records. Accept the
    # canonical id, the status-reported alias, or any configured additional
    # alias so the probe works with alias-first configurations and old
    # canonical overrides.
    if name not in {status.get("id"), status.get("model_alias")} and not (
        omlx.is_served_alias_of(name, status.get("id"))
    ):
        return None
    if status.get("model_type") not in {"llm", "vlm"}:
        return None
    if local_capabilities.fingerprint(status, origin) is None:
        return None
    return status


def _selected_models(args, origin):
    omlx = _load_omlx()
    if args.model:
        names = args.model
    elif args.all:
        names = [
            entry.get("name")
            for entry in omlx.list_omlx_models()
            if entry.get("model_type") in {"llm", "vlm"}
        ]
    else:
        return []
    return [(name, _status_for(name, origin)) for name in names]


def _origin():
    endpoint = local_endpoint_for("omlx", "openai")
    return endpoint[0].rstrip("/") if endpoint else None


def _preview_one(status, origin, cache_path):
    model_id = status["id"]
    expected = local_capabilities.fingerprint(status, origin)
    print(
        f"{model_id}  fingerprint={str(expected)[:12]}  type={status.get('model_type')}"
    )
    cached = local_capabilities.qualified_capabilities(
        "omlx", status, endpoint=origin, cache_path=cache_path
    )
    state = "fresh" if cached else "stale/absent/unmatched"
    print(f"  cache: {state}; preview only (use --apply to probe and write)")


def _probe_wire_model(status, explicit=None):
    """Pick the served alias the probe should request.

    An explicit alias is respected; an explicit canonical id is translated to
    the served alias because oMLX may reject the checkpoint id on its own.
    """
    model_id = status["id"]
    if explicit and explicit != model_id:
        return explicit
    served = status.get("model_alias")
    if served:
        return served
    advertised = omlx.advertised_alias_for(model_id)
    if advertised:
        return advertised
    return omlx.served_alias_for(model_id) or explicit or model_id


def _probe_attempts(wire_model, timeout, attempts):
    """Run the bounded probe attempts, preserving evidence on transport loss."""
    qualified, capabilities, reason = False, [], ""
    for attempt in range(1, attempts + 1):
        qualified, capabilities, reason = probe_model(wire_model, timeout=timeout)
        if qualified:
            break
        # A transport failure did not observe the model's behaviour; preserve
        # the last good evidence instead of overwriting it with a negative.
        transport_failure = reason.startswith(
            ("tool request failed:", "tool replay failed:")
        )
        if transport_failure and attempt == attempts:
            print(
                "  probe transport unavailable; existing capability evidence preserved"
            )
            return None
        if attempt < attempts:
            print(f"  probe attempt {attempt} failed ({reason}); retrying")
    return qualified, capabilities, reason


def _apply_one(
    status, origin, cache_path, ttl_days, timeout, attempts=None, wire_model=None
):
    model_id = status["id"]
    expected = local_capabilities.fingerprint(status, origin)
    print(
        f"{model_id}  fingerprint={str(expected)[:12]}  type={status.get('model_type')}"
    )
    # Request the selected served alias, not the canonical checkpoint id:
    # oMLX's /v1/models lists aliases and a client must use one.
    wire_model = _probe_wire_model(status, wire_model)
    attempts = attempts or DEFAULT_PROBE_ATTEMPTS
    result = _probe_attempts(wire_model, timeout, attempts)
    if result is None:
        return True
    qualified, capabilities, reason = result
    worker_qualified = qualified and local_capabilities.TOOL_CAPABILITIES.issubset(
        capabilities
    )
    try:
        local_capabilities.record_result(
            "omlx",
            status,
            qualified,
            capabilities,
            endpoint=origin,
            reason=reason,
            ttl_days=ttl_days,
            worker_qualified=worker_qualified,
            cache_path=cache_path,
        )
    except (OSError, ValueError) as error:
        print(f"  cache write refused: {error}", file=sys.stderr)
        return False
    label = "QUALIFIED" if qualified else "NOT QUALIFIED"
    if qualified and not worker_qualified:
        label += " (tool plumbing only; not a strict worker)"
    suffix = f" ({reason})" if reason else ""
    print(f"  {label}: {', '.join(capabilities) or 'none'}{suffix}")
    return True


def _parse_args(argv):
    parser = argparse.ArgumentParser(
        description="Probe exact oMLX models for tool and thinking capability (owner-gated).",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--model", action="append", default=[], help="Exact oMLX model id"
    )
    parser.add_argument(
        "--all", action="store_true", help="Probe all installed chat models"
    )
    parser.add_argument(
        "--apply", action="store_true", help="Run probes and write the cache"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Preview without probing or writing"
    )
    parser.add_argument("--cache", default=None, help="Private cache path")
    parser.add_argument(
        "--ttl-days", type=int, default=local_capabilities.DEFAULT_TTL_DAYS
    )
    parser.add_argument("--timeout", type=int, default=120)
    return parser, parser.parse_args(argv)


def _validate_args(parser, args):
    if args.apply and args.dry_run:
        parser.error("--apply and --dry-run are mutually exclusive")
    if not args.model and not args.all:
        if args.apply:
            parser.error("provide --model ID (repeatable) or --all")
        args.all = True
    if args.ttl_days < 1:
        parser.error("--ttl-days must be positive")


def _run_models(args, models, origin, cache_path):
    failures = 0
    for name, status in models:
        if status is None:
            print(f"{name}  status unavailable or id mismatch")
            failures += 1
        elif args.apply:
            failures += (
                0
                if _apply_one(
                    status,
                    origin,
                    cache_path,
                    args.ttl_days,
                    args.timeout,
                    wire_model=name,
                )
                else 1
            )
        else:
            _preview_one(status, origin, cache_path)
    return failures


def main(argv=None):
    parser, args = _parse_args(argv)
    _validate_args(parser, args)
    origin = _origin()
    if not origin:
        print("oMLX endpoint is unavailable", file=sys.stderr)
        return 1
    models = _selected_models(args, origin)
    if not models:
        parser.error("no matching oMLX chat models")
    cache_path = Path(args.cache or local_capabilities.CACHE_PATH)
    failures = _run_models(args, models, origin, cache_path)
    if args.apply:
        print(f"Cache: {cache_path} (expires after {args.ttl_days} day(s))")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
