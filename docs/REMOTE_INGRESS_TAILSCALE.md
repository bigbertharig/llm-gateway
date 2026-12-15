# Tailscale remote-ingress adapter

Status: supported and exercised over cellular.

Tailscale Serve supplies HTTPS and the authenticated `Tailscale-User-Login`
header. Gateway verifies that header against the configured operator, verifies
the exact `*.ts.net` Host and Origin, and accepts requests only through its
loopback listener.

Use the generic contract from [Remote operator ingress](REMOTE_INGRESS.md) with:

```text
REMOTE_ALLOWED_HOST=<machine>.<tailnet>.ts.net
REMOTE_ALLOWED_USER=<exact Tailscale login>
REMOTE_IDENTITY_HEADER=Tailscale-User-Login
REMOTE_PROXY_TOKEN=<fresh random value of at least 32 characters>
```

Existing Pi deployments may retain the compatible `MOBILE_TAILSCALE_HOST`,
`MOBILE_TAILSCALE_USER`, and `MOBILE_PROXY_TOKEN` names.

The network adapter must grant only the intended operator path to the Gateway
host on TCP 443. Keep Funnel, subnet routing, exit-node advertising and
Tailscale SSH off unless a separate reviewed design needs them. Serve the
remote listener, never the core Gateway port.

Detailed installation and denial tests are in
[Tailscale activation preparation](TAILSCALE_ACTIVATION_PREP.md) and the Pi
[remote dashboard rollout](MOBILE_DASHBOARD.md). Keep real account names,
MagicDNS names, device identifiers, policies and recovery procedures in private
operations notes rather than public examples.
