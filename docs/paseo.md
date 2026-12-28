# Paseo

Paseo is an owner-gated agent host. This runbook covers installation and upgrades, security and exposure, daemon lifecycle, and the owner-only integrations. Native Paseo configuration writes are not a multi-writer transaction ([#173](https://github.com/randytarampi/dotfiles/issues/173)); read [concurrency](#concurrency-remains-unresolved) before any native `--apply`.

## Status and ownership

**Status:** CLI package managed by the dev-tier Brewfile at npm `@latest`; daemon/network configuration remains an opt-in pilot. Does not enable a public listener, relay, or daemon automatically. Read [remote-access.md](remote-access.md) first.

## Install and upgrade

1. Confirm an enrolled Tailscale host and mobile client, with grants limited to the intended daemon port (`6767`). Test OpenCode v2 connectivity independently before installing Paseo.
2. Install the server CLI using the existing **dev package lane**: with `DOTFILES_RUN_PACKAGES_SETUP=1` and the dev category enabled, run `make deploy`. The canonical `npm "@getpaseo/cli"` entry in `Brewfile.dev` follows the owner's stable `@latest` channel; `scripts/install-npm-brewfile-packages.sh` reconciles it into the active Node installation. For a **Paseo-only, owner-initiated install or upgrade**, run `npm install --global '@getpaseo/cli@latest'` through the active Node installation; this also works where the Homebrew dev lane is unavailable (including Windows). Do not use `brew bundle --file Brewfile.dev` as a Paseo-only command: it reconciles unrelated development packages. Avoid upgrading while Paseo-managed terminals or sessions are active. There is no separate dotfiles Paseo installer. If Desktop Paseo is already installed, avoid creating a competing daemon. This is a floating channel: check `command -v paseo`, `paseo --version`, `paseo daemon status` and the process owner after each update.
3. Interactive authentication: `paseo daemon set-password`. Explicitly disable relay with `paseo daemon config set daemon.relay.enabled false` (important for older homes, whose omitted setting may enable relay). Keep the generated bcrypt hash in user-owned `~/.paseo/config.json`; never store the plaintext in the repo, shell history, or a URL query parameter.
4. Run `python3 scripts/configure-paseo-tailnet.py` (read-only). Then `DOTFILES_RUN_PASEO_SETUP=1 python3 scripts/configure-paseo-tailnet.py --apply`. This checks `tailscale ip -4`, requires a structurally valid bcrypt hash and an **explicit** `daemon.relay.enabled: false` setting, refuses a non-default existing listener or an override such as `PASEO_RELAY_ENABLED=true`, and delegates the edit to Paseo's own `daemon config set` command, and verifies no unrelated JSON content changed. Record the original listener and private config backup first.
5. Restart via Paseo's native supervisor (`paseo daemon restart` if already running, otherwise `paseo daemon start`). Test the mobile **direct connection** to the host's Tailscale IP, port 6767, SSL off (Tailscale encrypts transport), with the Paseo password. Do not bind the daemon to `0.0.0.0`.

A stored listen address is not the active socket: foreground `PASEO_LISTEN` overrides and legacy supervisors may retain launch overrides. Check `paseo daemon status` after restart, and require the actual bound IP (not just config JSON) before mobile testing.

### Upgrading from v0.14.0

Paseo v0.15.0 supports reuse of running OpenCode v2 services. The first upgrade **still closes active terminal processes**; only subsequent restarts can preserve supported terminal sessions. Schedule installation when terminal sessions are idle and record the active daemon owner and version before the change. Agent recovery is **off by default**; enabling it is a separate user decision in Host settings → Agents. Do not silently resume coding tasks on deployment.

Before updating, make a permission-restricted backup of `~/.paseo/config.json` outside the repository. If you later downgrade to v0.14.0, restore the original config backup (or remove the new agent-resume and usage-check settings) **before** starting the older daemon. No unattended migrations or config rollback are performed by the installer.

The CLI supports the locally installed provider binaries and their existing authentication/skills/MCP configuration. Prove actual OpenCode v2 and Pi tasks in disposable worktrees, then Claude and Codex. Running `com.opencode.web` does not prove Paseo attaches to that session; the v0.15 beta adds reuse of running OpenCode services but is **not** adopted by this pilot.

## Security and exposure

### Password source of truth

Paseo supports a `PASEO_PASSWORD` environment variable for foreground daemon startup, but current upstream managed/Desktop daemon startup does not necessarily inherit caller environment overrides. In particular, placing `PASEO_PASSWORD` in `~/.env` is **not** proof that the managed daemon uses it. The native `paseo daemon set-password` is interactive; do not pipe a password to its stdin, put it on the command line, log it, write it into a public launchd plist, or rotate persisted bcrypt on every deploy.

The operator must establish the actual daemon process owner, supported secret delivery and readback privately. This repository makes no automatic password mutations. If secure managed-daemon injection is unavailable, continue using Paseo's native interactive setup, without exposing a listener.

### Read-only security check

`python3 scripts/check-paseo-security.py --access localhost --json` first loads the canonical `~/.env` (refusing when unavailable), then reads only an existing private native Paseo configuration and checks the Caddy loopback listener, declared/native relay posture, enabled Web UI, required localhost host, and owner-selected exposure mode. The checker uses the same configured domain calculation as Caddy, including `paseo.local.*` aliases in localhost mode. LAN/public **and any declared hosted relay** require stored bcrypt. Merged #187 establishes `CADDY_ACCESS` as the Caddy exposure selector and retires `DOTFILES_PASEO_PUBLIC`; there is no second public opt-in gate. Merged #189 originally forbade any `DOTFILES_PASEO_RELAY=1` intent on a Caddy route; the revised contract (owner decision) allows a **declared** hosted-relay posture to coexist with the Caddy Web UI route: the audit reports `relay: "enabled (declared)"` instead of refusing, and still fails closed on invalid relay values, an undeclared enabled native relay, loopback or `PASEO_LISTEN`/`PASEO_RELAY_ENABLED` conflicts, and missing bcrypt for LAN/public or declared hosted relay (including localhost Caddy mode). Hosted-relay reachability is owner-accepted, not verified here; the audit reports **daemon runtime, Caddy TLS and WebSockets as UNKNOWN**, because configuration is not a network acceptance test.

Owner-only acceptance must prove correct and incorrect password, missing allowlist host, alternate Host header, TLS/DNS, WebSocket upgrade, Caddy reconfiguration, and private tailnet vs public reachability using the actual installed service. Keep direct tailnet binding separate from loopback Caddy topology and do not expand the attack surface to LiteLLM, oMLX, Pi or arbitrary agent tools.

### Pre-apply settings preview

`configure-paseo-web.py --dry-run` reports the *number* of proposed changes, not their keys and values. Before native `--apply`, in the exact same owner-controlled environment as the eventual apply, inspect the **read-only** proposed keys `features.webUi.enabled`, `daemon.relay.enabled` and `daemon.hostnames` with the repository's own policy functions:

```sh
python3 - <<'PY'
import importlib.util
import os
from pathlib import Path

script = Path('scripts/configure-paseo-web.py').resolve()
spec = importlib.util.spec_from_file_location('paseo_web_preview', script)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
home = Path(os.environ.get('PASEO_HOME', str(Path.home() / '.paseo'))).expanduser()
_, original = module.read_config(home)
access = os.environ.get('CADDY_ACCESS', 'localhost').strip().lower() or 'localhost'
proposed = module.desired_config(original, access)
for key, value in module.planned_mutations(original, proposed):
    print(f'{key}: {value!r}')
PY
```

This only reads the existing private configuration and computes the precise prospective values using the same code as apply; it does not run the native setter or print the complete configuration (which may contain credentials). If the output differs from the operator-approved policy, **do not apply**. A separate private backup and quiescence are mandatory; a preview cannot fix concurrent lost updates.

### Concurrency remains unresolved

**Owner decision:** [#173](https://github.com/randytarampi/dotfiles/issues/173) was closed **not planned**, because the owner accepts manual/quiescent native configuration indefinitely instead of implementing a shared upstream lock/CAS. **The cross-process lost-update race remains real and unfixed.** Staged CLI rehearsal and a preflight readback do **not** establish cross-writer transactions. Do not enable unattended native `--apply` or claim race freedom. Before owner-invoked apply, identify and quiesce competing UI/daemon/CLI writers, back up private settings, preview, perform the native write and read back the *whole* configuration. If exclusivity cannot be demonstrated, refuse the write. Never automatically roll back a newer unrelated writer. Rehearsal, rollback and security denial acceptance are tracked by [#213](https://github.com/randytarampi/dotfiles/issues/213).

This change only adds a read-only checker and acceptance runbook. Author: ChatGPT (GPT-6); requirements/host qualification: Randy Tarampi. Live TLS/auth/session negative tests: NOT RUN here. Native cross-process race resolution: deliberately not pursued under the owner's manual-operation decision.

### Owner-only native settings maintenance checklist (#213)

The owner accepted quiescent **manual** native writes indefinitely. This is an operational compromise, not a cross-process lock; the Paseo UI, daemon and CLI can still overwrite one another. A successful `check-paseo-security.py` result proves only stored configuration constraints. It **cannot** prove the live password reached the daemon, that a network endpoint is reachable, or that another native writer has stopped.

1. **Prepare, without changing anything.** Identify the actual installed Paseo version, native `PASEO_HOME`, daemon/UI process owners and active sessions. Read the current configuration through a private, redacted file inspection; never dump credentials into a PR, console transcript or chat. Record the intended specific key/value changes.
2. **Establish an exclusive maintenance window.** Stop or quiesce *every* Paseo UI, daemon and competing CLI settings writer using the installed version's supported controls, and confirm with process inspection. If other writers or their state cannot be established, **refuse to apply**. A single `flock` in the dotfiles wrapper cannot protect against native writers.
3. **Back up before applying.** Save a private, mode-0600 copy of the entire `config.json` at an operator-chosen path outside public, version-controlled or synchronised directories. Keep it until post-restart and post-use readback confirms settings. Reject symlinks, unexpected ownership, unsafe parent modes or an existing backup path rather than replacing it.
4. **Rehearse and inspect.** Run the relevant `configure-paseo-*.py --dry-run` against the explicit home, inspect the planned scope, then use the existing *owner-only* `--apply` in the quiescent maintenance window. Normal `make deploy` remains inspection-only. Do not run multiple native setting writers concurrently.
5. **Verify the whole state.** Immediately compare the entire post-apply JSON to the desired configuration and original unrelated keys, not just the key being set. Restart only through the supported native lifecycle, then check the intended configuration again. Treat reload failure, unexpectedly changed keys or unavailable daemon as **partial/UNKNOWN**; do **not** restore an old snapshot over a newer unrelated write.
6. **Test security separately.** From a disposable host/config, test right/wrong password, required hostname rejection, relay declaration and the intended Caddy access mode; check actual TLS/WebSocket and listener exposure under an owner-approved topology. Confirm Manual metadata has a non-empty Pi-only provider list and an unavailable local model yields placeholders without cloud fallback on the **installed** Paseo version. A source-level mock is not this host evidence.
7. **Recover and record.** If the live config is still exclusively controlled and its original owner-approved snapshot is current, restore with the same private/safe procedure. Otherwise stop and request owner reconciliation; never blindly roll back over another writer. Record exact version, redacted verification receipt and each PASS/FAIL/UNKNOWN in [#213](https://github.com/randytarampi/dotfiles/issues/213). No runtime authentication tests have been performed by this documentation PR.

The bounded source tests in `scripts/lib/tests/test_paseo_operator_contract.py` pin read-only audit uncertainty, refusal of public native listeners and plaintext password, preservation of user-authored metadata provider lists, explicit Pi-only selection and inspection-only deploy wiring. They do not claim to prove cross-process quiescence, daemon key propagation or the network protocol. #173 remains closed *not planned* under the owner's accepted operator procedure.

## Boundaries and negative tests

- Paseo **CLI installation and updates** have one owner: the dev-tier `Brewfile.dev` npm lane when packages setup is enabled. The separate installer was removed to avoid double installs and PATH shadows. This follows the owner's `@latest` policy. Paseo **daemon config and Web UI setup** remain opt-in via their gates. No unattended session starts or CLI provider reconfiguration.
- Missing/broken Tailscale, unprotected Paseo daemon, existing custom listener, enabled relay, missing CLI or config: refuse instead of widening access.
- The separate Paseo Web UI lane serves its Caddy sites per `CADDY_ACCESS` when enabled and installed. A native password is required for public/LAN Caddy access and any declared hosted relay. The daemon remains loopback-only; direct-Tailscale binding is an alternative. No Cloudflare Tunnel or Tailscale Funnel is enabled. The hosted E2EE relay is owner-opt-in through `DOTFILES_PASEO_RELAY=1`, never automatic. Direct Tailscale TCP access still requires Paseo's own password.
- Test denial for the wrong tailnet identity and wrong app password. Test session continuity after app suspension and after switching between Wi-Fi and cellular; confirm terminal, diff and approval surfaces.

## Web UI through Caddy

Set a Paseo daemon password with `paseo daemon set-password`. For Caddy-only mode, explicitly disable native relay and set `DOTFILES_PASEO_RELAY=0` (the default). A declared `DOTFILES_PASEO_RELAY=1` posture coexists with the Caddy Web UI route: the owner accepts that the daemon also becomes reachable from the internet through Paseo's hosted relay. The native bcrypt password is mandatory for this posture, including `CADDY_ACCESS=localhost`, and adds admission protection beyond the relay's encrypted pairing handshake. An explicit owner-only `configure-paseo-web.py --apply` reconciles native relay drift in either direction toward the declared posture before Caddy is configured; Caddy still refuses an undeclared enabled relay or a process-level `PASEO_RELAY_ENABLED` override. With a loopback daemon, set `DOTFILES_RUN_PASEO_WEB_SETUP=1` and `DOTFILES_RUN_CADDY_SETUP=1`. `make deploy` **only checks** the native Web UI settings; it does not apply changes to Paseo config. First inspect with `make paseo-web-check`, then make a private backup and ensure no Paseo daemon, UI, CLI or other settings writer is running before explicitly calling `make paseo-web-apply`. Run `make deploy` afterward to generate/reload the Caddy routing. This is an operator procedure, not a transactional concurrency guarantee (issue #173). `CADDY_ACCESS=localhost` serves `https://paseo.localhost`; `lan` serves configured `paseo.<domain>` hosts to private ranges; `public` serves them publicly. A gate-enabled, installed service follows `CADDY_ACCESS`; the Paseo native password is the boundary in public mode. The bcrypt password is required for LAN/public Caddy exposure and whenever hosted relay is declared. The native daemon remains loopback-only, and its hostname allowlist is extended through validated CLI writes and fails closed for unlisted hosts. Caddy terminates TLS and Paseo authenticates API and WebSocket clients.

The script preflights edits in a private home and does not automatically install or start Paseo. Native config writes are not a multi-writer transaction (see issue #173): never run concurrent Paseo UI, daemon, or CLI config writers. A green read-only check or Caddy configuration is not live browser/WebSocket acceptance. Keep the public exposure opt-in and verify the actual listener, TLS, wrong-password rejection, WebSocket upgrade and hostname allowlist. A daemon listening on a direct-Tailscale IP is not simultaneously available on 127.0.0.1; treat direct tailnet binding as an alternative topology.

## Daemon refresh

The daemon keeps the Node binary and Paseo version it launched with. A Homebrew Node upgrade deletes the previous Cellar path, so plugin installs spawn a missing executable; an upgraded CLI leaves the daemon behind the version plugin floors are evaluated against.

Persisted agent records carry the same hazard. An agent created before a Node upgrade pins its MCP launch command to the daemon's then-current Cellar binary (the `shared-browser` plugin registers `process.execPath`), so after `brew upgrade node` that agent cannot spawn its MCP servers and the UI reports `Provider 'opencode' is not available` next to `provider.transport` ECONNREFUSED.

`_dot--update-system` only **reports** this condition: `paseo_stale_agent_paths` walks the two persisted locations (`config.mcpServers` and `persistence.metadata.mcpServers`), counts commands under a Homebrew `Cellar` prefix whose target no longer exists, and warns with the count and the affected file names. It never rewrites a record, because a live daemon keeps its own copy and snapshots streaming agents, so an in-place edit is either lost or races a newer write.

### Agent Node paths

Repair is an explicit offline procedure, run only while the daemon is stopped:

1. `paseo daemon stop`, then back up `"${PASEO_HOME:-$HOME/.paseo}"/agents/` to a private path and record the backup location.
2. Open each record the scan listed and inspect `config.mcpServers` and `persistence.metadata.mcpServers` for the missing executable (the scan reports record paths, not executable paths). Set that `command` to a stable symlink you have verified runs (`/opt/homebrew/opt/node/bin/node` for Homebrew Node), write the JSON to a temporary file in the same directory and rename it over the original so a partial write cannot truncate the record.
3. Start the daemon and confirm the affected agent resumes and lists commands.

An automated offline repair with backups and an ownership check is a separate, unscoped follow-up; the updater intentionally does not do it.

`make paseo-daemon-check` compares `daemonNode`/`daemonVersion` from `paseo daemon status --json` with the Node executable selected by the CLI and its version (verified via the CLI shebang or status `cliNode`, not a guessed Homebrew prefix). It exits 0 for current, 2 for proven drift, and 1 for UNKNOWN or unreadable status. All check paths are read-only; UNKNOWN never triggers automatic repair.

`make paseo-daemon-restart` requires `DOTFILES_RUN_PASEO_DAEMON_SETUP=1`, restarts a running daemon through its supervisor (`launchctl kickstart` on the Paseo LaunchAgent, a `systemctl --user` unit on Linux, or `paseo daemon restart`), and verifies that a fresh daemon instance reports the installed Node and CLI before claiming success. A failed supervisor restart is never silently replaced by another restart path. A stopped daemon is never started; the explicit restart reports that instead. A desktop-managed daemon is refused. `_dot--update-system` checks every run and restarts only with the gate on.

## ACP providers

`scripts/configure-paseo-acp.py` extends existing `configure-acp-agents.py` command contracts. Native Paseo agents (OpenCode, Claude, Codex, Pi, Antigravity) are not re-registered; Hermes retains its independent opt-in script.

`python3 scripts/configure-paseo-acp.py --dry-run` lists host-observed candidate availability and planned changes without writing. Review the actual installed CLI and published ACP arguments, then quiesce the Paseo Desktop, daemon, and all config writers. With owner approval: `DOTFILES_RUN_PASEO_ACP_SETUP=1 python3 scripts/configure-paseo-acp.py --apply --agents gemini,junie`.

No automatic registration is included in `make deploy`. Missing binaries, a user-owned divergent entry, Cortex's connection placeholder, malformed or non-private settings, and non-absolute PATH resolutions fail closed. The existing ACP wrapper registry describes candidates, **not** proof of a working ACP session. Install/authenticate agents outside this script and verify an actual `initialize`, streaming task, tool approval and denial, cancellation, reconnection and workspace use.

The script stages a private candidate config, validates it with Paseo's `daemon config get` schema reader, then atomically replaces the user-owned config and invokes `daemon reload`. The native `config set` command cannot accept a secret JSON provider map without exposing it in argv, so it is never used. A failed reload may leave the saved file changed: investigate the reported saved/reload state, never automatically roll back. The original file mode and all unrelated JSON keys are preserved. This does **not** solve the upstream lost-update race tracked in #173. Do not apply concurrently, and never auto-restore a stale snapshot on failure. Remove only an exact managed entry through an owner-approved native `config unset` after taking a backup.

Owner: Randy Tarampi (requirements and acceptance); author: ChatGPT (GPT-6), implementation and tests. Reviewer and live host proof: pending.

## MCP server

Paseo's `daemon.mcp.enabled` and `daemon.mcp.injectIntoAgents` have different security implications. The MCP server can expose agent, workspace, terminal and schedule operations, whereas injection adds these tools to each newly launched agent.

This script only proposes `daemon.mcp.enabled=true` with `daemon.mcp.injectIntoAgents=false`. It refuses pre-existing user-disabled settings and any enabled injection. There is no unattended `make deploy` integration or implicit privilege escalation. To review the proposed config: `python3 scripts/configure-paseo-mcp.py --dry-run`.

Owner-only apply (after quiescing all native config writers and backing up private state): `DOTFILES_RUN_PASEO_MCP_SETUP=1 python3 scripts/configure-paseo-mcp.py --apply`. The native Paseo CLI is rehearsed in a private copy first and checked after each live setting. This **does not fix the lost-update race in #173**. Restart the daemon; verify an authenticated MCP connection, one permitted read-only status query and denial of unauthorised actions.

Do not enable injection globally until the installed provider-specific `agents.providers.*.paseoTools` policy and session permission boundaries are reviewed. A tool catalogue restriction is not a security sandbox for a coding agent with shell access. Rollback only the exact owner-applied settings; never overwrite a newer unrelated configuration snapshot.

Authored by ChatGPT (GPT-6); requirements and host acceptance: Randy Tarampi. Host MCP connection and approvals: not tested.

### Owner-only no-injection acceptance

After enabling on a private, authenticated daemon, call MCP `list_agents` and verify an unauthorised request is denied. Launch a **new** agent and inspect its offered tools; with `daemon.mcp.injectIntoAgents=false`, none of the privileged Paseo MCP catalogue (`list_agents`, `create_agent`, `kill_agent`) may be injected. A successful MCP handshake alone does not qualify this boundary.

## Hermes ACP (no messaging gateway)

### Existing state and ownership

Hermes reads its own provider credentials from user-owned `~/.hermes` state. Paseo's `~/.paseo/config.json` is also user-owned. This integration registers only the missing `agents.providers.hermes` entry using a private staged config validated by Paseo's native `config get`, then an atomic file save and native `daemon reload`. The `config set` value argument cannot safely carry user-owned provider keys. A divergent existing Hermes entry is refused; a failed reload leaves the saved state intact for owner inspection and no rollback is attempted.

### Owner-run setup

1. Install and authenticate Hermes separately using its [official installer](https://hermes-agent.nousresearch.com/docs/getting-started/quickstart); verify `hermes --version` and `hermes status`. The dotfiles `Brewfile.dev` may include Hermes as a package but a package being present does not prove correct credentials or ACP support.
2. Add/verify Hermes ACP extra using the current upstream documentation. On current full-extras installations it is available already; otherwise from the Hermes checkout run `python -c "import pm; pm.sync_venv(['acp'], explicit=True)"` and test `hermes acp --check`. Do **not** run the interactive browser bootstrap by default.
3. Ensure Paseo is installed and its config exists. Check with `python3 scripts/configure-paseo-hermes.py` (no write). Apply explicitly using `DOTFILES_RUN_PASEO_HERMES_ACP_SETUP=1 python3 scripts/configure-paseo-hermes.py --apply`. A successful CLI config edit asks Paseo to reload available providers.
4. Inspect the saved `agents.providers.hermes.command`: the configurator uses the locally resolved **absolute Hermes executable path** rather than relying on a potentially different `PATH` in Paseo's daemon. If the Hermes binary moves, stop and reconcile the user-owned provider explicitly; do not silently rewrite it. From Paseo, launch a disposable Hermes ACP session. Validate model auth, actual streamed response, tool approvals **including denial of terminal/code-execution requests**, project working directory, cancellation and reconnection. Presence of the provider row alone is insufficient evidence. Hermes ACP can offer terminal/code-execution tools; before allowing untrusted sessions, prove Paseo surfaces approval prompts and does not silently auto-approve. If that cannot be proven, restrict the Hermes ACP toolset or block launch. Unlike Telegram/WhatsApp, no unauthenticated chat gateway is added.

The intended provider entry uses the absolute binary observed on the host (example path only):

```json
{"extends":"acp","label":"Hermes","command":["/home/owner/.local/bin/hermes","acp"]}
```

Other native and ACP providers remain user-managed. In particular, this feature neither launches Hermes as a messaging service nor gives Hermes authority to call `paseo run` or remote shell commands outside an explicitly approved local session.

### Negative tests, rollback and deferred work

Reject missing ACP extra, malformed Paseo JSON, user-authored Hermes entry, absent local CLI, and unapproved opt-in. The normal check must not change files. If the registration fails midway, inspect `~/.paseo/config.json` and preserve all user entries; ask the owner before restoring a backup. Roll back **only** the dotfiles-added `agents.providers.hermes` entry using Paseo's native `daemon config unset agents.providers.hermes` after confirming it is still identical to the managed entry.

Messaging, cron delivery, WhatsApp/Telegram, generic remote computer control, and a Hermes-to-Paseo broker remain deliberately out of scope.

References: [Hermes ACP](https://hermes-agent.nousresearch.com/docs/user-guide/features/acp), [Paseo custom providers](https://paseo.sh/docs/custom-providers), [Paseo configuration](https://paseo.sh/docs/configuration), [Paseo remote access](#install-and-upgrade).

## Speech

The source of truth for local speech is oMLX's inference-visible model inventory and its independent status flags. This adapter ranks **qualified** STT/TTS separately: explicit request, previously selected model (while still qualified), then pinned, favourite, and stable discovery order. It excludes known-unqualified TTS and refuses all endpoints except loopback.

Use `DOTFILES_RUN_PASEO_VOICE_SETUP=1` and `python3 scripts/configure-paseo-voice.py --probe-routes` for an explicit local speech inference probe; the command probes but writes nothing, and only `--probe-routes … --apply` writes the private adapter. `--dry-run` without probing prints the offline plan. Probing submits a synthetic transcription and speech request, using exact model IDs and the selected `DOTFILES_VOICE_TTS_VOICE` (default serena). No model is auto-downloaded. For direct mode (`DOTFILES_USE_LITELLM_PROXY=0`), the route is oMLX loopback. For gateway mode (`=1`), the adapter requires the distinct `clients/paseo.key`, an exact served gateway alias and successful `/v1/audio/transcriptions` and `/v1/audio/speech` probes. When the gateway serves no speech route, complete evidence (a fetched served inventory plus the generated-config ledger) and `DOTFILES_USE_DIRECT_MEDIA_FALLBACK=1` select the direct oMLX route using its own endpoint and `OMLX_API_KEY`; with the gate off the adapter refuses and names it, and an unreachable or unverifiable gateway never authorises a fallback.

Owner-only apply: `DOTFILES_RUN_PASEO_VOICE_SETUP=1 python3 scripts/configure-paseo-voice.py --probe-routes --local-vad-models-dir '/VERIFIED/absolute/Paseo/models/local-speech' --apply` writes a new private `~/.local/share/paseo/dotfiles-voice.env` with exact `STT_MODEL`, `TTS_MODEL`, `TTS_VOICE`, per-protocol keys and loopback URLs. It refuses to overwrite an existing different file or follow symlinks; turning the gate off after a fallback therefore leaves the saved adapter in place until the owner reconciles or removes it deliberately. The env file is **not automatically loaded** by managed/Desktop Paseo. Only a foreground daemon launch explicitly supplied this environment can use it; owner must validate their actual supervisor's secret delivery. With **v0.15.4**, provider environment variables take precedence over persisted provider selection **only when the supervised daemon actually receives them**; otherwise its persisted `features.dictation` and `features.voiceMode` govern. Review those fields and the effective requested/effective runtime providers after any authorised native change. The local VAD directory argument must be substituted with an actually discovered host path; no model-data path is created or inferred by this adapter.

Do not claim that passing a route probe demonstrates a real iPhone/iPad transcription or voice response. Verify both modes, hot restart, wrong speaker, auth rotation, and no cloud egress on the installed host before promoting any client preference. Never source this file into an unrelated global shell, commit its secret contents or copy the Open WebUI credential.

Owner and host approval: Randy Tarampi. Implementation: ChatGPT (GPT-6). Live audio and effective managed-daemon environment: NOT RUN.

### Realtime voice: native local turn detection with direct oMLX STT/TTS (#222)

A reported phone banner, `Realtime voice is unavailable: turn-detection service is not ready`, matched a daemon that requested `voiceTurnDetection=openai` but had no matching detector. **A successful local TTS HTTP probe never proves realtime voice.**

Paseo **v0.15.4** upstream source has an independent turn-detection provider resolver (environment `PASEO_VOICE_TURN_DETECTION_PROVIDER`, default `local`) and a bundled worker-backed local Sherpa/Silero ONNX VAD provider. Upstream references: [speech-config-resolver.ts at v0.15.4](https://github.com/getpaseo/paseo/blob/v0.15.4/packages/server/src/server/speech/speech-config-resolver.ts), [local/runtime.ts](https://github.com/getpaseo/paseo/blob/v0.15.4/packages/server/src/server/speech/providers/local/runtime.ts), [Silero provider](https://github.com/getpaseo/paseo/blob/v0.15.4/packages/server/src/server/speech/providers/local/sherpa/silero-vad-provider.ts).

The generated **private** `dotfiles-voice.env` explicitly requests **`PASEO_VOICE_TURN_DETECTION_PROVIDER=local`**, plus the required **`PASEO_LOCAL_MODELS_DIR`**. Upstream `shouldIncludeLocalProviderConfig()` does **not** count local turn detection alone when STT/TTS all use `openai`; without a local model directory (or persisted `providers.local.modelsDir`) Paseo creates no local worker and VAD remains unavailable. The adapter therefore **refuses `--apply` without an explicit absolute `--local-vad-models-dir` (or `PASEO_LOCAL_MODELS_DIR`)**, and refuses symlinked paths. Supply the resolved local-speech model directory from the installed Paseo home; do not guess or create/download model data from this tool. The adapter requests `PASEO_DICTATION_STT_PROVIDER=openai`, `PASEO_VOICE_STT_PROVIDER=openai`, and `PASEO_VOICE_TTS_PROVIDER=openai` because *those* OpenAI-shaped audio endpoints point at the already-qualified **direct loopback oMLX** server. No remote turn-detection API, cloud route or replacement STT/TTS model is introduced. Setting all three providers to `local` would switch transcription and synthesis to Paseo's bundled ONNX models and is **not** this integration.

**Owner-host acceptance and safe cutover (NOT RUN):**

1. Perform a read-only inventory of the installed `paseo --version`, daemon executable owner, effective `voiceTurnDetection/voiceStt/voiceTts/dictationStt` reconciliation, local worker health, Silero model availability and the selected private speech adapter's file mode. Do not disclose credentials, copy `config.json` wholesale or dump audio.
2. With installed version and model path verified, inspect `PASEO_LOCAL_MODELS_DIR`/persisted `providers.local.modelsDir` to confirm the local worker will actually be constructed. The owner's native models directory may differ from `~/.paseo/models/local-speech`; do not infer it from repo defaults. For example use `--local-vad-models-dir '/verified/absolute/path'` with the owner-approved adapter command. A **running daemon does not automatically load this private env file**. If a previous version of `dotfiles-voice.env` exists, `--apply` intentionally refuses to overwrite it. In a quiescent, owner-approved maintenance window, take a private backup and reconcile the single turn-detection selection into the *actual supervised daemon environment* (or native `features.voiceMode.turnDetection.provider` setting), using the native CLI and full-config readback; do not assume a shell export controls a Desktop-managed daemon. Leave STT/TTS endpoint/model/voice values unchanged.
3. Reload/restart only as requested by the installed daemon's supported lifecycle. Verify `requested/effective voiceTurnDetection=local`, `dictationStt/voiceStt/voiceTts=openai` with the exact direct oMLX base URL. Exercise **one short in-app dictation** and **one realtime voice turn** on an authorized device. Inspect only redacted provider/status/latency/error receipts; never record or upload user audio.
4. **Negative cases:** disable/unavailable VAD → honest realtime-unavailable indicator without breaking dictation; bad local STT/TTS route → explicit error, no cloud fallback; daemon restart and native persisted-config precedence; request/response boundary and turn-end detection. If local worker or Silero model cannot initialise, report `UNKNOWN/UNAVAILABLE` with installed version and the redacted reason—do not assert realtime voice delivered.

**Rollback:** restore the prior single turn-detection selection and daemon settings from the owner's private backup, restart only the Paseo-owned daemon, and verify that direct oMLX dictation/TTS remain unchanged. No model-store reset, downloads, service migration or new network listener is part of this integration.

**Evidence:** upstream v0.15.4 source inspected; new render/negative regression fixtures provided. Actual daemon worker initialisation, voice turn, transport fallback and device UX: **NOT RUN**. Source implementation and review: ChatGPT (GPT-6); host operations require owner-approved local execution.

### Gateway key

Paseo must not borrow the Pi, OpenCode, Xcode or Open WebUI virtual key. The existing LiteLLM registry owns a separate `paseo` client identity, `LITELLM_PASEO_KEY`, and canonical private key file `~/.local/share/litellm/clients/paseo.key`.

The key is **eligible for provisioning only when all gates are enabled**: `DOTFILES_RUN_LITELLM_SETUP=1`, `DOTFILES_RUN_PASEO_VOICE_SETUP=1` and `DOTFILES_USE_LITELLM_PROXY=1`, with an installed Paseo CLI. Enabling these gates may cause the existing LiteLLM provisioning flow to create a virtual key; review current remote key records and store private backups first. A generated virtual key alone does not prove that the gateway accepts `/v1/audio/transcriptions` or `/v1/audio/speech`.

This PR establishes identity/persistence only. The separately reviewed Paseo speech adapter must qualify exact STT/TTS aliases, use the gated evidence-based route decision across gateway/direct boundaries and provide credentials securely to the running daemon, whose environment may not inherit shell `~/.env`.

Owner: Randy Tarampi; implementation: ChatGPT (GPT-6). Live gateway provisioning and speech requests: NOT RUN.

## Metadata

[Paseo upstream](https://paseo.sh/docs/metadata-generation) documents **Manual** metadata selection using a non-empty `agents.metadataGeneration.providers` list. Only those entries are tried, and failure produces placeholders rather than a cloud/default-agent fallback. This is the contract in current upstream documentation; owner must verify the installed Paseo version behaves accordingly before deployment.

`configure-paseo-metadata.py --preset local --dry-run` derives the effective `orchestrator` through the *same* `tier_registry.classify_models_for_preset` and `materialize_role_models` pipeline as `configure-opencode-tier.py`. It refuses unresolved placeholders, cloud providers, absent local models, a non-loopback Pi endpoint, models not advertised in Pi's private `~/.pi/agent/models.json`, and a Pi current default that disagrees with the derived model. These checks prevent silently selecting a different cloud or gateway route.

A private, existing Paseo home is required. Existing user-authored metadata provider arrays may not be replaced. Owner may stage/apply with `DOTFILES_RUN_PASEO_METADATA_SETUP=1 python3 scripts/configure-paseo-metadata.py --preset local --apply`, only after the owner has saved a **retained, mode-0600 private backup** of the full native `config.json`, reviewed the intended setting values and quiesced all competing Paseo UI/daemon/CLI settings writers (see [concurrency](#concurrency-remains-unresolved)). The script's temporary staging copy is **not** a retained recovery backup. The native mutation is rehearsed in a private copy and verified against the full expected JSON, but it **does not repair the cross-process race in closed [#173](https://github.com/randytarampi/dotfiles/issues/173)**. The owner accepted manual/quiescent apply indefinitely; the race remains real, and uncertainty about a competing writer requires refusal.

Owner-only acceptance: prove real title, branch, commit and PR draft generation through Pi with the exact local model and no cloud egress; deliberately fail the local route and confirm metadata failure/placeholders instead of paid fallback. Never use generation logs as a substitute for network receipts. Roll back only an exact managed metadata-provider value, never all user settings.

Owner: Randy Tarampi. Implementation: ChatGPT (GPT-6). Installed-local Pi/Paseo model-specific metadata acceptance: NOT RUN by this reviewer. Owner reports ordinary Paseo gateway operation working; exact Manual-mode failure/placeholder and permission checks remain [#213](https://github.com/randytarampi/dotfiles/issues/213).

## Plugins

This owner-gated reconciler manages the registry IDs in `scripts/install-paseo-plugins.py`. Paseo JSON lists runtime IDs separately from `installation.identity.registry.id`; planning compares registry IDs, while enable/remove operations use the runtime ID. Unlisted plugins are reported and retained by default; `--prune` explicitly removes their Paseo configuration. A failed install, enable or remove is reported by name and does not abort the remaining operations; the run then exits nonzero.

Plugin compatibility floors are evaluated against the **running daemon** version from `paseo status --json`, not the CLI binary. After a Paseo upgrade the daemon can lag the CLI until it restarts, and the daemon is what rejects an incompatible install. The current floors are Node >=22.18 for `stevecastaneda/progress`, a verified `codexbar` on the daemon PATH for `uiyzzi/codexbar-usage`, Paseo 0.8–0.13 and macOS for `dutchakdev/machine-status`, Node >=24 plus Paseo >=0.13 for `omercnet/shared-browser`, and the registry-declared Paseo >=0.16.2 for `asherlc/devices` and >=0.16.1 for `asherlc/cheapskate`. Skipped entries print their reason; prerequisites are not guessed beyond documented or registry-reported floors.

Preview with `python3 scripts/install-paseo-plugins.py --dry-run`. Actual mutation requires both `--apply` and `DOTFILES_RUN_PASEO_PLUGINS_SETUP=1`. Plugin code runs unsandboxed in the Paseo daemon.

The shared-browser Chromium resolver checks the standard Chromium executable locations for macOS (`/Applications/Chromium.app/Contents/MacOS/Chromium`, the Homebrew `ungoogled-chromium` cask), Windows (`%LOCALAPPDATA%`/`%PROGRAMFILES%` Chromium installs and `chrome` on PATH, matching the winget `eloston.ungoogled-chromium` package) and Linux (`/usr/bin/chromium`, excluding Snap). `PASEO_SHARED_BROWSER_CHROMIUM_EXECUTABLE` must be an absolute path to the executable, not an app bundle.

The variable reaches the plugin through the **daemon** environment, and the plugin's `prepare:runtime` install hook runs inside the daemon, not in this script's subprocess. Setting it only for the installer therefore does not stop the bundled Chrome-for-Testing download on a host whose daemon lacks it; an observed 0.16.0 install staged its own browser despite the override. On macOS the script maintains a marker-delimited export in an existing recognizable `~/.paseo/launchd-daemon.sh` wrapper and requests `launchctl setenv`; it never creates a missing wrapper. Linux writes `~/.config/environment.d/90-paseo-shared-browser.conf`; Windows uses user-scoped `setx`.

`omercnet/context-mode` is owned by the Context Mode gate: it is installed and enabled only while `DOTFILES_RUN_CONTEXT_MODE_SETUP=1`, and skipped with that gate name as the reason otherwise. An already-enabled plugin is **not disabled** by turning the gate off: this reconciler intentionally preserves existing operator state; an owner must disable it separately to stop its running hooks. When it is eligible, the reconciler also points it at the repository-managed Context Mode CLI by writing `binaryPath` into Paseo's plugin settings at `~/.paseo/plugin-settings/context-mode/context-mode.json` (`{"version": 2, "values": {...}}`, owner-only, other values preserved), then reloads the plugin. The plugin requires Node >=24.15 on the daemon host. The npm global the dotfiles manage is selected only when its actual `node_modules/context-mode/cli.mjs` exists; bundled runtimes and PATH shims are not accepted. When the eligible binary is absent, `--apply` refuses before installing *any* plugins, rather than starting Context Mode with its bundled fallback. The settings are preflighted and written **before** enabling or installing the plugin, with a reload after successful changes. Corrupted/unknown existing v2 settings, unsafe symlinks, non-owner-only files, backup collisions and detected concurrent writes are refused without overwriting operator state. Existing v2 values and unrelated top-level settings are preserved. Quiesce Paseo's other settings writers before apply; this script cannot provide a cross-process CAS. On Windows, the owner must verify file ACLs separately: POSIX ownership and mode checks do not enforce Windows ACLs. Both setup gates must be exported in the invoking shell; this standalone script does not independently read `~/.env`.

A daemon restart is required to consume the persisted environment and to reach a newer daemon version; this script does not restart it and does not claim a running daemon picked either up. Use [daemon refresh](#daemon-refresh) to detect and perform that restart. Until then the staged runtime browser remains the fallback. Verify installed state with `paseo plugin ls --json`. The installer redacts plugin subprocess output because it may contain private paths.

`_dot--update-system` separates preview from apply. The ungated lane is `paseo plugin update --all --check`, which only reports available updates. Reconcile and `paseo plugin update --all --yes` stay behind `DOTFILES_RUN_PASEO_PLUGINS_SETUP`, because the server prepares and builds a candidate revision before it checks whether that plugin is enabled, so an apply can execute new unsandboxed build code even for a disabled plugin. Both lanes require a running daemon: `paseo_daemon_state` reports running, stopped or unavailable, and only `running` proceeds. Reconciliation (`install-paseo-plugins.py --apply`) stays behind `DOTFILES_RUN_PASEO_PLUGINS_SETUP`: it is what introduces previously absent plugin code, and plugin code runs unsandboxed in the daemon, so the gate is the consent. Reconciliation only adds missing plugins and re-enables disabled ones; a locally installed plugin that the repo does not manage is reported as unlisted and **retained**. Removal requires the explicit `--prune` flag, which update-system never passes. Both lanes refuse to run while the daemon reports drift or an UNKNOWN identity.

## Rollback

Stop the user-owned Paseo daemon with `paseo daemon stop`. Restore the prior user-controlled `daemon.listen` through `paseo daemon config set daemon.listen 127.0.0.1:6767`, only if that was its previous state; otherwise restore the recorded original. Preserve `~/.paseo` and all session/worktree data. Removing the npm CLI is a separate explicit decision; never delete user-owned config automatically.

## References

[Paseo installation](https://paseo.sh/docs), [connectivity](https://paseo.sh/docs/connectivity), [security](https://paseo.sh/docs/security), [providers](https://paseo.sh/docs/providers).
