"""Trusted receipt-origin adapter tests with mocked GitHub metadata."""

import hashlib
import importlib
import io
import json
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "scripts" / "lib") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts" / "lib"))

origin = importlib.import_module("review_receipt_origin")

HEAD = "a" * 40
BASE = "b" * 40
MERGE_BASE = "f" * 40
DIFF = "d" * 64
REVISION = "e" * 40
NOW = datetime(2026, 12, 30, 3, 0, tzinfo=timezone.utc)
SIGNER = {"login": "opencode-randytarampi-ca[bot]", "id": 347518997}
OWNER = {"login": "randytarampi", "id": 592216}
BODY = "## Scope and head\n\nReviewed.\n\n## Verified\n\nFixed.\n\n## Limits\n\nNone.\n"
REASON = "Blocker repaired and verified in exact fixture head"


def canonical_receipt():
    return {
        "schema_version": 1,
        "blocker_ids": [44],
        "reason": REASON,
        "evidence_sha256": "e" * 64,
        "review_id": 99,
        "review_state": "APPROVED",
        "review_commit_id": HEAD,
        "review_submitted_at": "2026-12-30T02:00:00Z",
        "review_body_sha256": hashlib.sha256(BODY.encode()).hexdigest(),
        "issued_at": "2026-12-30T02:01:00Z",
        "expires_at": "2026-12-31T02:01:00Z",
    }


def make_archive(entries):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        for name, content in entries:
            if isinstance(content, str):
                content = content.encode("utf-8")
            info = zipfile.ZipInfo(name)
            info.external_attr = 0o100644 << 16
            bundle.writestr(info, content)
    return buffer.getvalue()


class FakeAPI:
    def __init__(self, archive=None):
        self.archive = archive or make_archive(
            [("opencode-recovery-receipt.json", json.dumps(canonical_receipt()))]
        )
        self.artifact = {
            "id": 700,
            "name": "formal-review-receipts-800",
            "size_in_bytes": len(self.archive),
            "expired": False,
            "digest": "sha256:" + hashlib.sha256(self.archive).hexdigest(),
            "workflow_run": {
                "id": 800,
                "repository_id": 123,
                "head_sha": REVISION,
                "head_branch": "main",
            },
        }
        self.run = {
            "id": 800,
            "run_attempt": 1,
            "event": "workflow_dispatch",
            "path": ".github/workflows/formal-review-dispatch.yml",
            "head_sha": REVISION,
            "head_branch": "main",
            "repository": {"id": 123, "full_name": "randytarampi/dotfiles"},
            "actor": dict(OWNER),
            "triggering_actor": dict(OWNER),
        }
        self.jobs = [
            {
                "name": "formal_review / formal_publish",
                "conclusion": "success",
                "run_id": 800,
                "run_attempt": 1,
            }
        ]

    def get_artifact(self, repository, artifact_id):
        assert repository == "randytarampi/dotfiles"
        assert artifact_id == 700
        return dict(self.artifact)

    def get_workflow_run(self, repository, run_id):
        assert repository == "randytarampi/dotfiles"
        assert run_id == 800
        return dict(self.run)

    def get_workflow_jobs(self, repository, run_id, attempt):
        assert (repository, run_id, attempt) == ("randytarampi/dotfiles", 800, 1)
        return list(self.jobs)

    def download_artifact(self, repository, artifact_id, *, max_bytes):
        assert (repository, artifact_id) == ("randytarampi/dotfiles", 700)
        assert len(self.archive) <= max_bytes
        return bytes(self.archive)


