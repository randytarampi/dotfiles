# Woofbot same-signer blocker guard

This source-only component prevents a second *local* reviewer, whose review is
published under the same Woofbot App account, from silently clearing a prior
local `REQUEST_CHANGES`. It inspects all available reviews for the authenticated
Woofbot slug **and numeric ID**; a later APPROVE without an explicit authenticated
supersession receipt does not erase the local review ledger.

The workflow accepts `supersede_review_ids` as a JSON list (e.g. `[123456]`)
and a specific `supersede_reason` only from its existing owner-authenticated,
main-only manual dispatch. The guard checks all outstanding same-App blockers
across previous heads and requires the complete set of IDs. A validated
supersession adds a machine-readable receipt to the submitted GitHub review.

This is conservative: older legitimately resolved blockers without such a
receipt will require owner reconciliation. An App review is still owner-authority
signing, not independent review analysis. The GitHub workflow's serial
per-PR concurrency reduces overlapping local runs, but cannot provide atomic
compare-and-submit against external reviewers or pushes. **No production
activation or App permission change is part of this source-only PR.**

The guard must run using the trusted default-branch checkout, not PR code.
It cannot prove that the claimed local reviewer or model ran, and it cannot
dismiss another actor's review. Existing approval/head/protected-path checks
still apply. This is a preparatory slice of the ratified Phase B work.
