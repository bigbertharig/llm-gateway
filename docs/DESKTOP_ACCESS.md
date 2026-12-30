# Independent desktop Gateway

This guide explains the isolation and acceptance requirements for a second
Gateway. Follow [Getting started](GETTING_STARTED.md) for portable installation
and remote-ingress setup.

## What a second Gateway is

```text
Gateway A URL -> private operator front door -> Gateway A -> A conversations
Gateway B URL -> private operator front door -> Gateway B -> B conversations
```

Both machines may join the same private network and use the same responsive
dashboard. They have different HTTPS URLs. They do not share profile
files, API keys, proxy tokens, ports, databases, cloud credentials or saved
conversation histories. A laptop or phone chooses which Gateway to open; a
conversation remains continuous on every device opening its owning Gateway.

This is intentionally not an active/active cluster. Independent stores keep a
failure, upgrade or credential problem on one host from breaking the other.

## PowerShell terminal

The Windows desktop shortcut opens a signed-in browser session on the same
machine as Gateway. Open **Coding**, select a workspace, then click **>_**
in the left activity bar. The shell runs as the Windows user who started Gateway.

| How you open Gateway | Default | With `desktop_terminal = false` |
| --- | --- | --- |
| Windows desktop shortcut on the host | PowerShell available | Disabled |
| LAN dashboard, including a browser on the same Wi-Fi | Unavailable | Unavailable |
| Tailscale mobile dashboard, including a laptop on the tailnet | Unavailable | Unavailable |

To change the setting for one installation, open the TOML file specified by
the desktop shortcut's `--config` argument. If omitted, check `GATEWAY_PROFILE`,
then `%LOCALAPPDATA%\llm-gateway\desktop.toml`. Edit the existing key or add
it once **above the first section heading**. Use a Boolean without quotes.

```toml
desktop_terminal = false
```

Save work and restart the desktop Gateway. Reopen it from the shortcut.
The **>_** button should disappear. The launcher also stops registering the
terminal WebSocket and serving terminal assets. To restore it, set the value
to `true` and restart. Existing profiles without this key default to enabled
on the desktop only. No change to Tailscale or the router is needed.

There is no remote terminal grant. For a separate remote shell, use an independently
authenticated service such as SSH with access restricted to approved devices.
Avoid forwarding the desktop listener. For tighter controls, run Gateway under a
dedicated Windows account and review [remote dashboard permissions](MOBILE_DASHBOARD.md).
Disabling this terminal leaves agent tools and file permissions unchanged.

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
`manager`; a passive recipient fixture can use `recipient` with only the `status`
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
`profile mobile` starts the restricted remote operator front door on
`127.0.0.1:mobile.port`. Both use the same profile and storage. The backend key
and mobile proxy token are never sent to the browser.

Publish only the operator port through a reviewed private reverse proxy. The
proxy must supply authenticated identity, while Gateway verifies the exact Host,
applies route-specific permissions, and forwards a private authenticated
request to the core. Tailscale Serve is the supported adapter; another adapter
must satisfy the same [remote-ingress contract](REMOTE_INGRESS.md). Never publish
the core port or use the URL as an authorization secret.

The `mobile` name is retained for compatibility; it is not a separate phone app.
Phone, laptop and desktop browsers receive the same dashboard assets; viewport
size changes layout while the profile changes authority.

The source-profile commands are suitable for foreground acceptance. A durable
Windows deployment still needs an operator-owned service wrapper and protected
account with an intentional update and rollback procedure. Prove the foreground
flow before adding automatic startup.

## Optional Windows network setup

