# Routing and platform portability

**Owner** `llm-gateway`. Historical evidence paths below are relative to `~/benchmarking/results/local/20261213/` on the Pi. For new runs use a new dated folder under `~/benchmarking/results/local/` after verifying the external drive is mounted.

## Project 2 ? Current decision

Cloud-parent delegation worked on one published 27B profile through Harness
MCP. Both code fixes in the first live run were correct, but a successful
transport receipt also contained a contradictory log answer. The follow-up
returned a valid JSON configuration and Python expression. Check requested
content independently of route success. The Qwen4 comparison ran on a
benchmark endpoint. Do not advertise it as a qualified live child.

Gateway imported Harness's optional tool-free `result_format` in private revision.
[Harness owns validation](https://github.com/bigbertharig/llm-harness/blob/main/docs/HARNESS_FRAMEWORK.md).
[Benchmarking owns the comparisons](https://github.com/bigbertharig/benchmarking/tree/master/results/runtime_experiments/worker_contract_20261213).
Keep routing defaults unchanged. Select only eligible offers. An incompatible
rig mode is a capacity conflict and must not trigger forced eviction.

Next use two simulated control connections offering the same model. Expire
one offer during a request, replace an instance on the same port and verify
affinity, cancellation, retry ownership and one final receipt. Repeat on
the second physical node after identity and preflight checks.

## Baseline and boundaries

Gateway owns trusted origins, fleet selection, retry, affinity and user-visible status. Orchestration owns the admitted resources and runtime on each machine. Harness sends task, capability, model and session intent. The fleet scheduler dispatches independent CPU jobs via [the CPU fleet](CPU_FLEET.md). The cooperative appliance (`benchmarking/docs/INFERENCE_RESEARCH.md`) is a separate research exception. Ordinary sessions select a whole node.

The October Windows/WSL and Linux comparison passed six custom tests on each with 18/18 GPU samples. Intermittent desktop request loss was recorded. Those tests predate the November 25 control extraction. The December Pi snapshot at Gateway private revision and Orchestration private revision already has explicit identity and trusted logical routes. Gateway still had one active control connection at that snapshot. Inspect current changes before implementation.

| Existing Pi test file | Passed | Exit | Time |
|---|---:|---:|---:|
| Gateway tests/test_runtime_nodes.py | 6 | 0 | 0.02 s |
| Orchestration tests/control/test_node_contract.py | 9 | 0 | 0.04 s |

From each owning repo use its .venv/bin/python -B -m pytest -q -p no:cacheprovider and the listed path. Read Gateway docs/MULTI_NODE_RUNTIME_OWNERSHIP.md and tests/test_runtime_node_rollout.py, Orchestration docs/NODE_ARCHITECTURE.md and docs/PORTABILITY.md. Keep the existing single-node path covered.

## Experiments in dependency order

| ID | Exercise | Accept when |
|---|---|---|
| N1 | Configure two authenticated orchestration-control/1 clients and distinct orchestration-node/1 IDs. Feed identical model offers and a spoofed route. | Identity and origin are bound by Gateway configuration. Reject duplicate IDs, unknown authorities and injected URLs. Resolve orchestration-runtime-route/1 through the right origin. |
| N2 | Version offers with profile, capabilities, context, slots, readiness, load estimate, expiry and health. Simulate clock advance, saturation and stale offers. | Select only fresh compatible capacity. Expired offers refuse new requests. No physical card IDs enter Gateway scheduling. |
| N3 | Save request ID, node, model instance, chat binding and owner. Offer the same model from two nodes. Verify affinity across competing offers. Restart Gateway and interrupt a response after acceptance. | Reconnect to the same authority. Reconcile exactly one completion for a completed request even after a lost reply. A lost node never proves work stopped. Failover requires explicit restore or conversation replay. |
| N4 | Run two real Linux endpoints with overlapping names. Load, chat, cancel, unload and disconnect one network path. | Both make independent progress. Cancel and release affect only the owner. Reconnect reconciles uncertain work, stale releases fail and the second node remains usable. |
| N5 | Exercise CPU-only Linux, then inventory the CPU-heavy server. | No GPU dependency for CPU mode. RAM overcommit refuses cleanly. Verify any accelerator before claiming its type. Compare CPU, partial and resident placement where supported. |
| N6 | Inventory Mac minis early. Run a small native llama-server with a local adapter after N4. | Report Intel or Apple Silicon, CPU baseline, supported Metal path, pressure and unload. Count physical unified memory once with OS reserve. |
| N7 | Android after contract stability. Separate ordinary client, local runtime and explicitly enabled remote worker. | Verify local SDK/JNI lifecycle, private authentication, user stop, storage, battery, heat, process suspension and recovery. CPU first, then Vulkan if supported. |

Keep a common control contract and platform adapters in Orchestration. Separate packaging only where build systems warrant it. Preserve Linux mixed CUDA/Vulkan placement within one host. Record unsupported capabilities explicitly. Before a live rollout reproduce the single-node tokenizer route, rollback and reconnect with a disposable configuration.

Save redacted configuration, versions, offer snapshots, event ordering, accepted result IDs, recovery times and per-node cleanup. Coordinate Gateway provisioning with [desktop access](DESKTOP_ACCESS.md). Compare GPUStack, LocalAI and localhost.ai for routing, and Termux or PocketLLM for Android feasibility after checking versions and licenses. Architecture (`project/sources/01_ARCHITECTURE_DIRECTION.md`) / Platforms (`project/sources/03_MULTI_NODE_AND_PLATFORM_PORTABILITY.md`) / References (`project/sources/07_EXTERNAL_PROJECT_REFERENCES.md`).

## Follow-up on December 13

HTTP and depth results (`campaigns/20261213-depth/README.md`) and live rig discovery (`campaigns/20261213-discovery/README.md`). The direct server handled concurrent requests and cancellation. Test node affinity, duplicate completion and recovery through authenticated Gateway sessions. A memory fit never grants a lease.
