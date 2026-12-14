# Remote operator ingress

Gateway separates remote operator access from the private network product that
carries it. The application listens on loopback, accepts an identity only from
a trusted local reverse proxy, checks the exact browser Host and Origin, and
forwards named operations to the loopback Gateway with a separate private token.

```text
approved device -- private encrypted network --> authenticating HTTPS proxy
  --> loopback remote operator listener --> loopback Gateway --> isolated compute network
```

The supported adapter is [Tailscale Serve](REMOTE_INGRESS_TAILSCALE.md).
[WireGuard](REMOTE_INGRESS_WIREGUARD.md) is architecture-ready but its deployment
adapter and acceptance suite have not been developed. Do not describe it as a
supported installation until those gates pass.

## Generic application contract

The remote listener accepts these transport-neutral settings:

| Setting | Meaning |
|---|---|
| `REMOTE_ALLOWED_HOST` | Exact HTTPS browser host, without scheme, port or path |
| `REMOTE_ALLOWED_USER` | Exact normalized operator identity inserted by the trusted proxy |
| `REMOTE_IDENTITY_HEADER` | Header inserted by the trusted proxy; defaults to `Tailscale-User-Login` |
| `REMOTE_PROXY_TOKEN` | Random server-to-server token, at least 32 characters |
| `REMOTE_GATEWAY_PORT` | Loopback Gateway port; defaults to `8080` |
| `REMOTE_PERMISSIONS` | Optional comma-separated HTTP permission override |
| `REMOTE_TOOL_SERVERS` | Optional comma-separated model-tool override |

The identity header must use a simple custom HTTP header name. Gateway rejects
credential, routing, origin, content and internal proxy-token headers for this
purpose so a configuration mistake cannot overload an unrelated security field.

The older `MOBILE_TAILSCALE_HOST`, `MOBILE_TAILSCALE_USER`,
`MOBILE_IDENTITY_HEADER`, `MOBILE_PROXY_TOKEN`, `MOBILE_GATEWAY_PORT`,
`MOBILE_PERMISSIONS`, and `MOBILE_TOOL_SERVERS` names remain compatibility
fallbacks. New non-Tailscale adapters should use `REMOTE_*` names.

The trusted proxy must:

1. terminate HTTPS for `REMOTE_ALLOWED_HOST`;
2. authenticate the operator or derive identity from an authenticated private-network session;
3. remove any client-supplied copy of `REMOTE_IDENTITY_HEADER`;
4. insert exactly one verified identity value;
5. proxy only to the loopback remote listener; and
6. leave the core Gateway, SSH, NFS, manager and private subnets unpublished.

The listener must remain on loopback. A client that can reach it directly could
forge the trusted identity header. The header contract is therefore an adapter
boundary, not end-user authentication by itself.

## Adapter acceptance requirements

Every adapter must prove:

- the approved device and identity can load `/mobile/` and perform one mutation;
- a second identity and a removed device are denied;
- a client-supplied identity header cannot override proxy identity;
- the wrong Host, Origin, method, route and oversized body are rejected;
- direct Gateway, SSH, NFS and isolated-network addresses remain unavailable;
- disabling the adapter or its TCP 443 grant removes remote access without affecting LAN access;
- credentials, real hostnames, account identities and recovery material are absent from public configuration and logs.

The `/mobile/` path and service filenames are retained for compatibility. They
describe the original client and do not make Tailscale part of the core ingress
contract.
