# llm-gateway

Gateway is a private development dashboard, saved-conversation store and
OpenAI-compatible API front door. It supports three common deployments:

1. a standalone cloud-model workspace and remote-access hub;
2. a dashboard for local models controlled by Orchestration;
3. one combined dashboard for cloud and Orchestration-managed local models.

Gateway can run on a desktop, laptop, server or small controller. Each
installation owns its credentials, storage and private URL, so two independent
Gateways can coexist on one private network without sharing databases. Open the
same Gateway from another device to continue its saved conversations.

Gateway owns the interface, conversations, cloud accounts, authenticated remote
access, approvals and optional tool connections. Orchestration decides how local
models run. Profile selection, fit, placement, admission, leases,
loading/unloading, context allocation and recovery all live in Orchestration;
Gateway requests outcomes and presents them.

## Adding or replacing a device

To use existing chats from a new device, open the current Gateway's private
URL. Install another Gateway only if the device needs its own workspace or
local tools. A model host can keep serving requests while its dashboard moves.

[Move a Gateway and verify each connection](docs/PORTABILITY.md#replace-a-gateway-host)

## First setup

- **Linux desktop** — run `bash tools/start-linux.sh` from the checkout.
  See [Linux setup](docs/GETTING_STARTED.md#linux-desktop) for prerequisites.
- **Windows** — use the [Windows launcher](docs/GETTING_STARTED.md#windows).
- **Linux server** — use the [manual profile](docs/GETTING_STARTED.md#linux-and-other-posix-systems).
- **Raspberry Pi** — follow the [headless guide](docs/HEADLESS_SETUP.md).
  The kit starts a passwordless HTTP dashboard on the Wi-Fi subnet.
- **Already installed or handed to you** — [secure the host and check access](docs/GETTING_STARTED.md#secure-an-existing-gateway)
  before connecting accounts. Anyone who can use the local dashboard can operate Gateway.

[Connect a provider](docs/CLOUD_CONNECTORS.md#first-sign-in) ·
[Find another Gateway](docs/GETTING_STARTED.md#find-another-gateway) ·
[Fix a connection](docs/GETTING_STARTED.md#connection-checks)

## Install and run

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/python -m llm_gateway
```

The default is cloud-only when `ORCHESTRATION_URL` is absent. Configure cloud
accounts in the dashboard. For a portable per-user installation, use
`python -m llm_gateway.profile init`; it creates a loopback-only profile and
separate private keys without overwriting existing files. A non-loopback bind
requires configured Gateway bearer keys. See [cloud connectors](docs/CLOUD_CONNECTORS.md)
and [remote access](docs/REMOTE_ACCESS_SECURITY.md).

Gateway deployment roles are independent of inference mode. A `manager`
provides the operator workspace and can enroll recipients. A `recipient`
connects outbound to an approved manager and offers only configured device
capabilities. A `hybrid` provides both surfaces with separate grants. See
[device roles](docs/DEVICE_ROLES.md).

For local models, configure `ORCHESTRATION_URL` and `ORCHESTRATION_CONTROL_TOKEN` in the
protected service environment. The owner must support `orchestration-control/1` and use the
same model prefix and `ORCHESTRATION_NODE_ID`. `GATEWAY_RUNTIME_NODES` maps that identity to the
reachable inference origin or tunnel. `GATEWAY_MODE=cloud` explicitly disables local access.

There is no `RIG_COMMAND`, SSH command fallback, local model-file import or embedded scheduler.
An absent connection returns a specific unavailable response. An unavailable owner leaves
cloud workflows available; stale metadata cannot authorize a local model operation.

## Interfaces

| Interface | Behavior |
|---|---|
| `/dashboard/` | Cloud accounts, coding/chat conversations, optional runtime views |
| `GET /v1/models` | Cloud models and owner-published local offers; an offer is not readiness |
| `GET /v1/rig/ready-roster` | Observed, identity-matched local routes and served capacities |
| `POST /v1/chat/completions`, `/v1/responses` | Configured cloud connectors or admitted local inference |
| `POST /tokenize`, `/detokenize` | Local tokenizer forwarding after owner readiness checks |
| `/v1/manager/...` | Authenticated request facade to Orchestration's decision engine |
| `/v1/harness/...` | Optional Harness run-control connection |
| `GET /v1/capabilities` | Configured product capabilities |
| `GET /health` | Gateway liveness |

`X-Require-Ready: true` asks Orchestration to refuse cold or mismatched local routes.
`X-Request-ID` on Manager mutations preserves the operator's request identity. Gateway does
not retry uncertain writes or take over controller ownership when a connection fails.

## Coding tabs and PowerShell

Coding remembers your selected conversations, file tabs, pane placement and Explorer
or Models sidebar when you switch views or refresh in the same browser tab. Files
reopen from disk. Save edits before refreshing. Temporary previews, diffs and
terminal output are not restored.

On Windows, open Gateway from the desktop shortcut, select a registered workspace
in Coding and choose **>_** in the activity bar. PowerShell starts in that folder
with your Windows account's permissions. You can switch files and dashboard views
while it runs. Select **>_** again to return. Closing the terminal, switching
workspaces, refreshing the page or losing the connection ends the shell.
Use a separate process for jobs that need to survive a disconnect. After updating
an existing install, install the updated Python dependencies and restart the desktop
Gateway once.

The terminal is **local-only** on the Windows desktop. Set `desktop_terminal = false`
at the top of your Gateway TOML profile and restart to disable it. The default
is `true`. Neither setting exposes PowerShell through LAN or Tailscale mobile access.
See [desktop terminal settings](docs/DESKTOP_ACCESS.md#powershell-terminal) for
profile selection, verification and remote access options.

A workspace sets the starting directory and does not restrict
what commands can access. For advanced setups, use a dedicated low-privilege OS
account and authenticated, encrypted dashboard access.

## Documentation

- [Getting started and deployment choices](docs/GETTING_STARTED.md)
- [Optional private deployment note](docs/DEPLOYMENT_NOTES.md)
- [Portable profile and second-Gateway setup](docs/DESKTOP_ACCESS.md)
- [Permissions plan for people, Gateways and model tools](docs/PERMISSIONS_PLAN.md) (draft)
- [Device roles and passive-recipient boundary](docs/DEVICE_ROLES.md)
- [Remote recipient acceptance](docs/RECIPIENT_ACCEPTANCE.md)
- [Sync one Codex conversation between trusted LAN Gateways](docs/CHAT_ANCHORS.md)
- [Standalone setup and validation](docs/STANDALONE.md)
- [Architecture](ARCHITECTURE.md)
- [Local runtime request facade](docs/MANAGER.md)
- [Dashboard](docs/DASHBOARD.md), [LAN access](docs/LOCAL_DASHBOARD_ACCESS.md),
  [remote ingress](docs/REMOTE_INGRESS.md), and the
  [supported Tailscale adapter](docs/MOBILE_DASHBOARD.md)
- [Cloud connectors](docs/CLOUD_CONNECTORS.md)
- [Optional model evidence display](docs/MODEL_LIBRARY_HANDOFF.md)
- [External runtime dependencies](EXTERNAL_REPOS.md)
- [CPU worker cluster vision](docs/CPU_WORKER_CLUSTER_VISION.md)

## Validation and rollout

Use `tools/run_test_suite.py --list` for owned API, dashboard, conversation, tool-policy and
connection suites. Runtime decision tests moved with their implementation to Orchestration.
`tools/verify_install.py --wheel FILE --receipt OUTPUT` checks a fresh installed cloud workflow.

The November 25 source extraction moves the remaining local controller out of Gateway.
Deployment requires starting the Orchestration control service before enabling this connection.
Stop the old Gateway controller and reconcile its outstanding leases before handing control to
the new service. Existing GPU-host edits and running services are not overwritten by this change.

Cross-machine task scheduling is available as an opt-in Gateway feature via
[the fleet scheduler bringup](docs/FLEET_SCHEDULER_BRINGUP_20261202.md).