def expected_context():
    return {
        "artifact_id": 700,
        "repository": "randytarampi/dotfiles",
        "repository_id": 123,
        "pr_number": 42,
        "base_sha": BASE,
        "head_sha": HEAD,
        "merge_base_sha": MERGE_BASE,
        "diff_sha256": DIFF,
        "owner_login": OWNER["login"],
        "owner_id": OWNER["id"],
        "rerun_actor_login": OWNER["login"],
        "rerun_actor_id": OWNER["id"],
        "workflow_path": ".github/workflows/formal-review-dispatch.yml",
        "workflow_revision": REVISION,
        "run_attempt": 1,
        "run_ref": "refs/heads/main",
        "publisher_job": "formal_review / formal_publish",
        "policy_version": "2026-12-28",
        "signer_login": SIGNER["login"],
        "signer_id": SIGNER["id"],
    }


def review():
    return {
        "id": 99,
        "user": dict(SIGNER),
        "state": "APPROVED",
        "body": BODY,
        "commit_id": HEAD,
        "submitted_at": "2026-12-30T02:00:00Z",
    }


def verify(api=None, **overrides):
    expected = expected_context()
    expected.update(overrides.pop("expected", {}))
    return origin.verify_receipt_origin(
        api or FakeAPI(),
        700,
        review=review(),
        blockers=[44],
        expected=expected,
        now=NOW,
    )


def test_valid_receipt_origin_returns_ledger_tuple():
    receipt, verification = verify()
    assert receipt == canonical_receipt()
    assert verification["artifact_id"] == 700
    assert verification["run_id"] == 800
    assert verification["run_attempt"] == 1
    assert verification["head_sha"] == HEAD
    assert verification["signer_id"] == SIGNER["id"]
    assert verification["owner_id"] == OWNER["id"]


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        (lambda a: a.artifact.update({"expired": True}), "expired"),
        (lambda a: a.artifact.update({"digest": ""}), "digest is missing"),
        (lambda a: a.artifact.update({"size_in_bytes": 999999}), "size mismatch"),
        (lambda a: a.artifact.update({"id": 701}), "artifact ID readback"),
        (
            lambda a: a.run.update({"path": ".github/workflows/app-review.yml"}),
            "workflow path mismatch",
        ),
        (lambda a: a.run.update({"head_sha": "0" * 40}), "workflow revision mismatch"),
        (lambda a: a.run.update({"head_branch": "dev"}), "run ref mismatch"),
        (lambda a: a.run.update({"event": "pull_request"}), "workflow_dispatch"),
        (
            lambda a: a.run["repository"].update({"id": 999}),
            "repository identity mismatch",
        ),
        (lambda a: a.run["actor"].update({"id": 1}), "owner or rerun actor mismatch"),
        (
            lambda a: a.run["triggering_actor"].update({"login": "other"}),
            "owner or rerun actor mismatch",
        ),
        (lambda a: a.jobs.clear(), "publisher job identity"),
        (
            lambda a: a.jobs[0].update({"conclusion": "failure"}),
            "publisher job identity",
        ),
        (lambda a: a.jobs.append(dict(a.jobs[0])), "publisher job identity"),
        (lambda a: a.run.update({"run_attempt": 2}), "run attempt mismatch"),
    ],
)
def test_origin_metadata_mismatches_fail_closed(mutation, message):
    api = FakeAPI()
    mutation(api)
    with pytest.raises(origin.ReceiptOriginError, match=message):
        verify(api)


def test_digest_and_unsafe_archives_fail_closed():
    api = FakeAPI()
    original = api.download_artifact
    api.download_artifact = lambda *args, **kwargs: original(*args, **kwargs) + b"x"
    with pytest.raises(origin.ReceiptOriginError, match="digest mismatch"):
        verify(api)

    traversal = FakeAPI(
        make_archive([("../escape.json", json.dumps(canonical_receipt()))])
    )
    with pytest.raises(origin.ReceiptOriginError, match="unsafe path"):
        verify(traversal)

    symlink = FakeAPI()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        info = zipfile.ZipInfo("opencode-recovery-receipt.json")
        info.external_attr = 0o120777 << 16
        bundle.writestr(info, json.dumps(canonical_receipt()))
    symlink.archive = buffer.getvalue()
    symlink.artifact["digest"] = "sha256:" + hashlib.sha256(symlink.archive).hexdigest()
    symlink.artifact["size_in_bytes"] = len(symlink.archive)
    with pytest.raises(origin.ReceiptOriginError, match="special file"):
        verify(symlink)


