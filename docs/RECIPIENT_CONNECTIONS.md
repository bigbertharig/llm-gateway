# Recipient connections

Gateway recipients use a small connection registry independent of Fleet workers
and Orchestration nodes. Orchestration remains the authority for model runtimes
and hardware. The recipient registry owns only device pairing and connection
availability.

## Pairing

The manager creates a random invitation that expires within fifteen minutes.
The recipient presents that one-time invitation with its
`gateway-device-claim/1` identity over an encrypted connection. Successful
pairing returns a separate high-entropy device credential once. The manager
stores only hashes of pairing codes and credentials.

Pairing binds one Gateway installation identity to one machine identity and
credential generation. A copied installation with a conflicting machine,
credential, or active session fails closed. Rotating an identity credential
requires a new pairing invitation.

## Connection state

An authenticated heartbeat carries a random process-session identity. The
manager derives these states:

| State | Meaning |
|---|---|
| `enrolled` | Paired; no live heartbeat recorded |
| `available` | Authenticated heartbeat is within the configured lifetime |
| `unavailable` | The last heartbeat is stale |
| `revoked` | The manager rejected the device credential |

One live Gateway installation cannot heartbeat from two session identities.
After the old heartbeat expires, a restarted process can reconnect with a new
session identity. Labels can change without changing machine or Gateway
identity.

The initial remote transport sends these calls outbound from the recipient to
an operator-configured HTTPS manager URL over a private network route. The
recipient credential authenticates the application connection independently.
Tailscale is one supported transport; the protocol does not derive authority
from tailnet membership. LAN discovery remains an optional way to find a
manager; it never performs pairing or grants authority.
