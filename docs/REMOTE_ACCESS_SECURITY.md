# Remote operator dashboard security model

This guide describes the reusable trust boundaries for trusted operator access
through Tailscale from a phone, laptop or desktop. Keep deployment-specific identities,
device IDs, addresses, certificates, and recovery details in private operations
notes. New installations should begin with [Getting started](GETTING_STARTED.md)
and [remote operator ingress](REMOTE_INGRESS.md). The supported adapter is
[Tailscale](REMOTE_INGRESS_TAILSCALE.md); the prepared but undeveloped
[WireGuard adapter](REMOTE_INGRESS_WIREGUARD.md) records its remaining gates. The Pi's
[local dashboard](LOCAL_DASHBOARD_ACCESS.md) and synthetic
[443 grant](../deploy/tailscale-policy.hujson.template) are one site-specific
example. Begin with an empty grant and ACL list.

## Traffic and authority

```text
approved operator device -- Tailscale identity + 443 grant --> Pi Tailscale Serve (HTTPS)
  --> loopback remote dashboard (exact user, host, origin and named-route checks)
  --> loopback gateway (private service token, mobile request context)
  --> saved conversations / admitted tools / isolated rig manager

trusted LAN browser -- client certificate --> separate LAN proxy --> same operator dashboard
```

Each Gateway host joins the tailnet as its own service node. Client phones and
laptops join as approved user devices. In the Pi deployment, the GPU host and
worker subnet stay off the tailnet. Serve makes each restricted listener
available *inside* the tailnet; Funnel, router port forwarding, exit-node use,
subnet routing, and Tailscale SSH are not part of this design. The Pi's host
firewall retains its existing LAN and isolated-worker allowances, defaults to
drop on forwarding, and has no Tailscale-to-rig transit rule. A standalone
desktop has no reason to reproduce those Pi routes.

Tailscale membership is the primary gate. Start with no broad ACLs and no grant, validate denials, then add only the operator-to-Pi-tag TCP 443 grant. Review the complete effective policy before either step: a second broad ACL or grant can defeat a narrow-looking example. Enable device approval, enroll the Pi and operator devices separately, and test loss/revocation of a device. A MagicDNS/Serve URL is a route, not an authorization secret; knowing it must not provide access.

The remote process binds to loopback and trusts identity headers only when reached through local Tailscale Serve. It rejects a missing or different Tailscale login and the wrong Host. Mutations require the configured HTTPS Origin, same-origin fetch metadata, and JSON with a route-specific size cap. Local and remote access load the same responsive dashboard assets. The remote process maps only named `/mobile/api/...` operations to gateway routes; the browser cannot supply an arbitrary upstream or upload destination path. The loopback gateway requires an independent random mobile proxy token from a protected Pi-local environment file, so changing a browser URL cannot reach a broader gateway route. A local process with access to that token remains inside the Pi trust boundary; this is not protection against a compromised Pi.

The LAN and Tailscale front doors have separate ingress while sharing the operator application and durable conversation store. An approved Tailscale device is intentionally treated as a trusted administrator: daily rig control, model control, workspace editing, commands, research, Git inspection, file management and saved access/reviewer settings are enabled by default. `REMOTE_PERMISSIONS` and `REMOTE_TOOL_SERVERS` are deployment overrides for installations that want less authority; the existing `MOBILE_*` names remain compatibility fallbacks. Provider credential enrollment, Tailscale administration and dashboard-security configuration stay outside the remote route. New operations still need a named server-side mapping; never replace this with an arbitrary upstream proxy.

## Adapt this deployment

1. Keep the existing LAN route healthy. Inspect its listener, certificate authentication, firewall, and SSH recovery path.
2. Create a dedicated tailnet or audit every existing policy entry. Replace any default allow-all ACL with an initial deny policy and test both positive and negative assertions. Keep real account and tag owners in a private policy copy.
3. Enroll only the Pi service node and the approved phone. Keep the GPU host and workers off the tailnet; confirm no advertised route, exit node, Tailscale SSH, or Funnel.
4. Install the operator front door on loopback. Generic adapters provide
   `REMOTE_ALLOWED_USER`, `REMOTE_ALLOWED_HOST`, `REMOTE_IDENTITY_HEADER`, and
   a fresh `REMOTE_PROXY_TOKEN`. The supported Tailscale adapter may use its
   backward-compatible names. A per-user Tailscale profile stores the
   exact host/login in TOML and generates its proxy token in a separate private
   file. A service-based deployment may instead provide
   generic settings or `MOBILE_TAILSCALE_USER`, `MOBILE_TAILSCALE_HOST`, and a
   fresh `MOBILE_PROXY_TOKEN` through a protected environment. Give both processes
   only the file access they need. Do not log or commit secret values.
5. Configure Serve HTTPS 443 to the loopback mobile listener. Confirm its reported URL and tailnet-only mode. Apply the narrow 443 policy and validate that the phone can reach `/mobile/` over cellular.
6. Verify that direct SSH, NFS, manager, gateway, and rig routes remain denied from the phone. Verify that the LAN certificate dashboard, local SSH, rig control, worker mounts, and heartbeats still work. Exercise wrong identity, Host, Origin, disabled permissions, and device removal. Confirm one phone turn appears in the same conversation locally and survives a disconnect.

Use the service names and listener ports in [the rollout runbook](MOBILE_DASHBOARD.md) for this implementation. A machine or tailnet rename changes the HTTPS host: update `REMOTE_ALLOWED_HOST` or its compatibility setting, restart the remote process, recheck Serve and Origin validation, and update bookmarks. Do not treat the URL as permanent configuration.

## Remaining limits and recovery

This is a trusted-operator design, not an operating-system sandbox for a malicious authenticated user. A compromised approved device may exercise broad authority over the isolated compute network and may expose data available to the Gateway service account. Keep provider, OAuth, Git and Tailscale credentials out of the repository and scope them independently where practical. The CPU fleet scheduler has an authenticated API but does not yet have a complete dashboard view. When the Codex app-server exits, its pending approvals are cleared and the saved turn follows interrupted-turn recovery; a live restart while approval is pending remains a separate acceptance check.

If the remote path behaves unexpectedly, remove the 443 grant or disable Serve first. Leave the LAN dashboard and isolated rig network in place, then inspect the policy, service logs, listener addresses, and host firewall. Revoking or removing a lost phone from the tailnet cuts off its network access; test the actual denial. Keep deployment-specific backup paths in private operations notes.
