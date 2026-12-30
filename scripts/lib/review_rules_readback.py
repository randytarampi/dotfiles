"""Authoritative target-rule readback validation.

Uses GitHub ruleset and effective branch-rule readbacks through a bounded API
object. It fails closed on missing, duplicate, wrong-source, weaker or bypassed
technical/governance rules; it cannot rely on repository conventions alone.
"""

from __future__ import annotations

import hashlib
import json

REQUIRED_CONTEXTS = ("ci/required", "security/required")
EXPECTED_INTEGRATION_ID = 15368
EXPECTED_GOVERNANCE_BYPASS = [
    {"actor_id": 592216, "actor_type": "User", "bypass_mode": "pull_request"}
]


class RulesReadbackError(ValueError):
    """Target rules are unavailable, ambiguous or weaker than required."""


def _rules_by_type(rules: list[dict]) -> dict[str, list[dict]]:
    if not isinstance(rules, list):
        raise RulesReadbackError("rules must be a list")
    grouped: dict[str, list[dict]] = {}
    for rule in rules:
        if not isinstance(rule, dict) or not isinstance(rule.get("type"), str):
            raise RulesReadbackError("rule entry is malformed")
        grouped.setdefault(rule["type"], []).append(rule)
    return grouped


def _check_scope(ruleset: dict, *, name: str) -> dict:
    if not isinstance(ruleset, dict):
        raise RulesReadbackError("ruleset readback is invalid")
    if ruleset.get("name") != name:
        raise RulesReadbackError("ruleset name does not match expected " + name)
    if ruleset.get("target") != "branch" or ruleset.get("enforcement") != "active":
        raise RulesReadbackError("ruleset is not active for branches")
    conditions = (ruleset.get("conditions") or {}).get("ref_name") or {}
    if conditions.get("include") != ["refs/heads/main"] or conditions.get("exclude"):
        raise RulesReadbackError("ruleset ref scope is not main-only")
    return ruleset


