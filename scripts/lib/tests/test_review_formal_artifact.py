"""Typed formal Review Envelope artifact extraction tests."""

import importlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "scripts" / "lib") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts" / "lib"))

artifact = importlib.import_module("review_formal_artifact")


def result(**overrides):
    data = {
        "schema_version": 1,
        "verdict": "ready",
        "facets": ["engineering"],
        "findings": [],
        "coverage": {"complete": True, "limits": []},
        "body": (
            "## Scope and head\n\nReviewed exact diff.\n\n"
            "## Verified\n\nNo blocker.\n\n## Limits\n\nNone."
        ),
        "comments": [],
        "limits": [],
    }
    data.update(overrides)
    return data


def test_extracts_strict_json_and_single_fence():
    raw = json.dumps(result())
    parsed = artifact.extract_formal_result(raw)
    assert parsed == result()
    fenced = "```json\n" + raw + "\n```"
    assert artifact.extract_formal_result(fenced) == result()
    assert artifact.serialize_formal_result(parsed).startswith("{")


def test_rejects_prose_fences_and_invalid_envelope():
    with pytest.raises(artifact.FormalArtifactError, match="exactly one JSON"):
        artifact.extract_formal_result("Here is the review: " + json.dumps(result()))
    with pytest.raises(artifact.FormalArtifactError, match="exactly one JSON"):
        artifact.extract_formal_result("```\nnot json\n```")
    with pytest.raises(artifact.FormalArtifactError):
        artifact.extract_formal_result(json.dumps(result(schema_version=2)))
    with pytest.raises(artifact.FormalArtifactError):
        artifact.extract_formal_result(json.dumps(result(verdict="approve")))
    with pytest.raises(artifact.FormalArtifactError, match="UTF-8"):
        artifact.extract_formal_result(b"\xff\xfe")
    with pytest.raises(artifact.FormalArtifactError, match="missing"):
        artifact.extract_formal_result(None)


def test_duplicate_json_keys_are_rejected_before_normalization():
    raw = json.dumps(result())
    duplicated = raw[:-1] + ', "verdict": "not_ready"}'
    with pytest.raises(artifact.FormalArtifactError, match="not strict JSON"):
        artifact.extract_formal_result(duplicated)
