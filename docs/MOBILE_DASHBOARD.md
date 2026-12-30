# Tailscale remote-dashboard adapter

The interactive [PowerShell terminal](DESKTOP_ACCESS.md#powershell-terminal)
is exclusive to the local Windows desktop session. No mobile permission, including
`agent-command`, enables its WebSocket. Review agent and approval permissions
separately if you also want to limit actions a remote chat can request.

This runbook records the supported Tailscale Serve adapter for Gateway's generic
[remote-ingress contract](REMOTE_INGRESS.md). Start with the
[security model](REMOTE_ACCESS_SECURITY.md), then use the portable activation
sequence in [Tailscale activation](TAILSCALE_ACTIVATION_PREP.md). Keep real
identities, device tags, hostnames, policies, and recovery details in private
operations notes.

This is the supported Tailscale adapter for the generic
[remote operator ingress contract](REMOTE_INGRESS.md). WireGuard preparation and
the work still required for support are documented separately in
[REMOTE_INGRESS_WIREGUARD.md](REMOTE_INGRESS_WIREGUARD.md).

The responsive dashboard works on phones, laptops, and desktop browsers.
Chat/Coding list switching shows the last fetched list immediately while refreshing it.
Opened conversations stay in a bounded in-memory phone cache; subsequent polls request
only appended messages and events plus changed turn state. A full transcript is fetched
when first opening a conversation, and the cache is discarded on page reload.
The mobile URL records the selected Status, Upload, Chat, or Coding tab and, when
open, its conversation ID. Refresh and direct links reopen the same view; browser
Back returns to the conversation list after opening a conversation from that list.
These are hash routes in one page, so they do not require separate server pages.
Every installation must independently test device revocation and recovery during
an active approval before making the remote route its only administrative path.

## Application boundaries

- The local recovery route remains independent of remote ingress.
- The remote-dashboard process binds a dedicated loopback port. Tailscale Serve
  may proxy only this listener. It serves the shared dashboard at `/mobile/` with exact
  `/mobile/api/...` operations; it never proxies a browser-supplied gateway path.
- The shared frontend reads its API base, page base and permissions from the
  authenticated front door. Responsive CSS controls phone, laptop and desktop
  layout. The remote proxy remains the authority for every operation.
- Both views refer to the same saved gateway conversations. A turn started locally
  can be opened and continued from the phone. The mobile front door forwards a
  private server-to-server token, and the gateway marks the turn as `mobile`.
- Mobile presents separate Chat and Coding tabs and view panels over the same saved conversation
  store as desktop. Each panel owns its transcript and controls, so opening a
  Coding conversation cannot display the previous Chat transcript during loading. Chat lists only `mode=chat`; Coding lists only `mode=coding`.
  The former Work tab was only a combined conversation list, not a separate work
  engine. Opening or continuing a conversation preserves its saved mode, workspace,
  provider, access, and reviewer settings. New Chat and New Coding capture and submit
  their mode explicitly; Coding also requires a registered workspace selection.
  A Chat assistant reply can be saved as Markdown through the validated Transfer
  admission path, then attached to a Coding conversation. This handoff does not
  grant Chat a general filesystem-write tool.
- For chat attachments, grant `transfer-write` to the authenticated Tailscale
  operator. Buttons, paste and drop use `/mobile/api/transfers`. The separate
  Upload tab and downloads require `transfer-read`. Deleting inbox files requires
  `transfer-delete`. Remote transfer IDs cannot select local uploads.
- Codex accepts still PNG, JPEG and WebP images up to 8 MiB each and 25 megapixels,
  with a 10 MiB total per message. Gateway decodes and re-encodes them to remove
  metadata. Local chat images stay inline. Send attachments between turns.
- Remote documents can be UTF-8 TXT or Markdown, standard DOCX, or PDFs with
  extractable text. Gateway stores only plain UTF-8 text. It ignores embedded
  files and images, and does not run Word, follow links or perform OCR. Legacy
  DOC, macro-enabled Word documents and image-only PDFs are unsupported.
  The input limit is 8 MiB, with up to 100 PDF pages and 1 MiB of extracted text.
  The model receives the first 10,000 characters. For longer documents, Codex
  can read the complete cleaned text from its private conversation directory.
- The document picker also accepts UTF-8 source and configuration files with
  extensions listed in `REMOTE_SOURCE` in `dashboard/transfers.py`. For example,
  `sample.py` becomes `sample-py.txt` with line numbers. Gateway never runs the
  source or saves the original script. Programs, shell launchers, shortcuts,
  archives, unknown extensions, binary data and hidden source formatting are
  rejected. A text listing can still contain instructions aimed at an AI agent.
  Inspect it as untrusted data and review any proposed commands before running them.
- The remote staging inbox holds up to 1,000 files or 256 MiB. Entries expire
  after 24 hours and are removed on the next upload or listing. Removing a
  preview leaves the staged copy until cleanup. Saved chats retain their own
  copies. Keep Gateway dependencies updated. The filter limits processing time
  and memory, but it runs as the Gateway user and extracted text can still
  contain misleading instructions. Use this feature only with trusted operators.
- When upgrading, install the updated Python dependencies and restart Core
  before Remote. An updated proxy refuses to send uploads to legacy admission.
- Desktop and mobile keep six recent conversations in memory. Reopening a cached
  chat fetches appended messages and changed turn state through `/delta`. On
  reconnect or return to the foreground the dashboard checks the active turn
  and reconnects to Codex events. Reloading the page clears the in-memory cache.
- Mobile sends show a pending message immediately. The Gateway emits a saved-turn acceptance event before model startup, so the phone can clear the pending state and distinguish delivery from generation.
- Mobile local-model turns use the gateway's streamed turn path. If the phone
  disconnects, the gateway continues the saved turn; the phone can reopen the
  same conversation to see progress and the final reply. Codex turns already
  run as saved background work.
- Mobile Codex turns preserve the conversation's saved access and reviewer
  settings, so continuing the same conversation does not introduce phone-only
  approval prompts. The trusted-operator default admits the mode-appropriate
  research, workspace, Git, local-agent and host-control tools. A local model's
  Local access can command configured local runtime and worker targets; Full additionally
  admits configured private-network targets. `MOBILE_TOOL_SERVERS` can reduce
  that set for another installation. Gateway reset is not exposed remotely.
- The mobile UI treats the live agent status as authoritative. If a saved turn
  still says `running` after its Gateway runner disappeared, the status endpoint
  records it as interrupted and the composer returns to a normal Send action.
- Mobile HTTP permissions are separate from tool permissions. Trusted-operator
  defaults include observation, conversations, approvals, settings, rig/model
  control, workspace reads/writes, agent commands, and transfer/conversation
  deletion. Every operation still has a named mapping and permission;
  `MOBILE_PERMISSIONS` can reduce the default without changing the LAN surface.

The Settings tab shows provider availability. Use the local dashboard to enroll cloud credentials or change dashboard security configuration.
The CPU fleet scheduler does not yet have a complete dashboard view. Ordinary Codex approvals use
the gateway's existing live app-server bridge; after a gateway restart a pending
approval cannot be answered after the app-server exits: the bridge clears the
stale prompt, and the saved turn follows the existing interrupted-turn recovery path.
The exact live pending-approval restart scenario still needs a dedicated acceptance
run if the phone becomes the sole approval device.

## Reference site rollout

The remaining steps record one deployment using `deploy/pi-*` service units,
an isolated compute network, and particular interface names. They are evidence,
not portable defaults. For a new installation, adapt the generic settings and
acceptance gates above and use [the Tailscale adapter](REMOTE_INGRESS_TAILSCALE.md).

### Tailnet enrollment

1. Create a dedicated tailnet and enable device approval. Keep the operator's
   phone enrolled as a user device. Give only the Pi the `tag:pi-mobile`
   service tag. Do not tag a phone or laptop.
2. In the admin console, replace the initial allow-all policy with a reviewed
   copy of `deploy/tailscale-initial-deny.hujson.template`. Replace the example
   operator login with the real tailnet login. Save only after its policy tests
   pass. Do not paste passwords, auth keys, or recovery codes into this repo.
3. Verify the existing Wi-Fi SSH and certificate dashboard paths. Start
   `tailscaled` on the Pi, then run `sudo tailscale up --advertise-tags=tag:pi-mobile`
   from the local SSH path. The operator opens its one-time URL and signs in.
   No reusable auth key needs to be shared. Approve the Pi in the admin console.
4. Check `tailscale status`, `tailscale ip`, `tailscale debug prefs`, `ip -br a`,
   `sudo nft list ruleset`, and `sysctl net.ipv4.ip_forward net.ipv6.conf.all.forwarding`.
   Confirm that Serve, Funnel, advertised routes, and exit node use are absent.
   The Pi already has IPv4 forwarding for its isolated rig network; preserve its
   `99-pi-rig-forward.conf` and the narrow `eth0` to `wlan0` firewall rule.
   Verify that no rule forwards from `tailscale0` to either local interface.
   Test that an approved tailnet device cannot yet reach the Pi's
   TCP 22, 443, 8080, or 2049 ports. Recheck LAN SSH, dashboard, rig SSH/NFS,
   and the firewall's forward-drop policy.

### Reference remote listener

1. Deploy the tested gateway code and install the output of `python3 deploy/render_unit.py pi-mobile-dashboard.service` as the service account using sudo for installation.
   Create `/etc/llm-gateway/mobile/environment` owned by root and the gateway
   service group, mode `0640`.
   New installations should contain `REMOTE_ALLOWED_USER`, `REMOTE_ALLOWED_HOST`
   (the Pi's HTTPS `*.ts.net` host), `REMOTE_IDENTITY_HEADER=Tailscale-User-Login`,
   and a fresh random `REMOTE_PROXY_TOKEN` of at least 32 characters. The same
   environment file is read by `pi-gateway.service`. Existing `MOBILE_*` names
   remain supported. Optional `REMOTE_PERMISSIONS` and `REMOTE_TOOL_SERVERS`
   entries reduce the trusted-operator defaults for a different threat model.
   Never log or commit the token, account identity, or installation-specific host.
2. Restart the gateway so it reads the token, then start the mobile service.
   Check `127.0.0.1:8844` is its only listener. Configure Tailscale Serve for
   HTTPS 443 to `http://127.0.0.1:8844`; inspect `tailscale serve status` before
   and after. Do not use Funnel. A Serve proxy supplies the authenticated
   `Tailscale-User-Login` header; the mobile service rejects missing or different
   identities and checks Host and Origin.
3. Replace the deny-all policy with a reviewed copy of
   `deploy/tailscale-policy.hujson.template`. Keep `acls: []` and verify no other
   grant permits Pi ingress. The operator gets only TCP 443 to the Pi tag.
   Test the policy's deny assertions and live attempts to 22, 8080, 2049, and
   rig addresses. The Pi's host forwarding policy remains drop.
4. Install Tailscale on the phone, sign in with the operator account, and approve
   the phone as a device. Test `/mobile/` over cellular with Wi-Fi off. Check a
   local conversation appears with the same ID and transcript, a phone turn is
   saved once, a local browser sees it, and a disconnect/reconnect retains work.
   Test rejected identity, wrong origin, disabled mobile permissions, and a
   phone removal from the tailnet.

Do not rely on the remote path until a test from the phone proves the actual
mobile behavior. If a Serve or policy step fails, disable Serve, restore the
previous tailnet policy, and keep the LAN front door operational.

## Remaining operator-surface work

The remote dashboard now provides the routine operator surface while retaining
tailnet identity, exact HTTP operations, and explicit MCP-server selection.
Provider/OAuth enrollment remains local-only. CPU fleet observation and job
control still need a dashboard view. Workspace Git tools are read-only; commit,
fetch, pull and push currently rely on the selected coding agent's command
authority until a bounded Git mutation tool is added.
