"""Review Envelope v1: untrusted proposal and trusted gate separation."""

import copy
import importlib.util
import json
from pathlib import Path

import pytest

MODULE = Path(__file__).resolve().parents[1] / "review_envelope.py"
spec = importlib.util.spec_from_file_location("review_envelope", MODULE)
envelope = importlib.util.module_from_spec(spec)
spec.loader.exec_module(envelope)

HEAD = "a" * 40


def snapshot(**overrides):
    data = {
        "repository": "randytarampi/dotfiles",
        "pr_number": 487,
        "head_sha": HEAD,
        "base_sha": "b" * 40,
        "current_head_sha": HEAD,
        "current_base_sha": "b" * 40,
        "policy_sha": "c" * 40,
        "diff_sha256": "d" * 64,
        "complete_inventory": True,
        "review_scope_complete": True,
        "protected_paths": False,
        "author_eligible": True,
        "lane_qualified": True,
        "ci_enforced": True,
        "early_code_approval": True,
        "decision_relevant_evidence_complete": True,
        "independent_completeness_verified": True,
        "required_checks": {"ci/required": "success", "security/required": "success"},
    }
    data.update(overrides)
    return data


def result(**overrides):
    body = {
        "schema_version": 1,
        "verdict": "ready",
        "facets": ["engineering"],
        "findings": [],
        "coverage": {"complete": True, "limits": []},
        "body": (
            "## Scope and head\n\nReviewed exact diff.\n\n"
            "## Verified\n\nNo blocker.\n\n"
            "## Limits\n\nNo runtime integration was run."
        ),
        "comments": [],
        "limits": [
            {"text": "Runtime integration not executed", "decision_relevant": False}
        ],
    }
    body.update(overrides)
    return json.dumps(body)


def decide(output=None, trusted=None, *, status="complete"):
    return envelope.admit(
        output if output is not None else result(),
        trusted if trusted is not None else snapshot(),
        observed_status=status,
    )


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


def test_qualified_current_green_review_approves():
    assert decide()["event"] == "APPROVE"


def test_pending_ci_can_approve_only_with_verified_independent_enforcement():
    checks = {"ci/required": "pending", "security/required": "pending"}
    assert decide(trusted=snapshot(required_checks=checks))["event"] == "APPROVE"
    assert (
        decide(trusted=snapshot(required_checks=checks, ci_enforced=False))["event"]
        == "COMMENT"
    )
    assert (
        decide(trusted=snapshot(required_checks=checks, early_code_approval=False))[
            "event"
        ]
        == "COMMENT"
    )


@pytest.mark.parametrize("state", ["unknown", "failure"])
def test_failed_or_unknown_check_prevents_approval(state):
    checks = {"ci/required": state, "security/required": "success"}
    assert decide(trusted=snapshot(required_checks=checks))["event"] == "COMMENT"


def test_unknown_check_enforcement_prevents_approval_even_when_green():
    assert decide(trusted=snapshot(ci_enforced=False))["event"] == "COMMENT"


def test_complete_coverage_with_limits_cannot_approve():
    with pytest.raises(envelope.EnvelopeError, match="coverage limits"):
        decide(
            output=result(
                coverage={
                    "complete": True,
                    "limits": ["Critical changed consumer was not reviewed"],
                }
            )
        )


def test_noncanonical_paths_and_non_string_check_names_are_refused():
    comment = {"path": "docs//a.md", "line": 1, "side": "RIGHT", "body": "x"}
    with pytest.raises(envelope.EnvelopeError, match="canonical"):
        decide(output=result(comments=[comment]))
    finding = blocker()
    finding["path"] = "./scripts/validate.py"
    with pytest.raises(envelope.EnvelopeError, match="canonical"):
        decide(output=result(verdict="not_ready", findings=[finding]))
    with pytest.raises(envelope.EnvelopeError, match="non-empty strings"):
        decide(
            trusted=snapshot(
                required_checks={
                    "ci/required": "success",
                    "security/required": "success",
                    1: "success",
                }
            )
        )


