# Standalone Gateway

For an independent installation begin with [Getting started](GETTING_STARTED.md)
and use [a local user profile](DESKTOP_ACCESS.md). `cloud` mode provides the
standalone cloud workspace. `integrated` mode can be local-model-only when no
cloud account is configured, or combined local and cloud when accounts are
configured.
The `deploy/pi-*` service units and rollout scripts describe one reference deployment
with site-specific account, storage and networking assumptions. Keep those
out of a fresh install. For managed routing set a unique local node ID and
explicit trusted origins. [The example](../deploy/site.environment.example)
uses a reserved placeholder. No automatic LAN trust or enrollment is required.


Set `GATEWAY_MODE=cloud` to serve dashboard, saved conversations, cloud accounts and configured
provider connectors with no local runtime profiles, Rig Manager, SSH target or model-library
requirement. Runtime routes explicitly report unavailable. `/v1/capabilities` reports the mode.
The same bearer-key middleware protects these routes; a non-loopback bind still requires keys.
Install and run using the normal package entry point and configure accounts through Cloud.

Optional tools come from an installed Harness package or explicit per-server script settings.
`HARNESS_TOOLS_DIR` is an explicit compatibility setting; there is no automatic sibling checkout
lookup for the reusable installed tools. An absent optional package removes that tool capability.
Install Harness with `python -m pip install /path/to/llm_harness.whl` in the Gateway interpreter
when using these in-process launch descriptors. Provider-native Codex/Claude Code sessions retain
their native session semantics and use independently callable MCP tools.

## Optional Harness run connection

Configure `HARNESS_SERVICE_URL` and `HARNESS_SERVICE_TOKEN`. Authenticated callers can use
`/v1/harness/runs` and its status/events/input/cancel/resume paths. Gateway transports the
`harness-control/1` envelope; Harness owns tool grants, engine execution and private journals.
A failed transport reports an uncertain result: reconcile by the original request ID before
submitting again. Unknown versions, event gaps and duplicated reconnect events have explicit
consumer checks. The connection is not required for cloud dashboard conversations.

To put local Coding turns through the owned Harness, set
`GATEWAY_LOCAL_CODING_ENGINE=harness` as well as the service URL/token. Gateway first asks
Orchestration to prepare the dropdown's selected model, then submits that ready route,
its reported model identity and the selected Coding workspace as one Harness run.
Harness validates the route against Gateway's ready roster and the workspace against
its own allowlist. The request ID and run ID are saved with the Gateway turn for reconciliation after an interruption. Gateway's
cloud provider sessions and default local chat/coding path remain independent of this
optional connection. The service must enable `workspace_coding`; a missing grant
refuses the run rather than falling back after work may have started.

`POST /v1/operations/restart` implements `gateway-reset/1` with `request_id`, `conversation_id`,
`confirmation` and `recovery_note`. It requires an explicit configured bearer key even on
loopback, plus `GATEWAY_RESTART_ENABLED=1`. The owner verifies the saved provider thread and
writes the durable receipt before launching the external recovery worker. Duplicate IDs with
changed arguments are refused; an interrupted scheduling attempt remains `dispatching` and
is not falsely reported as scheduled. Configure `GATEWAY_SERVICE_UNIT` and `GATEWAY_LOCAL_URL`
for the local service; a deployment-specific service-unit default remains for compatibility. Harness only calls
this API and knows neither the conversation database nor the service-control implementation.

When local Coding uses Harness, Gateway links each completed turn to the previous
Harness run in that conversation. Harness reconstructs the completed conversation and applies the conversation compaction policy within the selected model context window; Gateway
records the run ID and its final-edit verification status in Coding activity. A
failed turn can reuse its request ID safely. Unlinked runs still work independently.

## Optional runtime connection

Set `ORCHESTRATION_URL` and `ORCHESTRATION_CONTROL_TOKEN`. Orchestration's `rig-control serve`
provides `orchestration-control/1`; its CLI/API works without Gateway. Gateway is a request
client and dashboard, with no local scheduler, profile generator, controller heartbeat or
command fallback. `MODEL_PREFIX` must match the owner's `ORCHESTRATION_MODEL_PREFIX`.
Configure the matching `ORCHESTRATION_NODE_ID` and `GATEWAY_RUNTIME_NODES` network origin separately.

The owner validates local offers, readiness, model/context identity, admission, placement,
shared-chat allocation, explicit reset/unload intent and runtime recovery. Gateway retains
conversation history and applies conversation-activity guards before requesting changes.
Owner operations have durable request IDs. Reusing an ID with changed arguments is refused;
interrupted dispatch requires reconciliation. No automatic write retry occurs in Gateway.

Deploy the owner service and reconcile old controller leases before switching this Gateway
release. Source checks use fake hardware and installed-package acceptance; they do not deploy
onto the GPU host. Independent cloud startup remains available when runtime access is absent.

Correctness suites remain here for APIs, dashboard, conversations, tool grants and connection
contracts. Hardware, fit, scheduling and importer tests moved to Orchestration with the code.

