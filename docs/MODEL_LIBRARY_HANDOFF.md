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

## Gateway capability update

Benchmarking keeps the evidence, including raw results and comparison methods.
The Gateway update script reads its published model library directly and
creates a small local file for historical capability queries. Orchestration
independently imports the settings it needs and makes live admission decisions.
Gateway's file has no executable profiles, runtime arguments or live slot counts.

Run from the Gateway checkout with Python 3.11 or later.

```sh
python3 tools/sync_model_library.py what-new
python3 tools/sync_model_library.py sync
python3 tools/sync_model_library.py check
python3 tools/sync_model_library.py query --task code_analysis --status qualified
python3 tools/sync_model_library.py query --model qwen4:35b-a3b
```

The source is the sibling Benchmarking checkout's model_library_export.json.
GATEWAY_MODEL_LIBRARY or --source selects a different export file. The default
destination is ~/.local/share/llm-gateway/model_capabilities.json. Use
--destination to choose another file. Only sync writes the snapshot. It locks
updates, verifies the export digest, checks the scenario references and replaces
the file atomically. A failed import leaves the previous snapshot in place.
The digest checks integrity and assumes a trusted publisher. Check returns
exit code 1 for a pending update and 2 for invalid or missing input.

Query reads the Gateway snapshot offline. Python consumers can call
llm_gateway.model_capabilities.query with a snapshot path and optional model,
task and status filters. Each result includes the source fingerprint. Compare
scores only within the same task and comparison group. Model-level scores
use a wildcard profile and zero capacity fields. An incomplete historical
measurement with an unknown profile stays incomplete. A recall result describes
the measured prompt, slot count and context. It cannot prove code-analysis
quality or current availability. Request live placement through Orchestration.
