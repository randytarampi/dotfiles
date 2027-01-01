"""Tests for stacked PR base validation used by App review."""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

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


def test_open_pulls_via_gh_parses_paginated_pages(monkeypatch):
    calls = []

    def fake_run(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps([[_pull(1, "a", "main")], [_pull(2, "b", "a")]]),
        )

    monkeypatch.setattr(STACK.subprocess, "run", fake_run)
    pulls = STACK._open_pulls_via_gh(REPO)
    assert [pull["number"] for pull in pulls] == [1, 2]
    assert calls[0][:4] == ["gh", "api", "--paginate", "--slurp"]


@pytest.mark.parametrize(
    "result,message",
    [
        (SimpleNamespace(returncode=1, stdout=""), "could not read open pull requests"),
        (SimpleNamespace(returncode=0, stdout="not-json"), "not JSON"),
        (SimpleNamespace(returncode=0, stdout="{}"), "shape is invalid"),
        (SimpleNamespace(returncode=0, stdout="[{}]"), "page shape is invalid"),
    ],
)
def test_open_pulls_via_gh_failures(monkeypatch, result, message):
    monkeypatch.setattr(STACK.subprocess, "run", lambda *args, **kwargs: result)
    with pytest.raises(STACK.StackError, match=message):
        STACK._open_pulls_via_gh(REPO)


def test_main_prints_rules_branch(monkeypatch, capsys):
    monkeypatch.setattr(
        STACK, "_open_pulls_via_gh", lambda repo: [_pull(1, "feature", "main")]
    )
    assert (
        STACK.main(["--repository", REPO, "--base", "feature", "--default", "main"])
        == 0
    )
    assert capsys.readouterr().out.strip() == "main"


def test_main_reports_stack_error(monkeypatch, capsys):
    monkeypatch.setattr(STACK, "_open_pulls_via_gh", lambda repo: [])
    assert (
        STACK.main(["--repository", REPO, "--base", "missing", "--default", "main"])
        == 1
    )
    assert "::error::" in capsys.readouterr().err


def test_resolve_review_base_rejects_missing_base_and_default_and_inventory():
    with pytest.raises(STACK.StackError, match="base ref is missing"):
        STACK.resolve_review_base([], REPO, "", "main")
    with pytest.raises(STACK.StackError, match="default branch is missing"):
        STACK.resolve_review_base([], REPO, "main", "")
    with pytest.raises(STACK.StackError, match="inventory is invalid"):
        STACK.resolve_review_base({}, REPO, "main", "main")
