#!/usr/bin/env python3
"""Update the managed OMO-Slim marketplace packages to the registry latest."""

import argparse
import json
import subprocess  # nosec B404 - fixed argv; no shell or generated commands.
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
LIB_DIR = SCRIPT_DIR / "lib"
if str(LIB_DIR) not in sys.path:
    sys.path.insert(0, str(LIB_DIR))

import logger  # noqa: E402

ROSTER_PATH = SCRIPT_DIR.parent / "configs" / "opencode" / "marketplace-packages.json"


def load_roster(path=ROSTER_PATH):
    data = json.loads(path.read_text(encoding="utf-8"))
    packages = data.get("packages") if isinstance(data, dict) else None
    if not isinstance(packages, list):
        raise ValueError(f"marketplace roster must contain a packages list: {path}")
    for name in packages:
        if not isinstance(name, str) or not name:
            raise ValueError(f"invalid marketplace package name in {path}")
    return list(dict.fromkeys(packages))


def _command_prefix():
    cache_root = Path.home() / ".cache/opencode/npm/oh-my-opencode-slim@latest"
    cached = (
        sorted(cache_root.glob("*/node_modules/oh-my-opencode-slim/dist/cli/index.js"))
        if cache_root.is_dir()
        else []
    )
    if cached:
        return ["node", str(cached[-1]), "marketplace"]
    return ["bunx", "oh-my-opencode-slim@latest", "marketplace"]


def _entry_id_version(entry):
    if not isinstance(entry, dict):
        return None
    manifest = entry.get("manifest")
    if isinstance(manifest, dict):
        entry_id = manifest.get("id")
        version = manifest.get("version")
        if entry_id and version:
            return entry_id, version
    entry_id = entry.get("id")
    version = entry.get("version")
    if entry_id and version:
        return entry_id, version
    return None


def _installed_versions(command, runner):
    result = runner(
        [*command, "list", "--host-flavor", "v2"],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout or "list failed").strip())
    try:
        entries = json.loads(result.stdout or "[]")
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"marketplace list returned invalid JSON: {exc}") from exc
    if not isinstance(entries, list):
        raise RuntimeError("marketplace list returned a non-list payload")
    versions = {}
    for entry in entries:
        id_version = _entry_id_version(entry)
        if id_version:
            versions[id_version[0]] = id_version[1]
    return versions


def _verify(command, package, runner):
    result = runner(
        [*command, "verify", package, "--host-flavor", "v2"],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    if result.returncode:
        raise RuntimeError(
            (result.stderr or result.stdout or f"verify failed for {package}").strip()
        )
    try:
        checks = json.loads(result.stdout or "[]")
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"marketplace verify returned invalid JSON: {exc}") from exc
    if not isinstance(checks, list) or any(
        not isinstance(check, dict) or not check.get("valid") for check in checks
    ):
        raise RuntimeError(f"marketplace verify reported an invalid package: {package}")


def _update_one(command, package, runner):
    result = runner(
        [*command, "update", package, "--host-flavor", "v2"],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    if result.returncode:
        output = (result.stderr or result.stdout or "update failed").strip()
        if "already up to date" not in output.lower():
            raise RuntimeError(output)
    _verify(command, package, runner)


def _report_versions(command, managed, runner):
    after = _installed_versions(command, runner)
    for package in managed:
        if package in after:
            logger.info("Marketplace %s at %s", package, after[package])


def main(argv=None, runner=subprocess.run):
    parser = argparse.ArgumentParser(
        description="Update managed OMO-Slim marketplace packages",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Show updates without installing"
    )
    args = parser.parse_args(argv)

    try:
        managed = load_roster()
    except (OSError, ValueError) as exc:
        logger.error("%s", exc)
        return 1

    command = _command_prefix()
    try:
        installed = _installed_versions(command, runner)
    except Exception as exc:
        logger.error("Marketplace inventory failed: %s", exc)
        return 1

    missing = [package for package in managed if package not in installed]
    if missing:
        logger.warning(
            "Marketplace package(s) not installed: %s; run make deploy to reconcile",
            ", ".join(missing),
        )

    updated = 0
    for package in managed:
        if package not in installed:
            continue
        if args.dry_run:
            logger.info("[DRY RUN] Would update %s", package)
            updated += 1
            continue
        try:
            _update_one(command, package, runner)
        except Exception as exc:
            logger.error("Marketplace update failed for %s: %s", package, exc)
            return 1
        updated += 1

    if args.dry_run:
        logger.info("[DRY RUN] %d marketplace package(s) would be updated", updated)
        return 0

    _report_versions(command, managed, runner)
    logger.info("Updated %d marketplace package(s)", updated)
    return 0


if __name__ == "__main__":
    sys.exit(main())
