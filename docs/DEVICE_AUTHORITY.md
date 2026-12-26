# Recipient authority and handover

The recipient owns the final authority for every local capability. Managers can
request leases and operations only after the local operator establishes a
capability ceiling and a manager-specific grant.

The authority store is independent of Fleet scheduling, Orchestration leases,
operator dashboard permissions, and conversation handoff.

## Grants and leases

A local capability ceiling lists the actions the recipient can expose. A grant
selects a subset for one manager and can expire. Grant administration requires
an in-process local-operator capability that cannot be supplied in a JSON or
model request.

One manager can hold an action lease for a capability at a time. Every acquired
lease increments the capability generation. Pause, revoke, a narrower grant, a
changed local ceiling, expiry, release, and recipient restart remove the active
lease. A later lease receives a higher generation, so delayed operations from
the old controller fail the fencing check.

Releasing one controller never transfers authority automatically. Another
manager must acquire its own lease under its own active grant.

## Operation receipts

Each operation has a caller-supplied identity bound to its controller,
capability, action, lease, generation, and canonical request hash. Repeating the
same operation identity returns the stored receipt without executing it again.
Reusing it for different work fails.

Accepted operations end as `completed`, `failed`, or `uncertain`. A recipient
restart converts any still-accepted operation to `uncertain` and fences the old
lease. The manager must inspect the capability state before deciding what to do
next; the recipient never retries an uncertain action automatically.
