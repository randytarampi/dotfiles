#!/usr/bin/env python3
"""Check for documentation drift between AGENTS.md, README.md, and docs/."""

import argparse
import re
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

SCRIPT_DIR = Path(__file__).resolve().parent
LIB_DIR = SCRIPT_DIR / "lib"
if str(LIB_DIR) not in sys.path:
    sys.path.insert(0, str(LIB_DIR))

import logger  # noqa: E402

REPO_ROOT = SCRIPT_DIR.parent
DOCUMENTS = (REPO_ROOT / "AGENTS.md", REPO_ROOT / "README.md")
BACKTICK_PATTERN = re.compile(r"`([^`]+)`")
MARKDOWN_LINK_PATTERN = re.compile(r"!?(?:\[[^]]*\])\(([^)]+)\)")
FENCE_PATTERN = re.compile(r"^\s*(`{3,}|~{3,}).*$", re.MULTILINE)
DOC_REFERENCE_PATTERN = re.compile(r"(?:^|/)docs/([^/\s)`#?]+\.md)(?:[#?]|$)")
RETIRED_DOCS = {
    "docs/multiplexer.md": ("docs/opencode.md", "multiplexer"),
    "docs/copilot-cli-gateway-acceptance.md": (
        "docs/unmanaged-clients.md",
        "copilot-cli-distinct-from-vs-code-copilot-chat",
    ),
    "docs/cursor-gateway-acceptance.md": ("docs/unmanaged-clients.md", "cursor"),
    "docs/vscode-gateway-acceptance.md": (
        "docs/unmanaged-clients.md",
        "vs-code-github-copilot",
    ),
    "docs/bootstrap-host-capabilities.md": (
        "docs/clean-bootstrap.md",
        "read-only-host-capability-report-contract",
    ),
    "docs/bootstrap-acceptance-receipts.md": (
        "docs/clean-bootstrap.md",
        "bootstrap-acceptance-receipts",
    ),
    "docs/local-speech-acceptance.md": (
        "docs/voice.md",
        "cross-client-local-speech-qualification",
    ),
    "docs/local-utility-models.md": (
        "docs/model-updates.md",
        "local-utility-and-decision-model-qualification",
    ),
    "docs/modernization-roadmap.md": ("docs/history.md", "retired-documents"),
    "docs/delivery-ledger-2026-11.md": ("docs/history.md", "retired-documents"),
}
# Paths that exist only on machines with gates enabled (generated at runtime,
# gitignored): a fresh CI checkout cannot verify them, so references to them
# are checked for existence on the authoring machine instead of here.
GENERATED_PATHS = (
    ".opencode/.env",
    "configs/opencode/acp-agents.json",
)


def referenced_docs(document, text):
    """Return the docs/*.md paths a document links to, resolved from its own directory."""
    found = set()
    for match in MARKDOWN_LINK_PATTERN.finditer(text):
        target = clean_target(match.group(1))
        if not target:
            continue
        candidate = Path(target)
        resolved = candidate if candidate.is_absolute() else (document.parent / target)
        try:
            relative = resolved.resolve().relative_to(REPO_ROOT.resolve())
        except (OSError, ValueError):
            continue
        if relative.suffix == ".md" and relative.parts[0] == "docs":
            found.add(str(relative))
    return found


def reachable_docs(roots):
    """Transitive closure of document links starting from *roots*.

    Counting only direct references from AGENTS.md and README.md understates
    reachability: a guide linked from another guide is still findable. What
    matters is whether a reader can get there at all from an entry point.
    """
    seen = set()
    frontier = list(roots)
    while frontier:
        document = frontier.pop()
        if document in seen or not document.exists():
            continue
        seen.add(document)
        text = unfenced_text(document.read_text(encoding="utf-8"))
        for target in referenced_docs(document, text):
            path = REPO_ROOT / target
            if path.exists() and path not in seen:
                frontier.append(path)
    return seen


def clean_target(target):
    """Return a local link target, or None for external/non-file targets."""
    target = target.strip().strip("<>")
    target = target.split("#", 1)[0].split("?", 1)[0]
    if not target or target.startswith(("#", "/", "~", "--")):
        return None
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target) or target.startswith("//"):
        return None
    return target


FENCE_RE = re.compile(r"^( {0,3})(`{3,}|~{3,})(.*)$")


