"""Tests for review-specific attestation and target-rule readback verifiers."""

import importlib
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "scripts" / "lib") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts" / "lib"))

attestation = importlib.import_module("review_attestation")
rules = importlib.import_module("review_rules_readback")

NOW = datetime(2026, 12, 30, 3, 0, tzinfo=timezone.utc)
HEAD = "a" * 40
BASE = "b" * 40
POLICY = "c" * 40
DIFF = "d" * 64
ARTIFACT = "e" * 64
ARTIFACT_FILE = "1" * 64
ARTIFACT_ID = 700
PROMPT = "f" * 64


def attestation_expected():
    return {
        "repository": "randytarampi/dotfiles",
        "repository_id": 123,
        "pr_number": 42,
        "head_sha": HEAD,
        "base_sha": BASE,
        "diff_sha256": DIFF,
        "artifact_sha256": ARTIFACT,
        "artifact_file_sha256": ARTIFACT_FILE,
        "artifact_id": ARTIFACT_ID,
        "policy_sha": POLICY,
        "method_id": "native-code-review",
        "method_revision": 1,
        "prompt_sha256": PROMPT,
        "producer_run_id": 900,
        "producer_run_attempt": 1,
        "owner_login": "randytarampi",
        "owner_id": 592216,
    }


def attestation_value():
    return {
        "schema_version": 1,
        **attestation_expected(),
        "issued_at": "2026-12-30T02:55:00Z",
        "expires_at": "2026-12-31T02:55:00Z",
    }


def test_valid_attestation_binds_exact_artifact_and_state():
    checked = attestation.validate_attestation(
        attestation_value(), attestation_expected(), NOW
    )
    assert checked["artifact_sha256"] == ARTIFACT
    assert checked["head_sha"] == HEAD


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("artifact_sha256", "0" * 64, "artifact_sha256"),
        ("diff_sha256", "0" * 64, "diff_sha256"),
        ("head_sha", "0" * 40, "head_sha"),
        ("policy_sha", "0" * 40, "policy_sha"),
        ("owner_id", 1, "owner_id"),
        ("producer_run_attempt", 2, "producer_run_attempt"),
        ("method_revision", 2, "method_revision"),
        ("prompt_sha256", "0" * 64, "prompt_sha256"),
    ],
)
def test_attestation_mismatch_fails_closed(field, value, message):
    value_obj = attestation_value()
    value_obj[field] = value
    with pytest.raises(attestation.AttestationError, match=message):
        attestation.validate_attestation(value_obj, attestation_expected(), NOW)


def test_attestation_expiry_and_shape_fail_closed():
    expired = attestation_value()
    expired["issued_at"] = "2026-12-28T02:55:00Z"
    expired["expires_at"] = "2026-12-29T02:55:00Z"
    with pytest.raises(attestation.AttestationError, match="expired"):
        attestation.validate_attestation(expired, attestation_expected(), NOW)
    missing = attestation_value()
    del missing["owner_id"]
    with pytest.raises(attestation.AttestationError, match="missing or unknown"):
        attestation.validate_attestation(missing, attestation_expected(), NOW)
    extra = attestation_value()
    extra["model_claim"] = True
    with pytest.raises(attestation.AttestationError, match="missing or unknown"):
        attestation.validate_attestation(extra, attestation_expected(), NOW)


