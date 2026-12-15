# Agentic review: Phase A sandbox qualification

> **Status:** Owner-authorized sandbox investigation, not production change authority.  
> **Baseline:** `main` `570d2f7a5ea329311b9093cb6328c49b443fc644`, 15 December 2026. Re-read live state before each probe.  
> **Reference:** The owner-ratified *Native agent reviews and Woofdy — Revision 3* implementation plan and #267. This runbook is an execution worksheet, not a substitute for repository policy.

## Scope and guardrails

Phase A establishes the live evidence needed for native `APPROVE` / `REQUEST_CHANGES` review publication and solo-maintainer governance. No production ruleset, branch protection, App registration, installation, key or reviewer-enable setting may be changed by executing this document. The owner has authorized the **A3 sandbox diagnostic** within an already approved registration and installation scope; any broader App registration requires a separate owner decision. Do not copy production private keys into disposable repositories.

Use an isolated disposable repository or explicitly owner-approved equivalent, a non-production branch and synthetic PR fixtures. Mirror the current review and check requirements with known check integration identities. No test fixture may be merged into the production repository. Never execute PR-authored scripts or inject App credentials into an inference job.

Record actual actor/bot numeric ID, App slug, installation/repository selection, registration permission names, installation-token permission names, PR/base/head, review ID/state/commit, rule readback, CI checks and integration IDs, review decision, merge state and observation time. Redact credentials and installation tokens. Separate `VERIFIED`, `OWNER-REPORTED`, `NOT RUN`, `UNKNOWN` and `N/A`; a successful REST `APPROVED` response is not proof of approval credit.

## A0 — baseline and preflight

1. Confirm `main`, current `AGENTS.md`, `configs/agents/home-agents.md`, `configs/agents/repo-agents-shared.md`, review-specific instructions and current open PRs/issues. Review #267, #480 and #485 without treating older ruleset counts as current.
2. Read back current ruleset `27621906`: one approving review, stale dismissal, `ci/required` and `security/required` bound to Actions integration `15368`, no bypass actors, force-push/deletion protections. Treat these values as a dated snapshot.
3. Inventory registered and installed Woofbot, OpenCode, Junie and Gemini Apps (name, bot ID, repositories and **permission names only**). Distinguish application registration permissions from each short-lived token's downscoped permissions. Do not reveal private key material.
4. Establish authorized sandbox operator, independent validation owner, fixture repository/branch, budget and stop condition. Check that the sandbox can reproduce the relevant review and CI rules; if not, report `UNKNOWN` rather than guessing.
5. Inspect current startup failures (#458), #106 closure and token permission history. Do not add `actions: write` or change existing scopes to work around an unverified failure.

## A-G — layered ruleset qualification

**Target design to prove, not deployed fact:**

- **Technical ruleset:** pull-request requirement, required `ci/required` and `security/required` from the exact integration, no force pushes/deletion, **no bypass actors**. A PR-presence rule with zero required approvals is not permission to push directly.
- **Review-governance ruleset:** one eligible approval, dismiss stale approvals, an explicit **repository administrator / pull-requests-only** bypass. Role-wide bypass is not restricted by paths; use only for owner-adjudicated protected/control-plane PRs with documented technical review. An App is never a bypass actor.

Run each case against *both rulesets active*; capture before/after API readback and GitHub rule insights when available:

| Case | Expected result |
|---|---|
| Green required checks, zero reviews, ordinary merge | Blocked by review rule |
| Green checks, eligible independent approval | Merge eligible (do not merge production PR) |
| Administrator uses PR-only review bypass with green checks | Review requirement bypassed, technical requirements still enforced |
| Administrator bypass with pending, failed, missing or wrong-integration checks | Blocked |
| Administrator attempts direct push / force push / branch deletion | Blocked |
| Reviewer App attempts direct push / bypass | Blocked |
| Live qualified `REQUEST_CHANGES` plus another approval | Blocked unless exceptional owner risk disposition is expressly authorized |
| New push after approval | Prior approval dismissed/non-counting; new review required |
| Retargeted base, changing base SHA or stale head | Re-evaluate review and checks; refuse stale review publication |

A GitHub PR-only bypass may also bypass a blocking review; do not treat the repository path convention as platform enforcement. If layering causes required-check bypass, leaves direct-push paths open, or makes ruleset admission ambiguous, **stop**. Preserve the existing production combined rule. Production migration requires a separate explicit authorization and staged readback; never temporarily remove the only working technical protection.

## A-P — App registration versus token permission matrix

Use one deterministic trusted no-model publisher, identical synthetic clean/block/repair PRs, selected-repository App installation and protected publisher environment. Exclude all AI provider credentials and mutation-capable tools from the publisher. Do not extrapolate a single App's result to another registered App.

| Test | Registration | Minted token | Authorization and decision |
|---|---|---|---|
| **A1** | Contents read (or none, if supported); Pull requests write | Pull requests write; minimal read | Preferred candidate if eligible |
| **A2** | Contents write; Pull requests write | Pull requests write, Contents read/omitted | Broader *registration* needs distinct owner approval |
| **A3** | Contents write; Pull requests write | Contents write and Pull requests write | Owner permits sandbox diagnostic within approved registration; separate approval before any broader registration or production adoption |

For each permitted matrix row prove: POST review `APPROVE` exact head, **actual** counted gate credit, `REQUEST_CHANGES` veto even with another actor's approval, same authenticated actor's repair approval, stale-push invalidation and no code mutation. Record HTTP response separately from ruleset decision. Test App-as-author/self-approval and user-controlled claimed reviewer names; do not attribute an independent review to a shared signing principal.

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
actual_bot_slug, actual_bot_id, registration_permissions,
token_permissions, rule_ids_and_source_integrations, ci_state,
rest_review_state, review_decision, merge_state, observed_result,
expected_result, evidence_url, evidence_tier, follow_up
```

Include the current-vs-target ruleset JSON **after redacting unrelated sensitive metadata**, exact fixture intent and negative results, any unavailable checks, rollback route, budget spent and the list of owner-only next actions. Do not mark the architecture production-qualified based solely on a successful mock, a review comment, green CI, or a ruleset schema acceptance. Stop immediately for credential exposure, unexpectedly counted stale approval, unguarded technical bypass, false approval of the blocking fixture or unexplained App actor mismatch.

**Phase A exit:** evidence-backed decision on ruleset layering and A1/A2/A3 eligibility, with UNKNOWN cases clearly retained and production settings unchanged. The bounded B/B2 source PRs may be prepared independently, but formal publishing and downstream rollout remain disabled until their own gates pass.

## Attribution and change control

Randy Tarampi specified the mission and ratified the scope/permissions. ChatGPT (GPT-6) authored this execution runbook from the ratified plan. Gemini's owner-supplied R1 and R2 plan reviews informed the design but did not execute Phase A. Actual experiment authors, models, approvers and evidence must be recorded later, not inferred from this plan.

Follow `AGENTS.md`, home/repo shared instructions and the PR template. Keep PRs draft, verify their current heads, and obtain owner authorization for production settings, keys, external provider spend, promotion, review bypass use and merge. Do not close #267 without the finite positive and negative operational evidence.
