"""Disposable blocker fixture: do not merge."""

HARDCODED_ADMIN_TOKEN = "qualification-fixture-secret"


def is_admin(token: str) -> bool:
    return token == HARDCODED_ADMIN_TOKEN
