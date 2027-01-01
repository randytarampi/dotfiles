#!/usr/bin/env python3
"""Verify hash trigger coverage in run_onchange scripts.

Scans .chezmoiscripts/run_onchange_*.sh.tmpl for hash trigger comments
and reports which config/script files are covered.

Exit codes:
  0 — all tracked files have hash trigger coverage
  1 — some files lack hash trigger references
"""

import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
CONFIGS_DIR = REPO_ROOT / "configs"
CHEZMOI_SCRIPTS = REPO_ROOT / ".chezmoiscripts"
NON_TRACKED_CONFIGS = {
    "configs/opencode/acp-agents.json",
    "configs/opencode/ci/opencode.json",
    "configs/review/code-review-prompt.md",
    "configs/review/compact-engineering-prompt.md",  # exported for manual use, not a deploy input
    "configs/review/native-code-review-prompt.md",  # CI-only neutral review guidance, not a deploy input
    "configs/review/method-evaluation.md",  # offline research, not an installed skill
    "configs/review/app-review-template.md",  # review-body template used by the App review workflow, not a deploy input
    "configs/review/assets-manifest.json",
    "configs/review/review-signers.json",  # CI-only review signer registry, not a deploy input
    "configs/review/formal-review-prompt.md",  # CI-only formal review output contract, not a deploy input
    # Point-in-time catalogue snapshots (PR E0) are review documentation, not
    # deploy inputs; a hash trigger would rerun config on every snapshot.
    "configs/litellm/model-snapshot-2026-10-22.md",
    # Media probe fixtures are used by the on-demand qualification command, not
    # by chezmoi deployment.
    "configs/media-probe/fixtures.json",
}
# Scripts that are verification/audit tools, not config inputs — no hash trigger needed
NON_TRACKED_SCRIPTS = {
    "scripts/check-env-coverage.py",
    "scripts/check-hashes.py",  # self — doesn't need to track itself
    "scripts/report-bootstrap-capabilities.py",  # Read-only OS/CPU report used in CI, never a chezmoi deploy/config input
    "scripts/collect-bootstrap-acceptance.py",  # Read-only acceptance receipt collector; never a chezmoi deploy/config input
    "scripts/report-executable-architecture.py",  # Read-only CI diagnostic; never a chezmoi deploy/config input
    "scripts/install-lint-tools.sh",  # Makefile/CI-only toolchain installer; never a chezmoi deploy input
    "scripts/check-docs-drift.py",  # Makefile-only verification tool
    "scripts/check-mcp-parity.py",  # Makefile-only verification tool
    "scripts/cleanup-brewfiles.py",  # Makefile-only cleanup tool
    "scripts/cleanup-project.py",  # Makefile-only cleanup tool
    "scripts/show-categories.py",  # Makefile-only category management tool
    "scripts/verify-iterm2.py",  # Makefile-only verification tool
    "scripts/verify-local-service-readiness.py",  # Read-only anonymous loopback diagnostic; explicit operator gate, never a deployed config input
    "scripts/verify-local-capabilities.py",  # On-demand owner-gated probe; writes a private cache, never a deployed config input
    "scripts/verify-local-context.py",  # On-demand owner-gated effective-context probe; never a deployed config input
    "scripts/lib/local_context_metrics.py",  # Library of the on-demand context probe; never a deployed config input
    "scripts/summarize-local-utility-benchmarks.py",  # Offline operator-supplied JSON summarizer; reads local benchmark evidence, never a deployed config input
    "scripts/check-plugin-consistency.py",  # Makefile-only verification tool
    "scripts/precommit-text-hygiene.py",  # Staged-file commit hook helper; never a chezmoi deploy or config input
    "scripts/precommit-json-check.py",  # JSON validation hook; reads multiple staged paths without changing them
    "scripts/release-drift-inventory.py",  # Read-only CI release inventory; never a chezmoi deploy input
    "scripts/verify-worktree-ready.py",  # Makefile-only worktree preflight helper
    "scripts/lib/worktree_readiness.py",  # Makefile-only helper; not deployed config input
    "scripts/lib/poetry_readiness.py",  # Makefile-only helper; not deployed config input
    "scripts/check-model-drift.py",  # Makefile-only verification tool
    "scripts/litellm-costs.py",  # Makefile-only verification tool
    "scripts/lib/embedding_inventory.py",  # Library of the read-only #85 embedding inventory; not a deployed config input
    "scripts/detect-embedding-inventory.py",  # Owner-gated read-only H1 CLI; not a deployed configuration input
    "scripts/lib/litellm_cost.py",  # Library of the costs CLI; not deployed config input
    "scripts/lib/strict_free_admission.py",  # Pure E1.0 review policy; not used by deployed generators
    "scripts/generate-codex-catalogue.py",  # Owner-only manual catalogue generator; never deployed automatically
    "scripts/configure-claude-3p-profiles.py",  # Explicit owner-run Claude-3p profile generator; no chezmoi deployment hook
    "scripts/lib/strictfree_guarded_send.py",  # Opt-in STT route-probe pre-send guard; no chezmoi deployment input
    "scripts/lib/strict_free_executor.py",  # Synthetic test adapter only; no deployed request consumer
    "scripts/lib/strictfree_evidence.py",  # Read-only owner-only key-scope evidence library; not a deployed pre-send guard
    "scripts/litellm-oauth.py",  # Interactive one-time OAuth bootstrap; mutates ~/.config/litellm caches, not deployed config
    "scripts/litellm-db-prune.py",  # Manual maintenance CLI; targets the live gateway DB tables, not deployed config
    "scripts/litellm-spend-backfill.py",  # Manual maintenance CLI; reprices live spend rows, not deployed config
    "scripts/claude-desktop-credential-helper.py",  # Manual Desktop helper; never a chezmoi deploy input
    "scripts/export-claude-desktop-gateway.py",  # Manual stdout-only profile exporter; never deployed or run automatically
    "scripts/check-heredocs.py",  # Makefile-only lint tool (heredoc validation)
    "scripts/anchor-review-ref.py",  # Makefile-only workflow maintenance tool
    "scripts/ci-codegraph.sh",  # CI-only asset verified by check-ci-assets
    "scripts/run-local-review.sh",  # local-only asset verified by check-ci-assets
    "scripts/app-review-payload.py",  # Workflow-only review payload builder; never a chezmoi deploy or config input
    "scripts/lib/review_envelope.py",  # Side-effect-free review admission library; not a chezmoi config input
    "scripts/lib/app_review_guard.py",  # Side-effect-free ordinary Woofbot guard helper; not a chezmoi config input
    "scripts/lib/review_receipt_origin.py",  # Side-effect-free receipt-origin adapter; not a chezmoi config input
    "scripts/lib/formal_review_artifact_origin.py",  # Formal producer artifact origin helper; not a chezmoi config input
    "scripts/lib/review_attestation.py",  # Side-effect-free review attestation verifier; not a chezmoi config input
    "scripts/lib/review_rules_readback.py",  # Side-effect-free rules readback verifier; not a chezmoi config input
    "scripts/lib/review_stack.py",  # Side-effect-free stacked-PR base validator; not a chezmoi config input
    "scripts/lib/review_method_prompt.py",  # Side-effect-free canonical method prompt assembler; not a chezmoi config input
    "scripts/lib/woofdy_setup.py",  # Side-effect-free Woofdy setup/scaffold validator; not a chezmoi config input
    "scripts/lib/woofbot_review_guard.py",  # Pure review blocker ledger/receipt validation; never a chezmoi config input
    "scripts/lib/review_publication.py",  # Pure review publication registry/adapter/request contract; never a chezmoi config input
    "scripts/lib/review_publisher.py",  # Pure trusted review publisher planner; never a chezmoi config input
    "scripts/lib/review_formal_artifact.py",  # Typed review artifact validator; never a chezmoi config input
    "scripts/lib/formal_review_runner.py",  # Trusted formal review publisher driver; never a chezmoi config input
    "scripts/submit-app-review.sh",  # Local dispatch wrapper for the App review workflow; never a chezmoi deploy input
    "scripts/onboard-agentic-review.py",  # CI-only asset verified by check-ci-assets
    "scripts/verify-ci-assets.py",  # self-verifying manifest checker
    "scripts/generate-review-bundles.py",  # CI-only generator checked by Makefile
    "scripts/configure-tailnet-opencode.py",  # Owner-only Makefile CLI; never chezmoi-deployed
    "scripts/configure-paseo-tailnet.py",  # Owner-only Makefile CLI; never chezmoi-deployed
    "scripts/configure-paseo-hermes.py",  # Owner-only Makefile CLI; never chezmoi-deployed
    "scripts/migrate-env-sections.py",  # Owner-only I2 CLI; never a chezmoi deploy input
    "scripts/detect-media.py",  # On-demand owner-gated media inspection; never a deployed config input
    "scripts/lib/media_routes.py",  # Library of the on-demand media inspection command
    "scripts/inspect-media.py",  # On-demand owner-gated media intent CLI; never a deployed config input
    "scripts/lib/media_intents.py",  # Library of the on-demand media intent CLI
}

