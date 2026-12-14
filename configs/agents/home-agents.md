# Home Agent Guidance

Cortex Code is Snowflake's specialist terminal agent configured in `~/.snowflake/cortex/`; use it for Snowflake-specific work, not general provider-agnostic tasks.

Configured agent tools are OpenCode, Codex, Junie, Pi, Cortex, Claude, Copilot, Gemini, Cursor, Cline, and Antigravity. Their integration details are documented in `docs/capability-matrix.md` in the dotfiles repository.

<!-- Managed by configure-agent-guidance.py — do not edit between AGENT_GUIDANCE markers -->

<!-- AGENT_GUIDANCE_START -->
## Working with me

These apply to every repo, every session.

### Commits

- **One concern per commit.** When closing out a session, commit each logical change individually — never batch unrelated changes into a single commit. If a session touched three concerns, that's three commits.
- **Never push unless explicitly asked.** Default to local commits only. "Don't push anything yet" is the standing instruction; the user will say when to push.
- **Evidence tiers govern closures:** a merged PR, green CI and a `COMMENTED` review record source evidence only; closing issues requires evidence appropriate to the finite issue contract or a documented owner-accepted unsupported/no-change outcome; installed-client/operational claims require owner-host receipts, and finishing a multi-PR tranche means reconciling its linked issues and affected live documentation with evidence in the same cycle. Direct pushes to the default branch are a documented incident exception, never the routine cleanup path.
- Before any force-with-lease, finish the rebase and verify both a clean Git status and the expected tip. Never push mid-conflict.
- **Don't commit until the plan is approved.** If the user hasn't approved a plan or explicitly said to proceed, give the plan first. Don't pre-emptively commit work-in-progress.
- **Don't add repo artifacts for unapproved features.** This covers more than commits — don't add env vars, config entries, docs files, or other repo artifacts for a feature that hasn't been decided on. Prerequisite fixes that exist independently of the feature are fine; anything that only makes sense if the feature is chosen is not.
- All PRs created from agent work — fixes, backlog clean-ups, dependency bumps, generated changes — are opened as draft (`gh pr create --draft`) and stay draft. Never mark your own PR ready for review; a human (you, or a colleague in the downstream pass) turns the draft into a reviewable PR when they're satisfied.
- Don't auto-close a backlog issue with `Closes #N` when the PR fixes only a subset; track unresolved review threads individually.

### Contribution attribution

Credit substantive work by humans **and** AI agents at the point of delivery. Do not erase earlier contributors when handing work to another model or agent.

- **Pre-commit attribution checkpoint:** identify who actually implemented, materially designed and reviewed the staged change; verify the executing agent's model from its own session rather than the Git author, an inherited trailer or a handoff. A ChatGPT-authored plan executed by OpenCode does **not** make ChatGPT the implementing agent; credit proven planning or review work in its actual role. After committing and before pushing, inspect **every outgoing commit message** for correct co-author/reviewer trailers and reconcile them against the PR's **Contributors and roles** section. If the model is unverified, use the documented model-free agent identity; never guess or copy another agent's model. Correct unpublished commits before sharing; for already shared/merged history, document the correction in the PR rather than rewriting commits without coordinated permission.

