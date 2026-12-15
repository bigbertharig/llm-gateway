# Local-model catalog and evidence display

Gateway owns a small packaged starter catalog and the Models and Benchmarking user
experience. Those tabs remain available in cloud mode and on an empty machine.
Starter entries are discovery hints: they include publisher locations, filenames,
approximate sizes and conservative first-run settings. They do not authorize a
download, register a runtime profile or claim that a model was tested.

Orchestration owns local files, immutable profile registration, hardware fit,
placement, lifecycle and the validated model/evidence snapshot. It may import
optional Benchmarking evidence, resolve local profiles and publish current offers.
Gateway renders that response without importing another repository's Python code.
Gateway does not own `model_catalog.json`, `remote_profiles.json`, their generator
or load-observation history. Model roles are resolved by an Orchestration request.

The Models tab deliberately generates a reviewed operator command instead of
executing arbitrary URLs. One-click installation requires a future
Orchestration-owned operation and starter records pinned to immutable publisher
revisions and expected SHA-256 values. The owner must download to a configured
private model root, verify bytes, register the resulting GGUF and retain a receipt.

Configure the connection in [standalone setup](STANDALONE.md). Import and runtime policy
belong in the [Orchestration control-plane guide](https://github.com/bigbertharig/llm_orchestration/blob/main/docs/CONTROL_PLANE.md).
