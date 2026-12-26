# Remote operator dashboard security model

Gateway exposes its operator surface through an authenticated HTTPS proxy on a
private network. The application contract is transport-neutral. Tailscale Serve
is the supported adapter; other adapters must pass the same identity, route,
isolation, revocation, and recovery tests before deployment.

Keep account identities, device IDs, hostnames, addresses, certificates,
policies, and recovery details in private operations records. Begin with
[Getting started](GETTING_STARTED.md) and the generic
[remote-ingress contract](REMOTE_INGRESS.md). Adapter instructions live in
[Tailscale ingress](REMOTE_INGRESS_TAILSCALE.md); the
[WireGuard design](REMOTE_INGRESS_WIREGUARD.md) is not an active installation
path.

## Traffic and authority

```text
approved operator device -- authenticated private HTTPS --> trusted proxy
  --> loopback remote listener (identity, Host, Origin and named-route checks)
  --> loopback Gateway (independent private proxy token)
  --> conversations / approved tools / configured runtime connections
```

The private-network product authenticates the connection to the proxy. Gateway
then verifies the exact identity supplied by that trusted proxy. Network
membership, a hostname, or possession of the URL does not authorize access.

Keep the core Gateway and remote listener on loopback. Publish only the proxy's
HTTPS listener. Do not publish SSH, storage protocols, Orchestration control,
runtime endpoints, private subnets, or the core Gateway as a side effect of
remote dashboard access. Disable public exposure, subnet routing, exit-node
behavior, and remote-shell features unless a separate reviewed design requires
them.

The proxy must remove client-supplied identity headers and insert one verified
identity. The remote listener rejects a different identity or Host. Mutations
require the configured HTTPS Origin, same-origin fetch metadata, JSON, and a
route-specific size limit. Only named `/mobile/api/...` operations map to core
routes; the client cannot choose an arbitrary upstream path.

The loopback hop uses a random `REMOTE_PROXY_TOKEN` stored outside the
repository. A browser never receives that token or the core bearer key. A local
process that can read these credentials is already inside the Gateway host trust
boundary; this design does not sandbox a compromised host.

## Operator authority

An approved remote operator is an administrator of the enabled Gateway
surface. Default permissions include conversations, approvals, settings,
runtime controls, workspace operations, agent commands, and file management.
`REMOTE_PERMISSIONS` and `REMOTE_TOOL_SERVERS` can reduce this authority. The
older `MOBILE_*` names remain compatibility fallbacks.

Provider credential enrollment, private-network administration, device pairing
secrets, and ingress-security configuration stay outside model authority. Every
new operation requires a named server-side route and permission. Never replace
the allowlist with an arbitrary reverse proxy.

Recipient devices use a separate identity and credential layer. Operator access
does not grant recipient capabilities, and recipient enrollment does not grant
operator access. See [device roles](DEVICE_ROLES.md) and
[recipient acceptance](RECIPIENT_ACCEPTANCE.md).

## Deployment acceptance

1. Establish a local recovery path before enabling remote ingress.
2. Audit the complete private-network policy. Remove broad allow rules and begin
   with no route to the Gateway host.
3. Enroll the Gateway host and approved operator devices independently. Grant
   only the intended HTTPS path to the operator proxy.
4. Configure `REMOTE_ALLOWED_USER`, `REMOTE_ALLOWED_HOST`,
   `REMOTE_IDENTITY_HEADER`, a new `REMOTE_PROXY_TOKEN`, and the loopback Gateway
   port. Restrict the credential files to the service account.
5. Start the core and remote listener on loopback, then publish only the remote
   listener through the authenticated HTTPS proxy.
6. Prove access for the approved identity and denial for a second identity,
   removed device, wrong Host, wrong Origin, disabled permission, unknown route,
   oversized body, and direct backend request.
7. Confirm local access, runtime connections, storage boundaries, and other
   Gateways remain unchanged. Test proxy disablement and credential rotation.

Adapter-specific commands and policy examples belong in the adapter runbook.
Reserved example values are templates, not a network topology to copy.

## Recovery and limits

If remote behavior is unexpected, remove the private-network grant or proxy
publication first. Leave the data directory intact, inspect policy and service
logs locally, rotate the proxy token if exposure is possible, and validate the
loopback services before republishing.

This is a trusted-operator design, not an operating-system sandbox for a
malicious authenticated user. A compromised approved device can exercise every
permission granted to that operator and read data available through those
routes. Scope provider, OAuth, Git, private-network, recipient, and storage
credentials independently, and test actual revocation rather than assuming a
dashboard toggle invalidates external sessions.
