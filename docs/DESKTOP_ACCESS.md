# Standalone desktop Gateway and private mobile access

**Owner** `llm-gateway`. Historical evidence paths below are relative to `~/benchmarking/results/local/20261213/` on the Pi. For new runs use a new dated folder under `~/benchmarking/results/local/` after verifying the external drive is mounted.

## Project 3 · Shared dashboard implemented, desktop activation deferred

Commit 8350c34 added the per-user launcher, configuration checks and optional
authenticated remote routing. The local and Tailscale front doors now serve the
same responsive dashboard assets. The remote proxy supplies its API base and
permissions to that shared application and continues to enforce every allowed
operation server-side. Keep the existing Pi dashboard available.
The GPU experiments exercised the Pi route only. They did not validate an
independent desktop deployment or enable a second Tailscale address.

Next run the local profile check below, then verify a cloud-only conversation
survives restart with separate storage. Confirm isolation of workspaces,
credentials and listener ports. Record successful and denied requests before
opting into mobile access. Review [access security](REMOTE_ACCESS_SECURITY.md)
and [activation checks](TAILSCALE_ACTIVATION_PREP.md) for each user and host.

## Per-user launch profile

Use a separate installation for each host. Existing Pi services keep their
environment-based launchers. The profile launcher does not enroll devices,
install services, alter grants or publish listeners.

### Prepare a profile

Use Python 3.11+ in the Gateway environment. In a Windows source checkout run

```powershell
$env:PYTHONPATH = 'src'
.\.venv\Scripts\python.exe -m llm_gateway.profile init
.\.venv\Scripts\python.exe -m llm_gateway.profile check
```

The first command creates a template once. The second verifies startup
requirements without opening a socket. It will stop until keys are provisioned.
On Windows the file is `%LOCALAPPDATA%\llm-gateway\desktop.toml`. On Linux it is
`$XDG_CONFIG_HOME/llm-gateway/desktop.toml` or `~/.config/llm-gateway/desktop.toml`.
Use `--config PATH` after any action to override `GATEWAY_PROFILE` and the default.
Use a separate directory for each profile. Relative paths resolve beside the file.
Assign unique ports and storage paths when running multiple instances. Restart both
processes to apply edits. There is no live reload.

- `gateway_port` defaults to 18080, leaving 8080 free for a Pi tunnel.
  `data_dir` holds chat, transfers and cloud settings. Choose a volume with space
  before starting. Other installed tools may still use their own user directories.
- `api_keys_file` points to a private file with one random bearer key per line
  (32 or more printable non-space ASCII characters). Restrict access to the
  service user. Keep all credentials out of TOML, shell history and Git.
- `mode = "cloud"` clears inherited orchestration settings. For `integrated`
  supply ORCHESTRATION_URL, ORCHESTRATION_CONTROL_TOKEN, ORCHESTRATION_NODE_ID
  and GATEWAY_RUNTIME_NODES through the existing runtime configuration.
  Profiles disable fleet DB integration, restart and mobile tool servers.
- `[mobile]` defaults to disabled, port 18844, and only `observe`.
  Optional permissions are create, continue, interrupt, approve, workspace-read,
  transfer-read and transfer-write. Start with observe alone.

The configuration section retains the `mobile` name for the restricted
Tailscale front door. It serves the same dashboard application as local access;
viewport size changes layout while this permission list changes authority.

### Local acceptance and activation

1. Run `check`, then `dashboard` with the same profile. Both listeners bind only
   to 127.0.0.1. Confirm /health and require a bearer key for /dashboard/.
   Use a local authenticated client or a trusted local proxy that injects the
   bearer header. A plain browser request without that header returns 401.
2. For mobile, use a trusted single-user host. Local processes can supply identity
   headers to the loopback listener. Set `enabled = true`, `tailscale_host` to
   this device's exact DNS name without scheme or path, and `tailscale_user` to
   one exact user login. Provide both processes the same fresh MOBILE_PROXY_TOKEN
   through a protected environment, distinct from every bearer key and unique to
   this installation (same minimum length). Restart dashboard, then run `mobile`
   in a second process. The proxy uses the first key in the file and the proxy
   token for its fixed loopback destination. Verify ownership of the selected
   ports first. Stop mobile before stopping the core or changing ports.