def test_receipt_binding_and_duplicate_receipts_fail_closed():
    api = FakeAPI()
    api.archive = make_archive(
        [
            ("a.json", json.dumps(canonical_receipt())),
            ("b.json", json.dumps(canonical_receipt())),
        ]
    )
    api.artifact["digest"] = "sha256:" + hashlib.sha256(api.archive).hexdigest()
    api.artifact["size_in_bytes"] = len(api.archive)
    with pytest.raises(origin.ReceiptOriginError, match="not uniquely match"):
        verify(api)

    tampered = canonical_receipt()
    tampered["review_body_sha256"] = "0" * 64
    api.archive = make_archive([("a.json", json.dumps(tampered))])
    api.artifact["digest"] = "sha256:" + hashlib.sha256(api.archive).hexdigest()
    api.artifact["size_in_bytes"] = len(api.archive)
    with pytest.raises(origin.ReceiptOriginError, match="not uniquely match"):
        verify(api)


PRODUCER_DIGEST = hashlib.sha256(b"producer-archive-fixture").hexdigest()
PROMPT = "c" * 64
POLICY = "d" * 40


def attestation():
    return {
        "schema_version": 1,
        "repository": "randytarampi/dotfiles",
        "repository_id": 123,
        "pr_number": 42,
        "head_sha": HEAD,
        "base_sha": BASE,
        "diff_sha256": DIFF,
        "artifact_sha256": PRODUCER_DIGEST,
        "artifact_file_sha256": "e" * 64,
        "artifact_id": 699,
        "policy_sha": POLICY,
        "method_id": "native-code-review",
        "method_revision": 1,
        "prompt_sha256": PROMPT,
        "producer_run_id": 799,
        "producer_run_attempt": 1,
        "owner_login": OWNER["login"],
        "owner_id": OWNER["id"],
        "issued_at": "2026-12-30T02:00:00Z",
        "expires_at": "2026-12-31T02:00:00Z",
    }


class DiscoveryAPI(FakeAPI):
    def __init__(self):
        archive = make_archive(
            [
                ("opencode-attestation.json", json.dumps(attestation())),
                (
                    "opencode-recovery-receipt.json",
                    json.dumps(canonical_receipt()),
                ),
            ]
        )
        super().__init__(archive)
        self.artifact.update(
            {
                "name": "formal-review-receipts-900-1-42-opencode",
                "workflow_run": {
                    "id": 800,
                    "repository_id": 123,
                    "head_sha": REVISION,
                    "head_branch": "main",
                },
            }
        )
        self.run.update({"path": ".github/workflows/formal-review-publish.yml"})
        self.jobs = [
            {
                "name": "formal_publish",
                "conclusion": "success",
                "run_id": 800,
                "run_attempt": 1,
            }
        ]
        self.producer_artifact = {
            "id": 699,
            "name": "opencode-formal-799-1",
            "size_in_bytes": 1234,
            "expired": False,
            "digest": "sha256:" + PRODUCER_DIGEST,
            "workflow_run": {
                "id": 799,
                "repository_id": 123,
                "head_sha": REVISION,
                "head_branch": "main",
            },
        }
        self.producer_run = {
            "id": 799,
            "run_attempt": 1,
            "event": "workflow_dispatch",
            "path": ".github/workflows/formal-review-dispatch.yml",
            "head_sha": REVISION,
            "head_branch": "main",
            "repository": {"id": 123, "full_name": "randytarampi/dotfiles"},
            "actor": dict(OWNER),
            "triggering_actor": dict(OWNER),
        }

    def list_artifacts(self, repository):
        assert repository == "randytarampi/dotfiles"
        return [dict(self.artifact), {"id": 5, "name": "unrelated"}]

    def get_artifact(self, repository, artifact_id):
        assert repository == "randytarampi/dotfiles"
        if artifact_id == 699:
            return dict(self.producer_artifact)
        return super().get_artifact(repository, artifact_id)

    def get_workflow_run(self, repository, run_id):
        if run_id == 799:
            assert repository == "randytarampi/dotfiles"
            return dict(self.producer_run)
        return super().get_workflow_run(repository, run_id)


