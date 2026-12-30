"""Trusted producer-artifact fetch and verification for formal publication.

The publication workflow invokes this helper before any publisher App token is
minted. It uses trusted GitHub API metadata for repository, producer run,
attempt, job, artifact digest/size/expiry and owner identities, downloads the
bounded archive, safe-extracts the exact lane artifact files, and emits the
trusted producer context consumed by formal_review_runner.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import stat
import subprocess  # nosec B404 - bounded artifact archive download only, no shell.
import sys
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
LANES = ("opencode", "gemini", "woofdy")
MAX_ARTIFACT_BYTES = 100_000_000
MAX_FILE_BYTES = 2_000_000
MAX_ARCHIVE_FILES = 16
ATTESTATION_TTL = timedelta(hours=1)


class ArtifactOriginError(ValueError):
    """Producer artifact or origin metadata cannot be trusted."""


def _positive_int(value: object, field: str) -> int:
    if type(value) is not int or value <= 0:
        raise ArtifactOriginError(field + " must be a positive integer")
    return value


def _expected_files(lane: str) -> dict[str, int]:
    return {
        f"{lane}-formal.json": MAX_FILE_BYTES,
        f"{lane}-formal-head.txt": 200,
        f"{lane}-formal-meta.json": 100_000,
    }


def verify_producer(
    *,
    repo: dict,
    run: dict,
    jobs: list[dict],
    artifact: dict,
    archive: bytes,
    repository: str,
    trusted_ref: str,
    lane: str,
    pr_number: int,
    producer_run_id: int,
    producer_run_attempt: int,
    artifact_id: int,
    artifact_digest: str,
    now: datetime,
) -> tuple[dict, bytes]:
    if lane not in LANES:
        raise ArtifactOriginError("unsupported formal lane")
    if not HEX40.fullmatch(trusted_ref):
        raise ArtifactOriginError("trusted policy revision is invalid")
    if not HEX64.fullmatch(artifact_digest):
        raise ArtifactOriginError("artifact digest is invalid")
    if type(pr_number) is not int or pr_number <= 0:
        raise ArtifactOriginError("PR number is invalid")
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ArtifactOriginError("artifact verification requires aware time")
    if not isinstance(repo, dict) or repo.get("full_name") != repository:
        raise ArtifactOriginError("repository readback identity mismatch")
    repo_id = _positive_int(repo.get("id"), "repository ID")
    owner = repo.get("owner") or {}
    owner_login = owner.get("login")
    owner_id = _positive_int(owner.get("id"), "repository owner ID")
    if not isinstance(owner_login, str) or not owner_login:
        raise ArtifactOriginError("repository owner login is invalid")
    if not isinstance(run, dict):
        raise ArtifactOriginError("producer run readback is invalid")
    if _positive_int(run.get("id"), "producer run ID") != producer_run_id:
        raise ArtifactOriginError("producer run ID mismatch")
    if (
        _positive_int(run.get("run_attempt"), "producer run attempt")
        != producer_run_attempt
    ):
        raise ArtifactOriginError("producer run attempt mismatch")
    if run.get("event") != "workflow_dispatch":
        raise ArtifactOriginError("producer run is not workflow_dispatch")
    if run.get("path") != ".github/workflows/formal-review-dispatch.yml":
        raise ArtifactOriginError("producer run workflow path mismatch")
    if run.get("status") != "completed" or run.get("conclusion") != "success":
        raise ArtifactOriginError("producer run did not complete successfully")
    if run.get("head_sha") != trusted_ref:
        raise ArtifactOriginError("producer run revision does not match trusted policy")
    if run.get("head_branch") != "main":
        raise ArtifactOriginError("producer run ref is not main")
    run_repo = run.get("repository") or {}
    if run_repo.get("id") != repo_id or run_repo.get("full_name") != repository:
        raise ArtifactOriginError("producer run repository mismatch")
    actor = run.get("actor") or {}
    triggering = run.get("triggering_actor") or {}
    if (
        actor.get("login") != owner_login
        or actor.get("id") != owner_id
        or triggering.get("login") != owner_login
        or triggering.get("id") != owner_id
    ):
        raise ArtifactOriginError("producer run owner or rerun actor mismatch")
    if not isinstance(jobs, list):
        raise ArtifactOriginError("producer job inventory is invalid")
    lane_jobs = [
        job
        for job in jobs
        if isinstance(job, dict)
        and isinstance(job.get("name"), str)
        and job["name"].split(" / ")[-1] == lane
    ]
    if len(lane_jobs) != 1:
        raise ArtifactOriginError("producer lane job is missing or ambiguous")
    lane_job = lane_jobs[0]
    if (
        lane_job.get("conclusion") != "success"
        or lane_job.get("run_id") != producer_run_id
        or lane_job.get("run_attempt") != producer_run_attempt
    ):
        raise ArtifactOriginError("producer lane job did not succeed at this attempt")
    if not isinstance(artifact, dict):
        raise ArtifactOriginError("artifact metadata readback is invalid")
    if _positive_int(artifact.get("id"), "artifact ID") != artifact_id:
        raise ArtifactOriginError("artifact ID mismatch")
    if artifact.get("name") != f"{lane}-formal-{producer_run_id}":
        raise ArtifactOriginError("artifact name does not match lane and producer run")
    if artifact.get("expired") is not False:
        raise ArtifactOriginError("producer artifact is expired")
    size = _positive_int(artifact.get("size_in_bytes"), "artifact size")
    if size > MAX_ARTIFACT_BYTES:
        raise ArtifactOriginError("producer artifact exceeds safe size bound")
    if artifact.get("digest") != "sha256:" + artifact_digest:
        raise ArtifactOriginError("producer artifact metadata digest mismatch")
    workflow_run = artifact.get("workflow_run") or {}
    if (
        workflow_run.get("id") != producer_run_id
        or workflow_run.get("repository_id") != repo_id
        or workflow_run.get("head_sha") != trusted_ref
        or workflow_run.get("head_branch") != "main"
    ):
        raise ArtifactOriginError("artifact workflow run metadata mismatch")
    if not isinstance(archive, bytes) or not archive:
        raise ArtifactOriginError("artifact archive is empty")
    if len(archive) != size:
        raise ArtifactOriginError("artifact archive size mismatch")
    if hashlib.sha256(archive).hexdigest() != artifact_digest:
        raise ArtifactOriginError("artifact archive digest mismatch")
    try:
        bundle = zipfile.ZipFile(io.BytesIO(archive))
    except (OSError, zipfile.BadZipFile) as exc:
        raise ArtifactOriginError("artifact archive is not a valid zip") from exc
    entries = bundle.infolist()
    expected = _expected_files(lane)
    if len(entries) != len(expected):
        raise ArtifactOriginError("artifact archive has unexpected file inventory")
    names = set()
    for entry in entries:
        name = entry.filename
        if (
            name in names
            or entry.is_dir()
            or name.startswith("/")
            or "\\" in name
            or any(part in ("", ".", "..") for part in name.split("/"))
            or name not in expected
        ):
            raise ArtifactOriginError(
                "artifact archive contains unsafe or unknown file"
            )
        names.add(name)
        mode = (entry.external_attr >> 16) & 0o170000
        if mode not in (0, stat.S_IFREG):
            raise ArtifactOriginError("artifact archive contains a special file")
        if entry.file_size <= 0 or entry.file_size > expected[name]:
            raise ArtifactOriginError("artifact file exceeds safe size bound")
        raw = bundle.read(entry)
        if len(raw) != entry.file_size:
            raise ArtifactOriginError("artifact file length mismatch")
    if names != set(expected):
        raise ArtifactOriginError("artifact archive file inventory incomplete")
    issued = now.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    expires = (
        (now.astimezone(timezone.utc) + ATTESTATION_TTL)
        .isoformat()
        .replace("+00:00", "Z")
    )
    context = {
        "repository": repository,
        "repository_id": repo_id,
        "pr_number": pr_number,
        "lane_id": lane,
        "policy_sha": trusted_ref,
        "producer_run_id": producer_run_id,
        "producer_run_attempt": producer_run_attempt,
        "artifact_id": artifact_id,
        "artifact_digest": artifact_digest,
        "owner_login": owner_login,
        "owner_id": owner_id,
        "attestation_issued_at": issued,
        "attestation_expires_at": expires,
    }
    return context, archive


def extract_verified_archive(archive: bytes, lane: str, output_dir: Path) -> None:
    expected = _expected_files(lane)
    output_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        for name in expected:
            raw = bundle.read(name)
            target = output_dir / name
            if target.parent != output_dir:
                raise ArtifactOriginError("artifact extraction path escaped output")
            target.write_bytes(raw)


def _gh_environment() -> dict[str, str]:
    env = {
        key: os.environ[key]
        for key in ("PATH", "HOME", "GH_CONFIG_DIR", "GH_HOST")
        if key in os.environ
    }
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        raise ArtifactOriginError("GH_TOKEN is required for artifact verification")
    env["GH_TOKEN"] = token
    return env


def _gh_api_json(path: str) -> object:
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        raise ArtifactOriginError("GH_TOKEN is required for artifact verification")
    request = urllib.request.Request(
        "https://api.github.com" + path,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": "Bearer " + token,
            "User-Agent": "dotfiles-formal-artifact-origin",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            if response.status != 200:
                raise ArtifactOriginError("GitHub API readback failed for " + path)
            payload = response.read(2_000_000)
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise ArtifactOriginError("GitHub API readback failed for " + path) from exc
    try:
        return json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ArtifactOriginError("GitHub API returned invalid JSON") from exc


def _gh_api_bytes(path: str) -> bytes:
    result = subprocess.run(  # nosec B603 B607 - fixed gh CLI argv only.
        ["gh", "api", path],
        capture_output=True,
        check=False,
        env=_gh_environment(),
    )
    if result.returncode != 0 or not result.stdout:
        raise ArtifactOriginError("GitHub artifact download failed")
    return result.stdout


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--lane", required=True, choices=LANES)
    parser.add_argument("--pr-number", required=True, type=int)
    parser.add_argument("--trusted-ref", required=True)
    parser.add_argument("--producer-run-id", required=True, type=int)
    parser.add_argument("--producer-run-attempt", required=True, type=int)
    parser.add_argument("--artifact-id", required=True, type=int)
    parser.add_argument("--artifact-digest", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--context-file", required=True)
    args = parser.parse_args(argv)
    try:
        repo = _gh_api_json(f"/repos/{args.repository}")
        run = _gh_api_json(
            f"/repos/{args.repository}/actions/runs/{args.producer_run_id}"
        )
        jobs = _gh_api_json(
            f"/repos/{args.repository}/actions/runs/{args.producer_run_id}/attempts/{args.producer_run_attempt}/jobs"
        )
        if isinstance(jobs, dict):
            jobs = jobs.get("jobs")
        artifact = _gh_api_json(
            f"/repos/{args.repository}/actions/artifacts/{args.artifact_id}"
        )
        context, archive = verify_producer(
            repo=repo,
            run=run,
            jobs=jobs,
            artifact=artifact,
            archive=_gh_api_bytes(
                f"/repos/{args.repository}/actions/artifacts/{args.artifact_id}/zip"
            ),
            repository=args.repository,
            trusted_ref=args.trusted_ref,
            lane=args.lane,
            pr_number=args.pr_number,
            producer_run_id=args.producer_run_id,
            producer_run_attempt=args.producer_run_attempt,
            artifact_id=args.artifact_id,
            artifact_digest=args.artifact_digest,
            now=datetime.now(timezone.utc),
        )
        extract_verified_archive(archive, args.lane, Path(args.output_dir))
        # Context contains only public repository/run/artifact identifiers.
        context_json = json.dumps(context, sort_keys=True, indent=2) + "\n"
        Path(args.context_file).write_text(context_json, encoding="utf-8")
        print("Verified producer artifact origin and wrote context")
        return 0
    except ArtifactOriginError as exc:
        print("formal artifact verification failed: " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