3. Review [security boundaries](REMOTE_ACCESS_SECURITY.md) and the
   [rollout checks](TAILSCALE_ACTIVATION_PREP.md) independently for this node.
   Use [Tailscale Serve](https://tailscale.com/docs/reference/tailscale-cli/serve)
   for the mobile port only. Keep Funnel off. Check grants, authorized phone
   access at /mobile/, denial from a second identity, blocked writes and device
   revocation. Keep the Pi dashboard and local administrative port separate.
4. To roll back, remove this node's Serve mapping and grant, stop mobile,
   disable it in TOML, remove its token and restart the dashboard.

Native Windows coverage currently includes the authenticated conversation list
and permission checks. Google Workspace and service restart require POSIX.
Cloud credential writes and attachment handling still need Windows validation.
Keep private host inventories, login details and recovery instructions outside Git.

## Scope and starting evidence

Gateway owns the desktop instance, accounts, private mobile listener, network policy and approvals. Harness is optional for tools and durable execution. No local Orchestration endpoint is required for this product. Desktop SSH to the Pi was recovered. Previous Pi dashboard tests establish a pattern. Independent desktop installation and cellular acceptance remain open. Keep the Pi dashboard available during verification. The GPU campaign (`campaigns/20261213-pool/README.md`) tested native clients only. Desktop reconnect and session recovery need separate evidence.

Read Gateway docs/STANDALONE.md, docs/MOBILE_DASHBOARD.md, docs/REMOTE_ACCESS_SECURITY.md and docs/DASHBOARD.md. Check Harness docs/REMOTE_SESSIONS_DESIGN.md for replay semantics. Use a separate profile and checkout from [routing](NODE_ROUTING.md). Inventory existing listeners and deployments before selecting local ports.

## Acceptance sequence

| ID | Test | Evidence to keep |
|---|---|---|
| D1 | Compare native Windows and WSL startup, path mapping and service lifetime. Install with GATEWAY_MODE=cloud and no rig dependency. | Record chosen runtime and why. Prove startup and ordinary cloud chat with Pi endpoint unavailable. Close terminals and reconnect. |
| D2 | Add one supported provider and coding integration using separate protected credentials. Register only a scratch project. | A synthetic coding turn reads, edits and transfers allowed files. Outside paths, links escaping the workspace and disabled grants are refused. Confirm the exact content sent to providers. |
| D3 | Configure a distinct desktop identity and private HTTPS address. Bind the restricted listener to loopback, with a fresh proxy token. | Private Tailscale Serve works from the intended phone. Wrong identity, host, origin, expired proxy proof and missing operation permission fail. Review effective access including broad grants. |
| D4 | Run phone and desktop views together. Disconnect mid-turn, switch Wi-Fi to cellular, reconnect and steer an accepted task. | Exactly one saved reply. Transcript order and pending approvals survive reconnect. Verify separate grants for viewing, file transfer, writes, tools and host control. |
| D5 | Restart desktop Gateway, sleep/wake and test a broken update in isolation. Simulate loss of each endpoint independently. | The other dashboard stays available. Recover saved sessions and pending decisions or report unavailable explicitly. Prove a local recovery and rollback path while physically present. |

Keep public ingress, raw backend ports, subnet routing and broad drive grants outside this design. Reuse the Pi pattern with new instance credentials. Preserve an intentional local recovery path. Capture sanitized service versions, startup logs, operation matrix and rollback proof. Record unsupported or skipped checks. No secrets, real provider transcripts or personal files in receipts.

## Home cloud backlog

Measure before buying. These tasks can proceed independently of D1-D5.

1. Inventory Pi USB storage, existing switches, VLAN boundaries, actual link speeds and model staging times. Compare local NVMe, existing shared reads and a candidate NAS with the same data and cold/warm cache. Separate same-switch transfers from routed and internet traffic. Use fleet storage evidence (`project/results/fleet/20261213-overnight/report/followups.md`).
2. Trial independent NAS shares for hot staging, active projects and bulk archives. Verify permissions, database semantics, offline backup and an actual restore. Keep storage separate from job dispatch. Consider TrueNAS or Unraid after measuring requirements.
3. Benchmark 1/2.5/10 GbE only where devices support it. Verify isolation between controllers, GPU/worker networks, household devices and permitted NAS access. Preserve the standardized CPU pod. Record rack, cooling and UPS needs separately from throughput.
4. Pilot one application at a time with a restart and recovery drill. Candidates include private files, Jellyfin, Immich, Home Assistant, local cameras, MQTT, Zigbee/Thread coordination, Git and app hosting. Keep each application's data independently recoverable.

For design comparisons, review OpenClaw remote access, Hermes memory, NanoClaw isolation and ZeroClaw deployment. Verify actual permissions and licenses before reuse. Desktop handoff (`project/sources/04_DESKTOP_GATEWAY_REMOTE_ACCESS.md`) / Home infrastructure (`project/sources/05_HOME_CLOUD_INFRASTRUCTURE.md`) / Reference catalog (`project/sources/07_EXTERNAL_PROJECT_REFERENCES.md`).