The launcher normally keeps Codex under the profile data directory. When
migrating an existing installation, set `GATEWAY_CODEX_HOME` to the absolute
path of that installation's private Codex directory before starting the launcher.
The directory must pass the same private ACL checks. Keep each operator's
credentials separate. See [Fleet discovery](GETTING_STARTED.md#find-another-gateway)
for optional local browsing.

Start the [local Windows dashboard](GETTING_STARTED.md#windows) first. The
launcher opens Settings at `http://127.0.0.1:18444/dashboard/cloud` using a
short-lived, single-use browser ticket. The browser receives a session cookie.
The core stays on loopback and its bearer key stays in the private profile.

1. Install Tailscale on the Gateway host and the device that will open it.
   In local Settings, choose **Log in to Tailscale**. Complete sign-in and
   device approval if requested, then choose **Refresh**.
2. Check the account and the machine's DNS name. Choose **Enable remote
   access**. The launcher checks for existing Serve mappings before publishing
   the authenticated operator listener on private HTTPS. It verifies the URL
   locally and displays the link. Keep Funnel off.
3. Check that the laptop allows incoming connections and the tailnet policy
   grants the intended source device TCP 443 on this Gateway. Each device
   initiating a new connection needs a matching source and destination.
   See [Tailscale activation](TAILSCALE_ACTIVATION_PREP.md).
4. Open the reported `/mobile/` address from the other device. Test the
   approved Coding workspace with a throwaway file. If a connection times
   out, check `tailscale serve status` on the host and verify TCP 443 from the
   client. A successful Tailscale ping only confirms peer connectivity.

For Fleet links, put a [topology file](FLEET_SCHEDULER_BRINGUP_20261202.md#fleet-dashboard-setup)
named `fleet-topology.json` beside the profile and restart. Peer entries open
separate dashboards. Each Gateway keeps its own conversations and files.

Use matching display names in both maps to show two routes on one Fleet card.
Use the exact advertised name to avoid duplicate discovery entries.

```json
{
  "schema": "gateway-fleet-topology/1",
  "discovery": "browse",
  "peers": {"Home Gateway": "https://home.example.ts.net/mobile/"},
  "lan_peers": {"Home Gateway": "192.168.1.22"}
}
```

Fleet checks the LAN dashboard on port 18444 on directly connected private IPv4
networks. Use a DHCP reservation or update the address after a lease change.
Only configure HTTP on a trusted LAN. Fleet checks Tailscale separately using
the local Tailscale CLI and HTTPS. The link uses the certificate hostname and
shows the Tailscale IP alongside it. Each route disappears on a failed check
and returns on a successful refresh. Checks run from the Gateway host, so a
remote browser may have different LAN access. Other configured HTTPS bookmarks
remain static. Discovery alone never triggers a dashboard request.

## Certificate-based Windows Cloud settings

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
configure the desktop's providers. The reviewed private ingress adapter targets
the restricted remote listener.

Provider API keys inherit the owner-only Windows ACL from the Cloud data
directory. Gateway checks these permissions when it writes or loads a key.
For an existing installation, check ownership and set an inheritable
owner-only ACL on the Cloud data directory before saving keys. On Windows,
point subscription bridges at the native executables if the tools are
installed through shell shims.

For Coding, set `CODEX_CHAT_WORKSPACES` to the approved folders, using semicolons
on Windows and colons on Linux. The Coding sidebar lists those folders under
**Models and conversations** on larger screens and **Setup** on phones. Regular
Chat uses its managed research directory. The restricted remote dashboard
requires `workspace-read` to list workspaces and uses the same server allowlist.
Windows supports browsing registered workspaces and launching Coding conversations.
The local launcher creates a dedicated workspace under the profile's data
directory if no allowlist is supplied. Open a Coding conversation with a
connected provider in that workspace before saving an edit.

## Desktop acceptance sequence

1. Inventory occupied ports and confirm every existing Gateway remains
   independently reachable. Create the desktop profile and run `check`.
2. Start `dashboard`; verify `/health`, loopback-only binding, and rejection of
   an unauthenticated backend dashboard request.
3. Enable the operator profile with a unique private HTTPS host and exact
   operator identity. Start `mobile`; publish only its port through the reviewed
   private ingress adapter.
4. Open the desktop URL from the desktop and a second approved device. Create a
   synthetic conversation, continue it on the other device, restart both
   processes and verify recovery.
5. Prove denial for a second identity, direct backend ports, disabled operations,
   and a device removed from the private network. Verify the other Gateway URL
   and its conversations are unchanged.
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

If remote access behaves unexpectedly, remove the private ingress mapping or
network grant first. Stop `mobile`, leaving the core data untouched. Restore the
last reviewed profile or code, run `check`, and validate locally before
republishing. A desktop rollback must not change another Gateway's ingress,
grants, credentials, or services.

Continue with [remote ingress](REMOTE_INGRESS.md), the [remote security
model](REMOTE_ACCESS_SECURITY.md), [standalone behavior](STANDALONE.md), and
[local runtime requests](MANAGER.md). The supported Tailscale adapter has a
separate [activation guide](TAILSCALE_ACTIVATION_PREP.md).
