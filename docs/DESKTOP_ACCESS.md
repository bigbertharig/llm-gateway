# Independent desktop Gateway

This guide explains the isolation and acceptance requirements for a second
Gateway. Follow [Getting started](GETTING_STARTED.md) for the copyable Windows
installation and Tailscale commands.

## What a second Gateway is

```text
Pi URL      -> Pi Tailscale operator front door      -> Pi Gateway      -> Pi conversations
Desktop URL -> Desktop Tailscale operator front door -> Desktop Gateway -> Desktop conversations
```

Both machines may join the same tailnet and use the same responsive dashboard.
They have different MagicDNS names and HTTPS URLs. They do not share profile
files, API keys, proxy tokens, ports, databases, cloud credentials or saved
conversation histories. A laptop or phone chooses which Gateway to open; a
conversation remains continuous on every device opening its owning Gateway.

This is intentionally not an active/active cluster. Independent stores keep a
failure, upgrade or credential problem on one host from breaking the other.

## Deployment choices

The profile exposes two internal modes that cover three useful products:

| Desired desktop | Setting | Provider setup |
|---|---|---|
| Cloud chat/coding and remote workspace | `mode = "cloud"` | Add desired cloud accounts; no Orchestration settings |
| Local-model control only | `mode = "integrated"` | Configure Orchestration; leave cloud accounts empty |
| Local and cloud models together | `mode = "integrated"` | Configure Orchestration and cloud accounts |

Cloud mode explicitly clears inherited Orchestration variables. Integrated mode
does not embed a controller: it connects to one separately deployed
Orchestration authority. An unavailable authority disables local routes without
preventing configured cloud workflows.

## Profile contents

Run:

```powershell
.\.venv\Scripts\python.exe -m llm_gateway.profile init
.\.venv\Scripts\python.exe -m llm_gateway.profile check
```

On Windows the default directory is `%LOCALAPPDATA%\llm-gateway`; on Linux it is
`$XDG_CONFIG_HOME/llm-gateway` or `~/.config/llm-gateway`. `init` creates:

- `desktop.toml`, containing non-secret mode, path, port and policy settings;
- `desktop.keys`, containing a generated backend bearer key;
- `mobile-proxy.key`, containing a distinct generated front-door token.
- `device-identity.json`, containing stable public machine and Gateway identities.

The directory and secret files are restricted where the operating system
supports POSIX modes. Apply an appropriate user-only ACL on Windows and ensure
the account running both processes can read them. Initialization fails rather
than overwriting any existing file. Use `--config PATH` after an action for a
non-default profile. Relative paths resolve beside the TOML file.

The generated profile contains:

```toml
mode = "cloud"
gateway_port = 18080
data_dir = "desktop-data"
api_keys_file = "desktop.keys"
mobile_proxy_token_file = "mobile-proxy.key"

[device]
role = "manager"
offered_capabilities = []
identity_file = "device-identity.json"
gateway_instance_id = "gateway_ID_CREATED_BY_PROFILE_INIT"
manager_url = ""
credential_file = "recipient.credential"

[mobile]
enabled = false
port = 18844
tailscale_host = ""
tailscale_user = ""
permissions = ["observe", "create", "continue", "interrupt", "approve", "workspace-read", "workspace-write", "transfer-read", "transfer-write", "transfer-delete", "conversation-delete", "settings", "agent-command", "model-control", "rig-control", "device-connect"]
```

Device roles describe relationship direction rather than human access levels.
See [Gateway device roles](DEVICE_ROLES.md). Existing independent Gateways use
`manager`; a passive laptop fixture can use `recipient` with only the `status`
capability.

Choose ports not used by another service. `data_dir` owns this installation's
chat database, transfers and cloud settings. Restart both processes after an
edit; profiles do not live-reload.

Remote HTTP permissions are explicit even though the generated profile enables
the routine trusted-operator set. Available values are `observe`, `create`,
`continue`, `interrupt`, `approve`, `workspace-read`, `workspace-write`,
`transfer-read`, `transfer-write`, `transfer-delete`, `conversation-delete`,
`settings`, `agent-command`, `model-control`, `rig-control`, and `device-connect`.
An installation
with a different threat model can remove entries without changing the LAN surface.

