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
supersession adds a structured owner-authorized `woofbot-supersedes:v2` receipt
to the submitted GitHub review, retaining the original review IDs. The receipt
must sit on a review carrying the workflow's `woofbot-review:v1` marker and a
matching `**Head:**` commit; bare, legacy or malformed markers, duplicate or
unsorted IDs, and non-active/future reviews fail closed for owner
reconciliation. Dismissed review IDs are tolerated only for replay after an
explicit dismissal, not as evidence that an arbitrary dismissed review was a
blocker; every currently active blocker must still be named. The guard rejects
any incoming review body that already contains a supersession marker, so a
historical v2 receipt can only have been appended by the guard after
owner-supplied IDs matched the full active blocker set; ordinary reviews cannot
pre-seed one. Receipts submitted before the rollout epoch
(`2026-12-27T00:00:00Z`) are rejected for explicit owner reconciliation; change
the epoch only as a deliberate, documented rollout action.

The local dispatch helper exposes the same recovery inputs:

```sh
scripts/submit-app-review.sh --pr 123 --event APPROVE \
  --reviewer-name opencode --reviewer-model '<model>' \
  --head-sha '<40-hex-head>' --body-file review.md \
  --supersede-review-ids '[123456,123789]' \
  --supersede-reason '<specific evidence and repair>'
```

The workflow inputs may also be supplied directly to
`gh workflow run app-review.yml --ref main -f supersede_review_ids='[...]' -f supersede_reason='...'`.
Only the owner supplies these values; a local agent must not infer adjudication,
select a subset of blocker IDs or invent evidence.

`DISMISSED` reviews are not active blockers; a stale-dismissed approval does not
clear a blocker from an earlier `CHANGES_REQUESTED`. Historical approvals
without a valid structured receipt remain blockers and require explicit owner
reconciliation; never mass-dismiss them. An App review is still owner-authority
signing, not independent review analysis. The GitHub workflow's serial
per-PR concurrency reduces overlapping local runs, but cannot provide atomic
compare-and-submit against external reviewers or pushes; the workflow rechecks
state, head and base before POST and reads back actor, state, commit, head and
base afterwards. **No production activation or App permission change is part of
this source-only PR.**

The guard must run using the trusted default-branch checkout, not PR code.
It cannot prove that the claimed local reviewer or model ran, and it cannot
dismiss another actor's review. Existing approval/head/protected-path checks
still apply. This is a preparatory slice of the ratified Phase B work.
