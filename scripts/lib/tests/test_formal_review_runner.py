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
publisher = importlib.import_module("review_publisher")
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


def _ruleset_fixture():
    technical = {
        "id": 30713641,
        "name": "main-technical-integrity",
        "target": "branch",
        "enforcement": "active",
        "bypass_actors": [],
        "conditions": {"ref_name": {"exclude": [], "include": ["refs/heads/main"]}},
        "rules": [
            {"type": "deletion", "parameters": None},
            {"type": "non_fast_forward", "parameters": None},
            {
                "type": "pull_request",
                "parameters": {
                    "allowed_merge_methods": ["merge", "squash", "rebase"],
                    "dismiss_stale_reviews_on_push": True,
                    "require_code_owner_review": False,
                    "require_last_push_approval": False,
                    "required_approving_review_count": 0,
                    "required_review_thread_resolution": False,
                },
            },
            {
                "type": "required_status_checks",
                "parameters": {
                    "strict_required_status_checks_policy": False,
                    "required_status_checks": [
                        {"context": "ci/required", "integration_id": 15368},
                        {"context": "security/required", "integration_id": 15368},
                    ],
                },
            },
        ],
    }
    governance = {
        "id": 30713643,
        "name": "main-review-governance",
        "target": "branch",
        "enforcement": "active",
        "bypass_actors": [
            {"actor_id": 592216, "actor_type": "User", "bypass_mode": "pull_request"}
        ],
        "conditions": {"ref_name": {"exclude": [], "include": ["refs/heads/main"]}},
        "rules": [
            {
                "type": "pull_request",
                "parameters": {
                    "allowed_merge_methods": ["merge", "squash", "rebase"],
                    "dismiss_stale_reviews_on_push": True,
                    "require_code_owner_review": False,
                    "require_last_push_approval": False,
                    "required_approving_review_count": 1,
                    "required_review_thread_resolution": False,
                },
            }
        ],
    }
    branch = [
        {
            "type": "pull_request",
            "ruleset_id": 30713643,
            "ruleset_source_type": "Repository",
            "ruleset_source": "randytarampi/dotfiles",
            "parameters": {
                "required_approving_review_count": 1,
                "dismiss_stale_reviews_on_push": True,
                "allowed_merge_methods": ["merge", "squash", "rebase"],
                "require_code_owner_review": False,
                "require_last_push_approval": False,
            },
        },
        {
            "type": "deletion",
            "ruleset_id": 30713641,
            "ruleset_source_type": "Repository",
            "ruleset_source": "randytarampi/dotfiles",
            "parameters": None,
        },
        {
            "type": "non_fast_forward",
            "ruleset_id": 30713641,
            "ruleset_source_type": "Repository",
            "ruleset_source": "randytarampi/dotfiles",
            "parameters": None,
        },
        {
            "type": "pull_request",
            "ruleset_id": 30713641,
            "ruleset_source_type": "Repository",
            "ruleset_source": "randytarampi/dotfiles",
            "parameters": {
                "required_approving_review_count": 0,
                "dismiss_stale_reviews_on_push": True,
            },
        },
        {
            "type": "required_status_checks",
            "ruleset_id": 30713641,
            "ruleset_source_type": "Repository",
            "ruleset_source": "randytarampi/dotfiles",
            "parameters": {
                "required_status_checks": [
                    {"context": "ci/required", "integration_id": 15368},
                    {"context": "security/required", "integration_id": 15368},
                ]
            },
        },
    ]
    return technical, governance, branch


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
        self.rule_calls = 0
        self.bypass_rules = False
        self.drift_rules = False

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
            "id": 123,
            "full_name": "randytarampi/dotfiles",
            "default_branch": "main",
            "owner": {"login": "randytarampi", "id": 592216},
        }

    def list_open_pulls(self, _repository):
        return getattr(self, "open_pulls", [])

    def get_pull(self, _repository, _pr):
        return {
            "state": "open",
            "draft": False,
            "changed_files": len(self.files),
            "base": {
                "ref": "main",
                "sha": BASE,
                "repo": {"full_name": "randytarampi/dotfiles"},
            },
            "head": {
                "ref": "feature",
                "sha": HEAD,
                "repo": {"full_name": "randytarampi/dotfiles"},
            },
            "user": dict(self.author),
        }

    def get_files(self, _repository, _pr):
        return list(self.files)

    def get_branch_rules(self, _repository, _branch):
        _technical, _governance, branch = _ruleset_fixture()
        self.rule_calls += 1
        if self.bypass_rules:
            branch[0]["parameters"]["required_approving_review_count"] = 0
        if self.drift_rules and self.rule_calls >= 3:
            return [rule for rule in branch if rule["type"] != "required_status_checks"]
        return branch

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


