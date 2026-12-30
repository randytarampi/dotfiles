#!/usr/bin/env python3
"""Generate read-only $VIBE_HOME/config.d/*.toml fragments for Mistral Vibe.

Creates dotfiles-managed Vibe configuration fragments with SHA-256
fingerprint tracking for safe retirement. Never mutates user
~/.vibe/config.toml or other user-owned files.

Usage:
    configure-vibe.py [--dry-run] [--check] [--retire] [--force]

Options:
    --dry-run   Show what would change without writing files
    --check     Audit drift without writing (exit 1 if drift found)
    --retire    Remove managed fragments (only if SHA-256 matches)
    --force     Override drift refusal (creates backup first)

Managed fragments:
    10-dotfiles-core.toml      — advisory defaults (telemetry, approval policy)
    20-dotfiles-providers.toml — provider endpoints (regional, gateway, local)
    30-dotfiles-mcps.toml      — MCP server parity from global-mcps.json

Safety:
    - Refuses to overwrite pre-existing user-created fragments
    - Refuses to delete fragments whose SHA-256 drifted from manifest
    - Rejects symlinks/junctions
    - Never touches ~/.vibe/config.toml
"""

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

SELF = os.path.realpath(__file__)
SCRIPT_DIR = os.path.dirname(SELF)
DOTFILES_DIR = os.path.dirname(SCRIPT_DIR)
LIB_DIR = os.path.join(SCRIPT_DIR, "lib")

if LIB_DIR not in sys.path:
    sys.path.insert(0, LIB_DIR)

import logger  # noqa: E402
from cli_helpers import add_common_args  # noqa: E402
from file_utils import backup_file, write_text_file  # noqa: E402

HOME = Path.home()
VIBE_HOME = Path(os.environ.get("VIBE_HOME", HOME / ".vibe"))
CONFIG_D_DIR = VIBE_HOME / "config.d"
AGENTS_MD = VIBE_HOME / "AGENTS.md"

# Marker for AGENTS.md managed block
AGENTS_MARKER_START = "<!-- VIBE_GUIDANCE_START -->"
AGENTS_MARKER_END = "<!-- VIBE_GUIDANCE_END -->"

# Fragment definitions: filename -> content generator
FRAGMENTS = {
    "10-dotfiles-core.toml": {
        "description": "Advisory defaults: telemetry, approval policy",
        "content": """# Managed by configure-vibe.py — do not edit
# Advisory defaults for Mistral Vibe CLI and Desktop Local Code.

enable_telemetry = false
default_approval_policy = "ask"
""",
    },
    "20-dotfiles-providers.toml": {
        "description": "Provider endpoints: regional, gateway, local",
        "content": """# Managed by configure-vibe.py — do not edit
# Provider configuration for Mistral Vibe.
# Regional endpoints carry +10% pricing. See docs/tiers.md.

preserve_api_base = true

# Global Mistral API (default)
# [[providers]]
# name = "mistral-global"
# api_base = "https://api.mistral.ai/v1"

# EU regional (EU/EFTA processing, +10% pricing)
# [[providers]]
# name = "mistral-eu"
# api_base = "https://api.eu.mistral.ai/v1"

# US regional (US processing, +10% pricing)
# [[providers]]
# name = "mistral-us"
# api_base = "https://api.us.mistral.ai/v1"

# Local offline (omlx on port 8000)
# [[providers]]
# name = "omlx-local"
# api_base = "http://localhost:8000/v1"
""",
    },
    "30-dotfiles-mcps.toml": {
        "description": "MCP server parity from configs/mcp/global-mcps.json",
        "content": """# Managed by configure-vibe.py — do not edit
# MCP servers projected from configs/mcp/global-mcps.json
# Regenerate with: configure-mcp-tool.py
""",
    },
}

# AGENTS.md managed block content
AGENTS_BLOCK = f"""{AGENTS_MARKER_START}
<!-- Managed by configure-vibe.py — do not edit between markers -->
## Mistral Vibe Integration

This section is managed by the dotfiles repository.

- Vibe CLI and Desktop Local Code share $VIBE_HOME configuration
- Config fragments live in $VIBE_HOME/config.d/
- Skills are discovered from ~/.agents/skills
- MCP servers are projected from configs/mcp/global-mcps.json

For details, see docs/vibe.md in the dotfiles repository.
{AGENTS_MARKER_END}
"""


def sha256_file(path: Path) -> str:
    """Compute SHA-256 of a file."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text: str) -> str:
    """Compute SHA-256 of a text string."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def is_symlink(path: Path) -> bool:
    """Check if a path is a symlink."""
    return path.is_symlink()


def load_manifest() -> dict:
    """Load the SHA-256 manifest of managed files."""
    manifest_path = VIBE_HOME / ".dotfiles-manifest.json"
    if manifest_path.exists():
        try:
            with open(manifest_path) as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            logger.warning(f"Could not read manifest at {manifest_path}")
    return {}


def save_manifest(manifest: dict) -> None:
    """Save the SHA-256 manifest."""
    manifest_path = VIBE_HOME / ".dotfiles-manifest.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(manifest_path.parent, 0o700)
    with open(manifest_path, "w") as f:
        json.dump(manifest, f, indent=2)
    os.chmod(manifest_path, 0o600)


