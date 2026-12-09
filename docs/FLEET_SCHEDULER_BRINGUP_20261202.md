# Gateway fleet scheduler bringup

Status: 2026-12-02. The opt-in Gateway task queue is implemented and tested on
CPU workers 11 and 12. Normal model inference still uses the existing single
Orchestration client. This is the reusable cross-machine scheduling layer; the
model-offer and per-node inference adapters are the next integration step.

Set `GATEWAY_FLEET_DB` to a writable SQLite path to enable `/v1/fleet`.
Leave it unset to preserve the current Gateway deployment. Gateway's existing
bearer API-key middleware protects the API on non-loopback binds. For the live
test, Gateway bound only to Pi loopback and workers reached it through SSH
reverse tunnels. No worker service or model runtime was installed on those
hosts.

## Ownership and contract

Gateway owns node liveness, capability matching, job placement, claim leases,
retries, and first-result acceptance. A node advertises workload kinds and
slots. The node owns its local execution; the Gateway queue never names GPU
cards or selects CUDA, Vulkan, or Metal. Model-serving Orchestration nodes will
advertise model offers through an adapter and retain all on-machine placement.

- `POST /v1/fleet/nodes/{id}/heartbeat`: `{"kinds":["digest"],"slots":1,"telemetry":{...}}`
- `GET /v1/fleet/nodes`: observed capacity, latest telemetry, and per-work-class rates.
- `POST /v1/fleet/jobs`: `{"id":"stable-id","kind":"digest","payload":{...}}`
- `POST /v1/fleet/nodes/{id}/claim`: returns a job with a fresh claim ID, or null.
- `POST /v1/fleet/nodes/{id}/renew`: `{"id":"stable-id","claim":"..."}`
- `POST /v1/fleet/nodes/{id}/complete`: adds `"result":{...}` to that body.
- `GET /v1/fleet/jobs/{id}`: current assignment, state, and accepted result.

Submit is idempotent for an identical job ID and payload. A changed payload
with the same ID is refused. SQLite transactions serialize placement and
claims. A stale node or expired claim can be reassigned at most three times.
Only the current unexpired claim can complete a job; late results are rejected.
The test worker computes a SHA-256 digest as a bounded, deterministic CPU
workload. It is a protocol probe, not a production research task executor.

CPU workers use the same observed-state boundary as GPU Orchestration. A
versioned `cpu-worker-telemetry/1` snapshot reports CPU/load and memory state;
job completion may attach a `cpu-worker-telemetry-interval/1`. Gateway stores
the latest node observation separately from leases and derives historical
source-byte throughput per work kind. `tools/diagnose_cpu_fleet.py` concurrently
asks every configured worker for identity, supported kinds, resources, and
safe/balanced/saturate capacity before admission.

Analyzer dispatch also supports `--slot-policy adaptive` with an explicit
`--resource-class` of `cpu`, `memory`, `io`, or `unknown`. CPU work begins from
the worker's saturation offer; memory work applies a per-slot memory estimate
and reserve; unknown and I/O work begin balanced. When a node has at least two
samples at two or more admitted slot counts, Gateway selects the best measured
aggregate source-byte curve instead. `--run-id` gives repeated calibration runs
distinct idempotency keys while retaining one persistent telemetry database.

## Evidence

On 2026-12-08, worker 11 processed the same 14 language-fact shards with one
and two admitted slots in a persistent fleet database. Gateway measured
estimated aggregate rates of 160,434 and 289,498 source bytes/s respectively.
An `adaptive` run selected two slots with reason `historical_curve`; all three
runs produced the same 18,504 facts and byte-identical merged JSON. The curve
is workload- and node-specific evidence, not a permanent Orange Pi constant.

`tests/test_fleet.py` covers two-node placement, durable state after a
scheduler restart, idempotent submit, stale node reassignment, and rejection of
late/foreign results. Gateway's fleet, Orchestration-client, and Gateway tests:
35 passed.

Live Pi Gateway loopback test through SSH reverse tunnels:

| Worker | Job | Result |
| --- | --- | --- |
| 10.0.0.11 (`worker-11`) | `cpu-test-1` | completed |
| 10.0.0.12 (`worker-12`) | `cpu-test-2`, `cpu-test-3` | completed |

The first worker-12 probe received no job because a completed worker won the
next tie. This revealed a placement fairness defect; the scheduler now prefers
the node with fewer completed jobs when current utilization ties, and a
regression test covers it. The temporary server was not a deployment. Its unrelated dashboard
auto-continuation loop logged a permission error while trying to create the
root-owned default chat directory. All fleet requests completed; future
temporary servers should set `CHAT_DATA_ROOT` inside their private test
directory. The disposable server and SQLite test directory were removed.

## Next integration

1. Define versioned model offers from each Orchestration node: model/profile,
   context, slots, health, load estimate, and expiry.
2. Add a Gateway adapter that selects an Orchestration node using those offers,
   records the selected node with each request/session, and forwards to that
   node's ready endpoint. Maintain the existing single-node path during rollout.
3. Run two managed Orchestration instances, then exercise node loss,
   reconnect, stale offers, concurrent sessions, and owner-scoped release.
   The CPU probe verifies the scheduler's network and claim behavior; it does
   not validate model loading or cross-node chat routing.