@pytest.mark.parametrize("status", ["timeout", "quota", "skipped", "failed", "missing"])
def test_unavailable_inference_never_produces_a_vote(status):
    assert decide(output="", status=status)["event"] == "NONE"


def test_concrete_blocker_requests_changes_even_with_pending_checks():
    checks = {"ci/required": "pending", "security/required": "pending"}
    proposal = result(verdict="not_ready", findings=[blocker()])
    assert (
        decide(output=proposal, trusted=snapshot(required_checks=checks))["event"]
        == "REQUEST_CHANGES"
    )


def test_incomplete_blocker_does_not_become_a_veto():
    proposal = result(verdict="not_ready", findings=[])
    assert decide(output=proposal)["event"] == "COMMENT"


def test_protected_control_plane_cannot_be_approved():
    assert decide(trusted=snapshot(protected_paths=True))["event"] == "COMMENT"
    proposal = result(verdict="not_ready", findings=[blocker()])
    assert (
        decide(output=proposal, trusted=snapshot(protected_paths=True))["event"]
        == "REQUEST_CHANGES"
    )


@pytest.mark.parametrize(
    "change",
    [
        {"facets": ["mentoring"]},
        {"facets": ["claims-audit"]},
        {"coverage": {"complete": False, "limits": ["Truncated diff"]}},
    ],
)
def test_advisory_or_partial_review_is_nonvoting(change):
    assert decide(output=result(**change))["event"] == "COMMENT"


def test_stale_head_or_base_is_never_posted():
    assert decide(trusted=snapshot(current_head_sha="f" * 40))["event"] == "NONE"
    assert decide(trusted=snapshot(current_base_sha="e" * 40))["event"] == "NONE"


def test_unqualified_author_or_lane_is_nonvoting():
    for key in (
        "author_eligible",
        "lane_qualified",
        "complete_inventory",
        "review_scope_complete",
    ):
        assert decide(trusted=snapshot(**{key: False}))["event"] == "COMMENT"


@pytest.mark.parametrize(
    "raw",
    [
        '{"schema_version":1,"schema_version":1}',
        '{"schema_version":NaN}',
        "not-json",
        "[]",
    ],
)
def test_malformed_or_duplicated_json_is_refused(raw):
    with pytest.raises(envelope.EnvelopeError):
        decide(output=raw)


def test_model_cannot_select_an_actor_event_or_snapshot():
    data = json.loads(result())
    for key, value in (
        ("event", "APPROVE"),
        ("repository", "another/repo"),
        ("head_sha", "f" * 40),
        ("status", "complete"),
    ):
        candidate = copy.deepcopy(data)
        candidate[key] = value
        with pytest.raises(envelope.EnvelopeError):
            decide(output=json.dumps(candidate))


def test_generic_lgtm_without_evidence_sections_is_refused():
    with pytest.raises(envelope.EnvelopeError, match="mandatory evidence sections"):
        decide(
            output=result(body="Looks good to me; no concrete problems were visible.")
        )


def test_ready_with_blocker_is_a_conflicting_verdict():
    with pytest.raises(envelope.EnvelopeError, match="contradicts"):
        decide(output=result(findings=[blocker()]))


def test_bad_finding_and_prompt_marker_are_refused():
    bad = blocker()
    bad["path"] = "../credentials.env"
    with pytest.raises(envelope.EnvelopeError):
        decide(output=result(verdict="not_ready", findings=[bad]))
    with pytest.raises(envelope.EnvelopeError, match="reserved"):
        decide(
            output=result(
                body="Reviewed this change. <!-- agent-review:opencode:v2 -->"
            )
        )


def test_trusted_checks_must_be_present_and_typed():
    with pytest.raises(envelope.EnvelopeError):
        decide(trusted=snapshot(required_checks={"ci/required": "success"}))
    with pytest.raises(envelope.EnvelopeError):
        decide(trusted=snapshot(early_code_approval="yes"))
    with pytest.raises(envelope.EnvelopeError, match="unknown fields"):
        decide(trusted=snapshot(unexpected="trusted-looking"))


