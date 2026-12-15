# Local model library and benchmark evidence

Gateway's **Models** tab offers five suggestions when a rig library is absent.
**Install** on MiniCPM5 downloads the pinned GGUF to the Gateway host, verifies
the publisher's SHA-256 and size, and activates the model for CPU inference.
Larger suggestions link to their publisher's files for setup in Orchestration.
**Activate** reuses a verified CPU download. Gateway restores the last active
starter when it restarts.

Gateway uses an installed llama-server from PATH or the executable at
GATEWAY_LLAMA_SERVER. With neither configured, supported Windows, Linux and
Apple Silicon hosts get a pinned official llama.cpp runtime on the first
activation. Other platforms can install llama-server separately. Gateway stores
the model files and runtime in its private model-library directory next to its
chat data. Set GATEWAY_MODEL_LIBRARY_ROOT to put the library on another disk.

One starter is active at a time. Gateway runs it on the CPU behind a private
loopback endpoint. Chat and Coding can use the model for text responses. Install
[Harness](https://github.com/bigbertharig/llm-harness) for local coding agents
and tools.

[Orchestration](https://github.com/bigbertharig/llm_orchestration/blob/main/docs/NEW_GPU_RIG.md)
owns managed rig profiles, GPU placement and runtime lifecycle. The **Rig** tab
shows that connection and its controls. Install
[Benchmarking](https://github.com/bigbertharig/benchmarking) to run tests and
publish evidence. The **Benchmarking** tab displays evidence from Orchestration's
validated snapshot. The local starter library is independent of that snapshot.
