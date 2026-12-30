# Dashboard

Gateway serves the dashboard at `/dashboard/`. Its Rig view reads Gateway Manager status backed by live rig observation. Models and Benchmarks display a verified Benchmarking export or the connected Orchestration summary. Chat and Coding manage saved conversations, model choice, tools, and workspaces. The retired brain/worker batch tab and private Orchestration socket are gone.

| View | Current source | Main use |
|---|---|---|
| Settings | Local account and connection status | [Connect providers](CLOUD_CONNECTORS.md#first-sign-in), review limits and manage tools. |
| Rig | Gateway Manager and `rig observe` | Hardware health, GPU use, loaded services, reservations, jobs, and operator actions. |
| Models | Imported model catalog | Reviewed model offers, capability and placement evidence. |
| Benchmarks | Imported model evidence | Published scores, speed, and context measurements. |
| Chat | Gateway conversation and Harness tools | Research, files, local or cloud model conversations. |
| Coding | Gateway conversation and Harness tools | Workspace-bound reading, editing, commands, and agents. |

Gateway remains the controller whether it runs on the GPU host or another machine. Orchestration owns physical admission and reports service readiness or a specific refusal. The dashboard does not read shared task queues or call Orchestration's old batch API. Local and Tailscale access serve the same responsive operator application. The Tailscale front door treats an approved device as a trusted operator while retaining exact identity, named routes and independent deployment overrides. Cloud credential enrollment remains local-only.

In Chat and Coding, paste text directly or drop supported files over the conversation or message box. Wait for the attachments to appear before sending. Dropped files follow the same permission and file checks as the picker. Images require Codex.

Messages can contain up to 64,000 characters. The composer keeps longer drafts intact and warns before sending. After upgrading, restart the dashboard backend and refresh the page to pick up the new limit. An older running backend still accepts only 8,000 characters. Model context limits apply separately.

The Upload tab sends documents through the authenticated LAN or remote HTTPS route into the Gateway-owned transfer inbox. `DASHBOARD_TRANSFER_ROOT` selects its location; the fallback is `$HOME/Desktop/Transfer`, while portable profiles place it under their private data directory. Gateway accepts only bounded PDF and UTF-8 text/code types, rejects client paths and unsafe names, assigns an opaque ID and generated server filename, and records size, canonical type, SHA-256, and creation time. The UI shows “File located here” with a copy-path action plus authenticated download and desktop deletion. Chats attach an admitted transfer ID rather than resending arbitrary bytes. Harness still produces a bounded text excerpt for initial model context. For Codex conversations, Gateway also copies the validated original into a private generated directory inside that conversation's authorized workspace and supplies its path, size, and digest to Codex. Git workspaces use `.git/llm-gateway-attachments/<conversation>/<upload>/`; non-Git research workspaces use `.llm-gateway-attachments/<conversation>/<upload>/`. Deleting an inbox file does not invalidate an existing conversation copy; deleting the conversation removes its scoped copy. Local-model and Claude attachments remain excerpt-only.

Persisted timestamps are UTC. Browsers convert them and successful-refresh clocks to their local timezone; the desktop clock includes the timezone abbreviation so DST and differing operator locations remain explicit. The desktop header's **Refresh** control immediately reloads the active view without submitting or clearing a chat draft. Automatic and manual refreshes cannot overlap, and a transient failure retains the last successful local timestamp.

The Chat and Coding availability details show every resident chat model, including a shared service with no active generation. **Unload model** stops the exact observed shared-service instance or manager profile after operator confirmation; it refuses stale state and active turns. Saved conversation text remains available, but live model contexts stop.

## Code

- `src/llm_gateway/dashboard/routes.py`: dashboard API and manager actions.
- `src/llm_gateway/dashboard/sources.py`: local imported model and benchmark summaries.
- `src/llm_gateway/dashboard/static/`: desktop and mobile presentation. The desktop page loads ordered, versioned CSS and JavaScript assets: shared helpers and cloud settings, Rig, Models, Benchmarks, shared Chat/Coding, and tab/refresh coordination. Static assets cache across reloads; the HTML remains uncached so it can point to the current version. Settings loads on entry and on request. Returning from a provider tab leaves pending sign-ins in place. Other views resume automatic refresh when visible.
- `src/llm_gateway/mobile_dashboard.py`: tailnet operator forwarding and named permissions.
- `tests/test_dashboard.py`, `tests/test_mobile_dashboard.py`: focused route and presentation contracts.

See [Manager](MANAGER.md) for the admission and loading contract and [local access](LOCAL_DASHBOARD_ACCESS.md) for the LAN front door.

## Saved transcript ordering

Completed turns retain the original prompt time, steer times, and answer completion time. Existing
exchanges recorded with a completion-time prompt use their matching durable turn's start time when
read; ambiguous or unlinked records retain their stored time. This display correction leaves saved
message rows intact. Desktop and mobile activity deduplication places each surviving event at its
actual timestamp. Recovery scheduling uses millisecond cutoffs consistently with turn timestamps.

Regression coverage lives in the registered `conversations` and `dashboard_ui` suites. The latter
executes the desktop and mobile activity renderers with Node.js, which must be installed on the test host.

## Interrupted agent turns

Gateway can resume a saved Codex, Codex API or Claude Code request after a Gateway
restart or a detected agent process crash. A recovery uses the same turn, workspace
and local or mobile permissions. Claude Code needs a recorded session ID and waits
for a surviving CLI process to exit. A recovered answer is saved beside the
original prompt and follow-up instructions. The dashboard labels a resumed turn.

**Stop** and **Escape** record the cancellation before signalling the agent.
Both also cancel pending recovery. In a split view, focus the intended chat
before pressing Escape. Closing a browser tab leaves the task running.

Each interrupted request gets one automatic recovery attempt. A newer request
supersedes it. Ordinary provider errors and user cancellations do not trigger
crash recovery. Usage-limit scheduling remains separate. The agent is told to
verify previous actions before continuing. External actions cannot be guaranteed
to execute exactly once across a crash.