def discover(api=None, **overrides):
    kwargs = {
        "repository": "randytarampi/dotfiles",
        "repository_id": 123,
        "pr_number": 42,
        "lane_id": "opencode",
        "signer_login": SIGNER["login"],
        "signer_id": SIGNER["id"],
        "method_id": "native-code-review",
        "method_revision": 1,
        "prompt_sha256": PROMPT,
        "policy_sha": POLICY,
        "policy_version": "2026-12-28",
        "owner_login": OWNER["login"],
        "owner_id": OWNER["id"],
        "reviews": [review()],
        "now": NOW,
    }
    kwargs.update(overrides)
    return origin.discover_verified_receipts(api or DiscoveryAPI(), **kwargs)


def test_discovery_returns_verified_historical_receipt():
    verified = discover()
    assert len(verified) == 1
    receipt, verification = verified[0]
    assert receipt == canonical_receipt()
    assert verification["artifact_id"] == 700
    assert (
        verification["workflow_path"] == ".github/workflows/formal-review-publish.yml"
    )


def test_discovery_ignores_tampered_policy_or_expired_proof_without_clearing():
    assert discover(policy_sha="0" * 40) == []
    api = DiscoveryAPI()
    api.artifact["expired"] = True
    assert discover(api) == []
    api = DiscoveryAPI()
    api.producer_artifact["digest"] = "sha256:" + "0" * 64
    assert discover(api) == []


def test_discovery_ignores_normal_diagnostic_archive_and_missing_receipt():
    api = DiscoveryAPI()
    api.archive = make_archive(
        [("opencode-attestation.json", json.dumps({"normal": True}))]
    )
    api.artifact["digest"] = "sha256:" + hashlib.sha256(api.archive).hexdigest()
    api.artifact["size_in_bytes"] = len(api.archive)
    assert discover(api) == []
    api = DiscoveryAPI()
    api.artifact["name"] = "formal-recovery-receipt-900-1-42-opencode"
    api.archive = make_archive([("opencode-result.json", json.dumps({"normal": True}))])
    api.artifact["digest"] = "sha256:" + hashlib.sha256(api.archive).hexdigest()
    api.artifact["size_in_bytes"] = len(api.archive)
    assert discover(api) == []


def test_discovery_accepts_recovery_named_archive_with_valid_receipt(tmp_path):
    api = DiscoveryAPI()
    api.artifact["name"] = "formal-recovery-receipt-900-1-42-opencode"
    api.archive = make_archive(
        [
            ("producer-attestation.json", json.dumps(attestation())),
            ("opencode-recovery-receipt.json", json.dumps(canonical_receipt())),
        ]
    )
    api.artifact["digest"] = "sha256:" + hashlib.sha256(api.archive).hexdigest()
    api.artifact["size_in_bytes"] = len(api.archive)
    verified = discover(api)
    assert len(verified) == 1


