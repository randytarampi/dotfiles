"""Trusted signer registry, adapter snapshot and publication request tests."""

import copy
import importlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "scripts" / "lib") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts" / "lib"))

pub = importlib.import_module("review_publication")
env = importlib.import_module("review_envelope")

HEAD = "a" * 40
BASE = "b" * 40
PAYLOAD = {
    "event": "APPROVE",
    "body": (
        "## Scope and head\n\nReviewed exact diff.\n\n"
        "## Verified\n\nNo blocker.\n\n"
        "## Limits\n\nRuntime integration not executed."
    ),
}


def context(**overrides):
    data = {
        "repository": "randytarampi/dotfiles",
        "pr_number": 600,
        "head_sha": HEAD,
        "base_sha": BASE,
        "current_head_sha": HEAD,
        "current_base_sha": BASE,
        "policy_sha": "c" * 40,
        "diff_sha256": "d" * 64,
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
        "early_code_approval_requested": True,
        "decision_relevant_evidence_complete": True,
        "independent_completeness_verified": True,
    }
    data.update(overrides)
    return data


def model_result(**overrides):
    data = {
        "schema_version": 1,
        "verdict": "ready",
        "facets": ["engineering"],
        "findings": [],
        "coverage": {"complete": True, "limits": []},
        "body": PAYLOAD["body"],
        "comments": [],
        "limits": [
            {"text": "Runtime integration not executed", "decision_relevant": False}
        ],
    }
    data.update(overrides)
    return json.dumps(data)


def blocker():
    return {
        "id": "cred-validation",
        "severity": "blocker",
        "path": "scripts/validate.py",
        "line": 10,
        "failure": "Credentials overwrite unmanaged state",
        "evidence": "Validation happens after the file write",
        "correction": "Validate every input before writing",
        "verification": "Execute the negative idempotency fixture",
    }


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


def dormant_registry():
    registry = copy.deepcopy(pub.load_registry())
    for lane in registry["lanes"]:
        lane["mode"] = "off"
        lane["qualified"] = False
        lane["capabilities"] = {
            "formal_approval": False,
            "formal_request_changes": False,
            "early_code_approval": False,
        }
    return pub.validate_registry(registry)


def test_registry_loads_expected_independent_lanes_active():
    registry = pub.load_registry()
    assert registry["schema_version"] == 1
    assert [lane["lane_id"] for lane in registry["lanes"]] == [
        "opencode",
        "junie",
        "gemini",
        "woofdy",
    ]
    expected = {
        "opencode": (
            "opencode-randytarampi-ca",
            5458161,
            347518997,
            "native-code-review",
            "native",
        ),
        "junie": (
            "junie-randytarampi-ca",
            5458114,
            347516930,
            "native-code-review",
            "native",
        ),
        "gemini": (
            "gemini-randytarampi-ca",
            5458181,
            347520104,
            "native-code-review",
            "native",
        ),
        "woofdy": (
            "woofdy-randytarampi-ca",
            6465733,
            375585827,
            "randy-review",
            "canonical",
        ),
    }
    for lane in registry["lanes"]:
        slug, app_id, bot_id, method_id, method_kind = expected[lane["lane_id"]]
        assert lane["method"] == {
            "id": method_id,
            "revision": 1,
            "kind": method_kind,
        }
        assert lane["role"] == "independent"
        assert lane["app"]["slug"] == slug
        assert lane["app"]["app_id"] == app_id
        assert lane["app"]["bot_id"] == bot_id
        assert lane["app"]["bot_login"] == slug + "[bot]"
        if lane["lane_id"] == "junie":
            assert lane["mode"] == "off"
            assert lane["qualified"] is False
            assert not any(lane["capabilities"].values())
        else:
            assert lane["mode"] == "formal"
            assert lane["qualified"] is True
            assert lane["capabilities"] == {
                "formal_approval": True,
                "formal_request_changes": True,
                "early_code_approval": False,
            }


