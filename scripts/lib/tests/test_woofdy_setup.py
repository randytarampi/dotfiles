"""Dormant Woofdy setup receipt and registry-row tests."""

import copy
import importlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "scripts" / "lib") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts" / "lib"))

setup_mod = importlib.import_module("woofdy_setup")
pub = importlib.import_module("review_publication")


def base_registry():
    registry = copy.deepcopy(pub.load_registry())
    registry["lanes"] = [
        lane for lane in registry["lanes"] if lane["lane_id"] != "woofdy"
    ]
    return registry


def setup():
    return {
        "app_id": 7777771,
        "client_id": "Iv23liWoofdyFixture",
        "slug": "woofdy-randytarampi-ca",
        "bot_login": "woofdy-randytarampi-ca[bot]",
        "bot_id": 3777771,
        "installation_id": 7777772,
        "repository": "randytarampi/dotfiles",
        "registration_permissions": {
            "pull_requests": "write",
            "contents": "read",
            "checks": "read",
            "metadata": "read",
        },
        "installation_permissions": {
            "pull_requests": "write",
            "contents": "read",
            "checks": "read",
            "metadata": "read",
        },
        "credential_references": {
            "token_action": "actions/create-github-app-token@v3",
            "client_id_var": "WOOFDY_REVIEW_CLIENT_ID",
            "app_id_var": "WOOFDY_REVIEW_APP_ID",
            "private_key_secret": "WOOFDY_REVIEW_APP_PRIVATE_KEY",
        },
    }


def test_valid_setup_builds_dormant_canonical_registry_row():
    receipt = setup_mod.validate_setup_receipt(setup(), base_registry())
    assert receipt["app_id"] == 7777771
    row = setup_mod.build_dormant_row(setup(), existing_registry=base_registry())
    assert row["lane_id"] == "woofdy"
    assert row["method"] == {"id": "randy-review", "revision": 1, "kind": "canonical"}
    assert row["role"] == "independent"
    assert row["mode"] == "off"
    assert row["qualified"] is False
    assert row["capabilities"] == {
        "formal_approval": False,
        "formal_request_changes": False,
        "early_code_approval": False,
    }
    registry = setup_mod.build_dormant_registry(
        setup(), existing_registry=base_registry()
    )
    assert registry["lanes"][-1]["lane_id"] == "woofdy"
    assert len(registry["lanes"]) == len(base_registry()["lanes"]) + 1


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("app_id", 5638618, "independent App"),
        ("bot_id", 353209076, "independent App"),
        ("slug", "woofbot-randytarampi-ca", "slug\\[bot\\]"),
        ("bot_login", "woofdy-randytarampi-ca", "slug\\[bot\\]"),
        ("repository", "someone/else", "scoped"),
        (
            "installation_permissions",
            {
                "pull_requests": "write",
                "contents": "write",
                "checks": "read",
                "metadata": "read",
            },
            "permission level mismatch",
        ),
        (
            "registration_permissions",
            {
                "pull_requests": "write",
                "contents": "read",
                "checks": "read",
                "metadata": "read",
                "administration": "write",
            },
            "least-privilege",
        ),
        ("app_id", 5458161, "collides"),
        ("client_id", "Iv23lifEREfi9k3UdVK3", "collides"),
    ],
)
def test_setup_rejects_alias_broad_permissions_and_collisions(field, value, message):
    data = setup()
    data[field] = value
    with pytest.raises(setup_mod.WoofdySetupError, match=message):
        setup_mod.validate_setup_receipt(data, base_registry())


def test_setup_rejects_secret_material_unknown_fields_and_woofbot_names():
    with_secret = setup()
    with_secret["private_key"] = "-----BEGIN PRIVATE KEY-----"
    with pytest.raises(setup_mod.WoofdySetupError, match="never supply private key"):
        setup_mod.validate_setup_receipt(with_secret)
    bad_ref = setup()
    bad_ref["credential_references"][
        "private_key_secret"
    ] = "WOOFBOT_GITHUB_APP_PRIVATE_KEY"
    with pytest.raises(setup_mod.WoofdySetupError, match="Woofbot credential"):
        setup_mod.validate_setup_receipt(bad_ref)
    bad_action = setup()
    bad_action["credential_references"]["token_action"] = "arbitrary/action@v1"
    with pytest.raises(setup_mod.WoofdySetupError, match="token action"):
        setup_mod.validate_setup_receipt(bad_action)
    missing = copy.deepcopy(setup())
    del missing["installation_id"]
    with pytest.raises(setup_mod.WoofdySetupError, match="missing or unknown"):
        setup_mod.validate_setup_receipt(missing)


def test_client_id_only_credential_references_are_supported():
    data = setup()
    data["credential_references"].pop("app_id_var")
    row = setup_mod.build_dormant_row(data, existing_registry=base_registry())
    assert row["credentials"] == {
        "token_action": "actions/create-github-app-token@v3",
        "client_id_var": "WOOFDY_REVIEW_CLIENT_ID",
        "private_key_secret": "WOOFDY_REVIEW_APP_PRIVATE_KEY",
    }
    registry = setup_mod.build_dormant_registry(data, existing_registry=base_registry())
    assert registry["lanes"][-1]["lane_id"] == "woofdy"
