# Harness and Gateway tool smoke, 2026-12-03

The goal was to check the current tool boundary after the AMD/NVIDIA Orchestration and Benchmarking work. These were tool contract and small live model-turn checks, not a broad model-quality evaluation.

## Contract suites

| Owner | Registered suite | Result |
|---|---|---:|
| Harness | `local_tools` | 29 passed |
| Harness | `rig_search` | 27 passed, 12 subtests passed |
| Harness | `catalog_routing` | 15 passed |
| Gateway | `tool_policy` | 15 passed |

Live Gateway catalog discovery and Harness MCP dispatch also succeeded for `get_rig_status`, `list_workspace_files`, `get_workspace_git_status`, `inspect_github_repo`, and automatic `search_web`. These direct calls used the Pi deployment and a read-only Harness workspace.

## Model-facing turns

Orchestration admitted `gpt-oss:20b` as published `gpu-rig/gpt-oss-20b` on GPU 0, with a served 131,072-token context. Harness `project_agent.py` used its `workspace_read` profile to read the first 12 lines of `docs/ENGINE_ADAPTERS.md`. The model made one tool call and answered with the exact heading `# Harness engine adapters`, with no run error. Receipt: `/home/riguser/llm-harness/results/tool_smoke_20261203/workspace_read.json`.

Two disposable Gateway dashboard conversations in the `tests` history exercised the same model. The first called `get_rig_status` and answered from the returned `guard.loads_admitted=true` value. The second called `search_web`; its first explicit direct DuckDuckGo attempt failed, then an automatic SearXNG search completed and the model returned an official NVIDIA documentation URL. Receipts: `/home/riguser/llm-harness/results/tool_smoke_20261203/gateway_chat.json` and `gateway_search.json`. Both test conversations were deleted.

## Search provider follow-up

The running Gateway virtual environment lacked Harness rig-search's declared optional `ddgs` package. The first direct DuckDuckGo attempt reported `client_unavailable`. Installed the existing `rig-search[duckduckgo]` extra into `/home/riguser/llm-gateway/.venv`. A fresh direct library query then reported `search_failed`; the normal MCP route also had a provider cooldown from the earlier failure. Direct DuckDuckGo remains **unverified**. SearXNG fallback and the Gateway model's recovery did work. Investigate direct egress/backend behavior before treating DuckDuckGo as a healthy deployed provider, and make the optional package installation reproducible in deployment if that provider stays enabled.

A temporary Qwen2.5 Coder 7B dynamic load was unloaded after it did not appear as a published ready route; the published GPT-OSS route was used for the actual turns. GPT-OSS was then unloaded, the ready profile list was empty, and the rig guard was `ok`. No active test model was left on the rig.
