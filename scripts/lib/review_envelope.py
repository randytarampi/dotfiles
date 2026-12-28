"""Strict, side-effect-free Review Envelope v1 admission policy.

Model output never chooses repository identity, App credentials or GitHub event.
The trusted adapter stamps the snapshot and observed execution status. Actual
publication must separately re-check head/base, complete diff and actor, then
use the existing App review changed-line anchor validator.
"""

from __future__ import annotations

import json
import re
from pathlib import PurePosixPath
from typing import Any

HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
MARKER = re.compile(
    r"<!--\s*(?:woofbot-(?:review|comment|supersedes)|agent-review)", re.I
)
MAX_INPUT_BYTES = 90_000
MAX_BODY_BYTES = 30_000
MAX_FINDINGS = 50
MAX_COMMENTS = 100
REQUIRED_CHECKS = frozenset({"ci/required", "security/required"})
REQUIRED_BODY_HEADINGS = ("## Scope and head", "## Verified", "## Limits")
RESULT_KEYS = frozenset(
    {
        "schema_version",
        "verdict",
        "facets",
        "findings",
        "coverage",
        "body",
        "comments",
        "limits",
    }
)
TRUSTED_KEYS = frozenset(
    {
        "repository",
        "pr_number",
        "head_sha",
        "base_sha",
        "current_head_sha",
        "current_base_sha",
        "policy_sha",
        "diff_sha256",
        "complete_inventory",
        "review_scope_complete",
        "protected_paths",
        "author_eligible",
        "lane_qualified",
        "ci_enforced",
        "early_code_approval",
        "decision_relevant_evidence_complete",
        "independent_completeness_verified",
        "required_checks",
    }
)
FINDING_KEYS = frozenset(
    {
        "id",
        "severity",
        "path",
        "line",
        "failure",
        "evidence",
        "correction",
        "verification",
    }
)


class EnvelopeError(ValueError):
    """Model output or the trusted snapshot cannot produce a review."""


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise EnvelopeError("duplicate JSON property")
        result[key] = value
    return result


def _constant(value: str) -> None:
    raise EnvelopeError("nonfinite JSON value: " + value)


def _text(value: object, field: str, *, minimum: int = 1, limit: int = 2000) -> str:
    if not isinstance(value, str):
        raise EnvelopeError(field + " must be a string")
    try:
        size = len(value.encode("utf-8"))
    except UnicodeError as exc:
        raise EnvelopeError(field + " contains invalid Unicode") from exc
    if size > limit or len(value.strip()) < minimum:
        raise EnvelopeError(field + " length is invalid")
    if any(ord(char) < 32 and char not in "\r\n\t" for char in value):
        raise EnvelopeError(field + " contains control characters")
    return value


def _path(value: object) -> str:
    path = _text(value, "finding path", limit=400)
    if (
        path.startswith("/")
        or "\\" in path
        or ".." in path.split("/")
        or path == "."
        or PurePosixPath(path).as_posix() != path
    ):
        raise EnvelopeError("finding path is not a canonical relative repository path")
    return path


