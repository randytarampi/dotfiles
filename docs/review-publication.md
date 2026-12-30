# Review publication contract

**Status:** formal publication code is connected and default-off; production registry lanes remain `off`/unqualified until Push B qualification and the owner activation checkpoint. Exact current rules, identities and evidence are recorded in [agentic-review-qualification.md](agentic-review-qualification.md) and #267.

## Registry

`configs/review/review-signers.json` is the lane/signer registry: lane and method ID/revision, `independent`/`owner_authority` role, App slug/ID/client ID/bot login/bot numeric ID, allowed triggers/events, capabilities, mode, qualification and credential reference names (never values). OpenCode, Junie and Gemini are independent candidates on neutral native method `native-code-review` rev 1, mode `off`/unqualified; explicit canonical `randy-review` rev 1 is reserved for a future independent Woofdy App row. `WOOFDY_*` currently aliases Woofbot and is not an independent lane. Formal mode requires `qualified: true` and explicit capabilities; non-formal lanes cannot enable formal approval/veto.

## Formal typed publication

`formal-review-dispatch.yml` is the owner-only entry point for `agentic-review.yml` formal mode. The parse job enforces the original actor, triggering actor, sender login and numeric identities against the repository owner before model credentials; formal publish requires both original and triggering actor owner. The formal job stages `configs/review/formal-review-prompt.md` from the immutable `trusted_ref` policy revision, validates typed output with `scripts/lib/review_formal_artifact.py`, and binds artifact metadata to exact head/base/diff digest, policy SHA, producer lane, registry method ID/revision and trusted prompt SHA-256. `formal_review_runner.py` rejects metadata mismatches against trusted policy/lane/prompt and validates API redirect/pagination bounds, bot identity, complete file inventory/diff, protected rename sides, checks from the expected integration, and exact head/base.

`review_publication` builds the deterministic snapshot and request; `review_publisher.plan_publication` consumes complete history and applies the same-signer ledger. Approval with active same-signer `CHANGES_REQUESTED` blockers requires either verified receipts or explicit owner reconciliation; the owner recovery path validates owner API identity and repository-owner binding, artifact SHA-256, method/policy revision, signer, repository/PR/head/base/diff and the complete active blocker set, stores the authorization digest in durable intent, rechecks state/reviews before POST, preserves publication confirmation and eligibility through lost-POST reconciliation, and writes canonical `*-recovery-receipt.json` evidence. `review_receipt_origin.py` is the standalone trusted adapter that fetches GitHub run/attempt/job/artifact metadata and bounded archive bytes to verify receipt origin and safe extraction; wiring verified-receipt replay into live planner calls remains a follow-up. A second recovery cycle still needs verified receipts or owner reconciliation for earlier cleared blockers.

Formal publication remains body-only: `comments` must be `[]`, and the runner rejects nonempty changed-line comments after anchor validation. Junie formal typed output is unsupported with the current upstream action prose summary; its ordinary comment path and checkout fix remain. Woofdy is not registered or qualified yet; its future row, adapter and credentials require the owner App setup receipt and must bind the canonical method assembly.

## Ordinary Woofbot App route

`app-review.yml` remains the owner-dispatched owner-authority path with exact-head/base checks, protected-path refusal, anchor validation, actor/base/head readback and recovery: it invokes the shared same-signer guard through `app_review_guard.py` over strict complete paginated review history before POST. Active same-signer blockers require explicit owner recovery inputs (complete blocker IDs, specific reason, evidence SHA-256); a new idempotency key does not bypass them. Successful recovery writes and uploads a canonical recovery receipt. Same-signer guard/recovery is not independent review credit; owner-authority approvals are not independent analysis.

## Limits and activation

Remaining promotion gates include receipt-origin/verified-receipt replay wiring, review-specific completeness attestation replacing the owner-dispatch fixture checkbox, authoritative target-rule readback from a trusted channel, least-privilege token/key scope verification, bounded Push B qualification on a safe disposable target (including recovery/replay, technical enforcement and non-formal regression), and the new independent Woofdy App/qualification/canary. No automatic merge, registry activation, downstream pin advance or #267 closure follows from a source merge.

Protection: policy modules and tests are in `PROTECTED_PREFIXES`; changes require owner recovery or a qualified human reviewer.
