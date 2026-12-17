# The brain and its workers · Local-first delegation from chat

**Audit and proposed design · 16 December 2026 · Decision pending implementation**

The original Orchestration goal still holds. Give one capable model a goal and let it direct smaller local models, verify their work and decide when to stop. The brain can run locally or in the cloud. Keep the model in charge of judgment and use deterministic code for dependencies, permissions, evidence checks and hardware.

For “use agents”, start with Qwen4 as the default local worker. The current conversation remains the brain unless authority is explicitly handed off. A local brain directing smaller workers is a separate acceptance milestone. Delegating locally leaves the parent conversation on its original provider.

**The first release should complete one read-only assignment** from a Pi dashboard Codex conversation, through a published Qwen4 route, with an inspectable receipt. Then prove the same flow from the Windows chat that Bryan actually uses. Support parallel submissions once a single assignment survives disconnects, retries and cancellation. Keep model selection simple until measured work justifies another rule.

This document defines the delegation portion of [work organization](WORK_ORGANIZATION_DIRECTION.md). It records observed behavior separately from proposals. The audit made no changes to routing, model loads, accounts, services or permissions.

**Reading guide.** [Origins](#how-the-brain-and-worker-model-evolved) · [Current audit](#what-exists-today) · [Architecture](#target-architecture-for-one-accountable-brain-per-goal) · [Worker levels](#four-levels-of-worker-authority) · [Qwen4](#qwen4-as-the-initial-default) · [Retirement](#retirement-register) · [Rollout](#implementation-order-and-evidence-required)

## Executive findings

1. **The command and discovery paths need repair.** “Use agents” did not select the delegation server in the local Chat helper. A real adapter probe failed the exact schema check for the local model and two direct cloud API paths. A broader model roster alone would leave these failures in place.
2. **Qwen4 can run on the rig. It cannot yet be selected as a named dashboard worker.** It has a benchmarked runtime, but the published route and candidate are both missing. Add a separate-model route first. Shared Qwen4 weights need separate qualification.
3. **Two existing execution paths should converge.** The MCP child already has budgets, route checks and receipts. The live Harness service already has durable runs and event delivery. Connect them through one assignment record. Keep the lead responsible for division of work and acceptance.
4. **A retired service is still running unsuccessfully.** The Pi user unit `cpu-agent.service` repeatedly attempts a deleted program. Retire the stale unit separately from active CPU search, analyzer jobs and GPU control.
5. **The desktop needs its own acceptance test.** Pi dashboard success does not establish that the Windows parent has the tool, can reach the same workspace or can receive a completed result.

## How the brain and worker model evolved

The earliest tracked Orchestration tree already contains the central idea. A person gives a goal to one capable model. That model decomposes it, gives smaller models bounded assignments, checks their outputs and decides what remains. The implementations varied in who held the plan, which decisions needed a model and whether workers could take another step after seeing a result.

The history supports **two independent choices**. Choose who exercises judgment over a goal, then choose who executes each piece. A local brain supervising smaller models is a first-class target. A cloud lead assigning Qwen4 work is one useful starting configuration. A large model can be a worker in one run and the brain in the next.

### February 8 · The original all-in-one Orchestration tree

Orchestration root commit `4831231`, `docs/CONTEXT.md`, `docs/architecture.md`, `docs/brain-behavior.md` and `docs/distributed_work_guide.md` describe a five-card GTX 1060 system. Claude prepared goals and plans. Qwen 14B occupied two cards as the local brain. Three Qwen 7B workers ran in parallel on the remaining cards. Each level was supposed to resolve routine problems and escalate harder ones. This was a design for scarce local capacity and limited cloud involvement.

The source makes a useful distinction that the architecture picture hides.

| Original responsibility | What the first implementation actually did | What should survive |
|---|---|---|
| Translate intent into work | `shared/agents/brain.py`, `parse_plan_md` and `execute_plan`, parsed structured tasks directly. The external planner had already supplied the work breakdown. | Let either a cloud or local model propose assignments. Validate the proposal deterministically before dispatch. |
| Control visibility and order | The brain held a private list, released ready tasks publicly, expanded manifest items with `foreach` and rewrote downstream dependencies. Workers claimed eligible work. | Expose only ready, authorized inputs to each worker. Preserve dependencies, per-item IDs and explicit joins. |
| Reason and evaluate | `handle_decide_task` called the brain model directly. The tree also defined `evaluate_worker_output`. A search of the first and last engine trees found the definition but no general call site for that evaluator. | Make acceptance an explicit recorded transition. Avoid assuming every completed task got a second opinion. |
| Execute work | `shared/agents/worker.py` separated resource operations, shell work and prompt completion. A model response was typically a single generation. | Use CPU scripts for known transformations. Give a model a bounded tool loop only when it needs to choose the next action. |
| Manage failure and learning | The brain persisted state and decisions, checked workers and retried failures. Brain and worker code included training-sample logging and `scripts/review_training.py`. | Keep failure reasons and reviewed outcomes. Feed redacted examples into benchmarks only after review. Do not collect raw user transcripts by default. |

The same commit included `docs/future/ralphteamscompare.md`, `ralphteamslocal.md` and `ralphteamsupgrade.md`. These **proposals** explored fresh-context iterations, an explicit completion checklist, stuck detection, time-sliced workers versus parallel GPUs, team mailboxes, file ownership and a hybrid loop. They are evidence of early intent. The audit found no basis for claiming the complete team design shipped. Recover the completion tests, bounded repair, scope ownership and task-linked messages. Start with lead-mediated communication to limit context growth.

### February 12–25 · The brain became a feedback controller

- `41a929e` added cloud escalation. In the final engine, `brain_core.py::emit_cloud_escalation` wrote a pending incident with context and a recommended action. `brain_failures.py` tracked prior escalation and blocked work. This shows a handoff request, not proof that a cloud model consumed it. The successor must distinguish requested, approved, dispatched and resolved.
- `ea34576`, `353d817` and `02c542a` added readiness checks, micro-batching, CPU execution and per-item resume. `e782868` distinguished thermal waiting from a stuck task. `584bb9a` addressed duplicate claims. These become separate wait reasons, idempotency and tests that a hardware delay cannot spend a model repair attempt.
- `22a9401` and `e4a812e` introduced and separated goal-driven scheduling. `41fb1a9`, `c6be5d1`, `0192c70` and `010404e` dealt with empty discovery rounds, fill and drain, backlog limits, generalized discovery and premature exhaustion. The final `brain.py` loop actually called `_process_goal_validations`. This is stronger evidence than an architecture sketch.
- The concrete application in `brain_goal.py` discovered candidates, expanded templates, deduplicated completed task IDs and prefiltered evidence. Borderline records went to the local brain for a judgment. Rejections created demand for replacements. On reaching the target it stopped adding work, drained outstanding attempts and released a final task. Round and rejection limits provided exits. The confidence thresholds and person-specific checks belong to that application. The reusable idea is to measure accepted outputs, with the domain supplying the validator.
- A February 25 GitHub Analyzer routing report, preserved at `23c2755:shared/workspace/archive/HUMAN_capability_based_llm_task_routing_20260225_152228.md`, described idle capable workers while verification queued behind placement-specific requirements. This directly motivates requesting capabilities and keeping physical placement out of assignment identity.

### March–August · Specialization and a second supervision design

March fixes moved requeue normalization, split-runtime ownership, quarantine and summaries to one authority (`8572bd3`, `56d75f7`, `8998992`, `d8a2f38`). The March 23 correction `5007356` restored a lost final-output lookup. A regression test should verify the final aggregate artifact after recovery, beyond checking task counts.

Benchmarking moved out of the all-in-one tree on March 8 (Orchestration `932785a`, Benchmarking `6032bf2`). Separate brain-tier and smaller worker campaigns followed (`701d88f`, `b9b891d`). The April 22 `b53e137:shared/workspace/PLAN_CREATION.md` required explicit inputs, deterministic output paths, safe reruns and independently testable work units. Preserve those properties in assignments.

**County Map provided a complementary design.** In that project's `county-map-private/tools/gpu_rig` history, June 16 commit `95dd1e34` separated local data preparation from trusted ingestion through a manifest, checksums and verification. June 30 `a79ca2a4` documented independent dataset ownership, source QA drafts and runtime QA preparation. The WDI handoff reported 35/35 local checks across seven suites. These were artifact checks, not an autonomous-agent success rate.

The August 3 version of `ORCHESTRATION.md` (`e8394778`) put a cloud supervisor over a local brain with checkpoints for conversion, metadata, QA and handoff. August 11 `8101c067` described a foreman that could be capable local or cloud, driving canonical scripts while smaller models returned bounded research. `ESCALATION_CLASSES.md` allowed two retries for format or validation failures and no automatic retry for semantic uncertainty or environment failure. Preserve the distinction. This design starts with a tighter one-repair budget.

Orchestration's August 13 unification audit (`23c2755:shared/workspace/implement/system_unification_audit_2026-08-13.md`) explicitly distinguished broad plan execution, controlled benchmarks and one or two supervised local assignments. It found a missing supervision adapter. It also documented divergent working copies. Today the appropriate bridge is a Gateway assignment bound to a verified workspace, with Orchestration responsible for the runtime. Generalize the supervision boundary and leave data-specific gates with the domain.

### August–October · From a batch worker to a tool-using agent

Benchmarking `ebfd8fd` added executable agent tests on August 9. The August 14 DeepSeek study and September 30 Harness summary, written up October 6, described a gap in the one-call worker. It could generate an answer but lacked a general loop to inspect files, observe a failed check and decide its next step. The summary explicitly proposed that the model the user talks to could be a strong single-card model, a larger stacked local model or a cloud model.

The proposed roster included context, speed, strengths and escalation guidance. Swarm, mixed and monolithic layouts were deployment options. Fresh worktrees and diffs were the exchange format for coding. A later proposal to fork DeepSeek coexisted with an October 6 decision to park custom development while testing an existing harness. The same research appears in Gateway `b28ecb9` and Harness root `f254770`. It moved to the dedicated repository on October 20 (Gateway `926e66f`). These are successive copies of one research line.

The October 27 async completion contract distinguished launching a command from completing it. Preserve terminal receipts and restart reconciliation. The comparison program tested Pi, DeepSeek Harness, Nanobot, OpenCode, Codex and Hermes. Harness `bd90c6a` and `0d081bf` later established the owned execution loop. Keep the six as comparison references. A new runtime fork would duplicate the work already done.

### November–December · What worked and what was lost

| Evidence | Finding and design consequence |
|---|---|
| November 4–5, Harness `docs/research/subagent_delegation_matrix_2026-11-04.md` | A genuine local leader already delegated to a smaller local model. The size sweep held a 7B child fixed. Native 7B and 14B parents called it 0/3 each. The 30B, 74B and Strata configurations each managed 3/3. The smaller parents emitted JSON as text and later passed selected bridge retests. Test delegation dispatch separately from model intelligence and answer accuracy. |
| November 12–18, Harness `shared35_subagent_matrix_2026-11-12.md` and Gateway [local agent history](POWERFUL_GATEWAY_AND_LOCAL_AGENTS.md) | Shared Qwen3.6 attached a separate child context and released it. Three of six harnesses passed the initial matrix. Retests changed results. Gateway added cloud-to-local delegation (`5c2fd89`) and a headless pool demonstration. Separate context and separate weights are different resources. |
| November 19, Orchestration `059a176`, `9c24b44`, `d2eb91f` and Gateway `c37a20a`, `533931c` | The old wrappers, task engine and dashboard submission flow were intentionally removed. Preserve the behavioral lessons in current tests. Do not restore the polling daemon, global shared queue or Markdown executor. |
| November 20–27, [documentation trial](receipts/local_agent_doc_trial_2026-11-20.md), Harness `bc5ecd8`, Gateway `3d4cb5e`, `624f5d5`, `8ed22dd`, `978a8ac` | A child could exit successfully without reading the requested files. Durable execution, control ownership and continuity advanced separately. The work graph remained a future project. Join real evidence to the assignment before accepting it. |
| December 7–16, Harness `docs/HARNESS_UPGRADE_ROADMAP.md`, Gateway [multi-node ownership](MULTI_NODE_RUNTIME_OWNERSHIP.md) and the worker experiments below | Tool suites, controller boundaries and evidence improved. A single durable supervisor coordinating several real child runs across clients remains the integration gap. |

**How to inspect the historical sources.** In Orchestration use `git show 4831231:shared/agents/brain.py` and `git show d2eb91f^:shared/agents/brain_goal.py`. The caret selects the last tree before removal (`b70d395`). See also `brain_tasks.py`, `brain_failures.py`, `brain_summary.py` and the tests in that tree. The August and September design studies are in Harness `docs/research/deepseek_harness_research_2026-08-14.md` and `harness_research_summary_2026-09-30.md`. The desktop archive files `Big Bertha LLM System Unification Report.md`, `PLANNED_THREADS_REVIEW.md` and the November 25 `cross repo communication contract.md` were checked as historical design inputs. Current code and live service replies take precedence.

## What exists today

Audited Pi checkouts under `/home/bryan` at Gateway `9973865`, Harness `c02af9f`, Orchestration `d3ba429` and Benchmarking `e1f6c12`. Paths below are relative to the named repository. Findings combine source inspection, read-only runtime queries, isolated discovery and targeted tests. No new inference was needed.

| Area | Evidence and observed behavior | Disposition |
|---|---|---|
| Gateway entry points | `src/llm_gateway/dashboard/static/dashboard-chat.js` rewrites `/local-agent` for cloud chats into an instruction to call one tool. The parent still decides whether to call. The same file renders capacity. `chat.py` selects local tools and has an optional Harness coding path. | Keep the shortcuts, labels and activity view. Add one explicit delegation policy shared by clients. |
| Provider adapters | `dashboard_mcp_servers.py`, `tool_runtime.py`, `codex_bridge.py`, `claude_code.py`, `claude_api.py` and `openrouter_api.py` have different launch paths. Codex extracts sanitized child receipt metadata. | Preserve provider adapters. Give all of them the same reviewed capability definitions and scoped parent identity. |
| Harness child | `tools/gateway_subagent_mcp.py` provides list, delegate and restricted swap operations. Its stdin loop waits for one child. `gateway_subagent.py` calls `project_agent.py`, checks readiness and roster, journals work and detaches ephemeral reservations. | Reuse execution and cleanup. Replace the blocking implementation with a submit-and-wait wrapper after parity. Keep model swap outside automatic delegation. |
| Limits and contracts | `tools/child_policy.py` defaults to two simultaneous children across adapter processes via local file locks. It defines 12 tool calls, four per batch, 32,000 bytes per result and 160,000 total. `subagent_contract.py` v4 accepts reports and restricted tool-free formats. | Keep hard limits. A host process slot gives no guarantee of GPU capacity. Syntax checks alone cannot accept work. |
| Durable service | Live `GET /v1/harness/capabilities` returned `harness-control/1` with submit, status, events, input, cancel and resume. `src/llm_harness/service.py` and `tools/harness_core/run_api.py` persist request digests, run states and inputs in SQLite. Interrupted execution enters reconciliation. | Reuse through Gateway's `harness_client.py`. Existing `parent_run_id` continues a successful conversation run in the same workspace. It cannot identify a concurrent child of a running turn. |
| Execution helpers | Harness journals, reducer, delayed job supervisor, input queue, research evidence replay and read-only Git/workspace profiles already exist. `workspace_coding_mcp.py` has versioned edits and named checks. | Keep them. Delayed tools and resumable model assignments have different lifecycles. The coding service's write tools are outside the current delegated coding profile. |
| Orchestration | `src/rig_control/manager/routes.py` distinguishes attached shared chats and independent profiles. It checks actual fit and route identity. `shared_chat_contract.py` recognizes Qwen3.6 and Nemotron shared families. Profile selection can reuse a ready model or prepare a cold one. | Sole owner of placement, reservations, hardware queues and release. Keep the proven shared paths available for explicitly selected models. |
| Benchmarking | `subagent_catalog.json`, `scripts/active/export_model_library.py`, worker experiments and `docker/bench-agent` cover complementary skills. | Publish candidate evidence here. Keep task-specific scorecards separate from deployment policy. |

### Reproduced integration gaps

**Intent.** With the checked-out Gateway, `chat_tool_servers("use agents")` returned an empty set. “Use an agent” and “use local agents” selected `local_agents`. “Do not use local agents” also selected it. This tests exposure only. There was no worker dispatch. A keyword hit cannot establish consent, and quoted text, pasted source and tool results must never change policy.

**Discovery.** With a temporary receipt directory and workspace, launch the real Harness adapter through Gateway's `launch`, send only `tools/list` and compare the canonical SHA-256 of the `delegate_task` input schema to `dashboard/tool_catalog.json`. Both repository Python environments produced the same matrix.

| Adapter arguments | Difference from the saved cloud Chat schema |
|---|---|
| Cloud parent, Chat | Exact match |
| Cloud parent, Coding | Different tool profile enumeration |
| Route parent, Chat | Candidate ID removed |
| Route parent, Coding | Both differences |

Calling `tool_runtime.available` with just `local_agents` and the actual script reproduced a schema rejection in Chat and Coding for each of `gpu-rig/test`, `cloud/openrouter` and `cloud/claude`. Those paths launch with a parent route. The manager separately recognizes only `cloud/codex` or a GPU route. Codex and Claude Code use direct stdio configuration, so these six failures do not establish that those clients fail. The probe used explicit script paths and no real account or GPU. Installations with no configured launcher can instead omit the server.

**Design correction.** Export a reviewed schema per parent class and mode, with exact digests and a version. Select by trusted session metadata. Reject unknown variants, broadened grants and schema drift. Keep the digest check. Give Orchestration a versioned cloud-parent kind independent of provider, retain actual provider identity in Gateway and never spoof a GPU parent. Test the current Codex path during migration.

**Desktop.** The inspected Windows snapshot `desktop-sync-5abd698/checkout` was at `485e90c` and lacked the Pi connection manager module. This records a checkout, not the identity of a running executable. This audit session had no native local-agent tool. The adapter currently hardcodes Pi loopback for a cloud parent, imports POSIX locking through child policy, and is absent from the Harness wheel's module list. A copied script or direct Windows path will not solve cross-host access. Use a thin authenticated client to the existing Gateway boundary. Keep execution on the controller. For desktop-only files, use approved bounded reads or a pinned export with an immutable manifest. If neither exists, report workspace unavailable. Never silently substitute a Pi checkout.

## Target architecture for one accountable brain per goal

Use **brain** for the model that decides what to do, whether evidence is sufficient and when to stop. Use **worker** for a bounded assignment. Model size, card count and provider are independent of those roles. The old brain daemon combined judgment, scheduling, runtime management and domain rules. Keep the judgment model replaceable and the supporting code deterministic.

```text
User on desktop, Pi or phone
              |
              v
Gateway conversation and work record <---- approvals and interventions
              |
              v
Active brain (cloud OR local) ---- proposes assignments and reviews results
              |
     Gateway checks scope, dependencies, budget and acceptance policy
              |
       +------+------------------+-----------------------+
       |                         |                       |
  CPU tools and checks    Harness assignment A    Harness assignment B
       |                  private context         private context
       |                         |                       |
       |                   Orchestration admits local model capacity
       |                         |                       |
       +----------> evidence, artifacts and terminal receipts
                                 |
                  validate, review, repair or finish
```

### Supported arrangements to build toward

| Arrangement | Who owns judgment | Use |
|---|---|---|
| Cloud brain → local workers | The current cloud conversation splits work, verifies evidence and integrates. | First integration for “use agents” in a Codex chat. Qwen4 is the initial worker preference. |
| Local brain → smaller local workers | A selected local lead writes the same specifications and judges returns. Deterministic validators check its decisions. | Original local-first objective. Evaluate Qwen4 as a lead independently of its worker score. Test a smaller approved child on tasks it can actually complete. No cloud traffic by default. |
| Cloud planner → local brain → local workers | The cloud planner hands off one bounded objective and acceptance rules. The local brain owns that scope until a checkpoint, completion or escalation. | Reduce cloud turns for longer work. Gateway must explicitly transfer authority, bound the depth and record the handoff. The local brain can request workers only within the granted scope. Ordinary workers cannot delegate. |
| One local model with isolated contexts | One logical lead and workers use independent contexts, or run serially with persisted evidence. | Constrained hardware. Preserve the lead checkpoint before any scheduled release. Require measured availability and independent context tests before sharing. |

A handoff has exactly one authorized decision maker per scope. Store an owner generation on the goal. After transfer, stale lead decisions cannot accept work or start new attempts. A cloud planner can remain available for review without driving the same assignment concurrently. A local brain may escalate a compact problem description to the user. Only the user’s policy can authorize sending that description to a different provider. A model cannot promote itself or grant new tools.

### Recover the original goal loop

Support both a fixed assignment list and a goal with a measurable stopping rule. A domain supplies candidate identities, acceptance checks and any required final artifact. The brain can propose new work and interpret ambiguous evidence. Gateway enforces the following rules even if the model forgets them.

1. **Define done.** Record required deliverables, allowed actions, validation method, target or mandatory item set, deadline, model and tool budgets, maximum discovery rounds, and repair limit. Reject vague goals that cannot be checked without a user decision.
2. **Prepare.** Pin sources and establish baseline checks. CPU tools enumerate, deduplicate and filter candidates. Remove work a deterministic check can settle. A manifest is data and cannot confer tool authority.
3. **Fill.** Release only dependency-ready assignments. Count unique accepted units and unique outstanding units separately. For a count-based goal, request at most the smaller of free capacity, remaining budget and target minus accepted minus outstanding. Clamp at zero. Count queued, running and awaiting-review units once. Cap discovery backlog separately.
4. **Judge.** Validate structure, source identity, observed evidence and test receipts in code. Ask the brain to review the result against its acceptance criteria. Mark accepted, repairable, rejected, uncertain or blocked. No worker self-approval. A corrected answer replaces an attempt for the same unit and cannot increment the count twice.
5. **Replenish or escalate.** For interchangeable items, refill after rejection. For mandatory items, repair or escalate the same item. Never substitute an easier task. Pass only the failure and necessary context into a fresh attempt. Distinguish format errors, conflicting evidence, permission refusals and infrastructure outages.
6. **Drain and join.** Stop creating work when the goal is met or a limit is reached. Settle active attempts, reconcile outstanding claims and validate the aggregate against the original goal. Failed dependencies block downstream work unless an explicit partial-result rule allows it. A limit produces a partial or blocked result with missing items. A disconnected lead never implies success.

**Concrete regression case.** A lead needs three independently verified examples. With two slots it releases A and B. A passes. B gives unsupported evidence. C can start while B receives its one repair. Replaying A's receipt adds zero. If B still fails and C passes, only two are accepted. An interchangeable goal may now try D. A mandatory A/B/C goal must surface B. When D passes, the lead checks all three examples against their sources. If discovery yields an empty page while another search is running, wait for that search before declaring exhaustion. This exercises the February fill, drain and duplicate-claim decisions in a modern assignment.

### Four levels of worker authority

These levels describe the work a worker may perform. Lead selection and model skill are separate. Each higher level requires an explicit grant and its own acceptance tests.

| Level | Allowed work and required evidence | Promotion test |
|---|---|---|
| 1 · Research assistant | Read the authorized snapshot or use a separately granted public research profile. Return a concise finding, observed line IDs, limitations and receipt. | Catch fabricated citations, unseen files, stale revisions and a plausible answer with zero required reads. Run a real local lead as well as a cloud lead. |
| 2 · Coding assistant | Draft tests and patches in an isolated worktree with scoped paths. Return base revision, diff, named checks and results. The lead applies accepted changes. | Deny out-of-scope writes, reject stale hashes and overlapping edits. Verify the parent working tree stays unchanged. |
| 3 · Independent worker | Own a bounded feature, iterate within a repair budget and produce a reviewable change with reproducible validation. | Recover after interruption, handle a stale base and demonstrate independent review and integration without duplicate effects. |
| 4 · Specialized operator | Use explicitly granted service operations or a future paired desktop adapter. Separate reads from externally visible changes. | Require account or host identity, narrow resource scope, human approval where required, an operation receipt and recovery from uncertain completion. Desktop and SOLIDWORKS remain inactive. |

## Qwen4 as the initial default

Use `qwen4:35b-a3b` for both coding and research when a local child is requested. This preference applies to workers only. The user can select another approved candidate explicitly. Keep the current parent model, global role order and default chat profile unchanged.

### Why this choice is provisional

| Evidence | Result | Decision |
|---|---|---|
| Benchmarking `results/runtime_experiments/worker_tasks_20261213` | On 14 tasks Qwen4 rose from 2 successes with the original prompt to 11 with explicit instructions at the same 256-token cap. | Give every worker a concrete goal, output shape and checks. |
| `worker_contract_20261213` and `worker_reviews_20261214` in the same folder | Short structured formats improved results. The review study reports 6/8 for Qwen4. Static filtering plus adaptive routing lost one decisive citation versus filtered 27B alone. | Use CPU checks for deterministic facts. Verify decisive lines before accepting a conclusion. |
| GitHub Analyzer `experiments/research-brokers-pLzJWb.md` | Qwen4 answered 23/24 claims correctly, met reference coverage on 18 and completed both reports. Qwen3.8 also scored 23 but took 1,551 seconds versus 606 on claims. | Good first-pass evidence. A second opinion on the same evidence got all labels right yet missed the exception path in one explanation. |
| Benchmarking `docker/bench-agent/mcp_cases.json`, run `mcp-tools-pnTPVne6` | All four workers finished 7/7 synthetic tasks. K2 took 7.83 seconds, Qwen4 9.37, Qwen3.8 28.16 and Inkling 33.92. | A smoke test with simulated providers. It cannot establish end-to-end delegation, edit quality or cloud savings. |

### Publication and selection

The live manager advertised four experimental local candidates. Two are Qwen3.6 shared variants, one Nemotron shared, and one Qwen3.8 separate. The broader candidate catalog also includes Codex Terra and Luna. These are explicit cloud options. Qwen4 was absent from `/v1/manager/local-agent-capabilities`, `/v1/models` and dashboard chat options. The active Orchestration catalog has Qwen4 runtime profiles `default` and `tools_thinking`. Runtime registration, published serving route, eligible worker and successful admission are four different facts.

1. Add proposed candidate `qwen4_35b_separate` to Benchmarking as experimental, provider `gateway_profile`, roles coding and research. Attach versioned recipe evidence. Export the verified library. Compare default and tools-thinking settings on actual delegated tasks before promoting either.
2. Add a non-default route such as `harness-qwen4-35b` in Orchestration `model_policy.json`. Generate and import through `shared/scripts/sync_model_library.py` following `shared/model_library/MODEL_LIBRARY_SYNC.md`. Verify the controller reads the new profile and matching hash. Avoid hand edits to generated catalogs.
3. Request the explicit candidate and `separate_model` strategy from the trusted Gateway policy. Current automatic selection can prefer the loaded shared service, then follows older role orders, reversed for cold lookup. The local adapter removes candidate selection. Extend the trusted path first. Resolve a specific recipe because current independent candidate matching filters by model identity alone.
4. Start at the tested 16,384-token context where the recipe allows it. Verify actual served context and output headroom. Queue when busy. Never evict another user's parent, silently substitute a warm model or fall back to paid cloud workers. Offer an explicit alternate or let the lead continue alone. When a local parent occupies the only fitting device, avoid waiting indefinitely for its own release.
5. Start with one admitted Qwen4 inference at a time. Independently queue up to two workers per lead initially, respecting the existing host cap. Raise concurrency only after a real two-child test proves independent contexts, throughput, cancellation and cleanup. An independent profile can be ready without having an available second slot.

## Proposed delegation contract

### User experience

| User instruction | Behavior |
|---|---|
| No delegation request, or an explicit refusal | Work in the lead session. No automatic child. |
| “Use agents” | Prefer local Qwen4. Delegate independent pieces when useful. Keep cloud fallback off unless the user authorizes it. |
| “Use local agents” | Require local execution for every child. Show blocked work if no local worker fits. |
| “Use cloud agents” or an explicit model | Apply the explicit choice subject to available permissions. Never infer cloud consent from a local failure. |
| Existing `/local-agent` command | Preserve one bounded local assignment and its current profile restrictions. |

Record the effective preference on the turn. The latest explicit instruction wins over saved defaults. Display the selected workers, actual model, queue reason, elapsed time, cancellation state, receipt and lead verdict in the current conversation on desktop and mobile. An explicit request should end with child receipts or a visible reason delegation did not happen. A native cloud client that lacks the connector must say so. No invisible substitution of native cloud subagents.

### How a task moves through the system

1. **Gateway** checks user and surface, binds a workspace revision, stores the work and independent assignments, and applies policy. The lead identifies what it owns and what can run in parallel. A deterministic search, parse, diff or test goes to a CPU tool directly where possible.
2. **Orchestration** resolves the requested local candidate and admits capacity. Return a bounded wait or explicit refusal if it cannot serve the assignment. Recheck availability at dispatch. Persist the reservation identity before inference.
3. **Harness** executes one isolated assignment under the existing tool profile, deadline and budgets. Use the same bounded engine for direct and asynchronous calls. A child cannot delegate again. Do not forward the whole transcript, credentials, general host access or unrelated account tools.
4. **Gateway** follows ordered events, shows progress and lets the lead work independently. Deliver a compact result once. Keep larger evidence in scoped artifacts with digests. Notify the lead when ready if its client supports it. Otherwise collect on its next turn or through bounded polling.
5. **Lead** verifies citations, file revision, test output and requested coverage. Accept, reject or request one bounded repair. Integrate only accepted work. Keep execution success, result acceptance and resource cleanup separate in the record.

**Example.** For a mobile chat bug, the lead reproduces the problem. One local assignment traces the UI request and cites file lines. A second looks for test gaps at the same revision. The lead can edit a separate working copy while both read the snapshot. When the patch is ready, check whether any cited lines changed, run the regression and report which suggestions survived review.

### Minimal data model

| Record | Fields and invariants |
|---|---|
| Work | Stable work ID, authenticated owner, conversation and original turn, preference, overall deadline and budget. Gateway owns this record. |
| Assignment | Stable ID, dependencies, explicit objective and acceptance checks, verification request, local-only or approved provider, model preference, tool profile, workspace reference and digest, limits and output format. Reject dependency cycles. |
| Attempt | Unique request ID, payload digest, attempt number, Harness run ID, actual provider/model/recipe, route instance, reservation, event cursor and cleanup status. A transport retry uses the same ID and identical payload. A repair creates a linked new attempt. |
| Result | Short answer, evidence references, uncertainty, checks performed, artifact IDs and hashes, tool use, tokens, elapsed time and exit reason. Store lead decision and rationale separately. |

Use a versioned Gateway assignment envelope mapped into the existing Harness API. Store the relationship between work and attempt in Gateway. Do not pass unsupported keys to `harness-control/1`. Never reuse a continuation ID as an active parent-child relationship. Preserve the existing tool-free format restrictions until a typed evidence format has its own validator.

Expose submit, inspect, steer, cancel and collect through one conversation-scoped interface. Retain `list_local_agents` for discovery and `delegate_task` for callers that wait. A team is a set of submissions under one work ID. Verification is another assignment with evidence and acceptance criteria. Neither requires another scheduler.

### Durability and permissions

- Gateway moves assignments through pending, waiting for capacity, admitted, running and awaiting review. Terminal results are accepted, rejected, failed or cancelled. Reconciliation is an explicit hold that prevents another dispatch. Mirror Harness state without rewriting its execution history.
- A disconnect detaches the viewer. Reattach with the last acknowledged event sequence. If submit times out, find the original request before retrying. The current service combines submit and resume, so add lookup by request ID and prevent re-submission from implicitly resuming uncertain work. Never repeat an unverified write.
- Cancellation stops pending dispatches, signals each active child, awaits its terminal receipt and checks release. A failed detach remains visible for reconciliation. Release an attached chat by its matching reservation and service instance. Leave borrowed profiles and unrelated workloads alone. Define ownership and idle expiry for cold independent profiles before rollout.
- Effective authority is the intersection of operator, surface, conversation, task, workspace and tool policy. Recheck on dispatch and before each action. The existing Google profile includes writes. Exclude it from read-only delegation unless a separate restricted read profile is proven. Access to the lead's MCP servers grants a child nothing automatically.
- Keep full evidence on the approved host. Filter what can return to a cloud lead. Record the actual data boundary. Local inference alone does not keep returned excerpts local. Scope status, events, artifacts, messages and cancellation to the authenticated owner. No credentials in prompts, model-facing command lines or receipts.

## Retirement register

| Component | Decision and exit check |
|---|---|
| Original brain, workers, role-based card assignments, NFS queues, Markdown executor and batch UI | Retired in history. Keep archived receipts and use historical commits to reconstruct test cases. Never point active services at those trees. Do not delete shared project data based on directory names. |
| Pi user unit `cpu-agent.service` | **Verified stale.** Enabled, repeatedly exiting with status 2, restart counter above 858,000. Its target `scripts/cpu_agent.py` is absent and was removed in Orchestration `d2eb91f`. In a separate maintenance change, archive the unit definition, verify no new consumer or replacement path, stop and disable this exact user unit, then verify the counter stops and active CPU tools, Harness and controller health remain intact. Recover a working replacement only if a real dependency is found. The audit left it unchanged. |
| Old Harness document link | The Pi link `~/harness` points at the former Gateway docs location. Confirm no consumers, redirect readers to `~/llm-harness/docs` and retire the dangling alias. |
| [Workload coordination](WORKLOAD_COORDINATION.md), [remote sessions](REMOTE_SESSION_ACCESS_DESIGN.md) and [original delegation notes](POWERFUL_GATEWAY_AND_LOCAL_AGENTS.md) | Retain earlier experiments and measured behavior. Supersede statements assigning GPU placement to Gateway and assumptions that a connected server implies a completed delegation. The current authority split and this proposal govern new work. |
| Synchronous MCP child and optional Harness coding service | Keep both until a common attempt produces equivalent or better receipts on each provider. Retire duplicate lifecycle code after a rollback exercise. Preserve the one-shot user command. |
| Legacy named roles and candidate lists | Inventory remaining callers before removing any role. Use the published benchmark artifact plus reviewed Orchestration policy and live readiness. No independent per-client model list. |
| External harnesses, chat-pool prototype, WSL desktop worker and CPU fleet | Keep as references or separate compute facilities. Orchestration `shared/scripts/rig/experiments/chat_pool` is offline. A WSL GPU endpoint provides no evidence of access to an interactive Windows application. |

## Implementation order and evidence required

| Stage | Deliverable | Stop or advance based on |
|---|---|---|
| 0 · Repair discovery | Gateway and Harness agree on real adapter variants. Normalize cloud parent identity. Detect explicit intent including plural requests and refusal. | Exercise Chat and Coding for local, Codex, Claude Code, Claude API and OpenRouter. Check positive, denied, absent-launcher, quoted and negative cases, mobile restrictions and unauthorized schema changes. Require actual invocation receipts. |
| 1 · Publish Qwen4 | Benchmarking export, Orchestration route, explicit candidate request and verified Level 1 receipt. | Compare cold and warm requests with the same pinned task. Assert model identity, actual context, evidence, release and no unrelated eviction. Repeat from the Windows client. Roll back the new preference if admission or evidence fails. |
| 2 · Qualify the brain | Repeat the same assignment with a local lead and a smaller local worker. Deliberately return a wrong answer, valid-looking unsupported result and no result. | Verify the lead actually delegates, detects bad work and stops within budget. Compare against the same lead working alone. Qualify lead and worker separately. |
| 3 · Durable parallel work | Two independent reads, goal counters, steering, cancellation, restart reconciliation and one compact handoff. | Test serial versus concurrent admission, full rig, duplicate submit, lost response, failed detach, one rejected branch, lead disconnect and a restart during aggregation. No double acceptance or orphaned reservations. |
| 4 · Bounded autonomy | Add isolated patch production, then longer worker tasks and optional cloud-to-local supervision transfer. | Pass the Level 2 and 3 tests before enabling new authority. Keep external operations and future desktop control behind independent Level 4 reviews. |

**Benchmark the whole division of labor.** Hold the task set, repository revision, evidence key and completion criteria fixed. Compare lead alone, cloud lead with Qwen4, local lead with smaller workers and, when explicitly authorized, cloud workers or a local foreman under cloud supervision. Include a caller-tracing problem, a verified patch with failing baseline, a repeated discovery goal and a deliberately blocked case. Rotate order, separate cold from warm, and record repeats, hardware and actual model settings.

Measure requested versus observed delegation, correct accepted deliverables, unsupported acceptances, abandonment, unnecessary calls, lead review and rework time, prompt and completion tokens per provider, model load and queue time, wall time, CPU checks, GPU occupancy and cleanup. Compute cloud savings against the same lead-alone task including returned evidence and repairs. Show unknown usage as unknown. Reject a faster configuration that drops mandatory evidence, bypasses permissions or loses work. Require zero unintended writes, duplicate accepted units and leaked reservations. Do not promote a per-task router on one small suite.

**Rollback.** A Gateway policy switch should stop new submissions while allowing existing work to be inspected, drained or cancelled. Revert the candidate preference independently from published model availability. Restore a previous reviewed projection through its normal importer if needed. Never clear a queue or discard receipts to make a rollout appear successful.

## Verification record

On December 16 the focused checks passed 38 Harness tests plus 3 subtests, 10 Orchestration route tests and 26 Gateway tests. The adapter discovery failures above were separate cross-repository probes, outside those passing suites. This is why Stage 0 needs a real launcher matrix.

- Harness tests covered `test_child_policy.py`, `test_gateway_subagent.py` and `test_run_api.py`.
- Orchestration tests covered `tests/control/test_agent_routes.py`.
- Gateway tests covered `test_tool_family_modes.py`, `test_dashboard_tool_runtime.py`, `test_harness_client.py` and `test_connections.py`.
- Read-only runtime checks covered the Pi manager capabilities, candidate list, published models, chat options, Harness operations and selected service states. The audit inspected historical code without relaunching retired programs. It did not verify a live desktop-to-Pi delegation, concurrent Qwen4 slots, a new account grant or production cloud-token savings.