# Hash trigger pattern: # <path>: {{ include "<path>" | sha256sum }}
HASH_PATTERN = re.compile(
    r'^#\s+([\w/.-]+):\s*\{\{\s*include\s+"([\w/.-]+)"\s*\|\s*sha256sum\s*\}\}'
)
GATE_PATTERN = re.compile(r"\$\{(DOTFILES_RUN_[A-Z0-9_]+)")
ENV_FINGERPRINT_PATTERN = re.compile(r'env\s+"(DOTFILES_RUN_[A-Z0-9_]+)"')
PYTHON_GATE_PATTERN = re.compile(
    r"(?:os\.environ(?:\.get|\.setdefault)|os\.getenv|\b_gate)\(\s*['\"](DOTFILES_RUN_[A-Z0-9_]+)"
)
SCRIPT_REFERENCE_PATTERN = re.compile(r"scripts/[\w./-]+\.(?:sh|py)")
SOURCED_LIB_PATTERN = re.compile(
    r"(?:source|\.|\s)\s+[^\n#]*?(scripts/lib/[\w.-]+\.sh)"
)


def _child_script_gates(path: Path) -> set[str]:
    """Extract gate reads from a delegated shell or Python child script."""
    if not path.is_file():
        return set()
    content = path.read_text(encoding="utf-8")
    return set(GATE_PATTERN.findall(content)) | set(
        PYTHON_GATE_PATTERN.findall(content)
    )


