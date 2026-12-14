#!/usr/bin/env python3
"""Check for documentation drift between AGENTS.md, README.md, and docs/."""

import argparse
import re
import sys
from pathlib import Path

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
        for target in referenced_docs(document, document.read_text(encoding="utf-8")):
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


def markdown_links(document):
    """Return link targets with fenced examples removed."""
    text = document.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    in_fence = False
    marker = None
    kept = []
    for line in lines:
        match = re.match(r"^\s*(`{3,}|~{3,})", line)
        if match:
            token = match.group(1)
            if not in_fence:
                marker, in_fence = token[0], True
            elif token[0] == marker:
                in_fence = False
            kept.append("\n")
        else:
            kept.append("\n" if in_fence else line)
    return [
        match.group(1).strip().strip("<>")
        for match in MARKDOWN_LINK_PATTERN.finditer("".join(kept))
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
    lines = path.read_text(encoding="utf-8").splitlines()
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


def check_documentation(root, roots=None):
    """Validate local Markdown links, fragments, retired guides and reachability."""
    roots = tuple(roots or (root / "AGENTS.md", root / "README.md"))
    markdown = set(roots) | set((root / "docs").glob("*.md"))
    errors = []
    for document in sorted(markdown):
        if not document.exists():
            continue
        for raw in markdown_links(document):
            parsed = re.match(r"([^#?]*)(?:#([^?]*))?", raw)
            target, fragment = parsed.group(1), parsed.group(2)
            immutable = re.fullmatch(
                r"https://github\.com/randytarampi/dotfiles/blob/[0-9a-fA-F]{40}/(docs/[^?#]+\.md)",
                raw,
            )
            if immutable:
                if immutable.group(1) not in RETIRED_DOCS:
                    continue
                continue
            if target.startswith(("http://", "https://", "//")):
                if "github.com/randytarampi/dotfiles/blob/" in target:
                    errors.append(
                        f"{document}: historical retired link must use immutable SHA: {raw}"
                    )
                continue
            if not target:
                resolved = document
            else:
                resolved = (document.parent / target).resolve()
            try:
                relative = resolved.relative_to(root.resolve()).as_posix()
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
        doc = frontier.pop()
        if doc in reachable or not doc.is_file():
            continue
        reachable.add(doc)
        for raw in markdown_links(doc):
            target = raw.split("#", 1)[0].split("?", 1)[0]
            if not target or re.match(r"^[a-zA-Z][\w+.-]*:", target):
                continue
            candidate = (doc.parent / target).resolve()
            if candidate.suffix == ".md" and candidate.exists():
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
