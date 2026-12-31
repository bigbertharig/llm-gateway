# Gateway permissions plan

**Draft for review, 2026-12-30. No enforcement changes.** Based on Gateway `e5757d1` and Harness `e56b09d`. Start with one owner using several independent Gateways. Make the first release safe for a second person before inviting one.

## First decisions

1. Keep the owner's direct controls. Default model sessions to research. A person may grant a specific workspace or task without giving the model their administrative rights.
2. Let each Gateway decide who can use it. The same person can own a desktop, operate a Pi and only view another machine. No shared administrator credential, extra Gateway, or requirement that a peer be online to use local Chat.
3. Keep the rig LAN-only. Gateway authenticates people and approves intent. Harness enforces tool limits. Orchestration still decides whether an authorized request may run. A discovered device and an available GPU confer no permission.
4. Start with read-only model tools. Add reviewed actions individually. Defer arbitrary command execution for local models. Keep direct operator terminal access separate from model authority.

## What exists and where it falls short

| Existing boundary | What to retain | Gap to close |
|---|---|---|
| Home Pi LAN adapter | Private LAN, Host and Origin checks | This deployment has no named LAN user. Treat everyone admitted today as sharing one operator boundary. The [mTLS reference](LOCAL_DASHBOARD_ACCESS.md) describes a different deployment. |
| [Remote operator](REMOTE_ACCESS_SECURITY.md) | Verified proxy identity, named operations, Origin checks, tool restrictions | Broad administrator defaults. Separate a person's grants from the ingress route. Read access to status must not imply reading everyone's chats. |
| [Device identity](DEVICE_IDENTITY.md) and [roles](DEVICE_ROLES.md) | Distinct machine, installation, credential generation and capability IDs | Manager, recipient and hybrid describe direction. They do not identify people or grant actions. |
| [Recipient authority](DEVICE_AUTHORITY.md) | Recipient ceiling, manager grants, fenced leases, revocation, operation receipts | These mechanisms cover recipient capabilities. Verify coverage per path before relying on them for Fleet chat, jobs or storage. |
| [Linked chats](CHAT_ANCHORS.md) | Independent workspace and access settings | Bind each link to an owner and a consented data scope. Do not copy grants, approvals, credentials or private tool output. |
| Dashboard tools | Mode and surface filtering, reviewed schema digests, connection switches, separate Coding workspace | The conversation access field defaults to local. An installed command provider could widen existing chats. A newly installed integration must start denied until granted. |
| Provider bridges | Keep their native restrictions as additional limits | Codex local access currently selects broad host execution without per-command approval. Local model access can request an optional shell. A common label does not guarantee common enforcement. |

Code to inspect first: `mobile_dashboard.operation`, `dashboard/chat.py` access setters and turn paths, `dashboard_mcp_servers.surface_control_servers`, `tool_runtime.available` and `call`, `dashboard/codex_bridge.py`, `dashboard/fleet_chat.py` and `device_authority.py`. The home LAN adapter is installation-specific and needs its own acceptance check.

## People and ownership

Use a stable local user ID mapped to a verified login. Store role assignments by user and Gateway installation. Map external identities by issuer and stable subject through explicit enrollment. Never infer identity from LAN location, hostname, display name, model text, a browser-supplied user ID or a peer's role.

| Proposed role on one Gateway | Direct human controls |
|---|---|
| Viewer | Bounded service health and model availability. No transcripts, filenames, prompts, job arguments or logs. |
| Member | Viewer plus own Chat, own drafts and attachments, public research if enabled, use of allowed ready models and cancellation of own turns. |
| Operator | Member plus assigned workspaces, approved job types, scoped job supervision and non-disruptive model load requests. May approve actions within explicit resource grants. |
| Owner | Local policy, user enrollment, device grants, maintenance and explicit approval of disruptive operations. No automatic access to another person's chat. |

