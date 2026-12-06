#!/usr/bin/env python3
"""Owner-gated tool and thinking qualification for local models.

The strict local admission path refuses to infer tool or thinking support from
engine type alone. This script performs a bounded two-turn tool call plus a
reasoning check against exact installed oMLX models and records the result in a
private, expiring cache. The resolver consumes only exact, fresh,
fingerprint-matching entries; removing the cache restores metadata-only mode.

The probe never runs during deployment. Default action is a preview; --apply
performs local inference and writes the cache.
"""

import argparse
import importlib.util
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
sys.path.insert(0, str(SCRIPT_DIR / "lib"))

import local_capabilities  # noqa: E402 -- local import follows bootstrap.
import logger  # noqa: E402 -- local import follows bootstrap.
from local_engines import (
    local_endpoint_for,
)  # noqa: E402 -- local import follows bootstrap.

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
TOOL_RESULT = {"city": "Paris", "temp_c": 7, "conditions": "clear"}


def _load_omlx():
    return importlib.import_module("omlx")


def _endpoint():
    endpoint = local_endpoint_for("omlx", "openai")
    if not endpoint:
        raise RuntimeError("oMLX OpenAI endpoint is unavailable")
    base_url, api_key_env = endpoint
    api_key = os.environ.get(api_key_env or "", "").strip() or None
    return f"{base_url.rstrip('/')}/chat/completions", api_key


def _endpoint_or_error():
    try:
        return _endpoint()
    except Exception as error:
        raise RuntimeError(f"oMLX endpoint unavailable: {error}") from error


def _post_json(url, payload, api_key, timeout):
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), headers=headers
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _reasoning_observed(message, usage):
    if message.get("reasoning") or message.get("reasoning_content"):
        return True
    details = (
        usage.get("completion_tokens_details") if isinstance(usage, dict) else None
    )
    return bool(isinstance(details, dict) and details.get("reasoning_tokens"))


def probe_model(model_id, *, request_fn=None, timeout=120):
    """Run the bounded tool-and-reasoning probe for one exact model.

    Returns ``(qualified, capabilities, reason)``. ``qualified`` means the
    two-turn tool contract completed; ``thinking`` is added only when reasoning
    output or reasoning token accounting was observed.
    """
    try:
        url, api_key = _endpoint_or_error()
    except RuntimeError as error:
        return False, [], str(error)
    request = request_fn or (lambda payload: _post_json(url, payload, api_key, timeout))
    messages = [
        {
            "role": "user",
            "content": "Call get_weather for Paris. Do not answer in prose.",
        }
    ]
    started = time.monotonic()
    try:
        first = request(
            {
                "model": model_id,
                "messages": messages,
                "tools": [TOOL],
                "tool_choice": "auto",
                "max_tokens": 256,
                "stream": False,
            }
        )
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
        return False, [], f"tool request failed: {error}"
    choice = (first.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    tool_calls = message.get("tool_calls") or []
    tool_call = tool_calls[0] if tool_calls else None
    function = (tool_call or {}).get("function") or {}
    try:
        arguments = json.loads(function.get("arguments") or "{}")
    except json.JSONDecodeError:
        arguments = {}
    tool_ok = (
        choice.get("finish_reason") == "tool_calls"
        and function.get("name") == TOOL["function"]["name"]
        and arguments.get("city") == "Paris"
    )
    first_reasoning = _reasoning_observed(message, first.get("usage"))
    if not tool_ok:
        return False, [], "tool call not observed"
    messages.append(message)
    messages.append(
        {
            "role": "tool",
            "tool_call_id": tool_call.get("id"),
            "content": json.dumps(TOOL_RESULT),
        }
    )
    try:
        second = request(
            {
                "model": model_id,
                "messages": messages,
                "max_tokens": 512,
                "stream": False,
            }
        )
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
        return False, ["completion"], f"tool replay failed: {error}"
    replay_choice = (second.get("choices") or [{}])[0]
    replay_message = replay_choice.get("message") or {}
    replay_ok = replay_choice.get("finish_reason") == "stop" and bool(
        str(replay_message.get("content") or "").strip()
    )
    if not replay_ok:
        return False, ["completion"], "tool replay did not produce a final answer"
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


def _selected_models(args):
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
    models = []
    for name in names:
        status = omlx.get_omlx_model_status(name) or {}
        status.setdefault("id", name)
        models.append((name, status))
    return models


def main(argv=None):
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
    args = parser.parse_args(argv)
    if args.apply and args.dry_run:
        parser.error("--apply and --dry-run are mutually exclusive")
    if not args.model and not args.all:
        if args.apply:
            parser.error("provide --model ID (repeatable) or --all")
        args.all = True
    if args.ttl_days < 1:
        parser.error("--ttl-days must be positive")
    models = _selected_models(args)
    if not models:
        parser.error("no matching oMLX chat models")
    cache_path = Path(args.cache) if args.cache else local_capabilities.CACHE_PATH
    failures = 0
    for name, status in models:
        model_id = local_capabilities.model_identity(status) or name
        expected = local_capabilities.fingerprint(status)
        print(
            f"{model_id}  fingerprint={str(expected)[:12]}  type={status.get('model_type')}"
        )
        if not args.apply:
            entry = local_capabilities.load_cache(cache_path)["models"].get(
                local_capabilities.entry_key("omlx", model_id)
            )
            state = (
                "fresh" if local_capabilities.entry_is_fresh(entry) else "stale/absent"
            )
            print(f"  cache: {state}; preview only (use --apply to probe and write)")
            continue
        qualified, capabilities, reason = probe_model(model_id, timeout=args.timeout)
        local_capabilities.record_result(
            "omlx",
            status,
            qualified,
            capabilities,
            reason=reason,
            ttl_days=args.ttl_days,
            cache_path=cache_path,
        )
        print(
            f"  {'QUALIFIED' if qualified else 'NOT QUALIFIED'}: "
            f"{', '.join(capabilities) or 'none'}" + (f" ({reason})" if reason else "")
        )
        if not qualified:
            failures += 1
    if args.apply:
        print(f"Cache: {cache_path} (expires after {args.ttl_days} day(s))")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