def parse_model_result(raw: str) -> dict[str, Any]:
    if not isinstance(raw, str):
        raise EnvelopeError("model result is absent")
    try:
        size = len(raw.encode("utf-8"))
    except UnicodeError as exc:
        raise EnvelopeError("model result contains invalid Unicode") from exc
    if size > MAX_INPUT_BYTES:
        raise EnvelopeError("model result exceeds size limit")
    try:
        result = json.loads(
            raw,
            object_pairs_hook=_unique_pairs,
            parse_constant=_constant,
        )
    except (ValueError, UnicodeError) as exc:
        raise EnvelopeError("model result is not strict JSON") from exc
    if not isinstance(result, dict) or set(result) != RESULT_KEYS:
        raise EnvelopeError("model result has missing or untrusted fields")
    if type(result["schema_version"]) is not int or result["schema_version"] != 1:
        raise EnvelopeError("unsupported Review Envelope version")
    if result["verdict"] not in (
        "ready",
        "not_ready",
        "conditional",
        "inconclusive",
    ):
        raise EnvelopeError("unrecognized engineering verdict")

    facets = result["facets"]
    if (
        not isinstance(facets, list)
        or not facets
        or len(set(str(f) for f in facets)) != len(facets)
        or any(
            f not in ("engineering", "facilitation", "mentoring", "claims-audit")
            for f in facets
        )
    ):
        raise EnvelopeError("invalid review facets")

    coverage = result["coverage"]
    if not isinstance(coverage, dict) or set(coverage) != {"complete", "limits"}:
        raise EnvelopeError("coverage must declare completeness and limits")
    if type(coverage["complete"]) is not bool:
        raise EnvelopeError("coverage.complete must be Boolean")
    if coverage["complete"] and coverage["limits"]:
        raise EnvelopeError("complete coverage cannot declare coverage limits")
    coverage_limits = coverage["limits"]
    if not isinstance(coverage_limits, list) or len(coverage_limits) > 30:
        raise EnvelopeError("coverage limits are invalid")
    for item in coverage_limits:
        _text(item, "limit", limit=1000)
    # Top-level limits are structured disclosures. Free-text body/limit
    # contradictions still require independent interpretation; the typed
    # decision_relevant flag plus the adapter-owned snapshot flag are the
    # admission inputs, never a claim that schema proves semantics.
    limits = result["limits"]
    if not isinstance(limits, list) or len(limits) > 30:
        raise EnvelopeError("limits are invalid")
    for item in limits:
        if not isinstance(item, dict) or set(item) != {"text", "decision_relevant"}:
            raise EnvelopeError("limit must declare text and decision_relevant")
        _text(item["text"], "limit", limit=1000)
        if type(item["decision_relevant"]) is not bool:
            raise EnvelopeError("limit decision_relevant must be Boolean")

    body = _text(result["body"], "review body", minimum=30, limit=MAX_BODY_BYTES)
    if MARKER.search(body):
        raise EnvelopeError("model body contains a reserved publisher marker")
    if any(
        not re.search(r"^" + re.escape(header) + r"$", body, re.M)
        for header in REQUIRED_BODY_HEADINGS
    ):
        raise EnvelopeError("model body lacks mandatory evidence sections")

    findings = result["findings"]
    if not isinstance(findings, list) or len(findings) > MAX_FINDINGS:
        raise EnvelopeError("too many or invalid findings")
    ids: set[str] = set()
    for finding in findings:
        if not isinstance(finding, dict) or set(finding) != FINDING_KEYS:
            raise EnvelopeError("finding has missing or unknown properties")
        key = _text(finding["id"], "finding id", limit=100)
        if not re.fullmatch(r"[A-Za-z0-9._:-]+", key):
            raise EnvelopeError("finding ID must be stable and machine-readable")
        if key in ids:
            raise EnvelopeError("duplicate finding ID")
        ids.add(key)
        if finding["severity"] not in ("blocker", "advisory"):
            raise EnvelopeError("finding severity must be blocker or advisory")
        if finding["path"] is not None:
            _path(finding["path"])
        line = finding["line"]
        if line is not None and (type(line) is not int or line < 1):
            raise EnvelopeError("finding line is invalid")
        if finding["path"] is None and line is not None:
            raise EnvelopeError("finding line requires a path")
        for field in ("failure", "evidence", "correction", "verification"):
            _text(finding[field], "finding " + field, minimum=5, limit=2000)

    comments = result["comments"]
    if not isinstance(comments, list) or len(comments) > MAX_COMMENTS:
        raise EnvelopeError("invalid review comments")
    for comment in comments:
        if not isinstance(comment, dict) or not (
            {"path", "line", "side", "body"} <= set(comment)
        ):
            raise EnvelopeError("comment is missing an anchor")
        if set(comment) - {
            "path",
            "line",
            "side",
            "body",
            "start_line",
            "start_side",
        }:
            raise EnvelopeError("unknown changed-line comment field")
        _path(comment["path"])
        if type(comment["line"]) is not int or comment["line"] < 1:
            raise EnvelopeError("invalid review comment line")
        if comment["side"] not in ("LEFT", "RIGHT"):
            raise EnvelopeError("invalid review comment side")
        text = _text(comment["body"], "review comment", limit=8000)
        if MARKER.search(text):
            raise EnvelopeError("comment contains a reserved publisher marker")
        if "start_line" in comment:
            if type(comment["start_line"]) is not int or comment["start_line"] < 1:
                raise EnvelopeError("invalid review comment start line")
            if comment["start_line"] > comment["line"]:
                raise EnvelopeError("review comment start line exceeds line")
            if comment.get("start_side") not in ("LEFT", "RIGHT"):
                raise EnvelopeError("invalid review comment start side")
        elif "start_side" in comment:
            raise EnvelopeError("start_side requires start_line")
        # Diff-hunk and multiline-side verification is delegated to the
        # existing app-review-payload.py anchor validator.
    if result["verdict"] == "ready" and any(
        item["severity"] == "blocker" for item in findings
    ):
        raise EnvelopeError("ready verdict contradicts blocking findings")
    return result