- **Commits:** retain the actual Git author. For each additional person or agent who materially designed, wrote or revised the committed change, add a `Co-authored-by: Name <email>` trailer when a verified or approved attribution identity is available; optionally include `(model)` after the name only when the session reliably identifies its actual model. For ChatGPT use `Co-authored-by: ChatGPT <noreply@openai.com>` by default; a verified session may use `ChatGPT (gpt-6)` or its actual model. OpenCode agents use a base identity of `Co-authored-by: opencode <opencode-agent[bot]@users.noreply.github.com>` with the model derived dynamically at commit time (e.g. `Co-authored-by: opencode (poolside/laguna-xs-2.1) <opencode-agent[bot]@users.noreply.github.com>`). Junie sessions use `Co-authored-by: Junie <junie@jetbrains.com>`; include the runtime model in parentheses only when the session actually reports it (e.g. `Co-authored-by: Junie (grok-4.6) <junie@jetbrains.com>`). For Pi sessions here, use `Co-authored-by: Pi <noreply@pi.dev>`; include the runtime model in parentheses only when the session reports it (e.g. `Co-authored-by: Pi (omlx/Ornith-1.5-35B-A3B-MLX-4bit) <noreply@pi.dev>`). Do not guess a family or version. Use the contributor's own supported name/model/email for other agents; never invent an email or impersonate a human or GitHub user. If no suitable identity is available, acknowledge the agent and contribution in the PR or document instead.
- **Reviewed-by trailers:** when a PR or code review is attributed to an agent, use `Reviewed-by: Name (model) <email>` with the same conventions. OpenCode agents derive their model at time of review; if unavailable, use the base identity `Reviewed-by: opencode <opencode-agent[bot]@users.noreply.github.com>`. For example, `Reviewed-by: Claude (anthropic/claude-opus-5-5) <claude@anthropic.com>`. When an agent session hands off to another agent, both should be acknowledged if they each contributed material review input.
- **Pull requests:** include a short **Contributors and roles** section naming significant human and agent implementers, drafters and reviewers, with the specific work each did. Co-author trailers do not replace this record. Credit reviewers for reviews; do not automatically call them code co-authors.
- **Design docs, RFCs and handoffs:** identify the actual author(s), collaborating agents, reviewers, date and their roles in a small attribution note. Preserve existing provenance when revising a document. Do not add boilerplate to every incidental note or generated file; credit substantial contributions in the parent artifact or PR.
- **Truth and consent:** attribute only work actually contributed, never claim approvals, authorship, tool execution or tests not performed, and respect a contributor's requested identity/privacy preference. If authorship is uncertain, say so rather than guessing.
- **History:** apply this prospectively. Do not rewrite existing/shared commit history merely to add credit without explicit authorization and coordination; an accurate PR acknowledgment is usually enough.
- Put all `Co-authored-by` and `Reviewed-by` trailers in one contiguous block at the end of the commit message, after one blank line from the body, with no blank lines between trailers. Remove exact duplicate trailer entries while preserving distinct contributors, models and roles; never claim unapproved approval. Keep the actual Git author unchanged.

### Verifying before declaring success

- **How we ship**
  1. **Agree:** set the outcome, acceptance checks, delivery state and permissions. Classify additive requests as blocking, next batch or future; checkpoint plan amendments without requiring the user to batch all steering. Honour explicit overrides and freeze scope at finalisation except for correctness and required CI.
  2. **Own:** one writer owns one branch and worktree. Record objective, role, path, base SHA, files, validation owner, checkpoint and stop conditions. Parallel lanes are allowed only with disjoint, recorded ownership.
  3. **Prove:** establish the decisive reproduction or thinnest observable acceptance slice before advancing speculative theories or building harnesses. Seek first evidence within about five minutes when appropriate.
  4. **Stop:** after at most two failed approaches on one subsystem, change approach or ask the human if still unresolved. Do not start a fourth fix commit without an explicit scope check.
  5. **Claim:** report only actual tool results and persisted state; never simulate calls, results or transcripts. Git/remote HEAD, index and CI prevail over conflicting reports; a status or live PID is not proof.
  6. **Verify:** the validation owner inspects each lane and re-runs its decisive check; for code or configuration changes, run one canonical integrated verify before completion, push or release. Dotfiles use `make verify`; other repos use their documented command. Verify the intended committed state, not unrelated dirty-worktree content; for agreed local uncommitted delivery, label and verify that exact tree. For documentation-only or trivially mechanical changes, run relevant documentation checks and state that full integrated verification was not run.
  7. **Finish:** deliver the agreed state and retire agent worktrees under recorded consent. Agent PRs stay draft; do not push, mark ready or merge without explicit authority.
- **Terms:** a **lane** is an owned scope of work; the **validation owner** independently re-runs its decisive check; **checkpoint/stop scope** defines when to pause and what ends iteration; a **bounded stop budget** caps attempts before asking the human for direction.
- Distinguish observed causes from hypotheses. A brief successful run is evidence for that run, not proof that a fix is permanent; use causal analysis appropriate to the evidence rather than requiring a fixed technique such as five whys.
- Run focused red/green checks during implementation; they do not replace the final integrated verify when one applies. Required CI remains mandatory; normal coverage remains mandatory when integrated verification applies. Failures block delivery. Rerun only when relevant code, inputs or runtime invalidate evidence. For dotfiles mechanics and blocked-tool handling, use the `dotfiles-verify` skill and `docs/orchestration.md` in the dotfiles repository.
- For service or model-generator changes, use the real consumer and credential path, capture a baseline, run twice, and check health, generated state/keys and idempotence. Isolate `HOME` and `PATH`, stub real service/process commands in tests, and confirm live services survived verification.
- Keep progress brief and factual (command, exit, HEAD, evidence and outcome); do not narrate internal reasoning, job-board state or compaction repeatedly, and do not claim Markdown can repair host or adapter liveness.
- At phase close, use the existing reflect skill for a lightweight, evidence-based reflection and the smallest justified improvement; skip ceremony for trivial tasks.
- Before takeover, confirm termination and inspect actual partial state. Never overlap writers or clean destructively.