def producer_context_for(artifact):
    import hashlib

    return {
        "repository": "randytarampi/dotfiles",
        "repository_id": 123,
        "pr_number": 601,
        "lane_id": "opencode",
        "policy_sha": "c" * 40,
        "producer_run_id": 900,
        "producer_run_attempt": 1,
        "artifact_id": 700,
        "artifact_digest": "b" * 64,
        "artifact_file_sha256": hashlib.sha256(artifact.read_bytes()).hexdigest(),
        "owner_login": "randytarampi",
        "owner_id": 592216,
        "attestation_issued_at": "2026-12-28T02:55:00Z",
        "attestation_expires_at": "2026-12-28T03:55:00Z",
    }


def attestation_for(artifact, api, context, **overrides):
    import hashlib

    meta = meta_fields(hashlib.sha256(api.get_diff("r", 1)).hexdigest())
    data = {
        "schema_version": 1,
        "repository": context["repository"],
        "repository_id": context["repository_id"],
        "pr_number": context["pr_number"],
        "artifact_id": context["artifact_id"],
        "head_sha": HEAD,
        "base_sha": BASE,
        "diff_sha256": meta["diff_sha256"],
        "artifact_sha256": context["artifact_digest"],
        "artifact_file_sha256": context["artifact_file_sha256"],
        "policy_sha": meta["policy_sha"],
        "method_id": meta["method_id"],
        "method_revision": meta["method_revision"],
        "prompt_sha256": meta["prompt_sha256"],
        "producer_run_id": context["producer_run_id"],
        "producer_run_attempt": context["producer_run_attempt"],
        "owner_login": context["owner_login"],
        "owner_id": context["owner_id"],
        "issued_at": context["attestation_issued_at"],
        "expires_at": context["attestation_expires_at"],
    }
    data.update(overrides)
    return data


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
    context_mutator = overrides.pop("producer_context_mutator", None)
    base_context = producer_context_for(artifact)
    context_value = base_context
    if context_mutator is not None:
        context_value = context_mutator(context_value)
    attestation_value = attestation_for(artifact, api_for_meta, base_context)
    attestation_mutator = overrides.pop("attestation_mutator", None)
    if attestation_mutator is not None:
        attestation_value = attestation_mutator(attestation_value)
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
        "producer_context": context_value,
        "attestation": attestation_value,
        "receipt_dir": receipt_dir,
        "api": api or FakeAPI(),
        "now": NOW,
    }
    kwargs.update(overrides)
    if "recovery" in kwargs and kwargs["recovery"] is not None:
        recovery = dict(kwargs["recovery"])
        if recovery.get("artifact_sha256") == "AUTO":
            recovery["artifact_sha256"] = context_value["artifact_digest"]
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


def test_connected_runner_accepts_verified_stacked_pr_base(tmp_path):
    api = FakeAPI()
    pull = api.get_pull("randytarampi/dotfiles", 601)

    def stacked_pull(_repository, _pr):
        return {
            **pull,
            "base": {
                "ref": "stack-parent",
                "sha": BASE,
                "repo": {"full_name": "randytarampi/dotfiles"},
            },
        }

    api.get_pull = stacked_pull
    api.open_pulls = [
        {
            "number": 600,
            "head": {
                "ref": "stack-parent",
                "repo": {"full_name": "randytarampi/dotfiles"},
            },
            "base": {
                "ref": "main",
                "repo": {"full_name": "randytarampi/dotfiles"},
            },
        }
    ]
    receipt, _ = run_lane(tmp_path, api)
    assert receipt["publication_confirmed"] is True
    assert api.rule_calls >= 2


