# Gateway device roles

Gateway separates a device's operating role from its permissions. A role declares
the permitted direction of a future device relationship. A peer receives no authority
until the recipient records an explicit capability grant for that peer.

## Active configuration

Portable profiles support three device roles:

| Role | Declared relationship direction |
|---|---|
| `manager` | Requests capabilities from enrolled recipients |
| `recipient` | Offers explicitly configured local capabilities |
| `hybrid` | Requests and offers capabilities independently |

Existing profiles load as `manager`. New profiles declare that default
explicitly. A manager cannot offer capabilities; use `hybrid` when one Gateway
needs both directions.

`profile dashboard` and `profile mobile` require `manager` or `hybrid`.
`profile recipient` requires `recipient` or `hybrid` and starts a lightweight
outbound-only process. It does not start Uvicorn, an operator dashboard,
Orchestration integration, or model routes.

The first capability name is `status`. It represents a bounded health and
version report. New profiles offer no capabilities. A passive recipient fixture
uses:

```toml
[device]
role = "recipient"
offered_capabilities = ["status"]
identity_file = "device-identity.json"
gateway_instance_id = "gateway_ID_CREATED_BY_PROFILE_INIT"
manager_url = "https://manager.example.invalid/mobile/api"
credential_file = "recipient.credential"
```

`profile init` creates the stable identity and writes the installation ID into
the profile. Keep that generated value. Configure the manager API URL, role and
offered capabilities, then start initial enrollment with:

```text
python -m llm_gateway.profile recipient --pairing-id PAIRING_ID
```

The command prompts privately for the one-time pairing secret. A successful
enrollment stores a manager-issued device credential in `credential_file` and
starts authenticated heartbeats. Later starts omit `--pairing-id`. The process
reconnects after transient manager failures with the same session identity and
never opens an inbound listener.

`GET /v1/capabilities` reports the local role and offered capability names to an
already authenticated Gateway client. An enrolled recipient sends authenticated
heartbeats, and Fleet reports it separately from Gateway peers, rigs, and CPU
workers. The role does not change dashboard, mobile, cloud-model, or
Orchestration permissions.

## Authorization boundary

Device enrollment binds a stable installation identity to a one-time pairing
invitation and a separate device credential. The manager stores only credential
hashes. Its inventory distinguishes enrolled, available, unavailable, and
revoked recipients. Discovery, a matching role, and an offered capability never
authorize an operation.

The authority store records recipient-owned capability ceilings, manager grants,
expiring leases, fencing generations, and operation receipts. This milestone
does not expose grant administration or real capability execution over the
network. Those remain local until an individual capability receives its reviewed
adapter and operator interface.

Storage access will use the same grant model when NAS integration begins. The
Gateway will record which enrolled device may request a named storage operation;
the storage service will retain its native data-path authorization.
