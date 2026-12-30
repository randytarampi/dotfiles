"""Woofdy independent-App setup receipt validation and dormant registry row.

The owner supplies a redacted setup receipt (public IDs and permission names,
never private key material). Validation enforces distinct identity from
Woofbot, least-privilege permissions and credential-reference hygiene, then
builds an off/unqualified canonical-method registry row. No live activation or
secret value is accepted here.
"""

from __future__ import annotations

import copy
import re

import review_publication

SLUG = re.compile(r"^[a-z0-9][a-z0-9-]*$")
CLIENT_ID = re.compile(r"^[A-Za-z0-9_]+$")
ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]*$")
WOOFBOT_APP_ID = 5638618
WOOFBOT_BOT_ID = 353209076
WOOFBOT_SLUG = "woofbot-randytarampi-ca"
WOOFBOT_BOT_LOGIN = "woofbot-randytarampi-ca[bot]"
REQUIRED_PERMISSIONS = {
    "pull_requests": "write",
    "contents": "read",
    "checks": "read",
    "metadata": "read",
}
SETUP_KEYS = frozenset(
    {
        "app_id",
        "client_id",
        "slug",
        "bot_login",
        "bot_id",
        "installation_id",
        "repository",
        "registration_permissions",
        "installation_permissions",
        "credential_references",
    }
)
CREDENTIAL_KEYS = frozenset(
    {
        "token_action",
        "client_id_var",
        "app_id_var",
        "private_key_secret",
    }
)


class WoofdySetupError(ValueError):
    """Owner Woofdy setup receipt is incomplete, broad or not independent."""


def _positive_int(value: object, field: str) -> int:
    if type(value) is not int or value <= 0:
        raise WoofdySetupError(field + " must be a positive integer")
    return value


def _text(value: object, field: str, *, limit: int = 120) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > limit
        or any(ord(char) < 32 and char not in "\r\n\t" for char in value)
    ):
        raise WoofdySetupError(field + " is missing or invalid")
    return value


def _permissions(value: object, field: str) -> dict[str, str]:
    if not isinstance(value, dict) or not value:
        raise WoofdySetupError(field + " must be a permission map")
    if set(value) != set(REQUIRED_PERMISSIONS):
        raise WoofdySetupError(
            field + " must contain exactly the least-privilege permissions"
        )
    for key, level in REQUIRED_PERMISSIONS.items():
        if value.get(key) != level:
            raise WoofdySetupError(field + " permission level mismatch for " + key)
    return dict(value)


def validate_setup_receipt(
    setup: object, existing_registry: dict | None = None
) -> dict:
    """Validate redacted owner setup receipt; return normalized public data."""
    if not isinstance(setup, dict) or set(setup) != SETUP_KEYS:
        raise WoofdySetupError(
            "setup receipt has missing or unknown fields; never supply private key material"
        )
    data = dict(setup)
    app_id = _positive_int(data["app_id"], "app_id")
    bot_id = _positive_int(data["bot_id"], "bot_id")
    _positive_int(data["installation_id"], "installation_id")
    slug = _text(data["slug"], "slug")
    if not SLUG.fullmatch(slug):
        raise WoofdySetupError("App slug is invalid")
    bot_login = _text(data["bot_login"], "bot_login")
    if bot_login != slug + "[bot]":
        raise WoofdySetupError("bot_login must match slug[bot]")
    client_id = _text(data["client_id"], "client_id")
    if not CLIENT_ID.fullmatch(client_id):
        raise WoofdySetupError("client_id is invalid")
    if _text(data["repository"], "repository") != "randytarampi/dotfiles":
        raise WoofdySetupError(
            "Woofdy installation must be scoped to randytarampi/dotfiles"
        )
    if (
        app_id == WOOFBOT_APP_ID
        or bot_id == WOOFBOT_BOT_ID
        or slug == WOOFBOT_SLUG
        or bot_login == WOOFBOT_BOT_LOGIN
    ):
        raise WoofdySetupError(
            "Woofdy must be a new independent App, never the Woofbot alias"
        )
    _permissions(data["registration_permissions"], "registration_permissions")
    _permissions(data["installation_permissions"], "installation_permissions")
    refs = data["credential_references"]
    if not isinstance(refs, dict) or set(refs) != CREDENTIAL_KEYS:
        raise WoofdySetupError("credential references have missing or unknown fields")
    token_action = _text(refs["token_action"], "token_action")
    if not token_action.startswith("actions/create-github-app-token@"):
        raise WoofdySetupError("unsupported token action reference")
    for key in ("client_id_var", "app_id_var", "private_key_secret"):
        value = _text(refs[key], "credential reference " + key)
        if not ENV_NAME.fullmatch(value):
            raise WoofdySetupError("credential reference must be an env-style name")
        if "WOOFBOT" in value:
            raise WoofdySetupError("Woofdy must not reuse Woofbot credential names")
    if (
        data["registration_permissions"]
        and data["installation_permissions"] != REQUIRED_PERMISSIONS
    ):
        raise WoofdySetupError("installation permissions must remain least privilege")
    if existing_registry is not None:
        registry = review_publication.validate_registry(
            copy.deepcopy(existing_registry)
        )
        for lane in registry["lanes"]:
            if (
                lane["lane_id"] == "woofdy"
                or lane["app"]["app_id"] == app_id
                or lane["app"]["bot_id"] == bot_id
                or lane["app"]["slug"] == slug
                or lane["app"]["client_id"] == client_id
            ):
                raise WoofdySetupError(
                    "Woofdy identity collides with an existing lane or App"
                )
    return data


def build_dormant_row(
    setup: object,
    *,
    existing_registry: dict | None = None,
    labels: tuple[str, ...] = ("review-woofdy",),
    mentions: tuple[str, ...] = ("@woofdy", "/woofdy"),
) -> dict:
    """Build an off/unqualified independent canonical-method Woofdy registry row."""
    data = validate_setup_receipt(setup, existing_registry=existing_registry)
    row = {
        "lane_id": "woofdy",
        "method": {"id": "randy-review", "revision": 1, "kind": "canonical"},
        "role": "independent",
        "app": {
            "slug": data["slug"],
            "app_id": data["app_id"],
            "client_id": data["client_id"],
            "bot_login": data["bot_login"],
            "bot_id": data["bot_id"],
        },
        "triggers": {"labels": list(labels), "mentions": list(mentions)},
        "allowed_events": ["COMMENT", "APPROVE", "REQUEST_CHANGES"],
        "capabilities": {
            "formal_approval": False,
            "formal_request_changes": False,
            "early_code_approval": False,
        },
        "mode": "off",
        "qualified": False,
        "credentials": {
            "token_action": data["credential_references"]["token_action"],
            "client_id_var": data["credential_references"]["client_id_var"],
            "app_id_var": data["credential_references"]["app_id_var"],
            "private_key_secret": data["credential_references"]["private_key_secret"],
        },
    }
    review_publication._validate_lane(row)
    return row


def build_dormant_registry(
    setup: object, *, existing_registry: dict | None = None
) -> dict:
    """Append the dormant Woofdy row to a validated copy of the registry."""
    registry = copy.deepcopy(
        existing_registry
        if existing_registry is not None
        else review_publication.load_registry()
    )
    row = build_dormant_row(setup, existing_registry=registry)
    registry["lanes"].append(row)
    return review_publication.validate_registry(registry)
