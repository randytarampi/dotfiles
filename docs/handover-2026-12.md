# December 2026 documentation and review handover
**Status:** draft handover for reviewer orientation; it is not a completion certificate or an approval record. It describes the December 2026 documentation consolidation and the Woofbot review automation that followed it.
## Scope
This handover covers:
- the seven merged documentation-consolidation PRs #471–#477;
- the merged identity-bound Woofbot review submission work in #480;
- the two open follow-ups, #478 (documentation link/anchor/retired-path guard) and #479 (tier-detector precedence fixtures);
- the separate historical-document retirement work for `docs/modernization-roadmap.md`, `docs/delivery-ledger-2026-11.md` and related provenance material.
The live work queue remains GitHub issues and pull requests. This document exists to hand the source changes, evidence and open decisions to the original implementers and reviewers; it does not replace the linked issues or PR discussion.
## Delivered documentation consolidation
| PR | Delivered change | Primary guides |
|---|---|---|
| [#471](https://github.com/randytarampi/dotfiles/pull/471) | Reconciled tier selection and client acceptance facts; fixed stale readiness, ledger and timeline statements. | `docs/tiers.md`, `docs/local-service-readiness.md`, `docs/delivery-ledger-2026-11.md` |
| [#472](https://github.com/randytarampi/dotfiles/pull/472) | Decoupled roadmap duties, aligned closure policy and README transition wording. | `AGENTS.md`, `docs/modernization-roadmap.md`, `README.md` |
| [#473](https://github.com/randytarampi/dotfiles/pull/473) | Folded the tmux/zellij multiplexer reference into the OpenCode guide. | `docs/opencode.md` |
| [#474](https://github.com/randytarampi/dotfiles/pull/474) | Consolidated Copilot CLI, Cursor and VS Code acceptance records. | `docs/unmanaged-clients.md`, `docs/capability-matrix.md` |
| [#475](https://github.com/randytarampi/dotfiles/pull/475) | Folded bootstrap capability and receipt contracts into the clean-bootstrap guide. | `docs/clean-bootstrap.md`, `docs/gateway-recovery.md`, `docs/install.md` |
| [#476](https://github.com/randytarampi/dotfiles/pull/476) | Consolidated cross-client STT/TTS acceptance into the voice guide. | `docs/voice.md` |
| [#477](https://github.com/randytarampi/dotfiles/pull/477) | Consolidated local utility-model qualification into the model-updates guide. | `docs/model-updates.md` |
All seven merged after review and exact-head CI. The Woofbot approvals were owner-dispatched App records, not independent human verification. The consolidated tree passed `make verify` and the required checks where recorded in the individual PRs.
## Delivered review automation ([#480](https://github.com/randytarampi/dotfiles/pull/480))
PR #480 introduced formal App-authored `COMMENT`, `REQUEST_CHANGES` and `APPROVE` submissions for an exact reviewed head:
- `.github/workflows/app-review.yml` is dispatch-only and owner-gated on `main`; the default token is read-only and the App token performs the review write.
- The workflow verifies the minted token belongs to `woofbot-randytarampi-ca` (bot user `353209076`) before writing.
- It fetches the exact PR diff and rejects inline comments on unchanged paths, sides, lines or cross-hunk ranges. The wrapper streams changed-file and diff input without a large argument or temporary file and reports producer failures.
- `scripts/app-review-payload.py` validates the review body headings, identity, head, event, idempotency marker and protected control-plane paths. `APPROVE` is refused for changes to the review gate itself; a human must review those changes.
- `scripts/submit-app-review.sh`, the review template and the portable `woofbot-review` skill are the operator interface.
- Focused tests cover payload validation, workflow-security invariants, identity checks, diff anchors, CLI exit codes and producer failures.
### Merge and repository state
- Head `52f85126` was rebase-merged into `main` at `71d044a8`.
- Current-head CI: 29 checks SUCCESS; the CodeRabbit check was SKIPPED, and its later review was `COMMENTED`. The earlier changes-requested review was dismissed.
- `make verify` passed (exit 0); the focused review tests passed 59 tests, including a `/bin/bash` 3.2 run.
- The repository ruleset requires one approval and has no bypass actors. The owner authorized a one-time approval-rule bypass because the PR author could not self-approve and the new control-plane guard correctly refused an App approval. Only `required_approving_review_count` was temporarily set to 0; the PR was merged; the count was immediately restored to 1. No approval was fabricated and no Woofbot review was submitted for #480.
- `default_workflow_permissions` is `read`; `can_approve_pull_request_reviews` is false; the `woofbot` and `model-catalogue-publish` environments are restricted to `main`.
- The repository-level `WOOFBOT_GITHUB_APP_PRIVATE_KEY` is retained by owner decision. The environments do not isolate a repository secret; environment-secret migration is deferred. `WOOFBOT_REVIEW_ENABLED` is unset, so the workflow remains disabled until an owner enables it.
## Open follow-ups
### [#478](https://github.com/randytarampi/dotfiles/issues/478) — documentation link/anchor/retired-path guard (draft [#484](https://github.com/randytarampi/dotfiles/pull/484))
The follow-up adds a test-level guard for all root and `docs/*.md` links and heading anchors, pins the eight retired consolidation paths to their successor sections, and permits historical references only as immutable `/blob/<40-hex>/...` links. It does not retire the roadmap or delivery ledger.
### [#479](https://github.com/randytarampi/dotfiles/issues/479) — tier-detector precedence fixtures (draft [#481](https://github.com/randytarampi/dotfiles/pull/481))
The follow-up pins the nine documented precedence rows and the probe-versus-selection gates in `scripts/lib/tier_detect.sh` with hermetic stubs. It is a regression guard, not a detector or tier-policy change.
### Historical-document retirement
Draft [#482](https://github.com/randytarampi/dotfiles/pull/482) proposes retiring `docs/modernization-roadmap.md` and `docs/delivery-ledger-2026-11.md` after a crosswalk preserves unique acceptance receipts and attribution, removes live links, updates the index and keeps successor material reachable. It remains a draft pending the separate owner decision required by #478. `docs/historical-attribution-migration.md` is preparation-only; it is not permission to rewrite shared history. The retirement PR must carry the evidence crosswalk and must not claim that every historical claim has been re-qualified.
## Verification summary
| Change | Evidence |
|---|---|
| #471–#477 | Exact-head PR checks and merged-tree documentation drift/link checks; individual PR evidence remains authoritative. |
| #483 | This handover; 29 current-head checks SUCCESS at the pre-edit head; re-run after any further edit. |
| #480 | `make verify` exit 0; 59 focused tests; 29 current-head checks SUCCESS; Bash 3.2 compatibility covered. |
| #478 / #479 | Drafts [#484](https://github.com/randytarampi/dotfiles/pull/484) and [#481](https://github.com/randytarampi/dotfiles/pull/481); focused tests 17 and 27 passed, and each had 29 current-head checks SUCCESS. |
| Historical retirement | Draft [#482](https://github.com/randytarampi/dotfiles/pull/482) carries the crosswalk; 29 current-head checks SUCCESS. The owner decision and #478 rebase remain prerequisites. |
No host, installed-client, credential, download or live-service acceptance is claimed by this handover.
## Suggested review and approval order
1. [#484](https://github.com/randytarampi/dotfiles/pull/484) — the #478 link/anchor/retired-path guard; it is the base for retirement checks.
2. [#481](https://github.com/randytarampi/dotfiles/pull/481) — the #479 tier precedence and probe-gate fixture.
3. [#482](https://github.com/randytarampi/dotfiles/pull/482) — the historical retirement proposal; rebase after #484 and obtain the separate owner decision.
4. [#483](https://github.com/randytarampi/dotfiles/pull/483) — this handover; keep it last so its links and evidence describe the settled tree.
The #480 control-plane change is already merged at `71d044a8`; its review is documented in the PR and this handover, not reopened by the drafts above.

## Review checklist for original implementers
- Read #480’s workflow and payload tests for the owner gate, read-only default token, trusted checkout, App identity, exact-head freshness, diff anchors and protected-path refusal.
- Check that no review path checks out or executes PR code.
- Review #478’s retired-path mapping against the merged #473–#477 tree and its negative fixtures.
- Review #479’s stubs against `scripts/lib/tier_detect.sh`; confirm no live engine, network or inherited credential is used.
- Review the historical-document crosswalk row by row; do not accept deletion of a unique receipt or an attribution claim without its evidence pointer.
- Re-run the focused commands and, for mergeable code, `make verify` on the exact head. A `COMMENTED` review is not an approval.
## Attribution and roles
- **Randy Tarampi** — owner direction, authorization, merge and acceptance decisions.
- **opencode (`litellm/ollama-cloud/deepseek-v4.1-flash`)** — implementation, documentation, tests and verification for #480 and the cleanup follow-ups.
- **ChatGPT (GPT-6)** — original documentation consolidation and review work in #471–#477, preserved from the PR records.
- **Gemini (Web)** — prior comparative planning and review input; model ID unverified.
- **Oracle (opencode subagent; runtime model unverified)** — architecture/security review of the review automation.
- **GitHub Copilot and CodeRabbit** — automated review findings on #480; their comments are credited in the PR review responses, not treated as approvals.
- **Fixer/explorer subagents (opencode)** — bounded cleanup implementation and read-only mapping; model attribution remains with the parent session unless independently recorded.
Prior documentation-tranche credit and historical author records remain intact. This handover does not rewrite existing commit attribution.
## Rollback and recovery
- #480: revert the merged source changes and restore the repository settings if the workflow is withdrawn. The ruleset is already restored; do not leave the approval count at zero.
- #478/#479: revert the test additions; no runtime or host state changes.
- Historical retirement: restore the documents from the immutable pre-retirement revision; do not recreate mutable `/blob/main` links.
