"""Trusted producer artifact origin verification tests."""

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

origin = importlib.import_module("formal_review_artifact_origin")

NOW = datetime(2026, 12, 30, 3, 0, tzinfo=timezone.utc)
REPO = "randytarampi/dotfiles"
LANE = "woofdy"
PR = 42
RUN = 900
ATTEMPT = 1
ARTIFACT = 700
REF = "c" * 40
PRODUCER = 592216


def make_archive(lane=LANE, extra=None, bad_name=None):
    files = {
        f"{lane}-formal.json": b'{"schema_version":1}',
        f"{lane}-formal-head.txt": b"a" * 40 + b"\n",
        f"{lane}-formal-meta.json": b"{}",
    }
    if extra:
        files.update(extra)
    if bad_name:
        files[bad_name] = b"x"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        for name, content in files.items():
            info = zipfile.ZipInfo(name if not bad_name else bad_name)
            info.external_attr = 0o100644 << 16
            bundle.writestr(info, content)
    return buffer.getvalue()


def fixture(archive=None):
    archive = archive or make_archive()
    digest = hashlib.sha256(archive).hexdigest()
    repo = {
        "id": 123,
        "full_name": REPO,
        "owner": {"login": "randytarampi", "id": PRODUCER},
    }
    run = {
        "id": RUN,
        "run_attempt": ATTEMPT,
        "event": "workflow_dispatch",
        "path": ".github/workflows/formal-review-dispatch.yml",
        "status": "completed",
        "conclusion": "success",
        "head_sha": REF,
        "head_branch": "main",
        "repository": {"id": 123, "full_name": REPO},
        "actor": {"login": "randytarampi", "id": PRODUCER},
        "triggering_actor": {"login": "randytarampi", "id": PRODUCER},
    }
    jobs = [
        {
            "name": f"formal_review / {LANE}",
            "conclusion": "success",
            "run_id": RUN,
            "run_attempt": ATTEMPT,
        }
    ]
    artifact = {
        "id": ARTIFACT,
        "name": f"{LANE}-formal-{RUN}",
        "expired": False,
        "size_in_bytes": len(archive),
        "digest": "sha256:" + digest,
        "workflow_run": {
            "id": RUN,
            "repository_id": 123,
            "head_sha": REF,
            "head_branch": "main",
        },
    }
    return repo, run, jobs, artifact, archive, digest


def verify(**overrides):
    repo, run, jobs, artifact, archive, digest = fixture()
    values = {
        "repo": repo,
        "run": run,
        "jobs": jobs,
        "artifact": artifact,
        "archive": archive,
        "repository": REPO,
        "trusted_ref": REF,
        "lane": LANE,
        "pr_number": PR,
        "producer_run_id": RUN,
        "producer_run_attempt": ATTEMPT,
        "artifact_id": ARTIFACT,
        "artifact_digest": digest,
        "now": NOW,
    }
    values.update(overrides)
    return origin.verify_producer(**values)


def test_valid_producer_artifact_returns_bound_context_and_safely_extracts(tmp_path):
    context, archive = verify()
    assert context["artifact_digest"] == hashlib.sha256(archive).hexdigest()
    assert context["lane_id"] == LANE
    assert context["owner_id"] == PRODUCER
    assert context["producer_run_attempt"] == ATTEMPT
    origin.extract_verified_archive(archive, LANE, tmp_path)
    assert (tmp_path / f"{LANE}-formal.json").read_bytes() == b'{"schema_version":1}'


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (
            lambda r, run, j, a, ar, d: run.update(
                {"path": ".github/workflows/app-review.yml"}
            ),
            "workflow path mismatch",
        ),
        (
            lambda r, run, j, a, ar, d: run.update({"head_sha": "0" * 40}),
            "revision does not match",
        ),
        (
            lambda r, run, j, a, ar, d: run.update({"run_attempt": 2}),
            "attempt mismatch",
        ),
        (
            lambda r, run, j, a, ar, d: run.update({"event": "pull_request"}),
            "not workflow_dispatch",
        ),
        (
            lambda r, run, j, a, ar, d: run.update({"conclusion": "failure"}),
            "did not complete successfully",
        ),
        (
            lambda r, run, j, a, ar, d: run.update({"head_branch": "dev"}),
            "ref is not main",
        ),
        (
            lambda r, run, j, a, ar, d: run["repository"].update({"id": 99}),
            "repository mismatch",
        ),
        (
            lambda r, run, j, a, ar, d: run["actor"].update({"id": 1}),
            "owner or rerun actor mismatch",
        ),
        (lambda r, run, j, a, ar, d: j.clear(), "lane job is missing"),
        (
            lambda r, run, j, a, ar, d: j[0].update({"conclusion": "failure"}),
            "lane job did not succeed",
        ),
        (
            lambda r, run, j, a, ar, d: a.update({"name": "opencode-formal-900"}),
            "artifact name",
        ),
        (lambda r, run, j, a, ar, d: a.update({"expired": True}), "expired"),
        (
            lambda r, run, j, a, ar, d: a.update({"digest": "sha256:" + "0" * 64}),
            "metadata digest mismatch",
        ),
        (
            lambda r, run, j, a, ar, d: a["workflow_run"].update({"repository_id": 99}),
            "workflow run metadata mismatch",
        ),
    ],
)
def test_producer_origin_mismatches_fail_closed(change, message):
    repo, run, jobs, artifact, archive, digest = fixture()
    change(repo, run, jobs, artifact, archive, digest)
    with pytest.raises(origin.ArtifactOriginError, match=message):
        verify(
            repo=repo,
            run=run,
            jobs=jobs,
            artifact=artifact,
            archive=archive,
            artifact_digest=digest,
        )


def test_archive_safety_and_digest_mismatches_fail_closed():
    repo, run, jobs, artifact, archive, digest = fixture()
    corrupt = bytearray(archive)
    corrupt[-1] ^= 1
    with pytest.raises(origin.ArtifactOriginError, match="archive digest mismatch"):
        verify(
            repo=repo,
            run=run,
            jobs=jobs,
            artifact=artifact,
            archive=bytes(corrupt),
            artifact_digest=digest,
        )
    for archive_bytes in (
        make_archive(extra={"../escape.json": b"x"}),
        make_archive(bad_name="../escape.json"),
    ):
        bad_digest = hashlib.sha256(archive_bytes).hexdigest()
        bad_artifact = dict(artifact)
        bad_artifact["size_in_bytes"] = len(archive_bytes)
        bad_artifact["digest"] = "sha256:" + bad_digest
        with pytest.raises(
            origin.ArtifactOriginError, match="archive has|unsafe or unknown"
        ):
            verify(
                repo=repo,
                run=run,
                jobs=jobs,
                artifact=bad_artifact,
                archive=archive_bytes,
                artifact_digest=bad_digest,
            )
