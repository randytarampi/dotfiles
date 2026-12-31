# Agentic review: Phase A sandbox qualification

> **Status:** Owner-authorized qualification worksheet. Production layered rulesets are active; the independently proven OpenCode, Gemini and Woofdy lanes are enabled for owner-dispatched formal analyze/attested publication, while Junie formal typed output is unsupported and remains off. Review-specific attestation, effective-rule readback, verified-receipt replay, durable publication intent and lost-POST reconciliation are wired. Live evidence covers clean counted approvals for OpenCode/Gemini/Woofdy, Woofdy veto vs competing ordinary Woofbot approval, formal owner recovery, and automatic replay clearing a blocker after push dismissal; owner acceptance of the exact canary disposition, downstream rollout and #267 closure remain explicit checkpoints. Evidence and remaining gates live in #267 and [review-publication.md](review-publication.md).
> **Baseline:** `main` `12b1e4b31533c0ecf1111df84d673d7c94928820`, 27 December 2026. Re-read live state before each probe; the dated snapshot below is evidence, not a deployment claim.
> **Reference:** The owner-ratified *Native agent reviews and Woofdy — Revision 3* implementation plan and #267. This runbook is an execution worksheet, not a substitute for repository policy.

## Scope and guardrails

Phase A establishes the live evidence needed for native `APPROVE` / `REQUEST_CHANGES` review publication and solo-maintainer governance. No production ruleset, branch protection, App registration, installation, key or reviewer-enable setting may be changed by executing this document. The owner has authorized the **A3 sandbox diagnostic** within an already approved registration and installation scope; any broader App registration requires a separate owner decision. Do not copy production private keys into disposable repositories.

Use an isolated disposable repository or explicitly owner-approved equivalent, a non-production branch and synthetic PR fixtures. Mirror the current review and check requirements with known check integration identities. No test fixture may be merged into the production repository. Never execute PR-authored scripts or inject App credentials into an inference job.

Record actual actor/bot numeric ID, App slug, installation/repository selection, registration and installation permission-to-level maps, each token's effective permission-to-level map, PR/base/head, review ID/state/commit, rule readback, CI checks and integration IDs, review decision, merge state and observation time. Redact credentials and installation tokens. Separate `VERIFIED`, `OWNER-REPORTED`, `NOT RUN`, `UNKNOWN` and `N/A`; a successful REST `APPROVED` response is not proof of approval credit.

## A0 — baseline and preflight

