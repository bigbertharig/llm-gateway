# Getting started

Gateway is a private development dashboard, conversation store and API front
door. It can be installed on a laptop, desktop, server or small controller. A
Gateway installation owns its own data, credentials, ports and remote address;
it does not need to share a database with another Gateway.

Already have a running Gateway? Start with [security and handoff](#secure-an-existing-gateway).
For a Pi without a monitor, follow [headless setup](HEADLESS_SETUP.md).
For a new computer, jump to [Linux desktop](#linux-desktop), [Windows](#windows)
or [Raspberry Pi](HEADLESS_SETUP.md).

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
profile, storage directory, credentials, machine identity, dashboard title
and private HTTPS URL. Choose distinct ports when sharing a host. Separate
machines can use the same ports. Conversations continue across clients that open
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

### Linux desktop

Use a graphical session with a default browser and Python's `venv` module
(`python3-venv` on Ubuntu). Run as your own user.

```bash
git clone https://github.com/bigbertharig/llm-gateway.git
cd llm-gateway
bash tools/start-linux.sh
```

The first run downloads dependencies into `.venv-linux`, creates a private
profile if needed and opens Settings through a one-time local browser session.
Keep the terminal open. Press Ctrl+C to stop and run the same script to reopen.
For an existing installation, stop its listeners before starting this launcher.
Use `--config PATH` to select a separate profile. The PowerShell tab is Windows-only.

For a [headless Pi](HEADLESS_SETUP.md), use the dedicated kit. For an SSH-only
Linux server, use the [manual profile](#linux-and-other-posix-systems) and
configure private remote access after checking local health.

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

### Linux and other POSIX systems

For Coding, set `CODEX_CHAT_WORKSPACES` in the Gateway process environment
before launch. For example, use `export CODEX_CHAT_WORKSPACES="$HOME/projects"`
for an existing projects directory. A colon separates multiple Linux paths.
This list replaces the defaults, so include any folders you want to keep.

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

## Manage optional components

Open **Settings → Components** on the local Gateway to see the installed
revision and the revision bundled or recommended by this Gateway release.
**Update** appears when revisions differ. **Repair** reinstalls the reviewed
version. **Remove** asks for confirmation and applies only to Gateway-managed
installs. External connections stay under your control. The panel checks
versions when opened and during setup, without polling GitHub in the background.

### Fleet and benchmark setup

On a local cloud Gateway, choose **Fleet → Install Orchestration** to install
the reviewed reporter and advertise hardware on your LAN. The installer
checks the package revision and runs a hardware scan before reporting.
Use **Retry Orchestration setup** if the reporter stops. Model control
requires a configured Orchestration controller.

Choose **Benchmarking → Download benchmark catalog** to load published
scores and runtime measurements into Benchmarking and Models. Gateway
checks the download and model inventory before saving the snapshot under
`desktop-data/benchmarking`. The snapshot is available after restart.
This downloads evidence only. Existing controllers and explicitly configured
`GATEWAY_MODEL_LIBRARY` files keep supplying their own catalog.

### Harness window tools

In the local desktop launcher, open **Settings → Components** and choose
**Install** under Harness. Git and internet access are required. This downloads
reviewed Harness and Freefall revisions into a private virtual environment and
starts a loopback service. Gateway checks its tools and starts the managed service
again on future launches. Existing external connections stay operator-managed.

Window tools require an interactive Windows or Linux X11 desktop. Wayland and
headless sessions are unsupported. To authorize a window for a limited time,
follow the [Harness grant instructions](https://github.com/bigbertharig/llm-harness/blob/main/docs/WINDOW_TOOLS.md#choose-a-scope-on-the-host)
using the interpreter under `desktop-data/harness/desktop-venv` and the private
`desktop-data/harness/connection.json` file. Keep that file private.

## Read a failed Coding action

Expand the action in the conversation to check the reported outcome and
exit code. A decline recorded in Gateway means someone declined a matching
approval in this dashboard. A Codex decline alone does not identify the
reviewer. A policy block without a rule name leaves the enforcing rule unknown.
Check the selected workspace and approval settings before changing permissions.

For an SSH authentication failure, check the remote account and selected
public key. For a permission error, check the account running the tool and
its access to the target. A nonzero exit code by itself only establishes
that the command failed. Gateway classifies the failure from the events it
receives and leaves raw command output out of the diagnostic. A nested tool
error may be invisible if the outer tool reports success.

## Lightweight mode

The headless installer enables lightweight mode. Gateway also enables it
automatically when it detects 1 GiB of RAM or less. Set `GATEWAY_LIGHTWEIGHT=1`
or `0` in the Gateway service environment and restart to override detection.
In lightweight mode, Fleet refreshes every 15 seconds and reuses link checks
for up to 30 seconds. Benchmark refreshes and disconnected Claude account
checks can take up to a minute. Open Components only when you need setup or
maintenance. A Pi Zero can leave the optional tools uninstalled.

## Secure an existing Gateway

1. **Keep a recovery path.** Verify the machine and profile, identify what starts
   the backend and its proxy, and test a second SSH session or local console
   before changing access. Back up configuration and data privately. Confirm
   you can restore them. Finish pending sign-ins and jobs before restarting.
2. **Take ownership.** Change temporary passwords with `passwd` on Linux.
   Test your own SSH key before removing former operators' keys. Review sudo
   access, saved Wi-Fi networks, provider sessions, API keys, tool grants,
   Fleet peers, shared storage and tailnet membership. Remove inherited access,
   revoke old tokens at their issuers and rotate exposed secrets. If you cannot
   establish who controlled the image, start from a trusted clean install.
3. **Update the host.** On Windows, run Windows Update. On Raspberry Pi OS
   or Debian, check free space with `df -h /`, then run `sudo apt update`,
   review `apt list --upgradable` and run `sudo apt upgrade`. Review proposed
   changes before accepting. Reboot when required, one host at a time. Update
   Gateway, its Python environment, bundled clients and Tailscale separately
   as applicable. A host upgrade does not refresh a headless kit's bundled
   runtime. Never rerun its first-install script over a working installation.
4. **Protect the dashboard before signing in.** Keep the backend on loopback.
   For the Pi kit, [test SSH forwarding and close the LAN listener](HEADLESS_SETUP.md#more-secure-options).
   Use an authenticated HTTPS front door for other devices. Tailscale enrollment
   alone leaves any existing HTTP listener open. Keep router port forwarding
   and Funnel off. HTTPS protects traffic. Access rules decide who gets in.
5. **Verify from two devices.** Open the intended dashboard, confirm its title
   and wait for a fresh status. Test a device that should be denied as well.
   Check that old links and plaintext ports are closed. Repeat after a reboot.
   Then [connect one provider](CLOUD_CONNECTORS.md#first-sign-in), send a short
   message and verify it reopens. Keep the recovery procedure in a
   [private deployment note](DEPLOYMENT_NOTES.md).

## Find another Gateway

Give each host a distinct hostname and set `GATEWAY_DASHBOARD_TITLE` in its
service environment. An optional `GATEWAY_DASHBOARD_THEME` of `blue`, `green`,
`purple`, `pink` or `black` helps distinguish dashboards. Verify the title
before signing in. The same name can collapse two entries into one Fleet card.

The Windows launcher defaults to discovery off. To look for local peers without
advertising the laptop, add `"discovery": "browse"` to the existing
`fleet-topology.json` beside the active profile. Preserve any peers and
controllers. For a new file use this example.

```json
{"schema":"gateway-fleet-topology/1","discovery":"browse","peers":{}}
```

Restart the launcher and open **Rig → Fleet**. An explicit
`GATEWAY_FLEET_DISCOVERY` environment setting takes precedence. For service
deployments set it to `browse` for queries only, `1` to advertise and browse,
or `0` to disable. Browsing sends local mDNS queries and asks for unicast
replies. Two browse-only machines cannot discover one another.

An advertising Gateway sends its title, hostname and optional Tailscale device
label. Fleet checks the hostname on the local subnet at port 18444 and matches
the device label against online Tailscale peers. Older devices use their hostname
for both checks. Only responding Gateway pages get links. Discovery grants no
permissions. Check the destination before signing in.

Each refresh checks up to 32 discovered Gateways. Use [configured peers](DESKTOP_ACCESS.md#optional-windows-network-setup)
for off-LAN devices or to override discovery by name. If a peer is missing,
check multicast support, UDP 5353, reply traffic and service address filters.
Avoid disabling the firewall. A working dashboard connection does not prove
discovery works, and a Fleet card does not prove the dashboard is reachable.

## Connection checks

| Symptom | Next check |
|---|---|
| The launcher works in one browser profile only | Its single-use ticket creates a session cookie for that profile. Use the launcher to open a fresh session. Never share tickets. |
| A phone cannot resolve a `.local` name | For the temporary Pi LAN listener, try `http://PI_IP:18444/dashboard/rig` with the current Wi-Fi IPv4 address. Reserve that address in DHCP if needed. Keep the configured hostname for HTTPS certificate checks. |
| A page hangs on just one device | Check the client subnet, guest isolation, firewall source rules and systemd `IPAddressAllow` on the proxy. Wi-Fi bands can share a LAN. Allow only required clients and ports. |
| 403 or 404 on a Pi | Use the exact scheme, host, port and dashboard path. The kit checks host, origin and subnet. The bare root can return 404. |
| Tailscale shows the machine but the page times out | Confirm Serve, the approved identity and a source-to-destination TCP 443 grant. Test the reported HTTPS URL. A ping alone is insufficient. |
| The page looks stale after an update | Finish active sign-ins, reload the page and check Settings. Restarting a proxy alone does not reload backend code. |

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
