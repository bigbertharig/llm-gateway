# Cloud account connectors for dashboard chat

## First sign-in

Use **Settings** (`/dashboard/cloud`) on the intended Gateway through a
protected local session. On a shared network, [secure access first](GETTING_STARTED.md#secure-an-existing-gateway).
The remote operator view can show availability while hiding enrollment controls.
Only connect the accounts you need.

| Card | What to do | How to check |
|---|---|---|
| Codex | Choose **Connect ChatGPT** once. Open the verification link and enter the displayed device code there. Leave Settings open. | Wait for the account to show connected. OpenAI API billing is separate. |
| Claude | Choose **Connect Claude** once. Follow the link, paste the returned code in the same card and choose **Complete Claude login**. | Confirm the subscription in the card. The Anthropic API key is optional and billed separately. |
| OpenRouter | Open **Manage OpenRouter**, save the key, refresh the catalog, select models and save the selection. | Check the enabled count and choose a model in Chat. |
| Tailscale | Where supported, sign in and approve the intended machine. Use **Refresh** to confirm its identity. | Check remote access separately. The [headless helper](HEADLESS_SETUP.md#optional-tailscale-sign-in) only enrolls the machine. |

On small hosts the provider CLI can take time to start. Wait for the link or
an error. Starting another Claude login replaces the pending attempt. Settings
skips periodic refreshes and browser-tab return refreshes. Codex checks its own
pending login. If the provider reports success, check the card before retrying.
Respect any cooldown. Never send codes, authorization URLs or keys in chat.
After connecting, send one short test message with that provider.

## Cloud tool choice

Follow the [local tool priorities](LOCAL_AGENT_DELEGATION.md#local-tool-priorities). Offer useful, permitted Gateway tools alongside the client’s available tools. Keep native selection intact where the session allows it. A requirement to use a particular tool should come from the user, an access boundary or a genuine task dependency.

| Dashboard path | What the current adapter controls |
|---|---|
| Codex app server | Gateway adds configured MCP servers and explicitly disables native web search on start and resume. Search activity here cannot establish a preference between native and local search. |
| Claude Code | Workspace bound confines file access to one project. Host operators can enable native CLI access for Local and Full as described below. |
| Claude API and OpenRouter | Gateway sends reviewed function definitions on each request. A subscription client’s built-in tools do not automatically accompany an API model. |

When comparing workflows, identify the client, mode, available tools and restrictions. A missing event cannot establish whether a provider used a hidden capability. Retain existing permissions and avoid repeating a write through another adapter when the first outcome is uncertain.

## Desktop Cloud settings

The local dashboard's **Settings** tab owns direct API-provider configuration. It stores provider
keys in its configured Cloud data directory. Linux uses a private directory and
`0600` key files. Windows profiles use the user's protected Cloud directory with
an owner-only ACL.
The browser may replace or remove a key, but Gateway never returns a stored key. Set
`CLOUD_SETTINGS_ROOT` only when the service needs a different private location.

OpenRouter model discovery reads the provider's live model catalog after a key is saved. The
operator selects the models Gateway publishes; unselected models remain unavailable in dashboard
chat and the OpenAI-compatible `/v1/models` route. Published IDs use
`openrouter/<provider>/<model>`. OpenRouter conversations use the reviewed Harness tool catalog and
do not consume rig GPUs. The initial provider path supports text and extracted documents through
Chat Completions. Native image input and the Responses API remain outside this contract.

The local dashboard can manage credentials, including through the headless LAN proxy.
The authenticated remote operator dashboard has no credential-management routes or forms.

## Google Workspace

Configure a dedicated Google account for the rig; the account address belongs in private service configuration. Gateway owns OAuth. Harness provides one model-independent MCP surface to all Chat models and eligible delegated children through the shared tool catalog. Qwen, Nemotron, small local models, Codex, and configured API providers receive the same schemas; model routing never owns Google access. No Google credential is sent to a model or stored in Harness receipts. The old rig helper's token is expired and is not used by this connector.

The current deployment completed OAuth on 2026-11-18. Gateway's private service environment enables the connector. Gmail and Drive account checks succeeded without reading message or file content, and Gateway health passed after restart. The private token and service environment are deliberately outside Git.

The OAuth desktop client secret is installed at `~/.config/llm-gateway/google/client_secret.json` with mode `0600`. The new token belongs at `~/.config/llm-gateway/google/token.json`, also mode `0600`. Google dependencies are declared in the `google` optional dependency group and installed in the Pi Gateway venv.

To authorize from a laptop, open an SSH session with local forwarding, then run the setup script inside that session:

```sh
ssh -L 8765:127.0.0.1:8765 <pi-user>@<pi-host>
cd <gateway-checkout>
.venv/bin/python tools/google_oauth_setup.py
```

Open the printed localhost consent URL in the laptop browser. Choose only the dedicated account. The script verifies the Gmail profile address before saving the token. Keep the consent URL and token out of chat logs.

The OAuth grant includes `gmail.readonly`, `gmail.send`, `drive`, `documents`, and `spreadsheets`. Expanding an existing read-only token requires running the setup script again and accepting the new grant. After authorization, configure the Gateway service with `GOOGLE_WORKSPACE_ENABLED=1`, `GOOGLE_WORKSPACE_ACCOUNT=<dedicated-google-account>`, `GOOGLE_WORKSPACE_TOKEN_FILE=/home/<pi-user>/.config/llm-gateway/google/token.json`, and optionally `GOOGLE_WORKSPACE_RECEIPT_DIR`. Set `GOOGLE_WORKSPACE_UPLOAD_ROOTS` to one or more absolute directories, separated by the OS path separator, to permit image exports from those directories. Then restart Gateway. The connector fails closed on a missing token, broad file permissions, an account mismatch, or missing scopes.

The surface supports bounded Gmail search/read/send; Drive search/read-text/create-folder/upload-text/upload-image; Docs create/append; and Sheets create/read/update/append. Image upload accepts PNG, JPEG, and WebP files up to 64 MiB from configured export roots. Gateway validates the local path before opening it and keeps the OAuth token. The surface has no delete, trash, sharing, permission, arbitrary file upload, or mailbox-modification operation. Every mutation requires `confirmed=true` and a caller-generated `request_id`. Gateway writes a private `pending` receipt before the external call and a `completed` receipt afterward. Reusing a completed request ID returns the original receipt without repeating the change; a pending receipt after interruption is treated as an uncertain outcome and must be inspected instead of retried under a new ID.

Run the focused Gateway contracts with `.venv/bin/python tools/run_test_suite.py google_workspace`. The suite manifest is `tests/suites.json`; it excludes unrelated manager, UI, and provider tests. Harness has a separately owned suite of the same name for its MCP and delegated-child boundary.

Current limitation: Gateway and Harness still run as the same Unix user. The model-facing tool interface does not expose the token, delegated Google children receive no shell or filesystem tools, and Coding mode does not receive the Google surface. A separate service identity with narrow local IPC remains the stronger production boundary. The dedicated account contains only rig data, which bounds the current personal deployment's account-level blast radius.

## Claude and Codex authentication

All interactive credential management and setup guidance lives in the desktop **Cloud** tab, not
the Chat or Coding sidebars. Claude exposes two separate model surfaces because its subscription
and API products have different credentials:

- **Claude (API)** uses the Anthropic Messages API, the stored API key, and an explicit model ID.
- **Claude Code (subscription)** uses the gateway host's Claude Code login and a persistent CLI
  session. The Settings tab relays Claude Code's browser authorization URL and one-time-code prompt,
  so sign-in and sign-out are managed without moving back to the Chat sidebar or an SSH terminal.
  Dashboard sessions start Claude Code in safe mode by default. **Workspace bound** confines its file
  tools to the selected project. **Local**, the default, retains restricted mode (no native shell or
  WebFetch) while adding every registered Gateway project to the file boundary. **Full** removes
  restricted mode and enables Claude Code's native host command and web tools. The access selector
  belongs to each conversation and can be changed only while its turn is idle.

On a trusted operator desktop, setting `GATEWAY_CLAUDE_NATIVE=1` gives **Local** and **Full**
Claude Code sessions host access without approval prompts on both dashboard surfaces. This applies
to existing conversations on their next turn. Local loads Gateway servers and the user's
`~/.claude.json` MCP servers, disables hooks and skips settings discovery. Full also permits
automatic settings, hook and MCP discovery, including project configuration. Use Full only with
trusted projects. Both modes can run commands, modify host files and make changes through connected
accounts. Gateway keeps its own sessions and checks the desktop Claude login before using the CLI
credential store. Workspace bound stays restricted. Native mode supersedes the scoped grants below.

For narrower access, leave native mode off and select specific CLI tools for Local and Full sessions.
Set `GATEWAY_CLAUDE_MCP_LOCAL` or `GATEWAY_CLAUDE_MCP_MOBILE` independently to JSON such as
`{"wpcom-mcp":["wpcom-user-profile"]}`. Limit access with `GATEWAY_CLAUDE_MCP_SESSIONS`,
a space-separated list of Claude session IDs. An empty list covers all eligible sessions.
Only named user-level HTTPS entries in `~/.claude.json` with just type and URL are imported.
Both Claude logins must match. These turns use native credentials with Gateway session storage.
Safe mode suppresses explicit MCP servers, so these turns instead disable hooks, slash commands
and settings discovery, enforce strict MCP configuration and use `dontAsk`. Tools requiring
approval outside the grants, including some file edits or commands, may be denied.
Workspace-bound sessions never import desktop servers.

Existing deployments using `CLAUDE_API_KEY_FILE` and `CLAUDE_API_MODEL` continue to work as a
migration fallback until the Settings tab stores a replacement. Neither Claude path consumes rig GPUs.
Chat and Coding turns use the same reviewed Harness MCP catalog and mode-specific tool grants as
local models. The initial implementation supports text and extracted document attachments. API
response text currently appears when the answer completes; incremental streaming and image input
remain to be added.

A Claude.ai subscription session is never treated as an Anthropic API credential. The two paths
remain independent, so both can be configured at once.

Codex exposes independent **Codex (Subscription)** and **Codex (API)** model entries. The Settings tab
starts the ChatGPT device flow for the subscription instance and hands a pasted OpenAI key to a
second Codex app-server instance with an isolated private `CODEX_HOME`. Either or both can be
configured, and signing out of one does not affect the other. The Gateway never returns a stored
provider key to the browser.

As with the Google token, a same-user Pi process with unrestricted filesystem access can still read this file. Moving credentialed connectors to a separate service identity is required for a stronger OS boundary.

The Claude Messages path records a saved dashboard conversation, usage counts, bounded tool activity, and failures. Tool dispatch reuses Gateway's `tool_runtime`, which gets schemas from the Harness-authored catalog. A configured Claude model must pass a live account and tool round-trip before this path is considered production ready.

## Tool connections

Open **Settings → Tool connections · MCP**. Scope identifies the service the model invokes. Rig Search is an internal service that can fetch public pages. Outgoing connections target a provider account or public API. Source identifies who maintains the adapter. The existing Google Workspace and public GitHub adapters are custom. An official GitHub server is a separate optional connection.

The allowed switch controls eligibility. A tool also needs a configured launcher, a matching conversation mode and any deployment grants. Existing desktop and mobile access policies still apply. Restart an existing cloud agent session to refresh its tool list. A disabled official bridge checks the switch again on each call. Usage shows counts, errors and average latency for Gateway-dispatched tools and the official bridge. Direct cloud calls to existing custom stdio tools bypass these counters.

### Enroll a provider on the controller

Install the Gateway mcp extra in its virtual environment. Run these commands as the same account that runs Gateway, from the checkout with the same GATEWAY_MCP_DIR if configured. The default location is ~/.local/share/llm-gateway/mcp. The controller stores private local token and registration files. Keep this directory outside model workspaces.

```sh
bridge=src/llm_gateway/dashboard/official_mcp.py
.venv/bin/python -I "$bridge" inspect railway
# After checking the returned names, scopes and schemas, select exact reads.
.venv/bin/python -I "$bridge" approve railway list_projects
```

Inspect starts OAuth when required. Open the provider URL, verify its host and account, then authorize only the intended access. The browser redirects to loopback port 8797. The page may be unreachable on a different computer. Paste the full redirect URL into the hidden controller prompt only. Never paste it into a chat. For GitHub, first run `token github` through the same bridge with a fine-grained read-only token. The token command also supports providers that issue compatible bearer tokens. Removing a connection with `remove railway` clears its local enrollment. Revoke access separately with the provider.

Only the reviewed subset of the live list is offered. Approval saves a disabled snapshot. Enable it from Settings. Reinspect and approve again after a schema change. The bridge compares the live schema before each read, limits discovery to 12 pages, limits calls to 40 seconds and marks results truncated above 16,000 characters. Use narrower queries or the provider's own pagination. The bridge excludes generic execution, publishing, deployments and other writes. Google retains its separate confirmation and receipt checks.

| Provider | Official service | Operator notes |
|---|---|---|
| Cloudflare | [Cloudflare MCP](https://developers.cloudflare.com/agents/model-context-protocol/mcp-servers-for-cloudflare/) | Documentation, identity and API search only |
| Railway | [Railway MCP](https://docs.railway.com/reference/mcp-server) | Hosted discovery of projects, services, workspaces and deployments |
| WordPress.com | [WordPress.com MCP](https://developer.wordpress.com/docs/mcp/) | Enable MCP in the account. Self-hosted sites require separate review |
| GitHub | [GitHub MCP](https://github.com/github/github-mcp-server) | Read-only remote endpoint, separate from public GitHub reads |

Remote observation uses the existing observe permission. Changing a global switch through the authenticated mobile proxy requires the separate opt-in mcp-manage permission. Using an official connection on mobile also requires its ID in REMOTE_TOOL_SERVERS. Mobile management never accepts a token, endpoint or command.

### Review a community project

Run Harness tools/stage_mcp_candidate.py with a local Git checkout, a short slug, Internal or Outgoing, and the controller's MCP candidates subdirectory. The command records the commit and review checklist without running the project. A candidate cannot be enabled. Review dependencies, data destinations, permissions and tests, then implement and register an adapter in Harness. Label a locally maintained fork as custom. The packaged mcp_connections.json is a reviewed copy of Harness tools/mcp_connections.json. Compare both files before a release.

Windows desktop and SOLIDWORKS are reserved entries. Each requires a paired Windows host, an interactive user session, scoped resources, operator approval and receipts in a future implementation. Neither entry supplies a command, endpoint or tool.