def unfenced_text(text):
    """Return Markdown text with fenced blocks blanked out.

    Fences close only on the same character with at least the opening length
    and no trailing info string. This keeps pseudo-headings and sample links
    out of both anchor and link checks.
    """
    kept = []
    fence = None
    for line in text.splitlines(keepends=True):
        match = FENCE_RE.match(line.rstrip("\r\n"))
        if fence is None:
            if match and not (match.group(2)[0] == "`" and "`" in match.group(3)):
                fence = (match.group(2)[0], len(match.group(2)))
                kept.append("\n" if line.endswith("\n") else "")
            else:
                kept.append(line)
            continue
        if (
            match
            and match.group(2)[0] == fence[0]
            and len(match.group(2)) >= fence[1]
            and not match.group(3).strip()
        ):
            fence = None
        kept.append("\n" if line.endswith("\n") else "")
    return "".join(kept)


def markdown_links(document):
    """Return link targets with fenced examples removed."""
    text = unfenced_text(document.read_text(encoding="utf-8"))
    return [
        match.group(1).strip().strip("<>")
        for match in MARKDOWN_LINK_PATTERN.finditer(text)
    ]


def heading_slug(heading):
    heading = re.sub(r"`([^`]*)`", r"\1", heading)
    heading = re.sub(r"[*_~]", "", heading)
    heading = re.sub(r"<[^>]*>", "", heading)
    heading = re.sub(r"[^\w\- ]", "", heading, flags=re.UNICODE).strip().lower()
    return re.sub(r"\s", "-", heading)