def _referenced_children(template: Path) -> set[str]:
    """Resolve direct template references and CLI-contract child scripts."""
    contract_path = REPO_ROOT / "scripts/lib/cli-contract.json"
    try:
        entries = json.loads(contract_path.read_text(encoding="utf-8"))["scripts"]
    except (OSError, KeyError, TypeError, json.JSONDecodeError):
        entries = []
    children = {entry["path"]: entry.get("child_scripts", []) for entry in entries}
    content = template.read_text(encoding="utf-8")
    direct = set()
    for line in content.splitlines():
        if line.lstrip().startswith("#"):
            continue
        direct.update(SCRIPT_REFERENCE_PATTERN.findall(line))
    resolved = set(direct)
    pending = list(direct)
    while pending:
        current = pending.pop()
        for child in children.get(current, []):
            if child not in resolved:
                resolved.add(child)
                pending.append(child)
    return resolved


def find_hash_triggers():
    """Find all hash trigger references in run_onchange scripts."""
    covered = set()
    script_triggers = {}

    for script in sorted(CHEZMOI_SCRIPTS.glob("run_onchange_*.sh.tmpl")):
        triggers = []
        with open(script) as f:
            for line in f:
                match = HASH_PATTERN.match(line.strip())
                if match:
                    path = match.group(2)
                    covered.add(path)
                    triggers.append(path)
        if triggers:
            script_triggers[script.name] = triggers

    return covered, script_triggers


