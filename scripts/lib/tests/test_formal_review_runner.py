"""Connected formal publisher driver tests with mocked GitHub API."""

import copy
import importlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "scripts" / "lib") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts" / "lib"))

pub = importlib.import_module("review_publication")
runner = importlib.import_module("formal_review_runner")

HEAD = "a" * 40
BASE = "b" * 40
NOW = datetime(2026, 12, 28, 3, 0, tzinfo=timezone.utc)
SIGNER = {"login": "opencode-randytarampi-ca[bot]", "id": 347518997}
BODY = (
    "## Scope and head\n\nReviewed exact diff.\n\n"
    "## Verified\n\nNo blocker.\n\n## Limits\n\nRuntime integration not executed."
)


def formal_registry():
    registry = copy.deepcopy(pub.load_registry())
    lane = next(item for item in registry["lanes"] if item["lane_id"] == "opencode")
    lane["mode"] = "formal"
    lane["qualified"] = True
    lane["capabilities"] = {
        "formal_approval": True,
        "formal_request_changes": True,
        "early_code_approval": True,
    }
    return pub.validate_registry(registry)


def model_result(**overrides):
    data = {
        "schema_version": 1,
        "verdict": "ready",
        "facets": ["engineering"],
        "findings": [],
        "coverage": {"complete": True, "limits": []},
        "body": BODY,
        "comments": [],
        "limits": [],
    }
    data.update(overrides)
    return json.dumps(data)


class FakeAPI:
    def __init__(
        self, *, author=None, fail_after_post=False, check_app_id=15368, files=None
    ):
        self.author = author or {"login": "randytarampi", "id": 592216}
        self.fail_after_post = fail_after_post
        self.check_app_id = check_app_id
        self.files = files or [{"filename": "docs/voice.md"}]
        self.reviews = []
        self.posted = []
        self._next_id = 99

    def get_user(self):
        return dict(SIGNER)

    def get_repo(self, _repository):
        return {"default_branch": "main"}

    def get_pull(self, _repository, _pr):
        return {
            "state": "open",
            "base": {
                "ref": "main",
                "sha": BASE,
                "repo": {"full_name": "randytarampi/dotfiles"},
            },
            "head": {
                "sha": HEAD,
                "repo": {"full_name": "randytarampi/dotfiles"},
            },
            "user": dict(self.author),
        }

    def get_files(self, _repository, _pr):
        return list(self.files)

    def get_diff(self, _repository, _pr):
        return b"diff --git a/docs/voice.md b/docs/voice.md\n"

    def get_check_runs(self, _repository, _ref):
        return [
            {
                "name": "ci/required",
                "status": "completed",
                "conclusion": "success",
                "app": {"id": self.check_app_id},
            },
            {
                "name": "security/required",
                "status": "completed",
                "conclusion": "success",
                "app": {"id": self.check_app_id},
            },
        ]

    def get_reviews(self, _repository, _pr):
        return list(self.reviews)

    def post_review(self, _repository, _pr, payload):
        self.posted.append(payload)
        state = {
            "APPROVE": "APPROVED",
            "REQUEST_CHANGES": "CHANGES_REQUESTED",
            "COMMENT": "COMMENTED",
        }[payload["event"]]
        review = {
            "id": self._next_id,
            "user": dict(SIGNER),
            "state": state,
            "body": payload["body"],
            "commit_id": payload["commit_id"],
            "submitted_at": "2026-12-28T02:59:00Z",
        }
        self.reviews.append(review)
        if self.fail_after_post:
            raise RuntimeError("connection lost after POST")
        return review


def run_lane(tmp_path, api=None, **overrides):
    artifact = tmp_path / "opencode-formal.json"
    head = tmp_path / "opencode-formal-head.txt"
    artifact.write_text(model_result(**overrides.pop("result", {})), encoding="utf-8")
    head.write_text(HEAD + "\n", encoding="utf-8")
    receipt_dir = tmp_path / "receipts"
    kwargs = {
        "lane_id": "opencode",
        "artifact_path": artifact,
        "artifact_head_file": head,
        "pr_number": 601,
        "repository": "randytarampi/dotfiles",
        "policy_sha": "c" * 40,
        "observed_slug": "opencode-randytarampi-ca",
        "trigger_authorized": True,
        "receipt_dir": receipt_dir,
        "api": api or FakeAPI(),
        "now": NOW,
    }
    kwargs.update(overrides)
    return runner.publish_lane(formal_registry(), **kwargs), receipt_dir


def test_connected_runner_publishes_and_reads_back_exact_review(tmp_path):
    api = FakeAPI()
    receipt, receipt_dir = run_lane(tmp_path, api)
    assert receipt["plan_action"] == "publish"
    assert receipt["publication_confirmed"] is True
    assert receipt["eligibility"] == "eligible"
    assert receipt["review_id"] == 99
    assert api.posted[0]["event"] == "APPROVE"
    assert api.posted[0]["commit_id"] == HEAD
    assert (receipt_dir / "opencode-intent.json").is_file()


def test_lost_post_is_reconciled_without_automatic_retry(tmp_path):
    api = FakeAPI(fail_after_post=True)
    receipt, _ = run_lane(tmp_path, api)
    assert receipt["plan_action"] == "publish"
    assert receipt["publication_confirmed"] is True
    assert receipt["review_id"] == 99
    assert "connection lost" in receipt["post_error"]
    assert len(api.posted) == 1


def test_wrong_signers_self_author_and_untrusted_checks_fail_closed(tmp_path):
    with pytest.raises(runner.GitHubAPIError, match="App slug"):
        run_lane(tmp_path, observed_slug="junie-randytarampi-ca")
    self_api = FakeAPI(author=dict(SIGNER))
    receipt, _ = run_lane(tmp_path, self_api)
    assert self_api.posted[0]["event"] == "COMMENT"
    assert receipt["publication_confirmed"] is True
    assert receipt["eligibility"] == "unknown"
    wrong_api = FakeAPI(check_app_id=999)
    receipt, _ = run_lane(tmp_path, wrong_api)
    assert wrong_api.posted[0]["event"] == "COMMENT"
    assert receipt["eligibility"] == "unknown"


def test_protected_paths_and_unsupported_comments_fail_closed(tmp_path):
    protected_api = FakeAPI(files=[{"filename": "configs/review/review-signers.json"}])
    receipt, _ = run_lane(tmp_path, protected_api)
    assert protected_api.posted[0]["event"] == "COMMENT"
    assert receipt["eligibility"] == "unknown"
    comment_api = FakeAPI()
    with pytest.raises(runner.GitHubAPIError, match="changed-line comments"):
        run_lane(
            tmp_path,
            comment_api,
            result={
                "comments": [
                    {
                        "path": "docs/voice.md",
                        "line": 1,
                        "side": "RIGHT",
                        "body": "test",
                    }
                ]
            },
        )
    assert comment_api.posted == []
