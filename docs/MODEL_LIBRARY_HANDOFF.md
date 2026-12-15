# Local model library and benchmark evidence

[Orchestration](https://github.com/bigbertharig/llm_orchestration/blob/main/docs/NEW_GPU_RIG.md)
owns local models, storage, placement and runtime lifecycle. Register model
profiles on the inference host using the
[Orchestration model workflow](https://github.com/bigbertharig/llm_orchestration/blob/main/docs/STANDALONE.md).
Then [connect the controller](GETTING_STARTED.md#connect-local-models).
Gateway displays its catalog in **Models** and offers its chat profiles in
**Chat** and **Coding**.

[Benchmarking](https://github.com/bigbertharig/benchmarking) runs evaluations and
publishes evidence. Gateway's **Benchmarking** tab displays the evidence that
Orchestration imports. Local chat history and previously downloaded model
files are preserved during an upgrade.
