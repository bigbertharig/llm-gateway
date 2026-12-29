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

Two Gateways can coexist on one private network. Give each one a different
profile, storage directory, backend and proxy ports, credentials, machine
identity and private HTTPS URL. Conversations continue across clients that open
the same Gateway; separate Gateways intentionally keep separate histories.

## Choose the device role

Device role is independent of cloud or integrated inference mode:

| Role | Process boundary |
|---|---|
| `manager` | Runs the operator workspace and can enroll approved recipients. This is the default. |
| `recipient` | Connects outbound to one configured manager and offers only declared device capabilities. It needs no dashboard, models or Orchestration connection. |
| `hybrid` | Runs both surfaces with independent incoming and outgoing grants. |

Discovery never grants access. A manager pairs a stable recipient identity.
The recipient's local authority store controls capability-specific grants and
remains the final authority for local capabilities. Start with [device roles](DEVICE_ROLES.md); use the
[remote recipient acceptance runbook](RECIPIENT_ACCEPTANCE.md) for the first
recipient.

## Install a standalone manager Gateway

Python 3.11 or newer and Git are required.

### Windows

**Step 1. Start locally.** Run these commands in PowerShell as your usual Windows user.

```powershell
git clone https://github.com/bigbertharig/llm-gateway.git
cd llm-gateway
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m llm_gateway.desktop_browser
```

The launcher creates a private cloud manager profile on first use. It generates
the keys and device identity, starts both local listeners and opens Settings in
your browser. The dashboard uses a one-time browser session link. Keep the
terminal open and press Ctrl+C to stop. The local dashboard works without a
Tailscale or model account. Connect a provider in Settings when you want to
start a Coding conversation.

Add `--desktop-shortcut` once to create an optional **LLM Gateway** shortcut.
Double-clicking it starts the dashboard or restarts this profile. The CLI
equivalent is `--restart`. Choose a different private profile with
`--config PATH` if the default directory already belongs to another setup.

**Step 2. Connect another device when ready.** In local Settings, choose
**Log in to Tailscale**, confirm the displayed account and machine, then
choose **Enable remote access**. Open the reported HTTPS URL on another
approved device. See [Windows remote access](DESKTOP_ACCESS.md#optional-windows-network-setup)
for the required policy and verification steps.

### POSIX

```bash
git clone https://github.com/bigbertharig/llm-gateway.git
cd llm-gateway
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e .
.venv/bin/python -m llm_gateway.profile init
.venv/bin/python -m llm_gateway.profile check
```

`init` creates the principal installation files without printing secret values:

- `desktop.toml` — non-secret settings in the platform's per-user configuration
  directory;
- `desktop.keys` — the private key used between the authenticated proxy and
  Gateway;
- `mobile-proxy.key` — a distinct private token for the authenticated HTTPS proxy;
- `device-identity.json` — stable machine and Gateway installation identities.

Existing files are never overwritten. Relative paths in the TOML file resolve
beside it. The default profile is cloud-only, stores its state under
`desktop-data`, binds only to loopback and leaves remote access disabled.
Use `--config PATH` after an action to create or operate another profile.

The default directory is `%LOCALAPPDATA%\llm-gateway` on Windows and
`$XDG_CONFIG_HOME/llm-gateway` or `~/.config/llm-gateway` on POSIX systems.
The profile and security boundaries are the same.

For the manual profile flow, start the backend and verify its health endpoint:

```bash
.venv/bin/python -m llm_gateway.profile dashboard
# In another terminal:
curl http://127.0.0.1:18080/health
```

On Windows, use the interpreter path above and
`Invoke-RestMethod http://127.0.0.1:18080/health` for the health check.

The backend dashboard requires its bearer key. Do not publish port 18080 or put
that key in a URL. Remote browser use requires an authenticated HTTPS proxy in
front of the loopback listener. The proxy must verify the expected host and
operator identity, apply route permissions and authenticate its upstream request
to Gateway with a separate private token.

## Add authenticated remote ingress

Gateway's application boundary is transport-neutral. The active remote-ingress
implementation uses Tailscale Serve as the authenticated HTTPS proxy. Other
private-network transports require their own reviewed identity adapter; a
private route alone does not authenticate an operator or recipient.

Follow the [Tailscale ingress adapter](REMOTE_INGRESS_TAILSCALE.md) and
[activation checklist](TAILSCALE_ACTIVATION_PREP.md) for the supported adapter.
The resulting deployment keeps both Gateway processes on loopback and publishes
only the authenticated operator listener. Keep Funnel and unrelated routing or
remote-shell features disabled unless a separate design approves them.

After configuring the adapter, run `check`, then start the core and operator
front door as separate processes:

```bash
.venv/bin/python -m llm_gateway.profile dashboard
.venv/bin/python -m llm_gateway.profile mobile
```

Both bind to `127.0.0.1`. Publish only the operator listener through the
configured HTTPS proxy. Test a denied identity, direct backend ports, removed
network membership and proxy-token rotation before treating the route as
durable. Apply the same identity, route, origin, credential-isolation and denial
checks to every future private-network adapter.

The `mobile` command and configuration section retain their historical names;
they implement the authenticated remote operator surface for phones, laptops
and desktop browsers.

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

## Keep a private deployment note (optional)

Once the health check passes, record where this installation runs, what starts
it and how to verify recovery. Start with [one Markdown file](DEPLOYMENT_NOTES.md)
outside the product checkout. For a single machine, a few lines are enough.
If you already have an operations guide, update it in place.

## Before relying on the installation

Verify the selected mode, saved-chat recovery after restart, unique data paths,
loopback-only listeners, exact proxy identity, denied unapproved access,
device revocation and a local rollback path. Keep machine inventories, real
hostnames, account names, tokens and recovery details outside the repository.

For deeper configuration, continue with
[portable profiles and a second Gateway](DESKTOP_ACCESS.md),
[standalone behavior](STANDALONE.md), [dashboard capabilities](DASHBOARD.md) and
[installation boundaries](PORTABILITY.md).

## Display model evidence without a local runtime

Copy Benchmarking’s `model_library_export.json` to the Gateway host. Set
`GATEWAY_MODEL_LIBRARY` to its absolute path and restart Gateway. Models and
Benchmarks read the version 2 summary at startup after checking the content hash.
Replace the file and restart to refresh the evidence. A missing or invalid
configured file shows an error in both tabs.

Leave the setting unset to use the connected Orchestration controller’s summary.
When you configure both, the file supplies display data and Models flags a
different controller revision. Orchestration always owns local runtime offers,
placement and loading. A cloud-only Gateway can browse the file independently.