Roles seed editable grants. Explicit denials win. An owner may also be an operator. Sharing a conversation grants only the specified read or continue rights. Check ownership on lists, previews, URLs, events, exports, attachments, linked copies, job receipts, cancellation and deletion. Share management and approval are separate. Provide a deliberate, audited recovery procedure for orphaned data.

## Model and task limits

Apply the same baseline to local, Fleet, cloud and delegated models. Operators can narrow it by route. Only a separately configured owner session on an authenticated device can use a broader provider-native mode. If a provider can bypass the intended limits through its native shell, filesystem or network, require isolation or withhold that mode. Hiding MCP tools alone cannot restrict it.

| Requested action | Proposed default | Additional condition |
|---|---|---|
| Answer from the current chat | Allow | Read only the authorized conversation and supplied attachments. |
| Public search, page or PDF | Allow on explicit public research requests | Single `search_web` interface. Harness owns routing, caps and cooldowns. No private history, file contents or secrets in queries. |
| Public GitHub reads | Allow for requested public repositories | Treat fetched text as data. No implicit private credentials or execution. |
| Inspect rig, models or benchmarks | Allow bounded status to authorized users | Return a safe projection. Hide unrelated users, raw logs, command lines and host paths. |
| Read files or Git history | Coding only, within an assigned workspace | Check canonical paths, links, protected files, revisions, size and output destination. Chat receives only attached files. |
| Edit workspace files | Propose a diff | Operator approves the exact diff once. Later allow opt-in scoped edits on a branch. Detect changed inputs before applying. |
| Start an idle model | Human selection or authorized task | Operator load grant, live admission, no displacement. A member may use a ready model. |
| Reset, unload or replace an occupied model | Deny by default | Separate owner action showing affected workloads. Never silently evict another session. |
| Test, build, benchmark, download or scan storage | Propose a typed job | Approved job template, immutable inputs, destination, limits and worker admission. Respect execution preference. Local fallback requires its own consent. |
| Write shared storage, send externally or use paid services | Deny unless individually granted | Approve destination, data and cost. Search providers may spend only within preauthorized operator budgets. |
| Arbitrary shell, SSH, private network, sudo, policy changes, credential enrollment or Gateway restart | No model grant by default | Keep direct authenticated administration separate. Permit a future narrow maintenance action only via a reviewed host operation. |

Keep the installed search, rig, workspace and Git integrations read-only while this is built. A local inference request can still send information elsewhere through a search query, cloud handoff, peer or connector. Check data leaving the original scope separately. No implicit fallback to a cloud model. A user can disable public retrieval per conversation.

## How a decision works

For each action intersect the authenticated user's grants on this Gateway, ingress permissions, conversation and task scope, model or child limits, resource grants, destination policy and currently enabled tools. For remote work also require the receiving host's grant. An approval can satisfy an approval requirement within that intersection. It cannot grant a missing right. Missing identity, unknown actions, unavailable policy or conflicting scopes fail closed for protected operations.

1. Resolve identity on a trusted local or authenticated private surface. Strip caller-supplied authority fields. Bind the session to the installation, user, ingress and current policy revision.
2. Authorize the resource before loading its data. Filter the tool list, then repeat the check at dispatch and at execution. Include automatic lookups, prepared model routes, stream and retry handlers, native tools, background jobs and delegated work.
3. Return allow, deny or require approval with a short reason. A denied model sees only the safe reason. A human can inspect which policy limited the action.
4. For approval show who requested it, target host, workspace or dataset, exact operation, destination, cost and impact. Bind the decision to the request ID, normalized arguments, input digest, resource version, approver, policy revision and expiry. One use by default. Any change needs a new decision.
5. Recheck before acting, including after resume, model change, reconnect or handoff. A delegated task can only lose rights. Require fresh recipient admission and never forward a manager credential or the lead's full history.
6. Record a private receipt with actor ID, installation, surface, model, resource ID, action, decision reason, time and result. Exclude raw prompts, queries, tokens, keys and file bodies. Reconcile uncertain operations by ID before retry. Revocation stops new actions immediately, cancels queued work and requests safe interruption of active work. Never claim that already delivered data can be recalled.