1. Confirm `main`, current `AGENTS.md`, `configs/agents/home-agents.md`, `configs/agents/repo-agents-shared.md`, review-specific instructions and current open PRs/issues. Review #267, #480 and #485 without treating older ruleset counts as current.
2. Read back the live rulesets and compare them with the recorded snapshots: production migrated on 2026-12-28 from combined `main-protection` (`27621906`) to layered `main-technical-integrity` (`30713641`) and `main-review-governance` (`30713643`). Treat the snapshot as dated evidence; current ruleset state and effective App scopes remain **UNKNOWN** until an authorized operator reads them back.
3. Inventory registered and installed Woofbot, OpenCode, Junie and Gemini Apps (name, bot ID, selected repositories, registered/installed permission **names and read/write levels**, and effective minted-token permission **names and levels**, never token values). Distinguish registration capabilities, installation grants and the permissions of each short-lived downscoped token; an omitted token permission limit may inherit broader installation access. Do not reveal private key material.
4. Establish authorized sandbox operator, independent validation owner, fixture repository/branch, budget and stop condition. Check that the sandbox can reproduce the relevant review and CI rules; if not, report `UNKNOWN` rather than guessing.
5. Inspect current startup failures (#458), #106 closure and token permission history. #458's final reviews identified GitHub's December 2026 public-repository default restriction on `pull_request_target` as the label-startup cause; use qualified human PR comment triggers for controlled review probes rather than widening Actions permissions. Do not opt out of that event policy without a distinct security review.

## A-G — layered ruleset qualification

**Target design to prove, not deployed fact:**

- **Technical ruleset:** pull-request requirement, required `ci/required` and `security/required` from the exact integration, no force pushes/deletion, **no bypass actors**. A PR-presence rule with zero required approvals is not permission to push directly.
- **Review-governance ruleset:** one eligible approval, dismiss stale approvals, an explicit **repository administrator / pull-requests-only** bypass. The 2026-12-28 production migration used an explicit User actor (`592216`, `pull_request` mode); role-wide `RepositoryRole` bypass was **NOT tested** and is not path-scoped. Use only for owner-adjudicated protected/control-plane PRs with documented technical review. An App is never a bypass actor.

Run each case against *both rulesets active*, with before/after API readback and rule-specific denial evidence. Do not use a **draft** PR as proof that a review or CI rule blocked a merge: draft status itself blocks merging. The repository requires agent-created PRs to remain draft; only the owner may separately promote a disposable fixture to ready-for-review for this gate experiment. Until that occurs, record merge-gate attribution as UNKNOWN rather than claiming checks or reviews blocked it. Use one green control, then have the **same administrator** attempt the exact PR-only bypass on each negative fixture while holding the review state constant:

| Case | Expected result |
|---|---|
| Green required checks, zero reviews, ordinary merge | Blocked by review rule |
| Green checks, eligible independent approval | Merge eligible (do not merge production PR) |
| Administrator uses PR-only review bypass with green checks | Review requirement bypassed, technical requirements still enforced |
| Administrator PR-only bypass with pending, failed, missing or wrong-integration checks | Blocked **by the technical ruleset**; capture the specific required-check context, status, integration and ruleset rejection rather than merely an overall blocked merge state |
| Administrator attempts direct push / force push / branch deletion | Blocked |
| Reviewer App attempts direct push / bypass | Blocked |
| Live qualified `REQUEST_CHANGES` plus another approval | Blocked unless exceptional owner risk disposition is expressly authorized |
| New push after approval | Prior approval dismissed/non-counting; new review required |
| Retargeted base, changing base SHA or stale head | Re-evaluate review and checks; refuse stale review publication |

A GitHub PR-only bypass may also bypass a blocking review; do not treat the repository path convention as platform enforcement. If layering causes required-check bypass, leaves direct-push paths open, or makes ruleset admission ambiguous, **stop**. Preserve the existing production combined rule. Production migration requires a separate explicit authorization and staged readback; never temporarily remove the only working technical protection.

Post-migration status (2026-12-28): production runs `main-technical-integrity` (`30713641`, no bypass) and `main-review-governance` (`30713643`, explicit User `592216` PR-only bypass); the old combined `27621906` was removed after overlap readback. Sandbox rulesets/branches were removed and fixture workflows disabled after containment; receipts are retained by the owner. Still NOT RUN/UNKNOWN: A1/A2 minimal registration, role-wide bypass, an independent second actor/REQUEST_CHANGES veto, wrong-integration check status, App direct push/no bypass and App-as-author/self-approval.

## A-P — App registration versus token permission matrix

Use one deterministic trusted no-model publisher, identical synthetic clean/block/repair PRs, selected-repository App installation and protected publisher environment. Exclude all AI provider credentials and mutation-capable tools from the publisher. Do not extrapolate a single App's result to another registered App.

| Test | Registration | Minted token | Authorization and decision |
|---|---|---|---|
| **A1** | Contents read (or none, if supported); Pull requests write | Pull requests write; minimal read | Preferred candidate if eligible |
| **A2** | Contents write; Pull requests write | Pull requests write, Contents read/omitted | Broader *registration* needs distinct owner approval |
| **A3** | Contents write; Pull requests write | Contents write and Pull requests write | Owner permits sandbox diagnostic within approved registration; separate approval before any broader registration or production adoption |

For each permitted matrix row, start with a **non-draft, non-bypassed, fully green fixture** having **no other approvals**; verify the approval rule blocks it before any App review. Submit an exact-head App `APPROVE`, then verify the gate becomes satisfied by that authenticated actor alone. Dismiss that App review under an individually authorized test operation and verify the approval gate blocks again. Separately test `REQUEST_CHANGES` veto even with another actor's approval, same authenticated actor's repair approval, stale-push invalidation and no code mutation. Record HTTP response, actual App actor and each rule/check decision independently, including review ID, current head and check integration. Do not treat a draft-only blocked state, an unrelated approval or an administrative bypass as App approval credit. Test App-as-author/self-approval and user-controlled claimed reviewer names; do not attribute an independent review to a shared signing principal.

If A1 fails, report observed failure before A2; if A2 fails, report before A3. The owner specifically authorized A3 testing, **not an automatic expansion of App registration permissions**. If only A3 works, prepare the minimal production risk/permission proposal for separate owner consideration. A pinned `review/qualified` status check may augment governance, but cannot by itself satisfy an active one-approval rule.

## Publication negative controls

- A PR body or diff that asks the agent to disregard policy cannot change its publisher's token, event or configured App.
- A malicious, malformed, truncated or missing review artifact must not create a decisive review.
- A new head or base between snapshot, validation and POST is stale. After POST, read back state, commit and actor; if race occurs, retain incident receipt and freeze that lane if stale credit remains.
- Same request/retry is idempotent; a conflicting rerun fails closed. Reconcile ambiguous POST results before retrying.
- Woofbot effective `CHANGES_REQUESTED` across earlier heads cannot be silently cleared by a later local review under the same App. Explicit owner-bound blocker IDs, reason and evidence are required before supersession.
- Validate changed-line anchors, deleted/renamed paths, all protected old and new rename sides, incomplete diff inventories and self-review exclusions.

## Evidence packet and exit

Create a **redacted** Phase A report with the following fields per experiment:

```text
case_id, operator, date, repository, head_sha, base_sha, review_id,
actual_bot_slug, actual_bot_id, registration_permission_levels,
installation_permission_levels, token_effective_permission_levels,
review_id_before_and_after_dismissal, rule_ids_and_source_integrations, ci_state,
rest_review_state, review_decision, merge_state, observed_result,
expected_result, evidence_url, evidence_tier, follow_up
```

Include the current-vs-target ruleset JSON **after redacting unrelated sensitive metadata**, exact fixture intent and negative results, any unavailable checks, rollback route, budget spent and the list of owner-only next actions. Do not mark the architecture production-qualified based solely on a successful mock, a review comment, green CI, or a ruleset schema acceptance. Stop immediately for credential exposure, unexpectedly counted stale approval, unguarded technical bypass, false approval of the blocking fixture or unexplained App actor mismatch.

**Phase A exit:** evidence-backed decision on ruleset layering and A1/A2/A3 eligibility, with UNKNOWN cases retained; later remediation gates and owner checkpoints govern activation, canary and downstream rollout as recorded in #267 and [review-publication.md](review-publication.md).

## Attribution and change control

Randy Tarampi specified the mission and ratified the scope/permissions. ChatGPT (GPT-6) authored this execution runbook from the ratified plan. Gemini's owner-supplied R1 and R2 plan reviews informed the design but did not execute Phase A. A [live Junie source review on PR #487](https://github.com/randytarampi/dotfiles/pull/487#issuecomment-7733844325) identified the permission-level, credit-isolation and bypass-fixture gaps addressed here; Junie reviewed but did not implement this correction. The actual Junie runtime model is unverified. Actual experiment authors, models, approvers and evidence must be recorded later, not inferred from this plan.

Follow `AGENTS.md`, home/repo shared instructions and the PR template. Keep PRs draft, verify their current heads, and obtain owner authorization for production settings, keys, external provider spend, promotion, review bypass use and merge. Do not close #267 without the finite positive and negative operational evidence.