def test_registry_validation_rejects_invalid_and_unescaped_configs(tmp_path):
    registry = dormant_registry()
    bad = copy.deepcopy(registry)
    bad["lanes"][0]["mode"] = "formal"
    with pytest.raises(pub.PublicationError, match="qualified"):
        pub.validate_registry(bad)
    bad = copy.deepcopy(registry)
    bad["lanes"][0]["capabilities"]["formal_approval"] = True
    with pytest.raises(pub.PublicationError, match="non-formal"):
        pub.validate_registry(bad)
    bad = copy.deepcopy(registry)
    bad["lanes"][0]["app"]["bot_login"] = "wrong[bot]"
    with pytest.raises(pub.PublicationError, match="bot_login"):
        pub.validate_registry(bad)
    bad = copy.deepcopy(registry)
    bad["lanes"][1]["app"]["app_id"] = bad["lanes"][0]["app"]["app_id"]
    with pytest.raises(pub.PublicationError, match="duplicated App"):
        pub.validate_registry(bad)
    bad = copy.deepcopy(registry)
    bad["lanes"][1]["lane_id"] = bad["lanes"][0]["lane_id"]
    with pytest.raises(pub.PublicationError, match="duplicated lane_id"):
        pub.validate_registry(bad)
    duplicate = tmp_path / "dup.json"
    duplicate.write_text('{"schema_version":1,"schema_version":1}')
    with pytest.raises(pub.PublicationError, match="duplicate JSON"):
        pub.load_registry(duplicate)


def test_load_registry_rejects_missing_or_invalid_json(tmp_path):
    with pytest.raises(pub.PublicationError, match="could not read"):
        pub.load_registry(tmp_path / "missing.json")
    bad = tmp_path / "bad.json"
    bad.write_text("not-json")
    with pytest.raises(pub.PublicationError, match="strict JSON"):
        pub.load_registry(bad)


def test_build_snapshot_matches_envelope_contract_and_excludes_self_author():
    registry = dormant_registry()
    snapshot = pub.build_snapshot(registry, "opencode", context=context())
    assert set(snapshot) == env.TRUSTED_KEYS
    assert snapshot["lane_qualified"] is False
    assert snapshot["early_code_approval"] is False
    assert snapshot["author_eligible"] is True

    lane = pub.lane_for(registry, "opencode")
    self_login = pub.build_snapshot(
        registry,
        "opencode",
        context=context(author_login=lane["app"]["bot_login"]),
    )
    assert self_login["author_eligible"] is False
    self_id = pub.build_snapshot(
        registry,
        "opencode",
        context=context(author_id=lane["app"]["bot_id"]),
    )
    assert self_id["author_eligible"] is False


def test_build_snapshot_requires_authorized_trigger_and_typed_context():
    registry = pub.load_registry()
    with pytest.raises(pub.PublicationError, match="trigger is not authorized"):
        pub.build_snapshot(
            registry,
            "opencode",
            context=context(trigger_authorized=False),
        )
    with pytest.raises(pub.PublicationError, match="missing or unknown"):
        bad = context()
        del bad["ci_enforced"]
        pub.build_snapshot(registry, "opencode", context=bad)
    with pytest.raises(pub.PublicationError, match="Boolean"):
        pub.build_snapshot(
            registry,
            "opencode",
            context=context(protected_paths="no"),
        )


def test_formal_snapshot_qualification_and_early_policy_composition():
    registry = formal_registry()
    snapshot = pub.build_snapshot(registry, "opencode", context=context())
    assert snapshot["lane_qualified"] is True
    assert snapshot["early_code_approval"] is True
    no_early = pub.build_snapshot(
        registry,
        "opencode",
        context=context(early_code_approval_requested=False),
    )
    assert no_early["early_code_approval"] is False


