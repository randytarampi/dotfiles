"""Review-specific owner completeness attestation validation.

Replaces a pre-artifact checkbox with an exact owner attestation bound to the
reviewed artifact, PR state, diff, policy, method/prompt provenance, producer
run/attempt and owner identity. The caller verifies owner identity through a
trusted API readback before calling this pure validator.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
EXPECTED_CONTEXT_KEYS = frozenset(
    {
        "repository",
        "repository_id",
        "pr_number",
        "head_sha",
        "base_sha",
        "diff_sha256",
        "artifact_sha256",
        "artifact_file_sha256",
        "artifact_id",
        "policy_sha",
        "method_id",
        "method_revision",
        "prompt_sha256",
        "producer_run_id",
        "producer_run_attempt",
        "owner_login",
        "owner_id",
    }
)
ATTESTATION_KEYS = frozenset(
    set(EXPECTED_CONTEXT_KEYS) | {"schema_version", "issued_at", "expires_at"}
)
MAX_ATTESTATION_TTL_SECONDS = 24 * 60 * 60


class AttestationError(ValueError):
    """Owner completeness attestation is malformed, stale or mismatched."""


def _int(value: object, field: str) -> int:
    if type(value) is not int or value <= 0:
        raise AttestationError(field + " must be a positive integer")
    return value


def _hex(value: object, pattern: re.Pattern[str], field: str) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise AttestationError(field + " has an invalid digest or revision")
    return value


def _text(value: object, field: str, *, limit: int = 300) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > limit
        or any(ord(char) < 32 and char not in "\r\n\t" for char in value)
    ):
        raise AttestationError(field + " is missing or invalid")
    return value


def _timestamp(value: object, field: str) -> datetime:
    if not isinstance(value, str):
        raise AttestationError(field + " is missing a timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise AttestationError(field + " timestamp must include an offset")
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError) as exc:
        raise AttestationError(field + " has an invalid timestamp") from exc


def _validate_attestation(
    attestation: object,
    expected: dict,
    now: datetime,
    *,
    require_current: bool,
) -> dict:
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise AttestationError("attestation validation requires an aware current time")
    if not isinstance(attestation, dict) or set(attestation) != ATTESTATION_KEYS:
        raise AttestationError("attestation has missing or unknown fields")
    if not isinstance(expected, dict) or set(expected) != EXPECTED_CONTEXT_KEYS:
        raise AttestationError(
            "trusted attestation context must contain the exact bound field set"
        )
    data = dict(attestation)
    if type(data.get("schema_version")) is not int or data["schema_version"] != 1:
        raise AttestationError("unsupported attestation schema version")
    _text(data["repository"], "repository")
    for key in (
        "repository_id",
        "pr_number",
        "artifact_id",
        "method_revision",
        "producer_run_id",
        "producer_run_attempt",
        "owner_id",
    ):
        _int(data[key], key)
    for key in ("head_sha", "base_sha", "policy_sha"):
        _hex(data[key], HEX40, key)
    for key in (
        "diff_sha256",
        "artifact_sha256",
        "artifact_file_sha256",
        "prompt_sha256",
    ):
        _hex(data[key], HEX64, key)
    for key in ("method_id", "owner_login"):
        _text(data[key], key)
    issued = _timestamp(data["issued_at"], "issued_at")
    expires = _timestamp(data["expires_at"], "expires_at")
    current = now.astimezone(timezone.utc)
    if issued > current:
        raise AttestationError("attestation was issued in the future")
    if expires <= issued:
        raise AttestationError("attestation expiry is not after issue time")
    if (expires - issued).total_seconds() > MAX_ATTESTATION_TTL_SECONDS:
        raise AttestationError("attestation expiry exceeds bounded lifetime")
    if require_current and current >= expires:
        raise AttestationError("attestation is expired")
    for key in EXPECTED_CONTEXT_KEYS:
        if data[key] != expected[key]:
            raise AttestationError("attestation does not match trusted " + key)
    return data


def validate_attestation(attestation: object, expected: dict, now: datetime) -> dict:
    """Validate an attestation for a fresh publication authorization."""
    return _validate_attestation(attestation, expected, now, require_current=True)


def validate_historical_attestation(
    attestation: object, expected: dict, now: datetime
) -> dict:
    """Validate an already-issued authorization as historical origin evidence.

    Historical proof may outlive its original authorization TTL; the canonical
    receipt still carries its own expiry and admission checks, while a proof
    that fails structural or trusted-context checks must not clear blockers.
    """
    return _validate_attestation(attestation, expected, now, require_current=False)
