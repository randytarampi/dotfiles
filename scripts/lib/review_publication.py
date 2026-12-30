"""Trusted review-publication registry, adapter snapshot and request builder.

Pure side-effect-free source contract. No network/GitHub calls or workflow
wiring; B1b integration must call this only from a trusted publisher after
verifying the actual run/App token identity and exact current snapshot.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from review_envelope import MARKER, admit

REGISTRY_PATH = (
    Path(__file__).resolve().parents[2] / "configs/review/review-signers.json"
)
MAX_PUBLICATION_BODY_BYTES = 60_000
EVENTS = ("COMMENT", "APPROVE", "REQUEST_CHANGES")
MODES = ("off", "advisory", "formal")
ROLES = ("independent", "owner_authority")
KINDS = ("canonical", "native")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
ENV_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
REGISTRY_KEYS = frozenset({"schema_version", "policy_revision", "lanes"})
LANE_KEYS = frozenset(
    {
        "lane_id",
        "method",
        "role",
        "app",
        "triggers",
        "allowed_events",
        "capabilities",
        "mode",
        "qualified",
        "credentials",
    }
)
METHOD_KEYS = frozenset({"id", "revision", "kind"})
APP_KEYS = frozenset({"slug", "app_id", "client_id", "bot_login", "bot_id"})
TRIGGER_KEYS = frozenset({"labels", "mentions"})
CAPABILITY_KEYS = frozenset(
    {"formal_approval", "formal_request_changes", "early_code_approval"}
)
CREDENTIAL_REQUIRED_KEYS = frozenset(
    {"token_action", "client_id_var", "private_key_secret"}
)
CREDENTIAL_OPTIONAL_KEYS = frozenset({"app_id_var"})
CREDENTIAL_KEYS = CREDENTIAL_REQUIRED_KEYS | CREDENTIAL_OPTIONAL_KEYS
CONTEXT_REQUIRED_KEYS = frozenset(
    {
        "repository",
        "pr_number",
        "head_sha",
        "base_sha",
        "current_head_sha",
        "current_base_sha",
        "policy_sha",
        "diff_sha256",
        "complete_inventory",
        "review_scope_complete",
        "protected_paths",
        "author_login",
        "author_id",
        "trigger_authorized",
        "required_checks",
        "ci_enforced",
        "early_code_approval_requested",
        "decision_relevant_evidence_complete",
        "independent_completeness_verified",
    }
)


class PublicationError(ValueError):
    """Registry, trigger, identity or publication context is not trusted."""


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise PublicationError("duplicate JSON property in review registry")
        result[key] = value
    return result


def _text(value: object, field: str, *, limit: int = 200) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise PublicationError(field + " is missing or invalid")
    if any(ord(char) < 32 for char in value):
        raise PublicationError(field + " contains control characters")
    return value


def _positive_int(value: object, field: str) -> int:
    if type(value) is not int or value <= 0:
        raise PublicationError(field + " must be a positive integer")
    return value


def _text_list(value: object, field: str) -> list[str]:
    if not isinstance(value, list) or not value:
        raise PublicationError(field + " must be a nonempty list")
    if any(not isinstance(item, str) or not item.strip() for item in value):
        raise PublicationError(field + " contains an invalid entry")
    if len(set(value)) != len(value):
        raise PublicationError(field + " contains duplicate entries")
    return value


def _validate_lane(lane: object) -> dict:
    if not isinstance(lane, dict) or set(lane) != LANE_KEYS:
        raise PublicationError("lane has missing or unknown fields")
    lane_id = _text(lane.get("lane_id"), "lane_id", limit=80)
    if not SLUG_RE.fullmatch(lane_id):
        raise PublicationError("lane_id must be a lowercase slug")
    method = lane.get("method")
    if not isinstance(method, dict) or set(method) != METHOD_KEYS:
        raise PublicationError("lane method has missing or unknown fields")
    _text(method.get("id"), "method id", limit=80)
    if not SLUG_RE.fullmatch(method["id"]):
        raise PublicationError("method id must be a lowercase slug")
    _positive_int(method.get("revision"), "method revision")
    if method.get("kind") not in KINDS:
        raise PublicationError("method kind is invalid")
    if lane.get("role") not in ROLES:
        raise PublicationError("lane role is invalid")
    app = lane.get("app")
    if not isinstance(app, dict) or set(app) != APP_KEYS:
        raise PublicationError("lane app has missing or unknown fields")
    slug = _text(app.get("slug"), "app slug", limit=80)
    if not SLUG_RE.fullmatch(slug):
        raise PublicationError("app slug is invalid")
    _positive_int(app.get("app_id"), "app_id")
    _positive_int(app.get("bot_id"), "bot_id")
    _text(app.get("client_id"), "client_id", limit=80)
    if app.get("bot_login") != slug + "[bot]":
        raise PublicationError("app bot_login must match slug[bot]")
    triggers = lane.get("triggers")
    if not isinstance(triggers, dict) or set(triggers) != TRIGGER_KEYS:
        raise PublicationError("lane triggers have missing or unknown fields")
    _text_list(triggers.get("labels"), "trigger labels")
    _text_list(triggers.get("mentions"), "trigger mentions")
    events = lane.get("allowed_events")
    if (
        not isinstance(events, list)
        or not events
        or len(set(events)) != len(events)
        or any(event not in EVENTS for event in events)
    ):
        raise PublicationError("allowed_events is invalid")
    capabilities = lane.get("capabilities")
    if not isinstance(capabilities, dict) or set(capabilities) != CAPABILITY_KEYS:
        raise PublicationError("lane capabilities have missing or unknown fields")
    for key in CAPABILITY_KEYS:
        if type(capabilities.get(key)) is not bool:
            raise PublicationError("capability " + key + " must be Boolean")
    mode = lane.get("mode")
    if mode not in MODES:
        raise PublicationError("lane mode is invalid")
    if type(lane.get("qualified")) is not bool:
        raise PublicationError("lane qualified must be Boolean")
    if mode == "formal" and not lane["qualified"]:
        raise PublicationError("formal mode requires a qualified lane")
    if mode != "formal" and any(capabilities.values()):
        raise PublicationError("non-formal lane cannot enable formal capabilities")
    credentials = lane.get("credentials")
    if (
        not isinstance(credentials, dict)
        or not CREDENTIAL_REQUIRED_KEYS <= set(credentials) <= CREDENTIAL_KEYS
    ):
        raise PublicationError("lane credentials have missing or unknown fields")
    _text(credentials.get("token_action"), "token action", limit=120)
    for key in sorted(set(credentials)):
        if key == "token_action":
            continue
        value = _text(credentials.get(key), "credential reference", limit=120)
        if not ENV_RE.fullmatch(value):
            raise PublicationError("credential reference must be an env-style name")
    return lane


def validate_registry(data: object) -> dict:
    if not isinstance(data, dict) or set(data) != REGISTRY_KEYS:
        raise PublicationError("registry has missing or unknown fields")
    if type(data.get("schema_version")) is not int or data["schema_version"] != 1:
        raise PublicationError("unsupported registry schema version")
    _text(data.get("policy_revision"), "policy_revision", limit=40)
    lanes = data.get("lanes")
    if not isinstance(lanes, list) or not lanes:
        raise PublicationError("registry lanes are missing")
    seen_lanes: set[str] = set()
    seen_app_ids: set[int] = set()
    seen_bot_ids: set[int] = set()
    for lane in lanes:
        checked = _validate_lane(lane)
        if checked["lane_id"] in seen_lanes:
            raise PublicationError("duplicated lane_id")
        seen_lanes.add(checked["lane_id"])
        app_id = checked["app"]["app_id"]
        bot_id = checked["app"]["bot_id"]
        if app_id in seen_app_ids or bot_id in seen_bot_ids:
            raise PublicationError("duplicated App identity in registry")
        seen_app_ids.add(app_id)
        seen_bot_ids.add(bot_id)
    return data


def load_registry(path: Path | str | None = None) -> dict:
    target = Path(path) if path is not None else REGISTRY_PATH
    try:
        raw = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise PublicationError("could not read review registry") from exc
    try:
        data = json.loads(raw, object_pairs_hook=_unique_object)
    except (json.JSONDecodeError, UnicodeError) as exc:
        raise PublicationError("review registry is not valid strict JSON") from exc
    return validate_registry(data)


def lane_for(registry: dict, lane_id: str) -> dict:
    validate_registry(registry)
    for lane in registry["lanes"]:
        if lane["lane_id"] == lane_id:
            return lane
    raise PublicationError("unknown review lane: " + str(lane_id))


def _validate_context(context: object) -> dict:
    if not isinstance(context, dict) or set(context) != CONTEXT_REQUIRED_KEYS:
        raise PublicationError("snapshot context has missing or unknown fields")
    for key in (
        "complete_inventory",
        "review_scope_complete",
        "protected_paths",
        "trigger_authorized",
        "ci_enforced",
        "early_code_approval_requested",
        "decision_relevant_evidence_complete",
        "independent_completeness_verified",
    ):
        if type(context.get(key)) is not bool:
            raise PublicationError(key + " must be Boolean")
    if not context["trigger_authorized"]:
        raise PublicationError("trigger is not authorized for this lane")
    _positive_int(context.get("author_id"), "author_id")
    _text(context.get("author_login"), "author_login", limit=120)
    _positive_int(context.get("pr_number"), "pr_number")
    checks = context.get("required_checks")
    if not isinstance(checks, dict) or not checks:
        raise PublicationError("required_checks are missing")
    if any(not isinstance(k, str) or not k.strip() for k in checks):
        raise PublicationError("required check names are invalid")
    return context


def build_snapshot(registry: dict, lane_id: str, *, context: dict) -> dict:
    """Build the trusted snapshot from registry/identity/context only.

    Model assertions never enter this path. Self-authored PRs, unauthorized
    triggers and unqualified lanes cannot receive an approving snapshot.
    """
    lane = lane_for(registry, lane_id)
    data = _validate_context(context)
    app = lane["app"]
    author_eligible = not (
        data["author_login"] == app["bot_login"] or data["author_id"] == app["bot_id"]
    )
    lane_qualified = bool(lane["qualified"] and lane["mode"] == "formal")
    early_allowed = bool(
        data["early_code_approval_requested"]
        and lane_qualified
        and lane["capabilities"]["early_code_approval"]
    )
    return {
        "repository": data["repository"],
        "pr_number": data["pr_number"],
        "head_sha": data["head_sha"],
        "base_sha": data["base_sha"],
        "current_head_sha": data["current_head_sha"],
        "current_base_sha": data["current_base_sha"],
        "policy_sha": data["policy_sha"],
        "diff_sha256": data["diff_sha256"],
        "complete_inventory": data["complete_inventory"],
        "review_scope_complete": data["review_scope_complete"],
        "protected_paths": data["protected_paths"],
        "author_eligible": author_eligible,
        "lane_qualified": lane_qualified,
        "ci_enforced": data["ci_enforced"],
        "early_code_approval": early_allowed,
        "decision_relevant_evidence_complete": data[
            "decision_relevant_evidence_complete"
        ],
        "independent_completeness_verified": data["independent_completeness_verified"],
        "required_checks": dict(data["required_checks"]),
    }


def render_review_body(
    decision: dict, lane: dict, registry: dict, snapshot: dict
) -> str:
    """Deterministically render a bounded review body without model markers."""
    result = decision["result"]
    if not isinstance(result, dict):
        raise PublicationError("cannot render without a parsed review result")
    findings = sorted(result["findings"], key=lambda item: str(item.get("id", "")))
    limits = result["limits"]
    lines = [
        result["body"].strip(),
        "",
        "## Decision",
        "",
        "- Event: " + decision["event"],
        "- Reason: " + decision["reason"],
        "- Lane: " + lane["lane_id"] + " (" + lane["role"] + ")",
        "- Method: "
        + lane["method"]["id"]
        + " revision "
        + str(lane["method"]["revision"])
        + " ("
        + lane["method"]["kind"]
        + ")",
        "- Signer app: "
        + lane["app"]["slug"]
        + " ("
        + lane["app"]["bot_login"]
        + ", id "
        + str(lane["app"]["bot_id"])
        + ")",
        "- Repository: " + snapshot["repository"],
        "- PR: " + str(snapshot["pr_number"]),
        "- Reviewed head: " + snapshot["head_sha"],
        "- Base: " + snapshot["base_sha"],
        "- Policy revision: " + registry["policy_revision"],
        "- Policy digest: " + snapshot["policy_sha"],
        "- Diff digest: " + snapshot["diff_sha256"],
        "",
        "## Structured findings",
        "",
        (
            json.dumps(findings, sort_keys=True, indent=2, ensure_ascii=False)
            if findings
            else "None."
        ),
        "",
        "## Coverage limits",
        "",
        (
            json.dumps(
                result["coverage"]["limits"],
                sort_keys=True,
                indent=2,
                ensure_ascii=False,
            )
            if result["coverage"]["limits"]
            else "None."
        ),
        "",
        "## Declared limits",
        "",
        (
            json.dumps(limits, sort_keys=True, indent=2, ensure_ascii=False)
            if limits
            else "None."
        ),
    ]
    body = "\n".join(lines).strip() + "\n"
    if len(body.encode("utf-8")) > MAX_PUBLICATION_BODY_BYTES:
        raise PublicationError("rendered review body exceeds publication limit")
    if MARKER.search(body):
        raise PublicationError("rendered review body contains a reserved marker")
    return body


def propose_publication(
    registry: dict,
    *,
    lane_id: str,
    model_output: str | None,
    observed_status: str,
    context: dict,
    observed_actor_login: str,
    observed_actor_id: int,
) -> dict:
    """Admit model output and build a deterministic review request if allowed.

    The caller must have minted the token for the lane's expected App,
    verified the observed actor, and derived trigger_authorized from the
    registry's allowed label/mention set bound to this PR/event; a mismatch
    returns NONE with no request.
    """
    lane = lane_for(registry, lane_id)
    snapshot = build_snapshot(registry, lane_id, context=context)
    decision = admit(model_output, snapshot, observed_status=observed_status)
    result = decision.get("result")
    app = lane["app"]
    if observed_actor_login != app["bot_login"] or observed_actor_id != app["bot_id"]:
        return {
            "event": "NONE",
            "reason": "signer identity mismatch",
            "decision": decision,
            "request": None,
            "lane": lane_id,
            "role": lane["role"],
        }
    final_event = decision["event"]
    reason = decision["reason"]
    formal = bool(lane["qualified"] and lane["mode"] == "formal")
    if final_event == "APPROVE":
        if not (
            formal
            and lane["capabilities"]["formal_approval"]
            and "APPROVE" in lane["allowed_events"]
        ):
            final_event, reason = "NONE", "formal approval not qualified"
    elif final_event == "REQUEST_CHANGES":
        if not (
            formal
            and lane["capabilities"]["formal_request_changes"]
            and "REQUEST_CHANGES" in lane["allowed_events"]
        ):
            final_event, reason = "NONE", "formal request-changes not qualified"
    elif final_event == "COMMENT":
        if lane["mode"] == "off" or "COMMENT" not in lane["allowed_events"]:
            final_event, reason = "NONE", "comment mode disabled"
    if final_event not in ("COMMENT", "APPROVE", "REQUEST_CHANGES"):
        return {
            "event": "NONE",
            "reason": reason,
            "decision": decision,
            "request": None,
            "lane": lane_id,
            "role": lane["role"],
        }
    if not isinstance(result, dict):
        raise PublicationError("publication event lacks a parsed result")
    body = render_review_body(
        {"event": final_event, "reason": reason, "result": result},
        lane,
        registry,
        snapshot,
    )
    request = {
        "event": final_event,
        "body": body,
        "commit_id": snapshot["head_sha"],
    }
    return {
        "event": final_event,
        "reason": reason,
        "decision": decision,
        "request": request,
        "lane": lane_id,
        "role": lane["role"],
        "signer": app["bot_login"],
        "method": lane["method"]["id"],
    }