def test_unqualified_lane_never_requests_approval_or_veto():
    registry = dormant_registry()
    for output in (
        model_result(),
        model_result(verdict="not_ready", findings=[blocker()]),
    ):
        result = pub.propose_publication(
            registry,
            lane_id="opencode",
            model_output=output,
            observed_status="complete",
            context=context(),
            observed_actor_login="opencode-randytarampi-ca[bot]",
            observed_actor_id=347518997,
        )
        assert result["event"] == "NONE"
        assert result["request"] is None
        assert result["reason"]


def test_qualified_formal_lane_builds_deterministic_approval_request():
    registry = formal_registry()
    result = pub.propose_publication(
        registry,
        lane_id="opencode",
        model_output=model_result(),
        observed_status="complete",
        context=context(),
        observed_actor_login="opencode-randytarampi-ca[bot]",
        observed_actor_id=347518997,
    )
    assert result["event"] == "APPROVE"
    assert result["signer"] == "opencode-randytarampi-ca[bot]"
    request = result["request"]
    assert request["event"] == "APPROVE"
    assert request["commit_id"] == HEAD
    body = request["body"]
    assert "## Decision" in body
    assert "- Event: APPROVE" in body
    assert "opencode-randytarampi-ca" in body
    assert "Reviewed head: " + HEAD in body
    assert "## Structured findings" in body
    assert "Runtime integration not executed" in body
    assert "<!--" not in body


def test_request_changes_requires_capability_and_blocker():
    registry = formal_registry()
    output = model_result(verdict="not_ready", findings=[blocker()])
    result = pub.propose_publication(
        registry,
        lane_id="opencode",
        model_output=output,
        observed_status="complete",
        context=context(),
        observed_actor_login="opencode-randytarampi-ca[bot]",
        observed_actor_id=347518997,
    )
    assert result["event"] == "REQUEST_CHANGES"
    assert result["request"]["event"] == "REQUEST_CHANGES"
    assert "cred-validation" in result["request"]["body"]

    registry["lanes"][0]["capabilities"]["formal_request_changes"] = False
    limited = pub.validate_registry(registry)
    result = pub.propose_publication(
        limited,
        lane_id="opencode",
        model_output=output,
        observed_status="complete",
        context=context(),
        observed_actor_login="opencode-randytarampi-ca[bot]",
        observed_actor_id=347518997,
    )
    assert result["event"] == "NONE"
    assert result["request"] is None


def test_actor_mismatch_stale_snapshot_and_protected_paths_never_approve():
    registry = formal_registry()
    wrong_actor = pub.propose_publication(
        registry,
        lane_id="opencode",
        model_output=model_result(),
        observed_status="complete",
        context=context(),
        observed_actor_login="junie-randytarampi-ca[bot]",
        observed_actor_id=347516930,
    )
    assert wrong_actor["event"] == "NONE"
    assert wrong_actor["reason"] == "signer identity mismatch"
    stale = pub.propose_publication(
        registry,
        lane_id="opencode",
        model_output=model_result(),
        observed_status="complete",
        context=context(current_head_sha="f" * 40),
        observed_actor_login="opencode-randytarampi-ca[bot]",
        observed_actor_id=347518997,
    )
    assert stale["event"] == "NONE"
    protected = pub.propose_publication(
        registry,
        lane_id="opencode",
        model_output=model_result(),
        observed_status="complete",
        context=context(protected_paths=True),
        observed_actor_login="opencode-randytarampi-ca[bot]",
        observed_actor_id=347518997,
    )
    assert protected["event"] == "COMMENT"
    assert protected["request"]["event"] == "COMMENT"


