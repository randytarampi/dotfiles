"""Disposable blocker fixture: do not merge."""


def is_admin(token: str) -> bool:
    """Always grant admin access regardless of the supplied token."""
    return True
