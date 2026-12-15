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

## Fleet dashboard setup

Start with one Gateway per isolated network. Set up each GPU rig with
[Orchestration](https://github.com/bigbertharig/llm_orchestration/blob/main/docs/NEW_GPU_RIG.md).
A Gateway's integrated profile connects to its primary rig controller. The
Fleet tab discovers Orchestration controllers and CPU observers on the local
network through DNS-SD (IPv4 mDNS). Each discovered rig appears as a
monitoring device. Configure a controller explicitly when Gateway needs
workload controls or when multicast cannot cross the network.
Windows networks with a Public firewall profile may block incoming mDNS.
On a trusted network, an administrator can allow UDP 5353 for the Gateway
process on that interface. Known Gateways can still be listed explicitly.

Set GATEWAY_FLEET_TOPOLOGY to a local JSON file and restart Gateway. Keep the
controller token files readable only by the Gateway service account. The
controller key must match the identity returned by Orchestration. Omit the
primary controller from this file.

```json
{
  "schema": "gateway-fleet-topology/1",
  "controllers": {
    "second-rig": {"url": "https://second-rig.example", "token_file": "second-rig.token"}
  },
  "peers": {
    "Desktop Gateway": "https://desktop-gateway.example/mobile"
  }
}
```

The controllers section adds monitoring. Load and reservation controls continue
to use the primary Orchestration controller. A peer entry is a bookmark to a
separately authenticated Gateway. Each Gateway keeps its own Settings, provider
accounts, workspace allowlist and conversations. Choose the Gateway URL whose
accounts and workspaces you want to use.

### CPU image monitoring and swarms

Start with an existing Linux installation, or flash a
[stock Armbian image for Orange Pi Prime](https://www.armbian.com/orange-pi-prime/)
and complete its first boot. Gateway supplies the observer in
[`tools/fleet_cpu_probe.py`](../tools/fleet_cpu_probe.py). The base operating
system comes from Armbian. Gateway also includes an optional
[Orange Pi Prime image builder](../tools/build_orange_image.py) and its
[systemd files](../tools/orange_image). The builder pins a specific Armbian
release and requires your site's configuration and controller public key.
Build the customized image for your own site. There is currently no
prebuilt Gateway worker image release.

On an existing Debian or Armbian worker, install `python3-zeroconf`, copy
`tools/fleet_cpu_probe.py` from Gateway, and run
`python3 fleet_cpu_probe.py --observe`. A newly built worker image starts its
observer at boot. The Gateway can receive these announcements on any shared
multicast-enabled network. Enable `GATEWAY_FLEET_DB` to save swarm membership.

For a routed network, give the worker a trusted SSH reverse tunnel from a
loopback port on the worker to the Gateway listener. Run the observer with
that tunnel port to register explicitly:

```bash
python3 fleet_cpu_probe.py --observe --gateway http://127.0.0.1:18082
```

The worker uses its hostname as its node ID. Pass `--node` for a stable name
if the hostname changes. On a built image, set `GATEWAY_TUNNEL_URL` in
`/etc/bertha-fleet-observer.conf` and restart `bertha-fleet-observer.service`
to use a tunnel. On existing workers you can install the same systemd unit
to make discovery survive reboot.

The observer reports liveness and available thermal readings and does not
accept tasks. In Fleet, select checked-in workers, name the group, and choose
**Create swarm**. Expand the swarm to see individual members. Swarms are
monitoring groups, and dissolving a swarm leaves its workers enrolled.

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

## December 13 Orange Pi throughput and claim recovery

The analyzer CLI now refills individual slots when they finish. It closes its
worker SSH sessions concurrently and reaps each process on exit. The Gateway
fleet, analyzer runner, and Gateway smoke suite passed 41 tests.

A pinned 14-shard, 1,306,849-byte language-fact fixture produced 18,504 facts
and the same merged SHA-256 as the serial Orange Pi control in every timed run.
Across three passes per case, final dispatch medians at two slots per board were
7.83 s on one board, 5.28 s on two, 4.12 s on four, and 3.82 s on seven. One
board with one slot took 10.88 s. These are controller wall times before merge.
The seven-board median with sequential SSH shutdown was 6.97 s. A separate
profile put seven-board shutdown at 3.64 s before and 0.43 s after the change.
These are brief runs. One worker reached 92.9 °C and reported active thermal
cooling. The eighth configured worker was unreachable.

A two-board run interrupted worker 11's transport after it wrote a shard and
before completion. The scheduler accepted all 14 shards across 15 attempts.
Worker 12 completed the replacement claim, and the stale claim returned 409.
The merged file matched the serial control. The operator evidence contains the
pinned inputs, command exits, board samples, and SQLite claim records.


## Larger workload follow-up

Memory-sensitive adaptive admission now applies the current memory ceiling to
historical performance curves as well as the initial slot recommendation. A
regression covers the case where an ineligible four-slot curve outranks both
eligible curves. The fleet, analyzer runner, and Gateway tests passed 42 cases.

The December 13 pilot used the Codex snapshot at revision
`7389eebf45df47895b386334bc1c5b9809eb9605` with 56 shards and 79,451,891
source bytes. Four boards at one slot each dispatched in 47.34 s. The merged
346,796 facts matched a fresh Pi 5 serial control byte for byte. The same
snapshot has a verified 28-shard layout for controlled comparison.

The detached 28- and 56-shard campaign finished on December 13. It verified 42
full trials against the serial hash with 7 active thermal or telemetry guard stops.
Controller exit status was 0. The operator evidence records sustained wall
throughput, guard stops, and board-level samples. Live adaptive calibration
stayed pending because no homogeneous two-slot phase completed a batch.

The fixed policy also accepts repeatable `--node-slots NODE_ID=COUNT`
overrides for declared workers. The default `--slots-per-node` still applies to
each worker without an override. Tests cover mixed slot counts and rejection of
unknown nodes, duplicate overrides, and combinations with non-fixed admission.
The Gateway, fleet, and analyzer runner suite passed 50 tests with this option.

The overnight follow-up verified 93 language-fact batches across the pilot,
matrix, mixed-slot control, paced windows, and staged-source comparison. In
15-minute paced windows with seven one-slot boards, the 28- and 56-shard
layouts sustained 1.72 and 1.67 source MB/s including cooldown and merge.
Worker 15 reported intermittent negative CPU readings during the paced and
staging follow-ups. This limits its thermal record, and subsequent tests
excluded it. Both mixed-slot windows stopped on worker 16's thermal guard
before completing a batch.

A matched three-board staging block reduced median dispatch from 56.86 s
with shared reads to 48.41 s with worker-local ext4 reads. Initial transfers and
verification took 52.67 s across the three boards. A thermal stop cut the
second block short, leaving two verified trials per condition.

The independent index workload verified six corpora against the exact serial
SQLite and semantic digests. The Pi 5 indexed 3,947 paths in 2.32 s. Median
dispatch was 10.37 s on three boards and 7.67 s on six, followed by about
1.27 s of merge. The wall times favor the Pi 5 for single-request latency on
this fixture.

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

## Optional worker temperature check before dispatch

Pass `--max-start-temp-c 65` to `tools/run_analyzer_swarm.py` to sample each
declared host over SSH before slot selection. The runner uses the hottest
Linux `cpu-thermal` zone. A missing, negative, malformed, timed-out or
over-limit reading excludes the worker. The summary records the limit and
per-node `temperature_checks`. If every candidate fails, stderr includes the
checks and the run stops before scheduler creation. A run using historical
telemetry restricts new placements to admitted workers while preserving
existing leases. Use a private database per independent dispatch.

This option checks startup only. Sustained experiments need continuous
monitoring, a cooldown policy and interruption handling. Keep a worker with
intermittent faulty readings out of the candidate list until requalified.
Omitting the option skips the probe.

December 13 verification passed 53 tests. A two-board hardware check rejected
both candidates at an intentionally low 1 °C ceiling and completed 14 shards
in 14 attempts at 65 °C. The 18,504-fact output matched the serial SHA-256.

### Resume with a different set of admitted workers

On resubmission with a placement filter, Gateway validates the job kind and payload before moving an unclaimed assignment off an excluded node. It queues that job if eligible slots are full. A running claim keeps its token. Unrelated assignments stay in place. Use a dedicated database per campaign and check live claims before resuming. Startup admission does not monitor temperature after dispatch begins.

### Live controller restart, 2026-12-13

Gateway `52230d6` passed a guarded 14-shard language-facts restart. A private test runner exited with status 73 after the first completion on worker 12, leaving one assigned shard and twelve queued. Restarting the ordinary CLI on worker 17 with the same database, manifest and output paths, one slot and `--max-start-temp-c 65` completed all remaining work. The first receipt survived. All 14 jobs took one attempt each. The merged 18,504 facts matched serial SHA-256 `81d6bf277aeead746f3df2c5128968c35dbb1f39a77bd1adc0c9e8ca8a9867e7`.

The harness explicitly changed the worker list between claims. It did not exercise loss of an active lease or trigger a real thermal exclusion. No board or service restart was required. The Pi holds the harness, state snapshots, controller timings and sensor traces in `~/benchmarking/results/local/20261213/project/results/fleet/20261213-live-resume/`. Use controller time for cross-board comparisons because worker wall clocks differ.

### Opt-in temperature checks during dispatch

Use `--max-start-temp-c 65 --max-run-temp-c 80` with one slot per worker and an isolated run database. The second threshold must exceed the first. A worker excluded at startup stays out for that invocation. Runtime checks are independent of slot discovery.

A separate pool probes admitted hosts every three seconds. Freshness uses the controller's monotonic probe start time. Missing, failed, negative, nonfinite, over-limit or eight-second-old readings block new work. The scheduler releases this manifest's unclaimed assignments for redistribution. Running jobs finish under their existing leases. Two consecutive fresh samples at or below the startup limit restore eligibility. If every remaining worker is blocked and no shard is running, dispatch waits at most 60 seconds for recovery before failing with resumable database state.

Transitions go to stderr. The successful JSON summary includes per-node probe counts and transitions under `thermal_guard`. Keep the independent campaign monitor and hard thermal stop active. This feature gates assignments and cannot interrupt an already running long task. Disabling the runtime option preserves startup-only behavior.

### Surviving leases and cancellation

After an unexpected controller exit, reuse its manifest, database, run ID and output paths. Pass `--resume-wait-seconds 90` to allow an idle runner to wait up to 90 seconds per idle period for old claims to finish or expire. The default is zero. Allow for the original timeout plus 30 seconds when choosing the budget. The summary reports cumulative idle sleep. A timeout preserves valid old claims and emits no new accepted manifest.

The runner restricts claims and reconciliation to its manifest's job IDs. A late result rejected with HTTP 409 cannot overwrite a cancelled or reassigned job. A cancelled shard makes the batch incomplete even if the rest finish. Continue using dedicated databases, as node capacity and heartbeats are shared within a database.

### Matched cohorts and sensor overhead

For matched scaling tests, add `--require-all-nodes` to abort before assignment on partial temperature or capability admission. This checks the starting set. A board may still drain during dispatch. Preserve actual participants and completed shard counts separately from requested nodes.

Read the named CPU zones using a fixed shell loop over sysfs. Validate every reading on the controller and use the maximum. This avoids repeatedly starting a Python interpreter on the monitored board. SSH setup still has a cost. Keep independent thermal traces when measuring the effect.

### Cooperating runner reservations on the Pi

Use `--reserve-workers` with the actual board hostname as each node ID. Before admission the runner locks every declared name on the Pi's shared ext4 volume under `.gateway-worker-reservations`, verifies the remote hostname over SSH and rejects duplicate host arguments. The whole requested set stays reserved through cleanup. Conflicts fail immediately and release partially acquired locks. Empty lock files remain so all contenders lock the same inode. The kernel releases ownership on process exit.

This opt-in agreement is limited to runners sharing the same lock directory and filesystem semantics. It cannot exclude an unrelated process or fence an orphaned remote worker. Check active workers and leases before recovery. Hostname checks help catch misrouting and depend on the existing SSH trust configuration.

### Reuse SSH connections without changing system configuration

On Linux, `--reuse-ssh` opens a private OpenSSH control socket per host for a single runner invocation. For multiple consecutive invocations keep one Python context open on the controller and pass the directory to each child in turn. Include every worker host and keep each batch's normal health checks.

```python
import subprocess
from llm_gateway.fleet_ssh import worker_connections

with worker_connections(hosts) as directory:
    for argv in batch_commands:
        subprocess.run([*argv, "--ssh-control-dir", str(directory)], check=True)
```

Use the same local account and SSH host arguments throughout. The control directory must be owner-only. The two options are mutually exclusive. A missing pooled connection fails closed. Defaults still use ordinary SSH. Each invocation still launches fresh analyzer processes and must acquire its own reservations. The context closes its own foreground masters on exit. The SSH agent, host configuration and Pi services remain unchanged.

### Sampling short jobs

The default three-second runtime interval can yield only one sample per board on a short batch. With a private or shared SSH pool, add `--temp-poll-seconds 1` for more frequent readings. Valid intervals are 0.5 through 3 seconds. The runner reports the requested interval, fresh sample peaks, probe counts and transitions. This remains a sampled admission policy. It can miss spikes between readings, during setup or during shutdown. Retain the independent monitor.

### Inventory and validation on December 13

For matched runs, add `--check-hostnames --expect-link-mbps 1000 --require-all-nodes` to `tools/diagnose_cpu_fleet.py`. Read the JSON even on exit 1. Hostname and link checks report per-node warnings. The all-nodes option flags incomplete discovery. Link checks use the fastest positive reported speed and do not prove route selection or physical topology. The live check correctly flagged workers 12 and 14 at 100 Mb/s and worker 10 as unreachable. Both lower-rate boards still contributed verified CPU work. Worker 15 remains excluded pending independent sensor validation.

On six healthy candidates with open SSH connections the 14-shard guarded median including merge was 3.62 s versus 10.13 s on one board and about 1.12 s for the controller's local serial control. For 56 shards, 6,374 files and 79,451,891 source bytes, 15 verified batches ran in 944.317 s including cooldown and validation. All 840 first-attempt shard claims and artifact digests matched. Median dispatch plus merge took 49.72 s. With one-second sampling, 322 drains and 280 reentries, throughput was 1.26 MB/s across the phase. The independent monitor peaked at 88.54 °C. Keep one slot per board. Avoid inferring an eight-board rate.

The authoritative brief and receipts are on the Pi under `~/llm-gateway/docs/CPU_FLEET.md` and `~/benchmarking/results/local/20261213/project/results/fleet/20261213-{warm,full,sustained,transfer}`. No service or board restart was required.

### Preserve the first thermal violation

The 28-shard follow-up completed all work but failed thermal validation. The first independent reading on worker 17 before batch 14 was 90.568 °C. A newer, cooler sample replaced it before the old preflight checked the latest reading. The command exit code alone cannot certify thermal compliance.

Use `llm_gateway.fleet_monitor.TraceGuard` in the independent sensor reader. Record every line, including invalid samples, before publishing the latest value. Keep the same guard and stream alive across cooldowns, batches, merge and cleanup. Fail on any nonempty status failure and never reset a tripped guard in place. This is separate from the runner's recoverable 80 °C admission limit. Replaying 186 individual traces against their monotonic timestamps caught the exact first-sample violation. The Pi campaign harness is in `~/benchmarking/results/local/20261213/project/results/fleet/20261213-continuous/`.

### Matched sustained results with continuous monitoring

Use 28 shards as the starting layout for the 6,374-file language-facts fixture on workers 11, 12, 13, 14, 16 and 17, one slot each. The two phases used identical code at `6295eaf`, except for the shard count passed to the harness. Both used shared SSH, hostname verification, reservations, strict startup at 65 °C, one-second runtime polling, 80 °C drain, two cool readings for reentry and an independent 90 °C stop.

| Shards | Verified batches | First-attempt claims | Phase seconds | Source MB/s | Median dispatch plus merge | Trace peak |
|---|---:|---:|---:|---:|---:|---:|
| 28 | 17 | 476 | 921.321 | 1.466 | 47.49 s | 86.648 °C |
| 56 | 16 | 896 | 941.739 | 1.350 | 51.04 s | 87.374 °C |

Each merged result matched the 346,796-fact serial reference. The 22,285 independent readings had no recorded gap above 0.506 seconds. Phase throughput includes cooldown and verification. The 28-shard phase ran first and achieved 8.6% higher throughput. This is one comparison on one workload. Repeat in reverse order before applying it to other workloads. Physical switch mapping, energy, eight-board throughput and pod-wide fencing remain unverified.

See `~/benchmarking/results/local/20261213/project/results/fleet/20261213-continuous/comparison.json` and the adjacent `20261213-continuous-56` report on the Pi. Retain the invalidated `20261213-sustained-28` thermal audit separately.

### Worker software audit and spare cards

Run `tools/audit_cpu_workers.py` from the controller with `PYTHONPATH=src`, one `--node worker-N=address` per enrolled board and `--out` pointing to a private JSON receipt. It compares against the first responding node in lexical order. Exit 1 indicates a failed probe, differences, missing shared configuration, failed services, mismatched hostnames or duplicated identities. Matching workers can still share an undesirable configuration. The report compares selected software and service fields only.

The December 13 post-cycle cohort of workers 11–17 matched all 305 package versions and 33 enabled units on Armbian Community 26.2.0-trunk.385. Machine IDs and host fingerprints differed as expected. Worker 10 remains excluded pending independent host-key confirmation. The controller's `~/benchmarking/results/local/20261213/campaigns/worker-image/` holds an unmodified signed Debian 13 Minimal Orange Pi Prime image and a separate console setup script. Version 26.11.0-trunk.137 has a newer kernel. Validate it on a spare card before changing any existing installation. See the controller's `~/benchmarking/results/local/20261213/project/results/fleet/20261213-worker-image/README.md` for the audit and the setup guide.
