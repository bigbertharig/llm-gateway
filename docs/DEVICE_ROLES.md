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
Orchestration integration, or model routes. The recipient protocol supplies its
outbound manager connection in the next milestone.

The first capability name is `status`. It represents a bounded health and
version report. New profiles offer no capabilities. A passive laptop fixture
uses:

```toml
[device]
role = "recipient"
offered_capabilities = ["status"]
```

`GET /v1/capabilities` reports the local role and offered capability names to an
already authenticated Gateway client. This increment adds configuration and
advertisement only. The role does not change dashboard, mobile, cloud-model, or
Orchestration permissions.

## Authorization boundary

Device enrollment and peer grants are planned. The recipient registry will bind
a stable installation identity to capability-specific grants with expiry,
revocation, and operation receipts. Discovery, a matching role, and an offered
capability never authorize a request.

Storage access will use the same grant model when NAS integration begins. The
Gateway will record which enrolled device may request a named storage operation;
the storage service will retain its native data-path authorization.