def verify_rules_readback(
    branch_rules: list[dict],
    technical_ruleset: dict,
    governance_ruleset: dict,
    repository: str,
) -> dict:
    """Validate exact layered rulesets and effective branch rules."""
    tech = _check_scope(technical_ruleset, name="main-technical-integrity")
    gov = _check_scope(governance_ruleset, name="main-review-governance")
    if tech.get("bypass_actors") != []:
        raise RulesReadbackError("technical ruleset must have zero bypass actors")
    if gov.get("bypass_actors") != EXPECTED_GOVERNANCE_BYPASS:
        raise RulesReadbackError(
            "governance ruleset bypass actors are not the exact owner User PR-only exception"
        )
    tech_rules = _rules_by_type(tech.get("rules"))
    gov_rules = _rules_by_type(gov.get("rules"))
    for required in (
        "deletion",
        "non_fast_forward",
        "pull_request",
        "required_status_checks",
    ):
        if len(tech_rules.get(required, [])) != 1:
            raise RulesReadbackError(
                "technical ruleset missing or duplicates " + required
            )
    status_params = tech_rules["required_status_checks"][0].get("parameters") or {}
    checks = status_params.get("required_status_checks")
    if not isinstance(checks, list) or len(checks) != len(REQUIRED_CONTEXTS):
        raise RulesReadbackError("technical required status checks are incomplete")
    contexts = {}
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
    if status_params.get("strict_required_status_checks_policy") is not False:
        raise RulesReadbackError("unexpected strict status check policy change")
    if len(gov_rules.get("pull_request", [])) != 1:
        raise RulesReadbackError(
            "governance ruleset missing or duplicates pull_request"
        )
    gov_params = gov_rules["pull_request"][0].get("parameters") or {}
    if gov_params.get("required_approving_review_count") != 1:
        raise RulesReadbackError("governance requires exactly one approval")
    if gov_params.get("dismiss_stale_reviews_on_push") is not True:
        raise RulesReadbackError("governance must dismiss stale reviews on push")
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
    tech_id = tech.get("id")
    gov_id = gov.get("id")
    if type(tech_id) is not int or type(gov_id) is not int:
        raise RulesReadbackError("ruleset IDs are missing")
    effective = _rules_by_type(branch_rules)
    for rule in branch_rules:
        if not isinstance(rule, dict):
            raise RulesReadbackError("effective branch rule is malformed")
        if (
            rule.get("ruleset_source_type") != "Repository"
            or rule.get("ruleset_source") != repository
            or rule.get("ruleset_id") not in (tech_id, gov_id)
        ):
            raise RulesReadbackError(
                "effective branch rule does not originate from the required rulesets"
            )
    for required in (
        "deletion",
        "non_fast_forward",
        "pull_request",
        "required_status_checks",
    ):
        if not effective.get(required):
            raise RulesReadbackError("effective branch rules missing " + required)
    for required in ("deletion", "non_fast_forward", "required_status_checks"):
        if not all(rule.get("ruleset_id") == tech_id for rule in effective[required]):
            raise RulesReadbackError(
                "effective technical rule does not originate from technical ruleset"
            )
    effective_checks = {}
    for rule in effective["required_status_checks"]:
        for item in (rule.get("parameters") or {}).get("required_status_checks") or []:
            if isinstance(item, dict):
                effective_checks[item.get("context")] = item.get("integration_id")
    for context in REQUIRED_CONTEXTS:
        if effective_checks.get(context) != EXPECTED_INTEGRATION_ID:
            raise RulesReadbackError("effective branch rules missing check " + context)
    technical_pr = [
        rule for rule in effective["pull_request"] if rule.get("ruleset_id") == tech_id
    ]
    governance_pr = [
        rule for rule in effective["pull_request"] if rule.get("ruleset_id") == gov_id
    ]
    if not technical_pr or not any(
        (rule.get("parameters") or {}).get("required_approving_review_count") == 0
        and (rule.get("parameters") or {}).get("dismiss_stale_reviews_on_push") is True
        for rule in technical_pr
    ):
        raise RulesReadbackError(
            "effective technical pull_request rule is missing or weakened"
        )
    if not governance_pr or not any(
        (rule.get("parameters") or {}).get("required_approving_review_count") == 1
        and (rule.get("parameters") or {}).get("dismiss_stale_reviews_on_push") is True
        for rule in governance_pr
    ):
        raise RulesReadbackError(
            "effective branch rules do not enforce one governance approval"
        )
    snapshot = {
        "technical_ruleset_id": tech.get("id"),
        "governance_ruleset_id": gov.get("id"),
        "technical_ruleset": tech,
        "governance_ruleset": gov,
        "effective_branch_rules": branch_rules,
    }
    encoded = json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode()
    snapshot["readback_sha256"] = hashlib.sha256(encoded).hexdigest()
    return snapshot


def read_and_verify_rules(api: object, repository: str, branch: str) -> dict:
    """Fetch ruleset and effective branch rules through a bounded API object."""
    rulesets = api.list_rulesets(repository)
    if not isinstance(rulesets, list):
        raise RulesReadbackError("ruleset list readback is invalid")
    by_name = {}
    for item in rulesets:
        if isinstance(item, dict) and isinstance(item.get("name"), str):
            if item["name"] in by_name:
                raise RulesReadbackError("duplicate ruleset name in readback")
            by_name[item["name"]] = item
    tech_summary = by_name.get("main-technical-integrity")
    gov_summary = by_name.get("main-review-governance")
    if not isinstance(tech_summary, dict) or not isinstance(gov_summary, dict):
        raise RulesReadbackError("required layered rulesets are missing")
    tech = api.get_ruleset(repository, tech_summary.get("id"))
    gov = api.get_ruleset(repository, gov_summary.get("id"))
    branch_rules = api.get_branch_rules(repository, branch)
    return verify_rules_readback(branch_rules, tech, gov, repository)