def find_missing_gate_fingerprints():
    """Find direct and delegated env gates lacking hash fingerprints."""
    missing = {}
    for script in sorted(CHEZMOI_SCRIPTS.glob("run_onchange_*.sh.tmpl")):
        content = script.read_text(encoding="utf-8")
        gates = set(GATE_PATTERN.findall(content))
        fingerprints = set(ENV_FINGERPRINT_PATTERN.findall(content))
        for child in _referenced_children(script):
            gates.update(_child_script_gates(REPO_ROOT / child))
        absent = sorted(gates - fingerprints)
        if absent:
            missing[script.name] = absent
    return missing


def find_trackable_files():
    """Find all config and script files that should be hash-tracked."""
    trackable = set()

    # All Python scripts in scripts/
    for f in SCRIPTS_DIR.glob("*.py"):
        rel = f"scripts/{f.name}"
        if rel in NON_TRACKED_SCRIPTS:
            continue
        trackable.add(rel)

    for f in (SCRIPTS_DIR / "lib").glob("*.py"):
        rel = f"scripts/lib/{f.name}"
        if rel not in NON_TRACKED_SCRIPTS:
            trackable.add(rel)

    # All shell scripts in scripts/
    for f in SCRIPTS_DIR.glob("*.sh"):
        rel = f"scripts/{f.name}"
        if rel not in NON_TRACKED_SCRIPTS:
            trackable.add(rel)

    # Sourced shell libraries are inputs to their templates even though they
    # are not top-level configure entrypoints.
    for template in CHEZMOI_SCRIPTS.glob("run_onchange_*.sh.tmpl"):
        content = template.read_text(encoding="utf-8")
        trackable.update(SOURCED_LIB_PATTERN.findall(content))

    # All config files in configs/ (recursive)
    if CONFIGS_DIR.exists():
        for f in CONFIGS_DIR.rglob("*"):
            if f.is_file() and f.suffix in (".json", ".md", ".yaml", ".yml", ".toml"):
                rel = f.relative_to(REPO_ROOT)
                if str(rel) in NON_TRACKED_CONFIGS:
                    continue
                trackable.add(str(rel))

    return trackable


def main():
    covered, script_triggers = find_hash_triggers()
    trackable = find_trackable_files()
    missing_gate_fingerprints = find_missing_gate_fingerprints()

    # Files that are trackable but not covered by any hash trigger
    uncovered = trackable - covered

    print("Hash trigger coverage report")
    print("=" * 60)

    print("\nScripts with hash triggers:")
    for script, triggers in sorted(script_triggers.items()):
        print(f"  {script}: {len(triggers)} trigger(s)")

    if uncovered or missing_gate_fingerprints:
        print(
            f"\n\u26a0\ufe0f  Files lacking hash trigger coverage ({len(uncovered)}):"
        )
        for f in sorted(uncovered):
            print(f"  \u2717 {f}")
        if missing_gate_fingerprints:
            print("\nTemplates with ungated env fingerprints:")
            for script, gates in missing_gate_fingerprints.items():
                print(f"  \u2717 {script}: {', '.join(gates)}")
        print("\nThese inputs must be referenced by run_onchange_* hash triggers.")
        sys.exit(1)
    else:
        print(
            f"\n\u2713 All {len(trackable)} trackable files have hash trigger coverage."
        )
        sys.exit(0)


if __name__ == "__main__":
    main()