def test_historical_attestation_expiry_does_not_clear_expired_receipt():
    api = DiscoveryAPI()
    # Producer/attestation may age out historically; canonical receipt expiry
    # still gates clearing and expired proof remains non-clearing.
    late = datetime(2027, 1, 1, tzinfo=timezone.utc)
    assert discover(api, now=late) == []
    # With receipt still valid but attestation past original TTL, historical
    # origin verification can still clear through the receipt itself.
    receipt = canonical_receipt()
    receipt["expires_at"] = "2027-01-02T02:00:00Z"
    api.archive = make_archive(
        [
            (
                "producer-attestation.json",
                json.dumps(attestation()),
            ),
            (
                "opencode-recovery-receipt.json",
                json.dumps(receipt),
            ),
        ]
    )
    api.artifact["digest"] = "sha256:" + hashlib.sha256(api.archive).hexdigest()
    api.artifact["size_in_bytes"] = len(api.archive)
    # Original producer attestation has expired by `late`; history still
    # validates against trusted metadata rather than current wall-clock TTL.
    assert len(discover(api, now=late)) == 1


def test_discovery_dedupes_identical_recovery_receipt_across_artifacts():
    api = DiscoveryAPI()
    second = dict(api.artifact)
    second["id"] = 701
    api.list_artifacts = lambda repository: [dict(api.artifact), second]
    verified = discover(api)
    assert len(verified) == 1
    assert verified[0][0] == canonical_receipt()
    conflicted = DiscoveryAPI()
    second = dict(conflicted.artifact)
    second["id"] = 701
    bad = canonical_receipt()
    bad["reason"] = "Different reconciliation reason for same review"
    bad_archive = make_archive(
        [
            ("producer-attestation.json", json.dumps(attestation())),
            ("opencode-recovery-receipt.json", json.dumps(bad)),
        ]
    )
    second["digest"] = "sha256:" + hashlib.sha256(bad_archive).hexdigest()
    second["size_in_bytes"] = len(bad_archive)
    original_download = conflicted.download_artifact

    def download(repository, artifact_id, *, max_bytes):
        if artifact_id == 701:
            return bad_archive
        return original_download(repository, artifact_id, max_bytes=max_bytes)

    conflicted.download_artifact = download
    conflicted.list_artifacts = lambda repository: [
        dict(conflicted.artifact),
        second,
    ]
    original_get_artifact = conflicted.get_artifact

    def get_artifact(repository, artifact_id):
        if artifact_id == 701:
            return dict(second)
        return original_get_artifact(repository, artifact_id)

    conflicted.get_artifact = get_artifact
    with pytest.raises(origin.ReceiptOriginError, match="conflicting verified"):
        discover(conflicted)


def test_discovery_candidate_api_failures_and_malformed_ids_skip_without_clearing():
    api = DiscoveryAPI()

    def broken_get_artifact(repository, artifact_id):
        if artifact_id == 699:
            raise RuntimeError("HTTP 404 deleted producer artifact")
        return FakeAPI.get_artifact(api, repository, artifact_id)

    api.get_artifact = broken_get_artifact
    assert discover(api) == []

    malformed = DiscoveryAPI()
    bad = canonical_receipt()
    bad["review_id"] = [99]
    malformed.archive = make_archive(
        [
            ("producer-attestation.json", json.dumps(attestation())),
            ("opencode-recovery-receipt.json", json.dumps(bad)),
        ]
    )
    malformed.artifact["digest"] = (
        "sha256:" + hashlib.sha256(malformed.archive).hexdigest()
    )
    malformed.artifact["size_in_bytes"] = len(malformed.archive)
    assert discover(malformed) == []


def test_discovery_normal_and_expired_archives_do_not_trip_limit():
    api = DiscoveryAPI()
    api.archive = make_archive(
        [("opencode-attestation.json", json.dumps({"normal": True}))]
    )
    api.artifact["digest"] = "sha256:" + hashlib.sha256(api.archive).hexdigest()
    api.artifact["size_in_bytes"] = len(api.archive)
    entries = []
    for index in range(105):
        item = dict(api.artifact)
        item["id"] = 1000 + index
        item["name"] = f"formal-review-receipts-{900 + index}-1-42-opencode"
        entries.append(item)
    api.list_artifacts = lambda repository: entries
    assert discover(api) == []


