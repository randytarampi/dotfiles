# Woofbot same-signer blocker guard (pure source candidate)

This is the B0a source-only component for the same-signer Woofbot problem: a second local reviewer published under the shared Woofbot App must not silently clear an earlier local `REQUEST_CHANGES`. It provides `scripts/lib/woofbot_review_guard.py`, a side-effect-free ledger/reconciliation/receipt validator. **No workflow or payload wiring is included or activated by this slice; the existing #480 path remains unchanged.**

## Ledger semantics

- `parse_pages` strictly parses concatenated GitHub review arrays; truncated, duplicated-property, non-array, empty, excessive or malformed history fails closed (`ReviewGuardError`).
- `parse_review_chronology` validates review IDs, actor identity/slug agreement, timestamps with timezone and signer states, ignores foreign actors, and orders signer reviews by GitHub `submitted_at` chronology (ID only breaks ties). Numeric IDs are not chronology; same-timestamp decisive signer events are rejected as ambiguous rather than guessed.
- `build_ledger` returns `active_blockers` (current signer `CHANGES_REQUESTED` reviews not cleared by a verified receipt), `issues` for untrusted markers or invalid receipts, and ordered review IDs. `DISMISSED` is an API state, not proof of prior blocker provenance: a dismissed review is not an active blocker and does not clear an active blocker. Old approvals do not automatically trust/clear anything.
- A review body marker (`woofbot-supersedes`) alone never clears a blocker. It is recorded as an untrusted issue and blockers remain, while the history is still usable for explicit owner reconciliation.

## Receipt validation

`validate_receipt` keeps a canonical receipt payload separate from externally verified origin metadata. The receipt carries schema/version, blocker IDs, reason, evidence digest, review ID/state/commit/server timestamp (review `submitted_at`), review body SHA-256 and issue/expiry timestamps; it contains no artifact/archive digest. The separate verification metadata carries the authoritative artifact ID, name, normalized archive digest, bounded size, expiry state, run ID/attempt, workflow path/revision, run ref, event, repository/repository ID/PR, base/head/merge-base/diff, original owner and rerun actor identities, publisher job, policy version and actual signer identity. `verified_receipts=[(receipt, verification), ...]` validates each receipt against its own independently verified metadata, allowing multiple reconciliation cycles from distinct runs/attempts and avoiding a self-referential archive digest. Both the API review commit and receipt commit must equal verified `head_sha`; review server timestamp and body digest must match; signer, rerun actor and publisher context must match. Expiry is evaluated at decision time: an expired or invalid receipt stops clearing its blockers on replay (conservative revival) until a fresh verified receipt or owner reconciliation. Receipts are supplied as separate data; model review bodies are not edited and cannot mint markers.

This pure validator checks schema and binding only. The future B0b adapter must verify that the receipt really came from a known protected workflow revision, actual owner run/attempt/event, and trusted run-scoped artifact identity before passing it here; a matching artifact name or caller-supplied URL is not enough.

## Explicit owner reconciliation

When blockers are active, `evaluate_guard` fails closed unless either a valid verified receipt clears the exact active set or an explicit owner reconciliation object is supplied with the exact sorted complete blocker IDs, a specific non-generic reason, and an evidence digest. Partial, superset, unsorted, duplicated, future or foreign IDs are rejected. This is a recovery mechanism for known history with untrusted/malformed markers; corrupt or incomplete history (parse failure, missing actor, duplicate IDs, pagination limit) stops rather than inventing reconciliation. No mass-dismiss and no silent blocker drop is supported.

## Scope limit

This source slice does not verify or activate GitHub workflows, App credentials, owner dispatch, concurrency, post/readback, ambiguous POST recovery or live gate credit. Those belong to B0b after isolated lifecycle proof. An App review remains owner-authority signing, not independent analysis. The old #489 candidate is closed as superseded at preserved ref `94fdda62` and must never be merged as-is; this #515 module is its source-level successor and remains without live wiring or activation.