def document_anchors(path):
    anchors = set()
    counts = {}
    lines = unfenced_text(path.read_text(encoding="utf-8")).splitlines()
    for index, line in enumerate(lines):
        match = re.match(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$", line)
        heading = match.group(1) if match else None
        if (
            not heading
            and index + 1 < len(lines)
            and re.match(r"^\s{0,3}(=+|-+)\s*$", lines[index + 1])
        ):
            heading = line.strip()
        if heading:
            slug = heading_slug(heading)
            count = counts.get(slug, 0)
            anchors.add(slug if count == 0 else f"{slug}-{count}")
            counts[slug] = count + 1
    return anchors


def _retired_url_path(raw):
    """Return (ref, path) for a GitHub blob URL under this repository."""
    parsed = urlsplit(raw)
    if parsed.scheme not in ("http", "https") or parsed.netloc.lower() not in (
        "github.com",
        "www.github.com",
    ):
        return None
    parts = parsed.path.strip("/").split("/")
    if len(parts) < 5 or parts[:3] != ["randytarampi", "dotfiles", "blob"]:
        return None
    return parts[3], unquote("/".join(parts[4:]))


def check_documentation(root, roots=None):
    """Validate local Markdown links, fragments, retired guides and reachability."""
    root = Path(root).resolve()
    roots = tuple(roots or (root / "AGENTS.md", root / "README.md"))
    markdown = set(roots) | set((root / "docs").glob("*.md"))
    errors = []
    for retired in RETIRED_DOCS:
        if (root / retired).exists():
            errors.append(f"{retired}: retired document must remain absent")
    for document in sorted(markdown):
        if not document.exists():
            continue
        for raw in markdown_links(document):
            parsed = urlsplit(raw)
            if parsed.scheme or parsed.netloc:
                retired = _retired_url_path(raw)
                if retired:
                    ref, path = retired
                    if path in RETIRED_DOCS and not re.fullmatch(
                        r"[0-9a-fA-F]{40}", ref
                    ):
                        errors.append(
                            f"{document}: historical link to {path} "
                            "must use an immutable 40-hex SHA"
                        )
                continue
            target = unquote(parsed.path)
            fragment = unquote(parsed.fragment)
            resolved = document if not target else (document.parent / target).resolve()
            try:
                relative = resolved.relative_to(root).as_posix()
            except ValueError:
                errors.append(f"{document}: link escapes repository: {raw}")
                continue
            if relative in RETIRED_DOCS:
                errors.append(f"{document}: retired path reintroduced: {raw}")
                continue
            if not resolved.is_file():
                errors.append(f"{document}: missing link target: {raw}")
                continue
            if fragment:
                anchors = document_anchors(resolved)
                if fragment not in anchors:
                    errors.append(
                        f"{document}: missing fragment #{fragment} in {relative}"
                    )
    reachable = set()
    frontier = list(roots)
    while frontier:
        document = frontier.pop()
        if document in reachable or not document.is_file():
            continue
        reachable.add(document)
        for raw in markdown_links(document):
            parsed = urlsplit(raw)
            if parsed.scheme or parsed.netloc:
                continue
            target = unquote(parsed.path)
            if not target:
                continue
            candidate = (document.parent / target).resolve()
            if candidate.suffix == ".md" and candidate.is_file():
                frontier.append(candidate)
    for successor, _ in RETIRED_DOCS.values():
        if (root / successor).exists() and (root / successor) not in reachable:
            errors.append(
                f"successor is unreachable from documentation roots: {successor}"
            )
    return errors


def looks_like_path(value):
    """Return whether a backtick value is likely a repository path."""
    value = value.strip()
    if (
        not value
        or any(char.isspace() for char in value)
        or any(
            marker in value
            for marker in ("*", "<", ">", "{{", "}}", "(", ")", "[", "]")
        )
    ):
        return False
    # Bare filenames in prose/code are commonly command names or paths relative
    # to a shell variable; only repository-relative paths with a directory (or
    # root Markdown documents) are unambiguous here.
    return (
        "/" in value and not value.endswith(".env.local") or Path(value).suffix == ".md"
    )


def extract_references(document):
    """Extract local backtick and Markdown-link references from a document."""
    text = re.sub(
        r"^```.*?^```\s*$",
        "",
        document.read_text(encoding="utf-8"),
        flags=re.MULTILINE | re.DOTALL,
    )
    references = []

    for match in BACKTICK_PATTERN.finditer(text):
        target = clean_target(match.group(1))
        if target and looks_like_path(target):
            references.append((target, "backtick"))

    for match in MARKDOWN_LINK_PATTERN.finditer(text):
        target = clean_target(match.group(1))
        if target:
            references.append((target, "Markdown link"))

    return references


def resolve_reference(target):
    """Resolve a repository-relative reference without escaping the repository."""
    path = (REPO_ROOT / target).resolve()
    try:
        path.relative_to(REPO_ROOT)
    except ValueError:
        return None
    return path


def main():
    parser = argparse.ArgumentParser(
        description="Check documentation references against files in the repository."
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Treat orphaned documentation warnings as errors.",
    )
    args = parser.parse_args()

    errors = 0
    warnings = 0
    references = set()
    docs_referenced = set()

    structural_errors = check_documentation(REPO_ROOT)
    for error in structural_errors:
        logger.error(error)
    errors += len(structural_errors)

    for document in DOCUMENTS:
        if not document.exists():
            logger.error(
                "Documentation source is missing: %s", document.relative_to(REPO_ROOT)
            )
            errors += 1
            continue

        for target, reference_type in extract_references(document):
            references.add(target)
            resolved = resolve_reference(target)
            if resolved is not None and resolved.exists():
                logger.info("Verified %s reference: %s", reference_type, target)
            elif str(target).replace("./", "") in GENERATED_PATHS:
                logger.info(
                    "Generated-path reference (exists on gated machines): %s",
                    target,
                )
            elif resolved is None or not resolved.exists():
                logger.error(
                    "%s references missing path: %s (%s)",
                    document.relative_to(REPO_ROOT),
                    target,
                    reference_type,
                )
                errors += 1
            else:
                logger.info("Verified %s reference: %s", reference_type, target)

            match = DOC_REFERENCE_PATTERN.search(target)
            if match:
                docs_referenced.add(f"docs/{match.group(1)}")

    docs_dir = REPO_ROOT / "docs"
    actual_docs = (
        {str(path.relative_to(REPO_ROOT)) for path in docs_dir.rglob("*.md")}
        if docs_dir.exists()
        else set()
    )

    reachable = {str(path.relative_to(REPO_ROOT)) for path in reachable_docs(DOCUMENTS)}
    orphans = actual_docs - reachable
    for doc_path in sorted(orphans):
        warnings += 1
        logger.warning(
            "Documentation file is unreachable from AGENTS.md or README.md: %s",
            doc_path,
        )
    directly_linked = actual_docs & docs_referenced
    reachable_only = reachable & actual_docs - directly_linked
    if reachable_only:
        logger.info(
            "Reachable only through another document (%d): %s",
            len(reachable_only),
            ", ".join(sorted(reachable_only)),
        )

    for doc_path in sorted(docs_referenced - actual_docs):
        errors += 1
        logger.error("Referenced documentation file does not exist: %s", doc_path)

    if errors:
        logger.error(
            "Documentation drift check failed: %d error(s), %d warning(s)",
            errors,
            warnings,
        )
    elif warnings and args.strict:
        logger.error(
            "Documentation drift check failed in strict mode: %d warning(s)", warnings
        )
    else:
        logger.info("Documentation drift check passed: %d warning(s)", warnings)

    return 1 if errors or (args.strict and warnings) else 0


if __name__ == "__main__":
    sys.exit(main())