def _snapshot(trusted: dict[str, Any]) -> None:
    if not isinstance(trusted, dict):
        raise EnvelopeError("trusted snapshot is missing")
    if set(trusted) != TRUSTED_KEYS:
        raise EnvelopeError("trusted snapshot has missing or unknown fields")
    if not re.fullmatch(
        r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", str(trusted.get("repository"))
    ):
        raise EnvelopeError("invalid trusted repository")
    if type(trusted.get("pr_number")) is not int or trusted["pr_number"] < 1:
        raise EnvelopeError("invalid trusted PR number")
    for key in (
        "head_sha",
        "base_sha",
        "current_head_sha",
        "current_base_sha",
        "policy_sha",
    ):
        if not isinstance(trusted.get(key), str) or not HEX40.fullmatch(trusted[key]):
            raise EnvelopeError("invalid trusted " + key)
    if not isinstance(trusted.get("diff_sha256"), str) or not HEX64.fullmatch(
        trusted["diff_sha256"]
    ):
        raise EnvelopeError("invalid trusted diff digest")
    for key in (
        "complete_inventory",
        "review_scope_complete",
        "protected_paths",
        "author_eligible",
        "lane_qualified",
        "ci_enforced",
        "early_code_approval",
        "decision_relevant_evidence_complete",
        "independent_completeness_verified",
    ):
        if type(trusted.get(key)) is not bool:
            raise EnvelopeError("invalid trusted Boolean " + key)
    checks = trusted.get("required_checks")
    if not isinstance(checks, dict) or not REQUIRED_CHECKS <= set(checks):
        raise EnvelopeError("trusted required checks are missing")
    if not all(isinstance(name, str) and name.strip() for name in checks):
        raise EnvelopeError("trusted required check names must be non-empty strings")
    if any(
        state not in ("success", "pending", "failure", "unknown")
        for state in checks.values()
    ):
        raise EnvelopeError("unknown trusted check state")


def admit(
    model_output: str | None,
    trusted: dict[str, Any],
    *,
    observed_status: str,
) -> dict[str, Any]:
    """Return a review proposal, never a GitHub App-authenticated publication.

    The caller, not the model, supplies observed_status and all trusted data.
    An event of NONE means no review may be published. COMMENT is non-voting.
    """
    _snapshot(trusted)
    if observed_status not in (
        "complete",
        "timeout",
        "quota",
        "skipped",
        "failed",
        "missing",
    ):
        raise EnvelopeError("unrecognized trusted execution status")
    if observed_status != "complete":
        return {"event": "NONE", "reason": observed_status, "result": None}

    result = parse_model_result(model_output)
    if (
        trusted["head_sha"] != trusted["current_head_sha"]
        or trusted["base_sha"] != trusted["current_base_sha"]
    ):
        return {"event": "NONE", "reason": "stale snapshot", "result": result}
    if (
        not trusted["complete_inventory"]
        or not trusted["review_scope_complete"]
        or not result["coverage"]["complete"]
    ):
        return {"event": "COMMENT", "reason": "partial review", "result": result}
    if not trusted["decision_relevant_evidence_complete"]:
        return {
            "event": "COMMENT",
            "reason": "decision-relevant evidence incomplete",
            "result": result,
        }
    # The adapter owns the independent completeness decision: it must resolve
    # free-text body/limit contradictions rather than trusting a model label.
    if not trusted["independent_completeness_verified"]:
        return {
            "event": "COMMENT",
            "reason": "independent completeness decision unresolved",
            "result": result,
        }
    if any(item["decision_relevant"] for item in result["limits"]):
        return {
            "event": "COMMENT",
            "reason": "decision-relevant limitation declared",
            "result": result,
        }
    if not trusted["lane_qualified"] or not trusted["author_eligible"]:
        return {"event": "COMMENT", "reason": "reviewer not eligible", "result": result}
    if "engineering" not in result["facets"]:
        return {"event": "COMMENT", "reason": "advisory-only facet", "result": result}

    blockers = [f for f in result["findings"] if f["severity"] == "blocker"]
    if result["verdict"] == "not_ready" and blockers:
        return {
            "event": "REQUEST_CHANGES",
            "reason": "material blockers",
            "result": result,
        }
    if result["verdict"] != "ready":
        return {
            "event": "COMMENT",
            "reason": "not a complete ready verdict",
            "result": result,
        }
    if trusted["protected_paths"]:
        return {
            "event": "COMMENT",
            "reason": "protected control plane",
            "result": result,
        }

    if not trusted["ci_enforced"]:
        return {
            "event": "COMMENT",
            "reason": "check enforcement unqualified",
            "result": result,
        }
    checks = set(trusted["required_checks"].values())
    if "failure" in checks or "unknown" in checks:
        return {
            "event": "COMMENT",
            "reason": "required checks failed or unknown",
            "result": result,
        }
    if "pending" in checks and not trusted["early_code_approval"]:
        return {
            "event": "COMMENT",
            "reason": "pending check policy unqualified",
            "result": result,
        }
    return {
        "event": "APPROVE",
        "reason": "qualified code-review ready",
        "result": result,
    }