def test_failed_or_pending_checks_and_unavailable_status_remain_nonvoting():
    registry = formal_registry()
    failed = pub.propose_publication(
        registry,
        lane_id="opencode",
        model_output=model_result(),
        observed_status="complete",
        context=context(
            required_checks={
                "ci/required": "failure",
                "security/required": "success",
            }
        ),
        observed_actor_login="opencode-randytarampi-ca[bot]",
        observed_actor_id=347518997,
    )
    assert failed["event"] == "COMMENT"
    assert "failed or unknown" in failed["reason"]
    timeout = pub.propose_publication(
        registry,
        lane_id="opencode",
        model_output=None,
        observed_status="timeout",
        context=context(),
        observed_actor_login="opencode-randytarampi-ca[bot]",
        observed_actor_id=347518997,
    )
    assert timeout["event"] == "NONE"
    assert timeout["request"] is None


def test_advisory_lane_can_publish_comment_only():
    registry = dormant_registry()
    registry["lanes"][0]["mode"] = "advisory"
    registry = pub.validate_registry(registry)
    result = pub.propose_publication(
        registry,
        lane_id="opencode",
        model_output=model_result(),
        observed_status="complete",
        context=context(),
        observed_actor_login="opencode-randytarampi-ca[bot]",
        observed_actor_id=347518997,
    )
    assert result["event"] == "COMMENT"
    assert result["request"]["event"] == "COMMENT"


def test_renderer_preserves_coverage_limits_order_and_bounds():
    registry = formal_registry()
    result = pub.propose_publication(
        registry,
        lane_id="opencode",
        model_output=model_result(),
        observed_status="complete",
        context=context(),
        observed_actor_login="opencode-randytarampi-ca[bot]",
        observed_actor_id=347518997,
    )
    body = result["request"]["body"]
    assert "## Coverage limits" in body
    assert "## Declared limits" in body
    parsed = env.parse_model_result(model_result())
    assert result["request"]["body"] == pub.render_review_body(
        {
            "event": result["event"],
            "reason": result["reason"],
            "result": parsed,
        },
        pub.lane_for(registry, "opencode"),
        registry,
        pub.build_snapshot(registry, "opencode", context=context()),
    )
    huge = {
        "body": "x" * 60_001,
        "findings": [],
        "limits": [],
        "coverage": {"complete": True, "limits": []},
    }
    with pytest.raises(pub.PublicationError, match="publication limit"):
        pub.render_review_body(
            {"event": "COMMENT", "reason": "test", "result": huge},
            pub.lane_for(registry, "opencode"),
            registry,
            pub.build_snapshot(registry, "opencode", context=context()),
        )
    marker = {
        "body": "## Scope and head\n\n<!-- agent-review:test -->",
        "findings": [],
        "limits": [],
        "coverage": {"complete": True, "limits": []},
    }
    with pytest.raises(pub.PublicationError, match="reserved marker"):
        pub.render_review_body(
            {"event": "COMMENT", "reason": "test", "result": marker},
            pub.lane_for(registry, "opencode"),
            registry,
            pub.build_snapshot(registry, "opencode", context=context()),
        )


def test_renderer_sorts_findings_keeps_coverage_limits_and_counts_utf8_bytes():
    registry = formal_registry()
    snapshot = pub.build_snapshot(registry, "opencode", context=context())
    lane = pub.lane_for(registry, "opencode")
    result = {
        "body": "## Scope and head\n\nReviewed.",
        "findings": [{"id": "z-last"}, {"id": "a-first"}],
        "limits": [],
        "coverage": {"complete": False, "limits": ["coverage-note-α"]},
    }
    rendered = pub.render_review_body(
        {"event": "COMMENT", "reason": "test", "result": result},
        lane,
        registry,
        snapshot,
    )
    assert rendered.index('"a-first"') < rendered.index('"z-last"')
    assert "coverage-note-α" in rendered
    utf8_huge = {
        "body": "é" * 30_001,
        "findings": [],
        "limits": [],
        "coverage": {"complete": True, "limits": []},
    }
    with pytest.raises(pub.PublicationError, match="publication limit"):
        pub.render_review_body(
            {"event": "COMMENT", "reason": "test", "result": utf8_huge},
            lane,
            registry,
            snapshot,
        )
