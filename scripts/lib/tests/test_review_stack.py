"""Tests for stacked PR base validation used by App review."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location(
    "review_stack", ROOT / "scripts" / "lib" / "review_stack.py"
)
assert SPEC and SPEC.loader
STACK = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(STACK)

REPO = "randytarampi/dotfiles"


def _pull(number, head, base, *, head_repo=REPO, base_repo=REPO):
    return {
        "number": number,
        "head": {"ref": head, "repo": {"full_name": head_repo}},
        "base": {"ref": base, "repo": {"full_name": base_repo}},
    }


def test_default_branch_is_always_reviewable():
    assert STACK.resolve_review_base([], REPO, "main", "main") == "main"


def test_one_level_and_multilevel_stacks_resolve_to_default_rules_branch():
    pulls = [
        _pull(1, "feat-a", "main"),
        _pull(2, "feat-b", "feat-a"),
        _pull(3, "feat-c", "feat-b"),
    ]
    assert STACK.resolve_review_base(pulls, REPO, "feat-a", "main") == "main"
    assert STACK.resolve_review_base(pulls, REPO, "feat-b", "main") == "main"
    assert STACK.resolve_review_base(pulls, REPO, "feat-c", "main") == "main"


def test_missing_parent_rejected():
    try:
        STACK.resolve_review_base([], REPO, "feature", "main")
    except STACK.StackError as exc:
        assert "0 matching open parent" in str(exc)
    else:
        raise AssertionError("missing stacked parent must fail closed")


def test_ambiguous_parent_rejected():
    pulls = [_pull(1, "feature", "main"), _pull(2, "feature", "main")]
    try:
        STACK.resolve_review_base(pulls, REPO, "feature", "main")
    except STACK.StackError as exc:
        assert "2 matching open parent" in str(exc)
    else:
        raise AssertionError("ambiguous stacked parent must fail closed")


def test_cross_repository_parent_and_base_rejected():
    for pull in (
        _pull(1, "feature", "main", head_repo="fork/dotfiles"),
        _pull(1, "feature", "main", base_repo="fork/dotfiles"),
    ):
        try:
            STACK.resolve_review_base([pull], REPO, "feature", "main")
        except STACK.StackError:
            pass
        else:
            raise AssertionError("cross-repository stack must fail closed")


def test_cycle_and_depth_rejected():
    cycle = [_pull(1, "a", "b"), _pull(2, "b", "a")]
    try:
        STACK.resolve_review_base(cycle, REPO, "a", "main")
    except STACK.StackError as exc:
        assert "cycle" in str(exc)
    else:
        raise AssertionError("cycle must fail closed")
    deep = [_pull(i, f"b{i}", f"b{i+1}") for i in range(STACK.MAX_STACK_DEPTH + 2)]
    try:
        STACK.resolve_review_base(deep, REPO, "b0", "main")
    except STACK.StackError as exc:
        assert "depth" in str(exc)
    else:
        raise AssertionError("over-deep stack must fail closed")