class OrdinaryDiscoveryAPI(FakeAPI):
    def __init__(self):
        archive = make_archive(
            [
                (
                    "woofbot-recovery-attestation.json",
                    json.dumps(
                        {
                            "schema_version": 1,
                            "repository": "randytarampi/dotfiles",
                            "repository_id": 123,
                            "pr_number": 42,
                            "head_sha": HEAD,
                            "base_sha": BASE,
                            "diff_sha256": DIFF,
                            "owner_login": OWNER["login"],
                            "owner_id": OWNER["id"],
                            "signer_login": "woofbot-randytarampi-ca[bot]",
                            "signer_id": 353209076,
                            "issued_at": "2026-12-30T02:00:00Z",
                            "expires_at": "2026-12-31T02:00:00Z",
                        }
                    ),
                ),
                (
                    "woofbot-recovery-receipt.json",
                    json.dumps(canonical_receipt()),
                ),
            ]
        )
        super().__init__(archive)
        self.artifact.update(
            {
                "name": "woofbot-recovery-receipt-900-1-42-woofbot",
                "workflow_run": {
                    "id": 800,
                    "repository_id": 123,
                    "head_sha": REVISION,
                    "head_branch": "main",
                },
            }
        )
        self.run.update(
            {
                "path": ".github/workflows/app-review.yml",
                "actor": dict(OWNER),
                "triggering_actor": dict(OWNER),
            }
        )
        self.jobs = [
            {
                "name": "Submit Woofbot review",
                "conclusion": "success",
                "run_id": 800,
                "run_attempt": 1,
            }
        ]

    def get_repo(self, repository):
        assert repository == "randytarampi/dotfiles"
        return {"id": 123, "owner": dict(OWNER), "default_branch": "main"}

    def list_artifacts(self, repository):
        assert repository == "randytarampi/dotfiles"
        return [dict(self.artifact)]


def test_ordinary_discovery_returns_verified_recovery_receipt():
    api = OrdinaryDiscoveryAPI()
    ordinary_review = review()
    ordinary_review["user"] = {
        "login": "woofbot-randytarampi-ca[bot]",
        "id": 353209076,
    }
    verified = origin.discover_ordinary_verified_receipts(
        api,
        repository="randytarampi/dotfiles",
        pr_number=42,
        signer_login="woofbot-randytarampi-ca[bot]",
        signer_id=353209076,
        reviews=[ordinary_review],
        now=NOW,
    )
    assert len(verified) == 1
    receipt, verification = verified[0]
    assert receipt == canonical_receipt()
    assert verification["artifact_id"] == 700
    assert verification["workflow_path"] == ".github/workflows/app-review.yml"

    tampered = OrdinaryDiscoveryAPI()
    tampered.artifact["expired"] = True
    assert (
        origin.discover_ordinary_verified_receipts(
            tampered,
            repository="randytarampi/dotfiles",
            pr_number=42,
            signer_login="woofbot-randytarampi-ca[bot]",
            signer_id=353209076,
            reviews=[ordinary_review],
            now=NOW,
        )
        == []
    )


