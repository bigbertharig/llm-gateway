// ---------------------------------------------------------------- rig
function renderRig(s, health = {}) {
  const canControl = hasDashboardPermission("rig-control");
  const g = s.guard || {}, c = s.controller || {}, act_ = c.active || {};
  const gpus = s.gpus || [];
  const shared = s.shared_model_service?.status === "ready" ? s.shared_model_service : null;
  const sharedClaims = shared ? (s.claims || []).filter((claim) => claim.model === shared.model) : [];
  const sharedGpuIds = new Set(sharedClaims.flatMap((claim) => claim.gpu_ids || []));
  const sharedChatGpu = new Map();
  for (const chat of shared?.chats || []) {
    if (!Number.isInteger(chat.gpu)) continue;
    sharedGpuIds.add(chat.gpu);
    if (!sharedChatGpu.has(chat.gpu)) sharedChatGpu.set(chat.gpu, []);
    sharedChatGpu.get(chat.gpu).push(chat);
  }
  const free = gpus.filter((x) => x.verdict === "free" && !sharedGpuIds.has(x.gpu)).length;
  const used = gpus.reduce((n, x) => n + (x.observed?.used_mb || 0), 0);
  const total = gpus.reduce((n, x) => n + (x.vram_mb || 0), 0);
  const scan = s.gpu_scan || {};
  const offline = s.from_copy || s.rig?.reachable === false;
  const unhealthy = offline || g.level === "stop" || g.level === "bad" || scan.ok === false;
  const warning = !unhealthy && (g.level !== "ok" || g.loads_admitted === false);
  $("#rig-summary").innerHTML =
    `<div class="rig-hero ${unhealthy ? "bad" : warning ? "warn" : ""}"><span class="rig-kicker">Rig status</span>` +
    `<strong>${offline ? "Rig unreachable" : unhealthy ? "Needs attention" : warning ? "Limited" : "Rig healthy"}</strong>` +
    `<small>${esc(g.why || "Guard clear")} · ${esc(s.mode || "unknown mode")} · controller ${esc(act_.id || "none")}</small></div>` +
    `<div class="rig-metric"><label>GPUs available</label><strong>${free} / ${gpus.length}</strong><small>${gpus.length - free} occupied or reserved</small></div>` +
    `<div class="rig-metric"><label>VRAM in use</label><strong>${fmt(used / 1024, 1)} GiB</strong><small>of ${fmt(total / 1024, 1)} GiB across separate cards</small></div>` +
    `<div class="rig-metric"><label>RAM available</label><strong>${fmt((g.mem_available_mb || 0) / 1024, 1)} GiB</strong><small>system memory</small></div>` +
    `<div class="rig-metric"><label>GPU power</label><strong>${fmt(g.gpu_power_total_w, 0)} W</strong><small>CPU ${fmt(g.cpu_package_c, 0)} °C</small></div>`;
  const checks = [
    ["Manager guard", g.level === "ok" && g.loads_admitted !== false, g.level || "unknown"],
    ["GPU scan", scan.ok === true, scan.ok === false ? "failed" : scan.ok === true ? "ready" : "unknown"],
  ];
  $("#rig-health").innerHTML = checks.map(([name, ok, detail]) =>
    `<span class="rig-health-pill ${ok ? "good" : detail === "unknown" || detail === "unavailable" ? "warn" : "bad"}">${esc(name)} · ${esc(detail)}</span>`).join("") +
    `<button class="act" id="rig-refresh-health" type="button">Refresh health</button>`;
  $("#rig-refresh-health").onclick = () => refresh(true);
  const alerts = [];
  if (offline) alerts.push(`Rig unreachable${s.rig?.down_since ? " since " + s.rig.down_since : ""}; showing last status`);
  if (s.state_error) alerts.push(s.state_error);
  if (s.last_error) alerts.push(s.last_error);
  if (g.level !== "ok" && g.why) alerts.push(`Manager guard: ${g.why}`);
  for (const error of scan.errors || []) alerts.push(`GPU scan: ${error}`);
  $("#rig-alerts").innerHTML = alerts.slice(0, 5).map((a) => `<div>${esc(a)}</div>`).join("");
  $("#rig-gpu-count").textContent = `${gpus.length} detected · ${free} free`;
  const board = $("#board");
  board.innerHTML = gpus.map((x) => {
    const o = x.observed || {}, l = x.lease;
    const sharedOnCard = sharedGpuIds.has(x.gpu);
    const chats = sharedChatGpu.get(x.gpu) || [];
    const roles = [];
    if (chats.some(chat => chat.chat_id === "main")) roles.push("main chat");
    const workers = chats.filter(chat => chat.chat_id !== "main").length;
    if (workers) roles.push(workers + (workers === 1 ? " additional chat" : " additional chats"));
    const counted = chats.length && chats.every(chat => Number.isInteger(chat.used_tokens) && Number.isInteger(chat.context_cap));
    const tokens = counted ? chats.reduce((sum, chat) => sum + chat.used_tokens, 0) : 0;
    const limit = counted ? chats.reduce((sum, chat) => sum + chat.context_cap, 0) : 0;
    const verdict = sharedOnCard ? "shared_model" : x.verdict;
    const vram = x.vram_mb ? Math.max(0, Math.min(100, Math.round(100 * (o.used_mb || 0) / x.vram_mb))) : 0;
    const t = o.temp_c, tp = t == null ? 0 : Math.min(100, Math.max(0, (t - 30) * 100 / 60));
    const holder = sharedOnCard ? `${esc(shared.model)} · ${roles.join(" · ") || "shared weights"}` :
      l ? `${esc(l.model || l.owner || "leased")} · ${esc(l.controller || "")}` :
      x.claim ? `${esc(x.claim_info?.model || x.claim)} · ${esc(x.claim_info?.purpose || "reserved")}` :
      (o.containers || []).length ? esc(o.containers.join(", ")) : "Available for placement";
    return `<div class="slot">
      <div class="head"><span class="idx">${esc(x.gpu)}</span><span class="card">${esc(x.name || "GPU")}</span></div>
      <div class="verdict v-${esc(verdict)}">${sharedOnCard ? "Shared model loaded" : esc(String(verdict).replace("_", " "))}</div>
      <div class="holder">${holder}</div>
      ${counted ? `<div class="chat-allocation">Context · ${tokens.toLocaleString()} / ${limit.toLocaleString()} tokens</div>` : ""}
      <div class="meter" role="meter" aria-label="GPU ${x.gpu} VRAM" aria-valuenow="${vram}" aria-valuemin="0" aria-valuemax="100"><i style="width:${vram}%;background:var(--cool)"></i></div>
      <div class="stats"><span>VRAM <b>${fmt((o.used_mb || 0) / 1024, 1)}</b>/${fmt((x.vram_mb || 0) / 1024, 1)} GiB</span><span><b>${vram}%</b></span></div>
      <div class="meter" role="meter" aria-label="GPU ${x.gpu} temperature" aria-valuenow="${fmt(t, 0)}" aria-valuemin="0" aria-valuemax="100"><i style="width:${tp}%;background:${heat(t)}"></i></div>
      <div class="stats"><span><b>${fmt(t, 0)} °C</b> · ${fmt(o.power_w, 0)} W</span><span>util <b>${fmt(o.util_pct, 0)}%</b></span></div>
      ${canControl ? `<details class="rig-actions"><summary>Card actions</summary><button class="act danger" data-kill="${x.gpu}">Stop workloads</button></details>` : ""}
    </div>`;
  }).join("") || '<div class="line">No GPUs reported by the manager.</div>';
  board.querySelectorAll("[data-kill]").forEach((b) => b.onclick = () => act(`Kill card ${b.dataset.kill}`, "rig/kill",
    {gpu_ids: [Number(b.dataset.kill)], reason: "dashboard"},
    `Stop every runtime on card ${b.dataset.kill}, release its lease and drop claims on it?`));
  const profs = Object.entries(s.profiles || {});
  const capacity = shared?.worker_capacity;
  const capacityKnown = !offline && !unhealthy && g.loads_admitted !== false &&
    capacity?.status === "observed" && Number.isInteger(capacity.available_chat_slots) &&
    Number.isInteger(capacity.context_capacity);
  const capacityLabel = capacityKnown
    ? `${capacity.available_chat_slots} more ${capacity.available_chat_slots === 1 ? "chat" : "chats"} at ${capacity.context_capacity.toLocaleString()} tokens each`
    : "New chat capacity unconfirmed";
  const sharedProfile = shared ? `<div class="rig-profile"><div><strong>${esc(shared.model)}</strong>` +
    `<small>Shared service ready · GPUs ${esc([...sharedGpuIds].sort((a, b) => a - b).join(", "))} · ${esc((shared.chats || []).length)} chat contexts</small>` +
    `<div class="chat-allocation">${capacityLabel}</div>` +
    (shared.chats || []).map((chat) => `<small>${chat.chat_id === "main" ? "Main chat" : "Additional chat"} · GPU ${esc(chat.gpu)} · ` +
      `${esc(chat.context_cap || "?")} tokens reserved · ${esc(chat.used_tokens ?? "?")} occupied` +
      (chat.reservation?.reserved_mib ? ` · ${esc(chat.reservation.reserved_mib)} MiB reservation` : "") + `</small>`).join("") +
    `</div></div>` : "";
  $("#profiles").innerHTML = sharedProfile + (profs.length ? profs.map(([pid, p]) =>
    `<div class="rig-profile"><div><strong>${esc(p.model || pid)}</strong><small>${esc(pid)} · ${esc(p.state || "unknown")} · ${esc((p.gpus || []).join(", "))} GPU · ${esc(p.ctx_size || "?")} context</small></div>` +
    `${canControl ? `<button class="act" data-unload="${esc(pid)}">Unload</button>` : ""}</div>`).join("") :
    shared ? '<div class="line">No additional manager profiles loaded.</div>' : '<div class="line">No loaded models reported.</div>');
  $("#profiles").querySelectorAll("[data-unload]").forEach((b) => b.onclick = () => act(`Unload ${b.dataset.unload}`, "rig/unload", {profile: b.dataset.unload}));
  const activeItems = ((s.plan || {}).items || []).filter((i) => ["queued", "running"].includes(i.state));
  const activeRuns = ((s.plan || {}).runs || []).filter((r) => r.state === "running");
  const claims = s.claims || [];
  $("#rig-active").innerHTML = `<div class="line"><b>${activeItems.length}</b> manager jobs · <b>${activeRuns.length}</b> runs</div>` +
    (!activeItems.length && !activeRuns.length ? '<div class="line">No tracked job is running.</div>' : "") +
    activeItems.slice(0, 5).map((i) => `<div class="rig-profile"><div><strong>${esc(i.args?.note || i.args?.run || i.args?.profile || i.id)}</strong><small>${esc(i.state)} · ${esc(i.kind)} · ${esc(i.id)}</small></div></div>`).join("") +
    activeRuns.slice(0, 5).map((r) => `<div class="rig-profile"><div><strong>${esc(r.run)}</strong><small>Running · ${esc(r.owner || "manager run")}</small></div></div>`).join("") +
    `<div class="line"><b>${claims.length}</b> GPU reservations. A reservation does not confirm a model is loaded.</div>` +
    claims.slice(0, 8).map((claim) => {
      const cards = (claim.gpu_ids || []).map((id) => gpus.find((gpu) => gpu.gpu === id)).filter(Boolean);
      const memory = cards.map((gpu) => `GPU ${gpu.gpu}: ${fmt((gpu.observed?.used_mb || 0) / 1024, 1)} / ${fmt((gpu.vram_mb || 0) / 1024, 1)} GiB VRAM in use`).join(" · ");
      return `<div class="rig-profile"><div><strong>${esc(claim.model || claim.name)}</strong>` +
        `<small>${esc(claim.purpose || "reservation")} target · ${esc(claim.name)} · GPUs ${esc((claim.gpu_ids || []).join(", "))} · by ${esc(claim.by || claim.owner || "unknown")}</small>` +
        (memory ? `<small>${esc(memory)}; process not identified by manager</small>` : "") +
        `</div>${canControl ? `<button class="act" data-unclaim="${esc(claim.name)}">Release</button>` : ""}</div>`;
    }).join("");
  $("#rig-active").querySelectorAll("[data-unclaim]").forEach((b) => b.onclick = () => act(`Unclaim ${b.dataset.unclaim}`, "rig/unclaim",
    {name: b.dataset.unclaim}, `Remove claim ${b.dataset.unclaim}? Its cards go back to the shared pool.`));

  const items = ((s.plan || {}).items || []).slice(-10).reverse();
  $("#plan").innerHTML = items.length ? `<table><tr><th>Item</th><th>State</th><th>Kind</th><th>Profile</th><th>Cards</th><th></th></tr>` +
    items.map((i) => `<tr><td class="mono">${esc(i.id)}</td><td>${esc(i.state)}</td><td>${esc(i.kind)}</td><td class="mono">${esc((i.args || {}).profile || "")}</td>
      <td class="num">${esc(((i.args || {}).gpus || []).join(","))}</td>
      <td>${canControl && ["queued", "running"].includes(i.state) ? `<button class="act" data-cancel="${esc(i.id)}">Cancel</button>` : ""}</td></tr>`).join("") + "</table>" : '<div class="line">The plan is empty.</div>';
  $("#plan").querySelectorAll("[data-cancel]").forEach((b) => b.onclick = () => act(`Cancel ${b.dataset.cancel}`, "rig/cancel", {item: b.dataset.cancel}));

  const runs = ((s.plan || {}).runs || []).slice().reverse();
  $("#runs").innerHTML = runs.length ? `<table><tr><th>Run</th><th>State</th><th>Attempts</th><th>Started</th><th>Result</th><th></th></tr>` +
    runs.map((r) => `<tr><td class="mono">${esc(r.run)}</td><td>${esc(r.state)}</td><td class="num">${esc(r.attempts || 1)}</td>
      <td class="mono">${esc(r.started_at || "")}</td><td>${esc(r.result || "")}</td>
      <td>${canControl && ["interrupted", "failed", "stopped"].includes(r.state) ? `<button class="act" data-recover="${esc(r.run)}">Resume</button>` : ""}
          ${canControl && r.state === "running" ? `<button class="act" data-stoprun="${esc(r.run)}">Stop</button>` : ""}
          ${canControl && ["interrupted", "failed", "stopped", "finished"].includes(r.state) ? `<button class="act" data-dismiss="${esc(r.run)}">Dismiss</button>` : ""}</td></tr>`).join("") +
    "</table>" : '<div class="line">No manager runs.</div>';
  $("#runs").querySelectorAll("[data-recover]").forEach((b) => b.onclick = () => act(`Resume ${b.dataset.recover}`, "rig/run/recover", {run: b.dataset.recover}));
  $("#runs").querySelectorAll("[data-dismiss]").forEach((b) => b.onclick = () => act(`Dismiss ${b.dataset.dismiss}`, "rig/run/dismiss", {run: b.dataset.dismiss}, `Dismiss ${b.dataset.dismiss}? It will not be resumed, and what it still holds is cleaned up.`));
  $("#runs").querySelectorAll("[data-stoprun]").forEach((b) => b.onclick = () => act(`Stop ${b.dataset.stoprun}`, "rig/run/stop", {run: b.dataset.stoprun}, `Stop ${b.dataset.stoprun} and clean up what it holds?`));

  const ev = ((s.rig || {}).events || []).slice().reverse();
  $("#events").innerHTML = ev.length ? ev.map((e) => `<div class="line">${esc(e.at)} &middot; ${esc(e.event)}</div>`).join("") : '<div class="line">No events since the gateway started.</div>';
  $("#stamp").textContent = "observed " + (s.observed_at || "?");
}


