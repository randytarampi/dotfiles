"""Extract and validate a typed Review Envelope artifact from model output."""

from __future__ import annotations

import json
from typing import Any

from review_envelope import EnvelopeError, parse_model_result


class FormalArtifactError(ValueError):
    """Model output is not a valid single typed formal review artifact."""


def extract_formal_result(raw: str | bytes) -> dict[str, Any]:
    """Accept one strict JSON object (optionally a single ```json fence)."""
    if isinstance(raw, bytes):
        try:
            text = raw.decode("utf-8")
        except UnicodeError as exc:
            raise FormalArtifactError("artifact is not valid UTF-8") from exc
    elif isinstance(raw, str):
        text = raw
    else:
        raise FormalArtifactError("artifact text is missing")
    body = text.strip()
    if body.startswith("```json") and body.endswith("```"):
        body = body[len("```json") : -3].strip()
    elif body.startswith("```") and body.endswith("```"):
        body = body[3:-3].strip()
    if not body.startswith("{") or not body.endswith("}"):
        raise FormalArtifactError(
            "model output must be exactly one JSON object with no prose"
        )
    try:
        parsed = json.loads(body)
    except (ValueError, UnicodeError) as exc:
        raise FormalArtifactError("model output is not valid JSON") from exc
    if not isinstance(parsed, dict):
        raise FormalArtifactError("model output must be a JSON object")
    try:
        return parse_model_result(json.dumps(parsed, ensure_ascii=False))
    except EnvelopeError as exc:
        raise FormalArtifactError(str(exc)) from exc


def serialize_formal_result(result: dict[str, Any]) -> str:
    return (
        json.dumps(result, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        + "\n"
    )