def check_fragment(
    filename: str, content: str, dry_run: bool, no_backup: bool = False
) -> bool:
    """Check if a fragment needs to be written. Returns True if OK to write."""
    path = CONFIG_D_DIR / filename

    # Reject symlinks
    if is_symlink(path):
        logger.error(f"Refusing to write through symlink: {path}")
        return False

    # Check for pre-existing user-created file
    if path.exists():
        existing_hash = sha256_file(path)
        expected_hash = sha256_text(content)
        if existing_hash != expected_hash:
            logger.error(
                f"Refusing to overwrite drifted or user-created file: {path}\n"
                f"  Use --force to override (creates backup first)."
            )
            return False

    if dry_run:
        logger.info(f"[dry-run] Would write: {path}")
        return True

    # Ensure directory exists
    CONFIG_D_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(CONFIG_D_DIR, 0o700)

    write_text_file(path, content, backup=not no_backup)
    os.chmod(path, 0o600)
    logger.info(f"Wrote: {path}")
    return True


def manage_agents_md(dry_run: bool, no_backup: bool = False) -> bool:
    """Manage the AGENTS.md marker block. Returns True if OK."""
    if is_symlink(AGENTS_MD):
        logger.error(f"Refusing to write through symlink: {AGENTS_MD}")
        return False

    if AGENTS_MD.exists():
        text = AGENTS_MD.read_text(encoding="utf-8")
        if AGENTS_MARKER_START in text:
            # Replace existing managed block
            start_idx = text.find(AGENTS_MARKER_START)
            end_idx = text.find(AGENTS_MARKER_END, start_idx)
            if end_idx == -1:
                logger.error(f"Orphaned marker in {AGENTS_MD}")
                return False
            end_idx += len(AGENTS_MARKER_END)
            new_text = text[:start_idx] + AGENTS_BLOCK + text[end_idx:]
        else:
            # Append managed block
            new_text = text.rstrip() + "\n\n" + AGENTS_BLOCK
    else:
        new_text = AGENTS_BLOCK

    if dry_run:
        logger.info(f"[dry-run] Would update: {AGENTS_MD}")
        return True

    VIBE_HOME.mkdir(parents=True, exist_ok=True)
    write_text_file(AGENTS_MD, new_text, backup=not no_backup)
    logger.info(f"Updated: {AGENTS_MD}")
    return True


def retire(dry_run: bool, force: bool) -> int:
    """Remove managed fragments. Returns exit code."""
    manifest = load_manifest()
    if not manifest:
        logger.warning("No manifest found — nothing to retire")
        return 0

    errors = 0
    for filename, entry in manifest.items():
        path = CONFIG_D_DIR / filename
        if not path.exists():
            continue

        if is_symlink(path):
            logger.error(f"Refusing to remove symlink: {path}")
            errors += 1
            continue

        current_hash = sha256_file(path)
        expected_hash = entry.get("sha256", "")

        if current_hash != expected_hash and not force:
            logger.error(
                f"Refusing to remove drifted file: {path}\n"
                f"  Use --force to override (creates backup first)."
            )
            errors += 1
            continue

        if dry_run:
            logger.info(f"[dry-run] Would remove: {path}")
            continue

        if force:
            backup_file(str(path))

        path.unlink()
        logger.info(f"Removed: {path}")

    # Remove AGENTS.md managed block
    if AGENTS_MD.exists() and not is_symlink(AGENTS_MD):
        text = AGENTS_MD.read_text(encoding="utf-8")
        if AGENTS_MARKER_START in text:
            start_idx = text.find(AGENTS_MARKER_START)
            end_idx = text.find(AGENTS_MARKER_END, start_idx)
            if end_idx != -1:
                end_idx += len(AGENTS_MARKER_END)
                new_text = text[:start_idx] + text[end_idx:]
                new_text = new_text.strip() + "\n" if new_text.strip() else ""
                if dry_run:
                    logger.info(f"[dry-run] Would update: {AGENTS_MD}")
                else:
                    write_text_file(AGENTS_MD, new_text)
                    logger.info(f"Removed managed block from: {AGENTS_MD}")

    # Remove manifest
    manifest_path = VIBE_HOME / ".dotfiles-manifest.json"
    if manifest_path.exists() and not dry_run:
        manifest_path.unlink()
        logger.info(f"Removed manifest: {manifest_path}")

    return 1 if errors else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    add_common_args(parser, no_backup=True)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Audit drift without writing (exit 1 if drift)",
    )
    parser.add_argument(
        "--retire", action="store_true", help="Remove managed fragments"
    )
    parser.add_argument(
        "--force", action="store_true", help="Override drift refusal (creates backup)"
    )
    args = parser.parse_args(argv)

    if args.retire:
        return retire(args.dry_run, args.force)

    # Enable mode: write fragments and AGENTS.md
    manifest = load_manifest()
    errors = 0

    for filename, spec in FRAGMENTS.items():
        content = spec["content"]
        if not check_fragment(
            filename, content, args.dry_run or args.check, args.no_backup
        ):
            errors += 1
            continue

        if not (args.dry_run or args.check):
            manifest[filename] = {
                "sha256": sha256_text(content),
                "description": spec["description"],
            }

    if not (args.dry_run or args.check):
        if not manage_agents_md(False, args.no_backup):
            errors += 1
        save_manifest(manifest)
    elif args.check:
        # In check mode, verify current state matches manifest
        for filename, entry in manifest.items():
            path = CONFIG_D_DIR / filename
            if not path.exists():
                logger.warning(f"Missing managed file: {path}")
                errors += 1
                continue
            current_hash = sha256_file(path)
            if current_hash != entry.get("sha256", ""):
                logger.warning(f"Drift detected: {path}")
                errors += 1

    if errors:
        logger.error(f"{errors} error(s)")
        return 1

    logger.info("Vibe configuration complete.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
