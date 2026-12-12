# Multi-node local runtime ownership

Status: active node-routing foundation, 2026-12-10. The current model path has one
`ORCHESTRATION_URL` and one `OrchestrationClient`. Orchestration publishes an
`orchestration-node/1` identity and returns logical `orchestration-runtime-route/1` receipts. Gateway
owns the configured node-to-network-origin mapping and rejects routes from another node authority.
Gateway also has an opt-in SQLite fleet task scheduler, tested with two CPU hosts; see
[Fleet scheduler bringup](FLEET_SCHEDULER_BRINGUP_20261202.md). Multi-node offer selection remains
planned. Apple and a second managed rig are not live.

The coordinated single-node crossover uses `deploy/rollout_runtime_nodes.sh`. It stops Gateway and
Orchestration together, installs one explicit node identity, starts and verifies Orchestration, then
starts Gateway and checks a real tokenizer request through the configured node route. Llama servers
and the runtime tunnel remain independent data-plane processes.

## Boundary

Gateway owns the fleet view. It asks each configured Orchestration node for
model offers, readiness, capacity and health; chooses a node for a request;
maintains the network route to the selected ready endpoint; and handles
cross-node retry and failover. Harness supplies model, settings, task and
session requirements. Normal Harness requests contain no host or card IDs.

Each Orchestration instance owns one machine's physical resources. It
advertises what that machine can run and owns fit, device placement, backend
selection, power policy, admission, leases, launch, guard and recovery. A
controlled Benchmarking experiment may constrain node and card identity
through the manager contract; the node still validates and launches it.

The CPU-worker design is the closest existing analogy: a coordinator sees
multiple worker machines, while each worker reports health and executes its
claimed work. The historical design in DESIGN_NOTES.md calls this the same
coordination shape one level up. The current Gateway has not yet implemented
the multi-rig scheduler described in multi_rig_tests.md, and the Harness
host-control MCP is an operator command tool rather than that scheduler.

## Platform packaging

The Linux GPU rig keeps its CUDA and Vulkan launchers together so one
llama.cpp process can use NVIDIA and AMD cards on that host. An Apple node
uses a native macOS Metal launcher and reports the same offers and load
receipts. Keep the wire contract and shared control behavior compatible
across nodes. A separate macOS runtime package or repository is reasonable
if installation and platform code warrant it; a full copy of the Manager
would duplicate admission and recovery logic.

One model split across hosts is a separate llama.cpp RPC experiment. The
initial multi-node design assigns a whole runtime to one node and can route
different sessions or model replicas to different nodes.

## Next implementation gates

1. Extend the active runtime-node registry from network origins to named Orchestration control
   connections, identity and trust configuration.
2. Add versioned node offers with model/profile, maximum context, available
   slots, estimated load time, health, and an expiry. Gateway compares offers
   without interpreting CUDA, Vulkan, Metal, or card IDs.
3. Persist the selected node with each request/session and preserve the
   request ID on retries. A lost node cannot produce a second accepted result
   after work is reassigned.
4. Exercise two existing Linux nodes before adding the Metal adapter:
   concurrent loads, disconnect/reconnect, stale offers, and owner-scoped
   cancellation. The desktop-worker setup and multi_rig_tests.md provide
   earlier network-failure evidence, not a finished scheduler.