function renderFleetGateways(fleet) {
  const local = [...(fleet.gateway_links || [])];
  if (["localhost", "127.0.0.1", "[::1]"].includes(location.hostname)) {
    local.unshift({kind: "This computer", ip: location.hostname, url: location.origin + dashboardBase + "/rig"});
  }
  const routes = (links) => links.map(({kind, ip, url}) =>
    `<a class="fleet-route" href="${esc(url)}" target="_blank" rel="noopener noreferrer">
      <strong>${esc(kind)}</strong> <code>${esc(ip)}</code><span>${esc(url)}</span></a>`).join("");
  const card = (name, label, content) =>
    `<section class="fleet-device fleet-gateway"><div><strong>${esc(name)}</strong> <span class="tag">${label}</span></div>${content}</section>`;
  $("#fleet-gateways").innerHTML = card(fleet.gateway, "This Gateway",
    routes(local) + `<a href="${esc(dashboardBase + "/cloud")}">Open Settings</a>`) +
    fleet.peers.map((peer) => card(peer.name, "Peer Gateway", peer.links ? routes(peer.links) :
      peer.url ? `<a href="${esc(peer.url)}" target="_blank" rel="noopener noreferrer">Open dashboard</a>`
        : "Discovered on this network. No dashboard route verified yet.")).join("");
}

