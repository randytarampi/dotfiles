"""Trusted producer artifact origin verification tests."""

import hashlib
import importlib
import io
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
        "name": f"{LANE}-formal-{RUN}-{ATTEMPT}",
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
        "policy_ref": REF,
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
    assert (
        context["artifact_file_sha256"]
        == hashlib.sha256(b'{"schema_version":1}').hexdigest()
    )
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


def test_helper_cli_writes_verified_context_and_attestation(tmp_path):
    import json

    lane = "woofdy"
    meta = {
        "head_sha": "a" * 40,
        "base_sha": "b" * 40,
        "diff_sha256": "d" * 64,
        "policy_sha": REF,
        "producer": lane,
        "method_id": "randy-review",
        "method_revision": 1,
        "prompt_sha256": "f" * 64,
    }
    archive = make_archive(
        lane=lane,
        extra={f"{lane}-formal-meta.json": json.dumps(meta).encode("utf-8")},
    )
    repo, run, jobs, artifact, archive, digest = fixture(archive=archive)
    metadata = tmp_path / "metadata"
    metadata.mkdir()
    for name, value in (
        ("repo.json", repo),
        ("run.json", run),
        ("jobs.json", jobs),
        ("artifact.json", artifact),
    ):
        (metadata / name).write_text(json.dumps(value), encoding="utf-8")
    (metadata / "archive.zip").write_bytes(archive)
    input_file = tmp_path / "input.json"
    input_file.write_text(
        json.dumps(
            {
                "repository": REPO,
                "lane": lane,
                "pr_number": PR,
                "policy_ref": REF,
                "producer_run_id": RUN,
                "producer_run_attempt": ATTEMPT,
                "artifact_id": ARTIFACT,
                "artifact_digest": digest,
            }
        ),
        encoding="utf-8",
    )
    context_file = tmp_path / "out" / "context.json"
    attestation_file = tmp_path / "out" / "attestation.json"
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    assert (
        origin.main(
            [
                "--input-file",
                str(input_file),
                "--metadata-dir",
                str(metadata),
                "--output-dir",
                str(out_dir),
                "--context-file",
                str(context_file),
                "--attestation-file",
                str(attestation_file),
            ]
        )
        == 0
    )
    context = json.loads(context_file.read_text())
    attestation = json.loads(attestation_file.read_text())
    assert context["artifact_digest"] == digest
    assert (
        context["artifact_file_sha256"]
        == hashlib.sha256(b'{"schema_version":1}').hexdigest()
    )
    assert attestation["artifact_id"] == ARTIFACT
    assert attestation["artifact_sha256"] == digest
    assert attestation["artifact_file_sha256"] == context["artifact_file_sha256"]
    assert attestation["head_sha"] == meta["head_sha"]
    assert attestation["policy_sha"] == REF
