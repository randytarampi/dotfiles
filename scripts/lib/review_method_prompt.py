"""Assemble the canonical Woofdy method prompt with formal output override.

The full canonical randy-review portable prompt includes prose communication
guidance. Formal lanes must return one strict JSON object with exact body
headings; this module replaces that section in the method attachment and binds
the combined method + formal-contract digest. No model output parsing lives
here.
"""

from __future__ import annotations

from pathlib import Path

COMMUNICATION_HEADING = "## Communication and output"
REFERENCES_HEADING = "## References and portable bundles"
FORMAL_OVERRIDE = """## Woofdy formal output

Use the canonical engineering, facilitation, mentoring and claims-audit method above. The attached formal-review-prompt.md output contract defines the sole response format: one strict JSON object with the exact body headings `## Scope and head`, `## Verified`, and `## Limits`. Set the JSON top-level `verdict` to the canonical Code-review verdict only (`ready` when the inspected scope has no material blocking defect; `not_ready` for material blockers). State a separate Final merge readiness assessment inside the body, but do not downgrade the top-level code-review verdict because required checks, governance or authorization are owned and enforced independently by the trusted adapter. Do not declare check state or trusted adapter metadata UNKNOWN or emit decision_relevant limits about them. Return only the JSON object: no Markdown fences, headings, preamble or trailing commentary outside it."""


def canonical_formal_method(root: Path) -> str:
    """Return canonical randy-review text with formal output section override."""
    canonical = (root / "configs" / "review" / "code-review-prompt.md").read_text(
        encoding="utf-8"
    )
    if canonical.count(COMMUNICATION_HEADING) != 1:
        raise ValueError("canonical prompt must contain one communication section")
    if canonical.count(REFERENCES_HEADING) != 1:
        raise ValueError("canonical prompt must contain one references section")
    start = canonical.index(COMMUNICATION_HEADING)
    end = canonical.index(REFERENCES_HEADING, start)
    return canonical[:start] + FORMAL_OVERRIDE + "\n\n" + canonical[end:]


def woofdy_prompt_bytes(root: Path) -> bytes:
    """Return method + formal contract bytes whose digest is bound in artifacts."""
    method = canonical_formal_method(root).encode("utf-8")
    formal = (root / "configs" / "review" / "formal-review-prompt.md").read_bytes()
    return method + b"\n\n" + formal