function renderFleet(fleet) {
  renderFleetGateways(fleet);
  const recipients = $("#fleet-recipients");
  const openRecipients = new Set(Array.from(
    recipients.querySelectorAll("details[open]"), (card) => card.dataset.recipient));
  recipients.innerHTML = (fleet.recipients || []).map((recipient) => {
    const capabilities = (recipient.capabilities || []).map((capability) =>
      `<span class="tag">${esc(capability)}</span>`).join(" ") || "None advertised";
    const seen = recipient.last_seen ? lastSeen(recipient.last_seen) : "No authenticated check-in";
    return `<details class="fleet-device" data-recipient="${esc(recipient.instance_id)}"
      ${openRecipients.has(recipient.instance_id) ? "open" : ""}>
      <summary><strong>${esc(recipient.label)}</strong> <span class="tag">${esc(recipient.role)}</span>
        <span class="fleet-device-status">${esc(recipient.state)}</span></summary>
      <div class="fleet-device-body">
        <dl class="fleet-metrics">
          <div><dt>Machine identity</dt><dd class="mono">${esc(recipient.machine_id)}</dd></div>
          <div><dt>Gateway identity</dt><dd class="mono">${esc(recipient.instance_id)}</dd></div>
          <div><dt>Capabilities</dt><dd>${capabilities}</dd></div>
          <div><dt>Last seen</dt><dd>${esc(seen)}</dd></div>
        </dl>
      </div>
    </details>`;
  }).join("") || '<p class="line">No recipients enrolled.</p>';
  function rigSummary(rig) {
    return `<strong>${esc(rig.id)}</strong> <span class="tag">${rig.role === "primary" ? "Primary controller" : "Monitoring"}</span>
      <span class="fleet-device-status">${esc(rig.state)}${rig.gpus == null ? "" : ` ? ${rig.free_gpus == null ? `${rig.gpus} GPUs detected` : `${rig.free_gpus} / ${rig.gpus} GPUs free`}`}</span>`;
  }
  function lastSeen(stamp) {
    const date = new Date(stamp);
    return stamp && Number.isFinite(date.getTime()) ? date.toLocaleString() : "";
  }
  function monitorGpu(gpu, index) {
    const total = gpu.total_mib, used = gpu.used_mib;
    const percent = total > 0 && Number.isFinite(used) ? Math.min(100, Math.round(used / total * 100)) : null;
    return `<div class="slot">
      <div class="head"><span class="idx">${index}</span><span class="card">${esc(gpu.name)}</span></div>
      ${percent == null ? "" : `<div class="meter" role="meter" aria-label="GPU ${index} VRAM"
        aria-valuenow="${percent}" aria-valuemin="0" aria-valuemax="100"><i style="width:${percent}%;background:var(--cool)"></i></div>`}
      ${Number.isFinite(total) ? `<div class="stats"><span>VRAM <b>${Number.isFinite(used) ? `${fmt(used / 1024, 1)} / ` : ""}${fmt(total / 1024, 1)} GiB</b></span></div>` : ""}
      <div class="stats">
        ${Number.isFinite(gpu.temp_c) ? `<span>Temperature <b>${fmt(gpu.temp_c, 0)} ?C</b></span>` : ""}
        ${Number.isFinite(gpu.util_pct) ? `<span>Utilization <b>${fmt(gpu.util_pct, 0)}%</b></span>` : ""}
      </div>
    </div>`;
  }
  const primary = fleet.rigs.find((rig) => rig.role === "primary");
  $("#fleet-primary").hidden = !primary;
  if (primary) $("#fleet-primary-summary").innerHTML = rigSummary(primary);
  const rigs = $("#fleet-rigs");
  const openRigs = new Set(Array.from(rigs.querySelectorAll("details[open]"), (card) => card.dataset.rig));
  rigs.innerHTML = fleet.rigs.filter((rig) => rig.role !== "primary").map((rig) =>
    `<details class="fleet-device" data-rig="${esc(rig.id)}" ${openRigs.has(rig.id) ? "open" : ""}>
      <summary>${rigSummary(rig)}</summary>
      <div class="fleet-device-body">
        <div class="rig-overview fleet-monitor-overview">
          <div class="rig-hero"><span class="rig-kicker">Rig status</span>
            <strong>${esc(rig.state)}</strong><small>${esc(rig.mode || "")}</small></div>
          ${Number.isFinite(rig.gpus) ? `<div class="rig-metric"><label>GPUs detected</label><strong>${rig.gpus}</strong></div>` : ""}
          ${Number.isFinite(rig.loaded_models) ? `<div class="rig-metric"><label>Loaded models</label><strong>${rig.loaded_models}</strong></div>` : ""}
          ${Number.isFinite(rig.active_jobs) ? `<div class="rig-metric"><label>Queued or running jobs</label><strong>${rig.active_jobs}</strong></div>` : ""}
        </div>
        ${rig.devices?.length ? `<h3>GPUs</h3><div class="board">${rig.devices.map(monitorGpu).join("")}</div>`
          : '<div class="line">No per-GPU readings reported.</div>'}
        ${rig.observed_at ? `<div class="line">Last seen ? ${esc(lastSeen(rig.observed_at))}</div>` : ""}
      </div>
    </details>`).join("");
  if (!fleet.rigs.length) rigs.innerHTML = '<p class="line">No Orchestration devices configured.</p>';
  const workers = $("#fleet-workers");
  const form = $("#fleet-swarm-form");
  const canControl = fleet.workers.enabled && hasDashboardPermission("rig-control");
  const checked = new Set(Array.from(workers.querySelectorAll("input:checked"), (input) => input.value));
  const expanded = new Set(Array.from(workers.querySelectorAll("[data-swarm][open]"), (section) => section.dataset.swarm));
  const openWorkers = new Set(Array.from(workers.querySelectorAll("[data-worker][open]"), (section) => section.dataset.worker));
  const nodes = new Map(fleet.workers.nodes.map((worker) => [worker.id, worker]));
  const grouped = new Set(fleet.workers.swarms.flatMap((swarm) => swarm.members));
  const ungrouped = fleet.workers.nodes.filter((worker) => !grouped.has(worker.id));
  function workerRow(worker, id, selectable) {
    let activity = worker?.online ? `Online ? ${worker.used_slots} / ${worker.slots} slots in use` : "Offline";
    if (worker?.online && worker.kinds.includes("observe-only")) activity = "Online · monitoring";
    if (worker?.online && Number.isFinite(worker.cpu_package_c)) activity += " · " + worker.cpu_package_c.toFixed(1) + " °C";
    const uptime = worker?.uptime_s;
    const metrics = [
      ["CPU cores", worker?.cpu_count],
      ["1-minute load", worker?.load_1m],
      ["Available RAM", Number.isFinite(worker?.ram_available_mib) && Number.isFinite(worker?.ram_mib)
        ? `${fmt(worker.ram_available_mib / 1024, 1)} / ${fmt(worker.ram_mib / 1024, 1)} GiB` : null],
      ["Uptime", Number.isFinite(uptime)
        ? `${Math.floor(uptime / 86400)}d ${Math.floor(uptime / 3600) % 24}h ${Math.floor(uptime / 60) % 60}m` : null],
      ["Last seen", lastSeen(worker?.observed_at) || null],
    ].filter(([, value]) => value != null);
    return `<li class="fleet-worker-row">
      ${selectable && canControl ? `<input type="checkbox" aria-label="Select ${esc(id)} for a swarm"
        value="${esc(id)}" ${checked.has(id) ? "checked" : ""}>` : ""}
      <details class="fleet-worker" data-worker="${esc(id)}" ${openWorkers.has(id) ? "open" : ""}>
        <summary><strong>${esc(id)}</strong> <span class="fleet-device-status">${activity}</span></summary>
        ${metrics.length ? `<dl class="fleet-metrics">${metrics.map(([label, value]) =>
          `<div><dt>${esc(label)}</dt><dd>${esc(value)}</dd></div>`).join("")}</dl>`
          : '<div class="line">No worker readings available.</div>'}
      </details>
    </li>`;
  }
  workers.innerHTML = fleet.workers.swarms.map((swarm) => {
    const online = swarm.members.filter((id) => nodes.get(id)?.online).length;
    return `<details class="fleet-device" data-swarm="${esc(swarm.name)}" ${expanded.has(swarm.name) ? "open" : ""}>
      <summary><strong>${esc(swarm.name)}</strong> <span class="tag">Swarm</span>
        <span class="fleet-device-status">${online} / ${swarm.members.length} online</span></summary>
      <div class="fleet-device-body">
        <ul class="fleet-worker-list">${swarm.members.map((id) => workerRow(nodes.get(id), id, false)).join("")}</ul>
        ${canControl ? `<button class="act" type="button" data-dissolve-swarm="${esc(swarm.name)}">Dissolve swarm</button>` : ""}
      </div>
      </details>`;
  }).join("") + (ungrouped.length ? `<div class="fleet-ungrouped"><h3>Ungrouped workers</h3><ul class="fleet-worker-list">${ungrouped.map((node) => workerRow(node, node.id, true)).join("")}</ul></div>` : "");
  if (!workers.innerHTML) workers.textContent = fleet.workers.enabled ? "No CPU workers have checked in." : "Worker registration is disabled.";
  form.hidden = !canControl || !ungrouped.length;
  form.onsubmit = async (event) => {
    event.preventDefault();
    const members = Array.from(workers.querySelectorAll("input:checked"), (input) => input.value);
    if (!members.length) return toast("Select at least one CPU worker.", "bad");
    try {
      await api("fleet/swarms", {name: new FormData(form).get("name"), members});
      form.reset();
      await refresh(true);
    } catch (error) { toast(error.message, "bad"); }
  };
  workers.querySelectorAll("[data-dissolve-swarm]").forEach((button) => {
    button.onclick = async () => {
      try {
        await api("fleet/swarms/dissolve", {name: button.dataset.dissolveSwarm});
        await refresh(true);
      } catch (error) { toast(error.message, "bad"); }
    };
  });
}