def test_connected_runner_rejects_unresolved_stacked_base(tmp_path):
    api = FakeAPI()
    pull = api.get_pull("randytarampi/dotfiles", 601)

    def stacked_pull(_repository, _pr):
        return {
            **pull,
            "base": {
                "ref": "missing-parent",
                "sha": BASE,
                "repo": {"full_name": "randytarampi/dotfiles"},
            },
        }

    api.get_pull = stacked_pull
    with pytest.raises(runner.GitHubAPIError, match="PR base is not reviewable"):
        run_lane(tmp_path, api)
    assert api.posted == []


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
    receipt, _ = run_lane(
        tmp_path,
        api,
        result={
            "limits": [
                {
                    "text": "Decision-relevant evidence missing",
                    "decision_relevant": True,
                }
            ]
        },
    )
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
            producer_context=producer_context_for(artifact),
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
        "producer_context": producer_context_for(artifact),
        "attestation": attestation_for(artifact, api, producer_context_for(artifact)),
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
        "producer_context": producer_context_for(artifact),
        "attestation": attestation_for(artifact, api, producer_context_for(artifact)),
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
    base_kwargs["producer_context"] = producer_context_for(artifact)
    base_kwargs["attestation"] = attestation_for(
        artifact, api, base_kwargs["producer_context"]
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
        "producer_context": producer_context_for(artifact),
        "attestation": attestation_for(artifact, api, producer_context_for(artifact)),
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


@pytest.mark.parametrize(
    ("mutator", "message"),
    [
        (lambda c: {}, "producer context has missing"),
        (
            lambda c: {**c, "artifact_file_sha256": "0" * 64},
            "producer context does not match",
        ),
        (lambda c: {**c, "owner_id": 1}, "producer owner identity mismatch"),
    ],
)
def test_producer_context_and_attestation_binding_fail_closed(
    tmp_path, mutator, message
):
    api = FakeAPI()
    with pytest.raises(runner.GitHubAPIError, match=message):
        run_lane(tmp_path, api, producer_context_mutator=mutator)
    assert api.posted == []


def test_target_rule_readback_and_pre_post_recheck_fail_closed(tmp_path):
    bypass_api = FakeAPI()
    bypass_api.bypass_rules = True
    with pytest.raises(runner.GitHubAPIError, match="target rule readback failed"):
        run_lane(tmp_path / "bypass", bypass_api)
    assert bypass_api.posted == []

    drift_api = FakeAPI()
    drift_api.drift_rules = True
    with pytest.raises(
        runner.GitHubAPIError,
        match="pre-POST target rule readback failed|PR state changed before POST",
    ):
        run_lane(tmp_path / "drift", drift_api)
    assert drift_api.posted == []


def test_runner_passes_discovered_verified_receipts_to_planner(tmp_path, monkeypatch):
    import hashlib

    api = FakeAPI()
    base_plan = publisher.plan_publication(
        formal_registry(),
        lane_id="opencode",
        model_output=model_result(),
        observed_status="complete",
        context={
            "repository": "randytarampi/dotfiles",
            "pr_number": 601,
            "head_sha": HEAD,
            "base_sha": BASE,
            "current_head_sha": HEAD,
            "current_base_sha": BASE,
            "policy_sha": "c" * 40,
            "diff_sha256": hashlib.sha256(api.get_diff("r", 1)).hexdigest(),
            "complete_inventory": True,
            "review_scope_complete": True,
            "protected_paths": False,
            "author_login": "randytarampi",
            "author_id": 592216,
            "trigger_authorized": True,
            "required_checks": {
                "ci/required": "success",
                "security/required": "success",
            },
            "ci_enforced": True,
            "early_code_approval_requested": False,
            "decision_relevant_evidence_complete": True,
            "independent_completeness_verified": True,
        },
        observed_actor_login=SIGNER["login"],
        observed_actor_id=SIGNER["id"],
        reviews=[],
        history_complete=True,
        now=NOW,
    )
    body = base_plan["request"]["body"]
    blocker = {
        "id": 44,
        "user": dict(SIGNER),
        "state": "CHANGES_REQUESTED",
        "body": "Needs repair.",
        "commit_id": BASE,
        "submitted_at": "2026-12-28T01:00:00Z",
    }
    recovery_review = {
        "id": 99,
        "user": dict(SIGNER),
        "state": "APPROVED",
        "body": body,
        "commit_id": HEAD,
        "submitted_at": "2026-12-28T02:30:00Z",
    }
    api.reviews = [blocker, recovery_review]
    receipt = {
        "schema_version": 1,
        "blocker_ids": [44],
        "reason": "Blocker repaired and verified in exact fixture head",
        "evidence_sha256": "e" * 64,
        "review_id": 99,
        "review_state": "APPROVED",
        "review_commit_id": HEAD,
        "review_submitted_at": "2026-12-28T02:30:00Z",
        "review_body_sha256": hashlib.sha256(body.encode()).hexdigest(),
        "issued_at": "2026-12-28T02:31:00Z",
        "expires_at": "2026-12-29T02:31:00Z",
    }
    verification = {
        "artifact_id": 700,
        "artifact_name": "formal-review-receipts-900-1-601-opencode",
        "artifact_digest": "1" * 64,
        "artifact_size_in_bytes": 100,
        "artifact_expired": False,
        "run_id": 900,
        "run_attempt": 1,
        "workflow_path": ".github/workflows/formal-review-publish.yml",
        "workflow_revision": "f" * 40,
        "run_ref": "refs/heads/main",
        "event": "workflow_dispatch",
        "repository": "randytarampi/dotfiles",
        "repository_id": 1,
        "pr_number": 601,
        "base_sha": BASE,
        "head_sha": HEAD,
        "merge_base_sha": BASE,
        "diff_sha256": hashlib.sha256(api.get_diff("r", 1)).hexdigest(),
        "owner_login": "randytarampi",
        "owner_id": 592216,
        "rerun_actor_login": "randytarampi",
        "rerun_actor_id": 592216,
        "publisher_job": "formal_publish",
        "policy_version": "2026-12-28",
        "signer_login": SIGNER["login"],
        "signer_id": SIGNER["id"],
    }
    called = {}

    def fake_discover(api_arg, **kwargs):
        called["api"] = api_arg
        called["kwargs"] = kwargs
        return [(receipt, verification)]

    monkeypatch.setattr(
        runner.review_receipt_origin,
        "discover_verified_receipts",
        fake_discover,
    )
    receipt_result, _ = run_lane(tmp_path, api, receipt_api=object())
    assert called["kwargs"]["pr_number"] == 601
    assert called["kwargs"]["reviews"] == api.reviews
    assert receipt_result["plan_action"] == "existing"
    assert receipt_result["review_id"] == 99


def test_list_artifacts_pages_without_untrusted_link_host():
    client = runner.GitHubClient("token")
    pages = [
        {"artifacts": [{"id": 1, "name": "a"}] * 100},
        {"artifacts": [{"id": 2, "name": "b"}] * 5},
    ]
    calls = []

    def fake_request(method, url, **kwargs):
        calls.append((method, url))
        page = len(calls)
        return 200, {}, json.dumps(pages[page - 1]).encode("utf-8")

    client._request = fake_request
    items = client.list_artifacts("randytarampi/dotfiles")
    assert len(items) == 105
    assert calls == [
        ("GET", "/repos/randytarampi/dotfiles/actions/artifacts?per_page=100&page=1"),
        ("GET", "/repos/randytarampi/dotfiles/actions/artifacts?per_page=100&page=2"),
    ]


def test_formal_runner_resolves_stacked_pr_base_before_rule_readback():
    source = (ROOT / "scripts" / "lib" / "formal_review_runner.py").read_text(
        encoding="utf-8"
    )
    assert "review_stack.resolve_review_base" in source
    assert "api.list_open_pulls(repository)" in source
    assert "rules_branch = review_stack.resolve_review_base" in source