Reviewed MCP schemas are frozen in the Harness artifact with normalized SHA-256 digests.
Gateway's MCP dispatcher checks the discovered input schema against the imported digest before advertising a
tool. Unknown or changed schemas fail closed until the producer snapshot is reviewed and
imported again. Both artifact importers validate the digest before replacing their last valid
snapshot. Legacy name-only artifacts can be read for migration, but cannot authorize live
Gateway tool dispatch without a schema digest. Harness checks all ten owned MCP surfaces
using discovery-only requests (`tools/mcp_schema_snapshot.py check`).

The refreshed artifact also includes Harness's model-swap tool. Existing Gateway grants do
not gain it merely by importing that artifact: `GATEWAY_ALLOW_AGENT_MODEL_SWAP=1` is an
explicit deployment opt-in. Native external coding engines own their own MCP sessions and
must apply their own schema-version checks; dispatcher checks do not claim native-engine
substitution conformance.

For installed cloud-only acceptance, build a wheel and run
`tools/verify_install.py --wheel FILE --receipt OUTPUT`. This uses a fresh virtual
environment and HOME, a fake cloud coding bridge, packaged dashboard assets, and
saved-history recovery after an application restart. No live provider account is used.

November 25 source validation: 160 owned regression tests passed. Fresh installed packages
passed cloud coding/history acceptance, separate-environment Orchestration integration, and
the shared-chat lifecycle/conversation scenario. Gateway 0.4.0 requires the new owner service
for local models; no live controller handoff was performed during these checks.


November 25 live acceptance: the production `python -m llm_gateway` entry point
now logs current connection settings; an obsolete startup reference discovered during
the handoff was fixed. The registered API/infrastructure suites pass 47 tests, including
cloud and integrated startup regression cases. A real local model load, inference,
Gateway restart, second inference, and unload passed through the owner API. Restarting
Gateway preserved the independent controller process and model lease. Conversation
counts and the saved usage-limit continuation were unchanged. Site service units,
rollback source and full receipts belong in the deployment's external operations folder.


Local Chat and direct local Coding now use a durable conversation checkpoint when
their saved text approaches the selected model context window. The checkpoint
summarizes older complete exchanges, retains recent messages, keeps the original
transcript in Gateway's message store, and appears in the conversation timeline.
Coding routed through Harness uses the same conversation policy there and may
answer directly when no workspace tool is needed. The tabs differ in their
tool grants: Chat exposes search/public sources by request; Coding exposes
the selected workspace. Standalone Harness task agents use a later compaction
trigger and still recover when a task fills its context. Shared-KV chats use
an in-place checkpoint handoff: Gateway marks the chat for reset before asking
that same chat for a summary, commits the summary, then requests an owner-checked
reset from Orchestration. The rig clears only that chat's KV memory while keeping
its GPU placement and reservation. Gateway rebuilds the next turn from the
summary and recent saved exchanges. A pending marker survives interruption and
forces reset before the next turn can use a cache touched by a summary request.
The original transcript remains durable. A single current request too large for
the context still needs a shorter request or a larger placement.

Live Qwen 35B acceptance on November 28 used a 16K main-chat context. At the
fourth completed turn it held 6,679 tokens; the fifth turn checkpointed and
continued at 3,303 tokens. The next answer recalled owner Nila, codeword
`amber-birch-17`, and the obsolete owner Mara. A separate attached-chat reset
kept the same GPU 1 reservation and recalled `blue-copper-29`. Private
acceptance receipts were recorded as `shared_compaction_live_20261128.json`,
`shared_attached_reset_live_20261128.json`, and
`shared_compaction_repeat_live_20261128.json`. A second
near-limit checkpoint on the same main chat also succeeded and retained the
correct owner/codeword. A live external turn raced the reset on the same chat.
Turn-first returned 409 for the stale reset at 485 used tokens; reset-first
allowed the subsequent turn, and the reservation stayed in place. The runtime
was restored to Gemma E4B. The private race receipt was recorded as
`shared_reset_race_live_20261128.json`.

## Local Harness tools

Gateway connects to one local Harness service. Harness owns its desktop providers, native dependencies and grants. The optional run engine has its own provider and workspace configuration. A tools-only connection does not enable Coding runs.

Install Harness using its [window service instructions](https://github.com/bigbertharig/llm-harness/blob/main/docs/WINDOW_TOOLS.md). Place its private connection file at `harness/connection.json` under the parent of `CHAT_DATA_ROOT`, or set `HARNESS_CONNECTION_FILE` to its absolute path. Only use an operator-controlled directory. The file identifies the installed Harness interpreter and contains the local service credential. Never include it in a project, chat, or Git commit.

Open Settings and expand **Tool connections · MCP**. The Harness tools row shows reachability, granted state and reviewed tool names. A grant is shared by eligible local sessions during its lifetime. Disable the connection for new sessions using the switch. Revoke a live grant at the host to stop existing sessions. Mobile access is excluded. The dashboard uses the imported catalog and checks schema hashes. To review an updated Harness catalog, run `python tools/sync_harness_tools.py --source PATH_TO_HARNESS/tools/dashboard_tool_catalog.json what-new` and then use `sync` after review.

The authenticated `GET /v1/harness/capabilities` route reports the configured run service when present and otherwise the tools service. MCP clients that handle images can receive a granted window screenshot. Text-only tool adapters receive frame metadata and cannot visually verify the screen.
