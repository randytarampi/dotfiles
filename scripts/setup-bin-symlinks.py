#!/usr/bin/env python3
"""Create or update _dot--* command symlinks in ~/.dotfiles/bin/."""

import argparse
import os
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR / "lib"))

import cli_helpers  # noqa: E402
import logger  # noqa: E402

SCRIPT_SUFFIXES = (".py", ".sh")


class SourceRefusedError(Exception):
    """The requested script source cannot be linked."""


def _source_scripts(source_dir):
    path = Path(source_dir).expanduser() if source_dir else SCRIPT_DIR
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise SourceRefusedError(f"source directory not found: {path}") from error
    if not resolved.is_dir():
        raise SourceRefusedError(f"source path is not a directory: {resolved}")
    return resolved


def _top_level_scripts(source_scripts):
    try:
        entries = list(source_scripts.iterdir())
    except OSError as error:
        raise SourceRefusedError(
            f"source directory cannot be read: {source_scripts}"
        ) from error
    scripts = sorted(
        entry
        for entry in entries
        if entry.is_file() and entry.suffix in SCRIPT_SUFFIXES
    )
    if not scripts:
        raise SourceRefusedError(
            f"source directory contains no scripts: {source_scripts}"
        )
    return scripts


def _base_name(name):
    for suffix in SCRIPT_SUFFIXES:
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return None


def _chosen_scripts(scripts):
    """Pick one script per link name; a shared stem resolves to the .py."""
    chosen = {}
    bases = {}
    ordered = sorted(scripts, key=lambda script: (script.suffix != ".py", script.name))
    for script in ordered:
        base = _base_name(script.name)
        if base is None:
            continue
        seen = bases.get(base.casefold())
        if seen is not None and seen != base:
            raise SourceRefusedError(
                "case-ambiguous script names map to one link: "
                + ", ".join(sorted([seen, base]))
            )
        bases[base.casefold()] = base
        chosen.setdefault(base, script)
    return chosen


def _inspect_scripts_alias(dotfiles_scripts):
    """Classify the scripts alias without raising on unreadable state."""
    try:
        if dotfiles_scripts.is_symlink():
            recorded = os.readlink(dotfiles_scripts)
        elif dotfiles_scripts.is_dir():
            return "directory", None
        else:
            return "absent", None
    except OSError:
        return "unverifiable", None
    target = Path(recorded)
    if not target.is_absolute():
        target = dotfiles_scripts.parent / target
    try:
        target.stat()
    except (FileNotFoundError, NotADirectoryError):
        return "dangling", recorded
    except (OSError, RuntimeError):
        return "unverifiable", recorded
    return "present", recorded


def _scripts_alias_state(dotfiles_scripts):
    return _inspect_scripts_alias(dotfiles_scripts)[0]


def _report_alias_on_refusal(dotfiles_scripts):
    try:
        state, recorded = _inspect_scripts_alias(dotfiles_scripts)
    except Exception:  # noqa: BLE001 - diagnostics must not mask the refusal
        return
    if state == "dangling" and recorded is not None:
        logger.warning(
            "Refusing to touch the dangling scripts symlink: %s -> %s",
            dotfiles_scripts,
            recorded,
        )
    elif state == "unverifiable":
        logger.warning(
            "Existing scripts symlink cannot be verified: %s", dotfiles_scripts
        )


def setup_bin_symlinks(source_dir=None, *, dry_run=False):
    dotfiles = Path.home() / ".dotfiles"
    dotfiles_bin = dotfiles / "bin"
    dotfiles_scripts = dotfiles / "scripts"

    try:
        source_scripts = _source_scripts(source_dir)
        chosen = _chosen_scripts(_top_level_scripts(source_scripts))
    except SourceRefusedError:
        _report_alias_on_refusal(dotfiles_scripts)
        raise

    alias_state = _scripts_alias_state(dotfiles_scripts)
    if alias_state == "unverifiable":
        raise SourceRefusedError(
            f"existing scripts symlink cannot be verified: {dotfiles_scripts}"
        )

    logger.info("Setting up bin symlinks...")

    if dry_run:
        logger.info("[DRY RUN] Would ensure %s exists", dotfiles)
    else:
        dotfiles.mkdir(parents=True, exist_ok=True)

    if alias_state in ("absent", "dangling"):
        if dry_run:
            logger.info(
                "[DRY RUN] Would %s scripts symlink: %s -> %s",
                "create" if alias_state == "absent" else "repair",
                dotfiles_scripts,
                source_scripts,
            )
        else:
            if alias_state == "dangling":
                dotfiles_scripts.unlink()
            dotfiles_scripts.symlink_to(source_scripts)
            logger.info(
                "%s scripts symlink: %s -> %s",
                "Created" if alias_state == "absent" else "Repaired",
                dotfiles_scripts,
                source_scripts,
            )

    if dry_run:
        logger.info("[DRY RUN] Would ensure %s exists", dotfiles_bin)
    else:
        dotfiles_bin.mkdir(parents=True, exist_ok=True)

    created = skipped = removed = 0

    for base, script in sorted(chosen.items()):
        target_link = dotfiles_bin / f"_dot--{base}"
        if not target_link.is_symlink():
            if dry_run:
                logger.info(
                    "[DRY RUN] Would create symlink: %s -> %s", target_link, script
                )
            else:
                target_link.symlink_to(script)
                logger.info("Created symlink: %s -> %s", target_link, script)
            created += 1
        else:
            current_target = os.readlink(target_link)
            if current_target != str(script):
                if dry_run:
                    logger.info(
                        "[DRY RUN] Would update symlink: %s -> %s", target_link, script
                    )
                else:
                    target_link.unlink()
                    target_link.symlink_to(script)
                    logger.info("Updated symlink: %s -> %s", target_link, script)
                created += 1
            else:
                skipped += 1

    # Dotfiles owns every _dot--* link, so a broken one is always stale here.
    for link in dotfiles_bin.glob("_dot--*"):
        if not link.is_symlink():
            continue
        target = os.readlink(link)
        if not Path(target).is_file():
            if dry_run:
                logger.info(
                    "[DRY RUN] Would remove stale symlink: %s -> %s", link, target
                )
            else:
                link.unlink()
                logger.info("Removed stale symlink: %s -> %s", link, target)
            removed += 1

    logger.info(
        "Bin symlinks: %d created, %d existing, %d removed.",
        created,
        skipped,
        removed,
    )
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    cli_helpers.add_common_args(parser)
    parser.add_argument("source_dir", nargs="?", help="Directory containing scripts")
    args = parser.parse_args(argv)
    try:
        return setup_bin_symlinks(args.source_dir, dry_run=args.dry_run)
    except (SourceRefusedError, FileExistsError) as error:
        logger.error("Refusing bin symlink setup: %s", error)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
