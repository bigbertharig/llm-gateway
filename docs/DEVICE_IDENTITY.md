# Gateway device identity

Gateway owns stable identities for machines, Gateway installations, and
capability instances. Network addresses, hostnames, display labels, groups, and
service-specific identifiers remain metadata.

## Local directory

`gateway-device-directory/1` describes one physical or virtual machine. The
owner-private JSON document contains:

- one random machine identity;
- one or more Gateway installation identities;
- an independent public credential identity and generation for each Gateway;
- registered capability-instance identities;
- renamable labels and non-authoritative groups;
- explicit bindings to Fleet, Orchestration, or other service identifiers.

Multiple Gateway profiles on one machine share the machine identity while
retaining separate installation and credential identities. A native capability
such as a future storage connector can belong to the machine without pretending
to be hosted by a Gateway process.

Bindings preserve ownership boundaries. An Orchestration node ID remains an
Orchestration identity after it is associated with a Gateway machine. The same
external identity cannot be rebound to a different local target.

## Persistence and clone handling

Directory writes use an advisory process lock, an owner-private temporary file,
`fsync`, and atomic replacement. Unknown fields, malformed identifiers,
duplicate groups, conflicting bindings, and broadly readable POSIX files fail
closed.

Each Gateway identity publishes a credential identity and monotonically
increasing credential generation. Credential rotation makes an older copied
directory detectable as stale. The enrollment protocol must separately prove
possession of the current private credential and reject simultaneous sessions;
the public identity document alone cannot distinguish an exact live clone.
