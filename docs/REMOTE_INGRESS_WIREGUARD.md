# WireGuard remote-ingress adapter

Status: architecture-ready; deployment adapter not developed or tested.

The Gateway application no longer requires Tailscale internally. Its generic
trusted-proxy settings can accept an identity from another loopback HTTPS proxy,
and the remote service has no systemd dependency on `tailscaled`. That prepares
the application boundary for WireGuard, but it does not make plain WireGuard a
complete browser ingress.

WireGuard supplies an encrypted IP tunnel. It does not by itself supply:

- an HTTPS certificate and browser origin;
- an authenticated user identity header;
- per-browser login or device-to-user mapping; or
- a reverse proxy that strips forged identity headers.

A future adapter is expected to use this shape:

```text
approved WireGuard peer
  --> VPN-only TCP 443 listener
  --> Caddy, Nginx or another reviewed HTTPS/authentication proxy
  --> loopback Gateway remote listener
```

The adapter must choose and document how a peer becomes
`REMOTE_ALLOWED_USER`. Acceptable candidates include a separately authenticated
reverse-proxy session or a reviewed one-peer/one-operator mapping. Source IP
alone must not be presented as user authentication without explicitly accepting
that every holder of the peer configuration becomes a full administrator.

## Work still required

Before marking WireGuard supported:

1. provide a reproducible VPN and HTTPS proxy template using placeholders;
2. ensure the proxy removes the client identity header before inserting its own;
3. bind TCP 443 only to the WireGuard interface and keep the application listener on loopback;
4. define peer enrollment, loss, revocation, rotation and recovery procedures;
5. add automated configuration validation where practical;
6. run every adapter acceptance test in [Remote operator ingress](REMOTE_INGRESS.md); and
7. record a real external-network acceptance run without publishing deployment identities or keys.

Until then, WireGuard is a planned adapter boundary, not a copy-and-paste setup
path. Contributors can develop it without changing dashboard authority, routes,
tools or conversation behavior.
