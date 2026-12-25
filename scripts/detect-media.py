#!/usr/bin/env python3
"""Inspect and behaviourally qualify discovered local media routes."""

import argparse
import logging
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import local_engines
import media_probe
import media_routes
import tier_resolve
from ai_models import is_ollama_decision_model_name

SPEECH_TYPES = {"audio_stt", "audio_tts", "audio_sts"}
NON_CHAT_TYPES = SPEECH_TYPES | {
    "embedding",
    "reranker",
    "decision",
    "conversion",
    "unknown",
}
NON_CHAT_CAPABILITIES = {"stt", "tts", "embedding", "reranker", "decision"}


def main(argv=None):
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    routes = sub.add_parser("routes", allow_abbrev=False)
    routes.add_argument("--json", action="store_true")
    qualify = sub.add_parser("qualify", allow_abbrev=False)
    qualify.add_argument("--provider", choices=("ollama", "omlx"))
    qualify.add_argument("--model")
    qualify.add_argument("--cache", type=Path)
    qualify.add_argument("--dry-run", action="store_true")
    qualify.add_argument("--json", action="store_true")
    qualify.add_argument(
        "--allow-empty",
        action="store_true",
        help="Succeed when no local media candidates are discovered",
    )
    args = parser.parse_args(argv)
    _logs_to_stderr()
    media_probe.clear_identity_cache()
    if args.command == "routes":
        value = media_routes.resolve_media_routes().as_dict()
        if args.json:
            print(json.dumps(value, indent=2, sort_keys=True))
        else:
            for name, items in value.items():
                print(f"{name.upper()}: {items if items else 'no routes'}")
        return 0
    candidates = []
    for model in local_engines.merged_local_pool(include_cloud=False, local_only=True):
        provider, name = model.get("provider", "ollama"), model.get("name", "")
        caps = set(model.get("capabilities", []) or [])
        if args.provider and args.provider != provider:
            continue
        if args.model and args.model != name:
            continue
        details = tier_resolve.get_model_details(name, provider)
        caps.update(details.get("capabilities", []) or [])
        if (
            model.get("model_type") in NON_CHAT_TYPES
            or caps & NON_CHAT_CAPABILITIES
            or is_ollama_decision_model_name(name)
        ):
            continue
        if caps & {"vision", "audio"}:
            candidates.append((provider, name, caps))
    if not candidates:
        print("No local media candidates found.", file=sys.stderr)
        return 0 if args.allow_empty else 1
    results = []
    for provider, model, caps in candidates:
        endpoint_info = local_engines.local_endpoint_for(provider, "openai")
        if not endpoint_info or not media_probe.is_loopback(endpoint_info[0]):
            results.append(
                {
                    "provider": provider,
                    "model": model,
                    "state": "skipped: non-local endpoint",
                }
            )
            continue
        endpoint = endpoint_info[0]
        if args.dry_run:
            results.append(
                {
                    "provider": provider,
                    "model": model,
                    "probes": sorted(caps & {"vision", "audio"}),
                    "state": "would probe",
                }
            )
            continue
        identity = media_probe.engine_identity(
            provider, endpoint, model, api_key_env=endpoint_info[1]
        )
        vision = (
            media_probe.probe_sight(
                provider,
                model,
                endpoint=endpoint,
                api_key_env=endpoint_info[1],
            )
            if "vision" in caps
            else None
        )
        audio = (
            media_probe.probe_hearing(
                provider,
                model,
                endpoint=endpoint,
                api_key_env=endpoint_info[1],
            )
            if "audio" in caps
            else None
        )
        written = media_probe.record_media_results(
            provider,
            model,
            endpoint=endpoint,
            identity=identity,
            vision=vision,
            audio=audio,
            cache_path=args.cache,
        )
        results.append(
            {
                "provider": provider,
                "model": model,
                "vision": None if vision is None else vision.passed,
                "audio": None if audio is None else audio.passed,
                "stored": written,
            }
        )
    if not results:
        print("No reachable local media candidates found.", file=sys.stderr)
        return 1
    print(
        json.dumps(
            {"results": results, "cache": str(args.cache or media_probe.DEFAULT_CACHE)},
            indent=2,
        )
        if args.json
        else "\n".join(_line(x) for x in results)
    )
    return 0 if args.dry_run or any(x.get("stored") for x in results) else 1


def _logs_to_stderr():
    for handler in logging.getLogger().handlers:
        if (
            isinstance(handler, logging.StreamHandler)
            and getattr(handler, "stream", None) is sys.stdout
        ):
            handler.setStream(sys.stderr)


def _label(value):
    return "unknown" if value is None else "passed" if value else "failed"


def _line(entry):
    if entry.get("state"):
        return f"{entry['provider']}/{entry['model']}: {entry['state']}"
    line = (
        f"{entry['provider']}/{entry['model']}: "
        f"vision={_label(entry.get('vision'))}, audio={_label(entry.get('audio'))}"
    )
    if not entry.get("stored"):
        line += " (not cached: incomplete identity)"
    return line


if __name__ == "__main__":
    raise SystemExit(main())