def test_ordinary_historical_attestation_expiry_does_not_block_valid_receipt():
    api = OrdinaryDiscoveryAPI()
    ordinary_review = review()
    ordinary_review["user"] = {
        "login": "woofbot-randytarampi-ca[bot]",
        "id": 353209076,
    }
    late = datetime(2027, 1, 1, tzinfo=timezone.utc)
    assert (
        origin.discover_ordinary_verified_receipts(
            api,
            repository="randytarampi/dotfiles",
            pr_number=42,
            signer_login="woofbot-randytarampi-ca[bot]",
            signer_id=353209076,
            reviews=[ordinary_review],
            now=late,
        )
        == []
    )
    receipt = canonical_receipt()
    receipt["expires_at"] = "2027-01-02T02:00:00Z"
    att = {
        "schema_version": 1,
        "repository": "randytarampi/dotfiles",
        "repository_id": 123,
        "pr_number": 42,
        "head_sha": HEAD,
        "base_sha": BASE,
        "diff_sha256": DIFF,
        "owner_login": OWNER["login"],
        "owner_id": OWNER["id"],
        "signer_login": "woofbot-randytarampi-ca[bot]",
        "signer_id": 353209076,
        "issued_at": "2026-12-30T02:00:00Z",
        "expires_at": "2026-12-31T02:00:00Z",
    }
    api.archive = make_archive(
        [
            ("woofbot-recovery-attestation.json", json.dumps(att)),
            ("woofbot-recovery-receipt.json", json.dumps(receipt)),
        ]
    )
    api.artifact["digest"] = "sha256:" + hashlib.sha256(api.archive).hexdigest()
    api.artifact["size_in_bytes"] = len(api.archive)
    assert (
        len(
            origin.discover_ordinary_verified_receipts(
                api,
                repository="randytarampi/dotfiles",
                pr_number=42,
                signer_login="woofbot-randytarampi-ca[bot]",
                signer_id=353209076,
                reviews=[ordinary_review],
                now=late,
            )
        )
        == 1
    )


def test_ordinary_candidate_failures_and_malformed_ids_skip_without_clearing():
    api = OrdinaryDiscoveryAPI()
    api.download_artifact = lambda *args, **kwargs: (_ for _ in ()).throw(
        RuntimeError("HTTP 410 artifact expired")
    )
    ordinary_review = review()
    ordinary_review["user"] = {
        "login": "woofbot-randytarampi-ca[bot]",
        "id": 353209076,
    }
    assert (
        origin.discover_ordinary_verified_receipts(
            api,
            repository="randytarampi/dotfiles",
            pr_number=42,
            signer_login="woofbot-randytarampi-ca[bot]",
            signer_id=353209076,
            reviews=[ordinary_review],
            now=NOW,
        )
        == []
    )
    malformed = OrdinaryDiscoveryAPI()
    bad = canonical_receipt()
    bad["review_id"] = [99]
    att = {
        "schema_version": 1,
        "repository": "randytarampi/dotfiles",
        "repository_id": 123,
        "pr_number": 42,
        "head_sha": HEAD,
        "base_sha": BASE,
        "diff_sha256": DIFF,
        "owner_login": OWNER["login"],
        "owner_id": OWNER["id"],
        "signer_login": "woofbot-randytarampi-ca[bot]",
        "signer_id": 353209076,
        "issued_at": "2026-12-30T02:00:00Z",
        "expires_at": "2026-12-31T02:00:00Z",
    }
    malformed.archive = make_archive(
        [
            ("woofbot-recovery-attestation.json", json.dumps(att)),
            ("woofbot-recovery-receipt.json", json.dumps(bad)),
        ]
    )
    malformed.artifact["digest"] = (
        "sha256:" + hashlib.sha256(malformed.archive).hexdigest()
    )
    malformed.artifact["size_in_bytes"] = len(malformed.archive)
    assert (
        origin.discover_ordinary_verified_receipts(
            malformed,
            repository="randytarampi/dotfiles",
            pr_number=42,
            signer_login="woofbot-randytarampi-ca[bot]",
            signer_id=353209076,
            reviews=[ordinary_review],
            now=NOW,
        )
        == []
    )


def test_discovery_recovery_receipt_inventory_limit_fails_closed():
    api = DiscoveryAPI()
    entries = []
    for index in range(102):
        item = dict(api.artifact)
        item["id"] = 1000 + index
        item["name"] = f"formal-recovery-receipt-{900 + index}-1-42-opencode"
        entries.append(item)
    api.list_artifacts = lambda repository: entries
    original_download = api.download_artifact
    api.download_artifact = lambda repository, artifact_id, *, max_bytes: (
        original_download(repository, 700, max_bytes=max_bytes)
    )
    with pytest.raises(
        origin.ReceiptOriginError, match="inventory exceeded safe bound"
    ):
        discover(api, max_artifacts=100)
