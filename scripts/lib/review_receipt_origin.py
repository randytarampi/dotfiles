"""Trusted origin verification for Woofbot recovery receipt artifacts.

The pure ledger in ``woofbot_review_guard`` validates receipt/review binding only
after a trusted adapter has fetched GitHub run, job and artifact metadata and
the archive bytes through the API. This module is that narrow adapter: it never
trusts artifact names, URLs, caller-provided verification JSON or receipt body
content for identity, and it fails closed on expired, ambiguous or malformed
proof. No network client lives here; callers pass a bounded API object.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import stat
import zipfile
from datetime import datetime

import review_attestation
import woofbot_review_guard as guard

MAX_ARCHIVE_BYTES = guard.MAX_ARTIFACT_BYTES
MAX_RECEIPT_FILES = 64
MAX_RECEIPT_FILE_BYTES = 64_000
MAX_UNCOMPRESSED_BYTES = 1_000_000
ARTIFACT_DIGEST = re.compile(r"^sha256:([0-9a-f]{64})$")
ALLOWED_WORKFLOW_PATHS = frozenset(
    {
        ".github/workflows/formal-review-dispatch.yml",
        ".github/workflows/formal-review-publish.yml",
        ".github/workflows/app-review.yml",
    }
)
RECEIPT_ARTIFACT_NAME = re.compile(
    r"^formal-review-receipts-[0-9]+-[0-9]+-([0-9]+)-([a-z0-9-]+)$"
)
FORMAL_RECOVERY_RECEIPT_ARTIFACT_NAME = re.compile(
    r"^formal-recovery-receipt-[0-9]+-[0-9]+-([0-9]+)-([a-z0-9-]+)$"
)
ORDINARY_RECEIPT_ARTIFACT_NAME = re.compile(
    r"^woofbot-recovery-receipt-[0-9]+-[0-9]+-([0-9]+)-woofbot$"
)
ORDINARY_ATTESTATION_KEYS = frozenset(
    {
        "schema_version",
        "repository",
        "repository_id",
        "pr_number",
        "head_sha",
        "base_sha",
        "diff_sha256",
        "owner_login",
        "owner_id",
        "signer_login",
        "signer_id",
        "issued_at",
        "expires_at",
    }
)
EXPECTED_KEYS = frozenset(
    {
        "artifact_id",
        "repository",
        "repository_id",
        "pr_number",
        "base_sha",
        "head_sha",
        "merge_base_sha",
        "diff_sha256",
        "owner_login",
        "owner_id",
        "rerun_actor_login",
        "rerun_actor_id",
        "workflow_path",
        "workflow_revision",
        "run_attempt",
        "run_ref",
        "publisher_job",
        "policy_version",
        "signer_login",
        "signer_id",
    }
)


class ReceiptOriginError(ValueError):
    """Receipt artifact origin or archive cannot be trusted."""


class _InventoryLimitError(ReceiptOriginError):
    """Discovery inventory exceeded its safe bound; never skip as candidate noise."""


def _positive_int(value: object, field: str) -> int:
    if type(value) is not int or value <= 0:
        raise ReceiptOriginError(field + " must be a positive integer")
    return value


def _sha40(value: object, field: str) -> str:
    if not isinstance(value, str) or not guard.HEX40.fullmatch(value):
        raise ReceiptOriginError(field + " must be a 40-hex revision")
    return value


def _sha64(value: object, field: str) -> str:
    if not isinstance(value, str) or not guard.HEX64.fullmatch(value):
        raise ReceiptOriginError(field + " must be a 64-hex digest")
    return value


def _text(value: object, field: str, *, limit: int = 300) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > limit
        or any(ord(char) < 32 and char not in "\r\n\t" for char in value)
    ):
        raise ReceiptOriginError(field + " is missing or invalid")
    return value


def validate_expected(expected: object) -> dict:
    if not isinstance(expected, dict) or set(expected) != EXPECTED_KEYS:
        raise ReceiptOriginError(
            "trusted receipt context has missing or unknown fields"
        )
    data = dict(expected)
    _positive_int(data["artifact_id"], "expected artifact ID")
    _text(data["repository"], "expected repository")
    for key in (
        "repository_id",
        "pr_number",
        "run_attempt",
        "owner_id",
        "rerun_actor_id",
        "signer_id",
    ):
        _positive_int(data[key], "expected " + key)
    for key in ("base_sha", "head_sha", "merge_base_sha", "workflow_revision"):
        _sha40(data[key], "expected " + key)
    _sha64(data["diff_sha256"], "expected diff digest")
    for key in (
        "owner_login",
        "rerun_actor_login",
        "workflow_path",
        "run_ref",
        "publisher_job",
        "policy_version",
        "signer_login",
    ):
        _text(data[key], "expected " + key)
    if (
        data["owner_login"] != data["rerun_actor_login"]
        or data["owner_id"] != data["rerun_actor_id"]
    ):
        raise ReceiptOriginError("trusted owner and rerun actor context diverged")
    if data["run_ref"] != "refs/heads/main":
        raise ReceiptOriginError("receipt origin run_ref must be refs/heads/main")
    if data["workflow_path"] not in ALLOWED_WORKFLOW_PATHS:
        raise ReceiptOriginError("receipt origin workflow path is not trusted")
    return data


def _safe_json_objects(archive: bytes) -> list[dict]:
    if not isinstance(archive, bytes) or not archive:
        raise ReceiptOriginError("artifact archive is empty")
    if len(archive) > MAX_ARCHIVE_BYTES:
        raise ReceiptOriginError("artifact archive exceeds safe size bound")
    try:
        bundle = zipfile.ZipFile(io.BytesIO(archive))
    except (OSError, zipfile.BadZipFile) as exc:
        raise ReceiptOriginError("artifact archive is not a valid zip") from exc
    entries = bundle.infolist()
    if len(entries) > MAX_RECEIPT_FILES:
        raise ReceiptOriginError("artifact archive has too many entries")
    total = 0
    objects: list[dict] = []
    for entry in entries:
        name = entry.filename
        if (
            entry.is_dir()
            or name.startswith("/")
            or "\\" in name
            or any(part in ("", ".", "..") for part in name.split("/"))
        ):
            raise ReceiptOriginError("artifact archive contains an unsafe path")
        mode = (entry.external_attr >> 16) & 0o170000
        if mode not in (0, stat.S_IFREG):
            raise ReceiptOriginError("artifact archive contains a special file")
        if not name.endswith(".json"):
            continue
        if entry.file_size <= 0 or entry.file_size > MAX_RECEIPT_FILE_BYTES:
            raise ReceiptOriginError("artifact receipt file size is invalid")
        total += entry.file_size
        if total > MAX_UNCOMPRESSED_BYTES:
            raise ReceiptOriginError("artifact archive uncompressed size exceeded")
        try:
            raw = bundle.read(entry)
        except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
            raise ReceiptOriginError("artifact receipt file cannot be read") from exc
        if len(raw) != entry.file_size:
            raise ReceiptOriginError("artifact receipt file length mismatch")
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
            raise ReceiptOriginError("artifact receipt JSON is invalid") from exc
        if isinstance(value, dict):
            objects.append(value)
    return objects


def _safe_receipts(archive: bytes) -> list[dict]:
    receipts = [
        value
        for value in _safe_json_objects(archive)
        if set(value) == guard.RECEIPT_KEYS
    ]
    if not receipts:
        raise ReceiptOriginError("artifact archive contains no canonical receipt")
    if len(receipts) > MAX_RECEIPT_FILES:
        raise ReceiptOriginError("artifact archive contains too many receipts")
    return receipts


def verify_receipt_origin(
    api: object,
    artifact_id: int,
    *,
    review: dict,
    blockers: list[int],
    expected: dict,
    now: datetime,
) -> tuple[dict, dict]:
    """Fetch trusted run/artifact metadata and archive, then return ledger tuple."""
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ReceiptOriginError("receipt origin verification requires aware time")
    context = validate_expected(expected)
    if context["artifact_id"] != artifact_id:
        raise ReceiptOriginError("artifact ID does not match trusted context")
    artifact = api.get_artifact(context["repository"], artifact_id)
    if not isinstance(artifact, dict):
        raise ReceiptOriginError("artifact metadata readback is invalid")
    if _positive_int(artifact.get("id"), "artifact ID") != artifact_id:
        raise ReceiptOriginError("artifact ID readback mismatch")
    _text(artifact.get("name"), "artifact name")
    size = _positive_int(artifact.get("size_in_bytes"), "artifact size")
    if size > MAX_ARCHIVE_BYTES:
        raise ReceiptOriginError("artifact exceeds safe size bound")
    if artifact.get("expired") is not False:
        raise ReceiptOriginError("artifact proof is expired")
    match = ARTIFACT_DIGEST.fullmatch(str(artifact.get("digest", "")))
    if not match:
        raise ReceiptOriginError("artifact archive digest is missing or invalid")
    expected_digest = match.group(1)
    run_meta = artifact.get("workflow_run")
    if not isinstance(run_meta, dict):
        raise ReceiptOriginError("artifact workflow run metadata is missing")
    run_id = _positive_int(run_meta.get("id"), "run ID")
    run = api.get_workflow_run(context["repository"], run_id)
    if not isinstance(run, dict):
        raise ReceiptOriginError("workflow run readback is invalid")
    attempt = _positive_int(run.get("run_attempt"), "run attempt")
    if attempt != context["run_attempt"]:
        raise ReceiptOriginError("workflow run attempt mismatch")
    if _positive_int(run.get("id"), "run ID") != run_id:
        raise ReceiptOriginError("workflow run ID readback mismatch")
    if run.get("event") != "workflow_dispatch":
        raise ReceiptOriginError("artifact run is not owner workflow_dispatch")
    if run.get("path") != context["workflow_path"]:
        raise ReceiptOriginError("artifact run workflow path mismatch")
    if run.get("head_sha") != context["workflow_revision"]:
        raise ReceiptOriginError("artifact run workflow revision mismatch")
    run_ref = "refs/heads/" + str(run.get("head_branch", ""))
    if run_ref != context["run_ref"]:
        raise ReceiptOriginError("artifact run ref mismatch")
    repository = run.get("repository")
    if (
        not isinstance(repository, dict)
        or repository.get("full_name") != context["repository"]
        or repository.get("id") != context["repository_id"]
    ):
        raise ReceiptOriginError("artifact run repository identity mismatch")
    if run_meta.get("repository_id") != context["repository_id"]:
        raise ReceiptOriginError("artifact workflow run repository ID mismatch")
    if run_meta.get("head_sha") != context["workflow_revision"]:
        raise ReceiptOriginError("artifact workflow run revision mismatch")
    actor = run.get("actor") or {}
    triggering = run.get("triggering_actor") or {}
    if (
        actor.get("login") != context["owner_login"]
        or actor.get("id") != context["owner_id"]
        or triggering.get("login") != context["rerun_actor_login"]
        or triggering.get("id") != context["rerun_actor_id"]
    ):
        raise ReceiptOriginError("artifact run owner or rerun actor mismatch")
    jobs = api.get_workflow_jobs(context["repository"], run_id, attempt)
    if not isinstance(jobs, list):
        raise ReceiptOriginError("workflow job inventory is invalid")
    matching_jobs = [
        job
        for job in jobs
        if isinstance(job, dict)
        and job.get("name") == context["publisher_job"]
        and job.get("conclusion") == "success"
        and job.get("run_id") == run_id
        and job.get("run_attempt") == attempt
    ]
    if len(matching_jobs) != 1:
        raise ReceiptOriginError("publisher job identity or success is not unique")
    archive = api.download_artifact(
        context["repository"], artifact_id, max_bytes=MAX_ARCHIVE_BYTES
    )
    if not isinstance(archive, bytes) or not archive:
        raise ReceiptOriginError("artifact archive download is empty")
    if hashlib.sha256(archive).hexdigest() != expected_digest:
        raise ReceiptOriginError("artifact archive digest mismatch")
    if len(archive) != size:
        raise ReceiptOriginError("artifact archive size mismatch")
    receipts = _safe_receipts(archive)
    verification = {
        "artifact_id": artifact_id,
        "artifact_name": artifact["name"],
        "artifact_digest": expected_digest,
        "artifact_size_in_bytes": size,
        "artifact_expired": False,
        "run_id": run_id,
        "run_attempt": attempt,
        "workflow_path": context["workflow_path"],
        "workflow_revision": context["workflow_revision"],
        "run_ref": context["run_ref"],
        "event": "workflow_dispatch",
        "repository": context["repository"],
        "repository_id": context["repository_id"],
        "pr_number": context["pr_number"],
        "base_sha": context["base_sha"],
        "head_sha": context["head_sha"],
        "merge_base_sha": context["merge_base_sha"],
        "diff_sha256": context["diff_sha256"],
        "owner_login": context["owner_login"],
        "owner_id": context["owner_id"],
        "rerun_actor_login": context["rerun_actor_login"],
        "rerun_actor_id": context["rerun_actor_id"],
        "publisher_job": context["publisher_job"],
        "policy_version": context["policy_version"],
        "signer_login": context["signer_login"],
        "signer_id": context["signer_id"],
    }
    matches: list[dict] = []
    for candidate in receipts:
        try:
            guard.validate_receipt(
                candidate,
                review=review,
                verification=verification,
                blockers=blockers,
                now=now,
            )
        except guard.ReviewGuardError:
            continue
        matches.append(candidate)
    if len(matches) != 1:
        raise ReceiptOriginError(
            "archive receipt does not uniquely match trusted origin"
        )
    return matches[0], verification


def discover_verified_receipts(
    api: object,
    *,
    repository: str,
    repository_id: int,
    pr_number: int,
    lane_id: str,
    signer_login: str,
    signer_id: int,
    method_id: str,
    method_revision: int,
    prompt_sha256: str,
    policy_sha: str,
    policy_version: str,
    owner_login: str,
    owner_id: int,
    reviews: list[dict],
    now: datetime,
    max_artifacts: int = 100,
) -> list[tuple[dict, dict]]:
    """Discover verified historical formal recovery receipts for a PR/lane.

    Recovery-named and legacy mixed archives are read for compatibility. An
    archive without canonical recovery receipts is ordinary publication
    diagnostics and never blocks later publication. Unverifiable, expired,
    malformed or old-policy historical proof never clears a blocker and is
    skipped rather than blocking explicit owner reconciliation; API/list
    failures still raise closed.
    """
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ReceiptOriginError("receipt discovery requires aware time")
    if not isinstance(reviews, list):
        raise ReceiptOriginError("review history is invalid")
    artifacts = api.list_artifacts(repository)
    if not isinstance(artifacts, list):
        raise ReceiptOriginError("artifact inventory is invalid")
    candidates = []
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            raise ReceiptOriginError("artifact inventory entry is invalid")
        if artifact.get("expired") is not False:
            continue
        name = artifact.get("name")
        if not isinstance(name, str):
            continue
        match = RECEIPT_ARTIFACT_NAME.fullmatch(name)
        if not match:
            match = FORMAL_RECOVERY_RECEIPT_ARTIFACT_NAME.fullmatch(name)
        if not match:
            continue
        if int(match.group(1)) != pr_number or match.group(2) != lane_id:
            continue
        candidates.append(artifact)
    review_by_id = {
        item.get("id"): item
        for item in reviews
        if isinstance(item, dict) and type(item.get("id")) is int
    }
    verified: list[tuple[dict, dict]] = []
    seen_receipts: dict[int, dict] = {}
    receipt_archive_count = 0
    for artifact in candidates:
        candidate_entries: list[tuple[dict, dict]] = []
        candidate_skipped = False
        try:
            artifact_id = _positive_int(artifact.get("id"), "artifact ID")
            if artifact.get("expired") is not False:
                continue
            digest_match = ARTIFACT_DIGEST.fullmatch(str(artifact.get("digest", "")))
            if not digest_match:
                raise ReceiptOriginError(
                    "receipt artifact digest is missing or invalid"
                )
            archive = api.download_artifact(
                repository, artifact_id, max_bytes=MAX_ARCHIVE_BYTES
            )
            if (
                not isinstance(archive, bytes)
                or hashlib.sha256(archive).hexdigest() != digest_match.group(1)
                or len(archive) != artifact.get("size_in_bytes")
            ):
                raise ReceiptOriginError("receipt artifact digest or size mismatch")
            objects = _safe_json_objects(archive)
            receipts = [item for item in objects if set(item) == guard.RECEIPT_KEYS]
            if not receipts:
                # Normal publication/diagnostic archives are not recovery
                # evidence; legacy archives remain readable and never clear.
                continue
            receipt_archive_count += 1
            if receipt_archive_count > max_artifacts:
                raise _InventoryLimitError(
                    "receipt artifact inventory exceeded safe bound"
                )
            if len(receipts) > MAX_RECEIPT_FILES:
                raise ReceiptOriginError("artifact archive contains too many receipts")
            attestations = [
                item
                for item in objects
                if set(item) == review_attestation.ATTESTATION_KEYS
            ]
            if len(attestations) != 1:
                raise ReceiptOriginError(
                    "receipt artifact does not contain exactly one producer attestation"
                )
            attestation = attestations[0]
            if not isinstance(attestation, dict):
                raise ReceiptOriginError("producer attestation is invalid")
            producer_id = _positive_int(
                attestation.get("artifact_id"), "producer artifact ID"
            )
            producer_run_id = _positive_int(
                attestation.get("producer_run_id"), "producer run ID"
            )
            producer_attempt = _positive_int(
                attestation.get("producer_run_attempt"), "producer run attempt"
            )
            producer_artifact = api.get_artifact(repository, producer_id)
            if (
                not isinstance(producer_artifact, dict)
                or producer_artifact.get("id") != producer_id
                or producer_artifact.get("expired") is not False
                or producer_artifact.get("name")
                != f"{lane_id}-formal-{producer_run_id}-{producer_attempt}"
            ):
                raise ReceiptOriginError("producer artifact metadata is invalid")
            producer_digest_match = ARTIFACT_DIGEST.fullmatch(
                str(producer_artifact.get("digest", ""))
            )
            if not producer_digest_match:
                raise ReceiptOriginError(
                    "producer artifact digest is missing or invalid"
                )
            producer_run_meta = producer_artifact.get("workflow_run")
            if (
                not isinstance(producer_run_meta, dict)
                or producer_run_meta.get("id") != producer_run_id
            ):
                raise ReceiptOriginError("producer artifact workflow run mismatch")
            producer_run = api.get_workflow_run(repository, producer_run_id)
            if (
                not isinstance(producer_run, dict)
                or producer_run.get("run_attempt") != producer_attempt
                or producer_run.get("event") != "workflow_dispatch"
                or producer_run.get("path")
                != ".github/workflows/formal-review-dispatch.yml"
            ):
                raise ReceiptOriginError("producer workflow run metadata mismatch")
            expected_attestation = {
                "repository": repository,
                "repository_id": repository_id,
                "pr_number": pr_number,
                "head_sha": attestation.get("head_sha"),
                "base_sha": attestation.get("base_sha"),
                "diff_sha256": attestation.get("diff_sha256"),
                "artifact_sha256": producer_digest_match.group(1),
                "artifact_file_sha256": attestation.get("artifact_file_sha256"),
                "artifact_id": producer_id,
                "policy_sha": policy_sha,
                "method_id": method_id,
                "method_revision": method_revision,
                "prompt_sha256": prompt_sha256,
                "producer_run_id": producer_run_id,
                "producer_run_attempt": producer_attempt,
                "owner_login": owner_login,
                "owner_id": owner_id,
            }
            try:
                review_attestation.validate_historical_attestation(
                    attestation, expected_attestation, now
                )
            except review_attestation.AttestationError as exc:
                raise ReceiptOriginError(
                    "historical producer attestation does not match trusted context: "
                    + str(exc)
                ) from exc
            run_meta = artifact.get("workflow_run")
            if not isinstance(run_meta, dict):
                raise ReceiptOriginError(
                    "receipt artifact workflow run metadata is missing"
                )
            run_id = _positive_int(run_meta.get("id"), "run ID")
            run = api.get_workflow_run(repository, run_id)
            if not isinstance(run, dict):
                raise ReceiptOriginError("receipt workflow run readback is invalid")
            workflow_revision = _sha40(run.get("head_sha"), "receipt workflow revision")
            attempt = _positive_int(run.get("run_attempt"), "run attempt")
            for receipt in receipts:
                receipt_id = receipt.get("review_id")
                if type(receipt_id) is not int or receipt_id <= 0:
                    continue
                review = review_by_id.get(receipt_id)
                if not isinstance(review, dict):
                    continue
                expected = {
                    "artifact_id": artifact_id,
                    "repository": repository,
                    "repository_id": repository_id,
                    "pr_number": pr_number,
                    "base_sha": attestation["base_sha"],
                    "head_sha": attestation["head_sha"],
                    "merge_base_sha": attestation["base_sha"],
                    "diff_sha256": attestation["diff_sha256"],
                    "owner_login": owner_login,
                    "owner_id": owner_id,
                    "rerun_actor_login": owner_login,
                    "rerun_actor_id": owner_id,
                    "workflow_path": ".github/workflows/formal-review-publish.yml",
                    "workflow_revision": workflow_revision,
                    "run_attempt": attempt,
                    "run_ref": "refs/heads/main",
                    "publisher_job": "formal_publish",
                    "policy_version": policy_version,
                    "signer_login": signer_login,
                    "signer_id": signer_id,
                }
                candidate_entries.append(
                    verify_receipt_origin(
                        api,
                        artifact_id,
                        review=review,
                        blockers=receipt["blocker_ids"],
                        expected=expected,
                        now=now,
                    )
                )
        except _InventoryLimitError:
            raise
        except Exception:
            # Candidate-only unavailable/malformed/expired proof never clears;
            # inventory/list failures above remain fail-closed.
            candidate_skipped = True
        if candidate_skipped:
            continue
        for candidate_entry in candidate_entries:
            receipt_id = candidate_entry[0].get("review_id")
            if receipt_id in seen_receipts:
                if seen_receipts[receipt_id] != candidate_entry[0]:
                    raise ReceiptOriginError(
                        "conflicting verified receipts for the same review"
                    )
                continue
            seen_receipts[receipt_id] = candidate_entry[0]
            verified.append(candidate_entry)
    return verified


def _parse_ts(value: object, field: str) -> datetime:
    if not isinstance(value, str):
        raise ReceiptOriginError(field + " is missing")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ReceiptOriginError(field + " must include an offset")
        return parsed.astimezone(datetime.now().astimezone().tzinfo)
    except (ValueError, OverflowError) as exc:
        raise ReceiptOriginError(field + " is invalid") from exc


def discover_ordinary_verified_receipts(
    api: object,
    *,
    repository: str,
    pr_number: int,
    signer_login: str,
    signer_id: int,
    reviews: list[dict],
    now: datetime,
    max_artifacts: int = 100,
) -> list[tuple[dict, dict]]:
    """Discover verified ordinary Woofbot recovery receipts for a PR.

    Historical proof that is expired, malformed or otherwise unverifiable is
    skipped (never clearing a blocker) so fresh explicit owner reconciliation
    remains reachable; API/list failures still raise closed.
    """
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ReceiptOriginError("ordinary receipt discovery requires aware time")
    repo = api.get_repo(repository)
    if not isinstance(repo, dict):
        raise ReceiptOriginError("repository readback is invalid")
    repository_id = repo.get("id")
    owner = repo.get("owner") or {}
    owner_login = owner.get("login")
    owner_id = owner.get("id")
    if (
        type(repository_id) is not int
        or repository_id <= 0
        or not isinstance(owner_login, str)
        or type(owner_id) is not int
        or owner_id <= 0
    ):
        raise ReceiptOriginError("repository owner identity is invalid")
    artifacts = api.list_artifacts(repository)
    if not isinstance(artifacts, list):
        raise ReceiptOriginError("artifact inventory is invalid")
    candidates = []
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            raise ReceiptOriginError("artifact inventory entry is invalid")
        if artifact.get("expired") is not False:
            continue
        name = artifact.get("name")
        if isinstance(name, str) and ORDINARY_RECEIPT_ARTIFACT_NAME.fullmatch(name):
            if int(name.rsplit("-", 2)[1]) == pr_number:
                candidates.append(artifact)
    review_by_id = {
        item.get("id"): item
        for item in reviews
        if isinstance(item, dict) and type(item.get("id")) is int
    }
    verified: list[tuple[dict, dict]] = []
    seen: dict[int, dict] = {}
    receipt_archive_count = 0
    for artifact in candidates:
        candidate_entries: list[tuple[dict, dict]] = []
        candidate_skipped = False
        try:
            artifact_id = _positive_int(artifact.get("id"), "artifact ID")
            if artifact.get("expired") is not False:
                continue
            digest_match = ARTIFACT_DIGEST.fullmatch(str(artifact.get("digest", "")))
            if not digest_match:
                raise ReceiptOriginError(
                    "ordinary receipt digest is missing or invalid"
                )
            archive = api.download_artifact(
                repository, artifact_id, max_bytes=MAX_ARCHIVE_BYTES
            )
            if (
                not isinstance(archive, bytes)
                or hashlib.sha256(archive).hexdigest() != digest_match.group(1)
                or len(archive) != artifact.get("size_in_bytes")
            ):
                raise ReceiptOriginError(
                    "ordinary receipt archive digest or size mismatch"
                )
            objects = _safe_json_objects(archive)
            receipts = [item for item in objects if set(item) == guard.RECEIPT_KEYS]
            if not receipts:
                continue
            receipt_archive_count += 1
            if receipt_archive_count > max_artifacts:
                raise _InventoryLimitError(
                    "ordinary receipt inventory exceeded safe bound"
                )
            attestations = [
                item for item in objects if set(item) == ORDINARY_ATTESTATION_KEYS
            ]
            if len(attestations) != 1:
                raise ReceiptOriginError(
                    "ordinary receipt archive lacks one recovery attestation"
                )
            att = attestations[0]
            if att.get("schema_version") != 1:
                raise ReceiptOriginError(
                    "ordinary recovery attestation schema is invalid"
                )
            if (
                att.get("repository") != repository
                or att.get("repository_id") != repository_id
                or att.get("pr_number") != pr_number
                or att.get("owner_login") != owner_login
                or att.get("owner_id") != owner_id
                or att.get("signer_login") != signer_login
                or att.get("signer_id") != signer_id
            ):
                raise ReceiptOriginError(
                    "ordinary recovery attestation context mismatch"
                )
            issued = _parse_ts(att.get("issued_at"), "issued_at")
            expires = _parse_ts(att.get("expires_at"), "expires_at")
            if expires <= issued or (expires - issued).total_seconds() > 86400:
                raise ReceiptOriginError(
                    "ordinary recovery attestation expiry is invalid"
                )
            if issued > now:
                raise ReceiptOriginError(
                    "ordinary recovery attestation is from the future"
                )
            run_meta = artifact.get("workflow_run")
            if not isinstance(run_meta, dict):
                raise ReceiptOriginError("ordinary receipt workflow run is missing")
            run_id = _positive_int(run_meta.get("id"), "run ID")
            run = api.get_workflow_run(repository, run_id)
            if not isinstance(run, dict):
                raise ReceiptOriginError("ordinary workflow run readback is invalid")
            workflow_revision = _sha40(run.get("head_sha"), "workflow revision")
            attempt = _positive_int(run.get("run_attempt"), "run attempt")
            for receipt in receipts:
                receipt_id = receipt.get("review_id")
                if type(receipt_id) is not int or receipt_id <= 0:
                    continue
                review = review_by_id.get(receipt_id)
                if not isinstance(review, dict):
                    continue
                expected = {
                    "artifact_id": artifact_id,
                    "repository": repository,
                    "repository_id": repository_id,
                    "pr_number": pr_number,
                    "base_sha": att.get("base_sha"),
                    "head_sha": att.get("head_sha"),
                    "merge_base_sha": att.get("base_sha"),
                    "diff_sha256": att.get("diff_sha256"),
                    "owner_login": owner_login,
                    "owner_id": owner_id,
                    "rerun_actor_login": owner_login,
                    "rerun_actor_id": owner_id,
                    "workflow_path": ".github/workflows/app-review.yml",
                    "workflow_revision": workflow_revision,
                    "run_attempt": attempt,
                    "run_ref": "refs/heads/main",
                    "publisher_job": "Submit Woofbot review",
                    "policy_version": "owner-authority",
                    "signer_login": signer_login,
                    "signer_id": signer_id,
                }
                candidate_entries.append(
                    verify_receipt_origin(
                        api,
                        artifact_id,
                        review=review,
                        blockers=receipt["blocker_ids"],
                        expected=expected,
                        now=now,
                    )
                )
        except _InventoryLimitError:
            raise
        except Exception:
            # Candidate-only unavailable/malformed/expired proof never clears;
            # inventory/list failures above remain fail-closed.
            candidate_skipped = True
        if candidate_skipped:
            continue
        for entry in candidate_entries:
            rid = entry[0].get("review_id")
            if rid in seen:
                if seen[rid] != entry[0]:
                    raise ReceiptOriginError("conflicting ordinary receipts for review")
                continue
            seen[rid] = entry[0]
            verified.append(entry)
    return verified
