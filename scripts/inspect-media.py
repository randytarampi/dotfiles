#!/usr/bin/env python3
"""Inspect a local media file with qualified local routes."""

import argparse
import copy
import logging
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import media_intents  # noqa: E402


def _logs_to_stderr():
    for handler in logging.getLogger().handlers:
        if (
            isinstance(handler, logging.StreamHandler)
            and getattr(handler, "stream", None) is sys.stdout
        ):
            handler.setStream(sys.stderr)


MAX_SERIALIZED_BYTES = 4096


def _bounded(result, release_derived):
    """Return a derived-evidence-safe, size-bounded result.

    Default: no verbatim transcript, short descriptions, and a 4 KiB serialized
    budget. ``--release-derived`` is the owner-controlled release path.
    """
    data = copy.deepcopy(result)
    dialogue = data.get("dialogue")
    if isinstance(dialogue, dict):
        text = dialogue.get("text") or ""
        dialogue["text_chars"] = len(text)
        segments = dialogue.get("segments")
        if isinstance(segments, list):
            if release_derived:
                # The explicit release path keeps segment text for now; the
                # size loop below still enforces the serialized budget.
                dialogue["segments"] = [
                    segment for segment in segments if isinstance(segment, dict)
                ]
            else:
                # Segment text is verbatim transcript too; keep only timing
                # and length so the default digest cannot leak it.
                dialogue["segments"] = [
                    {
                        "start": segment.get("start"),
                        "end": segment.get("end"),
                        "text_chars": len(segment.get("text") or ""),
                    }
                    for segment in segments
                    if isinstance(segment, dict)
                ]
        if not release_derived:
            dialogue["text"] = None
    if not release_derived:
        path_value = str(data.get("path") or "")
        data["path_chars"] = len(path_value)
        data["path"] = "<withheld>"
        dialogue = data.get("dialogue")
        if isinstance(dialogue, dict) and dialogue.get("error"):
            dialogue["error_chars"] = len(str(dialogue["error"]))
            dialogue["error"] = None
            dialogue["error_code"] = "inspection_failed"
        for key in ("vision", "acoustics"):
            for observation in data.get(key) or []:
                if observation.get("error"):
                    observation["error_chars"] = len(str(observation["error"]))
                    observation["error"] = None
                    observation["error_code"] = "inspection_failed"
        if data.get("limitations"):
            data["limitations_count"] = len(data["limitations"])
            data["limitations"] = [
                "Diagnostics withheld; rerun with --release-derived after owner "
                "consent for details."
            ]
        for observation in data.get("acoustics") or []:
            description = observation.get("description")
            observation["description_chars"] = (
                len(description) if isinstance(description, str) else 0
            )
            observation["description"] = None
        for observation in data.get("vision") or []:
            description = observation.get("description")
            observation["description_chars"] = (
                len(description) if isinstance(description, str) else 0
            )
            observation["description"] = None
        original_path = str(data.get("path") or "")

        def _redact_string(value):
            if not isinstance(value, str):
                return value
            if original_path and original_path in value:
                return "<withheld>"
            return re.sub(r"(?:/[\w.@+-]+){2,}", "<path>", value)

        for key in ("vision", "acoustics"):
            for observation in data.get(key) or []:
                if observation.get("error"):
                    observation["error"] = "error"
                for field in ("description", "error"):
                    if isinstance(observation.get(field), str):
                        observation[field] = _redact_string(observation[field])
        if isinstance(data.get("dialogue"), dict):
            for field in ("error",):
                if isinstance(data["dialogue"].get(field), str):
                    data["dialogue"][field] = _redact_string(data["dialogue"][field])
        data["limitations"] = [
            _redact_string(item) for item in data.get("limitations") or []
        ]
        data["derived_evidence_released"] = False
        data["derived_evidence_note"] = (
            "Transcript and full descriptions withheld; rerun with "
            "--release-derived after owner consent."
        )

    data["serialized_bytes"] = 0

    def _size():
        return len(json.dumps(data, indent=2, sort_keys=True).encode("utf-8"))

    if _size() > MAX_SERIALIZED_BYTES:
        data["truncated"] = True

        def trim_half(items):
            while items and _size() > MAX_SERIALIZED_BYTES:
                if len(items) == 1:
                    items.clear()
                    break
                items[:] = items[: max(1, len(items) // 2)]

        for key in ("acoustics", "vision"):
            before = len(data.get(key) or [])
            trim_half(data[key])
            if len(data.get(key) or []) != before:
                data["truncated_fields"] = sorted(
                    set(data.get("truncated_fields") or []) | {key}
                )
        if isinstance(dialogue, dict):
            segments = dialogue.setdefault("segments", [])
            before = len(segments)
            trim_half(segments)
            if len(dialogue.get("segments") or []) != before:
                data["truncated_fields"] = sorted(
                    set(data.get("truncated_fields") or []) | {"dialogue_segments"}
                )
            if _size() > MAX_SERIALIZED_BYTES and dialogue.get("text"):
                dialogue["text"] = (dialogue["text"] or "")[:500] + "…"
                data["truncated_fields"] = sorted(
                    set(data.get("truncated_fields") or []) | {"dialogue_text"}
                )
            if _size() > MAX_SERIALIZED_BYTES:
                dialogue["text"] = None
                data["truncated_fields"] = sorted(
                    set(data.get("truncated_fields") or []) | {"dialogue_text"}
                )

    def _stabilize_size():
        # The byte-count field changes the size it reports; iterate to a fixed
        # point so the reported value is the serialized payload's length.
        for _ in range(5):
            size = _size()
            if data["serialized_bytes"] == size:
                return size
            data["serialized_bytes"] = size
        return _size()

    _stabilize_size()
    if _size() > MAX_SERIALIZED_BYTES:
        # The byte-count field itself can tip the payload over. Drop the
        # count to zero, trim once more, then report the final size.
        data["serialized_bytes"] = 0
        if isinstance(data.get("dialogue"), dict):
            data["dialogue"]["segments"] = []
        data["vision"] = []
        data["acoustics"] = []
        _stabilize_size()
    if _size() > MAX_SERIALIZED_BYTES:
        # Last-resort bounded envelope: a pathological path or limitation list
        # must not defeat the digest budget.
        data.clear()
        data.update(
            {
                "path": (
                    str(result.get("path", ""))[:120]
                    if release_derived
                    else "<withheld>"
                ),
                "kind": result.get("kind"),
                "intent": result.get("intent"),
                "ok": False,
                "truncated": True,
                "truncated_fields": ["all"],
                "serialized_bytes": 0,
            }
        )
        _stabilize_size()
    return data


def _text(result):
    if result.get("dry_run"):
        lines = [
            f"Plan: {result['path']} ({result['kind']}, intent {result['intent']})"
        ]
        window = result.get("window")
        if window:
            lines.append(
                f"Window: {window['start']:.1f}s to "
                f"{window['start'] + window['duration']:.1f}s of "
                f"{window['file_duration']:.1f}s"
            )
        routes = result.get("routes") or {}
        for name in ("stt", "vision", "acoustic"):
            route = routes.get(name)
            lines.append(
                f"{name}: "
                + (
                    "unsupported"
                    if route is None
                    else f"{route['provider']}/{route['model']} ({route['state']})"
                )
            )
        planned = result.get("planned") or {}
        if planned.get("vision_timestamps"):
            lines.append(
                "Planned frames: "
                + ", ".join(f"{stamp:.1f}s" for stamp in planned["vision_timestamps"])
            )
        if planned.get("acoustic_samples"):
            lines.append(
                "Planned acoustics: "
                + ", ".join(
                    f"{start:.1f}-{end:.1f}s"
                    for start, end in planned["acoustic_samples"]
                )
            )
        for limitation in result.get("limitations") or []:
            lines.append(f"Limit: {limitation}")
        return "\n".join(lines)
    lines = [f"Media: {result['path']} ({result['kind']})"]
    window = result.get("window")
    if window:
        lines.append(
            f"Window: {window['start']:.1f}s to "
            f"{window['start'] + window['duration']:.1f}s of "
            f"{window['file_duration']:.1f}s"
        )
    routes = result.get("routes") or {}
    for name in ("stt", "vision", "acoustic"):
        route = routes.get(name)
        lines.append(
            f"{name}: "
            + (
                "unsupported"
                if route is None
                else f"{route['provider']}/{route['model']} ({route['state']})"
            )
        )
    if result.get("dialogue"):
        dialogue = result["dialogue"]
        text = dialogue.get("text")
        if text is None and dialogue.get("text_chars"):
            text = (
                f"[withheld: {dialogue['text_chars']} chars; "
                "use --release-derived after owner consent]"
            )
        lines.append(f"Dialogue ({dialogue['state']}): {text or '-'}")
    for observation in result.get("vision") or []:
        stamp = (
            ""
            if observation["timestamp"] is None
            else f"{observation['timestamp']:.1f}s "
        )
        lines.append(
            f"Vision {stamp}({observation['state']}): "
            f"{observation.get('description') or observation.get('error') or ('[withheld: ' + str(observation.get('description_chars', 0)) + ' chars]' if observation.get('description_chars') else '-')}"
        )
    for observation in result.get("acoustics") or []:
        lines.append(
            f"Acoustics {observation['start']:.1f}-{observation['end']:.1f}s "
            f"({observation['state']}): "
            f"{observation.get('description') or observation.get('error') or ('[withheld: ' + str(observation.get('description_chars', 0)) + ' chars]' if observation.get('description_chars') else '-')}"
        )
    for limitation in result.get("limitations") or []:
        lines.append(f"Limit: {limitation}")
    lines.append("Outcome: " + ("served" if result.get("ok") else "incomplete"))
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("path", type=Path, help="local audio, image or video file")
    parser.add_argument(
        "--intent",
        choices=media_intents.INTENTS,
        default="av",
        help="requested evidence (default: av)",
    )
    parser.add_argument("--start", type=float, help="window start in seconds")
    parser.add_argument(
        "--duration", type=float, dest="duration_s", help="window length in seconds"
    )
    parser.add_argument(
        "--vision-frames",
        type=int,
        default=media_intents.DEFAULT_VISION_FRAMES,
        help="sampled frames for the vision arm",
    )
    parser.add_argument(
        "--acoustic-samples",
        type=int,
        default=media_intents.DEFAULT_ACOUSTIC_SAMPLES,
        help="sampled acoustic windows",
    )
    parser.add_argument("--cache", type=Path, help="media qualification cache path")
    parser.add_argument(
        "--release-derived",
        action="store_true",
        help="include transcript and acoustic descriptions within the size budget (owner consent required)",
    )
    parser.add_argument("--json", action="store_true", help="print the bounded JSON")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the plan and route states without extraction or inference",
    )
    args = parser.parse_args(argv)
    if args.vision_frames < 1 or args.acoustic_samples < 1:
        parser.error("--vision-frames and --acoustic-samples must be at least 1")
    _logs_to_stderr()
    release_derived = (
        args.release_derived and os.environ.get("DOTFILES_MEDIA_RELEASE") == "1"
    )
    if args.release_derived and not release_derived:
        print(
            "inspect-media: --release-derived requires DOTFILES_MEDIA_RELEASE=1 "
            "(owner authorization)",
            file=sys.stderr,
        )
        return 2
    try:
        result = media_intents.inspect_media(
            args.path,
            intent=args.intent,
            start=args.start,
            duration_s=args.duration_s,
            vision_frames=args.vision_frames,
            acoustic_samples=args.acoustic_samples,
            cache_path=args.cache,
            dry_run=args.dry_run,
        )
    except media_intents.MediaIntentError as exc:
        if release_derived:
            print(f"inspect-media: {exc}", file=sys.stderr)
        else:
            print("inspect-media: invalid media request", file=sys.stderr)
        return 2
    except media_intents.MediaRuntimeError as exc:
        if release_derived:
            print(f"inspect-media: {exc}", file=sys.stderr)
        else:
            print("inspect-media: media inspection failed", file=sys.stderr)
        return 1
    result = _bounded(result, args.release_derived)
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(_text(result))
    if args.dry_run:
        return 0
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
