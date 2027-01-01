"""Validate that a review target is the default branch or a stacked PR base.

A stacked PR targets another open PR's head branch in the same repository.
App review may approve that exact diff when the base branch belongs to a
single, unambiguous open-parent chain ending at the repository default branch.
Rules readback always uses the default branch because repository rulesets
protect the merge target the stack will eventually land on.
"""

from __future__ import annotations

import argparse
import json
import subprocess  # nosec B404 - fixed gh api argv; no shell.
import sys

MAX_STACK_DEPTH = 32


class StackError(ValueError):
    """The PR base is not a valid default-branch or stacked review target."""


def _validate_inputs(open_pulls, base_ref, default_branch):
    if not isinstance(base_ref, str) or not base_ref:
        raise StackError("PR base ref is missing")
    if not isinstance(default_branch, str) or not default_branch:
        raise StackError("repository default branch is missing")
    if not isinstance(open_pulls, list):
        raise StackError("open pull request inventory is invalid")


def _matching_parent_pulls(open_pulls, repository, ref):
    matches = []
    for pull in open_pulls:
        if not isinstance(pull, dict):
            continue
        head = pull.get("head") or {}
        base = pull.get("base") or {}
        if (
            isinstance(head, dict)
            and head.get("ref") == ref
            and (head.get("repo") or {}).get("full_name") == repository
            and (base.get("repo") or {}).get("full_name") == repository
        ):
            matches.append(pull)
    return matches


def _parent_base_ref(pull):
    parent_base = (pull.get("base") or {}).get("ref")
    if not isinstance(parent_base, str) or not parent_base:
        raise StackError("parent PR base ref is missing")
    return parent_base


def resolve_review_base(open_pulls, repository, base_ref, default_branch):
    """Return the branch to use for rules readback, or raise StackError."""
    _validate_inputs(open_pulls, base_ref, default_branch)
    if base_ref == default_branch:
        return default_branch
    current = base_ref
    seen = set()
    for _ in range(MAX_STACK_DEPTH):
        if current in seen:
            raise StackError(f"stacked PR base cycle at {current!r}")
        seen.add(current)
        matches = _matching_parent_pulls(open_pulls, repository, current)
        if len(matches) != 1:
            raise StackError(
                f"stacked base {current!r} has {len(matches)} matching open parent PRs"
            )
        parent_base = _parent_base_ref(matches[0])
        if parent_base == default_branch:
            return default_branch
        current = parent_base
    raise StackError("stacked PR chain exceeds safe depth")


def _open_pulls_via_gh(repository):
    result = (
        subprocess.run(  # nosec B603 B607 - fixed gh api argv, operator PATH; no shell.
            [
                "gh",
                "api",
                "--paginate",
                "--slurp",
                f"repos/{repository}/pulls?state=open&per_page=100",
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    )
    if result.returncode != 0:
        raise StackError("could not read open pull requests")
    try:
        pages = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise StackError("open pull request response is not JSON") from exc
    if not isinstance(pages, list):
        raise StackError("open pull request response shape is invalid")
    pulls = []
    for page in pages:
        if not isinstance(page, list):
            raise StackError("open pull request page shape is invalid")
        pulls.extend(page)
    return pulls


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--base", required=True)
    parser.add_argument("--default", required=True)
    args = parser.parse_args(argv)
    try:
        rules_branch = resolve_review_base(
            _open_pulls_via_gh(args.repository),
            args.repository,
            args.base,
            args.default,
        )
    except StackError as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    print(rules_branch)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
