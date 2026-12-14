# Unmanaged LiteLLM Clients

These clients are configured outside this repository or require a separate owner opt-in. The presence of a provisioned virtual key does **not** prove that the actual client selected LiteLLM. Replace `<gateway>` with a URL reachable by the *actual requesting process*, use exact served gateway aliases, and preserve user-owned settings and existing provider defaults. See [litellm.md](litellm.md) for gateway/key handling and the [live issue queue](https://github.com/randytarampi/dotfiles/issues?q=is%3Aissue%20is%3Aopen) for work that still needs implementation. The versioned outcomes below link to their original acceptance evidence.

## Cursor

Dotfiles may provision a **dedicated virtual key** for the Cursor desktop GUI, but never edits Cursor's own settings or exposes LiteLLM. On macOS, enable `DOTFILES_RUN_LITELLM_SETUP=1`, `DOTFILES_USE_LITELLM_PROXY=1` and `DOTFILES_RUN_CURSOR_SETUP=1` in the owner-managed environment, with the production `Grok Build.app` bundle installed (`grok-build-app` Homebrew cask), or a legacy `Cursor.app` installation. Both must present the expected production bundle identifier `com.todesktop.230313mzl4w4u92`; a matching directory name alone is not sufficient. Re-run the managed LiteLLM setup; the key is stored privately in `~/.local/share/litellm/clients/cursor.key` (mode `0600`), and the `LITELLM_CURSOR_KEY` entry is preserved in `service.env`. This creates a LiteLLM virtual key named `cursor`, not a separate LiteLLM user record.

| What to set | Where | Value shape |
|-------------|-------|-------------|
| OpenAI Base URL override | Cursor Settings → Models → API Keys → Override OpenAI Base URL | `<approved HTTPS gateway>/cursor` (LiteLLM 1.97+, not `/v1` for the dedicated Cursor route) |
| OpenAI API key | Same settings area | Value of the private `cursor.key` file, entered manually |
| Custom model | Cursor Settings → Models → Add Custom Model | Exact public LiteLLM model alias that supports the requested mode |

**Network and security blocker:** LiteLLM's Cursor integration documents server-originated traffic. The default local `http://127.0.0.1:4000/v1` in the screenshot is therefore **not a verified working Cursor endpoint**. Neither the private loopback service nor a Tailscale-only address is reachable from Cursor's servers. Do **not** publish the LiteLLM service, its administrative API or its master key to the internet as part of key provisioning. A separately reviewed, authenticated HTTPS access design (or independently proven local-only request route) is required before declaring GUI inference functional.

**Versioned outcome (9 November 2026): UNSUPPORTED on the tested clients.** Cursor Desktop Ask/Plan/Agent traffic originates at Cursor's servers, which cannot reach this loopback service; the owner declined public ingress. The installed `cursor-agent 2026.08.11-e8db854` refused the dedicated gateway key as invalid *before any request*, although the same key authenticated to LiteLLM `/v1/models`. The scoped key remains provisioned; neither Desktop nor CLI inference is qualified. See the [#219 closure evidence](https://github.com/randytarampi/dotfiles/issues/219). **Cursor CLI re-entry (independent):** require an installed CLI release that accepts the scoped provider credential, a verified supported CLI wire and serving endpoint (including the registered `/cursor` adapter when the tested client requires that wire), and a real local CLI task with key attribution. An approved public ingress design is not a substitute for CLI auth/protocol support. **Cursor Desktop re-entry (independent):** require a separately authorized authenticated HTTPS gateway reachable from the server-origin client, plus support for that client's key, model and LiteLLM `<approved HTTPS gateway>/cursor` route (not generic `/v1`). A bearer-capable future CLI alone does not qualify Desktop. In either case, independently prove the request origin, actual Chat/Agent operation, scope enforcement, 401/429, gateway outage and rollback; never expose the administrative API or master key. Disabling Cursor setup must never revoke or erase unrelated secrets.

The integration does **not** configure Cursor Tab, Auto, Cloud/Background Agents, Automations, Cursor CLI (`agent`/`cursor-agent`) or Cursor's API/SDK. `CURSOR_API_KEY` is a separate Cursor CLI credential and must not be replaced with `LITELLM_CURSOR_KEY`. Only client-supported Ask/Plan/Agent modes can be considered for bring-your-own-key routing. **Cursor CLI has a separate provider/auth contract from Cursor Desktop**; their versioned limitations were accepted in [#219](https://github.com/randytarampi/dotfiles/issues/219), and a Cursor server-originated request must not be given a public gateway merely to satisfy test connectivity.

References: [LiteLLM Cursor integration](https://docs.litellm.ai/docs/tutorials/cursor_integration), [Cursor BYOK](https://prod.cursor.com/help/models-and-usage/api-keys), [OpenAI's Cursor gateway guidance](https://help.openai.com/en/articles/20001506-using-openai-models-in-cursor).

## Gemini CLI

| What to set | Where | Value shape |
|-------------|-------|-------------|
| `GOOGLE_GEMINI_BASE_URL` | Gemini CLI environment | `<gateway>` |
| `GEMINI_API_KEY` | Gemini CLI environment | Gemini-client virtual key |
| `model_group_alias` | LiteLLM gateway configuration | Map requested Gemini model names to gateway model groups, including non-Gemini upstreams |

**Caveat:** Set the aliases on the gateway for any non-Gemini upstream model you want Gemini CLI to use; the client environment variables alone do not map model names. The native Gemini wire, installed CLI version, key scope, account auth precedence and real gateway receipts need separate qualification ([#210](https://github.com/randytarampi/dotfiles/issues/210), [LiteLLM Gemini CLI](https://docs.litellm.ai/docs/tutorials/litellm_gemini_cli)). This does not modify the separately pinned Gemini GitHub reviewer.

### Explicit local Gemini gateway launcher (P1 #210)

`scripts/gemini-litellm --dry-run` validates a local Gemini-native gateway origin and explicit model without reading credentials. To launch, opt in with `DOTFILES_RUN_GEMINI_SETUP=1`, `DOTFILES_RUN_LITELLM_SETUP=1`, `DOTFILES_USE_LITELLM_PROXY=1`, and choose `DOTFILES_GEMINI_LITELLM_MODEL` as a **served** alias (not an unverified model ID). Forward any native Gemini CLI arguments **only after a `--` separator**, e.g. `scripts/gemini-litellm -- --prompt "Describe this file"`; arguments passed before the separator are rejected rather than silently sent to Gemini. Model/auth/provider-changing child flags are always refused. The launcher reads `~/.local/share/litellm/clients/gemini.key` in mode `0600`, requires no conflict with existing `GEMINI_API_KEY` **or** `GOOGLE_API_KEY` (the latter can outrank the former in Google SDKs); the child process sets **both** to the identical dedicated gateway key to prevent workspace `.env` injection, passes `GOOGLE_GEMINI_BASE_URL` (root origin, **without** `/v1`) and starts the installed `gemini --model ...` process. It never changes the user's `~/.gemini` login/settings or hosted Gemini PR reviewer.

**Source preflight:** normal launch reads `~/.gemini/settings.json` and refuses unless `security.auth.selectedType` is `gemini-api-key`, also refusing conflicting workspace auth settings and **only** workspace `.gemini/.env` entries that could override native Gemini key/model/origin selection. Unrelated environment files remain usable. This is read-only; choose the native **Use Gemini API key** mode deliberately before launching. Dry-run does not read settings or credentials. A native app/system-level auth override remains owner-only acceptance evidence, not something this wrapper can prove.

**Not qualified yet:** actual installed Gemini API-key selection, inherited workspace `.env` overrides, native Gemini-wire alias mapping via LiteLLM `model_group_alias`, stream/tools and the gateway usage receipt. [Current Gemini CLI settings](https://geminicli.com/docs/reference/configuration/) require the API-key auth mode for `GOOGLE_GEMINI_BASE_URL`; the CLI may be using another login mode. Do not claim live routing until an owner checks the selected mode, a tool-using task and a denied-key case. Do not automatically switch an OAuth session or fall through to direct provider traffic if the gateway is down.

## Copilot CLI (distinct from VS Code Copilot Chat)

[GitHub's Copilot CLI BYOK guide](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-llm-models) now documents `~/.copilot/providers.json`, `COPILOT_PROVIDERS_CONFIG`, OpenAI-compatible and Anthropic model providers, and local Ollama discovery. **Credentials in `providers.json` are literal plaintext**; environment-looking strings are not interpolated. The existing `scripts/copilot-litellm` launcher is a separate opt-in mechanism, not proof of native model selection. **Versioned outcome (9 November 2026): native BYOK is UNSUPPORTED on the tested Copilot CLI 1.0.105.** It exposed `--model` but no usable native `providers.json` or custom endpoint surface. Do not write plaintext provider credentials to force this route. The existing opt-in `scripts/copilot-litellm` launcher and scoped `copilot-cli.key` remain the owner-reported working path, distinct from native configuration; preserve login and provider files. Recheck installed CLI support before attempting native BYOK. See [#218's owner-accepted closure](https://github.com/randytarampi/dotfiles/issues/218).

## Claude Desktop Cowork

| What to set | Where | Value shape |
|-------------|-------|-------------|
| Gateway URL | Cowork custom model provider settings | Gateway host/base URL only; do not append `/v1` |
| API key | Same provider settings | Cowork-specific bearer virtual key |

**Caveat:** Cowork discovers models with `GET /v1/models` and sends inference with `POST /v1/messages`. Its model picker filters for IDs containing `claude` or `anthropic` unless `inferenceModels` is set. See the [official LiteLLM Desktop & Cowork integration](https://docs.litellm.ai/docs/proxy/client_setup/claude_desktop). A dedicated Desktop key is separate from Claude CLI; Chat, Cowork and Code must be qualified independently ([#209](https://github.com/randytarampi/dotfiles/issues/209)).

## VS Code GitHub Copilot

Choose one of these best-effort integration paths:

| What to set | Where | Value shape |
|-------------|-------|-------------|
| LiteLLM VS Code extension gateway URL | Extension settings | `<gateway>` |
| LiteLLM VS Code extension API key | Extension sign-in/settings; stored in VS Code secret storage | VS Code-specific LiteLLM virtual key (`LITELLM_VSCODE_KEY`) |
| `github.copilot.advanced.debug.overrideProxyUrl` | VS Code settings JSON | `<gateway>` |
| `github.copilot.advanced.debug.testOverrideProxyUrl` | VS Code settings JSON | `<gateway>` |

**Caveat:** The extension path is an independent gateway integration candidate. The Copilot proxy-override settings are **debug overrides**, are best-effort and require a GitHub Copilot subscription; the [LiteLLM tutorial](https://docs.litellm.ai/docs/tutorials/github_copilot_integration#benefits-of-using-vs-code-chat-with-litellm) does **not** guarantee a stable supported production BYOK path in every installed extension version. **Versioned outcome (13 November 2026): unsupported on the inspected VS Code 1.146.0 arm64 / Copilot Chat 0.74.0 interface.** No supported custom OpenAI-compatible endpoint and secret-storage BYOK field was found; no `vscode.key` was entered and no editor chat task ran. A successful scoped gateway `/v1/models` call did not qualify the editor. [#220's owner-accepted closure](https://github.com/randytarampi/dotfiles/issues/220) records that limitation. Reopen only when a documented provider interface or separately selected supported LiteLLM extension is available. Preserve existing settings and Copilot login; use the VS Code SecretStorage/keychain path rather than plaintext workspace JSON, and independently test Ask, Agent/tools, denied key, outage and rollback.

## Client-specific acceptance and safe re-entry

Treat the Copilot CLI, Cursor Desktop, Cursor CLI, VS Code Copilot Chat and any separate editor extension as independent consumers. A virtual key, gateway model listing or successful terminal request is not proof of a client task. For a newly supported version, record the installed client build, exact request origin, credential-delivery mechanism, selected model alias, a redacted gateway receipt and an actual permitted operation. Test tools, wrong/expired key, unsupported alias, gateway outage, local-versus-cloud routing and rollback without writing tracked secrets or overwriting user-selected settings. Only an owner-authorized, scoped configuration path may change a native application or expose a service. Historical investigation plans, rejected options and detailed acceptance records are preserved in [#218](https://github.com/randytarampi/dotfiles/issues/218), [#219](https://github.com/randytarampi/dotfiles/issues/219) and [#220](https://github.com/randytarampi/dotfiles/issues/220).

## Attribution

Use a separate virtual key for each client. LiteLLM then attributes spend to the client key, making per-client usage distinguishable.