def technical_ruleset():
    return {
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


def governance_ruleset():
    return {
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


def branch_rules():
    return [
        {
            "type": "pull_request",
            "ruleset_id": 30713643,
            "ruleset_source_type": "Repository",
            "ruleset_source": "randytarampi/dotfiles",
            "parameters": {
                "required_approving_review_count": 1,
                "dismiss_stale_reviews_on_push": True,
                "allowed_merge_methods": ["merge", "squash", "rebase"],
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


class FakeRulesAPI:
    def list_rulesets(self, repository):
        assert repository == "randytarampi/dotfiles"
        return [
            {"id": 30713643, "name": "main-review-governance"},
            {"id": 30713641, "name": "main-technical-integrity"},
        ]

    def get_ruleset(self, repository, ruleset_id):
        assert repository == "randytarampi/dotfiles"
        return governance_ruleset() if ruleset_id == 30713643 else technical_ruleset()

    def get_branch_rules(self, repository, branch):
        assert (repository, branch) == ("randytarampi/dotfiles", "main")
        return branch_rules()


def test_valid_target_rule_readback_hashes_exact_snapshot():
    snapshot = rules.read_and_verify_rules(
        FakeRulesAPI(), "randytarampi/dotfiles", "main"
    )
    assert snapshot["technical_ruleset_id"] == 30713641
    assert snapshot["governance_ruleset_id"] == 30713643
    assert len(snapshot["readback_sha256"]) == 64


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        (
            lambda t, g, b: t.update(
                {"bypass_actors": [{"actor_type": "Integration"}]}
            ),
            "zero bypass",
        ),
        (
            lambda t, g, b: g["bypass_actors"].append({"actor_type": "Integration"}),
            "bypass actors",
        ),
        (
            lambda t, g, b: g["rules"][0]["parameters"].update(
                {"required_approving_review_count": 0}
            ),
            "one approval",
        ),
        (
            lambda t, g, b: g["rules"][0]["parameters"].update(
                {"dismiss_stale_reviews_on_push": False}
            ),
            "stale",
        ),
        (
            lambda t, g, b: t["rules"][3]["parameters"]["required_status_checks"][
                0
            ].update({"integration_id": 999}),
            "integration",
        ),
        (
            lambda t, g, b: t["rules"][3]["parameters"]["required_status_checks"].pop(),
            "incomplete",
        ),
        (lambda t, g, b: t["rules"].pop(0), "missing or duplicates deletion"),
        (lambda t, g, b: t.update({"enforcement": "disabled"}), "not active"),
        (
            lambda t, g, b: t["conditions"]["ref_name"].update(
                {"include": ["refs/heads/main", "refs/heads/dev"]}
            ),
            "main-only",
        ),
        (lambda t, g, b: b.pop(0), "effective branch rules"),
    ],
)
def test_rule_readback_weakness_or_bypass_fails_closed(mutation, message):
    tech = technical_ruleset()
    gov = governance_ruleset()
    effective = branch_rules()
    mutation(tech, gov, effective)
    with pytest.raises(rules.RulesReadbackError, match=message):
        rules.verify_rules_readback(effective, tech, gov, "randytarampi/dotfiles")


def test_rule_readback_missing_or_duplicate_rulesets_fail_closed():
    api = FakeRulesAPI()
    api.list_rulesets = lambda repository: []
    with pytest.raises(rules.RulesReadbackError, match="missing"):
        rules.read_and_verify_rules(api, "randytarampi/dotfiles", "main")
    api.list_rulesets = lambda repository: [
        {"id": 1, "name": "main-review-governance"},
        {"id": 2, "name": "main-review-governance"},
        {"id": 3, "name": "main-technical-integrity"},
    ]
    with pytest.raises(rules.RulesReadbackError, match="duplicate ruleset"):
        rules.read_and_verify_rules(api, "randytarampi/dotfiles", "main")


def test_attestation_expected_context_and_bounded_lifetime_are_strict():
    missing_expected = attestation_expected()
    del missing_expected["owner_id"]
    with pytest.raises(attestation.AttestationError, match="exact bound field set"):
        attestation.validate_attestation(attestation_value(), missing_expected, NOW)
    extra_expected = {**attestation_expected(), "unexpected": "value"}
    with pytest.raises(attestation.AttestationError, match="exact bound field set"):
        attestation.validate_attestation(attestation_value(), extra_expected, NOW)
    bool_schema = attestation_value()
    bool_schema["schema_version"] = True
    with pytest.raises(attestation.AttestationError, match="schema version"):
        attestation.validate_attestation(bool_schema, attestation_expected(), NOW)
    long_lived = attestation_value()
    long_lived["expires_at"] = "2027-01-02T02:55:00Z"
    with pytest.raises(attestation.AttestationError, match="bounded lifetime"):
        attestation.validate_attestation(long_lived, attestation_expected(), NOW)


def test_effective_rule_source_must_match_required_rulesets():
    tech = technical_ruleset()
    gov = governance_ruleset()
    effective = branch_rules()
    effective[0]["ruleset_id"] = 999999
    with pytest.raises(rules.RulesReadbackError, match="required rulesets"):
        rules.verify_rules_readback(effective, tech, gov, "randytarampi/dotfiles")
    effective = branch_rules()
    effective[0]["ruleset_source"] = "other/repo"
    with pytest.raises(rules.RulesReadbackError, match="required rulesets"):
        rules.verify_rules_readback(effective, tech, gov, "randytarampi/dotfiles")
    effective = branch_rules()
    effective[0]["ruleset_id"] = 30713641
    with pytest.raises(rules.RulesReadbackError, match="governance approval"):
        rules.verify_rules_readback(effective, tech, gov, "randytarampi/dotfiles")


def test_missing_technical_pull_request_rule_fails_closed():
    tech = technical_ruleset()
    gov = governance_ruleset()
    effective = [
        rule
        for rule in branch_rules()
        if not (
            rule.get("type") == "pull_request" and rule.get("ruleset_id") == 30713641
        )
    ]
    with pytest.raises(rules.RulesReadbackError, match="technical pull_request"):
        rules.verify_rules_readback(effective, tech, gov, "randytarampi/dotfiles")
