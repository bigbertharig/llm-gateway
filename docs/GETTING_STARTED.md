# Getting started

Gateway is a private development dashboard, conversation store and API front
door. It can be installed on a laptop, desktop, server or small controller. A
Gateway installation owns its own data, credentials, ports and remote address;
it does not need to share a database with another Gateway.

## Choose the deployment you want

| Goal | Profile mode | What to connect |
|---|---|---|
| Cloud workspace and private remote-access hub | `cloud` | Configure one or more cloud providers in the dashboard. Orchestration is not required. |
| Local-model dashboard and control | `integrated` | Connect one Orchestration authority. Cloud accounts may remain unconfigured. |
| Cloud and local models in one dashboard | `integrated` | Connect Orchestration and configure the desired cloud providers. |

There are two configuration modes but three useful deployments because cloud
accounts are optional in `integrated` mode. Gateway never takes ownership of
GPU placement or model processes: [Orchestration](https://github.com/bigbertharig/llm_orchestration)
owns those decisions. Gateway owns the user interface, saved conversations,
provider connections, approvals and authenticated ingress.

Two Gateways can coexist in one tailnet. Give each one a different profile,
storage directory, backend/mobile ports, credentials, machine name and
`*.ts.net` URL. Conversations continue across devices that open the same
Gateway; separate Gateways intentionally keep separate histories.

## Install a standalone desktop Gateway

The following is the shortest supported source setup on Windows PowerShell.
Python 3.11 or newer and Git are required.

```powershell
git clone https://github.com/bigbertharig/llm-gateway.git
cd llm-gateway
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m llm_gateway.profile init
.\.venv\Scripts\python.exe -m llm_gateway.profile check
```

`init` creates three files without printing either secret:

- `%LOCALAPPDATA%\llm-gateway\desktop.toml` — non-secret settings;
- `desktop.keys` — the private key used between front doors and Gateway;
- `mobile-proxy.key` — a distinct private token for the Tailscale front door.

Existing files are never overwritten. Relative paths in the TOML file resolve
beside it. The default profile is cloud-only, stores its state under
`desktop-data`, binds only to loopback and leaves remote access disabled.
Use `--config PATH` after an action to create or operate another profile.

On Linux or macOS, use `python3` to create the environment and replace
`.\.venv\Scripts\python.exe` with `.venv/bin/python`. The profile and security
boundaries are otherwise the same.

Start the backend and verify its public health endpoint:

```powershell
.\.venv\Scripts\python.exe -m llm_gateway.profile dashboard
# In another PowerShell window:
Invoke-RestMethod http://127.0.0.1:18080/health
```

The backend dashboard requires its bearer key. Do not publish port 18080 or put
that key in a URL. For normal browser use, put an authenticated front door in
front of it. The private Tailscale front door below is the supported portable
path; the Pi's certificate-authenticated LAN proxy is a separate site example.

## Add the private Tailscale dashboard

Tailscale is the supported remote-ingress adapter. The application boundary is
transport-neutral; see [Remote operator ingress](REMOTE_INGRESS.md) and the
not-yet-developed [WireGuard adapter](REMOTE_INGRESS_WIREGUARD.md) before
designing another deployment.

Install Tailscale on the desktop, join the intended tailnet, approve the device
and confirm its unique MagicDNS name. Keep Funnel, subnet routing, exit-node
advertising and Tailscale SSH off unless a separate design explicitly needs
them. In `desktop.toml`, change only this section first:

```toml
[mobile]
enabled = true
port = 18844
tailscale_host = "your-desktop.your-tailnet.ts.net"
tailscale_user = "your-login@example.com"
permissions = ["observe", "create", "continue", "interrupt", "approve", "workspace-read", "workspace-write", "transfer-read", "transfer-write", "transfer-delete", "conversation-delete", "settings", "agent-command", "model-control", "rig-control"]
```

The host has no scheme, port or path. The login must exactly match the identity
Tailscale Serve supplies. Run `check` again. Then start the core and operator
front door in separate PowerShell windows:

```powershell
.\.venv\Scripts\python.exe -m llm_gateway.profile dashboard
.\.venv\Scripts\python.exe -m llm_gateway.profile mobile
```

Both bind to `127.0.0.1`. Publish only the operator listener:

```powershell
tailscale serve --bg http://127.0.0.1:18844
tailscale serve status
```

Open `https://your-desktop.your-tailnet.ts.net/mobile/` from an approved device.
Never Serve the backend port. Keep Funnel off. Start with a narrowly scoped
tailnet grant to this machine's TCP 443 and test a second identity, direct
backend ports and device revocation. See [Tailscale activation](TAILSCALE_ACTIVATION_PREP.md)
and [remote-access security](REMOTE_ACCESS_SECURITY.md) before treating the
route as durable.

Configure cloud providers from the dashboard. Provider credentials and chats
are stored under this profile's `data_dir`, independently of another Gateway.
For a durable installation, arrange both profile commands as user services that
restart together and can read the profile directory; first complete the
foreground acceptance flow so rollback remains obvious.

## Connect local models

A standalone Gateway provides cloud models. Install
[Orchestration on the inference host](https://github.com/bigbertharig/llm_orchestration/blob/main/docs/NEW_GPU_RIG.md)
and [register local models in Orchestration](https://github.com/bigbertharig/llm_orchestration/blob/main/docs/STANDALONE.md).
Once the controller is connected, Gateway shows its catalog in **Models** and
its offered profiles in **Chat** and **Coding**.

Change `mode` to `integrated`. Supply these protected process/service settings:

- `ORCHESTRATION_URL`
- `ORCHESTRATION_CONTROL_TOKEN`
- `ORCHESTRATION_NODE_ID`
- `GATEWAY_RUNTIME_NODES`

The node identity must match the Orchestration authority and the runtime-node
map must name its trusted inference origin. Run `profile check` before starting.
Do not point two Orchestration authorities at the same machine or let two
Gateways concurrently own the same operation. Follow [local runtime requests](MANAGER.md)
and Orchestration's portability guide for the machine-side setup.

With no cloud accounts, this is a local-model Gateway. With cloud accounts, it
is the combined deployment. Losing Orchestration makes local routes unavailable
without taking cloud conversations offline.

## Before relying on the installation

Verify the selected mode, saved-chat recovery after restart, unique data paths,
loopback-only listeners, exact Tailscale identity, denied unapproved access,
device revocation and a local rollback path. Keep machine inventories, real
hostnames, account names, tokens and recovery details outside the repository.

For deeper configuration, continue with [desktop profiles](DESKTOP_ACCESS.md),
[standalone behavior](STANDALONE.md), [dashboard capabilities](DASHBOARD.md) and
[installation boundaries](PORTABILITY.md).

## Display model evidence without a rig

Copy Benchmarking’s `model_library_export.json` to the Gateway host. Set
`GATEWAY_MODEL_LIBRARY` to its absolute path and restart Gateway. Models and
Benchmarks read the version 2 summary at startup after checking the content hash.
Replace the file and restart to refresh the evidence. A missing or invalid
configured file shows an error in both tabs.

Leave the setting unset to use the connected Orchestration controller’s summary.
When you configure both, the file supplies display data and Models flags a
different controller revision. Orchestration always owns local runtime offers,
placement and loading. A cloud-only Gateway can browse the file independently.
