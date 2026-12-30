"""Authoritative effective branch-rule readback validation.

Uses GitHub's effective branch-rules endpoint (available to normal repository
read credentials; no administration credential required). It validates the
layered technical and governance ruleset IDs, sources, required checks and
approval constraints. Bypass-actor configuration is not returned by this
endpoint; it is owner-checkpointed separately and ruleset drift is detected
through the effective ruleset IDs/rule shapes at admission and before POST.
"""

from __future__ import annotations

import hashlib
import json

REQUIRED_CONTEXTS = ("ci/required", "security/required")
EXPECTED_INTEGRATION_ID = 15368
EXPECTED_TECHNICAL_RULESET_ID = 30713641
EXPECTED_GOVERNANCE_RULESET_ID = 30713643


class RulesReadbackError(ValueError):
    """Effective branch rules are unavailable, ambiguous or weaker than required."""


def _rule_params(rule: dict) -> dict:
    params = rule.get("parameters")
    return params if isinstance(params, dict) else {}


def _rules_by_key(rules: list[dict]) -> dict[tuple[str, int], dict]:
    if not isinstance(rules, list):
        raise RulesReadbackError("rules must be a list")
    grouped: dict[tuple[str, int], dict] = {}
    for rule in rules:
        if not isinstance(rule, dict) or not isinstance(rule.get("type"), str):
            raise RulesReadbackError("rule entry is malformed")
        ruleset_id = rule.get("ruleset_id")
        if type(ruleset_id) is not int or ruleset_id <= 0:
            raise RulesReadbackError("effective rule ruleset_id is invalid")
        if (
            rule.get("ruleset_source_type") != "Repository"
            or rule.get("ruleset_source") != "randytarampi/dotfiles"
        ):
            raise RulesReadbackError(
                "effective rule source is not the trusted repository"
            )
        key = (rule["type"], ruleset_id)
        if key in grouped:
            raise RulesReadbackError("duplicate effective rule for " + rule["type"])
        grouped[key] = rule
    return grouped


def verify_rules_readback(
    branch_rules: list[dict],
    repository: str,
    *,
    technical_ruleset_id: int = EXPECTED_TECHNICAL_RULESET_ID,
    governance_ruleset_id: int = EXPECTED_GOVERNANCE_RULESET_ID,
) -> dict:
    """Validate the effective rules returned for the target branch."""
    if repository != "randytarampi/dotfiles":
        raise RulesReadbackError("unexpected target repository")
    grouped = _rules_by_key(branch_rules)
    allowed_ids = {technical_ruleset_id, governance_ruleset_id}
    for rule in branch_rules:
        if rule.get("ruleset_id") not in allowed_ids:
            raise RulesReadbackError("effective rule is not from required rulesets")
    for required in ("deletion", "non_fast_forward", "required_status_checks"):
        key = (required, technical_ruleset_id)
        if key not in grouped:
            raise RulesReadbackError(
                "technical ruleset missing or duplicates " + required
            )
    tech_pr_key = ("pull_request", technical_ruleset_id)
    gov_pr_key = ("pull_request", governance_ruleset_id)
    if tech_pr_key not in grouped:
        raise RulesReadbackError("technical pull_request rule is missing")
    if gov_pr_key not in grouped:
        raise RulesReadbackError("governance approval rule is missing")
    tech_params = _rule_params(grouped[tech_pr_key])
    gov_params = _rule_params(grouped[gov_pr_key])
    if (
        tech_params.get("required_approving_review_count") != 0
        or tech_params.get("dismiss_stale_reviews_on_push") is not True
    ):
        raise RulesReadbackError("technical pull_request rule is weaker than expected")
    if (
        gov_params.get("required_approving_review_count") != 1
        or gov_params.get("dismiss_stale_reviews_on_push") is not True
    ):
        raise RulesReadbackError(
            "governance must require exactly one approval with stale dismissal"
        )
    if (
        gov_params.get("require_code_owner_review") is not False
        or gov_params.get("require_last_push_approval") is not False
    ):
        raise RulesReadbackError("unexpected governance approval constraint changed")
    if set(gov_params.get("allowed_merge_methods") or []) != {
        "merge",
        "squash",
        "rebase",
    }:
        raise RulesReadbackError("governance merge methods changed")
    status_params = _rule_params(
        grouped[("required_status_checks", technical_ruleset_id)]
    )
    checks = status_params.get("required_status_checks")
    if not isinstance(checks, list) or len(checks) != len(REQUIRED_CONTEXTS):
        raise RulesReadbackError("technical required status checks are incomplete")
    contexts: dict[str, object] = {}
    for item in checks:
        if not isinstance(item, dict):
            raise RulesReadbackError("required status check entry is malformed")
        context = item.get("context")
        if context in contexts:
            raise RulesReadbackError("duplicate required status check")
        contexts[context] = item.get("integration_id")
    for context in REQUIRED_CONTEXTS:
        if contexts.get(context) != EXPECTED_INTEGRATION_ID:
            raise RulesReadbackError(
                "required status check missing or wrong integration: " + context
            )
    if status_params.get("strict_required_status_checks_policy") is False:
        pass
    elif status_params.get("strict_required_status_checks_policy") is not None:
        raise RulesReadbackError("unexpected strict status check policy change")
    snapshot = {
        "technical_ruleset_id": technical_ruleset_id,
        "governance_ruleset_id": governance_ruleset_id,
        "effective_branch_rules": branch_rules,
        "bypass_actor_verification": "owner-checkpoint",
    }
    encoded = json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode()
    snapshot["readback_sha256"] = hashlib.sha256(encoded).hexdigest()
    return snapshot


def read_and_verify_rules(api: object, repository: str, branch: str) -> dict:
    """Fetch effective branch rules through a bounded read-only API object."""
    branch_rules = api.get_branch_rules(repository, branch)
    return verify_rules_readback(branch_rules, repository)