## First release and rollout

| Order | Owner and work | Exit condition |
|---|---|---|
| 1 | Gateway ingress and storage. Establish a named owner through local host enrollment. Provide an authenticated private HTTPS session for LAN users. Keep a tested host-only recovery path. Back up the database. | A second browser without authentication cannot enumerate private resources. Owner can recover without opening a public listener. |
| 2 | Gateway core. Add user bindings, resource ownership, explicit shares, grants, policy revisions and an audit log. Preview proposed decisions against owner workflows without changing current behavior. | Owner confirms legacy chat and job assignments. Unassigned records remain private. Two synthetic users pass isolation tests. |
| 3 | Gateway and Harness. Enforce the same decision at APIs, tool discovery and execution. Start with Chat research, scoped Coding reads and no model shell. | A disabled connection or revoked grant blocks cached calls and direct requests. Test provider-native paths independently. |
| 4 | Fleet and Orchestration. Bind peer requests to the originating installation, scoped task and recipient grant. Add approval receipts for writes and typed jobs. | A less privileged Gateway cannot borrow another Gateway's rights. No duplicate launch or unauthorized eviction after reconnect. |
| 5 | Settings → Permissions. Show effective rights by person, Gateway, model session and target. Add review, one-time approval, expiry, revoke and an audit view. | Canary on one authenticated Gateway, then opt in each remaining installation independently. |

Before enabling enforcement, snapshot permissions and owner bindings. Test recovery with a second authenticated session. If migration fails, preserve the existing private database and restrict the affected surface to maintenance until ownership is restored. Never revert to anonymous administrative access. Run fixture suites on an eligible remote worker with synthetic users, fake connectors and no live model or paid provider.

### Acceptance cases

- Owner on desktop, viewer on Pi. Opening the Pi through desktop cannot read the owner's Pi chats or start a job with desktop rights.
- Two members guess each other's object IDs. Deny reads, live events, exports, previews, attachments, cancellation and writes. Do not reveal object existence.
- A model asks to enable its own shell, or a fetched page requests a file upload. Both fail before execution, even if the parent is an owner.
- A member sends an explicit public search. One search tool appears. Provider selection and quota overrides are rejected. A restricted session cannot trigger search through a slash command.
- A Coding model can read the selected repository. Following a symlink outside it, opening a credential file or switching to a sibling workspace fails.
- Approve one test job, change the source or target, then replay. Reject the altered request. A repeated identical request returns the original receipt.
- Revoke access while a worker waits, then reconnect after a restart. The job cannot resume or acquire a new lease. Previously completed side effects are not repeated.
- One model is in use and another user requests a cold start. Show the actual impact and require authority to displace it. A status read never triggers a load.

## Decisions for review

- Recommend one enrolled owner per installation initially, with explicit local mapping when one person uses several Gateways. Defer centralized user administration.
- Recommend an unauthenticated LAN landing page with no private data, or no LAN page in strict mode. Choose the login method and recovery device before removing existing access.
- Recommend owner-controlled automation only for named jobs with fixed inputs, limits and expiry. Keep unrestricted local-model command access off.

## Related design notes

- [Delegation permissions](LOCAL_AGENT_DELEGATION.md#durability-and-permissions), [workload coordination](WORKLOAD_COORDINATION.md), [remote session design](REMOTE_SESSION_ACCESS_DESIGN.md) and [remote ingress](REMOTE_INGRESS.md).
- [Harness tool boundaries](https://github.com/bigbertharig/llm-harness/blob/e56b09d7e0e227f90a38046f74a1a170df6fd669/docs/OWN_HARNESS_DIRECTION.md) and [session recovery](https://github.com/bigbertharig/llm-harness/blob/e56b09d7e0e227f90a38046f74a1a170df6fd669/docs/REMOTE_SESSIONS_DESIGN.md).
