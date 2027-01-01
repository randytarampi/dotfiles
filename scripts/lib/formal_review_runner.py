"""Connected trusted formal-review publisher driver.

Runs inside a trusted GitHub Actions publisher job after the reviewer job
uploaded a typed Review Envelope artifact. It re-reads exact PR/files/diff/
checks/reviews with the lane's downscoped App token, derives the trusted
snapshot, calls the pure publication/publisher contracts, writes durable intent
before any POST, reads back exact publication and reconciles ambiguous POSTs.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import review_attestation
import review_publication as publication
import review_receipt_origin
import review_rules_readback
import review_stack
import woofbot_review_guard as guard
import review_publisher as publisher
from review_envelope import REQUIRED_CHECKS
from review_formal_artifact import extract_formal_result, serialize_formal_result

HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
LINK_NEXT = re.compile(r'<([^>]+)>;\s*rel="next"')
INTENT_MARKER = re.compile(
    r"<!--\s*formal-review-intent:v1\s+lane=([a-z0-9-]+)\s+key=([0-9a-f]{64})\s+head=([0-9a-f]{40})\s+base=([0-9a-f]{40})\s+run=([A-Za-z0-9._:-]+)\s*-->"
)
MAX_PAGES = 40
EXPECTED_CHECK_APP_ID = 15368


class GitHubAPIError(RuntimeError):
    """GitHub REST readback/publication failed or returned untrusted data."""


def _load_payload_module():
    path = Path(__file__).resolve().parents[1] / "app-review-payload.py"
    spec = importlib.util.spec_from_file_location("app_review_payload_trusted", path)
    if spec is None or spec.loader is None:
        raise GitHubAPIError("cannot load trusted payload validator")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(
            req.full_url, code, "redirects are not allowed", headers, fp
        )


class GitHubClient:
    """Minimal GitHub REST client with complete bounded pagination checks."""

    def __init__(
        self,
        token: str,
        api_url: str = "https://api.github.com",
        timeout: int = 30,
    ) -> None:
        if not isinstance(token, str) or not token.strip():
            raise GitHubAPIError("missing GitHub token")
        self._token = token
        self._api = api_url.rstrip("/")
        self._api_parts = urlsplit(self._api)
        if self._api_parts.scheme != "https" or not self._api_parts.netloc:
            raise GitHubAPIError("API origin must be HTTPS")
        self._timeout = timeout
        self._opener = urllib.request.build_opener(_NoRedirect())

    def _validated_url(self, url: str) -> str:
        if url.startswith("http"):
            parts = urlsplit(url)
            if (
                parts.scheme != self._api_parts.scheme
                or parts.netloc != self._api_parts.netloc
                or not parts.path.startswith("/")
            ):
                raise GitHubAPIError("untrusted API URL destination")
            return url
        if not url.startswith("/") or url.startswith("//"):
            raise GitHubAPIError("untrusted API path")
        return self._api + url

    def _request(
        self,
        method: str,
        url: str,
        *,
        body: object | None = None,
        accept: str = "application/vnd.github+json",
    ) -> tuple[int, dict[str, str], bytes]:
        target = self._validated_url(url)
        data = None
        headers = {
            "Authorization": "Bearer " + self._token,
            "Accept": accept,
            "User-Agent": "dotfiles-formal-review-publisher",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            target, data=data, headers=headers, method=method
        )
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                return (
                    response.status,
                    dict(response.headers.items()),
                    response.read(),
                )
        except urllib.error.HTTPError as exc:
            raise GitHubAPIError(
                f"GitHub API {method} {url} returned HTTP {exc.code}"
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise GitHubAPIError(f"GitHub API {method} {url} failed") from exc

    def _json(self, method: str, url: str, body: object | None = None) -> Any:
        status, _headers, raw = self._request(method, url, body=body)
        if status != 200 and not (method == "POST" and status == 201):
            raise GitHubAPIError(f"unexpected GitHub status {status}")
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise GitHubAPIError("GitHub returned non-JSON") from exc

    def _paginated(self, url: str, *, wrapper: str | None = None) -> list[dict]:
        items: list[dict] = []
        target = url
        seen: set[str] = set()
        for _page in range(MAX_PAGES):
            if target in seen:
                raise GitHubAPIError("GitHub pagination loop")
            seen.add(target)
            status, headers, raw = self._request("GET", target)
            if status != 200:
                raise GitHubAPIError(f"unexpected GitHub page status {status}")
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except (UnicodeError, json.JSONDecodeError) as exc:
                raise GitHubAPIError("GitHub returned non-JSON page") from exc
            page = (
                parsed.get(wrapper) if wrapper and isinstance(parsed, dict) else parsed
            )
            if not isinstance(page, list) or not all(
                isinstance(item, dict) for item in page
            ):
                raise GitHubAPIError("GitHub page shape is invalid")
            items.extend(page)
            link = next(
                (value for key, value in headers.items() if key.lower() == "link"),
                "",
            )
            match = LINK_NEXT.search(link)
            if not match:
                return items
            target = self._validated_url(match.group(1))
            next_parts = urlsplit(target)
            if (
                next_parts.netloc != self._api_parts.netloc
                or not next_parts.path.startswith("/repos/")
            ):
                raise GitHubAPIError(
                    "pagination next link is outside the repository API"
                )
        raise GitHubAPIError("GitHub pagination exceeded safe limit")

    def get_bot_user(self, slug: str) -> dict:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", slug):
            raise GitHubAPIError("bot slug is invalid")
        return self._json("GET", "/users/" + quote(slug + "[bot]", safe=""))

    def get_user(self, login: str) -> dict:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", login):
            raise GitHubAPIError("user login is invalid")
        return self._json("GET", "/users/" + quote(login, safe=""))

    def get_repo(self, repository: str) -> dict:
        return self._json("GET", "/repos/" + repository)

    def get_pull(self, repository: str, pr_number: int) -> dict:
        return self._json("GET", f"/repos/{repository}/pulls/{pr_number}")

    def list_open_pulls(self, repository: str) -> list[dict]:
        return self._paginated(f"/repos/{repository}/pulls?state=open&per_page=100")

    def get_files(self, repository: str, pr_number: int) -> list[dict]:
        return self._paginated(
            f"/repos/{repository}/pulls/{pr_number}/files?per_page=100"
        )

    def get_reviews(self, repository: str, pr_number: int) -> list[dict]:
        return self._paginated(
            f"/repos/{repository}/pulls/{pr_number}/reviews?per_page=100"
        )

    def get_issue_comments(self, repository: str, pr_number: int) -> list[dict]:
        return self._paginated(
            f"/repos/{repository}/issues/{pr_number}/comments?per_page=100"
        )

    def post_issue_comment(self, repository: str, pr_number: int, body: str) -> dict:
        return self._json(
            "POST",
            f"/repos/{repository}/issues/{pr_number}/comments",
            body={"body": body},
        )

    def get_check_runs(self, repository: str, ref: str) -> list[dict]:
        return self._paginated(
            f"/repos/{repository}/commits/{ref}/check-runs?per_page=100&filter=latest",
            wrapper="check_runs",
        )

    def list_rulesets(self, repository: str) -> list[dict]:
        return self._json("GET", f"/repos/{repository}/rulesets?per_page=100")

    def get_ruleset(self, repository: str, ruleset_id: int) -> dict:
        return self._json("GET", f"/repos/{repository}/rulesets/{ruleset_id}")

    def get_branch_rules(self, repository: str, branch: str) -> list[dict]:
        return self._paginated(
            f"/repos/{repository}/rules/branches/{quote(branch, safe='')}?per_page=100"
        )

    def list_artifacts(self, repository: str) -> list[dict]:
        items: list[dict] = []
        for page in range(1, MAX_PAGES + 1):
            status, _headers, raw = self._request(
                "GET",
                f"/repos/{repository}/actions/artifacts?per_page=100&page={page}",
            )
            if status != 200:
                raise GitHubAPIError(f"unexpected GitHub page status {status}")
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except (UnicodeError, json.JSONDecodeError) as exc:
                raise GitHubAPIError("GitHub returned non-JSON page") from exc
            page_items = parsed.get("artifacts") if isinstance(parsed, dict) else None
            if not isinstance(page_items, list) or not all(
                isinstance(item, dict) for item in page_items
            ):
                raise GitHubAPIError("GitHub page shape is invalid")
            items.extend(page_items)
            if len(page_items) < 100:
                return items
        raise GitHubAPIError("GitHub pagination exceeded safe limit")

    def get_artifact(self, repository: str, artifact_id: int) -> dict:
        return self._json("GET", f"/repos/{repository}/actions/artifacts/{artifact_id}")

    def get_workflow_run(self, repository: str, run_id: int) -> dict:
        return self._json("GET", f"/repos/{repository}/actions/runs/{run_id}")

    def get_workflow_jobs(
        self, repository: str, run_id: int, attempt: int
    ) -> list[dict]:
        return self._paginated(
            f"/repos/{repository}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100",
            wrapper="jobs",
        )

    def download_artifact(
        self, repository: str, artifact_id: int, *, max_bytes: int
    ) -> bytes:
        target = self._validated_url(
            f"/repos/{repository}/actions/artifacts/{artifact_id}/zip"
        )
        request = urllib.request.Request(
            target,
            headers={
                "Authorization": "Bearer " + self._token,
                "Accept": "application/vnd.github+json",
                "User-Agent": "dotfiles-formal-review-publisher",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            method="GET",
        )
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                raw = response.read(max_bytes + 1)
                status = response.status
        except urllib.error.HTTPError as exc:
            if exc.code != 302:
                raise GitHubAPIError(
                    f"GitHub API artifact download returned HTTP {exc.code}"
                ) from exc
            location = exc.headers.get("Location", "")
            parts = urlsplit(location)
            if not (
                parts.scheme == "https"
                and re.fullmatch(
                    r"productionresultssa[0-9]+\.blob\.core\.windows\.net",
                    parts.netloc or "",
                )
            ):
                raise GitHubAPIError(
                    "artifact download redirect destination is untrusted"
                ) from exc
            redirect_request = urllib.request.Request(
                location,
                headers={"User-Agent": "dotfiles-formal-review-publisher"},
                method="GET",
            )
            try:
                with self._opener.open(
                    redirect_request, timeout=self._timeout
                ) as response:
                    raw = response.read(max_bytes + 1)
                    status = response.status
            except (urllib.error.URLError, TimeoutError, OSError) as exc2:
                raise GitHubAPIError("GitHub artifact download failed") from exc2
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise GitHubAPIError("GitHub artifact download failed") from exc
        if status != 200:
            raise GitHubAPIError(f"unexpected artifact download status {status}")
        if len(raw) > max_bytes:
            raise GitHubAPIError("artifact archive exceeds safe size bound")
        return raw

    def get_diff(self, repository: str, pr_number: int) -> bytes:
        status, _headers, raw = self._request(
            "GET",
            f"/repos/{repository}/pulls/{pr_number}",
            accept="application/vnd.github.v3.diff",
        )
        if status != 200:
            raise GitHubAPIError(f"unexpected diff status {status}")
        return raw

    def post_review(self, repository: str, pr_number: int, payload: dict) -> dict:
        return self._json(
            "POST", f"/repos/{repository}/pulls/{pr_number}/reviews", body=payload
        )


def _write_receipt(receipt_dir: Path, lane_id: str, payload: dict) -> Path:
    receipt_dir.mkdir(parents=True, exist_ok=True)
    target = receipt_dir / (lane_id + "-receipt.json")
    target.write_text(
        json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return target


def _check_map(check_runs: list[dict]) -> tuple[dict[str, str], bool]:
    by_name: dict[str, list[dict]] = {}
    for run in check_runs:
        name = run.get("name")
        if isinstance(name, str):
            by_name.setdefault(name, []).append(run)
    result: dict[str, str] = {}
    enforced = True
    for required in sorted(REQUIRED_CHECKS):
        matches = by_name.get(required, [])
        if len(matches) != 1:
            result[required] = "unknown"
            enforced = False
            continue
        run = matches[0]
        if not isinstance(run, dict):
            result[required] = "unknown"
            enforced = False
            continue
        app = run.get("app")
        app_id = app.get("id") if isinstance(app, dict) else None
        if app_id != EXPECTED_CHECK_APP_ID:
            result[required] = "unknown"
            enforced = False
            continue
        status = run.get("status")
        conclusion = run.get("conclusion")
        if status == "completed" and conclusion == "success":
            result[required] = "success"
        elif status == "completed":
            result[required] = "failure"
        elif status in ("queued", "in_progress", "waiting", "requested", "pending"):
            result[required] = "pending"
        else:
            result[required] = "unknown"
    return result, enforced


RECOVERY_KEYS = frozenset(
    {
        "owner_login",
        "blocker_ids",
        "reason",
        "evidence_sha256",
        "artifact_sha256",
    }
)


def _validate_recovery_authorization(
    recovery: dict,
    *,
    api: Any,
    repo: dict,
    lane: dict,
    repository: str,
    pr_number: int,
    head_sha: str,
    base_sha: str,
    diff_sha256: str,
    artifact_sha256: str,
    policy_sha: str,
    signer: dict,
    trigger_authorized: bool,
) -> tuple[dict, dict]:
    if not trigger_authorized:
        raise GitHubAPIError("owner recovery requires an authorized trigger")
    if not isinstance(recovery, dict) or set(recovery) != RECOVERY_KEYS:
        raise GitHubAPIError(
            "owner recovery authorization has missing or unknown fields"
        )
    owner_login = recovery.get("owner_login")
    if not isinstance(owner_login, str) or not owner_login:
        raise GitHubAPIError("owner recovery login is invalid")
    owner = api.get_user(owner_login)
    if not isinstance(owner, dict) or owner.get("login") != owner_login:
        raise GitHubAPIError("owner recovery identity readback is invalid")
    owner_id = owner.get("id")
    if type(owner_id) is not int or owner_id <= 0:
        raise GitHubAPIError("owner recovery numeric identity is invalid")
    repo_owner = repo.get("owner") or {}
    if repo_owner.get("login") != owner_login or repo_owner.get("id") != owner_id:
        raise GitHubAPIError("owner recovery actor is not the repository owner")
    if recovery["artifact_sha256"] != artifact_sha256:
        raise GitHubAPIError(
            "owner recovery authorization does not bind the review artifact"
        )
    expected = {
        "repository": repository,
        "pr_number": pr_number,
        "head_sha": head_sha,
        "base_sha": base_sha,
        "diff_sha256": diff_sha256,
        "policy_sha": policy_sha,
        "method_id": lane["method"]["id"],
        "method_revision": lane["method"]["revision"],
        "signer_login": signer["login"],
        "signer_id": signer["id"],
        "owner_login": owner_login,
        "owner_id": owner_id,
    }
    authorization = {
        **expected,
        "artifact_sha256": artifact_sha256,
        "blocker_ids": recovery["blocker_ids"],
        "reason": recovery["reason"],
        "evidence_sha256": recovery["evidence_sha256"],
    }
    reconciliation = {
        "blocker_ids": recovery["blocker_ids"],
        "reason": recovery["reason"],
        "evidence_sha256": recovery["evidence_sha256"],
    }
    return authorization, reconciliation


def publish_lane(
    registry: dict,
    *,
    lane_id: str,
    artifact_path: Path,
    artifact_head_file: Path,
    artifact_meta_file: Path,
    pr_number: int,
    repository: str,
    policy_sha: str,
    observed_slug: str,
    trigger_authorized: bool,
    producer_context: dict,
    receipt_dir: Path,
    api: Any,
    now: datetime,
    mode: str = "publish",
    intent_file: Path | None = None,
    prior_intent_dir: Path | None = None,
    run_id: str = "local",
    recovery: dict | None = None,
    attestation: dict | None = None,
    rules_api: Any | None = None,
    receipt_api: Any | None = None,
) -> dict:
    if not HEX40.fullmatch(policy_sha):
        raise GitHubAPIError("trusted policy SHA is invalid")
    rules_client = rules_api if rules_api is not None else api
    lane = publication.lane_for(registry, lane_id)
    if observed_slug != lane["app"]["slug"]:
        raise GitHubAPIError("minted App slug does not match registry lane")
    raw = artifact_path.read_text(encoding="utf-8")
    result = extract_formal_result(raw)
    artifact_head = artifact_head_file.read_text(encoding="utf-8").strip()
    if not HEX40.fullmatch(artifact_head):
        raise GitHubAPIError("artifact head is invalid")
    try:
        meta = json.loads(artifact_meta_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise GitHubAPIError("artifact metadata is missing or invalid") from exc
    required_meta = {
        "head_sha",
        "base_sha",
        "diff_sha256",
        "policy_sha",
        "producer",
        "method_id",
        "method_revision",
        "prompt_sha256",
    }
    if not isinstance(meta, dict) or set(meta) != required_meta:
        raise GitHubAPIError("artifact metadata shape is invalid")
    if (
        not isinstance(meta.get("head_sha"), str)
        or not HEX40.fullmatch(meta["head_sha"])
        or not isinstance(meta.get("base_sha"), str)
        or not HEX40.fullmatch(meta["base_sha"])
        or not isinstance(meta.get("diff_sha256"), str)
        or not HEX64.fullmatch(meta["diff_sha256"])
        or not isinstance(meta.get("policy_sha"), str)
        or not HEX40.fullmatch(meta["policy_sha"])
        or not isinstance(meta.get("prompt_sha256"), str)
        or not HEX64.fullmatch(meta["prompt_sha256"])
        or not isinstance(meta.get("producer"), str)
        or not isinstance(meta.get("method_id"), str)
        or type(meta.get("method_revision")) is not int
    ):
        raise GitHubAPIError("artifact metadata binding is invalid")
    if meta["head_sha"] != artifact_head:
        raise GitHubAPIError("artifact metadata head mismatch")
    if meta["policy_sha"] != policy_sha:
        raise GitHubAPIError("artifact policy revision does not match trusted policy")
    if meta["producer"] != lane_id:
        raise GitHubAPIError("artifact producer does not match lane")
    if (
        meta["method_id"] != lane["method"]["id"]
        or meta["method_revision"] != lane["method"]["revision"]
    ):
        raise GitHubAPIError("artifact method does not match registry lane")
    prompt_path = (
        Path(__file__).resolve().parents[2]
        / "configs"
        / "review"
        / "formal-review-prompt.md"
    )
    if not prompt_path.is_file():
        raise GitHubAPIError("trusted formal prompt is unavailable")
    prompt_bytes = prompt_path.read_bytes()
    if lane["method"]["id"] == "randy-review":
        import review_method_prompt

        try:
            prompt_bytes = review_method_prompt.woofdy_prompt_bytes(
                Path(__file__).resolve().parents[2]
            )
        except (OSError, ValueError) as exc:
            raise GitHubAPIError(
                "trusted canonical method prompt is unavailable"
            ) from exc
    if meta["prompt_sha256"] != hashlib.sha256(prompt_bytes).hexdigest():
        raise GitHubAPIError("artifact prompt digest does not match trusted prompt")
    user = api.get_bot_user(lane["app"]["slug"])
    if not isinstance(user, dict):
        raise GitHubAPIError("GitHub bot user readback is invalid")
    if (
        user.get("login") != lane["app"]["bot_login"]
        or user.get("id") != lane["app"]["bot_id"]
    ):
        raise GitHubAPIError("expected bot identity does not match registry signer")
    repo = api.get_repo(repository)
    pull = api.get_pull(repository, pr_number)
    if not isinstance(repo, dict) or not isinstance(pull, dict):
        raise GitHubAPIError("PR or repository readback is invalid")
    if pull.get("state") != "open":
        raise GitHubAPIError("PR is not open")
    base_ref = (pull.get("base") or {}).get("ref")
    default_branch = repo.get("default_branch")
    try:
        rules_branch = review_stack.resolve_review_base(
            api.list_open_pulls(repository),
            repository,
            base_ref,
            default_branch,
        )
    except review_stack.StackError as exc:
        raise GitHubAPIError("PR base is not reviewable: " + str(exc)) from exc
    try:
        rules_snapshot = review_rules_readback.read_and_verify_rules(
            rules_client, repository, rules_branch
        )
    except review_rules_readback.RulesReadbackError as exc:
        raise GitHubAPIError("target rule readback failed: " + str(exc)) from exc
    rules_sha256 = rules_snapshot["readback_sha256"]
    head = pull.get("head") or {}
    base = pull.get("base") or {}
    head_sha = head.get("sha")
    base_sha = base.get("sha")
    if not isinstance(head_sha, str) or not HEX40.fullmatch(head_sha):
        raise GitHubAPIError("PR head SHA is invalid")
    if not isinstance(base_sha, str) or not HEX40.fullmatch(base_sha):
        raise GitHubAPIError("PR base SHA is invalid")
    if artifact_head != head_sha or meta["head_sha"] != head_sha:
        raise GitHubAPIError("artifact head does not match current PR head")
    if meta["base_sha"] != base_sha:
        raise GitHubAPIError("artifact base does not match current PR base")
    if (head.get("repo") or {}).get("full_name") != repository:
        raise GitHubAPIError("cross-repository PR is not supported")
    files = api.get_files(repository, pr_number)
    if not isinstance(files, list) or not files:
        raise GitHubAPIError("PR file inventory is empty or unavailable")
    changed_files = pull.get("changed_files")
    if type(changed_files) is not int or changed_files < 1:
        raise GitHubAPIError("PR changed_files count is missing or invalid")
    if len(files) != changed_files:
        raise GitHubAPIError("PR file inventory is incomplete")
    paths: list[str] = []
    for item in files:
        if not isinstance(item, dict) or not isinstance(item.get("filename"), str):
            raise GitHubAPIError("PR file inventory is invalid")
        paths.append(item["filename"])
        previous = item.get("previous_filename")
        if isinstance(previous, str):
            paths.append(previous)
    if len(files) >= 3000:
        raise GitHubAPIError("PR file inventory may be truncated; refusing")
    payload_module = _load_payload_module()
    protected = any(payload_module.is_protected(path) for path in paths)
    diff_bytes = api.get_diff(repository, pr_number)
    if not isinstance(diff_bytes, bytes) or not diff_bytes:
        raise GitHubAPIError("PR diff is empty or unavailable")
    diff_text = diff_bytes.decode("utf-8")
    diff_sha256 = hashlib.sha256(diff_bytes).hexdigest()
    if diff_sha256 != meta["diff_sha256"]:
        raise GitHubAPIError("artifact diff digest does not match live PR diff")
    artifact_file_sha256 = hashlib.sha256(artifact_path.read_bytes()).hexdigest()
    producer_required = {
        "repository",
        "repository_id",
        "pr_number",
        "lane_id",
        "policy_sha",
        "producer_run_id",
        "producer_run_attempt",
        "artifact_id",
        "artifact_digest",
        "artifact_file_sha256",
        "owner_login",
        "owner_id",
        "attestation_issued_at",
        "attestation_expires_at",
    }
    if (
        not isinstance(producer_context, dict)
        or set(producer_context) != producer_required
    ):
        raise GitHubAPIError("producer context has missing or unknown fields")
    if (
        producer_context["repository"] != repository
        or producer_context["pr_number"] != pr_number
        or producer_context["lane_id"] != lane_id
        or producer_context["policy_sha"] != policy_sha
        or not isinstance(producer_context["artifact_digest"], str)
        or not HEX64.fullmatch(producer_context["artifact_digest"])
        or producer_context["artifact_file_sha256"] != artifact_file_sha256
    ):
        raise GitHubAPIError(
            "producer context does not match trusted publication state"
        )
    if (
        type(producer_context["repository_id"]) is not int
        or producer_context["repository_id"] <= 0
    ):
        raise GitHubAPIError("producer repository ID is invalid")
    for key in ("producer_run_id", "producer_run_attempt", "artifact_id", "owner_id"):
        if type(producer_context[key]) is not int or producer_context[key] <= 0:
            raise GitHubAPIError("producer " + key + " is invalid")
    owner_owner = repo.get("owner") or {}
    if repo.get("id") != producer_context["repository_id"]:
        raise GitHubAPIError("producer repository ID mismatch")
    if (
        owner_owner.get("login") != producer_context["owner_login"]
        or owner_owner.get("id") != producer_context["owner_id"]
    ):
        raise GitHubAPIError("producer owner identity mismatch")
    owner_readback = api.get_user(producer_context["owner_login"])
    if (
        not isinstance(owner_readback, dict)
        or owner_readback.get("login") != producer_context["owner_login"]
        or owner_readback.get("id") != producer_context["owner_id"]
    ):
        raise GitHubAPIError("producer owner API identity mismatch")
    attestation_expected = {
        "repository": repository,
        "repository_id": producer_context["repository_id"],
        "pr_number": pr_number,
        "head_sha": head_sha,
        "base_sha": base_sha,
        "diff_sha256": diff_sha256,
        "artifact_id": producer_context["artifact_id"],
        "artifact_sha256": producer_context["artifact_digest"],
        "artifact_file_sha256": artifact_file_sha256,
        "policy_sha": policy_sha,
        "method_id": lane["method"]["id"],
        "method_revision": lane["method"]["revision"],
        "prompt_sha256": hashlib.sha256(prompt_bytes).hexdigest(),
        "producer_run_id": producer_context["producer_run_id"],
        "producer_run_attempt": producer_context["producer_run_attempt"],
        "owner_login": producer_context["owner_login"],
        "owner_id": producer_context["owner_id"],
    }
    if not isinstance(attestation, dict):
        raise GitHubAPIError("producer attestation is missing")
    try:
        validated_attestation = review_attestation.validate_attestation(
            attestation, attestation_expected, now
        )
    except review_attestation.AttestationError as exc:
        raise GitHubAPIError("producer attestation failed: " + str(exc)) from exc
    recovery_authorization = None
    owner_reconciliation = None
    if recovery is not None:
        recovery_authorization, owner_reconciliation = _validate_recovery_authorization(
            recovery,
            api=api,
            repo=repo,
            lane=lane,
            repository=repository,
            pr_number=pr_number,
            head_sha=head_sha,
            base_sha=base_sha,
            diff_sha256=diff_sha256,
            artifact_sha256=producer_context["artifact_digest"],
            policy_sha=policy_sha,
            signer=user,
            trigger_authorized=trigger_authorized,
        )
    anchors, _hunks = payload_module.parse_diff(diff_text)
    diff_headers = set()
    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            match = re.match(r'^diff --git "?a/(.*?)"? "?b/(.*?)"?$', line)
            if not match:
                raise GitHubAPIError("cannot parse diff file headers")
            diff_headers.add(match.group(1))
            diff_headers.add(match.group(2))
    if not anchors or not diff_headers or diff_headers != set(paths):
        raise GitHubAPIError("diff paths do not match complete file inventory")
    payload_module.validate_comment_anchors(result["comments"], diff_text)
    if result["comments"]:
        raise GitHubAPIError(
            "changed-line comments are not yet supported by the formal runner"
        )
    checks, ci_enforced = _check_map(api.get_check_runs(repository, head_sha))
    reviews = api.get_reviews(repository, pr_number)
    verified_receipts: list[tuple[dict, dict]] = []
    if receipt_api is not None:
        try:
            verified_receipts = review_receipt_origin.discover_verified_receipts(
                receipt_api,
                repository=repository,
                repository_id=producer_context["repository_id"],
                pr_number=pr_number,
                lane_id=lane_id,
                signer_login=user["login"],
                signer_id=user["id"],
                method_id=lane["method"]["id"],
                method_revision=lane["method"]["revision"],
                prompt_sha256=hashlib.sha256(prompt_bytes).hexdigest(),
                policy_sha=policy_sha,
                policy_version=registry["policy_revision"],
                owner_login=producer_context["owner_login"],
                owner_id=producer_context["owner_id"],
                reviews=reviews,
                now=now,
            )
        except review_receipt_origin.ReceiptOriginError as exc:
            raise GitHubAPIError(
                "verified receipt discovery failed: " + str(exc)
            ) from exc
    coverage_complete = bool(
        result["coverage"]["complete"] and not result["coverage"]["limits"]
    )
    decision_limits = any(
        item.get("decision_relevant") is True for item in result["limits"]
    )
    complete_inventory = True
    review_scope_complete = bool(complete_inventory and coverage_complete)
    completeness = bool(
        complete_inventory
        and not decision_limits
        and ci_enforced
        and all(value == "success" for value in checks.values())
    )
    author = pull.get("user") or {}
    context = {
        "repository": repository,
        "pr_number": pr_number,
        "head_sha": head_sha,
        "base_sha": base_sha,
        "current_head_sha": head_sha,
        "current_base_sha": base_sha,
        "policy_sha": policy_sha,
        "diff_sha256": diff_sha256,
        "complete_inventory": complete_inventory,
        "review_scope_complete": review_scope_complete,
        "protected_paths": protected,
        "author_login": author.get("login"),
        "author_id": author.get("id"),
        "trigger_authorized": trigger_authorized,
        "required_checks": checks,
        "ci_enforced": ci_enforced,
        "early_code_approval_requested": False,
        "decision_relevant_evidence_complete": completeness,
        "independent_completeness_verified": completeness,
    }
    state_signature = (
        pull.get("state"),
        bool(pull.get("draft")),
        base_ref,
        ((pull.get("base") or {}).get("repo") or {}).get("full_name"),
        ((pull.get("head") or {}).get("ref")),
        ((pull.get("head") or {}).get("repo") or {}).get("full_name"),
        head_sha,
        base_sha,
        author.get("login"),
        author.get("id"),
        diff_sha256,
        tuple(sorted(paths)),
        tuple(sorted(checks.items())),
        ci_enforced,
        rules_sha256,
        json.dumps(reviews, sort_keys=True, separators=(",", ":")),
    )
    plan = publisher.plan_publication(
        registry,
        lane_id=lane_id,
        model_output=serialize_formal_result(result),
        observed_status="complete",
        context=context,
        observed_actor_login=user["login"],
        observed_actor_id=user["id"],
        reviews=reviews,
        history_complete=True,
        now=now,
        owner_reconciliation=owner_reconciliation,
        verified_receipts=verified_receipts,
    )
    receipt_dir.mkdir(parents=True, exist_ok=True)
    (receipt_dir / (lane_id + "-attestation.json")).write_text(
        json.dumps(validated_attestation, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    if mode not in ("plan", "publish"):
        raise GitHubAPIError("invalid publisher mode")
    if prior_intent_dir is not None and plan["action"] == "publish":
        for prior in sorted(prior_intent_dir.rglob(lane_id + "-intent.json")):
            try:
                prior_data = json.loads(prior.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise GitHubAPIError("prior publication intent is unreadable") from exc
            if isinstance(prior_data, dict) and prior_data.get("action") == "publish":
                raise GitHubAPIError(
                    "prior publication intent exists; explicit owner reconciliation required before retry"
                )
    intent_record = {
        "lane": lane_id,
        "repository": repository,
        "pr_number": pr_number,
        "head_sha": head_sha,
        "base_sha": base_sha,
        "action": plan["action"],
        "idempotency_key": plan["idempotency_key"],
        "rules_readback_sha256": rules_sha256,
        "recovery_sha256": (
            hashlib.sha256(
                json.dumps(
                    recovery_authorization,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()
            if recovery_authorization is not None
            else None
        ),
        "request_sha256": (
            hashlib.sha256(
                json.dumps(
                    plan.get("request"),
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()
            if plan.get("request") is not None
            else None
        ),
    }
    if mode == "plan":
        comment_id = None
        if plan["action"] == "publish":
            marker = (
                f"<!-- formal-review-intent:v1 lane={lane_id} "
                f"key={plan['idempotency_key']} head={head_sha} base={base_sha} run={run_id} -->"
            )
            comment = api.post_issue_comment(
                repository,
                pr_number,
                marker + "\nFormal review publication intent; no review posted yet.\n",
            )
            if not isinstance(comment, dict) or type(comment.get("id")) is not int:
                raise GitHubAPIError("durable intent comment identity is invalid")
            comment_id = comment["id"]
        receipt_dir.mkdir(parents=True, exist_ok=True)
        (receipt_dir / (lane_id + "-intent.json")).write_text(
            json.dumps(
                {**intent_record, "comment_id": comment_id}, sort_keys=True, indent=2
            )
            + "\n",
            encoding="utf-8",
        )
        return {
            "lane": lane_id,
            "mode": "plan",
            "plan_action": plan["action"],
            "idempotency_key": plan["idempotency_key"],
            "comment_id": comment_id,
            "publication_confirmed": False,
            "eligibility": "unknown",
            "review_id": plan.get("review_id"),
        }
    if intent_file is None or not intent_file.exists():
        raise GitHubAPIError("durable publication intent is missing")
    try:
        recorded = json.loads(intent_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise GitHubAPIError("publication intent is invalid") from exc
    if not isinstance(recorded, dict):
        raise GitHubAPIError("publication intent is invalid")
    own_comment_id = recorded.get("comment_id")
    if {k: recorded.get(k) for k in intent_record} != intent_record:
        raise GitHubAPIError("publication intent does not match fresh state")
    if plan["action"] == "publish":
        comments = api.get_issue_comments(repository, pr_number)
        if not isinstance(comments, list):
            raise GitHubAPIError("PR comment history is invalid")
        own_seen = False
        for comment in comments:
            if not isinstance(comment, dict) or not isinstance(
                comment.get("body"), str
            ):
                continue
            body = comment["body"]
            if "formal-review-intent:" in body and not INTENT_MARKER.search(body):
                raise GitHubAPIError("malformed prior formal intent marker")
            for match in INTENT_MARKER.finditer(body):
                if (
                    match.group(1) != lane_id
                    or match.group(3) != head_sha
                    or match.group(4) != base_sha
                ):
                    continue
                author = comment.get("user")
                if not isinstance(author, dict) or (
                    author.get("login") != lane["app"]["bot_login"]
                    or author.get("id") != lane["app"]["bot_id"]
                ):
                    raise GitHubAPIError("unaudited formal intent marker author")
                if comment.get("id") == own_comment_id:
                    own_seen = True
                    continue
                raise GitHubAPIError(
                    "prior publication intent exists; explicit owner reconciliation required before retry"
                )
        if not own_seen:
            raise GitHubAPIError("durable intent comment is missing")
    receipt: dict[str, Any] = {
        "lane": lane_id,
        "repository": repository,
        "pr_number": pr_number,
        "head_sha": head_sha,
        "base_sha": base_sha,
        "signer": user["login"],
        "signer_id": user["id"],
        "plan_action": plan["action"],
        "plan_reason": plan["reason"],
        "idempotency_key": plan["idempotency_key"],
        "publication_confirmed": False,
        "eligibility": "unknown",
        "review_id": None,
    }
    if plan["action"] != "publish":
        receipt["review_id"] = plan.get("review_id")
        return receipt
    fresh_pull_check = api.get_pull(repository, pr_number)
    fresh_reviews_check = api.get_reviews(repository, pr_number)
    fresh_files = api.get_files(repository, pr_number)
    fresh_diff = api.get_diff(repository, pr_number)
    fresh_checks, fresh_enforced = _check_map(api.get_check_runs(repository, head_sha))
    try:
        try:
            fresh_rules_branch = review_stack.resolve_review_base(
                api.list_open_pulls(repository),
                repository,
                base_ref,
                default_branch,
            )
        except review_stack.StackError as exc:
            raise GitHubAPIError(
                "PR base is no longer reviewable: " + str(exc)
            ) from exc
        fresh_rules = review_rules_readback.read_and_verify_rules(
            rules_client, repository, fresh_rules_branch
        )
    except review_rules_readback.RulesReadbackError as exc:
        raise GitHubAPIError(
            "pre-POST target rule readback failed: " + str(exc)
        ) from exc
    fresh_paths = []
    for item in fresh_files:
        if not isinstance(item, dict) or not isinstance(item.get("filename"), str):
            raise GitHubAPIError("pre-POST file inventory is invalid")
        fresh_paths.append(item["filename"])
        if isinstance(item.get("previous_filename"), str):
            fresh_paths.append(item["previous_filename"])
    fresh_author = fresh_pull_check.get("user") or {}
    fresh_signature = (
        fresh_pull_check.get("state"),
        bool(fresh_pull_check.get("draft")),
        ((fresh_pull_check.get("base") or {}).get("ref")),
        ((fresh_pull_check.get("base") or {}).get("repo") or {}).get("full_name"),
        ((fresh_pull_check.get("head") or {}).get("ref")),
        ((fresh_pull_check.get("head") or {}).get("repo") or {}).get("full_name"),
        (fresh_pull_check.get("head") or {}).get("sha"),
        (fresh_pull_check.get("base") or {}).get("sha"),
        fresh_author.get("login"),
        fresh_author.get("id"),
        hashlib.sha256(fresh_diff).hexdigest(),
        tuple(sorted(fresh_paths)),
        tuple(sorted(fresh_checks.items())),
        fresh_enforced,
        fresh_rules["readback_sha256"],
        json.dumps(fresh_reviews_check, sort_keys=True, separators=(",", ":")),
    )
    if fresh_signature != state_signature:
        raise GitHubAPIError("PR state changed before POST; no publication")
    post_error = None
    post_response = None
    try:
        post_response = api.post_review(repository, pr_number, plan["request"])
    except Exception as exc:  # lost response / readback required below
        post_error = str(exc)
    fresh_pull = api.get_pull(repository, pr_number)
    fresh_reviews = api.get_reviews(repository, pr_number)
    fresh_head = (fresh_pull.get("head") or {}).get("sha")
    fresh_base = (fresh_pull.get("base") or {}).get("sha")
    reconciled = publisher.reconcile_lost_post(
        plan,
        fresh_reviews,
        history_complete=True,
        current_head_sha=fresh_head,
        current_base_sha=fresh_base,
        now=now,
        owner_reconciliation=owner_reconciliation,
        verified_receipts=verified_receipts,
    )
    receipt["reconciliation"] = reconciled
    receipt["publication_confirmed"] = reconciled.get("publication_confirmed", False)
    receipt["eligibility"] = reconciled.get("eligibility", "unknown")
    receipt["review_id"] = reconciled.get("review_id")
    if post_response is not None:
        receipt["post_response"] = {
            "id": post_response.get("id"),
            "state": post_response.get("state"),
            "commit_id": post_response.get("commit_id"),
        }
    if post_error is not None:
        receipt["post_error"] = post_error
    if not receipt["publication_confirmed"]:
        raise GitHubAPIError(
            "publication outcome unresolved; no retry attempted: "
            + str(reconciled.get("status"))
        )
    if owner_reconciliation is not None:
        review = next(
            (
                item
                for item in fresh_reviews
                if isinstance(item, dict) and item.get("id") == receipt["review_id"]
            ),
            None,
        )
        if not isinstance(review, dict) or review.get("state") != "APPROVED":
            raise GitHubAPIError(
                "recovery receipt requires an approved review readback"
            )
        body = review.get("body")
        submitted_at = review.get("submitted_at")
        if (
            review.get("commit_id") != head_sha
            or not isinstance(body, str)
            or not isinstance(submitted_at, str)
        ):
            raise GitHubAPIError("recovery receipt review binding is invalid")
        issued_at = now.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        expires_at = (
            (now.astimezone(timezone.utc) + timedelta(hours=24))
            .isoformat()
            .replace("+00:00", "Z")
        )
        canonical_receipt = {
            "schema_version": 1,
            "blocker_ids": sorted(owner_reconciliation["blocker_ids"]),
            "reason": owner_reconciliation["reason"],
            "evidence_sha256": owner_reconciliation["evidence_sha256"],
            "review_id": receipt["review_id"],
            "review_state": "APPROVED",
            "review_commit_id": head_sha,
            "review_submitted_at": submitted_at,
            "review_body_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
            "issued_at": issued_at,
            "expires_at": expires_at,
        }
        if set(canonical_receipt) != guard.RECEIPT_KEYS:
            raise GitHubAPIError("canonical recovery receipt shape is invalid")
        receipt_dir.mkdir(parents=True, exist_ok=True)
        receipt_file = receipt_dir / (lane_id + "-recovery-receipt.json")
        receipt_file.write_text(
            json.dumps(canonical_receipt, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )
        receipt["recovery_receipt_file"] = str(receipt_file)
        receipt["recovery_receipt"] = canonical_receipt
    return receipt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lane", required=True)
    parser.add_argument("--artifact", required=True)
    parser.add_argument("--artifact-head", required=True)
    parser.add_argument("--artifact-meta", required=True)
    parser.add_argument("--pr-number", required=True, type=int)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--policy-sha", required=True)
    parser.add_argument("--observed-slug", required=True)
    parser.add_argument("--trigger-authorized", action="store_true")
    parser.add_argument("--producer-context-file", required=True)
    parser.add_argument("--attestation-file", required=True)
    parser.add_argument("--receipt-dir", required=True)
    parser.add_argument("--mode", choices=("plan", "publish"), default="publish")
    parser.add_argument("--intent-file")
    parser.add_argument("--prior-intent-dir")
    parser.add_argument("--run-id", default=os.environ.get("GITHUB_RUN_ID", "local"))
    parser.add_argument("--recovery-owner-login")
    parser.add_argument("--recovery-blocker-ids")
    parser.add_argument("--recovery-reason")
    parser.add_argument("--recovery-evidence-sha256")
    parser.add_argument("--recovery-artifact-sha256")
    args = parser.parse_args(argv)
    recovery = None
    recovery_fields = (
        args.recovery_owner_login,
        args.recovery_blocker_ids,
        args.recovery_reason,
        args.recovery_evidence_sha256,
        args.recovery_artifact_sha256,
    )
    if any(recovery_fields):
        if not all(recovery_fields):
            raise GitHubAPIError("owner recovery requires all recovery inputs")
        try:
            blocker_ids = sorted(
                {int(item) for item in args.recovery_blocker_ids.split(",") if item}
            )
        except ValueError as exc:
            raise GitHubAPIError("owner recovery blocker IDs are invalid") from exc
        if not blocker_ids or any(item <= 0 for item in blocker_ids):
            raise GitHubAPIError("owner recovery blocker IDs are invalid")
        recovery = {
            "owner_login": args.recovery_owner_login,
            "blocker_ids": blocker_ids,
            "reason": args.recovery_reason,
            "evidence_sha256": args.recovery_evidence_sha256,
            "artifact_sha256": args.recovery_artifact_sha256,
        }
    token = os.environ.get("FORMAL_PUBLISH_TOKEN", "")
    actions_token = os.environ.get("ACTIONS_READ_TOKEN", "")
    registry = publication.load_registry()
    receipt = publish_lane(
        registry,
        lane_id=args.lane,
        artifact_path=Path(args.artifact),
        artifact_head_file=Path(args.artifact_head),
        artifact_meta_file=Path(args.artifact_meta),
        pr_number=args.pr_number,
        repository=args.repository,
        policy_sha=args.policy_sha,
        observed_slug=args.observed_slug,
        trigger_authorized=args.trigger_authorized,
        producer_context=json.loads(
            Path(args.producer_context_file).read_text(encoding="utf-8")
        ),
        attestation=json.loads(Path(args.attestation_file).read_text(encoding="utf-8")),
        receipt_dir=Path(args.receipt_dir),
        api=GitHubClient(token),
        now=datetime.now(timezone.utc),
        mode=args.mode,
        intent_file=Path(args.intent_file) if args.intent_file else None,
        prior_intent_dir=(
            Path(args.prior_intent_dir) if args.prior_intent_dir else None
        ),
        run_id=args.run_id,
        recovery=recovery,
        receipt_api=GitHubClient(actions_token) if actions_token else None,
    )
    if args.mode == "publish":
        _write_receipt(Path(args.receipt_dir), args.lane, receipt)
    print(json.dumps(receipt, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (
        GitHubAPIError,
        publication.PublicationError,
        publisher.PublisherError,
    ) as exc:
        print("formal review publication failed: " + str(exc), file=sys.stderr)
        raise SystemExit(1)
