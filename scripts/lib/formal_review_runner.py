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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import review_publication as publication
import review_publisher as publisher
from review_envelope import REQUIRED_CHECKS
from review_formal_artifact import extract_formal_result, serialize_formal_result

HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
LINK_NEXT = re.compile(r'<([^>]+)>;\s*rel="next"')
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


class GitHubClient:
    """Minimal GitHub REST client with complete pagination checks."""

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
        self._timeout = timeout

    def _request(
        self,
        method: str,
        url: str,
        *,
        body: object | None = None,
        accept: str = "application/vnd.github+json",
    ) -> tuple[int, dict[str, str], bytes]:
        target = url if url.startswith("http") else self._api + url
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
            with urllib.request.urlopen(request, timeout=self._timeout) as response:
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
            target = match.group(1)
        raise GitHubAPIError("GitHub pagination exceeded safe limit")

    def get_user(self) -> dict:
        return self._json("GET", "/user")

    def get_repo(self, repository: str) -> dict:
        return self._json("GET", "/repos/" + repository)

    def get_pull(self, repository: str, pr_number: int) -> dict:
        return self._json("GET", f"/repos/{repository}/pulls/{pr_number}")

    def get_files(self, repository: str, pr_number: int) -> list[dict]:
        return self._paginated(
            f"/repos/{repository}/pulls/{pr_number}/files?per_page=100"
        )

    def get_reviews(self, repository: str, pr_number: int) -> list[dict]:
        return self._paginated(
            f"/repos/{repository}/pulls/{pr_number}/reviews?per_page=100"
        )

    def get_check_runs(self, repository: str, ref: str) -> list[dict]:
        return self._paginated(
            f"/repos/{repository}/commits/{ref}/check-runs?per_page=100&filter=latest",
            wrapper="check_runs",
        )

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
    by_name: dict[str, dict] = {}
    for run in check_runs:
        name = run.get("name")
        if isinstance(name, str):
            by_name[name] = run
    result: dict[str, str] = {}
    enforced = True
    for required in sorted(REQUIRED_CHECKS):
        run = by_name.get(required)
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


def publish_lane(
    registry: dict,
    *,
    lane_id: str,
    artifact_path: Path,
    artifact_head_file: Path,
    pr_number: int,
    repository: str,
    policy_sha: str,
    observed_slug: str,
    trigger_authorized: bool,
    receipt_dir: Path,
    api: Any,
    now: datetime,
) -> dict:
    if not HEX40.fullmatch(policy_sha):
        raise GitHubAPIError("trusted policy SHA is invalid")
    lane = publication.lane_for(registry, lane_id)
    if observed_slug != lane["app"]["slug"]:
        raise GitHubAPIError("minted App slug does not match registry lane")
    raw = artifact_path.read_text(encoding="utf-8")
    result = extract_formal_result(raw)
    if result["comments"]:
        raise GitHubAPIError(
            "changed-line comments are not yet supported by the formal runner"
        )
    artifact_head = artifact_head_file.read_text(encoding="utf-8").strip()
    if not HEX40.fullmatch(artifact_head):
        raise GitHubAPIError("artifact head is invalid")
    user = api.get_user()
    if not isinstance(user, dict):
        raise GitHubAPIError("GitHub user readback is invalid")
    if (
        user.get("login") != lane["app"]["bot_login"]
        or user.get("id") != lane["app"]["bot_id"]
    ):
        raise GitHubAPIError("minted token actor does not match registry signer")
    repo = api.get_repo(repository)
    pull = api.get_pull(repository, pr_number)
    if not isinstance(repo, dict) or not isinstance(pull, dict):
        raise GitHubAPIError("PR or repository readback is invalid")
    if pull.get("state") != "open":
        raise GitHubAPIError("PR is not open")
    base_ref = (pull.get("base") or {}).get("ref")
    if base_ref != repo.get("default_branch"):
        raise GitHubAPIError("PR base is not the repository default branch")
    head = pull.get("head") or {}
    base = pull.get("base") or {}
    head_sha = head.get("sha")
    base_sha = base.get("sha")
    if not isinstance(head_sha, str) or not HEX40.fullmatch(head_sha):
        raise GitHubAPIError("PR head SHA is invalid")
    if not isinstance(base_sha, str) or not HEX40.fullmatch(base_sha):
        raise GitHubAPIError("PR base SHA is invalid")
    if artifact_head != head_sha:
        raise GitHubAPIError("artifact head does not match current PR head")
    if (head.get("repo") or {}).get("full_name") != repository:
        raise GitHubAPIError("cross-repository PR is not supported")
    files = api.get_files(repository, pr_number)
    if not isinstance(files, list) or not files:
        raise GitHubAPIError("PR file inventory is empty or unavailable")
    paths: list[str] = []
    for item in files:
        if not isinstance(item, dict) or not isinstance(item.get("filename"), str):
            raise GitHubAPIError("PR file inventory is invalid")
        paths.append(item["filename"])
        previous = item.get("previous_filename")
        if isinstance(previous, str):
            paths.append(previous)
    payload_module = _load_payload_module()
    protected = any(payload_module.is_protected(path) for path in paths)
    diff_bytes = api.get_diff(repository, pr_number)
    if not isinstance(diff_bytes, bytes) or not diff_bytes:
        raise GitHubAPIError("PR diff is empty or unavailable")
    payload_module.validate_comment_anchors(
        result["comments"], diff_bytes.decode("utf-8")
    )
    diff_sha256 = hashlib.sha256(diff_bytes).hexdigest()
    checks, ci_enforced = _check_map(api.get_check_runs(repository, head_sha))
    reviews = api.get_reviews(repository, pr_number)
    coverage_complete = bool(
        result["coverage"]["complete"] and not result["coverage"]["limits"]
    )
    decision_limits = any(
        item.get("decision_relevant") is True for item in result["limits"]
    )
    complete_inventory = True
    review_scope_complete = bool(complete_inventory and coverage_complete)
    completeness = bool(
        review_scope_complete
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
    )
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
    intent = receipt_dir / (lane_id + "-intent.json")
    receipt_dir.mkdir(parents=True, exist_ok=True)
    intent.write_text(
        json.dumps(plan, sort_keys=True, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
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
    return receipt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lane", required=True)
    parser.add_argument("--artifact", required=True)
    parser.add_argument("--artifact-head", required=True)
    parser.add_argument("--pr-number", required=True, type=int)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--policy-sha", required=True)
    parser.add_argument("--observed-slug", required=True)
    parser.add_argument("--trigger-authorized", action="store_true")
    parser.add_argument("--receipt-dir", required=True)
    args = parser.parse_args(argv)
    token = os.environ.get("FORMAL_PUBLISH_TOKEN", "")
    registry = publication.load_registry()
    receipt = publish_lane(
        registry,
        lane_id=args.lane,
        artifact_path=Path(args.artifact),
        artifact_head_file=Path(args.artifact_head),
        pr_number=args.pr_number,
        repository=args.repository,
        policy_sha=args.policy_sha,
        observed_slug=args.observed_slug,
        trigger_authorized=args.trigger_authorized,
        receipt_dir=Path(args.receipt_dir),
        api=GitHubClient(token),
        now=datetime.now(timezone.utc),
    )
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