@pytest.mark.parametrize(
    "marker",
    [
        "<!-- woofbot-review:v1 key=1 -->",
        "<!-- woofbot-comment:v1 reviewer=x key=1 -->",
        "<!-- woofbot-supersedes:v1 ids=1 -->",
        "<!-- agent-review:opencode:v2 -->",
    ],
)
def test_all_publisher_markers_are_refused(marker):
    with pytest.raises(envelope.EnvelopeError, match="reserved"):
        decide(output=result(body="Reviewed change.\n\n" + marker))


def test_invalid_finding_and_comment_anchors_are_refused():
    bad = blocker()
    bad["path"] = None
    with pytest.raises(envelope.EnvelopeError, match="requires a path"):
        decide(output=result(verdict="not_ready", findings=[bad]))
    comment = {"path": "docs/a.md", "line": 2, "side": "RIGHT", "body": "x"}
    bad_comment = {**comment, "start_line": 3, "start_side": "RIGHT"}
    with pytest.raises(envelope.EnvelopeError, match="exceeds line"):
        decide(output=result(comments=[bad_comment]))


def test_decision_relevant_limit_contradicting_complete_ready_cannot_approve():
    body = (
        "## Scope and head\n\nReviewed exact diff.\n\n"
        "## Verified\n\nNo blocker.\n\n"
        "## Limits\n\nRequired downstream consumer was not inspected."
    )
    proposal = result(
        body=body,
        limits=[
            {
                "text": "Required downstream consumer was not inspected",
                "decision_relevant": True,
            }
        ],
    )
    decision = decide(output=proposal)
    assert decision["event"] == "COMMENT"
    assert decision["reason"] == "decision-relevant limitation declared"


def test_trusted_decision_relevant_evidence_incomplete_prevents_approval():
    decision = decide(trusted=snapshot(decision_relevant_evidence_complete=False))
    assert decision["event"] == "COMMENT"
    assert decision["reason"] == "decision-relevant evidence incomplete"


def test_nonmaterial_limitation_can_coexist_with_complete_review():
    proposal = result(
        limits=[
            {"text": "Runtime integration not executed", "decision_relevant": False}
        ]
    )
    assert decide(output=proposal)["event"] == "APPROVE"


def test_limits_must_declare_typed_decision_relevance():
    with pytest.raises(envelope.EnvelopeError, match="decision_relevant"):
        decide(output=result(limits=["Runtime integration not executed"]))
    with pytest.raises(envelope.EnvelopeError, match="Boolean"):
        decide(
            output=result(
                limits=[
                    {
                        "text": "Runtime integration not executed",
                        "decision_relevant": "no",
                    }
                ]
            )
        )
    with pytest.raises(envelope.EnvelopeError, match="text and decision_relevant"):
        decide(output=result(limits=[{"text": "Runtime integration not executed"}]))


def test_missing_evidence_in_body_needs_independent_completeness_decision():
    body = (
        "## Scope and head\n\nReviewed exact diff.\n\n"
        "## Verified\n\nNo blocker.\n\n"
        "## Limits\n\nRequired downstream consumer was not inspected."
    )
    omitted = result(body=body, limits=[])
    false_label = result(
        body=body,
        limits=[
            {
                "text": "Required downstream consumer was not inspected",
                "decision_relevant": False,
            }
        ],
    )
    for proposal in (omitted, false_label):
        decision = decide(
            output=proposal,
            trusted=snapshot(independent_completeness_verified=False),
        )
        assert decision["event"] == "COMMENT"
        assert decision["reason"] == "independent completeness decision unresolved"


def test_independent_completeness_flag_alone_prevents_approval():
    decision = decide(trusted=snapshot(independent_completeness_verified=False))
    assert decision["event"] == "COMMENT"
    assert decision["reason"] == "independent completeness decision unresolved"
