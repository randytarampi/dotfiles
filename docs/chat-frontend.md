# Unified Multi-Provider Chat Frontend (Open WebUI)

Deploy reconciliation never probes inference. Run `make openwebui-stt` as an explicit owner action to probe the bounded local STT route; read-only checks still never probe.

> **Current managed integration:** the repository pins Open WebUI `0.14.3` by default in `.chezmoiscripts/run_onchange_30-openwebui.sh.tmpl` (override: `DOTFILES_OPENWEBUI_VERSION`). The reconciler lives in `scripts/lib/openwebui.py`; configure it with `scripts/configure-openwebui.py`, and consult `dot_dotfiles/shell/.env.example` for the supported environment contract. Enable with `DOTFILES_RUN_OPENWEBUI_SETUP=1` and the normal owner-approved deployment flow. Check the installed version and health on each target host. [Issue #85](https://github.com/randytarampi/dotfiles/issues/85) closed its bounded H1 read-only embedding-inventory scope; destructive H2 reindexing remains separate. Gateway-first/direct-local audio decision plumbing exists in `scripts/lib/speech_routes.py` and is invoked by the Open WebUI and Paseo generators. [Issue #451](https://github.com/randytarampi/dotfiles/issues/451) remains open for the exact enablement/default, gateway-error precedence, qualified fallback and owner-host consumer acceptance; source plumbing alone is not delivered operational behaviour. Historical research, the alternatives study, the 0.11.4 pilot receipts and the detailed acceptance ledger remain in the [immutable 2026-12-26 snapshot](https://github.com/randytarampi/dotfiles/blob/5d1b5e62278d33762adc7cb9a8dd607a5deab4ab/docs/chat-frontend.md); that snapshot is evidence, not current instructions.

## Scope and adopted shape

Open WebUI is the gated multi-provider chat frontend. It is one control surface for API-accessible models; it is not a subscription bridge, an agent-orchestration platform or a replacement for the OpenCode tier registry. Open Terminal and Open WebUI Computer are separate, opt-in privileged runtimes with their own access boundaries. Tether runs on an external owner-controlled computer; dotfiles does not install it here.

- The licence is non-OSI since v0.6.6 ([licence](https://docs.openwebui.com/license/), [licence history](https://docs.openwebui.com/license/history/)) but fine for a personal deployment (≤50-user exemption; keep branding).
- Consumer subscriptions (ChatGPT Plus, Claude Pro) are **not** APIs and stay in their vendor apps. Browser-session or cookie proxying is out of scope.
- The documented fallback if Open WebUI's breadth or release velocity undermines reliability is LibreChat (MIT, lighter, strong agents/MCP). Do not migrate without a separately approved outcome.

## Architecture

```text
                        ┌─────────────────────────────────┐
  browser (LAN) ──► Caddy ──► Open WebUI (LaunchAgent, :8080)
                        │        │  local connections generated from
                        │        │  LOCAL_ENGINES; cloud providers as
                        └────────┼─────────────────────────────────┘
                                  │      reconciler-managed <provider> entries
        ┌────────────┬───────────┴──────────┬──────────────┐
        ▼            ▼                      ▼              ▼
    Ollama        oMLX               OpenAI/Anthropic   OpenRouter
      :11434   :OPENWEBUI_…/v1          (managed entries/      (optional)
  (native)    OpenAI API (managed)    direct API keys)
```

### Design principles

1. **`LOCAL_ENGINES` is the source of truth for *local* connection metadata.** Local-provider connections are *generated*, never hand-entered in the admin UI. The configure script emits `OPENAI_API_BASE_URLS` / `OPENAI_API_KEYS` / `OPENAI_API_CONFIGS` and `OLLAMA_BASE_URLS` (semicolon-separated, parallel order) from `active_engines()` + `local_endpoint_for()`. **Config ownership model:** these are Open WebUI `ConfigVar`s — under the default `ENABLE_PERSISTENT_CONFIG=True`, generated environment values only seed a fresh installation; database values take precedence from then on. **The design is database-authoritative with idempotent API reconciliation.** Disabling persistence was rejected because it disables persistence for the *entire* config table, not just managed connections, including admin-created cloud connections. Instead, the configure script reconciles managed local connections idempotently through Open WebUI's API. **The reconciler's computed desired state is the runtime authority** — `~/.env` and `LOCAL_ENGINES` are its inputs, not the authority itself.
   - Generated env values may seed a fresh installation.
   - `make deploy` computes the desired managed connection set from `active_engines()` + `local_endpoint_for()`.
   - Once Open WebUI is available, reconciliation reads the current database connection config, merges managed entries, and writes through the API.
   - Ordinary service restarts retain database state and do **not** regenerate; reconciliation happens only on deploy.
   Managed-entry ownership is collision-safe: managed entries carry a `managed_by: dotfiles` marker in each connection's `api_configs` entry, plus a registry-derived `prefix_id`. Reconciliation adopts an unmarked entry when its catalogue identity and prefix match, updates or deletes a marked entry only when its endpoint/connection type matches the expected values, and fails closed on ownership collisions. Unmanaged admin-created entries are preserved via read-merge-write. Admin-UI connection changes persist in the database until the next reconciliation, which may then overwrite managed entries — never unmanaged state. `OPENAI_API_CONFIGS` / `OLLAMA_API_CONFIGS` supply per-connection `prefix_id` and `enable`/`connection_type` so duplicate model IDs across Ollama, oMLX and OpenAI-protocol clouds stay unambiguous.
   Plug/unplug a *gated* engine = flip its `DOTFILES_RUN_*` gate + `make deploy`; **Ollama is the exception — it has no gate**, so it is treated as always-present and its entry is deduplicated out of the OpenAI-protocol array (Ollama connects via the native `OLLAMA_BASE_URLS` path only). **Offline engines:** `active_engines()` checks gates, not reachability. An enabled-but-offline engine keeps its configured connection; discovery may time out or be delayed, and behaviour is treated as degraded, not guaranteed-empty.
2. **Gate + LaunchAgent + Caddy, like every optional service.** `DOTFILES_RUN_OPENWEBUI_SETUP` (default 0), documented in `.env.example`; Layer-2 script `run_onchange_30-openwebui.sh.tmpl`; LaunchAgent `com.openwebui.web`; Caddy site on a **dedicated host/subdomain** (`chat.<domain>`) behind the existing LAN allowlist — **no Caddy `basic_auth` on this site** (Open WebUI's own session auth is the application layer; Caddy basic auth and app Bearer both use the `Authorization` header). A dedicated host avoids root-relative asset, redirect and WebSocket breakage from subpath serving. When gate-enabled and installed, `chat.<domain>` follows `CADDY_ACCESS`; app auth is the boundary in public mode.
3. **Cloud providers are reconciler-managed when their keys exist.** The reconciler includes repo-known cloud providers (OpenAI, Anthropic, Google, OpenRouter, OpenCode Zen, Ollama Cloud) in the desired state whenever their upstream-native API key is set in `~/.env` — the same marker-based ownership, collision and preservation rules as local engines. Providers without keys are skipped. Anthropic-protocol connections are URL-based in Open WebUI; `connection_type` is metadata, not a protocol selector. Meridian (Anthropic-compatible `:3456/v1`) is included by explicit owner authorization as a reconciler-managed `meridian` connection whenever `is_meridian_configured()` reports it available; absent that, no entry is created. It is **not** a general subscription-to-API bridge.
4. **No subscription proxying. Ever.** ChatGPT Plus / Claude Pro sessions are not API backends; they stay in their vendor apps.
5. **Security boundaries stay separate.** Among the chat frontends, Open WebUI is the Caddy-exposed piece: LAN-accessible via the repo's LAN allowlist with no Caddy basic auth. The optional LiteLLM UI is a separate exposure decision. Application session auth is the boundary: initial admin bootstrap via `WEBUI_ADMIN_EMAIL`/`WEBUI_ADMIN_PASSWORD` (auto-disables signup after creating the admin), `ENABLE_SIGNUP=False` thereafter, single-user posture. Open Terminal is registered into the LAN-facing chat instance under that application-authenticated boundary; its server remains a separate localhost-only runtime with no dedicated Caddy route. Computer is a separately installed application with its own auth. "Localhost-only" (loopback) and "private network" (Tailscale/LAN) are distinct exposure modes and never conflated.
6. **LiteLLM gateway is opt-in, not default.** Direct provider connections remain the default path (oMLX is registered OpenAI-only; Ollama is native). With `DOTFILES_USE_LITELLM_PROXY=1` and LiteLLM setup enabled, the reconciler collapses to one managed gateway connection. Leave the proxy off unless catalogue aliasing or multi-client gateway behaviour is actually needed.
7. **Pin immutable releases.** The LaunchAgent installs an immutable versioned release — exact pip version or a digest-pinned image, updated deliberately. Moving tags (`main`, `main-slim`) are *not* pins and are not used.

### Reconciler contract

The reconciler manages bare provider-name prefixes: `ollama` (native), `omlx`, `openai`, `google`, `openrouter`, `opencode`, `ollama-cloud`, `meridian`, and `anthropic`. Ownership is identified by `managed_by: dotfiles` in each connection's `api_configs` entry, not by the prefix. An unmarked entry with a catalogue-matching identity and prefix is adopted and marked on the next reconcile. A legacy `dw-*` entry is migrated in place when its endpoint and connection type match the catalogue; a legacy entry matching nothing is removed. Other unmanaged entries remain untouched.

oMLX is reconciled as an OpenAI-compatible connection only; it no longer gets an Anthropic-facing connection. Local engine endpoints are canonicalized to `127.0.0.1`, not `localhost`. The `ollama-cloud` connection is always pinned to `https://ollama.com/v1`.

With `DOTFILES_USE_LITELLM_PROXY=1` the desired state converges on exactly one managed OpenAI connection — the owned `litellm` prefix — and Open WebUI lists only the LiteLLM catalogue through it. The per-provider rewrites it replaces kept every provider connection pointed at the same proxy endpoint, each re-exporting the entire catalogue under its own Prefix ID. In proxy mode the reconciler also prunes upstream's no-key `https://api.openai.com/v1` default entry (prefix `openai` or none, empty stored key) as a duplicate seed next to the managed gateway connection; key-bearing or customised unmanaged entries are never touched. Direct mode keeps the per-provider topology described above, and both directions round-trip through the previous-mode catalogue.

Managed-connection reconciliation must preserve unmanaged admin-created connections, update only entries it owns, and fail closed on ownership collisions. Regression coverage verifies that managed and unmanaged state survive a read-merge-write cycle and that changing direct/proxy mode does not duplicate connections or silently rewrite chat IDs.

The model IDs in the picker change with the prefix migration. Examples include `omlx.Ornith-1.5-35B-A3B-MLX-4bit`, `google.models/gemini-...`, `openrouter.vendor/model`, and `ollama.gemma4:12b-mxfp8`. On a fresh machine, the first reconcile converges before any chat history exists. Existing chats may refer to old IDs and are treated as a migration concern, never silently rewritten.

`DEFAULT_LOCALE` is set through `openwebui_default_locale()`: `OPENWEBUI_DEFAULT_LOCALE` wins; otherwise the first entry from `LANGUAGE`, `LC_ALL`, `LC_MESSAGES`, or `LANG` is used. Values such as `xx_YY.charset` are normalized to `xx-YY` and resolved against the pinned frontend's supported-locale list: exact matches pass through, bare codes snap to the first region-qualified bundle in that file's order, and unknown values fall back to `en-US`. The deployed 0.14.0 pin includes the relevant upstream locale-title fix; the mapping remains the deploy-time behavior.

## Optional runtimes and gateway

### Open Terminal

Open Terminal runs as a separate, opt-in `com.openwebui.terminal` LaunchAgent, bound to `127.0.0.1` with no Caddy route. It requires both Open WebUI gates and uses a mode-600 terminal env/key plus an isolated workspace root; that root is only a UI hint, not a filesystem sandbox. Bare-metal Open Terminal is user-privilege-equivalent (full shell/filesystem access), so treat it as a privileged runtime. The chat connection is registered through the verified admin API: `/api/v1/configs/machines` with a `MACHINE_CONNECTIONS` key on 0.14.0, falling back to the legacy `/api/v1/configs/terminal_servers` endpoint for older versions, using `OPENWEBUI_API_KEY`; terminal/provider keys never enter the chat plist or inherited provider environment. Enterprise per-user Terminals are out of scope.

### Open WebUI Computer

`cptr` is a separately installed and operated, SSH-equivalent runtime with full host filesystem and shell privileges; it is not a sandbox and must be treated as user-privilege-equivalent. It uses a dedicated venv, `CPTR_DATA_DIR`, localhost-only LaunchAgent, port 8124, and no Caddy route. Its sub-gate is independent but requires the main chat gate. Expose-as-provider is deliberately OFF: creating a cptr gateway key and adding an Open WebUI OpenAI connection are manual admin-UI steps reserved for a later security decision; no key or provider registration is automated.

### LiteLLM gateway

LiteLLM is an **optional, gate-off-by-default** gateway: a separate, loopback-only OpenAI-compatible gateway on port 4000 for other local clients. Open WebUI, OpenCode and Pi each have independent canary gates, each requiring the main LiteLLM gate. After its health check succeeds, configuration idempotently provisions `opencode`, `pi`, `openwebui` and `junie` virtual keys by alias and records them in the mode-600 `~/.local/share/litellm/service.env`. WebUI uses the master key only until its per-app key is provisioned. There is no Caddy route; only local clients consume the proxy. Gate flipping is the canary path: verify one client, then roll back by setting its gate to `0` for direct provider routing. The proxy API stays loopback-only; an optional Caddy site can expose only its authenticated UI when `DOTFILES_LITELLM_UI_EXPOSED=1` and `CADDY_ACCESS` is `lan` or `public`.

Telemetry is explicitly disabled: the generated config sets `litellm_settings.telemetry: false`. Provider API keys reach the process through the mode-600 service environment allowlist, never through YAML, argv, or the plist. OpenCode, Pi and Junie canaries read their own mode-600 key files (`clients/opencode.key`, `clients/pi.key`, `clients/junie.key`) derived from `service.env`; missing or unsafe key files fail before writing client config rather than falling back to direct routes. See [LiteLLM](litellm.md) for the full client contract.

DB-less diagnostics retain the historical no-DB 400 classification for old deployments, but new gate-on deployments require `LITELLM_DATABASE_URL`. Loopback-only binding limits exposure.

### MCP and platform completion

Streamable-HTTP MCP registration uses Open WebUI's verified admin tool-server API (`/api/v1/configs/tool_servers`) for qualifying `configs/mcp/*.json` URL entries; stdio/SSE entries remain excluded. Curated cloud model defaults, pinned models and ordering are reconciled through the verified `/api/v1/configs/models` admin API from the repo allowlists. The optional daily backup timer retains the newest five local snapshots; off-machine export is intentionally out of scope. Linux gets a systemd user unit for the chat service following the repo's existing user-unit patterns; terminal/cptr remain macOS-priority integrations. The Caddy route added for this service is the `chat.<domain>` Open WebUI host.

Two accepted MCP boundaries:

1. **Credential persistence:** resolved MCP auth headers (for example `Bearer ${GH_TOKEN}` expanded from `~/.env`) are stored server-side in Open WebUI's config-table database via the admin API. `make openwebui-backup` snapshots therefore contain these credentials; handle backup archives as secret material.
2. **Remote MCP = trusted data-egress/tool-execution boundary:** registering a remote MCP server grants it prompt-driven tool execution and data egress per its own contract. Only registry-vetted Streamable-HTTP servers from `configs/mcp/*.json` are registered; servers whose credentials are absent are skipped.

## Maintenance guidance

### Adding a local engine

1. Add an entry to `LOCAL_ENGINES` (`scripts/lib/local_engines.py`) with `gate_env` (or explicit no-gate, like Ollama — document which and why), `api` (must include an OpenAI-compatible protocol), base URL, `health_check`, and `caddy_route` if LAN-exposed.
2. The chat-frontend configure script picks it up automatically (it consumes `active_engines()`). Document the resulting model-ID prefixing (`prefix_id` in `*_API_CONFIGS`) and the enabled-but-offline behaviour.
3. Document the gate in `.env.example`; run `make verify`.

### Adding a cloud provider

Repo-known cloud providers (OpenAI, Anthropic, Google, OpenRouter, OpenCode Zen, Ollama Cloud) are **reconciler-managed**: set the provider's upstream-native API key in `~/.env` and the next `make deploy` adds/updates the bare `<provider>` connection with the same ownership guarantees as local engines. No admin-UI entry is needed for these. A brand-new provider that the reconciler does not know yet needs a small `compute_desired_state()` / ownership-catalogue addition in `scripts/lib/openwebui.py` (plus a hermetic test); keep the Open WebUI-adjacent registry there rather than genericizing `scripts/lib/provider_endpoints.py`, which remains the OpenCode-side registry.

1. Set the provider's API key in `~/.env` (upstream-native name).
2. If it is a new provider for the reconciler: add its chat-connection metadata to `scripts/lib/openwebui.py` + test; document any new env var in `.env.example`.
3. Run `make deploy`; verify with `scripts/configure-openwebui.py --check`.

### Secrets precedence and rotation

The service environment files (`service.env`, `terminal.env`, `litellm/…/service.env`) are **derived state**; `~/.env` is user-authored input. Each reconciliation sources `~/.env` first, then the persisted service file, then applies non-empty `~/.env` overrides — an empty `~/.env` assignment never clobbers a generated secret, and a non-empty user-set value always wins.

- **Rotation:** set the new value (non-empty) in `~/.env`; the template's secret digest fingerprint fires and the next `make deploy` rewrites the service env and restarts the service.
- **Deletion:** to drop a generated secret entirely, remove it from both `~/.env` and the service file — the reconciler regenerates on the next run.
- **Bootstrap-only credentials:** `WEBUI_ADMIN_EMAIL`/`WEBUI_ADMIN_PASSWORD` are consumed by upstream when creating the *first* account. Rotating them later does **not** change the stored login — regenerate via Open WebUI's own account settings instead.
- **Recovery:** if stored credentials become undecryptable (for example the `WEBUI_SECRET_KEY` was rotated while entries existed), restore the previous `WEBUI_SECRET_KEY` from the pre-change backup, or re-register the affected connections after a deploy.

### Backups

`make openwebui-backup` archives the whole `data/` directory, which includes both the SQLite `webui.db` (via a live-safe `sqlite3 .backup` copy) **and** the reconciler's ownership-state files (`data/managed-mcp.json`, `data/managed-models.json`). Restoring a backup therefore restores both the chat data and the ownership history that tells the reconciler which entries are repo-managed. Keep backup archives with secret material — they contain connection and MCP credentials.

### Model refresh and upgrades

Local models are discovered live through each connection's native model-list mechanism (Ollama native API; `/v1/models` for OpenAI-protocol connections); there is no checked-in chat catalogue. Admin pin/hide/order preferences are persisted Open WebUI state. Run `make deploy` to recompute desired state and reconcile managed connections; an ordinary service restart reloads database state and does not reconcile. The existing `check-model-drift` gate continues to cover OpenCode catalogues only; OpenCode tier presets remain independent.

Update pinned Open WebUI releases deliberately: change `DOTFILES_OPENWEBUI_VERSION` (default `0.14.3` in `.chezmoiscripts/run_onchange_30-openwebui.sh.tmpl`). Rehearse before deployment and check release notes for security fixes first. Since 0.12.0 the deploy template stops the service and backs up `webui.db` (+ WAL/SHM) automatically whenever the pinned version changes, before the upgrade runs. SQLite data is not always backward-compatible: the first boot of a newer release migrates the database irreversibly, so rollback means restoring a pre-upgrade backup from the data directory.

### Audio settings bundle

On hosts where the oMLX engine gate is active and audio discovery returns qualified models, deploy reconciles an owned audio bundle through the authenticated API. Owned keys are `stt.ENGINE`, `stt.OPENAI_API_BASE_URL`, `stt.OPENAI_API_REQUEST_FORMAT`, `stt.MODEL`, `stt.OPENAI_API_KEY`, and the corresponding TTS `ENGINE`, `OPENAI_API_BASE_URL`, `MODEL`, `VOICE`, and `OPENAI_API_KEY`. The API key is updated only when `OMLX_API_KEY` is non-empty; otherwise stored keys remain untouched. All other audio settings, including realtime, Whisper, Azure and Mistral fields, remain operator-managed and are preserved.

Deploy reconciliation does not probe inference. STT and TTS are installed by explicit owner actions: `make openwebui-stt` and `make openwebui-tts`. Each narrow probe qualifies only its own route; without the action the corresponding settings are omitted and preserved honestly. The broad `--probe-routes` remains available for an owner who wants STT, TTS and embedding discovery in one pass.

Three evidence levels apply to audio routing and every claim made elsewhere in this document:

- **Delivered** — the reconciler rendered, wrote and readback-verified the configuration.
- **Probe-qualified** — only an explicit `--probe-routes`, `--probe-stt` or `--probe-tts` run attaches `PROTOCOL_PROBED` evidence to the selected candidates (real multipart STT, binary TTS and shape-checked embedding requests; auth failures never qualify). Apply/reconcile runs do not probe routes implicitly.
- **Consumer-verified** — a real consumer outcome was served through the configured route (transcription, speech or retrieval). Gateway audio was consumer-verified in the R6 round; see [Evidence and limits](#evidence-and-limits).

The curated `audio_tts` order selects the exact served `qwen3-tts` alias before its `qwen3-tts-12hz`/canonical predecessors and before chatterbox. `chatterbox` remains excluded by a shared family predicate because its probe failed without voice-cloning conditionals. A chatterbox-only discovery omits TTS and warns; STT may still be reconciled. Qwen3-TTS receives the configured speaker (`DOTFILES_VOICE_TTS_VOICE`, default `serena`); other TTS families do not inherit a Qwen speaker. Paseo and Open WebUI share this order and the gateway route. `OMLX_API_KEY`, when non-empty, supplies both audio API keys; otherwise stored keys are preserved.

The owned projection is stored privately at `~/.local/share/openwebui/data/managed-audio.json` (mode 600). First adoption requires owned identity fields to be at their Open WebUI defaults; customized owned settings are refused and logged rather than silently adopted. Once adopted, any administrator change to the recorded projection is refused. Before each write, the reconciler re-reads audio configuration and checks the projection, then reads back and verifies the write. Gate-off restores only projected owned fields to the documented OpenAI/multipart defaults and clears the projection.

Open WebUI 0.14.0 renames Terminal connections to Machines and moves the admin API to `/api/v1/configs/machines` with a `MACHINE_CONNECTIONS` key. The client reads/writes the new endpoint and falls back to the legacy terminal endpoint for older versions. The version bump includes database schema migrations; the deploy template stops the service and backs up `webui.db` (plus WAL/SHM) when the pin changes, and that backup must be retained until the upgrade is accepted.

The external audio engine path shells out to `ffmpeg`/`ffprobe`. The WebUI LaunchAgent PATH includes the Homebrew binary directory, so the server can find them; without `ffprobe` the speech endpoint fails with `No such file or directory: 'ffprobe'`. Reads use `GET /api/v1/audio/config`; writes use `POST /api/v1/audio/config/update`. API writes run only during deploy; tests never issue a live POST.

## Embedding identity and safety

The H1 boundary is closed: `scripts/lib/embedding_inventory.py` provides a **read-only inventory** of the Open WebUI embedding-config identity and an **UNKNOWN placeholder** for the count and representation of collections, with **no writes, no probes, no adoption**. A private ledger read validates only presence and format; no ledger keys or contents enter the report. Collection identity fields remain UNKNOWN with the stable reason `no-authoritative-interface` because the delivered integration exposes the embedding-config getter but no authoritative per-collection Chroma index/metadata interface or deterministic vector-probe contract. Absent ledger state is a distinct non-error condition; symlinked, corrupt, non-object and unsafe-permission state files refuse fail-closed. Authoritative per-collection inventory requires an owner-authorized read of the WebUI vector-store metadata or a future interface PR.

`scripts/lib/embedding_representation.py` is deliberately pure: given two authoritative representation records (engine, exact model/revision/digest, dimensions, pooling, normalisation, task prefix, template and fixed-vector digest) it reports `MATCH`, `MISMATCH` or `UNKNOWN` without inspecting an actual vector index, issuing a model request or changing settings. Same-width and same-name models are insufficient: an unknown field returns `UNKNOWN`, and a differing representation must block adoption. A string merely labelled `sha256:` with a non-hex or truncated value is UNKNOWN, never a trusted match.

The reconciler owns only `RAG_EMBEDDING_ENGINE` and `RAG_EMBEDDING_MODEL`, plus `ollama_config.url` while applying the Ollama target. For a managed OpenAI-compatible embedding route, reconciliation writes the selected `openai_config.url` and the route key resolved at wire time; credentials are not stored in the ownership projection, and `ollama_config.key` and `azure_openai_config` are untouched. An absent or invalid ledger blocks embedding reconciliation until the operator resolves it; an absent file is not evidence of an empty vector store. Existing explicitly acknowledged transitions retain their legacy validation; this is not a representation-aware migration executor. The separate mode-600 state is `~/.local/share/openwebui/data/managed-embedding.json`.

Changing from the built-in MiniLM model (384 dimensions) to any 768-dimension embedding route changes the vector representation. The gateway prefers `omlx/embeddinggemma-2`; the direct oMLX route uses the bare `embeddinggemma-2` alias; namespaced Ollama aliases are the explicit gateway fallback. The reconciler refuses the migration until an operator has used Open WebUI's own data-management paths to reset/re-embed the vector store and, where needed, reindex knowledge files. Dotfiles never calls reset or reindex operations; determine the sequence for the installed version and confirm the resulting store before consenting.

After the operator action, edit the acknowledgement in the state file. The `projection` (if present) is reconciler-owned; the operator-maintained sibling `acknowledgement` is the explicit consent affordance. The acknowledgement is validated against the transition the reconciler will perform: `previous_*` fields must equal the live identity observed at apply time and `new_*` must equal the reconciler's target. Under proxy mode the target is the gateway route (`engine: openai`, preferred `omlx/embeddinggemma-2`, namespaced Ollama aliases as fallback), and a legacy acknowledgement without `new_engine` cannot authorize a gateway switch:

```json
{
  "acknowledgement": {
    "previous_engine": "ollama",
    "previous_model": "embeddinggemma-2:740m-mxfp8",
    "new_engine": "openai",
    "new_model": "omlx/embeddinggemma-2",
    "new_output_dims": 768,
    "new_url": "http://127.0.0.1:4000/v1",
    "acknowledged_at": "2026-10-22T12:00:00Z"
  }
}
```

`previous_output_dims` must equal the dimensions the reconciler derives: 384 while the built-in MiniLM default is still live, the recorded projection's baseline when a projection exists, or omitted (`null`) once the operator has migrated the identity through WebUI's own paths with no projection recorded. For a first switch with no recorded managed route, omit `previous_url`. For an already-managed OpenAI-compatible route migration, the acknowledgement must include both `previous_url` and `new_url`, and the live `openai_config.url` must still equal the recorded owned route before the write. Use the exact selected alias and URL reported by the installed client: the gateway prefers `omlx/embeddinggemma-2`, while a direct oMLX route uses bare `embeddinggemma-2`. A route migration without the required URL fields is refused as a legacy acknowledgement.

Before the live write, the reconciler records a private `pending_route` marker; if the process is interrupted after Open WebUI accepts the target, a retry recognizes its own completed route and finalizes the ledger without rewriting the live settings. The marker does not assert vector provenance, so the representation acknowledgement still governs any migration. Dimensions are captured when the projection is recorded; mismatch between the acknowledgement and current model identity or dimensions blocks the switch. Gate-off restores the pre-switch engine/model and any recorded Ollama URL, then clears only this projection; it never touches vector data. Rollback from Ollama embeddings is also a dimension-changing data migration and requires the same reset/re-embed and reverse acknowledgement. Reads use `GET /api/v1/retrieval/embedding`; writes use `POST /api/v1/retrieval/embedding/update`.

> **Document conversion:** WebUI document ingestion does **not** route through MarkItDown (protocol mismatch with the external document loader; see [LiteLLM](litellm.md)). MarkItDown remains available as a gateway or direct conversion model for unmanaged consumers.

## Rollout boundaries for Tether and coding agents

**Current limits:** source pins and server-side prerequisites are prepared; installed-host operation, device pairing, agent inference and tool permissions remain unverified unless a separate owner receipt says otherwise. Sources: [Open WebUI 0.14.0](https://github.com/open-webui/open-webui/releases/tag/v0.14.0), [Tether](https://docs.openwebui.com/ecosystem/tether/), [coding agents](https://docs.openwebui.com/features/open-terminal/coding-agents/), [MCP](https://docs.openwebui.com/features/extensibility/mcp/).

| Product | Pin | Deployment |
|---|---|---|
| Open WebUI | 0.14.3 | Existing gated venv, loopback service and chat Caddy site |
| Open Terminal | 0.19.4 | Existing independent macOS gate |
| Open WebUI Computer (cptr) | 0.9.21 | Existing independent macOS gate; full host access |
| Tether | 0.1.16 recommended | **User-owned external computer**; not installed, configured or started on this host |
| Open WebUI Terminals | 0.4.3 candidate | Not installed; 0.3.x-to-0.4.x requires manual migration |

### Server prerequisites and permission policy

The managed WebUI `service.env` defaults `ENABLE_WEBSOCKET_SUPPORT=true` and `ENABLE_TOOL_SERVERS=true` for Tether and external tools; `ENABLE_TOOL_PERMISSIONS=true` offers per-chat approval controls while `ENABLE_TOOL_PERMISSIONS_AUTO=false` withholds experimental automatic approvals. Each setting may be overridden by the owner's `~/.env`. **Existing database-persisted ConfigVars can take precedence**: recheck actual Admin Settings → Interface and External Tools after deployment. Do not disable persistent configuration or overwrite users, managed credentials, MCP settings, old chats or embedding representations.

Tool Permissions offers **Ask for approval** per chat but also **Full access**. Enabling the UI does **not** force every chat to ask permission, and disabling Auto does not prevent Full access. Before privileged work, a trusted operator must select Ask for approval and restrict terminal connection Write access and Tools access to trusted users. Per-user Tether integrations must not be auto-added into shared server connections.

### Tether stays on an external computer

The owner installs Tether on their **other** computer, signs in against an authenticated HTTPS WebUI instance with functioning WebSockets, pairs that device, and explicitly enables individual local models/tools/terminal integrations in Tether Settings. Use an owner-approved private tailnet/Caddy HTTPS path; do not publish LiteLLM, the terminal port, MCP commands or credential files for this purpose. Tether 0.1.16's integration screen does not preserve connections saved in 0.1.14–0.1.15; inventory connection metadata and keys locally first. **Dotfiles does not install or launch Tether on this machine.**

On a supported macOS or Windows Tether host, the owner may select Settings → Open Terminal → Sandbox → Restrict file access, choose exactly one workspace folder and apply with a restart. The sandbox disables network by default and should refuse to start if enforcement fails; browser/desktop control is unavailable while sandboxed. It is not a cross-OS guarantee; verify prohibited outside-folder read/write and network requests on that host before entrusting it with data.

Tether can launch local stdio MCP servers from Settings → Integrations → Tools or connect approved HTTP MCP services, then enable selected tools for that user. **Local MCP commands run with the Tether account's OS privileges outside its Open Terminal workspace sandbox.** Review each executable, arguments, environment, authentication and filesystem scope; do not copy the dotfiles MCP registry or private secrets into Tether. This is separate from the server-side Streamable-HTTP MCP reconciler.

### Coding agents as chat models

The pinned Open WebUI and Open Terminal combination is intended to expose installed/authorized Codex, OpenCode, Pi, Claude Code, Gemini CLI, Copilot, Cursor, Hermes, Antigravity and ACP-capable agents as chat models. Recheck the installed target version before relying on that surface. The managed Open Terminal LaunchAgent includes standard Homebrew/user CLI directories in its clean PATH, but **does not install, sign in, configure or authorize any agents**. Custom ACP definitions via `OPEN_TERMINAL_ACP_AGENTS` require explicit verification; do not automatically mirror the existing agent/ACP registries. On the host, test a read-only chat, approval UX, one disposable file modification, stream/fork behavior and session cleanup. The OpenCode/OMO-Slim presets remain an independent source of model selection.

### Host acceptance and rollback

Before deployment, record installed version, health, existing WebUI database state, client keys and embedding/index identity. The gated upgrade backs up the database before invoking pip. After owner-approved deployment, check `/api/version`, an existing authenticated chat, Tether WebSocket pairing from an approved different computer, model/tool menus, Ask-mode selections, MCP execution, terminal identity, a coding-agent task, and two idempotent reconciliations with no credential or user-state churn.

For rollback, **stop WebUI**, restore the pre-upgrade SQLite database with matching WAL/SHM and the old pin, then restart the previous binary. Do not run an older version against an already migrated database. Disable only the independently failing terminal/Computer gate if needed; Tether disconnects on its other host. Open WebUI Terminals 0.4.x requires a separate access/capacity/container-policy decision and explicit manual migration before adoption.

## Evidence and limits

| Area | Status and evidence |
|---|---|
| Core reconciliation | Delivered and readback-verified in R6 (2026-10-20/21): gateway-mode baseline and post-restart reconciles clean; health reached on attempt 3, consistent with the documented LiteLLM boot delay. |
| Gateway consumer outcomes | Consumer-verified in R6: STT returned a valid shape; TTS returned `audio/mpeg` (~11.9 KB); upload → processing → retrieval found the marker. Outcomes survived restart. |
| Revoked-key recovery | Consumer-verified in R6: missing LiteLLM key failed closed with “LiteLLM key file is unavailable”; nothing was written and ownership was preserved. Restoring the key and reconciling recovered service. |
| Installed 0.14.3 | Upgraded from 0.14.0 on 28 December 2026 through the gated deploy script: pre-upgrade `webui.db` backup written (`webui.db.bak-20261228-123557-pre-upgrade-0.14.0`), `open-webui` 0.14.3 and `open-terminal` 0.19.4 installed, all three LaunchAgents running and `/health` answering `200` after the restart. Chat/TTS/STT outcomes were not re-probed and no device pairing was exercised. |
| 0.11.4 pilot | Historical; live API envelopes, prefix-id repair and the bootout/bootstrap retry were validated then. Revalidate API behavior when changing the pin. |
| Embedding H1 | Closed bounded inventory; unknown collection representation and no authoritative per-collection interface remain explicit limits. H2 reset/reindex is not run. |
| Secret sweep / repeated UNKNOWN | Limitation: redaction is enforced at writer level, not swept across every state file, backup and diagnostic surface; UNKNOWN preserves last-known-good by default rather than an explicitly tested policy. |

The full acceptance ledger, quality-lint register and implementation record live in the [immutable snapshot](https://github.com/randytarampi/dotfiles/blob/5d1b5e62278d33762adc7cb9a8dd607a5deab4ab/docs/chat-frontend.md#acceptance-ledger-local-ai-unification-pr). This live guide does not claim host or client support beyond the rows above.

## Documentation duties

- Update this guide for architecture changes; keep `docs-drift` green (link from `AGENTS.md`/`README.md`).
- New gates → `.env.example` + [orchestration.md](orchestration.md).
- New Caddy route → [caddy.md](caddy.md) + `scripts/configure-caddy.py`.
- Upstream locale-title fix landed before 0.13.0 and the pinned 0.14.3 includes it. The `DEFAULT_LOCALE` mapping remains the deploy-time behavior; this is no longer a pending upgrade watch item.

## Non-goals

- No subscription-proxying of ChatGPT Plus/Claude Pro (ToS + fragility).
- No Meridian-as-chat-backend beyond the specific authorized deployment; it is not a general subscription bridge.
- No forced LiteLLM/OpenRouter gateway — direct mode stays the default; the proxy is an explicit opt-in.
- No direct Open Terminal socket or Caddy route; its registered chat access is the explicit app-authenticated LAN decision. Computer remains separately installed and independently exposed, if adopted.
- No replacement of the OpenCode tier system — this is a parallel consumer of `LOCAL_ENGINES`, not a new abstraction over it.
