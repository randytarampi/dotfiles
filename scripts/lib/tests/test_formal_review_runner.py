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


def meta_fields(diff_sha256):
    import hashlib

    lane = next(
        item for item in pub.load_registry()["lanes"] if item["lane_id"] == "opencode"
    )
    return {
        "head_sha": HEAD,
        "base_sha": BASE,
        "diff_sha256": diff_sha256,
        "policy_sha": "c" * 40,
        "producer": "opencode",
        "method_id": lane["method"]["id"],
        "method_revision": lane["method"]["revision"],
        "prompt_sha256": hashlib.sha256(
            (ROOT / "configs" / "review" / "formal-review-prompt.md").read_bytes()
        ).hexdigest(),
    }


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
        self.comments = []
        self._next_id = 99
        self._next_comment_id = 500

    def get_bot_user(self, slug):
        assert slug == "opencode-randytarampi-ca"
        return dict(SIGNER)

    def get_user(self, login):
        return {
            "login": login,
            "id": 592216 if login == "randytarampi" else 123,
        }

    def get_repo(self, _repository):
        return {
            "default_branch": "main",
            "owner": {"login": "randytarampi", "id": 592216},
        }

    def get_pull(self, _repository, _pr):
        return {
            "state": "open",
            "changed_files": len(self.files),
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
        name = self.files[0]["filename"].encode("utf-8")
        return (
            b"diff --git a/" + name + b" b/" + name + b"\n"
            b"--- a/" + name + b"\n"
            b"+++ b/" + name + b"\n"
            b"@@ -1 +1 @@\n"
            b"-old\n"
            b"+new\n"
        )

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

    def get_issue_comments(self, _repository, _pr):
        return list(self.comments)

    def post_issue_comment(self, _repository, _pr, body):
        comment = {
            "id": self._next_comment_id,
            "body": body,
            "user": dict(SIGNER),
        }
        self._next_comment_id += 1
        self.comments.append(comment)
        return dict(comment)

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
    tmp_path.mkdir(parents=True, exist_ok=True)
    artifact = tmp_path / "opencode-formal.json"
    head = tmp_path / "opencode-formal-head.txt"
    meta = tmp_path / "opencode-formal-meta.json"
    artifact.write_text(model_result(**overrides.pop("result", {})), encoding="utf-8")
    head.write_text(HEAD + "\n", encoding="utf-8")
    import hashlib

    api_for_meta = api or FakeAPI()
    meta_payload = meta_fields(
        hashlib.sha256(api_for_meta.get_diff("r", 1)).hexdigest()
    )
    meta_payload.update(overrides.pop("meta_overrides", {}))
    meta.write_text(json.dumps(meta_payload), encoding="utf-8")
    receipt_dir = tmp_path / "receipts"
    kwargs = {
        "lane_id": "opencode",
        "artifact_path": artifact,
        "artifact_head_file": head,
        "artifact_meta_file": meta,
        "pr_number": 601,
        "repository": "randytarampi/dotfiles",
        "policy_sha": "c" * 40,
        "observed_slug": "opencode-randytarampi-ca",
        "trigger_authorized": True,
        "completeness_adjudicated": True,
        "receipt_dir": receipt_dir,
        "api": api or FakeAPI(),
        "now": NOW,
    }
    kwargs.update(overrides)
    if "recovery" in kwargs and kwargs["recovery"] is not None:
        recovery = dict(kwargs["recovery"])
        if recovery.get("artifact_sha256") == "AUTO":
            recovery["artifact_sha256"] = hashlib.sha256(
                artifact.read_bytes()
            ).hexdigest()
        kwargs["recovery"] = recovery
    prior = kwargs.pop("prior_intent_dir", None)
    runner.publish_lane(formal_registry(), mode="plan", **kwargs)
    receipt = runner.publish_lane(
        formal_registry(),
        mode="publish",
        intent_file=receipt_dir / "opencode-intent.json",
        prior_intent_dir=prior,
        **kwargs,
    )
    return receipt, receipt_dir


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


def test_meta_base_diff_and_completeness_gates_fail_closed(tmp_path):
    api = FakeAPI()
    receipt, _ = run_lane(tmp_path, api, completeness_adjudicated=False)
    assert api.posted[0]["event"] == "COMMENT"
    assert receipt["eligibility"] == "unknown"
    bad_api = FakeAPI()
    artifact = tmp_path / "opencode-formal.json"
    head = tmp_path / "opencode-formal-head.txt"
    meta = tmp_path / "opencode-formal-meta.json"
    artifact.write_text(model_result(), encoding="utf-8")
    head.write_text(HEAD + "\n", encoding="utf-8")
    meta.write_text(
        json.dumps(meta_fields("e" * 64)),
        encoding="utf-8",
    )
    with pytest.raises(runner.GitHubAPIError, match="diff digest"):
        runner.publish_lane(
            formal_registry(),
            lane_id="opencode",
            artifact_path=artifact,
            artifact_head_file=head,
            artifact_meta_file=meta,
            pr_number=601,
            repository="randytarampi/dotfiles",
            policy_sha="c" * 40,
            observed_slug="opencode-randytarampi-ca",
            trigger_authorized=True,
            completeness_adjudicated=True,
            receipt_dir=tmp_path / "receipts2",
            api=bad_api,
            now=NOW,
        )
    duplicate_checks = FakeAPI()
    duplicate_checks.get_check_runs = lambda _r, _ref: [
        {
            "name": "ci/required",
            "status": "completed",
            "conclusion": "success",
            "app": {"id": 15368},
        },
        {
            "name": "ci/required",
            "status": "completed",
            "conclusion": "success",
            "app": {"id": 15368},
        },
        {
            "name": "security/required",
            "status": "completed",
            "conclusion": "success",
            "app": {"id": 15368},
        },
    ]
    dup_dir = tmp_path / "dup"
    dup_dir.mkdir()
    receipt, _ = run_lane(dup_dir, duplicate_checks)
    assert duplicate_checks.posted[0]["event"] == "COMMENT"
    assert receipt["eligibility"] == "unknown"


def test_github_client_rejects_untrusted_urls():
    client = runner.GitHubClient("token")
    assert client._validated_url("/repos/x/y") == "https://api.github.com/repos/x/y"
    with pytest.raises(runner.GitHubAPIError, match="untrusted API URL"):
        client._validated_url("https://evil.example/repos/x/y")
    with pytest.raises(runner.GitHubAPIError, match="untrusted API path"):
        client._validated_url("//evil.example/x")


def test_plan_mode_persists_intent_without_posting_and_prior_intent_blocks(tmp_path):
    api = FakeAPI()
    artifact = tmp_path / "opencode-formal.json"
    head = tmp_path / "opencode-formal-head.txt"
    meta = tmp_path / "opencode-formal-meta.json"
    import hashlib

    artifact.write_text(model_result(), encoding="utf-8")
    head.write_text(HEAD + "\n", encoding="utf-8")
    meta.write_text(
        json.dumps(meta_fields(hashlib.sha256(api.get_diff("r", 1)).hexdigest())),
        encoding="utf-8",
    )
    receipt_dir = tmp_path / "receipts"
    base_kwargs = {
        "lane_id": "opencode",
        "artifact_path": artifact,
        "artifact_head_file": head,
        "artifact_meta_file": meta,
        "pr_number": 601,
        "repository": "randytarampi/dotfiles",
        "policy_sha": "c" * 40,
        "observed_slug": "opencode-randytarampi-ca",
        "trigger_authorized": True,
        "completeness_adjudicated": True,
        "receipt_dir": receipt_dir,
        "api": api,
        "now": NOW,
    }
    planned = runner.publish_lane(formal_registry(), mode="plan", **base_kwargs)
    assert planned["mode"] == "plan"
    assert api.posted == []
    assert (receipt_dir / "opencode-intent.json").is_file()
    prior = tmp_path / "prior"
    prior.mkdir()
    (prior / "opencode-intent.json").write_text(
        '{"action": "publish"}', encoding="utf-8"
    )
    with pytest.raises(runner.GitHubAPIError, match="prior publication intent"):
        runner.publish_lane(
            formal_registry(), mode="plan", prior_intent_dir=prior, **base_kwargs
        )


def test_prior_intent_comment_across_runs_blocks_retry(tmp_path):
    api = FakeAPI()
    artifact = tmp_path / "opencode-formal.json"
    head = tmp_path / "opencode-formal-head.txt"
    meta = tmp_path / "opencode-formal-meta.json"
    import hashlib

    artifact.write_text(model_result(), encoding="utf-8")
    head.write_text(HEAD + "\n", encoding="utf-8")
    meta.write_text(
        json.dumps(meta_fields(hashlib.sha256(api.get_diff("r", 1)).hexdigest())),
        encoding="utf-8",
    )
    receipt_dir = tmp_path / "receipts"
    base_kwargs = {
        "lane_id": "opencode",
        "artifact_path": artifact,
        "artifact_head_file": head,
        "artifact_meta_file": meta,
        "pr_number": 601,
        "repository": "randytarampi/dotfiles",
        "policy_sha": "c" * 40,
        "observed_slug": "opencode-randytarampi-ca",
        "trigger_authorized": True,
        "completeness_adjudicated": True,
        "receipt_dir": receipt_dir,
        "api": api,
        "now": NOW,
    }
    runner.publish_lane(formal_registry(), mode="plan", run_id="run-one", **base_kwargs)
    artifact.write_text(
        model_result(
            body=BODY.replace(
                "Reviewed exact diff.", "Reviewed exact diff, regenerated."
            )
        ),
        encoding="utf-8",
    )
    runner.publish_lane(formal_registry(), mode="plan", run_id="run-two", **base_kwargs)
    with pytest.raises(runner.GitHubAPIError, match="prior publication intent"):
        runner.publish_lane(
            formal_registry(),
            mode="publish",
            intent_file=receipt_dir / "opencode-intent.json",
            run_id="run-two",
            **base_kwargs,
        )


def test_foreign_intent_marker_author_fails_closed(tmp_path):
    api = FakeAPI()
    artifact = tmp_path / "opencode-formal.json"
    head = tmp_path / "opencode-formal-head.txt"
    meta = tmp_path / "opencode-formal-meta.json"
    import hashlib

    artifact.write_text(model_result(), encoding="utf-8")
    head.write_text(HEAD + "\n", encoding="utf-8")
    meta.write_text(
        json.dumps(meta_fields(hashlib.sha256(api.get_diff("r", 1)).hexdigest())),
        encoding="utf-8",
    )
    receipt_dir = tmp_path / "receipts"
    base_kwargs = {
        "lane_id": "opencode",
        "artifact_path": artifact,
        "artifact_head_file": head,
        "artifact_meta_file": meta,
        "pr_number": 601,
        "repository": "randytarampi/dotfiles",
        "policy_sha": "c" * 40,
        "observed_slug": "opencode-randytarampi-ca",
        "trigger_authorized": True,
        "completeness_adjudicated": True,
        "receipt_dir": receipt_dir,
        "api": api,
        "now": NOW,
    }
    runner.publish_lane(formal_registry(), mode="plan", run_id="run-one", **base_kwargs)
    api.comments.append(
        {
            "id": 777,
            "user": {"login": "other", "id": 1},
            "body": "<!-- formal-review-intent:v1 lane=opencode key="
            + "a" * 64
            + " head="
            + HEAD
            + " base="
            + BASE
            + " run=x -->",
        }
    )
    with pytest.raises(runner.GitHubAPIError, match="unaudited"):
        runner.publish_lane(
            formal_registry(),
            mode="publish",
            intent_file=receipt_dir / "opencode-intent.json",
            run_id="run-one",
            **base_kwargs,
        )


def _blocker_review():
    return {
        "id": 77,
        "user": dict(SIGNER),
        "state": "CHANGES_REQUESTED",
        "body": "Needs validation before approval.",
        "commit_id": HEAD,
        "submitted_at": "2026-12-28T02:00:00Z",
    }


def _recovery(**overrides):
    data = {
        "owner_login": "randytarampi",
        "blocker_ids": [77],
        "reason": "Blocker repaired and verified in exact fixture head",
        "evidence_sha256": "e" * 64,
        "artifact_sha256": "AUTO",
    }
    data.update(overrides)
    return data


def test_owner_recovery_clears_exact_active_blocker_set(tmp_path):
    plain_api = FakeAPI()
    plain_api.reviews = [_blocker_review()]
    blocked, _ = run_lane(tmp_path / "blocked", plain_api)
    assert blocked["plan_action"] == "none"
    assert plain_api.posted == []

    api = FakeAPI()
    api.reviews = [_blocker_review()]
    receipt, receipt_dir = run_lane(tmp_path / "recovered", api, recovery=_recovery())
    assert receipt["plan_action"] == "publish"
    assert receipt["publication_confirmed"] is True
    assert receipt["eligibility"] == "eligible"
    assert receipt["review_id"] == 99
    assert len(api.posted) == 1
    assert api.posted[0]["event"] == "APPROVE"
    recovery_receipt = json.loads(
        (receipt_dir / "opencode-recovery-receipt.json").read_text()
    )
    assert set(recovery_receipt) == {
        "schema_version",
        "blocker_ids",
        "reason",
        "evidence_sha256",
        "review_id",
        "review_state",
        "review_commit_id",
        "review_submitted_at",
        "review_body_sha256",
        "issued_at",
        "expires_at",
    }
    assert recovery_receipt["blocker_ids"] == [77]
    assert recovery_receipt["review_id"] == 99
    assert recovery_receipt["review_state"] == "APPROVED"


def test_owner_recovery_lost_post_confirms_and_remains_eligible(tmp_path):
    api = FakeAPI(fail_after_post=True)
    api.reviews = [_blocker_review()]
    receipt, _ = run_lane(tmp_path, api, recovery=_recovery())
    assert receipt["publication_confirmed"] is True
    assert receipt["review_id"] == 99
    assert receipt["eligibility"] == "eligible"
    assert len(api.posted) == 1
    assert "connection lost" in receipt["post_error"]


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"artifact_sha256": "f" * 64}, "artifact"),
        ({"blocker_ids": [999]}, "must name every active Woofbot blocker"),
        ({"owner_login": "someone-else"}, "repository owner"),
        ({"reason": ""}, "safe, specific reason"),
        ({"trigger_authorized": False}, "authorized trigger"),
    ],
)
def test_owner_recovery_mismatches_fail_closed(tmp_path, overrides, expected):
    api = FakeAPI()
    api.reviews = [_blocker_review()]
    kwargs = {"recovery": _recovery(**overrides)}
    if "trigger_authorized" in overrides:
        kwargs["trigger_authorized"] = overrides["trigger_authorized"]
        kwargs["recovery"] = _recovery()
    with pytest.raises((runner.GitHubAPIError, Exception)) as exc:
        run_lane(tmp_path, api, **kwargs)
    assert expected in str(exc.value)
    assert api.posted == []


def test_recovery_without_active_blocker_fails_closed(tmp_path):
    api = FakeAPI()
    with pytest.raises(Exception, match="without an active blocker"):
        run_lane(tmp_path, api, recovery=_recovery(blocker_ids=[77]))
    assert api.posted == []


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"prompt_sha256": "0" * 64}, "prompt digest does not match"),
        ({"method_id": "canonical-randy"}, "method does not match"),
        ({"method_revision": 99}, "method does not match"),
        ({"policy_sha": "0" * 40}, "policy revision does not match"),
        ({"producer": "gemini"}, "producer does not match"),
    ],
)
def test_method_policy_prompt_binding_rejects_mismatch(tmp_path, overrides, message):
    api = FakeAPI()
    with pytest.raises(runner.GitHubAPIError, match=message):
        run_lane(tmp_path, api, meta_overrides=overrides)
    assert api.posted == []