## Process and ingress boundaries

`profile dashboard` starts the core on `127.0.0.1:gateway_port`.
`profile mobile` starts the Tailscale operator front door on
`127.0.0.1:mobile.port`. Both use the same profile and storage. The backend key
and mobile proxy token are never sent to the browser.

Publish only the operator port with Tailscale Serve. It verifies the exact
Host and Tailscale login, applies route-specific permissions, and forwards a
private authenticated request to the core. Do not Serve the core port, bind
either process to a LAN address, enable Funnel or use the URL as a secret.

The `mobile` name is retained for compatibility; it is not a separate phone app.
Phone, laptop and desktop browsers receive the same dashboard assets; viewport
size changes layout while the profile changes authority.

The source-profile commands are suitable for foreground acceptance. A durable
Windows deployment still needs an operator-owned service wrapper and protected
account with an intentional update and rollback procedure. Prove the foreground
flow before adding automatic startup.

## Local Windows Cloud settings

Run the profile-backed admin front door after enrolling an operator certificate.

```powershell
.\.venv\Scripts\python.exe -m llm_gateway.desktop_admin --tls-dir PATH
```

The TLS directory contains a localhost server certificate, its private key,
and the CA that issued the operator client certificate, named `server.crt`,
`server.key`, and `ca.crt`. Restrict private files to the service user. Enroll
the client certificate in the browser user's own store and trust the dedicated
localhost CA in that user's store. The listener requires a client certificate
and binds to Windows loopback. Open `https://localhost:18443/gpurig/cloud` to
configure the desktop's providers. Tailscale Serve targets the restricted remote
listener.

Provider API keys inherit the owner-only Windows ACL from the Cloud data
directory. Gateway checks these permissions when it writes or loads a key.
For an existing installation, check ownership and set an inheritable
owner-only ACL on the Cloud data directory before saving keys. On Windows,
point subscription bridges at the native executables if the tools are
installed through shell shims.

For Coding, set `CODEX_CHAT_WORKSPACES` to the approved folders, using semicolons
on Windows and colons on Linux. The Coding sidebar lists those folders under
**Models and conversations** on larger screens and **Setup** on phones. Regular
Chat uses its managed research directory. The restricted Tailscale dashboard
requires `workspace-read` to list workspaces and uses the same server allowlist.
Windows supports launching Coding conversations in registered folders. The
browser file explorer requires a POSIX Gateway.

## Desktop acceptance sequence

1. Inventory occupied ports and confirm the Pi Gateway remains independently
   reachable. Create the desktop profile and run `check`.
2. Start `dashboard`; verify `/health`, loopback-only binding, and rejection of
   an unauthenticated backend dashboard request.
3. Enable the operator profile with a unique desktop MagicDNS host and exact
   operator login. Start `mobile`; publish only its port with Serve.
4. Open the desktop URL from the desktop and a second approved device. Create a
   synthetic conversation, continue it on the other device, restart both
   processes and verify recovery.
5. Prove denial for a second identity, direct backend ports, disabled operations
   and a removed tailnet device. Verify the Pi URL and its conversations are
   unchanged.
6. Test sleep/wake, a failed update and local rollback before making the desktop
   the only way to reach important work.

For an integrated profile, add a separate acceptance pass: confirm exact
Orchestration identity and runtime routing, exercise one load/inference/release,
then take Orchestration offline and confirm local routes report unavailable
while cloud conversations remain usable.

Keep sanitized versions, operation results and rollback proof. Never store real
tokens, provider transcripts, personal files, host inventories or recovery
details in repository evidence.

## Recovery

If remote access behaves unexpectedly, remove the desktop's Serve mapping or
tailnet grant first. Stop `mobile`, leaving the core data untouched. Restore the
last reviewed profile or code, run `check`, and validate locally before
republishing. A desktop rollback must not change the Pi's Serve mapping, grants,
credentials or services.

Continue with [Tailscale activation](TAILSCALE_ACTIVATION_PREP.md), the
[remote security model](REMOTE_ACCESS_SECURITY.md), [standalone behavior](STANDALONE.md)
and [local runtime requests](MANAGER.md).