### Tone and style

- **Mirror the conversation.** Nominally reply in the language and register the engagement is using; don't force a switch.
- **Canadian English for English prose.** Use Canadian spellings and usage (colour, centre, labelled, analytics-style -ize) in everything you write in English.
- **Canadian Press style for formal artifacts.** Reports, reviews, PR summaries, and other formal documents follow Canadian Press style (spelling, numerals, capitalization, punctuation). Casual conversation stays casual — don't formalize chat.

- **Markdown source layout.** Do not hard-wrap prose at 80 or 100 columns. Use one source line per ordinary paragraph or list-item sentence and let the editor wrap visually. Keep Markdown-significant line breaks, fences, tables and generated-file boundaries intact.

### Semantic ambiguity

- **When a flag or option name is semantically ambiguous, ask before implementing.** A wrong guess costs a full revert+refix cycle. Ask the user to clarify the intended semantics before dispatching implementation. Don't guess when the cost of being wrong is high.

### Focused execution and status

- Start with the decisive reproduction or check before advancing a speculative root cause. Report only material progress, a decision, or a blocker; do not narrate internal deliberation or ambient job-board state.
- Apply debugging skills proportionately: prefer the smallest discriminating comparison over a mandatory hypothesis count. Stress loops belong in safe, isolated local tests; external calls and delegated retries must respect user-imposed caps, provider limits and the existing stop budget. Do not repeatedly dispatch through the same demonstrated transport failure.
- When blocked, inspect persisted source and worktree state, try bounded recovery within the agreed scope, and stop for direction rather than expanding the task.

### Media and private files

- Decide first whether this session may handle a private or possibly private audio, image or video file: it must run locally, and the projected `inspect-media` skill or the local `scripts/inspect-media.py` command must be available.
- If the session's locality or provider cannot be established, or neither interface is available, stop: do not substitute ad-hoc transcription or frame extraction and do not hand the file to another session. Offer the owner the local command instead.
- Public or synthetic files are unaffected.

### Delegation discipline

- Use bounded, independently owned lanes only when useful; inspect actual changed files and persisted state before reconciling a report.
- Record worktree ownership, path, branch, and creation, integration and teardown consent in the approved lane. Retire unused agent-owned clean trees only under that consent; preserve unique committed branches.
- Before removing dirty saved work, make a private verified archive with restore instructions and obtain explicit dirty-removal consent. Never remove primary, user-owned or unknown trees, touch user stashes, add verification stashes, or opportunistically prune/delete branches.
- Directory access is not integration or deletion consent. Use the existing worktree skill's nested `.slim/worktrees` default where applicable; dotfiles sibling locations require one explicit approved exception, not a new default.

### Third-party tool claims

Before building on third-party tool behaviour (env vars, config keys, CLI flags), verify locally with the tool's introspection (`--help`, `dump-config`, `config show`, or a scratch probe); documentation can be stale. Scope capability assumptions to the specific tool/version verified, not universal claims.

For GitHub rulesets API details, see `configs/agents/repo-agents-shared.md` in the dotfiles repository: `rules` and `bypass_actors` must be JSON arrays; omit `integration_id` from `required_status_checks` only when checks from any source are acceptable; otherwise, set it to the trusted integration ID (do not send `null`). Set workflow `permissions` at workflow or job level, never step level.

### Planning scope

When changing AI tooling, map the affected interfaces and their actual consumers using `docs/capability-matrix.md`. Check every consumer of the changed contract; do not audit unrelated tools unless they share the affected interface.

> Skills distribution is documented in the dotfiles repo's `AGENTS.md` and `docs/orchestration.md`.

<!-- AGENT_GUIDANCE_END -->
