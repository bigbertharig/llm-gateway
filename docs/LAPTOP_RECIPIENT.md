# Remote laptop recipient acceptance

The laptop recipient connects outbound to a manager Gateway over its private
Tailscale HTTPS front door. It needs no shared LAN, inbound port, model runtime,
cloud account, Orchestration installation, or operator dashboard.

## Manager preparation

A profile-backed manager stores enrollment state under its private data
directory and enables the recipient API automatically. Its remote front door
must include the `device-connect` permission. The ordinary `settings`
permission controls invitation, inventory, and revoke operations; the device
connection uses its independent pairing code and device credential.

Create a short-lived invitation through:

```text
POST /mobile/api/manager/recipients/invitations
{"schema":"gateway-recipient-invitation-request/1","ttl_seconds":300}
```

Transfer the returned pairing ID and one-time secret to the laptop through the
operator's private channel. Do not save the secret in the profile, shell
history, chat transcript, or repository.

## Laptop preparation

Install Gateway in a dedicated virtual environment and run `profile init`.
Edit the generated profile:

```toml
[device]
role = "recipient"
offered_capabilities = ["status"]
identity_file = "device-identity.json"
gateway_instance_id = "gateway_ID_CREATED_BY_PROFILE_INIT"
manager_url = "https://MANAGER_MAGICDNS_NAME/mobile/api"
credential_file = "recipient.credential"
```

Keep the generated instance ID unchanged. Start the first enrollment:

```text
python -m llm_gateway.profile recipient --pairing-id PAIRING_ID
```

Enter the one-time secret at the private prompt. Later starts omit
`--pairing-id`. The process stores an owner-private device credential and sends
authenticated heartbeats without opening a listener.

## Acceptance checks

1. Fleet shows the laptop under **Recipients**, never under workers, rigs, or
   peer Gateways.
2. Its state changes from `enrolled` to `available` after the first heartbeat.
3. Restarting the recipient preserves its machine and Gateway identities and
   reconnects with a fresh process-session identity.
4. Changing the display label does not change either stable identity.
5. Stopping the process makes the heartbeat stale and the state `unavailable`.
6. Revoking the recipient through the manager API rejects its stored credential.
7. A wrong pairing secret, reused invitation, conflicting machine identity,
   simultaneous cloned session, or wrong device credential fails closed.

Shared-LAN mDNS discovery is a separate convenience test. It is not required
for explicit outbound enrollment and never creates trust.
