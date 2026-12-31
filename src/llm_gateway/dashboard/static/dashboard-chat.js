// ---------------------------------------------------------------- chat
// Copy the untouched composer before binding events. Keep all IDs and label references pane-local.
const sideForm = $("#chat-form").cloneNode(true);
for (const node of [sideForm, ...sideForm.querySelectorAll("*")]) {
  for (const attr of ["id", "for", "aria-describedby"]) {
    if (node.hasAttribute(attr)) node.setAttribute(attr, node.getAttribute(attr).replace(/^chat-/, "side-"));
  }
}
sideForm.hidden = true;
$("#side-form").replaceWith(sideForm);

function chatTimestamp(value) {
  const date = value instanceof Date ? value : new Date(value);
  if (!Number.isFinite(date.getTime())) return "";
  return new Intl.DateTimeFormat(undefined, {hour: "numeric", minute: "2-digit"}).format(date);
}
function chatMetaText(label, value, durationMs = null) {
  const stamp = chatTimestamp(value);
  const elapsed = Number.isFinite(durationMs) && durationMs >= 0
    ? " (" + loadDuration(durationMs / 1000) + ")" : "";
  return label + (stamp ? " · " + stamp + elapsed : "");
}
function setChatMeta(meta, label, value, durationMs = null) {
  meta.textContent = chatMetaText(label, value, durationMs);
  const date = value instanceof Date ? value : new Date(value);
  if (Number.isFinite(date.getTime())) meta.title = date.toLocaleString();
}
function setChatContextMeter(used, limit, recounting = false, meter = $("#chat-context-meter")) {
  meter.hidden = true;
  meter.className = "chat-context-meter";
  meter.removeAttribute("aria-valuetext");
  if (!Number.isInteger(limit) || limit <= 0) return null;
  meter.hidden = false;
  if (!Number.isInteger(used) || used < 0 || used > limit) {
    meter.classList.add("pending");
    meter.removeAttribute("aria-valuenow");
    meter.setAttribute("aria-valuetext", "Context usage pending");
    meter.querySelector("i").style.width = "100%";
    return null;
  }
  const percent = 100 * used / limit;
  meter.classList.toggle("near", percent >= 80 && percent < 95);
  meter.classList.toggle("full", percent >= 95);
  meter.classList.toggle("recounting", recounting);
  meter.setAttribute("aria-valuenow", String(Math.min(100, Math.round(percent))));
  meter.querySelector("i").style.width = Math.min(100, Math.max(.5, percent)) + "%";
  const warning = percent >= 95 ? " Context nearly full; start a new chat soon."
    : percent >= 80 ? " Context filling; plan a new chat soon." : "";
  return {percent, warning};
}
function chatContextStatus(c, liveContext = null, contextPending = false, meter = $("#chat-context-meter")) {
  const detail = detailedChatContext(c, liveContext, contextPending, meter);
  meter.title = detail;
  if (!narrowCodingLayout.matches || (meter.hidden && (c.shared_chat_id || c.model?.startsWith("shared-")))) return detail;
  const count = c.message_count ?? c.messages.length;
  const percent = meter.hidden ? null : meter.getAttribute("aria-valuenow");
  const usage = percent === null ? "Context unavailable" : percent + "% context";
  return count + (count === 1 ? " message" : " messages") + " · " + usage +
    (meter.classList.contains("full") ? " · Nearly full" : "");
}
function detailedChatContext(c, liveContext, contextPending, meter) {
  const count = (c.message_count ?? c.messages.length) + " saved messages.";
  if (c.provider === "codex") {
    const used = liveContext?.used_tokens ?? c.last_total_tokens;
    const limit = liveContext?.context_window ?? c.context_length;
    const display = setChatContextMeter(used, limit, contextPending, meter);
    if (!display) return count + " Codex context usage unavailable.";
    const pending = contextPending ? " Tool result queued for the next context update." : "";
    return count + " Codex context: " + used.toLocaleString() + " / " +
      limit.toLocaleString() + " tokens (" + display.percent.toFixed(1) + "%)." +
      pending + display.warning;
  }
  setChatContextMeter(null, null, false, meter);
  if (c.model?.startsWith("shared-") && !chatPlacement(c))
    return count + " Cold chat: messages are saved; activate it to use a GPU slot.";
  if (c.shared_chat_id) {
    const placement = chatPlacement(c);
    if (!placement || !Number.isInteger(placement.used_tokens) || !Number.isInteger(placement.context_cap))
      return count + " Live chat context unavailable; the service may have restarted.";
    const used = placement.used_tokens, limit = placement.context_cap;
    const display = setChatContextMeter(used, limit, contextPending, meter);
    const pending = contextPending ? " Updating through the current tool/model step." : "";
    return count + " Live model context: " + used.toLocaleString() + " / " +
      limit.toLocaleString() + " tokens (" + display.percent.toFixed(1) +
      "%)." + pending + " Includes tool exchanges and unfinished turns beyond the saved messages." + display.warning;
  }
  const limit = c.context_length, used = c.last_total_tokens;
  if (!Number.isInteger(limit) || limit <= 0) {
    setChatContextMeter(null, null, false, meter);
    return count + " Context size unavailable.";
  }
  if (!Number.isInteger(used)) {
    setChatContextMeter(null, limit, false, meter);
    return count + " Saved dialogue is sent while it fits the model context; token usage unavailable.";
  }
  const display = setChatContextMeter(used, limit, contextPending, meter);
  const pending = contextPending ? " Updating through the current tool/model step." : "";
  return count + " Last request: " + used.toLocaleString() + " / " +
    limit.toLocaleString() + " tokens (" + display.percent.toFixed(1) + "%)." + pending +
    " Saved dialogue is sent while it fits." + display.warning;
}
let chatPlacements = [];
let currentChatSnapshot = null;
const codexLimitAlerts = new Map();
let codexEventSource = null;
let codexEventChat = "";
let pendingCodexCompaction = null;
let localContextRefreshInFlight = false;
let chatShowTools = true, chatVisibleToolRows = 80;
try {
  const savedToolVisibility = localStorage.getItem("desktop-show-tools");
  chatShowTools = savedToolVisibility === null ? !window.matchMedia("(max-width: 700px)").matches :
    savedToolVisibility !== "false";
} catch (e) { chatShowTools = !window.matchMedia("(max-width: 700px)").matches; }
const toolVisibility = new Map();
function syncDesktopToolVisibility(side = false) {
  const prefix = side ? "#side-" : "#chat-";
  const visible = toolVisibility.get(side ? sideId : chatId) ?? chatShowTools;
  $(prefix + "messages").classList.toggle("hide-tools", !visible);
  const button = $(prefix + "toggle-tools");
  button.textContent = visible ? "Hide tools" : "Show tools";
  button.setAttribute("aria-pressed", String(!visible));
}
function applyDesktopToolPagination(transcript = $("#chat-messages")) {
  const side = transcript.id === "side-messages";
  transcript.querySelector(".chat-tool-history-more")?.remove();
  const rows = [...transcript.querySelectorAll(".chat-tool-disclosure")];
  rows.forEach((row) => row.classList.remove("older-tool"));
  const hiddenCount = Math.max(0, rows.length - (side ? sideVisibleToolRows : chatVisibleToolRows));
  rows.slice(0, hiddenCount).forEach((row) => row.classList.add("older-tool"));
  if (!hiddenCount) return;
  const more = document.createElement("button"); more.type = "button";
  more.className = "act chat-tool-history-more";
  more.textContent = "Show earlier activity (" + hiddenCount + ")";
  more.onclick = () => {
    if (side) sideVisibleToolRows += 80;
    else chatVisibleToolRows += 80;
    applyDesktopToolPagination(transcript);
  };
  transcript.insertBefore(more, transcript.firstChild);
}
function toggleChatTools(side) {
  const id = side ? sideId : chatId;
  const other = side ? chatId : sideId;
  if (other && !toolVisibility.has(other)) toolVisibility.set(other, chatShowTools);
  chatShowTools = !(toolVisibility.get(id) ?? chatShowTools);
  toolVisibility.set(id, chatShowTools);
  try { localStorage.setItem("desktop-show-tools", String(chatShowTools)); } catch (e) { /* private window */ }
  syncDesktopToolVisibility(side);
}
$("#chat-toggle-tools").onclick = () => toggleChatTools(false);
$("#side-toggle-tools").onclick = () => toggleChatTools(true);
function watchCodexEvents(id) {
  if (codexEventChat === id && codexEventSource && codexEventSource.readyState !== EventSource.CLOSED) return;
  if (codexEventSource) codexEventSource.close();
  codexEventSource = null; codexEventChat = "";
  if (!id) return;
  const source = new EventSource(dashboardApiUrl("chat/conversations/" + encodeURIComponent(id) + "/agent/events"));
  codexEventSource = source; codexEventChat = id;
  source.onmessage = () => {
    if (source !== codexEventSource) return;
    if (!document.hidden && chatId === id && isCodexChoice(chatBoundModel)) refreshCodexApprovals(id);
  };
  source.onerror = () => { if (codexEventSource === source) nextRecovery = 0; };
}
async function refreshLocalContextMeter(id, pending = false) {
  if (localContextRefreshInFlight || !id || chatId !== id || isCodexChoice(chatBoundModel)) return;
  localContextRefreshInFlight = true;
  try {
    const options = await api("chat/options?include_providers=false");
    chatPlacements = options.chat_placements || [];
    if (chatId === id && currentChatSnapshot)
      $("#chat-status").textContent = chatContextStatus(currentChatSnapshot, null, pending);
  } catch (e) { /* The active turn or recovery poll will report a durable failure. */ }
  finally { localContextRefreshInFlight = false; }
}
function updateCodexLimitAlert(rateLimits, target = $("#chat-limit-alert")) {
  if (!rateLimits || typeof rateLimits !== "object") { target.hidden = true; return; }
  const messages = [], notifications = [];
  let level = "warn";
  for (const slot of ["primary", "secondary"]) {
    const usage = rateLimits[slot];
    if (!Number.isFinite(usage?.usedPercent) || usage.usedPercent < 0) continue;
    const reset = subscriptionResetTime(usage.resetsAt);
    if (reset && usage.resetsAt * 1000 <= Date.now()) continue;
    const remaining = Math.max(0, 100 - usage.usedPercent);
    const severity = remaining <= 10 ? "bad" : remaining <= 25 ? "warn" : "";
    if (!severity) continue;
    if (severity === "bad") level = "bad";
    const label = subscriptionWindowLabel(usage.windowDurationMins, slot).toLowerCase();
    const amount = remaining.toLocaleString(undefined, {maximumFractionDigits: 1});
    const message = "Codex " + label + " allowance: " + amount + "% remaining. " +
      (reset ? "Resets " + reset + "." : "Reset time unavailable.");
    messages.push(message);
    const key = [label, usage.resetsAt, severity].join(":");
    if (!codexLimitAlerts.has(key)) {
      codexLimitAlerts.set(key, true);
      notifications.push(message);
    }
  }
  if (!messages.length) { target.hidden = true; return; }
  target.className = "line " + level;
  const text = messages.join(" ");
  if (target.textContent !== text) target.textContent = text;
  target.hidden = false;
  if (notifications.length) toast(notifications.join(" "), level);
}
function chatPlacement(c) {
  if (!c?.shared_chat_id || !c.shared_instance_id) return null;
  return chatPlacements.find((p) => p.model_id === c.model && p.chat_id === c.shared_chat_id &&
    p.instance_id === c.shared_instance_id) || null;
}
function placementLabel(c) {
  const placement = chatPlacement(c);
  if (!placement) return c?.shared_chat_id ? "Chat context unavailable" : "";
  return (c.shared_chat_id === "main" ? "Main chat" : "Additional chat") +
    " · GPU " + placement.gpu_ids.join(", ") +
    " · retained while the rig service stays loaded";
}
const selectedChats = new Map();
let chatId = "";
syncDesktopToolVisibility();
let chatNoSelection = false;
let chatBusy = false;
let chatLoadInfo = new Map();
let chatOptions = null, chatSavedConversations = [];
let chatListCached = false, chatOptionsAt = 0, chatOptionsRequest = null;
let chatProviders = null, chatProvidersAt = 0, chatProvidersRequest = null;
const chatSnapshots = new Map();
const chatScrollPositions = new Map();
function chatScrollContainer(box) {
  return narrowChatLayout.matches && box.closest("#tab-chat") ? document.scrollingElement : box;
}
function saveChatScroll() {
  const box = $("#chat-messages");
  if (!displayedChatId || !box.clientHeight) return;
  chatScrollPositions.set(displayedChatId, captureTranscriptPosition(box));
}
function transcriptAtBottom(scroller) {
  return scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight <= 24;
}
function captureTranscriptPosition(box) {
  const scroller = chatScrollContainer(box);
  const viewportTop = scroller === box ? box.getBoundingClientRect().top : 0;
  const atBottom = transcriptAtBottom(scroller);
  const anchor = atBottom ? null : Array.from(box.querySelectorAll("[data-chat-scroll-key]"))
    .find((message) => message.getBoundingClientRect().bottom > viewportTop);
  return {
    atBottom, top: scroller.scrollTop, key: anchor?.dataset.chatScrollKey,
    offset: anchor ? anchor.getBoundingClientRect().top - viewportTop : 0,
  };
}
function restoreChatScroll(id) {
  restoreTranscriptPosition($("#chat-messages"), chatScrollPositions.get(id));
}
function restoreTranscriptPosition(box, position) {
  if (!box.clientHeight) return;
  const scroller = chatScrollContainer(box);
  if (!position || position.atBottom) {
    scroller.scrollTop = scroller.scrollHeight;
    return;
  }
  const anchor = position.key && Array.from(box.querySelectorAll("[data-chat-scroll-key]"))
    .find((message) => message.dataset.chatScrollKey === position.key);
  const viewportTop = scroller === box ? box.getBoundingClientRect().top : 0;
  scroller.scrollTop = anchor
    ? scroller.scrollTop + anchor.getBoundingClientRect().top - viewportTop - position.offset
    : position.top;
}
const expandedTranscripts = new Set();
function transcriptQuery(id) {
  return expandedTranscripts.has(id) ? "" : "?recent=true";
}
function recentTranscript(c) {
  // During a rolling upgrade a server can still return the full transcript.
  if (expandedTranscripts.has(c.id) || c.messages.length <= 16) return c;
  const messages = c.messages.slice(-16);
  const visible = row => row.created_at >= messages[0].created_at;
  return {...c, messages, message_count: c.messages.length,
    historical_turns: (c.historical_turns || []).filter(visible), events: (c.events || []).filter(visible)};
}
const unconfirmedClaudeDrafts = new Map();
function reconcileClaudeDraft(conversation) {
  const pending = unconfirmedClaudeDrafts.get(conversation.id);
  const turn = conversation.last_turn;
  if (!pending || !turn?.id || turn.id === pending.previousId) return;
  unconfirmedClaudeDrafts.delete(conversation.id);
  if (turn.prompt !== pending.prompt || !["running", "completed"].includes(turn.state)) return;
  if (chatDrafts.get(conversation.id)?.trim() !== pending.prompt) return;
  clearSentText(conversation.id);
}
function rememberChatSnapshot(conversation) {
  reconcileClaudeDraft(conversation);
  chatSnapshots.delete(conversation.id);
  chatSnapshots.set(conversation.id, conversation);
  if (chatSnapshots.size > 6) {
    const oldest = chatSnapshots.keys().next().value;
    chatSnapshots.delete(oldest);
    expandedTranscripts.delete(oldest);
    codexActivityCache.delete(oldest);
  }
}
async function readTranscript(path, id, timeout) {
  // Retry only idempotent reads. Never merge an incomplete response into the cache.
  for (let attempt = 0; attempt < 2; attempt++) {
    try {
      const data = await api(path, undefined, timeout);
      if (data?.id === id && Array.isArray(data.messages) && Array.isArray(data.events)) return data;
    } catch (error) {
      if (error.status) throw error;
    }
  }
  throw new Error("Chat download was incomplete. Check your connection and reopen the chat.");
}
async function fetchChatSnapshot(id) {
  const path = "chat/conversations/" + encodeURIComponent(id);
  const cached = chatSnapshots.get(id);
  if (!cached?._history_token || (cached.message_count && expandedTranscripts.has(id)))
    return recentTranscript(await readTranscript(path + (transcriptQuery(id) || "?recent=false") +
      "&compact_images=true", id, 30000));
  const cursor = new URLSearchParams({
    after_message_id: cached.messages.at(-1)?.id || 0,
    after_event_id: cached.events.at(-1)?.id || 0,
    history_token: cached._history_token, turn_token: cached._turn_token, compact_images: "true"
  });
  const update = await readTranscript(path + "/delta?" + cursor, id, 20000);
  return {...cached, ...update,
    ...(cached.message_count ? {message_count: cached.message_count + update.messages.length} : {}),
    messages: cached.messages.concat(update.messages),
    events: cached.events.concat(update.events),
    historical_turns: update.history_changed ? update.historical_turns : cached.historical_turns,
    last_turn: update.turn_changed ? update.last_turn : cached.last_turn};
}
function chatSnapshotChanged(previous, next) {
  return !previous || previous.id !== next.id || previous.updated_at !== next.updated_at ||
    previous.messages.length !== next.messages.length || previous.events.length !== next.events.length ||
    previous.auto_continue?.state !== next.auto_continue?.state ||
    JSON.stringify(previous.task_watches || []) !== JSON.stringify(next.task_watches || []) ||
    previous.anchor_state !== next.anchor_state || previous.model !== next.model || previous.thread_id !== next.thread_id ||
    previous._history_token !== next._history_token || previous._turn_token !== next._turn_token;
}
const narrowChatLayout = window.matchMedia("(max-width: 760px)");
function setMobileChatSidebar(open) {
  const shell = $("#chat-shell"), button = $("#chat-mobile-sidebar-toggle");
  shell.classList.toggle("mobile-sidebar-open", !!open);
  button.setAttribute("aria-expanded", String(!!open));
  button.textContent = open ? "Back to chat" : "Chats";
}
$("#chat-mobile-sidebar-toggle").onclick = () =>
  setMobileChatSidebar(!$("#chat-shell").classList.contains("mobile-sidebar-open"));
narrowChatLayout.addEventListener("change", (event) => {
  if (!event.matches) setMobileChatSidebar(false);
  else if (!chatId) setMobileChatSidebar(true);
});
function sharedCapacity(loaded) {
  if (loaded?.kind !== "shared" || !Number.isInteger(loaded.available_chat_slots) ||
      loaded.available_chat_slots < 0 || !Number.isInteger(loaded.capacity_context_tokens) ||
      loaded.capacity_context_tokens < 1) return null;
  return loaded.available_chat_slots;
}
function renderLoadedChatModels() {
  const box = $("#chat-loaded");
  const loaded = chatOptions?.loaded_models || [];
  const slots = $("#chat-hot-slots");
  if (!loaded.length) { box.textContent = chatOptions?.rig_available ? "No chat model loaded." : "Rig status unavailable.";
    slots.replaceChildren(); return; }
  box.innerHTML = loaded.map((m) => {
    const places = (chatOptions.chat_placements || []).filter((p) => p.model_id === m.id);
    const saved = chatSavedConversations.filter((c) => c.model === m.id).length;
    const cards = m.gpu_ids?.length ? m.gpu_ids : [...new Set(places.flatMap((p) => p.gpu_ids || []))];
    const live = m.live_chats || places.length;
    const details = [];
    if (m.id !== m.model) details.push(m.id);
    if (live) details.push(`${live} live ${live === 1 ? "chat" : "chats"}`);
    if (cards.length) details.push(`GPU ${cards.join(", ")}`);
    if (m.reserved_context_tokens) details.push(`${m.reserved_context_tokens} context tokens reserved`);
    if (m.occupied_context_tokens) details.push(`${m.occupied_context_tokens} occupied`);
    if (saved) details.push(`${saved} saved ${saved === 1 ? "conversation" : "conversations"}`);
    if (m.kind === "shared" && sharedCapacity(m) === null) details.push("new chat capacity unconfirmed");
    if (!details.length) details.push("Loaded; no active chat");
    return `<div class="chat-loaded-item"><b>${esc(m.model)}</b><small>${esc(details.join(" · "))}</small>` +
      (hasDashboardPermission("model-control") ?
        `<button class="act" type="button" data-unload-chat-model="${esc(m.id)}"` +
        ` data-instance="${esc(m.service_instance_id || "")}">Unload model</button>` : "") + `</div>`;
  }).join("");
  const hot = chatOptions.hot_chats || [];
  slots.innerHTML = loaded.filter((m) => m.kind === "shared").map((m) => {
    const chats = hot.filter((c) => c.model_id === m.id).sort((a, b) =>
      (a.chat_id === "main" ? -1 : b.chat_id === "main" ? 1 : (a.gpu_ids[0] || 0) - (b.gpu_ids[0] || 0)));
    const free = sharedCapacity(m);
    const heading = free === null ? `${chats.length} hot · free capacity unknown` :
      `${chats.length} hot · ${free} more at ${m.capacity_context_tokens.toLocaleString()} tokens each`;
    const occupied = chats.map((c, index) => {
      const working = c.working || busyChats.has(c.conversation_id);
      return `<div class="chat-slot"><b>Slot ${index + 1} · ${esc(conversationName(c))}</b>` +
        `<small>GPU ${esc(c.gpu_ids.join(", "))} · ${c.working === null ? "status unknown" : working ?
          "working" : c.chat_id === "main" ? "idle · main slot pinned" : "idle"} · ` +
          `${esc(c.context_cap || "?")} tokens reserved · ${esc(c.used_tokens || 0)} occupied</small>` +
        (hasDashboardPermission("model-control") && c.parkable && !working ? `<button class="act" type="button" data-park-chat="${esc(c.conversation_id)}"` +
          ` data-instance="${esc(c.instance_id)}" data-runtime-chat="${esc(c.chat_id)}">Park chat</button>` : "") +
        `</div>`;
    }).join("");
    return `<div class="chat-slot-group"><h3>${esc(m.model)}</h3><small>${esc(heading)}</small>` +
      occupied + `<small>Orchestration checks placement for each request.</small></div>`;
  }).join("");
  slots.querySelectorAll("[data-park-chat]").forEach((button) => button.onclick = async () => {
    const target = button.dataset.parkChat;
    if (!confirm("Park this idle chat and free its GPU slot? Saved messages will remain available.")) return;
    button.disabled = true;
    try {
      await api("chat/conversations/" + encodeURIComponent(target) + "/park", {
        expected_instance_id: button.dataset.instance, expected_chat_id: button.dataset.runtimeChat});
      toast("Chat parked. Its saved messages can be activated later.", "good");
      if (target === chatId) await openChat(target, false);
      await loadChat();
    } catch (error) { toast("Could not park chat: " + error.message, "bad"); button.disabled = false; }
  });
  box.querySelectorAll("[data-unload-chat-model]").forEach((button) => button.onclick = async () => {
    const model = button.dataset.unloadChatModel;
    const loadedModel = loaded.find((item) => item.id === model);
    if (!loadedModel || !confirm(`Unload ${loadedModel.model}?\n\nLive model contexts will stop. Saved conversations remain available.`)) return;
    button.disabled = true;
    try {
      await api("chat/loaded-model/unload", {model,
        expected_loaded: loaded.map((item) => item.id),
        expected_instance_id: loadedModel.service_instance_id || null});
      toast(`${loadedModel.model} unloaded.`, "good"); await loadChat();
    } catch (error) { toast("Could not unload model: " + error.message, "bad"); button.disabled = false; }
  });
}
function renderAgentCapacity(data) {
  const box = $("#chat-agent-capacity");
  const candidates = data?.candidates || [];
  const reservations = candidates.flatMap((c) => (c.active_reservations || []).map((r) => ({candidate: c, ...r})));
  const active = candidates.reduce((total, c) => total + (Number(c.active_children) || 0), 0);
  const slots = candidates.filter((c) => c.loaded && Number.isInteger(c.available_worker_slots))
    .reduce((total, c) => total + c.available_worker_slots, 0);
  const observed = candidates.some((c) => c.loaded && Number.isInteger(c.available_worker_slots));
  const summary = active ? `${active} active local ${active === 1 ? "agent" : "agents"}` : "No local agents active";
  box.innerHTML = `<div class="chat-loaded-item"><b>Local agents</b><small>${summary}` +
    (observed ? ` · ${slots} worker ${slots === 1 ? "slot" : "slots"} available` : "") + `</small></div>` +
    reservations.map((r) =>
      `<div class="chat-slot"><b>${esc(r.chat_id)}</b><small>GPU ${esc((r.placement?.gpus || []).join(", "))}` +
      ` · ${esc(r.context_capacity)} tokens reserved · ${esc(r.occupied_tokens || 0)} occupied` +
      ` · ${esc(r.reserved_mib || "?")} MiB</small>` +
      (hasDashboardPermission("model-control") ? `<button class="act" type="button" data-release-agent="${esc(r.route)}"` +
      ` data-instance="${esc(r.service_instance_id)}" data-reservation="${esc(r.reservation_id)}">Release agent</button>` : "") + `</div>`).join("");
  box.querySelectorAll("[data-release-agent]").forEach((button) => button.onclick = async () => {
    if (!confirm("Release this agent context? Any task using it will stop.")) return;
    button.disabled = true;
    try {
      await managerApi("agent-routes/release", {parent_route: "cloud/codex",
        route: button.dataset.releaseAgent, service_instance_id: button.dataset.instance,
        reservation_id: button.dataset.reservation});
      toast("Agent context released.", "good");
      await loadChat();
    } catch (error) { toast("Could not release agent: " + error.message, "bad"); button.disabled = false; }
  });
}
function renderModelAvailability() {
  const selected = $("#chat-model").value;
  const loaded = chatOptions?.loaded_models || [];
  const selectedLoaded = loaded.find((m) => m.id === selected);
  const info = chatLoadInfo.get(selected);
  const name = selectedLoaded?.model || info?.model || selected || "No model selected";
  const free = sharedCapacity(selectedLoaded);
  let message;
  if (!selected) message = "Choose a model to see whether it is ready.";
  else if (isCodexChoice(selected)) message = "Codex is ready through its configured Cloud connection.";
  else if (selected === "Claude") message = "Claude is ready through its API connection.";
  else if (selected.startsWith("local-endpoint/")) message = "Use an Orchestration model in a new conversation.";
  else if (selected.startsWith("openrouter/")) message = "OpenRouter is ready through its configured API connection.";
  else if (info?.rig) message = `${name} on ${info.rig} via ${info.host.split(".")[0]}. Text only. ${info.ready ? "Ready." : "The rig checks capacity when you start a chat."}`;
  else if (selectedLoaded?.kind === "shared")
    message = free === null ? `${name} is loaded. New chat capacity is unconfirmed.` :
      `${name} is loaded. ${free} more chats at ${selectedLoaded.capacity_context_tokens.toLocaleString()} tokens each. Placement is checked on request.`;
  else if (selected === chatBoundModel && bootPending(chatId)) message = "Waiting for Orchestration to confirm readiness.";
  else if (selectedLoaded || info?.ready) message = `${name} is loaded and ready.`;
  else if (!chatOptions?.rig_available) message = `${name} is cold. The rig is currently unavailable.`;
  else if (chatOptions?.rig_busy) {
    const names = loaded.map((m) => m.model || m.id).join(", ");
    const foreign = loaded.some((m) => !chatLoadInfo.has(m.id));
    message = foreign
      ? `${name} is cold. ${names || "Other work"} currently uses the rig and must be released from the Fleet tab first.`
      : `${name} is cold. ${names || "Other work"} currently uses the rig; starting it will ask before replacing that load.`;
  } else message = `${name} is cold. The rig is available to load it.`;
  $("#chat-rig-summary").textContent = message;
  const live = loaded.reduce((total, m) => total + (Number(m.live_chats) || 0), 0);
  $("#chat-runtime-summary").textContent = loaded.length
    ? `${loaded.length} loaded ${loaded.length === 1 ? "model" : "models"} · ${live ? `${live} live ${live === 1 ? "chat" : "chats"}` : "no live chats"}`
    : "Rig details · no chat models loaded";
}
function updateChatSwitchUI() {
  const selected = $("#chat-model").value;
  const changing = hasDashboardPermission("model-control") && !!chatId && !!selected && selected !== chatBoundModel &&
    !isCodexChoice(selected) && !isCodexChoice(chatBoundModel);
  $("#chat-switch").hidden = !changing;
  const loaded = (chatOptions?.loaded_models || []).filter((m) => m.id !== selected);
  const active = loaded.reduce((n, m) => n + (m.live_chats || 0), 0);
  const foreign = loaded.some((m) => !chatLoadInfo.has(m.id));
  const saved = chatSavedConversations.filter((c) => c.model === chatBoundModel).length;
  const warning = $("#chat-switch-warning");
  const needsRestore = hasDashboardPermission("model-control") && !!chatId && chatBoundModel && !isCodexChoice(chatBoundModel) &&
    (!chatLoadInfo.get(chatBoundModel)?.ready ||
     (chatBoundModel.startsWith("shared-") && !chatPlacement(currentChatSnapshot)));
  $("#chat-restore").hidden = !needsRestore;
  warning.hidden = !changing;
  $("#chat-switch").disabled = foreign;
  if (changing) warning.textContent = `${saved} saved ${saved === 1 ? "conversation uses" : "conversations use"} ` +
    `${chatBoundModel}. ${foreign ? "A non-chat rig model is loaded; release it from Fleet before switching. " :
      loaded.length ? `${active || "Some"} live chat ${active === 1 ? "context" : "contexts"} ` +
      `will reset when ${selected} loads. ` : ""}` +
    "Saved messages stay here; the new model receives their text on the next turn, up to its context limit.";
}
function loadDuration(seconds) {
  const rounded = Math.max(0, Math.round(seconds));
  if (rounded >= 3600) return Math.floor(rounded / 3600) + "h " + Math.floor((rounded % 3600) / 60) + "m";
  return rounded < 60 ? rounded + "s" : Math.floor(rounded / 60) + "m" + (rounded % 60 ? " " + (rounded % 60) + "s" : "");
}
function loadEstimate(model) {
  const info = chatLoadInfo.get(model) || {};
  if (info.ready) return 10;
  try {
    const samples = JSON.parse(localStorage.getItem("dash-load-times-" + model) || "[]")
      .filter((n) => Number.isFinite(n) && n > 0 && n <= 900).sort((a, b) => a - b);
    if (samples.length) return samples[Math.floor(samples.length / 2)];
  } catch (e) { /* Storage may be disabled. */ }
  return Number.isFinite(info.load_estimate_seconds) && info.load_estimate_seconds > 0
    ? info.load_estimate_seconds : null;
}
function recordLoadTime(model, seconds) {
  if (!Number.isFinite(seconds) || seconds < 5 || seconds > 900) return;
  try {
    const key = "dash-load-times-" + model;
    const samples = JSON.parse(localStorage.getItem(key) || "[]");
    localStorage.setItem(key, JSON.stringify([...samples.filter((n) => Number.isFinite(n)), seconds].slice(-5)));
  } catch (e) { /* Storage may be disabled. */ }
}
function loadingText(model, started) {
  const elapsed = Math.round((Date.now() - started) / 1000), estimate = loadEstimate(model);
  if (!estimate) return "Loading " + model + " - " + loadDuration(elapsed) + " elapsed - Est. learning from first load";
  const remaining = estimate - elapsed;
  return "Loading " + model + " - " + loadDuration(elapsed) + " elapsed - Est. ~" +
    loadDuration(estimate) + " total" + (remaining > 0 ? " (~" + loadDuration(remaining) + " left)" : " (longer than estimate)");
}
function bootText(name, elapsed, estimate, sample) {
  const phases = {queued: "Queued", waiting: "Waiting for capacity", starting: "Starting runtime",
    loading: "Loading model", preparing_tables: "Preparing tables", ready: "Confirming chat readiness"};
  const label = phases[sample?.state] || "Waiting for Orchestration";
  const measured = sample?.percent;
  const percent = Number.isFinite(measured) && measured >= 0 && measured < 100
    ? " · " + Math.floor(measured) + "%"
    : estimate > 0 && elapsed < estimate ? " · estimated " + Math.floor(100 * elapsed / estimate) + "%"
    : estimate > 0 ? " · longer than estimated" : "";
  return name + " · " + label + percent + " · " + loadDuration(elapsed) + " elapsed";
}
let chatBoundModel = "";
const isCodexChoice = (value) => value === "Codex" || value === "Codex API";
const canStopAgent = (model) => (isCodexChoice(model) || model === "Claude Code") &&
  hasDashboardPermission("interrupt");
let displayedChatId = "", chatOpening = 0, chatListOpening = 0, activeChatWorkspace = null;
const busyChats = new Set();
const codexActivityCache = new Map();
function mergeCodexActivity(id, turn, events) {
  const turnId = turn?.id || "";
  const startedAt = Date.parse(turn?.created_at);
  const prior = codexActivityCache.get(id);
  const merged = new Map();
  // Use stable event identities. Polls repeat the recent event window.
  for (const event of [...(prior?.turnId === turnId ? prior.events : []), ...(events || [])]) {
    // A poll during thread/resume can still carry the previous turn's event window.
    // Both timestamps come from Gateway. Keep undated events from older servers.
    if (Date.parse(event.received_at) < startedAt) continue;
    const key = event.item?.id || JSON.stringify(event);
    merged.set(key, event);
  }
  const result = [...merged.values()];
  codexActivityCache.set(id, {turnId, events: result});
  return result;
}
const chatDrafts = new Map();
const chatImageDrafts = new Map();
let chatImages = [];
let chatImageWarning = "";
const chatFileDrafts = new Map();
let chatFiles = [];
let uploadedFiles = [];
let openChatTabs = (() => { try { return JSON.parse(localStorage.getItem("dash-chat-tabs") || "[]"); } catch (e) { return []; } })();
let codexConnected = false;
let chatEnterSends = (() => { try { return localStorage.getItem("dash-chat-enter-sends") !== "false"; }
  catch (e) { return true; } })();
$("#side-enter-send").checked = $("#chat-enter-send").checked = chatEnterSends;
$("#side-enter-send").onchange = $("#chat-enter-send").onchange = (event) => {
  chatEnterSends = event.target.checked;
  $("#side-enter-send").checked = $("#chat-enter-send").checked = chatEnterSends;
  try { localStorage.setItem("dash-chat-enter-sends", String(chatEnterSends)); } catch (e) { /* private window */ }
};
const modelCatalogs = new Map(), modelRequests = new Map(), sideSettingsSaving = new Set();
// Alignment alone cannot keep a menu inside a resized split pane.
function fitPickerMenu(picker) {
  const menu = picker.querySelector(".chat-picker-menu");
  menu.style.translate = "";
  if (!picker.open || matchMedia("(max-width: 700px)").matches) return;
  const bounds = picker.closest("form").getBoundingClientRect();
  const rect = menu.getBoundingClientRect();
  const shift = Math.max(bounds.left - rect.left, Math.min(0, bounds.right - rect.right));
  if (shift) menu.style.translate = shift + "px";
}
for (const picker of document.querySelectorAll(".chat-toolbar .chat-picker")) {
  picker.ontoggle = () => fitPickerMenu(picker);
}
const pickerResize = new ResizeObserver(entries => {
  for (const {target} of entries) target.querySelectorAll(".chat-picker[open]").forEach(fitPickerMenu);
});
pickerResize.observe(sideForm);
pickerResize.observe($("#chat-form"));
function modelAuth(model) { return model === "Codex API" ? "api" : model === "Claude Code" ? "claude" : "subscription"; }
// Claude Code shares the Codex model and effort pickers and image attachments.
const isClaudeCode = (model) => model === "Claude Code";
const readsImages = (model) => isCodexChoice(model) || isClaudeCode(model);
const IMAGE_HINT = "This model cannot read images. Start a Codex or Claude chat to send a picture.";
let codexModelChoice = null, codexEffortChoice = null, codexReviewerChoice = "user", codexAccessChoice = "local";
let localAccessChoice = "local", localAccessSaving = false;
let codexSettingsPending = Promise.resolve();
let codexSettingSaving = false;
function selectedCodexModel(choice = codexModelChoice, models = modelCatalogs.get(modelAuth($("#chat-model").value)) || []) {
  if (choice) return models.find((item) => item.model === choice);
  return models.find((item) => item.isDefault) || models[0];
}
function pickerButton(menu, label, detail, checked, disabled, action) {
  const button = document.createElement("button"); button.type = "button";
  button.textContent = label; button.setAttribute("aria-checked", checked ? "true" : "false");
  button.disabled = !!disabled;
  if (detail) { const small = document.createElement("small"); small.textContent = detail; button.append(small); }
  button.onclick = action; menu.append(button);
}
function renderCodexControls() {
  renderComposerControls("#chat-", {
    model: $("#chat-model").value, bound: chatBoundModel, id: chatId, chatBusy,
    localAccessSaving, codexSettingSaving, localAccessChoice, codexAccessChoice,
    codexReviewerChoice, codexModelChoice, codexEffortChoice, selectSetting: selectCodexSetting,
  });
}
function renderSideControls(c) {
  const saving = sideSettingsSaving.has(c.id);
  renderComposerControls("#side-", {
    model: c.model, bound: c.model, id: c.id, chatBusy: c.last_turn?.state === "running",
    localAccessSaving: saving, codexSettingSaving: saving, localAccessChoice: c.local_access || "local",
    codexAccessChoice: c.codex_access || "local", codexReviewerChoice: c.codex_reviewer || "user",
    codexModelChoice: c.codex_model || null, codexEffortChoice: c.codex_effort || null,
    selectSetting: selectSideSetting,
  });
}
function renderComposerControls(prefix, {model, bound, id, chatBusy, localAccessSaving, codexSettingSaving,
    localAccessChoice, codexAccessChoice, codexReviewerChoice, codexModelChoice, codexEffortChoice, selectSetting}) {
  const get = name => $(prefix + name);
  const cloud = isCodexChoice(model);
  const claudeCode = model === "Claude Code" || bound === "Claude Code";
  const codexModels = modelCatalogs.get(modelAuth(model)) || [];
  get("codex-controls").hidden = !cloud && !isClaudeCode(model);
  get("local-controls").hidden = cloud || !id || isCodexChoice(bound)
    || bound === "Claude" || bound.startsWith("openrouter/") || bound.startsWith("local-endpoint/");
  const localLabels = {workspace: "Workspace bound", local: "Local", full: "Full"};
  const localDetails = claudeCode && claudeNativeAccess ? {
    workspace: "Use file tools only inside the selected project",
    local: "Host files, shell, network and CLI servers without approval prompts",
    full: "Also load project settings, hooks and MCP servers without approval prompts",
  } : claudeCode ? {
    workspace: "Use file tools only inside the selected project",
    local: "Read registered projects without shell or WebFetch",
    full: "Enable Claude command, web, and full host file tools",
  } : {
    workspace: "Read selected workspace and use status tools",
    local: "Run commands on the Pi, rig, and CPU workers",
    full: "Also target devices on the configured private network",
  };
  get("local-access-summary").textContent = localLabels[localAccessChoice] || "Local";
  get("local-access-menu").querySelectorAll("[data-local-access]").forEach((button) => {
    button.querySelector("small").textContent = localDetails[button.dataset.localAccess];
    button.setAttribute("aria-checked", button.dataset.localAccess === localAccessChoice ? "true" : "false");
    button.disabled = chatBusy || localAccessSaving;
  });
  const guarded = !claudeCode && !get("local-controls").hidden;
  get("read-only").hidden = !guarded;
  get("access-picker").hidden = !hasDashboardPermission("settings");
  get("local-access-picker").hidden = guarded || !hasDashboardPermission("settings");
  get("permission-picker").hidden = !hasDashboardPermission("settings") || tab === "chat" || codexAccessChoice !== "workspace";
  if (isClaudeCode(model)) {
    // Access lives in the local picker; only model and effort apply. No choice keeps the CLI default.
    get("access-picker").hidden = get("permission-picker").hidden = true;
    const chosen = codexModels.find(item => item.model === codexModelChoice);
    const accountDefault = codexModels.find(item => item.isDefault);
    const defaultName = accountDefault ? accountDefault.displayName + " (default)" : "Claude CLI default";
    get("codex-model-summary").textContent = chosen?.displayName || defaultName;
    codexSettingSaving ||= !canSaveClaudeSettings();
    get("codex-effort-summary").textContent = codexEffortChoice
      ? codexEffortChoice[0].toUpperCase() + codexEffortChoice.slice(1) : "Default effort";
    const modelMenu = get("codex-model-menu"); modelMenu.replaceChildren();
    pickerButton(modelMenu, defaultName, "Follow the Claude account default", !chosen, codexSettingSaving,
      () => selectSetting("model", null));
    for (const item of codexModels) pickerButton(modelMenu, item.displayName, "Latest " + item.displayName + " release",
      item.model === chosen?.model, codexSettingSaving, () => selectSetting("model", item.model));
    const effortMenu = get("codex-effort-menu"); effortMenu.replaceChildren();
    pickerButton(effortMenu, "Default effort", "Model default", !codexEffortChoice, codexSettingSaving,
      () => selectSetting("effort", null));
    for (const option of (chosen || codexModels[0])?.supportedReasoningEfforts || []) {
      const value = option.reasoningEffort;
      pickerButton(effortMenu, value[0].toUpperCase() + value.slice(1), option.description,
        value === codexEffortChoice, codexSettingSaving, () => selectSetting("effort", value));
    }
    return;
  }
  if (!cloud) return;
  codexSettingSaving ||= !canSaveCodexModel();
  get("access-summary").textContent = codexAccessChoice === "workspace" ? "Workspace bound" : "Local + Full";
  get("access-menu").querySelectorAll("[data-access]").forEach((button) =>
    { button.setAttribute("aria-checked", button.dataset.access === codexAccessChoice ? "true" : "false");
      button.disabled = codexSettingSaving; });
  const chosen = selectedCodexModel(codexModelChoice, codexModels);
  get("permission-summary").textContent = codexReviewerChoice === "auto_review" ? "Approve for me" : "Ask for approval";
  get("permission-menu").querySelectorAll("[data-reviewer]").forEach((button) =>
    { button.setAttribute("aria-checked", button.dataset.reviewer === codexReviewerChoice ? "true" : "false");
      button.disabled = codexSettingSaving; });
  get("codex-model-summary").textContent = chosen?.displayName ||
    (codexModelChoice ? codexModelChoice + " (unavailable)" : "Codex default");
  const effort = codexEffortChoice || chosen?.defaultReasoningEffort;
  get("codex-effort-summary").textContent = effort ? effort[0].toUpperCase() + effort.slice(1) : "Default effort";
  const modelMenu = get("codex-model-menu"); modelMenu.replaceChildren();
  if (!codexModels.length) pickerButton(modelMenu, "Loading Codex models...", "", false, true, null);
  for (const item of codexModels) pickerButton(modelMenu, item.displayName || item.model,
    item.model + (item.isDefault ? " · recommended" : ""), item.model === chosen?.model,
    codexSettingSaving,
    () => selectSetting("model", item.model));
  const effortMenu = get("codex-effort-menu"); effortMenu.replaceChildren();
  for (const option of chosen?.supportedReasoningEfforts || []) {
    const value = option.reasoningEffort;
    pickerButton(effortMenu, value[0].toUpperCase() + value.slice(1), option.description,
      value === effort, codexSettingSaving, () => selectSetting("effort", value));
  }
  if (!effortMenu.childElementCount) pickerButton(effortMenu, "No effort options", "", false, true, null);
}
async function loadCodexModels(model = $("#chat-model").value) {
  const auth = modelAuth(model);
  if (modelCatalogs.has(auth)) return;
  if (modelRequests.has(auth)) return modelRequests.get(auth);
  const request = api(auth === "claude" ? "chat/claude/models" : "chat/codex/models?auth=" + auth).then((result) => {
    modelCatalogs.set(auth, result.models || []);
    renderCodexControls();
    if (sideSnapshot) renderSideControls(sideSnapshot);
  }).catch((error) => { toast((auth === "claude" ? "Claude" : "Codex") + " models unavailable: " + error.message, "bad"); })
    .finally(() => modelRequests.delete(auth));
  modelRequests.set(auth, request);
  return request;
}
async function selectSideSetting(kind, value) {
  const c = sideSnapshot;
  if (!c || c.id !== sideId || sideSettingsSaving.has(c.id)) return;
  const local = kind === "localAccess", claude = !local && isClaudeCode(c.model);
  if (local && c.last_turn?.state === "running") return;
  const body = local ? {access: value} : claude ? {model: c.codex_model || null, effort: c.codex_effort || null, [kind]: value}
    : {model: c.codex_model || null, effort: c.codex_effort || null,
    reviewer: c.codex_reviewer || "user", access: c.codex_access || "local", [kind]: value};
  if (kind === "model" && !claude) {
    const selected = selectedCodexModel(value, modelCatalogs.get(modelAuth(c.model)) || []);
    if (!selected?.supportedReasoningEfforts?.some(option => option.reasoningEffort === body.effort))
      body.effort = selected?.defaultReasoningEffort || null;
  }
  sideForm.querySelectorAll("details").forEach(picker => { picker.open = false; });
  sideSettingsSaving.add(c.id);
  renderSideControls(c);
  try {
    if (!local && !claude) await postCodexSettings(c.id, body);
    else await api("chat/conversations/" + encodeURIComponent(c.id) +
      (local ? "/local/access" : "/claude/settings"), body);
    if (sideId === c.id) {
      sideRequest = null;
      sideSnapshot = {...sideSnapshot, ...(local ? {local_access: value} : {
        codex_model: body.model, codex_effort: body.effort, codex_reviewer: body.reviewer, codex_access: body.access})};
      rememberChatSnapshot(sideSnapshot);
      await refreshSideChat();
    } else if (chatId === c.id) await openChat(c.id, false);
    if (c.last_turn?.state === "running") toast("Saved for the next " + (claude ? "Claude" : "Codex") + " turn.");
  } catch (error) { toast("Settings failed: " + error.message, "bad"); }
  finally {
    sideSettingsSaving.delete(c.id);
    if (sideSnapshot?.id === c.id) renderSideControls(sideSnapshot);
  }
}
for (const button of sideForm.querySelectorAll("[data-local-access], [data-reviewer], [data-access]")) {
  const kind = Object.keys(button.dataset)[0];
  button.onclick = () => selectSideSetting(kind, button.dataset[kind]);
}
function canSaveClaudeSettings() {
  return hasDashboardPermission("continue") || hasDashboardPermission("settings");
}
function canSaveCodexModel() {
  return hasDashboardPermission("model-control") || hasDashboardPermission("settings");
}
function postCodexSettings(id, body) {
  const base = "chat/conversations/" + encodeURIComponent(id) + "/codex/";
  if (hasDashboardPermission("settings")) return api(base + "settings", body);
  return api(base + "model-effort", {model: body.model, effort: body.effort});
}
function saveCodexSettings(id, model = chatBoundModel) {
  if (isClaudeCode(model)) return api("chat/conversations/" + encodeURIComponent(id) + "/claude/settings",
    {model: codexModelChoice, effort: codexEffortChoice});
  return postCodexSettings(id,
    {model: codexModelChoice, effort: codexEffortChoice, reviewer: codexReviewerChoice,
     access: codexAccessChoice});
}
async function selectCodexSetting(kind, value) {
  if (codexSettingSaving) return;
  const before = [codexModelChoice, codexEffortChoice, codexReviewerChoice, codexAccessChoice];
  if (kind === "model" && isClaudeCode($("#chat-model").value)) codexModelChoice = value;
  else if (kind === "model") {
    codexModelChoice = value;
    const selected = selectedCodexModel();
    if (!selected?.supportedReasoningEfforts?.some((option) => option.reasoningEffort === codexEffortChoice))
      codexEffortChoice = selected?.defaultReasoningEffort || null;
  } else if (kind === "effort") codexEffortChoice = value;
  else if (kind === "access") codexAccessChoice = value;
  else codexReviewerChoice = value;
  document.querySelectorAll("#chat-codex-controls details").forEach((picker) => { picker.open = false; });
  renderCodexControls();
  if (!chatId || $("#chat-model").value !== chatBoundModel || !(isCodexChoice(chatBoundModel) || isClaudeCode(chatBoundModel))) return;
  const name = isClaudeCode(chatBoundModel) ? "Claude" : "Codex";
  codexSettingSaving = true; renderCodexControls();
  try {
    codexSettingsPending = saveCodexSettings(chatId);
    await codexSettingsPending;
    if (chatBusy) toast("Saved for the next " + name + " turn.");
  } catch (error) {
    [codexModelChoice, codexEffortChoice, codexReviewerChoice, codexAccessChoice] = before;
    renderCodexControls(); toast(name + " settings failed: " + error.message, "bad");
  } finally { codexSettingsPending = Promise.resolve(); codexSettingSaving = false; renderCodexControls(); }
}
$("#chat-permission-menu").querySelectorAll("[data-reviewer]").forEach((button) => {
  button.onclick = () => selectCodexSetting("reviewer", button.dataset.reviewer);
});
$("#chat-access-menu").querySelectorAll("[data-access]").forEach((button) => {
  button.onclick = () => selectCodexSetting("access", button.dataset.access);
});
async function selectLocalAccess(value) {
  if (chatBusy || localAccessSaving || !chatId || isCodexChoice(chatBoundModel)) return;
  const before = localAccessChoice;
  localAccessChoice = value;
  localAccessSaving = true;
  document.querySelectorAll("#chat-local-controls details").forEach((picker) => { picker.open = false; });
  renderCodexControls();
  try {
    await api("chat/conversations/" + encodeURIComponent(chatId) + "/local/access", {access: value});
  } catch (error) {
    localAccessChoice = before;
    toast("Local access setting failed: " + error.message, "bad");
  } finally { localAccessSaving = false; renderCodexControls(); }
}
$("#chat-local-access-menu").querySelectorAll("[data-local-access]").forEach((button) => {
  button.onclick = () => selectLocalAccess(button.dataset.localAccess);
});
function formatChatToolOutput(event) {
  const raw = String(event.output || event.excerpt || "");
  try {
    const data = JSON.parse(raw);
    if (typeof data?.content === "string")
      return data.content + (data.truncated ? "\n\n[File result truncated]" : "");
    if (Array.isArray(data?.entries))
      return data.entries.map((entry) => `${entry.type || "file"}  ${entry.path || ""}`).join("\n") +
        (data.truncated ? "\n[Listing truncated]" : "");
    if (Array.isArray(data?.matches))
      return data.matches.map((entry) => typeof entry === "string" ? entry :
        `${entry.path || ""}${entry.line ? ":" + entry.line : ""}  ${entry.preview || ""}`).join("\n") +
        (data.truncated ? "\n[Search results truncated]" : "");
    return JSON.stringify(data, null, 2);
  } catch (e) { return raw; }
}
function chatToolDisclosure(event, line, detail = "") {
  const row = document.createElement("details"); row.className = "chat-tool-disclosure";
  row.dataset.chatScrollKey = "tool:" + (event.item?.id || event.received_at || line);
  const summary = document.createElement("summary"); summary.textContent = String(line).split("\n")[0].slice(0, 800);
  row.append(summary);
  row.ontoggle = () => {
    if (!row.open) return;
    const body = document.createElement("pre");
    body.textContent = (detail ? detail + "\n\nEvent details:\n" : "") + JSON.stringify(event, null, 2);
    row.append(body); row.ontoggle = null;
  };
  return row;
}
function chatCompactionMarker() {
  const marker = document.createElement("div"); marker.className = "chat-compaction-marker";
  const started = document.createElement("span"); started.textContent = "Compaction started";
  const rule = document.createElement("span"); rule.className = "compaction-rule";
  const finished = document.createElement("span"); finished.className = "compaction-finished";
  finished.textContent = "Compaction finished"; marker.append(started, rule, finished);
  marker.setAttribute("role", "separator");
  marker.setAttribute("aria-label", "Conversation context compacted"); return marker;
}
function renderChatActivity(target, events, active = false, label = "") {
  const items = orderedChatActivity(events), signature = JSON.stringify(items);
  const toolOnly = items.length > 0 && items.every((event) =>
    event.method !== "thread/compacted" && event.item?.type !== "agentMessage");
  if (target.dataset.signature === signature && target.dataset.active === String(active)) return;
  target.replaceChildren(); target.dataset.signature = signature; target.dataset.active = String(active);
  target.dataset.toolOnly = String(toolOnly);
  target.hidden = !items.length;
  if (!items.length) return;
  const summary = document.createElement("summary");
  const agent = items.some((event) => event.source === "claude") ? "Claude" : "Codex";
  summary.textContent = (label || (toolOnly ? "Tools used" : active ? agent + " working" : agent + " activity")) +
    " · " + items.length + (toolOnly ? (items.length === 1 ? " call" : " calls") : " steps") +
    (toolOnly && items.at(-1)?.elapsed_ms != null ? " · " + loadDuration(items.at(-1).elapsed_ms / 1000) + " elapsed" : "");
  target.append(summary);
  for (const event of items) {
    if (event.method === "thread/compacted") { target.append(chatCompactionMarker()); continue; }
    if (event.type === "tool") {
      const line = String(event.name || "Tool") +
        (event.path || event.url ? " · " + String(event.path || event.url) : "") +
        (event.reused ? " · from prior attempt" : "") +
        " · " + String(event.result || "completed") +
        (event.elapsed_ms != null ? " · " + loadDuration(event.elapsed_ms / 1000) : "");
      target.append(chatToolDisclosure(event, line,
        event.output || event.excerpt ? formatChatToolOutput(event) : ""));
      continue;
    }
    const item = event.item || {}, turn = event.turn || {};
    if (item.type === "mcpToolCall") {
      const name = [item.server, item.tool].filter(Boolean).join(".") || "MCP tool";
      const child = item.child || {};
      const detail = child.child_route ? " · " + child.child_route +
        (child.duration_s == null ? "" : " · " + child.duration_s + "s") +
        (child.tool_calls == null ? "" : " · " + child.tool_calls + " child tools") +
        (child.receipt_id ? " · receipt " + child.receipt_id : "") : "";
      target.append(chatToolDisclosure(event, name + " · " +
        (item.status || (event.method === "item/started" ? "running" : "completed")) + detail));
      continue;
    }
    if (item.type === "thinking" && item.text) {
      target.append(chatToolDisclosure(event, "Thinking: " + item.text.replace(/\s+/g, " ").slice(0, 300), item.text));
      continue;
    }
    if (item.type === "agentMessage" && item.text) {
      const message = document.createElement("div"); message.className = "chat-message assistant";
      const meta = document.createElement("div"); meta.className = "meta";
      message.dataset.chatScrollKey = "progress:" + (item.id || event.received_at);
      setChatMeta(meta, "assistant · progress", event.received_at);
      const body = document.createElement("div"); body.className = "chat-body"; renderChatMarkdown(body, item.text);
      message.append(meta, body); target.append(message); continue;
    }
    const detail = item.command || item.text ||
      (Array.isArray(item.changes) ? item.changes : []).map((change) => change.path).join(", ") ||
      (event.method === "turn/completed" ? "Turn " + (turn.status || "completed") : item.type || "Working");
    target.append(chatToolDisclosure(event,
      activityOutcome(event) + ": " +
        String(detail).slice(0, 800), item.output || ""));
  }
  if (items.some((event) => event.item?.type === "fileChange" || event.item?.changes?.length)) {
    const review = document.createElement("button"); review.type = "button"; review.className = "act";
    review.textContent = "View current workspace diff";
    review.onclick = () => runCodexSlashCommand("/diff").catch((error) => showChatCommandOutput(error.message));
    target.append(review);
  }
  target.open = true;
}
function activityOutcome(event) {
  const item = event.item || {};
  if (event.method === "item/started") return "Working";
  const exit = Number.isInteger(item.exitCode) && item.exitCode !== 0 ? " (exit " + item.exitCode + ")" : "";
  if (item.diagnostic) return item.diagnostic + exit;
  if (item.status === "declined") return "Declined";
  return item.status === "failed" || exit ? "Failed" + exit : "Done";
}
function orderedChatActivity(events) {
  const byId = new Map();
  for (const [index, event] of (events || []).entries()) {
    if (event.type === "tool") {
      byId.set("tool:" + index, {event, index});
      continue;
    }
    const item = event.item || {};
    if (item.type === "agentMessage" && item.phase === "final_answer") continue;
    const key = item.id || event.method + ":" + event.received_at;
    byId.set(key, {event, index});
  }
  return [...byId.values()].sort((left, right) => {
    const leftAt = Date.parse(left.event.received_at || "");
    const rightAt = Date.parse(right.event.received_at || "");
    return Number.isFinite(leftAt) && Number.isFinite(rightAt) && leftAt !== rightAt
      ? leftAt - rightAt : left.index - right.index;
  }).map((row) => row.event);
}
function codexActivityLine(event) {
  if (event.method === "thread/compacted") return "Compacted";
  const item = event.item || {};
  if (["reasoning", "userMessage", "agentMessage"].includes(item.type)) return "";
  if (event.type === "tool") return String(event.name || "Tool") +
    (event.path || event.url ? " · " + String(event.path || event.url) : "") +
    " · " + String(event.result || "completed");
  if (item.type === "mcpToolCall") return ([item.server, item.tool].filter(Boolean).join(".") || "MCP tool") +
    " · " + (item.status || (event.method === "item/started" ? "running" : "completed"));
  const detail = item.command || item.text ||
    (Array.isArray(item.changes) ? item.changes.map((change) => change.path).join(", ") : "") || item.type;
  return detail ? activityOutcome(event) + " · " + String(detail).slice(0, 800) : "";
}
function renderCodexTurnTimeline(target, turn, events) {
  if (!target || !turn) return;
  const signature = JSON.stringify([turn.id, turn.steers, events]);
  if (target.activitySignature === signature) return;
  target.activitySignature = signature;
  const records = [{kind: "user", at: turn.created_at || "", order: 0, label: "user · request", text: turn.prompt, attachments: turn.attachments}];
  for (const [index, steer] of (turn.steers || []).entries())
    records.push({kind: "user", at: steer.created_at || "", order: 1000 + index,
      label: "user · steer", text: steer.content});
  for (const [index, event] of (events || []).entries()) {
    const item = event.item || {};
    if (item.type === "agentMessage" && item.phase !== "final_answer" && item.text) {
      records.push({kind: "assistant", at: event.received_at || "", order: 100 + index, key: "progress:" + (item.id || event.received_at),
        label: "assistant · progress", text: item.text});
      continue;
    }
    const text = codexActivityLine(event);
    if (text) records.push({kind: "activity", at: event.received_at || "", order: 100 + index, text, event});
  }
  records.sort((a, b) => (Date.parse(a.at) || 0) - (Date.parse(b.at) || 0) || a.order - b.order);
  target.replaceChildren();
  for (const record of records) {
    if (record.event?.method === "thread/compacted") { target.append(chatCompactionMarker()); continue; }
    if (record.kind === "user" || record.kind === "assistant") {
      const item = document.createElement("div"); item.className = "chat-message " + record.kind;
      item.dataset.chatScrollKey = record.key || "user:" + record.at;
      const meta = document.createElement("div"); meta.className = "meta";
      setChatMeta(meta, record.label, record.at);
      const body = document.createElement("div"); body.className = "chat-body"; renderChatMarkdown(body, record.text);
      item.append(meta, body);
      if (record.attachments?.length) {
        const attachments = document.createElement("div"); attachments.className = "chat-attachments";
        renderChatImages(attachments, record.attachments); item.append(attachments);
      }
      target.append(item);
    } else {
      target.append(chatToolDisclosure(record.event, record.text));
    }
  }
}
function syncChatLive() {
  $("#chat-live").hidden = ["chat-agent-events", "chat-command-output", "chat-progress", "chat-approvals"]
    .every((id) => $("#" + id).hidden);
}
const codexSlashCommands = [
  ["help", "Show browser Codex commands"], ["new", "Open a new Codex chat"],
  ["resume", "Open a saved Codex chat"], ["status", "Show this chat's state"],
  ["compact", "Compact this Codex thread"], ["diff", "Show workspace changes"],
  ["model", "List or select a Codex model"],
  ["local-agent", "Delegate: research, research-web, coding, or coding-read <task>"],
];
function showChatCommandOutput(message) {
  const box = $("#chat-command-output");
  box.textContent = message; box.hidden = !message; syncChatLive();
}
function renderCodexSlashMenu(side = false) {
  const input = $(side ? "#side-input" : "#chat-input"), menu = $(side ? "#side-slash-menu" : "#chat-slash-menu");
  const match = input.value.match(/^\/([a-z-]*)$/i);
  const choices = isCodexChoice(side ? sideSnapshot?.model : $("#chat-model").value) && match
    ? codexSlashCommands.filter(([name]) => name.startsWith(match[1].toLowerCase()) &&
        (tab === "coding" || name !== "diff")) : [];
  menu.replaceChildren();
  for (const [name, description] of choices) {
    const button = document.createElement("button"); button.type = "button"; button.className = "act";
    button.textContent = "/" + name + " — " + description;
    button.onclick = () => { input.value = "/" + name + (["resume", "model", "local-agent"].includes(name) ? " " : "");
      input.dispatchEvent(new Event("input")); menu.hidden = true; input.focus(); };
    menu.append(button);
  }
  menu.hidden = !choices.length;
}
$("#chat-input").addEventListener("input", () => renderCodexSlashMenu());
$("#chat-input").addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || !chatEnterSends || event.shiftKey || event.ctrlKey || event.altKey ||
      event.metaKey || event.isComposing || $("#chat-send").disabled) return;
  event.preventDefault();
  $("#chat-form").requestSubmit();
});
function showSideCommandOutput(message) {
  const box = $("#side-command-output");
  box.textContent = message; box.hidden = !message;
}
async function runCodexSlashCommand(prompt, side = false) {
  const id = side ? sideId : chatId, model = side ? sideSnapshot?.model : chatBoundModel;
  const output = message => {
    if (id !== (side ? sideId : chatId)) return;
    if (side) showSideCommandOutput(message);
    else showChatCommandOutput(message);
  };
  const [raw, ...words] = prompt.slice(1).split(/\s+/), command = raw.toLowerCase();
  const argument = words.join(" ").trim();
  if (command === "help") {
    output(codexSlashCommands.filter(([name]) => tab === "coding" || name !== "diff")
      .map(([name, detail]) => "/" + name + " — " + detail).join("\n"));
  } else if (command === "new") {
    $("#chat-model").value = "Codex"; await $("#chat-new").onclick();
    output("");
  } else if (command === "resume") {
    const saved = (await api("chat/conversations")).conversations.filter((c) =>
      c.provider === "codex" && c.mode === (tab === "coding" ? "coding" : "chat"));
    if (!argument) output(saved.map((c) => conversationName(c) + " · " + c.id).join("\n") || "No saved Codex chats.");
    else {
      const matches = saved.filter((c) => c.id === argument || conversationName(c).toLowerCase().includes(argument.toLowerCase()));
      if (matches.length !== 1) throw new Error(matches.length ? "More than one chat matches; use its ID." : "No saved Codex chat matches.");
      openSavedChat(matches[0].id); output("");
    }
  } else if (command === "status") {
    if (!id || !isCodexChoice(model)) throw new Error("Open a Codex chat first.");
    const c = await api("chat/conversations/" + encodeURIComponent(id) + "?recent=true&compact_images=true");
    output("Chat: " + conversationName(c) + "\nWorkspace: " + c.cwd + "\nThread: " + (c.thread_id || "not started") +
      "\nModel: " + (c.codex_model || "Codex default") +
      "\nLast turn: " + (c.last_turn?.state || "none") + (c.last_turn?.error ? "\nError: " + c.last_turn.error : ""));
  } else if (command === "compact" || command === "diff" || command === "model") {
    if (!id || !isCodexChoice(model)) throw new Error("Open a Codex chat first.");
    const commandChat = id, startedAt = Date.now();
    const result = await api("chat/conversations/" + encodeURIComponent(commandChat) + "/agent/command",
      {command, value: argument});
    output(result.message);
    if (side) {
      if (sideId === id) await refreshSideChat();
      return;
    }
    if (command === "compact") {
      pendingCodexCompaction = {id: commandChat, startedAt};
      await refreshCodexApprovals(commandChat);
    }
    if (command === "model" && argument && chatId === id) await openChat(id, false);
  } else throw new Error("Unknown command. Type /help to see supported browser commands.");
}
function renderChatImages(target, images, removable = false, refresh = renderPendingChatImages) {
  target.replaceChildren();
  for (const [index, image] of (images || []).entries()) {
    if (image.method) {
      const chip = document.createElement("div"); chip.className = "chat-image";
      chip.textContent = (image.name || "file") + " — " + (image.note || "Extracted text");
      target.append(chip); continue;
    }
    const figure = document.createElement("div"); figure.className = "chat-image";
    const preview = document.createElement("img");
    preview.loading = "lazy";
    preview.alt = image.name || "Attached image";
    const caption = document.createElement("span"); caption.textContent = image.name || "image";
    if (image.image_ref) {
      const original = document.createElement("a");
      original.href = dashboardApiUrl("chat/conversations/" + encodeURIComponent(image.conversation_id) +
        "?image=" + encodeURIComponent(image.image_ref));
      original.target = "_blank"; original.rel = "noopener noreferrer";
      original.title = "Open full image";
      preview.onerror = () => { original.textContent = "Open full image"; };
      preview.src = original.href + "&preview=true";
      original.append(preview);
      figure.append(original, caption);
    } else {
      preview.src = image.data_url;
      figure.append(preview, caption);
    }
    if (removable) { const remove = document.createElement("button"); remove.type = "button";
      remove.setAttribute("aria-label", "Remove " + caption.textContent); remove.textContent = "×";
      remove.onclick = () => { images.splice(index, 1); refresh(); }; figure.append(remove); }
    target.append(figure);
  }
}
function renderPendingChatImages() {
  const box = $("#chat-pending-images");
  box.hidden = !chatImages.length;
  const warning = $("#chat-image-warning");
  warning.textContent = chatImageWarning || IMAGE_HINT + " Or remove it to send text only.";
  warning.hidden = readsImages($("#chat-model").value) || (!chatImages.length && !chatImageWarning);
  renderDraftAttachments(box, $("#chat-pending-files"), chatImages, chatFiles, renderPendingChatImages);
}
function renderDraftAttachments(box, files, images, chatFiles, refresh) {
  box.hidden = !images.length;
  renderChatImages(box, images, true, refresh);
  files.replaceChildren(); files.hidden = !chatFiles.length;
  chatFiles.forEach((file, index) => {
    const chip = document.createElement("div"); chip.className = "chat-image";
    chip.textContent = dashboardSurface === "remote" ? file.name + " (text only)" : file.name + " — will be converted to text";
    const remove = document.createElement("button"); remove.type = "button"; remove.textContent = "×";
    remove.setAttribute("aria-label", "Remove " + file.name);
    remove.onclick = () => { chatFiles.splice(index, 1); refresh(); };
    chip.append(remove); files.append(chip);
  });
}
const remoteDocuments = (document.body.dataset.remoteDocuments || ".txt,.md,.docx,.pdf").split(",");
if (dashboardSurface === "remote") {
  $("#chat-file-input").accept = remoteDocuments.join(",");
  $("#upload-input").accept = [...remoteDocuments, ".png", ".jpg", ".jpeg", ".webp"].join(",");
  $("#chat-attachment-help").textContent =
    "Attach PNG, JPEG or WebP images, or cleaned text documents and PDFs. Drop files here or use the attachment buttons.";
  $("#upload-setup-help").hidden = true;
  $("#upload-info").textContent =
    "Upload PNG, JPEG or WebP images, documents, PDFs or source listings. Staged files expire after 24 hours.";
}
async function uploadDocuments(files, attachToChat, owner = chatComposerKey) {
  if (!hasDashboardPermission("transfer-write")) throw new Error("Remote uploads are disabled.");
  const target = () => owner === chatComposerKey ? chatFiles : (chatFileDrafts.get(owner) || []);
  const supported = (name) => dashboardSurface === "remote"
    ? remoteDocuments.some((ext) => name.toLowerCase().endsWith(ext)) ||
      (!attachToChat && /\.(png|jpe?g|webp)$/i.test(name))
    : /\.(pdf|txt|md|csv|json|html|xml|py|js|ts|css|log)$/i.test(name);
  const admittedFiles = [];
  if (files.length > 3) throw new Error("Upload at most 3 files at a time.");
  for (const file of files) {
    if (!supported(file.name)) {
      toast(file.name + " is outside the supported attachment formats.", "bad");
      continue;
    }
    if (!file.size || file.size > 8 * 1024 * 1024) { toast(file.name + " must be nonempty and at most 8 MiB.", "bad"); continue; }
    if (attachToChat && target().length >= 3) { toast("Attach at most 3 files.", "bad"); break; }
    let data_url = await new Promise((resolve, reject) => { const reader = new FileReader();
      reader.onload = () => resolve(reader.result); reader.onerror = () => reject(reader.error); reader.readAsDataURL(file); });
    if (data_url.startsWith("data:;base64,")) data_url = data_url.replace("data:;base64,",
      file.name.toLowerCase().endsWith(".pdf") ? "data:application/pdf;base64," : "data:application/octet-stream;base64,");
    const admitted = await api("transfers", {name: file.name, type: file.type, data_url});
    admittedFiles.push(admitted);
    if (attachToChat) {
      const draft = target();
      if (draft.length >= 3) throw new Error("File uploaded. Attach at most 3 documents per message.");
      draft.push(admitted);
      if (owner !== chatComposerKey) chatFileDrafts.set(owner, draft);
      renderPendingChatImages();
    }
    toast(file.name + " uploaded.", "good");
  }
  if (hasDashboardPermission("transfer-read")) await loadUploads();
  renderPendingChatImages();
  return admittedFiles;
}


async function loadUploads() {
  if (!hasDashboardPermission("transfer-read")) {
    uploadedFiles = [];
    if ($("#upload-list")) $("#upload-list").textContent = "Remote file access is disabled.";
    return;
  }
  const result = await api("transfers");
  uploadedFiles = result.transfers || [];
  $("#upload-connection-title").textContent = "Upload inbox ready";
  const list = $("#upload-list");
  if (!list) return;
  list.replaceChildren();
  for (const file of uploadedFiles) {
    const row = document.createElement("div"); row.className = "chat-loaded-item";
    const detail = document.createElement("div");
    const name = document.createElement("b"); name.textContent = file.name;
    const meta = document.createElement("small"); meta.textContent = `${file.size_bytes.toLocaleString()} bytes · ${file.sha256.slice(0, 16)}… · ${new Date(file.created_at).toLocaleString()}`;
    const location = document.createElement("small"); location.textContent = "File located here: " + file.path;
    const copy = document.createElement("button"); copy.type = "button"; copy.className = "act"; copy.textContent = "Copy path";
    copy.onclick = async () => { await navigator.clipboard.writeText(file.path); toast("Copied: " + file.path, "good"); };
    detail.append(name, meta, location);
    const download = document.createElement("a"); download.className = "act";
    download.href = dashboardApiUrl("transfers/" + encodeURIComponent(file.id)); download.textContent = "Download";
    const remove = document.createElement("button"); remove.type = "button"; remove.className = "act danger"; remove.textContent = "Delete";
    remove.onclick = async () => {
      if (!confirm(`Delete uploaded file ${file.name}? Existing conversation copies remain available.`)) return;
      const response = await fetch(dashboardApiUrl("transfers/" + encodeURIComponent(file.id)), {
        method: "DELETE", credentials: "same-origin", headers: {"Content-Type": "application/json"}, body: "{}"});
      if (!response.ok) { const data = await response.json(); throw new Error(data.error?.message || "Delete failed"); }
      chatFiles = chatFiles.filter((item) => item.id !== file.id); renderPendingChatImages(); await loadUploads();
    };
    row.append(detail, copy, download);
    if (hasDashboardPermission("transfer-delete")) row.append(remove);
    list.append(row);
  }
  if (!uploadedFiles.length) list.textContent = "No uploaded files yet.";
}
async function addChatImages(files, owner = chatComposerKey, model = $("#chat-model").value) {
  if (!hasDashboardPermission("transfer-write")) throw new Error("Remote uploads are disabled.");
  if (!readsImages(model)) {
    chatImageWarning = IMAGE_HINT;
    renderPendingChatImages();
    return;
  }
  const supported = new Set(["image/png", "image/jpeg", "image/webp"]);
  for (const file of files) {
    if (!supported.has(file.type)) { toast(file.name + " is not a supported image type.", "bad"); continue; }
    if (file.size > 8 * 1024 * 1024) { toast(file.name + " is larger than 8 MiB.", "bad"); continue; }
    const data_url = await new Promise((resolve, reject) => { const reader = new FileReader();
      reader.onload = () => resolve(reader.result); reader.onerror = () => reject(reader.error); reader.readAsDataURL(file); });
    const current = owner === chatComposerKey;
    const images = current ? chatImages : (chatImageDrafts.get(owner) || []);
    if (images.length >= 3) { toast("You can attach at most 3 images.", "bad"); break; }
    if (images.reduce((sum, item) => sum + (item.size || 0), 0) + file.size > 10 * 1024 * 1024) {
      toast("Attached images may total at most 10 MiB.", "bad"); break;
    }
    const name = file.name || "pasted-image." + file.type.split("/")[1];
    const admitted = dashboardSurface === "remote" ? await api("transfers", {name, type: file.type, data_url}) : null;
    const pending = owner === chatComposerKey ? chatImages : (chatImageDrafts.get(owner) || []);
    const size = admitted?.size_bytes ?? file.size;
    if (pending.length >= 3 || pending.reduce((n, image) => n + image.size, 0) + size > 10 * 1024 * 1024)
      throw new Error("Attach up to 3 images totaling 10 MiB.");
    pending.push({name, type: file.type, data_url, size, transfer_id: admitted?.id});
    if (owner !== chatComposerKey) chatImageDrafts.set(owner, pending);
    renderPendingChatImages();
  }
  renderPendingChatImages();
}
function saveChatTabs() { try { localStorage.setItem("dash-chat-tabs", JSON.stringify(openChatTabs)); } catch (e) {} }
let chatComposerKey = null;
function clearSentText(key) {
  chatDrafts.delete(key);
  unconfirmedClaudeDrafts.delete(key);
  if (chatComposerKey === key) {
    $("#chat-input").value = "";
    checkChatLength("");
    renderCodexSlashMenu();
  }
  if (sideId && sideId === key && $("#side-input").dataset.owner === key) {
    $("#side-input").value = "";
    checkChatLength("", $("#side-length-warning"));
    renderCodexSlashMenu(true);
  }
}
function restoreUnsentText(key, text, error) {
  if (chatDrafts.get(key) || (chatComposerKey === key && $("#chat-input").value) ||
      (sideId === key && $("#side-input").value)) return;
  chatDrafts.set(key, text);
  if (chatComposerKey === key) $("#chat-input").value = text;
  if (sideId === key) $("#side-input").value = text;
  if (error.unconfirmed && text.trim()) {
    unconfirmedClaudeDrafts.set(key, {previousId: error.previousId, prompt: text.trim()});
    const latest = chatSnapshots.get(key);
    if (latest) reconcileClaudeDraft(latest);
  }
}
function saveChatComposer() {
  if (chatComposerKey === null) return;
  chatDrafts.set(chatComposerKey, $("#chat-input").value);
  chatImageDrafts.set(chatComposerKey, [...chatImages]);
  chatFileDrafts.set(chatComposerKey, [...chatFiles]);
}
function showChatComposer(mode, id) {
  const key = id || "new:" + mode;
  if (key === chatComposerKey) return;
  saveChatComposer();
  chatComposerKey = key;
  $("#chat-input").value = chatDrafts.get(key) ?? "";
  checkChatLength($("#chat-input").value.trim());
  chatImages = [...(chatImageDrafts.get(key) || [])];
  chatFiles = [...(chatFileDrafts.get(key) || [])];
  chatImageWarning = "";
}
function showChatModeLoading(mode, {keepList = false} = {}) {
  showChatComposer(mode, chatId);
  $("#chat-title").textContent = "Loading " + (mode === "coding" ? "coding" : "chat") + " conversation...";
  renderPeerTurn("#chat-peer-turn", null);
  if (!keepList) {
    $("#chat-conversations").textContent = "Loading " + (mode === "coding" ? "Coding" : "Chat") + " conversations...";
    $("#chat-tabs").replaceChildren();
  }
  const live = $("#chat-live"); $("#chat-messages").replaceChildren(live);
  $("#chat-agent-events").replaceChildren(); $("#chat-agent-events").hidden = true;
  $("#chat-command-output").hidden = true; $("#chat-progress").hidden = true;
  $("#chat-approvals").hidden = true; $("#chat-placement").hidden = true;
  $("#chat-delete").hidden = true; $("#chat-toggle-tools").hidden = true;
  $("#chat-status").textContent = "Refreshing the selected " + mode + " conversation.";
  syncChatLive(); renderPendingChatImages();
}
function clearChatView() {
  showChatComposer(tab === "coding" ? "coding" : "chat", "");
  chatId = ""; displayedChatId = ""; chatBoundModel = ""; activeChatWorkspace = null;
  currentChatSnapshot = null;
  chatBusy = false;
  $("#chat-title").textContent = "New conversation";
  renderPeerTurn("#chat-peer-turn", null);
  $("#chat-placement").hidden = true;
  const live = $("#chat-live"); $("#chat-messages").replaceChildren(live);
  $("#chat-agent-events").replaceChildren(); $("#chat-agent-events").hidden = true;
  $("#chat-progress").hidden = true; $("#chat-approvals").hidden = true;
  $("#chat-command-output").hidden = true; $("#chat-delete").hidden = true;
  $("#chat-toggle-tools").hidden = true;
  $("#chat-switch").hidden = true; $("#chat-restore").hidden = true;
  $("#chat-switch-warning").hidden = true; $("#chat-retry").hidden = true;
  $("#chat-stop").hidden = true;
  $("#chat-status").textContent = "Select a saved conversation or start a new chat.";
  $("#chat-context-meter").hidden = true;
  $("#chat-limit-alert").hidden = true;
  $("#chat-send").disabled = $("#chat-model").value === "Codex" && !codexConnected;
  syncChatLive();
  if (tab === "coding") updatePaneViews();
  if (tab === "coding") loadCodingWorkspace().catch((error) => toast(error.message, "bad"));
}
function conversationName(conversation) {
  return conversation.display_name || conversation.title;
}

function anchorIcon(c) {
  const fork = c.anchor_state === "forked";
  if (!fork && c.anchor_state !== "linked") return "";
  const checked = Date.parse(c.anchor_checked_at);
  const waiting = !Number.isFinite(checked);
  const label = fork ? "Histories diverged. Both copies are independent." :
    (waiting ? "Linked chat awaiting first check" : "Linked chat") +
    (Number.isFinite(checked) ? " \u00b7 Last checked " + new Date(checked).toLocaleString() : "");
  return '<span class="chat-anchor' + (waiting || fork ? ' stale' : '') +
    '" role="img" aria-label="' + esc(label) + '" title="' + esc(label) + '">' +
    (fork ? "Split" : "Linked") + "</span> ";
}
function setChatHeading(title, c) {
  title.textContent = conversationName(c);
  renderPeerTurn(title.id === "side-chat-title" ? "#side-peer-turn" : "#chat-peer-turn", c);
  const icon = anchorIcon(c);
  if (!icon) return;
  const canUnlink = c.anchor_state === "linked" && document.body.dataset.surface !== "remote";
  const badge = document.createElement(canUnlink ? "button" : "span");
  badge.innerHTML = icon;
  if (canUnlink) {
    badge.type = "button"; badge.className = "chat-unlink";
    badge.firstChild.title += ". Click to unlink.";
    badge.setAttribute("aria-label", "Unlink this chat");
    badge.onclick = async () => {
      if (!confirm("Stop syncing this conversation? Both copies will be kept.")) return;
      try {
        await api("chat/conversations/" + encodeURIComponent(c.id) + "/unlink", {});
        await loadChat();
      } catch (error) { toast("Could not unlink: " + error.message, "bad"); }
    };
  }
  title.prepend(badge);
  if (c.anchor_state === "linked" && hasDashboardPermission("continue")) {
    const refresh = document.createElement("button");
    refresh.type = "button";
    refresh.className = "chat-anchor-refresh";
    refresh.textContent = "Refresh";
    refresh.title = "Refresh linked chat";
    refresh.setAttribute("aria-label", refresh.title);
    refresh.onclick = () => refreshChatAnchor(c, true);
    title.append(refresh);
  }
}

const anchorRefreshes = new Map();
const anchorPreviews = new Map();
function renderPeerTurn(selector, c) {
  const panel = $(selector);
  const preview = c?.anchor_state === "linked" ? anchorPreviews.get(c.id) : null;
  panel.hidden = !preview;
  if (!preview) {
    panel.replaceChildren();
    panel.dataset.snapshot = "";
    return;
  }
  const snapshot = JSON.stringify([c.id, preview]);
  if (panel.dataset.snapshot === snapshot) return;
  panel.dataset.snapshot = snapshot;
  const heading = document.createElement("strong");
  heading.textContent = preview.turn_state === "running" ? "Running on linked Gateway" :
    preview.due_at ? "Paused on linked Gateway" : "Unfinished turn on linked Gateway";
  const latest = document.createElement("p");
  latest.textContent = preview.progress.at(-1) || preview.requests.at(-1) || "No progress saved yet.";
  const details = document.createElement("details");
  const summary = document.createElement("summary");
  summary.textContent = "Request and earlier progress";
  details.append(summary);
  if (preview.due_at) {
    const retry = document.createElement("p");
    retry.textContent = "Automatic retry " + new Date(preview.due_at).toLocaleString();
    details.append(retry);
  }
  for (const text of [...preview.requests, ...preview.progress.slice(0, -1)]) {
    const note = document.createElement("p");
    note.textContent = text;
    details.append(note);
  }
  panel.replaceChildren(heading, latest, details);
}

async function refreshChatAnchor(c, manual = false) {
  if (c.anchor_state !== "linked" || !hasDashboardPermission("continue")) return;
  const id = c.id;
  if (!anchorRefreshes.has(id)) {
    const pending = (async () => {
      try {
        const result = await api("chat/conversations/" + encodeURIComponent(id) + "/anchor-refresh", {}, 35000);
        if (result.state === "linked" && result.preview) {
          anchorPreviews.delete(id);
          anchorPreviews.set(id, result.preview);
          if (anchorPreviews.size > 6) anchorPreviews.delete(anchorPreviews.keys().next().value);
        }
        else if (result.state === "linked" || result.state === "forked" || result.state === "unlinked")
          anchorPreviews.delete(id);
        if (tab === (c.mode || "chat") && id === chatId && id === displayedChatId) {
          renderPeerTurn("#chat-peer-turn", c);
          await openChat(id, false, true);
        }
        if (id === sideId) {
          renderPeerTurn("#side-peer-turn", c);
          await refreshSideChat();
        }
        return result.state;
      } catch (_) {
        return "unavailable";
      }
    })().finally(() => anchorRefreshes.delete(id));
    anchorRefreshes.set(id, pending);
  }
  const state = await anchorRefreshes.get(id);
  if (manual) {
    const feedback = {
      linked: "Linked chat refreshed.",
      busy: "The linked chat is waiting for a turn or automatic continuation.",
      retry: "The chat changed during refresh. Try again.",
      forked: "The chat histories diverged. Both copies were kept.",
      unlinked: "The peer chat is no longer linked.",
      unavailable: "Could not reach the linked Gateway."
    };
    toast(feedback[state] || feedback.unavailable, state === "linked" ? "good" : "bad");
  }
}

function updateCachedConversationName(id, name) {
  const cached = chatSnapshots.get(id);
  if (cached) cached.display_name = name;
  if (currentChatSnapshot?.id === id) {
    currentChatSnapshot.display_name = name;
    if (displayedChatId === id) setChatHeading($("#chat-title"), currentChatSnapshot);
  }
}

async function renameSavedConversation(conversation) {
  const entered = prompt("Display name for this conversation. Clear the name to use the automatic title.",
    conversationName(conversation));
  if (entered === null || entered === conversationName(conversation)) return;
  try {
    const result = await api("chat/conversations/" + encodeURIComponent(conversation.id) + "/display-name",
      {display_name: entered});
    chatListOpening++;
    const saved = chatSavedConversations.find((row) => row.id === result.id);
    if (saved) saved.display_name = result.display_name;
    updateCachedConversationName(result.id, result.display_name);
    if (tab === "chat" || tab === "coding") {
      renderSavedConversationList(tab);
      $("#chat-conversations").querySelector(`[data-rename-chat-id="${CSS.escape(result.id)}"]`)?.focus();
    }
  } catch (error) {
    toast(error.message, "bad");
  }
}

function renderChatTabs(conversations, mode) {
  if (paneDrag) return;
  const known = new Map(conversations.map((c) => [c.id, c]));
  openChatTabs = openChatTabs.filter((id) => known.has(id));
  const tabs = $("#chat-tabs");
  const scroll = tabs.scrollLeft;
  tabs.replaceChildren();
  if (mode === "coding") {
    for (const id of leftChats) if (!openChatTabs.includes(id)) leftChats.delete(id);
    if (sideId && !leftChats.has(sideId)) selectSideChat("");
    $("#coding-editor-tabs").querySelectorAll(".chat-tab-wrap").forEach((item) => item.remove());
  }
  for (const id of openChatTabs) {
    const c = known.get(id);
    if ((c.mode || "chat") !== mode) continue;
    const left = mode === "coding" && splitLayout.matches && leftChats.has(id);
    const wrap = document.createElement("div"); wrap.className = "chat-tab-wrap";
    enablePaneDrag(wrap, "chat:" + id, left);
    wrap.dataset.chatId = id;
    wrap.setAttribute("role", "presentation"); wrap.setAttribute("aria-current", String(id === chatId));
    const button = document.createElement("button");
    button.type = "button"; button.className = "chat-tab" + (busyChats.has(id) ? " busy" : "");
    button.setAttribute("role", "tab"); button.setAttribute("aria-selected", id === chatId ? "true" : "false");
    const placement = chatPlacement(c);
    const provider = document.createElement("span");
    provider.className = "chat-tab-provider";
    provider.textContent = ({codex: "Codex", codex_api: "Codex API", claude_code: "Claude",
      claude: "Claude API", openrouter: "OpenRouter", local: "Local"}[c.provider] || "Local") + ": ";
    button.append(provider, conversationName(c) +
      (placement ? " · GPU " + placement.gpu_ids.join(", ") : ""));
    button.title = conversationName(c) + " · Drag to reorder" + (mode === "coding" ? " or move between panes" : "");
    button.onclick = () => openSavedChat(id, false);
    wrap.append(button);
    const close = document.createElement("button"); close.type = "button"; close.className = "chat-tab-close";
    close.setAttribute("aria-label", "Close " + conversationName(c) + " tab"); close.textContent = "×";
    close.onclick = () => {
      if (chatId === id && tab === "coding" && codingHasDirtyDocuments() &&
          !confirm("Discard unsaved edits in the open workspace files?")) return;
      openChatTabs = openChatTabs.filter((x) => x !== id); saveChatTabs();
      leftChats.delete(id);
      if (sideId === id) selectSideChat([...leftChats].at(-1) || "");
      savePaneLayout();
      if (chatId === id) {
        const remaining = openChatTabs.filter((x) => (known.get(x)?.mode || "chat") === mode);
        if (remaining.length) openChat(remaining.filter((x) => !splitLayout.matches || !leftChats.has(x)).at(-1) || sideId || remaining.at(-1), false)
          .then(() => renderChatTabs(conversations, mode)).catch((error) => toast(error.message, "bad"));
        else {
          chatNoSelection = true;
          selectedChats.delete(mode);
          clearChatView(); renderChatTabs(conversations, mode);
        }
      } else renderChatTabs(conversations, mode);
    };
    wrap.append(close);
    if (left) $("#coding-editor-tabs").append(wrap);
    else tabs.append(wrap);
  }
  if (mode === "coding") {
    renderCodingDocumentTabs();
  }
  tabs.scrollLeft = scroll;
  if (mode === "coding") updatePaneViews();
  syncChatTabSelection();
  saveChatTabs();
}
function syncChatTabSelection() {
  for (const wrap of document.querySelectorAll("#chat-tabs .chat-tab-wrap, #coding-editor-tabs .chat-tab-wrap")) {
    const selected = wrap.parentElement.id === "coding-editor-tabs"
      ? sideId === wrap.dataset.chatId : wrap.dataset.chatId === chatId && !(tab === "coding" && rightFile);
    wrap.setAttribute("aria-current", String(selected));
    wrap.querySelector(".chat-tab").setAttribute("aria-selected", String(selected));
  }
  if (tab === "coding" && narrowCodingLayout.matches) revealMobileChatTab();
}
function revealMobileChatTab() {
  // Keep the selected tab visible without undoing a swipe on every poll.
  const strip = $("#chat-tabs");
  if (strip.parentElement.id !== "tab-coding" || strip.dataset.revealed === chatId) return;
  const selected = strip.querySelector('.chat-tab-wrap[aria-current="true"]');
  if (!selected || !strip.clientWidth) return;
  strip.dataset.revealed = chatId;
  const edge = selected.getBoundingClientRect(), bounds = strip.getBoundingClientRect();
  if (edge.left < bounds.left) strip.scrollLeft += edge.left - bounds.left;
  else if (edge.right > bounds.right) strip.scrollLeft += edge.right - bounds.right;
}
let pickerFamily = null;
function chatProviderChanged() {
  const cloud = isCodexChoice($("#chat-model").value);
  // Codex and Claude model names differ; a new chat starts from each family's default.
  const family = modelAuth($("#chat-model").value);
  if (!chatId && pickerFamily && family !== pickerFamily) codexModelChoice = codexEffortChoice = null;
  pickerFamily = family;
  const claude = $("#chat-model").value === "Claude";
  const claudeCode = $("#chat-model").value === "Claude Code";
  const openrouter = $("#chat-model").value.startsWith("openrouter/");
  if (readsImages($("#chat-model").value)) chatImageWarning = "";
  $("#chat-model-note").hidden = readsImages($("#chat-model").value) && tab === "coding";
  $("#chat-model-note").textContent = tab === "coding"
    ? "Text and files supported. Images require Codex or Claude."
    : cloud ? "Cloud research chat."
    : claude ? "Claude API chat uses the same reviewed harness tools as local chat. No rig GPU load is needed."
    : claudeCode ? "Claude Code uses the connected Claude subscription and the selected workspace. No rig GPU load is needed."
    : $("#chat-model").value.startsWith("local-endpoint/") ? "This conversation used a retired Gateway runtime. Start a chat with an Orchestration model."
    : openrouter ? "OpenRouter cloud chat uses the reviewed harness tools. No rig GPU load is needed."
    : "Text and files supported. Images require Codex or Claude.";
  $("#chat-attach-row").hidden = false;
  $("#chat-attach").hidden = $("#chat-model").value.startsWith("fleet/") || !readsImages($("#chat-model").value) || !hasDashboardPermission("transfer-write");
  renderCodexControls();
  renderPendingChatImages();
  if (tab === "coding" && $("#chat-workspace").disabled) loadCodingWorkspace().catch(() => {});
  if (cloud) loadCodexAccount();
  if ($("#chat-model").value === "Codex API" || isClaudeCode($("#chat-model").value) || (cloud && codexConnected))
    loadCodexModels();
}
async function loadCodexAccount(attempt = codexLoginAttempt) {
  try {
    const state = await api("chat/codex/account");
    if (attempt !== codexLoginAttempt) return;
    if (state.connected || $("#chat-device-code").hidden || state.login?.success === false) renderCodexAccount(state);
    if ($("#chat-model").value === "Codex API" ||
        (codexConnected && $("#chat-model").value === "Codex")) loadCodexModels();
    if (state.login && state.login.success) $("#chat-device-code").hidden = true;
    if (state.login && state.login.success === false) $("#chat-device-code").textContent = "Sign-in failed: " + state.login.error;
    if ($("#chat-model").value === "Codex" && chatId && !busyChats.has(chatId))
      $("#chat-send").disabled = !codexConnected;
    return state;
  } catch (e) { if (attempt === codexLoginAttempt) $("#chat-account-state").textContent = e.message; }
}
let codexLoginAttempt = 0;
$("#chat-connect").onclick = (event) => signInAction(
  event.currentTarget, "Starting Codex…", $("#chat-account-state"), async () => {
    const attempt = ++codexLoginAttempt;
    const box = $("#chat-device-code");
    box.hidden = true;
    const result = await cloudRequest("codex/login", "POST", {});
    box.replaceChildren(); box.hidden = false;
    const link = document.createElement("a"); link.href = result.verification_url;
    link.target = "_blank"; link.rel = "noopener noreferrer"; link.textContent = result.verification_url;
    box.append("Open ", link, " and enter code " + result.user_code + ".");
    $("#chat-account-state").textContent = "Waiting for authorization…";
    const deadline = Date.now() + 600000;
    async function poll() {
      if (attempt !== codexLoginAttempt) return;
      if (Date.now() >= deadline) {
        $("#chat-account-state").textContent = "Sign-in check timed out. Refresh to check your account.";
        return;
      }
      const state = await loadCodexAccount(attempt);
      if (attempt !== codexLoginAttempt || state?.login?.success === false) return;
      if (state?.connected) {
        box.hidden = true;
        last.chat = last.coding = 0;
        refreshChatProvidersAfterAuth();
        await loadSubscriptionLimits("codex");
        return;
      }
      setTimeout(poll, 3000);
    }
    setTimeout(poll, 3000);
  });
$("#chat-disconnect").onclick = async () => {
  try {
    await cloudRequest("codex/logout", "POST", {});
    ++codexLoginAttempt;
    refreshChatProvidersAfterAuth();
    await loadCodexAccount();
  }
  catch (e) { toast("Sign-out failed: " + e.message, "bad"); }
};
async function pickChatImages(input, attach) {
  const fallback = () => input.click();
  if (!window.showOpenFilePicker || !matchMedia("(pointer: fine)").matches) return fallback();
  let handles;
  try {
    handles = await window.showOpenFilePicker({multiple: true, startIn: "downloads", types: [
      {description: "PNG, JPEG or WebP images", accept: {
        "image/png": [".png"], "image/jpeg": [".jpg", ".jpeg"], "image/webp": [".webp"]}}
    ]});
  } catch (error) {
    if (error.name !== "AbortError") fallback();
    return;
  }
  try { await attach(await Promise.all(handles.map((handle) => handle.getFile()))); }
  catch (error) { toast("Could not read image: " + error.message, "bad"); }
}
$("#chat-attach").onclick = () => pickChatImages($("#chat-image-input"), attachChatSelection);
$("#chat-attach-file").onclick = () => $("#chat-file-input").click();
const pendingChatAttachments = new Set();
async function attachChatSelection(files) {
  const owner = chatComposerKey;
  if (pendingChatAttachments.has(owner)) {
    toast("Wait for the current attachments to finish.", "bad");
    return;
  }
  const documents = files.filter(file => !file.type.startsWith("image/"));
  const images = files.filter(file => file.type.startsWith("image/"));
  pendingChatAttachments.add(owner);
  $("#chat-upload-status").textContent = "Preparing attachments...";
  try {
    // Both readers capture the same draft before either yields to the browser.
    const jobs = [];
    if (documents.length) jobs.push(uploadDocuments(documents, true));
    if (images.length) jobs.push(addChatImages(images));
    for (const result of await Promise.allSettled(jobs)) {
      if (result.status === "rejected") toast("Could not attach file: " + result.reason.message, "bad");
    }
  } finally {
    pendingChatAttachments.delete(owner);
    if (!pendingChatAttachments.size) $("#chat-upload-status").textContent = "";
  }
}
for (const selector of ["#chat-file-input", "#chat-image-input"]) {
  $(selector).onchange = event => {
    const files = [...event.target.files];
    event.target.value = "";
    return attachChatSelection(files);
  };
}
$("#upload-choose").onclick = () => $("#upload-input").click();
$("#upload-input").onchange = async (event) => {
  const status = $("#upload-status");
  try { status.textContent = "Uploading and validating…"; const uploaded = await uploadDocuments([...event.target.files], false);
    status.textContent = uploaded.length ? "Uploaded " + uploaded.length + " file(s)." : "No files uploaded."; }
  catch (e) { status.textContent = e.message; toast("Upload failed: " + e.message, "bad"); }
  event.target.value = "";
};
$("#chat-input").addEventListener("paste", event => {
  const files = [...(event.clipboardData?.files || [])];
  if (!files.length) return;
  event.preventDefault();
  return attachChatSelection(files);
});
function chatFileDrag(event) {
  return Array.from(event.dataTransfer?.types || []).includes("Files") || !!event.dataTransfer?.files?.length;
}
function acceptsChatDrop(event) {
  return (tab === "chat" || tab === "coding") && !$("#chat-form").hidden &&
    !!event.target.closest?.(".chat-main, #coding-side-chat");
}
document.addEventListener("dragover", event => {
  if (!chatFileDrag(event)) return;
  event.preventDefault();
  event.dataTransfer.dropEffect = acceptsChatDrop(event) ? "copy" : "none";
});
document.addEventListener("drop", event => {
  if (!chatFileDrag(event)) return;
  event.preventDefault();
  if (!acceptsChatDrop(event)) {
    toast("Drop files over the conversation or message box.", "bad");
    return;
  }
  const files = [...event.dataTransfer.files];
  if (!files.length) return toast("Drop individual files to attach them.", "bad");
  if (event.target.closest?.("#coding-side-chat")) return attachSideFiles(files);
  if (mainPaneCovered()) return toast("Drop the file on a visible chat.", "bad");
  return attachChatSelection(files);
});

// Older running Gateway processes still enforce the previous limit until restarted.
const chatMessageLimit = Number(document.body.dataset.messageLimit || 8000);
function checkChatLength(text, warning = $("#chat-length-warning")) {
  const count = text.length <= chatMessageLimit ? text.length : Array.from(text).length;
  warning.hidden = count <= chatMessageLimit;
  warning.textContent = warning.hidden ? "" :
    "Message exceeds the " + chatMessageLimit.toLocaleString() + " character limit. Shorten it or attach a file. Your draft is intact.";
  return warning.hidden;
}
$("#chat-input").addEventListener("input", event => {
  unconfirmedClaudeDrafts.delete(chatComposerKey);
  checkChatLength(event.target.value.trim());
});
function selectSavedChatModel(model) {
  const select = $("#chat-model");
  if (!model) return;
  if (![...select.options].some((option) => option.value === model)) {
    const option = document.createElement("option"); option.value = model;
    option.textContent = model + " (saved; unavailable)"; select.append(option);
  }
  select.value = model;
}
function renderSavedConversationList(mode) {
  const visible = chatSavedConversations.filter((conversation) => (conversation.mode || "chat") === mode);
  const list = $("#chat-conversations");
  const canRename = hasDashboardPermission("continue");
  list.innerHTML = visible.map((c) => `<div class="chat-conversation-row">
    <button type="button" class="chat-conversation" data-chat-id="${esc(c.id)}" aria-current="${c.id === chatId}">
      ${anchorIcon(c)}${esc(conversationName(c))}<small>${esc(c.model)}${chatPlacement(c) ? " · hot · GPU " + esc(chatPlacement(c).gpu_ids.join(", ")) : c.model.startsWith("shared-") ? " · cold" : ""} · ${esc(c.updated_at)}${c.last_turn_state && c.last_turn_state !== "completed" ? " · " + esc(c.last_turn_state) : ""}</small>
    </button>
    ${canRename && Object.hasOwn(c, "display_name") ? `<button type="button" class="chat-rename" data-rename-chat-id="${esc(c.id)}"
      title="Rename conversation" aria-label="Rename ${esc(conversationName(c))}">✎</button>` : ""}
    </div>`).join("") || '<div class="line">No conversations yet.</div>';
  list.querySelectorAll("[data-chat-id]").forEach((b) => b.onclick = () => openSavedChat(b.dataset.chatId));
  list.querySelectorAll("[data-rename-chat-id]").forEach((button) => {
    button.onclick = () => renameSavedConversation(visible.find((c) => c.id === button.dataset.renameChatId));
  });
  renderChatTabs(chatSavedConversations, mode);
}

function refreshConversationSetup(mode) {
  if (mode !== "chat" && mode !== "coding") return;
  const modelReady = Array.from($("#chat-model").options).some((option) => !!option.value);
  showSetupReady(mode, modelReady && (mode === "chat" || !$("#chat-workspace").disabled)
    ? (mode === "chat" ? "Chat connected" : "Coding ready") : "");
}

let claudeNativeAccess = false;
function applyChatOptions(opts, mode) {
  claudeNativeAccess = opts.claude_code_native === true;
  const choices = (opts.models || []).filter(m => !m.rig || mode === "chat");
  chatLoadInfo = new Map(choices.map((m) => [m.id, m]));
  chatPlacements = opts.chat_placements || [];
  renderLoadedChatModels();
  const visible = chatSavedConversations.filter((conversation) => (conversation.mode || "chat") === mode);
  const select = $("#chat-model"), old = select.value;
  select.innerHTML = (mode === "coding" ? '' : '<option value="">Choose a model...</option>') +
    (opts.codex_subscription_available ? '<option value="Codex">Codex (Subscription)</option>' : '') +
    (opts.codex_api_available ? '<option value="Codex API">Codex (API)</option>' : '') +
    (opts.claude_api_available ? '<option value="Claude">Claude (API)</option>' : '') +
    (opts.claude_code_available ? '<option value="Claude Code">Claude (Subscription)</option>' : '') +
    (opts.cloud_models || []).map((m) => `<option value="${esc(m.id)}">${esc(m.model)} (OpenRouter)</option>`).join("") +
    choices.map((m) => `<option value="${esc(m.id)}">${esc(m.model)} (${esc(m.rig ? m.rig + " via " + m.host.split(".")[0] : m.id)})</option>`).join("");
  refreshConversationSetup(mode);
  const current = visible.find((c) => c.id === chatId);
  // A prepare or park can change the live binding without reopening the conversation.
  // Keep the open chat's placement in sync with the saved list used by the slot sidebar.
  if (current && currentChatSnapshot?.id === current.id) {
    currentChatSnapshot.shared_chat_id = current.shared_chat_id;
    currentChatSnapshot.shared_instance_id = current.shared_instance_id;
  }
  if (current && old && displayedChatId === chatId &&
      (old === "Codex" || old === "Codex API" || old === "Claude" || old === "Claude Code" ||
       (opts.cloud_models || []).some((m) => m.id === old) ||
       choices.some((m) => m.id === old))) select.value = old;
  else if (current) selectSavedChatModel(current.model);
  else if (old && (old === "Codex" || old === "Codex API" || old === "Claude" || old === "Claude Code" ||
      (opts.cloud_models || []).some((m) => m.id === old) || choices.some((m) => m.id === old))) select.value = old;
  else if (mode === "coding") select.value = opts.codex_subscription_available ? "Codex" :
    opts.codex_api_available ? "Codex API" : select.options[0]?.value || "";
  chatProviderChanged();
  updateChatSwitchUI();
  renderModelAvailability();
}

function refreshChatOptions() {
  refreshChatProviders();
  if ((!rigConfigured && !(chatProviders?.fleet_chat && tab === "chat")) || chatOptionsRequest || Date.now() - chatOptionsAt < 30000) return;
  chatOptionsRequest = api("chat/options?include_providers=false").then((options) => {
    // Reconcile a late success after a failed control request, using a fresh rig response.
    const boot = boots.get(chatId);
    if (boot?.state === "failed" && boot.model === chatBoundModel && !busyChats.has(chatId) &&
        options.rig_available && options.models?.some(m => m.id === boot.model && m.ready && !m.rig)) {
      boot.state = "ready";
      boot.text = "Hello! " + boot.name + " is ready";
      renderBoot(chatId);
    }
    chatOptions = {...options, ...(chatProviders || {})};
    chatOptionsAt = Date.now();
    if (tab === "chat" || tab === "coding") applyChatOptions(chatOptions, tab);
    if (!rigConfigured) return;
    managerApi("local-agent-capabilities").then(renderAgentCapacity)
      .catch(() => { $("#chat-agent-capacity").innerHTML =
        '<div class="chat-loaded-item"><b>Local agents</b><small>Status unavailable</small></div>'; });
  }).catch((error) => {
    if ([401, 403].includes(error.status)) clearChatCache();
    else if (!chatOptions) $("#chat-model-note").textContent = "Could not check model availability.";
  }).finally(() => { chatOptionsRequest = null; });
}

function refreshChatProvidersAfterAuth() {
  chatProvidersAt = 0;
  chatProvidersRequest = null;
  refreshChatProviders();
}

function refreshChatProviders() {
  if (chatProvidersRequest || Date.now() - chatProvidersAt < 30000) return;
  const request = api("chat/providers").catch(async (error) => {
    if (error.status !== 404) throw error;
    // Older servers expose providers only through the combined endpoint.
    const options = await api("chat/options");
    return Object.fromEntries(Object.entries(options).filter(([key]) =>
      (key.endsWith("_available") && key !== "rig_available") || key === "cloud_models" || key === "claude_code_native"));
  }).then((providers) => {
    if (chatProvidersRequest !== request) return;
    chatProviders = providers;
    if (!rigConfigured && providers.fleet_chat && tab === "chat") refreshChatOptions();
    chatProvidersAt = Date.now();
    chatOptions = {...(chatOptions || {
      rig_available: false, rig_busy: true, busy_reason: "Local model status unavailable",
      models: [], loaded_models: [], chat_placements: [], hot_chats: []
    }), ...providers};
    if (tab === "chat" || tab === "coding") applyChatOptions(chatOptions, tab);
  }).catch((error) => {
    if (chatProvidersRequest === request && [401, 403].includes(error.status)) clearChatCache();
  }).finally(() => { if (chatProvidersRequest === request) chatProvidersRequest = null; });
  chatProvidersRequest = request;
}

async function loadChat() {
  if (tab !== "chat" && tab !== "coding") return;
  const mode = tab;
  const listOpening = ++chatListOpening;
  const openingAtStart = chatOpening;
  refreshChatOptions();
  let saved;
  try {
    saved = await api("chat/conversations?summary=true");
  } catch (error) {
    if ([401, 403].includes(error.status)) clearChatCache();
    throw error;
  }
  if (listOpening !== chatListOpening || mode !== tab) return;
  chatSavedConversations = saved.conversations;
  chatListCached = true;
  const visible = saved.conversations.filter((c) => (c.mode || "chat") === mode);
  const ids = new Set(saved.conversations.map((c) => c.id));
  for (const id of chatSnapshots.keys()) if (!ids.has(id)) {
    chatSnapshots.delete(id);
    codexActivityCache.delete(id);
  }
  for (const id of chatScrollPositions.keys()) if (!ids.has(id)) chatScrollPositions.delete(id);
  if (openingAtStart === chatOpening && !visible.some((c) => c.id === chatId)) {
    selectedChats.delete(mode);
    chatId = "";
    chatNoSelection = true;
    displayedChatId = "";
  }
  for (const c of saved.conversations) {
    for (const snapshot of [chatSnapshots.get(c.id), currentChatSnapshot, sideSnapshot]) {
      if (snapshot?.id !== c.id) continue;
      snapshot.anchor_state = c.anchor_state;
      snapshot.anchor_checked_at = c.anchor_checked_at;
    }
    if (sideSnapshot?.id === c.id) setChatHeading($("#side-chat-title"), sideSnapshot);
    updateCachedConversationName(c.id, c.display_name);
    if (c.last_turn_state === "running" || bootPending(c.id)) busyChats.add(c.id);
    else busyChats.delete(c.id);
  }
  renderSavedConversationList(mode);
  if (chatOptions) applyChatOptions(chatOptions, mode);
  const current = visible.find((c) => c.id === chatId);
  const changedElsewhere = current && currentChatSnapshot?.id === current.id &&
    (current.updated_at !== currentChatSnapshot.updated_at ||
     (current.last_message_id != null && current.last_message_id !== currentChatSnapshot.messages.at(-1)?.id) ||
     current.last_turn_state !== (currentChatSnapshot.last_turn?.state || null));
  if (current && (displayedChatId !== chatId || changedElsewhere) && openingAtStart === chatOpening)
    await openChat(chatId, false, !!changedElsewhere, mode);
  else if (current && currentChatSnapshot?.id === chatId && !busyChats.has(chatId) &&
      $("#chat-switch").hidden && openingAtStart === chatOpening) {
    $("#chat-status").textContent = chatContextStatus(currentChatSnapshot);
    const placement = placementLabel(currentChatSnapshot);
    $("#chat-placement").textContent = placement;
    $("#chat-placement").hidden = !placement;
  } else if (!current && openingAtStart === chatOpening && (displayedChatId || !chatId)) {
    clearChatView();
    updateChatSwitchUI();
  }
}
function clearChatCache() {
  chatOpening++;
  chatListOpening++;
  chatSnapshots.clear();
  unconfirmedClaudeDrafts.clear();
  expandedTranscripts.clear();
  selectedChats.clear();
  selectSideChat("");
  $("#side-messages").replaceChildren();
  chatScrollPositions.clear();
  codexActivityCache.clear();
  chatSavedConversations = [];
  chatListCached = false;
  chatOptions = null;
  chatOptionsAt = 0;
  chatProviders = null;
  chatProvidersAt = 0;
  chatProvidersRequest = null;
  watchCodexEvents("");
  if (tab === "chat" || tab === "coding") {
    clearChatView();
    $("#chat-conversations").textContent = "Conversation access is unavailable.";
    $("#chat-tabs").replaceChildren();
  }
}
function openSavedChat(id, reloadList = true) {
  if (tab === "coding" && splitLayout.matches && leftChats.has(id)) {
    selectSideChat(id);
    return;
  }
  if (tab === "coding" && narrowCodingLayout.matches) setMobileCodingView("chat");
  if (tab === "coding") showRightFile(null);
  if (narrowChatLayout.matches) setMobileChatSidebar(false);
  openChat(id, reloadList, false, tab, true).catch((error) => toast("Could not open saved chat: " + error.message, "bad"));
}
function addFailedTurnActions(notice, prompt, id, attachments = []) {
  const actions = document.createElement("div"); actions.className = "chat-failure-actions";
  function fillComposer() {
    if (chatId !== id) return false;
    const input = $("#chat-input"), draft = input.value.trim();
    if (draft && draft !== prompt.trim() &&
        !confirm("Replace your current draft with the failed message?")) return false;
    input.value = prompt; chatDrafts.set(id, prompt);
    input.dispatchEvent(new Event("input", {bubbles: true}));
    input.focus(); input.scrollIntoView({block: "end"});
    return true;
  }
  const edit = document.createElement("button"); edit.type = "button"; edit.className = "act";
  edit.textContent = "Edit message"; edit.onclick = fillComposer;
  const retry = document.createElement("button"); retry.type = "button"; retry.className = "act";
  retry.textContent = "Retry";
  retry.onclick = () => {
    if (busyChats.has(id) || $("#chat-send").disabled) {
      toast("This chat is still working. Wait before retrying.", "bad"); return;
    }
    const missing = attachments.filter((item) => !chatFiles.some((file) => file.name === item.name));
    if (missing.length) {
      toast("Reattach " + missing.map((item) => item.name).join(", ") + " before retrying.", "bad");
      return;
    }
    if (fillComposer()) $("#chat-form").requestSubmit();
  };
  actions.append(edit, retry); notice.append(actions);
}
function addCodexRecoveryActions(notice, id) {
  const actions = document.createElement("div"); actions.className = "chat-failure-actions";
  const resume = document.createElement("button"); resume.type = "button"; resume.className = "act";
  resume.textContent = "Continue thread";
  resume.onclick = () => {
    if (chatId !== id || busyChats.has(id)) return;
    const input = $("#chat-input");
    input.value = "The dashboard was interrupted during my previous request. Continue from the work already completed in this Codex thread. Do not repeat completed tool actions; finish with the requested result.";
    input.dispatchEvent(new Event("input", {bubbles: true})); input.focus();
  };
  const inspect = document.createElement("button"); inspect.type = "button"; inspect.className = "act";
  inspect.textContent = "Review saved activity";
  inspect.onclick = () => notice.nextElementSibling?.querySelector("summary")?.click();
  actions.append(resume, inspect); notice.append(actions);
}
async function openChat(id, reloadList = true, preserveSelection = false,
                        expectedMode = tab === "coding" ? "coding" : "chat", useCache = false) {
  if (tab !== expectedMode) return;
  if (tab === "coding" && id !== chatId && rightFile) showRightFile(null);
  if (tab === "coding" && chatId !== id && !sameCodingWorkspace(id) && codingHasDirtyDocuments() &&
      !confirm("Discard unsaved edits in the open workspace files?")) return;
  const opening = ++chatOpening;
  const selecting = displayedChatId !== id;
  if (selecting) {
    saveChatScroll();
    chatVisibleToolRows = 80;
    showChatCommandOutput("");
    showChatComposer(expectedMode, id);
    chatId = id;
    const cached = chatSnapshots.get(id);
    if (cached && (cached.mode || "chat") === expectedMode) showChatSnapshot(cached);
    else {
      showChatModeLoading(expectedMode, {keepList: true});
      $("#chat-send").disabled = true;
    }
  }
  if (useCache && displayedChatId === id && currentChatSnapshot?.id === id) {
    const snapshot = currentChatSnapshot;
    rememberChatSnapshot(snapshot);
    connectChatActivity(snapshot);
    void refreshChatAnchor(snapshot);
    if (tab === "coding") loadCodingWorkspace().catch(error => toast(error.message, "bad"));
    // Revalidate the lightweight index even when switching via an open tab.
    await loadChat();
    return;
  }
  const prior = currentChatSnapshot;
  const priorName = chatSavedConversations.find((row) => row.id === id)?.display_name;
  let c;
  try {
    c = await fetchChatSnapshot(id);
  } catch (error) {
    if ([401, 403].includes(error.status)) clearChatCache();
    if (error.status === 404) {
      chatSnapshots.delete(id);
      chatScrollPositions.delete(id);
      if (opening === chatOpening && tab === expectedMode) clearChatView();
    }
    throw error;
  }
  if ((c.mode || "chat") !== expectedMode) return;
  if (opening !== chatOpening || expectedMode !== tab) return;
  const savedName = chatSavedConversations.find((row) => row.id === id)?.display_name;
  if (savedName !== priorName) c.display_name = savedName;
  rememberChatSnapshot(c);
  if (displayedChatId !== id || chatSnapshotChanged(prior, c))
    showChatSnapshot(c, preserveSelection);
  else updateCachedConversationName(id, c.display_name);
  connectChatActivity(c);
  if (selecting || reloadList) void refreshChatAnchor(c);
  if (reloadList) await loadChat();
  if (tab === "coding" && chatId === id) await loadCodingWorkspace();
}

function appendSavedMessages(box, c, prior) {
  const appendOnly = !!prior;
  const historicalTurns = appendOnly ? [] : [...(c.historical_turns || [])];
  const conversationEvents = appendOnly ? [] : [...(c.events || [])];
  const renderHistoricalTurn = (turn) => {
    if (turn.steers?.length) {
      const timeline = document.createElement("div");
      timeline.className = "chat-turn-timeline";
      renderCodexTurnTimeline(timeline, turn, orderedChatActivity(turn.activity));
      box.append(timeline);
    } else {
      const prompt = document.createElement("div"); prompt.className = "chat-message user";
      const meta = document.createElement("div"); meta.className = "meta";
      setChatMeta(meta, turn.state + " request", turn.created_at);
      const body = document.createElement("div"); body.className = "chat-body";
      renderChatMarkdown(body, turn.prompt || "(request not completed)"); prompt.append(meta, body);
      if ((turn.attachments || []).length) { const attachments = document.createElement("div");
        attachments.className = "chat-attachments"; renderChatImages(attachments, turn.attachments); prompt.append(attachments); }
      box.append(prompt);
      if ((turn.activity || []).length) { const activity = document.createElement("details");
        activity.className = "chat-activity"; renderChatActivity(activity, turn.activity, false); box.append(activity); }
    }
    const notice = document.createElement("div"); notice.className = "line bad"; notice.setAttribute("role", "alert");
    notice.textContent = turn.state + ": " + (turn.error || "No final answer was saved. Continue this conversation to resume.");
    box.append(notice);
  };
  const flushTranscriptHistory = (before) => {
    const limit = before ? (Date.parse(before) || 0) : Infinity;
    while (historicalTurns.length || conversationEvents.length) {
      const historicalAt = historicalTurns.length ? Date.parse(historicalTurns[0].created_at) || 0 : Infinity;
      const eventAt = conversationEvents.length ? Date.parse(conversationEvents[0].created_at) || 0 : Infinity;
      if (Math.min(historicalAt, eventAt) > limit) break;
      if (historicalAt <= eventAt) renderHistoricalTurn(historicalTurns.shift());
      else {
        const event = conversationEvents.shift();
        if (event.type === "compacted") box.append(chatCompactionMarker());
      }
    }
  };
  // A committed turn stores the request and steers consecutively, with
  // all intermediate activity attached to the answer. Split that activity
  // at steer timestamps without changing stored messages or model context.
  const start = appendOnly ? prior.messages.length : 0;
  const beforeMessage = new Map();
  for (let end = start; end < c.messages.length; end++) {
    const answer = c.messages[end];
    if (answer.role !== "assistant" || !answer.activity?.length) continue;
    let first = end;
    while (first > start && c.messages[first - 1].role === "user") first--;
    if (end - first < 2) continue;
    const activity = orderedChatActivity([...(answer.reused_activity || []), ...answer.activity]);
    let next = first + 1;
    for (const event of activity) {
      const at = Date.parse(event.received_at);
      while (next < end && at > Date.parse(c.messages[next].created_at)) next++;
      const slot = Number.isFinite(at) ? next : end;
      if (!beforeMessage.has(slot)) beforeMessage.set(slot, []);
      beforeMessage.get(slot).push(event);
    }
    if (!beforeMessage.has(end)) beforeMessage.set(end, []);
  }
  for (let index = start; index < c.messages.length; index++) {
    const m = c.messages[index];
    flushTranscriptHistory(m.created_at);
    const item = document.createElement("div");
    item.className = "chat-message " + m.role;
    item.dataset.chatScrollKey = m.role === "user" && m.created_at
      ? "user:" + m.created_at : String(m.id ?? `${m.created_at || ""}/${index}`);
    const meta = document.createElement("div");
    meta.className = "meta";
    setChatMeta(meta, m.role + " · " + m.model, m.created_at,
      m.role === "assistant" ? m.duration_ms : null);
    if (m.role === "assistant" && m.timing)
      meta.title += " · Wall time details include retries and pauses between attempts.";
    const content = document.createElement("div");
    content.className = "chat-body";
    renderChatMarkdown(content, m.content);
    item.append(meta, content);
    if (m.role === "assistant" && m.timing) {
      const timing = document.createElement("div"); timing.className = "chat-timing";
      const t = m.timing;
      timing.textContent = "Wall from first tool to answer: " +
        (t.first_tool_estimated ? "about " : "") + loadDuration(t.wall_since_first_tool_ms / 1000) +
        " across " + t.attempts + (t.attempts === 1 ? " attempt" : " attempts") +
        " (includes waits) · Recorded tool phase: " +
        (t.unmeasured_tool_attempts ? "at least " : "") + loadDuration(t.measured_tool_ms / 1000) +
        (t.unmeasured_tool_attempts ? " (" + t.unmeasured_tool_attempts + " older unmeasured)" : "") +
        " · Final answer phase: " + loadDuration(t.answer_ms / 1000);
      item.append(timing);
    }
    if ((m.attachments || []).length) {
      const attachments = document.createElement("div"); attachments.className = "chat-attachments";
      renderChatImages(attachments, m.attachments); item.append(attachments);
    }
    const savedTools = beforeMessage.get(index) ?? [...(m.reused_activity || []), ...(m.activity || [])];
    if (savedTools.length) {
      const activity = document.createElement("details"); activity.className = "chat-activity";
      renderChatActivity(activity, savedTools, false, m.reused_activity?.length ? "Tool history" : "");
      box.append(activity, item);
    } else {
      box.append(item);
    }
  }
  flushTranscriptHistory();
}

function earlierMessagesButton(box, c, load) {
  if (c.message_count > c.messages.length) {
    const id = c.id;
    const more = document.createElement("button");
    more.type = "button"; more.className = "act";
    more.textContent = "Show " + (c.message_count - c.messages.length) + " earlier messages";
    more.onclick = async () => {
      more.disabled = true;
      expandedTranscripts.add(id);
      try { await load(); }
      catch (error) { expandedTranscripts.delete(id); more.disabled = false; toast(error.message, "bad"); }
    };
    box.append(more);
  }
}
function syncTurnProgress(c, busy, switched) {
  const progress = $("#chat-progress");
  progress.hidden = !busy || bootPending(c.id);
  if (progress.hidden) {
    progress.textContent = "";
    return;
  }
  if (isClaudeCode(c.model)) return updateClaudeProgress(c.last_turn);
  if (switched || !progress.textContent) {
    const started = Date.parse(c.last_turn?.created_at);
    const elapsed = Number.isFinite(started)
      ? " - " + loadDuration(Math.max(0, Date.now() - started) / 1000) + " elapsed" : "";
    progress.textContent = c.model + " is working" + elapsed;
  }
}

function showChatSnapshot(c, preserveSelection = false) {
  const id = c.id;
  const refreshingDisplayedChat = displayedChatId === id;
  const prior = currentChatSnapshot;
  const boundary = $("#chat-history-end");
  const appendOnly = refreshingDisplayedChat && boundary && prior?._history_token &&
    prior._history_token === c._history_token && prior.events.length === c.events.length &&
    prior.messages.length <= c.messages.length && (!prior.messages.length ||
      prior.messages.at(-1) === c.messages[prior.messages.length - 1]);
  if (refreshingDisplayedChat) saveChatScroll();
  const pendingModel = preserveSelection && refreshingDisplayedChat ? $("#chat-model").value : "";
  showChatComposer(c.mode || "chat", id);
  currentChatSnapshot = c;
  chatNoSelection = false;
  chatId = c.id;
  syncChatTabSelection();
  if (!refreshingDisplayedChat && !chatDrafts.has(id) && !$("#chat-input").value &&
      c.provider === "local" && ["failed", "interrupted"].includes(c.last_turn?.state)) {
    $("#chat-input").value = c.last_turn.prompt;
  }
  if (!openChatTabs.includes(id)) {
    openChatTabs.push(id); saveChatTabs();
    if (chatSavedConversations.some((row) => row.id === id)) renderChatTabs(chatSavedConversations, tab);
  }
  if (tab === "coding") updatePaneViews();
  chatBoundModel = c.model;
  activeChatWorkspace = c.mode === "coding" ? c.cwd || null : null;
  if (c.provider === "local" || c.provider === "claude_code")
    localAccessChoice = c.local_access || "local";
  if ((!pendingModel || pendingModel === c.model) && (c.provider === "codex" || c.provider === "claude_code")) {
    codexModelChoice = c.codex_model || null;
    codexEffortChoice = c.codex_effort || null;
    codexReviewerChoice = c.codex_reviewer || "user";
    codexAccessChoice = c.codex_access || "local";
  }
  selectedChats.set(c.mode || "chat", id);
  $("#chat-retry").hidden = true;
  if (c.last_turn?.state === "running" || bootPending(id)) busyChats.add(id);
  else busyChats.delete(id);
  chatBusy = busyChats.has(id);
  syncTurnProgress(c, chatBusy, !refreshingDisplayedChat || prior?.model !== c.model ||
    prior?.last_turn?.id !== c.last_turn?.id);
  $("#chat-send").disabled = ((c.provider === "local" || c.provider === "claude") && chatBusy) ||
    (c.provider === "codex" && !codexConnected);
  $("#chat-send").title = (c.provider === "codex" || isClaudeCode(c.model)) && chatBusy ? "Steer active turn" : "Send message";
  $("#chat-send").setAttribute("aria-label", $("#chat-send").title);
  $("#chat-stop").hidden = !(canStopAgent(c.model) && (chatBusy || c.auto_continue));
  $("#chat-model").disabled = chatBusy;
  setChatHeading($("#chat-title"), c);
  const placement = placementLabel(c);
  $("#chat-placement").textContent = placement;
  $("#chat-placement").hidden = !placement;
  $("#chat-delete").hidden = !hasDashboardPermission("conversation-delete");
  $("#chat-toggle-tools").hidden = false;
  const box = $("#chat-messages");
  const live = $("#chat-live");
  $("#chat-agent-events").replaceChildren();
  $("#chat-agent-events").dataset.signature = "";
  $("#chat-agent-events").hidden = true;
  $("#chat-approvals").hidden = true;
  $("#chat-approvals").dataset.signature = "";
  // Only the live turn and newly committed messages need rebuilding.
  if (appendOnly) {
    while (boundary.nextSibling) boundary.nextSibling.remove();
    boundary.remove();
  } else box.replaceChildren();
  if (!appendOnly) earlierMessagesButton(box, c, () => openChat(id, false, true));
  appendSavedMessages(box, c, appendOnly ? prior : null);
  const end = document.createElement("span");
  end.id = "chat-history-end"; end.hidden = true; box.append(end);
  if (c.last_turn && c.last_turn.state !== "completed") {
    const notice = document.createElement("div");
    notice.className = "line" + (["failed", "interrupted"].includes(c.last_turn.state) ? " bad" : "");
    if (c.last_turn.state === "failed") notice.setAttribute("role", "alert");
    notice.textContent = c.last_turn.state === "running"
      ? c.model + (c.last_turn.resumed ? " is resuming the interrupted request." :
          " is working. You can switch tabs and return to this chat.")
      : c.last_turn.stop_requested ? "Stopped by you. This request will not restart automatically."
      : ["local", "claude_code"].includes(c.provider) && c.last_turn.state === "failed"
        ? "Reply failed: " + (c.last_turn.error || "The model did not return a reply") +
          ". Completed tool steps are saved below. Use Edit message or Retry below."
        : c.provider === "local" && c.last_turn.state === "interrupted"
          ? "Turn interrupted. Completed tool steps are saved below. Use Edit message or Retry below."
        : c.last_turn.state === "interrupted"
          ? c.model + " was interrupted before the dashboard saved a final answer" +
            (c.last_turn.error ? ": " + c.last_turn.error : ".") +
            " The original request and completed activity are preserved. Continue the existing thread instead of replaying its actions."
          : "Last turn " + c.last_turn.state + (c.last_turn.error ? ": " + c.last_turn.error : "") +
            ". Its prompt was saved below; check the Codex workspace and thread before resending it.";
    if (c.last_turn.duration_ms != null)
      notice.textContent += " · attempt lasted " + loadDuration(c.last_turn.duration_ms / 1000);
    const prompt = document.createElement("div");
    prompt.className = "chat-message user";
    const promptBody = document.createElement("div"); promptBody.className = "chat-body";
    const promptLabel = c.last_turn.state === "running" ? "Request in progress" :
      c.last_turn.state === "interrupted" ? "Interrupted request" : "Failed request";
    renderChatMarkdown(promptBody, promptLabel + ":\n" + c.last_turn.prompt); prompt.append(promptBody);
    const turnItems = [prompt];
    for (const steer of c.last_turn.steers || []) {
      const guidance = document.createElement("div"); guidance.className = "chat-message user";
      const guidanceBody = document.createElement("div"); guidanceBody.className = "chat-body";
      renderChatMarkdown(guidanceBody, "Steered while working:\n" + steer.content);
      guidance.append(guidanceBody); turnItems.push(guidance);
    }
    if ((c.last_turn.attachments || []).length) { const attachments = document.createElement("div");
      attachments.className = "chat-attachments"; renderChatImages(attachments, c.last_turn.attachments); prompt.append(attachments); }
    if (["local", "claude_code"].includes(c.provider) && ["failed", "interrupted"].includes(c.last_turn.state) && !c.last_turn.stop_requested)
      addFailedTurnActions(notice, c.last_turn.prompt, c.id, c.last_turn.attachments || []);
    else if (c.provider === "codex" && c.last_turn.state === "interrupted")
      addCodexRecoveryActions(notice, c.id);
    const showTimeline = ["codex", "claude_code"].includes(c.provider) &&
      (c.last_turn.state === "running" || c.last_turn.steers?.length);
    if (showTimeline) {
      const timeline = document.createElement("div");
      if (c.last_turn.state === "running") timeline.id = "chat-running-timeline";
      timeline.className = "chat-turn-timeline"; timeline.setAttribute("role", "log");
      timeline.setAttribute("aria-label", "Active turn timeline");
      renderCodexTurnTimeline(timeline, c.last_turn,
        mergeCodexActivity(c.id, c.last_turn, c.last_turn.activity || []));
      box.append(timeline, notice);
    } else box.append(...turnItems, notice);
    if (!showTimeline && (c.last_turn.activity || []).length) {
      const activity = document.createElement("details"); activity.className = "chat-activity";
      renderChatActivity(activity, c.last_turn.activity, c.last_turn.state === "running"); box.append(activity);
    }
  }
  if (c.auto_continue) {
    const scheduled = document.createElement("div"); scheduled.className = "line";
    scheduled.textContent = c.auto_continue.kind === "app_server_exit"
      ? "Waiting to resume this request after an interruption. Stop cancels recovery."
      : "Automatic Continue scheduled for " +
      new Date(c.auto_continue.due_at).toLocaleString([], {timeZoneName: "short"}) +
      ". Sending a new message first cancels it.";
    box.append(scheduled);
  }
  appendTaskWatchNotices(box, c);
  box.append(live);
  syncDesktopToolVisibility();
  applyDesktopToolPagination();
  syncChatLive();
  selectSavedChatModel(c.model);
  if (pendingModel && pendingModel !== c.model) $("#chat-model").value = pendingModel;
  chatProviderChanged();
  renderPendingChatImages();
  updateChatSwitchUI();
  $("#chat-status").textContent = $("#chat-switch").hidden
    ? chatContextStatus(c)
    : "This conversation uses " + c.model + ". Continue with the selected model, or start a new conversation.";
  displayedChatId = c.id;
  restoreBoot(c);
  restoreChatScroll(c.id);
}

function taskWatchLabel(watch) {
  return [watch.producer, watch.task_group, watch.run].filter(Boolean).join("/") || "background task";
}
function updateTaskTimer(timer) {
  const seconds = Math.floor((Date.now() - Number(timer.dataset.taskStart)) / 1000);
  timer.textContent = " · " + loadDuration(seconds) + " elapsed";
}
function appendTaskWatchNotices(box, conversation) {
  for (const watch of conversation.task_watches || []) {
    const notice = document.createElement("div");
    notice.className = "line chat-task-watch";
    notice.setAttribute("role", "status");
    const label = taskWatchLabel(watch);
    if (watch.state === "ready")
      notice.textContent = "Background task finished: " + label + ". Waiting to deliver its update here.";
    else if (watch.state === "dispatched")
      notice.textContent = "Background task finished: " + label + ". Gateway is preparing the update.";
    else {
      const running = Number.isFinite(watch.local_started);
      const start = running ? watch.local_started * 1000 : Date.parse(watch.registered_at);
      notice.textContent = (running ? "Background task running: " : "Background task registered: ") + label;
      if (Number.isFinite(start)) {
        const timer = document.createElement("span");
        timer.dataset.taskStart = String(start);
        timer.title = (running ? "Started " : "Registered ") + new Date(start).toLocaleString();
        timer.setAttribute("aria-live", "off");
        updateTaskTimer(timer);
        notice.append(timer);
      }
      notice.append(". This chat will update when the task reports completion.");
    }
    notice.title = "Watch " + watch.id;
    box.append(notice);
  }
}

function connectChatActivity(c) {
  if (isCodexChoice(c.model)) {
    watchCodexEvents(c.thread_id ? c.id : "");
    refreshCodexApprovals(c.id);
  } else {
    watchCodexEvents(""); $("#chat-approvals").hidden = true;
  }
}

function restoreChatView(mode) {
  // Credentials may have changed in Cloud settings since this view was last open.
  refreshChatProvidersAfterAuth();
  positionChatTabs(mode);
  updatePaneViews();
  if (chatListCached) renderSavedConversationList(mode);
  if (currentChatSnapshot?.id === chatId && displayedChatId === chatId) {
    restoreChatScroll(chatId);
    connectChatActivity(currentChatSnapshot);
    return;
  }
  currentChatSnapshot = null;
  chatBoundModel = "";
  activeChatWorkspace = null;
  displayedChatId = "";
  chatBusy = false;
  const cached = chatSnapshots.get(chatId);
  if (cached && (cached.mode || "chat") === mode) {
    showChatSnapshot(cached);
    connectChatActivity(cached);
  } else if (!chatId && chatNoSelection) clearChatView();
  else showChatModeLoading(mode, {keepList: chatListCached});
}
$("#chat-model").onchange = () => {
  const selected = $("#chat-model").value;
  if (chatId && pickerFamily !== modelAuth(selected)) {
    const saved = selected === chatBoundModel ? currentChatSnapshot : null;
    codexModelChoice = saved?.codex_model || null;
    codexEffortChoice = saved?.codex_effort || null;
  }
  chatProviderChanged();
  updateChatSwitchUI();
  loadChat().catch((error) => toast("Could not refresh chat capacity: " + error.message, "bad"));
  if (chatId && selected !== chatBoundModel) {
    $("#chat-status").textContent = "This conversation uses " + chatBoundModel +
      (isCodexChoice(selected) || isCodexChoice(chatBoundModel)
        ? ". Start a new conversation for Codex or a rig model."
        : ". Continue with the selected model, or start a new conversation.");
  }
};
$("#chat-switch").onclick = async () => {
  if (!chatId || busyChats.has(chatId) || isCodexChoice(chatBoundModel)) return;
  const selected = $("#chat-model").value;
  if (selected.startsWith("fleet/") || chatBoundModel.startsWith("fleet/")) {
    toast("Start a new conversation to change Fleet models.", "bad"); return;
  }
  if (!selected || selected === chatBoundModel) return;
  const loaded = (chatOptions?.loaded_models || []).filter((m) => m.id !== selected);
  const live = loaded.reduce((n, m) => n + (m.live_chats || 0), 0);
  const saved = chatSavedConversations.filter((c) => c.model === chatBoundModel).length;
  const reset = loaded.length > 0;
  if (!confirm(`Switch this conversation to ${selected}?\n\n${saved} saved conversation(s) use ${chatBoundModel}. ` +
      (reset ? `${live} live chat context(s) on loaded models will reset. ` : "") +
      "Saved messages remain available. The new model will receive a bounded text handoff on its next turn.")) return;
  try {
    const c = await api("chat/conversations/" + encodeURIComponent(chatId) + "/model",
      {expected_model: chatBoundModel, model: selected, reset_loaded: reset});
    chatBoundModel = c.model;
    await openChat(c.id);
    await prepareChat(c.id, selected);
  } catch (e) { toast("Model switch failed: " + e.message, "bad"); }
};
$("#chat-restore").onclick = async () => {
  if (!chatId || busyChats.has(chatId) || !chatBoundModel || isCodexChoice(chatBoundModel)) return;
  const target = chatBoundModel;
  const loaded = (chatOptions?.loaded_models || []).filter((m) => m.id !== target);
  if (loaded.some((m) => !chatLoadInfo.has(m.id))) {
    toast("A non-chat rig model is loaded. Release it from Fleet before restoring this chat.", "bad"); return;
  }
  if (loaded.length && !confirm(`Reload ${target} and resume this saved conversation?\n\n` +
      `${loaded.reduce((n, m) => n + (m.live_chats || 0), 0)} live chat context(s) on ` +
      `${loaded.map((m) => m.id).join(", ")} will reset. Saved messages remain available.`)) return;
  try {
    if (loaded.length) await api("chat/loaded-model/reset", {model: target,
      expected_loaded: (chatOptions?.loaded_models || []).map((m) => m.id)});
    await prepareChat(chatId, target);
  } catch (e) { toast("Chat restore failed: " + e.message, "bad"); }
};
// A cold start has no message turn. Conversation refreshes must not end it.
const boots = new Map();
const bootPending = id => boots.get(id)?.state === "pending";
function renderBoot(id) {
  const boot = boots.get(id);
  if (!boot || chatId !== id || chatBoundModel !== boot.model) return;
  let line = $("#chat-boot");
  if (!line) {
    line = document.createElement("div");
    line.id = "chat-boot";
    line.setAttribute("role", "status");
    $("#chat-live").before(line);
    if (boot.state === "pending") scrollChatToEnd();
  }
  line.className = "chat-placement " + (boot.state === "failed" ? "bad" : boot.state === "ready" ? "good" : "");
  if (line.textContent !== boot.text) line.textContent = boot.text;
  $("#chat-retry").hidden = boot.state !== "failed";
  $("#chat-send").disabled = boot.state !== "ready" || busyChats.has(id);
  $("#chat-model").disabled = busyChats.has(id);
}
function restoreBoot(c) {
  const boot = boots.get(c.id);
  if (boot && boot.model !== c.model) boots.delete(c.id);
  if (boots.has(c.id)) { renderBoot(c.id); return; }
  // After a browser reload, observe the original request without submitting it again.
  if (c.provider !== "local" || !rigConfigured || busyChats.has(c.id)) return;
  try {
    const saved = JSON.parse(sessionStorage.getItem("chat-boot-" + c.id));
    if (saved?.model === c.model && Date.now() - saved.started < 900000)
      void prepareChat(c.id, c.model, saved.started);
  } catch { /* Session storage can be disabled. */ }
}
async function prepareChat(id, model, resumeStarted = null) {
  if (!id || busyChats.has(id) || bootPending(id)) return;
  const started = resumeStarted ?? Date.now();
  const info = chatLoadInfo.get(model);
  const watch = rigConfigured && !info?.rig && !model.startsWith("fleet/") &&
    (resumeStarted !== null || !!info);
  const name = info?.model || model;
  const wasReady = !!info?.ready;
  const estimate = wasReady ? null : loadEstimate(model);
  const key = "chat-boot-" + id;
  const boot = {state: "pending", model, name, text: ""};
  boots.set(id, boot);
  busyChats.add(id);
  chatBusy = busyChats.has(chatId);
  if (watch) {
    try { sessionStorage.setItem(key, JSON.stringify({model, started})); } catch {}
  }
  let sample, nextPoll, timer, deadline, observing = resumeStarted !== null;
  function tick() {
    if (boot.state !== "pending") return;
    const elapsed = Math.floor((Date.now() - started) / 1000);
    boot.text = wasReady ? "Connecting to " + name + " · " + loadDuration(elapsed)
      : bootText(name, elapsed, estimate, sample);
    if (observing) boot.text = "Checking the original load · " + boot.text;
    renderBoot(id);
  }
  function finish(result, error) {
    if (boot.state !== "pending") return;
    clearTimeout(nextPoll); clearTimeout(deadline); clearInterval(timer);
    try { sessionStorage.removeItem(key); } catch {}
    busyChats.delete(id);
    chatBusy = busyChats.has(chatId);
    if (error) {
      boot.state = "failed";
      boot.text = "Could not confirm readiness for " + name + ". " + error;
    } else {
      boot.state = "ready";
      if (!wasReady && !observing) recordLoadTime(model, (Date.now() - started) / 1000);
      const context = Number.isInteger(result.context_length)
        ? " · " + result.context_length.toLocaleString() + " tokens" : "";
      const cards = result.gpu_ids?.length ? " · GPU " + result.gpu_ids.join(", ") : "";
      boot.text = "Hello! " + name + " is ready" + cards + context;
      if (chatLoadInfo.has(model)) chatLoadInfo.get(model).ready = true;
    }
    renderBoot(id);
    if (chatId === id && chatBoundModel === model) {
      $("#chat-status").textContent = error ? "Check availability or retry model load." : "Ready for your message.";
      renderModelAvailability();
    }
    chatOptionsAt = 0;
    refreshChatOptions();
  }
  async function pollBoot() {
    if (boot.state !== "pending") return;
    if (!document.hidden && chatId === id) {
      try {
        sample = await api("chat/load-status?profile=" + encodeURIComponent(model), undefined, 35000);
      } catch { sample = null; }
      if (boot.state !== "pending") return;
      if (observing && sample?.state === "ready") { finish(sample); return; }
      tick();
    }
    nextPoll = setTimeout(pollBoot, 6000);
  }
  tick();
  if (chatId === id) renderModelAvailability();
  timer = setInterval(tick, 1000);
  deadline = setTimeout(() => finish(null, "Check the rig before retrying."), Math.max(1, started + 900000 - Date.now()));
  if (watch) nextPoll = setTimeout(pollBoot, observing ? 0 : 2500);
  if (observing) return;
  try {
    const result = await api("chat/conversations/" + encodeURIComponent(id) + "/prepare", {});
    if (result.state === "ready") finish(result);
    else if (watch && ["waiting", "loading", "queued", "starting"].includes(result.state)) observing = true;
    else finish(null, "Orchestration did not confirm the load.");
  } catch (e) {
    // The rig can finish a load after the HTTP request times out. Never repeat the POST.
    if (watch && (!e.status || [408, 502, 504].includes(e.status) || /not ready|timed out/i.test(e.message))) {
      observing = true;
      tick();
    } else finish(null, e.message);
  }
}
$("#chat-retry").onclick = () => prepareChat(chatId, chatBoundModel);
$("#chat-new").onclick = async () => {
  try {
    const selected = $("#chat-model").value;
    if (isCodexChoice(selected) || isClaudeCode(selected)) {
      if (selected === "Codex" && !codexConnected) { toast("Connect a ChatGPT account first.", "bad"); return; }
      const cwd = $("#chat-workspace").value;
      if (tab === "coding" && !cwd) { toast("No coding repository is available.", "bad"); return; }
      const c = await api("chat/conversations", {model: selected,
        cwd: tab === "coding" ? cwd : undefined, mode: tab === "coding" ? "coding" : "chat"});
      if (isClaudeCode(selected) ? canSaveClaudeSettings() : canSaveCodexModel())
        await saveCodexSettings(c.id, selected);
      await openChat(c.id);
      if (tab === "coding" && narrowCodingLayout.matches) setMobileCodingView("chat");
      $("#chat-input").focus(); return;
    }
    if (!selected) { $("#chat-status").textContent = "Choose a chat model first."; return; }
    const loaded = (chatOptions?.loaded_models || []).filter((m) => m.id !== selected);
    if (selected !== "Claude" && loaded.length && !chatLoadInfo.get(selected)?.ready) {
      if (loaded.some((m) => !chatLoadInfo.has(m.id))) {
        $("#chat-status").textContent = "A non-chat rig model is loaded. Release it from Fleet before loading another chat model."; return;
      }
      const live = loaded.reduce((n, m) => n + (m.live_chats || 0), 0);
      if (!confirm(`Load ${selected} for a new chat?\n\nThis resets ${live} live chat context(s) on ` +
          `${loaded.map((m) => m.id).join(", ")}. Saved conversations and messages remain available.`)) return;
      await api("chat/loaded-model/reset", {model: selected,
        expected_loaded: (chatOptions?.loaded_models || []).map((m) => m.id)});
    }
    const mode = tab === "coding" ? "coding" : "chat";
    const cwd = mode === "coding" ? $("#chat-workspace").value : undefined;
    if (mode === "coding" && !cwd) { toast("No coding repository is available.", "bad"); return; }
    if (chatLoadInfo.has(selected)) $("#chat-status").textContent = "Creating a new chat…";
    const c = await api("chat/conversations", {model: selected, mode, cwd});
    await openChat(c.id);
    if (tab === "coding" && narrowCodingLayout.matches) setMobileCodingView("chat");
    $("#chat-input").focus();
    if (chatOptions?.loaded_models?.some(m => m.kind === "shared" && m.id === selected)) {
      $("#chat-status").textContent = "Conversation saved. The first message will request a context sized for its contents.";
    } else if (hasDashboardPermission("model-control")) prepareChat(c.id, c.model);
    else $("#chat-status").textContent = "Conversation saved. Its first message will request the selected model.";
  } catch (e) { $("#chat-status").textContent = "Could not start chat. " + e.message; }
};
$("#chat-delete").onclick = async () => {
  if (!chatId || busyChats.has(chatId) || !confirm("Delete this saved conversation?")) return;
  try {
    const response = await fetch(dashboardApiUrl("chat/conversations/" + encodeURIComponent(chatId)),
      {method: "DELETE", headers: {"Content-Type": "application/json"}, body: "{}"});
    if (!response.ok) throw new Error("delete failed: " + response.status);
    chatSnapshots.delete(chatId);
    chatScrollPositions.delete(chatId);
    openChatTabs = openChatTabs.filter((id) => id !== chatId); saveChatTabs(); chatId = "";
    selectedChats.delete(tab);
    await loadChat();
    toast("Conversation deleted.", "good");
  } catch (e) { toast(e.message, "bad"); }
};
async function streamChatTurn(id, body, onDelta, onProgress) {
  const response = await fetch(dashboardApiUrl("chat/conversations/" + encodeURIComponent(id) + "/turn"), {
    method: "POST", headers: {"Content-Type": "application/json", "Accept": "text/event-stream"},
    body: JSON.stringify({...body, stream: true})});
  if (!response.ok || !response.body) {
    let error = {}; try { error = await response.json(); } catch (e) {}
    const failure = new Error(error.error?.message || error.error || "Streaming request failed: " + response.status);
    failure.status = response.status;
    throw failure;
  }
  const reader = response.body.getReader(), decoder = new TextDecoder();
  let buffer = "", completed = null;
  while (true) {
    const {value, done} = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, {stream: true});
    buffer = buffer.replace(/\r\n/g, "\n");
    let boundary;
    while ((boundary = buffer.indexOf("\n\n")) >= 0) {
      const frame = buffer.slice(0, boundary); buffer = buffer.slice(boundary + 2);
      const data = frame.split("\n").filter((line) => line.startsWith("data:"))
        .map((line) => line.slice(5).trimStart()).join("\n");
      if (!data) continue;
      const event = JSON.parse(data);
      if (event.type === "accepted" && event.turn_id && body.ack_only) {
        // Older Gateways keep streaming. The saved turn outlives this reader.
        reader.cancel().catch(() => {});
        return event;
      }
      if (event.type === "accepted" && id === chatId && canStopAgent(chatBoundModel))
        $("#chat-stop").hidden = false;
      if (event.type === "delta") onDelta(event.text || "");
      if (event.type === "activity") onProgress(event.event || {});
      if (event.type === "error") throw new Error(event.message || "Model stream failed");
      if (event.type === "done") completed = event;
    }
  }
  if (!completed) throw new Error("Model stream ended before the reply was saved");
  return completed;
}
async function startClaudeTurn(id, body, previous) {
  try {
    return await streamChatTurn(id, {...body, ack_only: true}, () => {}, () => {});
  } catch (error) {
    if (error.status && error.status < 500) throw error;
    // The acknowledgement itself may have been lost. Only read, never replay the POST.
    const prompt = body.message.trim() || "Please analyze the attached file.";
    for (const delay of [0, 1000, 2500]) {
      if (delay) await new Promise(resolve => setTimeout(resolve, delay));
      const snapshot = await fetchChatSnapshot(id).catch(() => null);
      const turn = snapshot?.last_turn;
      if (turn?.id && turn.id !== previous?.id && turn.prompt === prompt)
        return {turn_id: turn.id};
    }
    const uncertain = new Error("Could not confirm delivery. Check the saved conversation before resending.");
    uncertain.unconfirmed = true;
    uncertain.previousId = previous?.id;
    throw uncertain;
  }
}
async function steerClaude(id, turn, message) {
  if (!turn?.id || turn.state !== "running") throw new Error("Refresh the conversation to check the active turn.");
  try {
    await api("chat/conversations/" + encodeURIComponent(id) + "/agent/steer",
      {turn_id: turn.id, message, compact_response: true});
    toast("Guidance sent to Claude. The current tool may finish first.");
  } catch (error) {
    if (error.message === "Not an active Codex conversation")
      throw new Error("This Gateway needs the Claude steering update. Your draft is saved.");
    if (!error.status || error.status >= 500) {
      // A lost acknowledgement must never trigger a second send.
      const current = await fetchChatSnapshot(id).catch(() => null);
      const last = current?.last_turn;
      if (last?.id === turn.id && last.steers?.slice(turn.steers?.length || 0)
          .some(item => item.content === message)) return;
      throw new Error("Could not confirm guidance. Check the conversation before resending.");
    }
    if (error.status !== 409 || error.message !== "Claude Code has finished this turn") throw error;
    await startClaudeTurn(id, {model: "Claude Code", message, compact_response: true}, turn);
    toast("Claude finished before the message arrived. Started the next turn.");
  }
}
async function deliverCodexAtNextBoundary(id, turnBody, preferSteer) {
  let steer = preferSteer;
  const previousId = chatSnapshots.get(id)?.last_turn?.id;
  for (let attempt = 0; attempt < 3; attempt++) {
    if (steer && (turnBody.images?.length || turnBody.image_transfers?.length || turnBody.transfers?.length))
      throw new Error("The active turn cannot accept attachments. They remain attached; send them when it finishes.");
    try {
      const path = "chat/conversations/" + encodeURIComponent(id) +
        (steer ? "/agent/steer" : "/turn");
      const body = steer ? {message: turnBody.message, compact_response: true} : turnBody;
      const result = await api(path, body, 30000);
      if (!result?.turn_id && !result?.codex_turn_id && !result?.accepted && !result?.conversation)
        throw new Error("Missing acknowledgement");
      return {delivery: steer ? "steer" : "turn", result};
    } catch (error) {
      if (!error.status || error.status >= 500) {
        scheduleChatReconnect();
        const uncertain = new Error("Delivery unconfirmed. Check the saved chat before resending.");
        uncertain.unconfirmed = true;
        uncertain.previousId = previousId;
        throw uncertain;
      }
      // Only a local turn starting or ending permits switching delivery modes.
      // Model or history conflicts must reach the user unchanged.
      const boundary = steer
        ? ["This Codex conversation no longer has a running turn", "Codex no longer has an active turn to steer"]
        : ["This Codex conversation already has a running turn", "This conversation already has a running turn"];
      if (error.status !== 409 || !boundary.includes(error.message) || attempt === 2) throw error;
      steer = !steer;
    }
  }
}
function scrollChatToEnd() {
  const scroller = chatScrollContainer($("#chat-messages"));
  scroller.scrollTop = scroller.scrollHeight;
}
async function syncAcceptedChat(id) {
  if (chatId !== id || !["chat", "coding"].includes(tab)) return;
  try {
    await openChat(id, false, true);
  } catch (error) {
    // Delivery succeeded. A failed read must never invite a duplicate send.
    if (id !== chatId || [401, 403, 404].includes(error.status)) return;
    $("#chat-status").textContent = "Message sent. Reconnecting...";
    setTimeout(() => {
      if (id === chatId && ["chat", "coding"].includes(tab)) syncAcceptedChat(id);
    }, 3000);
  }
}
function localAgentPrompt(prompt, output) {
  const match = prompt.match(/^\/local-agent\s+(coding|research|research-web|coding-read)\s+([\s\S]+)$/i);
  if (!match || !match[2].trim()) {
    output("Use /local-agent research <task>, research-web <public task>, coding <task>, or coding-read <workspace task>.");
    return;
  }
  const selected = match[1].toLowerCase();
  const role = selected === "research-web" ? "research" : selected === "coding-read" ? "coding" : selected;
  const task = match[2].trim();
  const profile = selected === "research-web" ? "public_research" :
    selected === "coding-read" ? "workspace_read" : "none";
  return "Call local_agents.delegate_task exactly once with " +
    "agent_type=" + JSON.stringify(role) + ", tool_profile=" + JSON.stringify(profile) +
    ", and task=" + JSON.stringify(task) +
    ". Use the returned local child answer and receipt to respond. " +
    "Do not spawn a cloud subagent or choose a GPU card.";
}
$("#chat-form").onsubmit = async (event) => {
  event.preventDefault();
  const input = $("#chat-input"); let prompt = input.value.trim();
  if (navigator.onLine === false) { toast("Offline. Your message is still in the composer.", "bad"); return; }
  if (!checkChatLength(prompt)) return;
  if (pendingChatAttachments.has(chatComposerKey)) {
    toast("Wait for your attachments to finish before sending.", "bad");
    return;
  }
  const cloud = isCodexChoice($("#chat-model").value);
  const steering = !!((cloud || isClaudeCode($("#chat-model").value)) && chatId && busyChats.has(chatId));
  if (bootPending(chatId) || boots.get(chatId)?.state === "failed" || (busyChats.has(chatId) && !steering)) return;
  const model = $("#chat-model").value;
  if (!chatId && tab === "coding" && !$("#chat-workspace").value) {
    toast("Choose a coding workspace before sending a message.", "bad");
    return;
  }
  if (!readsImages(model) && chatImages.length) {
    chatImageWarning = IMAGE_HINT + " Or remove the image to send text only.";
    $("#chat-status").textContent = chatImageWarning;
    renderPendingChatImages();
    return;
  }
  const turnImages = readsImages(model) ? chatImages.map(({name, type, data_url, transfer_id}) => ({name, type, data_url, transfer_id})) : [];
  const turnFiles = chatFiles.map(({id, name, type}) => ({id, name, type}));
  if (cloud && prompt.toLowerCase().startsWith("/local-agent")) {
    prompt = localAgentPrompt(prompt, showChatCommandOutput);
    if (!prompt) return;
  }
  if (!checkChatLength(prompt)) return;
  if (cloud && prompt.startsWith("/")) {
    input.value = ""; renderCodexSlashMenu();
    try { await runCodexSlashCommand(prompt); }
    catch (e) { showChatCommandOutput(e.message); }
    return;
  }
  if ((!prompt && !turnImages.length && !turnFiles.length) || (!model && !cloud)) return;
  if (cloud && !codexConnected) { toast("Connect a ChatGPT account first.", "bad"); return; }
  if (chatId && model !== chatBoundModel) {
    $("#chat-status").textContent = "Choose Continue with selected model or New conversation first.";
    return;
  }
  if (steering) {
    if (!prompt) return;
    if (turnImages.length || turnFiles.length) {
      toast("Steering accepts text only. Send attachments after this turn finishes.", "bad");
      return;
    }
    const id = chatId;
    if (isClaudeCode(model)) {
      const original = input.value;
      clearSentText(id);
      try {
        await steerClaude(id, currentChatSnapshot?.last_turn, prompt);
      } catch (error) {
        restoreUnsentText(id, original, error);
        toast(error.message, "bad");
      }
      await syncAcceptedChat(id);
      return;
    }
    clearSentText(id);
    const pending = document.createElement("div");
    pending.className = "chat-message user";
    pending.textContent = prompt;
    const transcript = $("#chat-messages");
    const position = captureTranscriptPosition(transcript);
    $("#chat-live").before(pending);
    restoreTranscriptPosition(transcript, position);
    try {
      const delivered = await deliverCodexAtNextBoundary(id,
        {model, message: prompt, images: [], transfers: [], compact_response: true}, true);
      chatDrafts.delete(id);
      if (chatId !== id) return;
      await syncAcceptedChat(id);
      toast(delivered.delivery === "steer" ? "Steered the active turn." : "Started the next turn.");
    } catch (e) {
      pending.remove();
      restoreUnsentText(id, prompt, e);
      toast("Could not steer Codex: " + e.message, "bad");
      await refreshCodexApprovals(id);
    }
    return;
  }
  const pendingPrompt = input.value;
  const pending = document.createElement("div"); pending.className = "chat-message user";
  const pendingMeta = document.createElement("div"); pendingMeta.className = "meta";
  setChatMeta(pendingMeta, "user · " + model, new Date());
  const pendingBody = document.createElement("div"); pendingBody.className = "chat-body";
  renderChatMarkdown(pendingBody, prompt || "Please analyze the attached file.");
  pending.append(pendingMeta, pendingBody);
  if (turnImages.length || turnFiles.length) { const attachments = document.createElement("div");
    attachments.className = "chat-attachments";
    renderChatImages(attachments, turnImages);
    for (const file of turnFiles) { const label = document.createElement("div"); label.className = "chat-image";
      label.textContent = file.name + " — attached file"; attachments.append(label); }
    pending.append(attachments); }
  boots.delete(chatId);
  $("#chat-boot")?.remove();
  const transcript = $("#chat-messages"); transcript.insertBefore(pending, $("#chat-live"));
  const draftKey = chatComposerKey;
  clearSentText(draftKey);
  $("#chat-send").disabled = true; $("#chat-model").disabled = true;
  const started = Date.now(), progress = $("#chat-progress");
  progress.hidden = false;
  syncChatLive();
  const modelReady = isClaudeCode(model) || !!chatLoadInfo.get(model)?.ready;
  const resuming = chatId && currentChatSnapshot?.id === chatId && currentChatSnapshot.thread_id;
  progress.textContent = cloud ? (resuming ? "Resuming Codex conversation..." : "Sending to Codex...") : modelReady ? "Generating with " + model + "..." : loadingText(model, started);
  requestAnimationFrame(() => {
    if (pending.isConnected) scrollChatToEnd();
  });
  let phase = cloud ? "Working" : modelReady ? "Generating" : "Loading";
  let checking = false, finished = false;
  const timer = setInterval(async () => {
    if (finished || checking || document.hidden || chatId !== sendingId || tab !== sendingMode) return;
    checking = true;
    try {
      if (phase === "Loading" && !isClaudeCode(model)) { const opts = await api("chat/options?include_providers=false");
        if ((opts.models || []).some((m) => m.id === model && m.ready)) phase = "Generating"; }
    } catch (e) { /* The turn request reports the actual failure. */ }
    finally { checking = false; }
    if (!finished && chatId === sendingId && tab === sendingMode) progress.textContent = phase === "Loading" ? loadingText(model, started) :
      phase + " " + model + " - " + loadDuration((Date.now() - started) / 1000) + " elapsed";
  }, 5000);
  $("#chat-status").textContent = cloud ? (tab === "coding" ? "Codex is working in the selected workspace..." :
    "Codex is researching...") : modelReady ? "Model is loaded; generating a reply..." : "Preparing model and waiting for a reply...";
  let sendingId = chatId;
  const sendingMode = tab;
  let agentAccepted = false;
  let streamingAnswer = null;
  try {
    if (!chatId) {
      const c = await api("chat/conversations", {model, mode: tab === "coding" ? "coding" : "chat",
          cwd: tab === "coding" ? $("#chat-workspace").value : undefined});
      if (isClaudeCode(model) ? canSaveClaudeSettings() : isCodexChoice(model) && canSaveCodexModel())
        await saveCodexSettings(c.id, model);
      chatImageDrafts.delete("new:" + c.mode);
      chatFileDrafts.delete("new:" + c.mode);
      sendingId = c.id;
      if (tab === sendingMode && !chatId) {
        chatComposerKey = c.id;
        chatId = c.id;
        chatBoundModel = c.model;
        selectedChats.set(c.mode, c.id);
      }
    }
    if (cloud || isClaudeCode(model)) await codexSettingsPending;
    busyChats.add(sendingId); chatBusy = busyChats.has(chatId);
    renderLoadedChatModels();

    const turnBody = {model, message: prompt, compact_response: true,
      images: turnImages.filter((image) => !image.transfer_id),
      image_transfers: turnImages.filter((image) => image.transfer_id).map((image) => image.transfer_id),
      transfers: turnFiles.map((file) => file.id)};
    let out;
    if (isClaudeCode(model)) {
      const previous = currentChatSnapshot?.id === sendingId ? currentChatSnapshot.last_turn : null;
      out = await startClaudeTurn(sendingId, turnBody, previous);
    } else if (!cloud) {
      streamingAnswer = document.createElement("div"); streamingAnswer.className = "chat-message assistant";
      const meta = document.createElement("div"); meta.className = "meta";
      setChatMeta(meta, "assistant · " + model, new Date());
      const content = document.createElement("div"); content.className = "chat-body";
      content.style.whiteSpace = "pre-wrap"; content.textContent = "Thinking…";
      const toolActivity = document.createElement("details"); toolActivity.className = "chat-activity";
      streamingAnswer.append(meta, content, toolActivity);
      if (chatId === sendingId) transcript.insertBefore(streamingAnswer, $("#chat-live"));
      let answer = "", events = [];
      out = await streamChatTurn(sendingId, turnBody, (delta) => {
        const follow = transcriptAtBottom(chatScrollContainer(transcript));
        answer += delta; content.textContent = answer;
        if (follow && chatId === sendingId) scrollChatToEnd();
      }, (event) => {
        const follow = transcriptAtBottom(chatScrollContainer(transcript));
        events.push(event); renderChatActivity(toolActivity, events, true);
        content.textContent = answer || "Working through tools…";
        if (chatId === sendingId && currentChatSnapshot) {
          $("#chat-status").textContent = chatContextStatus(currentChatSnapshot, null, true);
          refreshLocalContextMeter(sendingId, true);
        }
        if (follow && chatId === sendingId) scrollChatToEnd();
      });
    } else {
      const delivered = await deliverCodexAtNextBoundary(sendingId, turnBody, false);
      out = delivered.result;
      if (delivered.delivery === "steer") toast("The turn was still active, so your message was added as guidance.");
    }
    agentAccepted = (cloud || isClaudeCode(model)) && !!(out.turn_id || out.codex_turn_id);
    chatImageDrafts.delete(sendingId);
    chatFileDrafts.delete(sendingId);
    if (chatId === sendingId) {
      chatImages.splice(0, turnImages.length);
      chatFiles.splice(0, turnFiles.length);
      renderPendingChatImages();
    }
    await syncAcceptedChat(sendingId);
  } catch (e) {
    if (agentAccepted) {
      void syncAcceptedChat(sendingId);
      return;
    }
    if (streamingAnswer) streamingAnswer.querySelector(".chat-body").textContent =
      "Turn failed. Completed tool steps are shown below and saved for retry.";
    const failure = document.createElement("div"); failure.className = "line bad";
    failure.setAttribute("role", "alert");
    failure.textContent = e.unconfirmed ? e.message : (cloud || isClaudeCode(model)) && e.status === 409
      ? "Message not sent. " + e.message
      : "Reply failed: " + e.message.replace(/[.]+$/, "") + ". No reply was saved. Use Edit message or Retry below.";
    if (!cloud && !e.unconfirmed && e.status !== 409) addFailedTurnActions(failure, pendingPrompt, sendingId,
      turnFiles.map((file) => ({name: file.name})));
    pending.after(failure);
    if (chatId === sendingId) $("#chat-status").textContent = e.message;
    restoreUnsentText(sendingId || draftKey, pendingPrompt, e);
    if (cloud || isClaudeCode(model)) toast(e.unconfirmed ? e.message : "Chat failed: " + e.message, "bad"); }
  finally { finished = true; clearInterval(timer); if (!agentAccepted) busyChats.delete(sendingId); chatBusy = busyChats.has(chatId);
    if (chatId === sendingId && !agentAccepted) { progress.hidden = true; syncChatLive();
      $("#chat-send").disabled = false; $("#chat-model").disabled = false; }
    loadChat().catch(() => {}); }
};

async function stopActiveTurn(side = false) {
  const id = side ? sideId : chatId;
  const snapshot = side ? sideSnapshot : currentChatSnapshot;
  const model = side ? snapshot?.model : chatBoundModel;
  if (!id || !canStopAgent(model) || !(busyChats.has(id) || snapshot?.auto_continue)) return;
  const button = $(side ? "#side-stop" : "#chat-stop");
  if (button.disabled) return;
  button.disabled = true;
  const turnId = snapshot?.id === id && (snapshot.last_turn?.state === "running" || snapshot.auto_continue)
    ? snapshot.last_turn?.id : undefined;
  try {
    await api("chat/conversations/" + encodeURIComponent(id) + "/agent/interrupt", {turn_id: turnId});
    toast("Stop requested. Automatic recovery cancelled.");
  } catch (error) {
    toast("Could not stop " + model + ": " + error.message, "bad");
  } finally {
    button.disabled = false;
    if (side && id === sideId) refreshSideChat();
    else if (id === chatId) openChat(id, false, true).catch(() => {});
  }
}
$("#chat-stop").onclick = () => stopActiveTurn();
$("#side-stop").onclick = () => stopActiveTurn(true);
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || event.isComposing || event.repeat || event.defaultPrevented ||
      !(tab === "chat" || tab === "coding")) return;
  if (tab === "coding" && narrowCodingLayout.matches && mobileDrawerView()) {
    event.preventDefault();
    if (explorerPathMenu.hidden) dismissCodingDrawer();
    return;
  }
  const side = !!event.target.closest?.("#coding-side-chat, #coding-editor-tabs .chat-tab-wrap");
  if (!side && (mainPaneCovered() || event.target.closest?.(".coding-editor-panel"))) return;
  if ($(side ? "#side-stop" : "#chat-stop").hidden) return;
  event.preventDefault();
  stopActiveTurn(side);
});

function renderAgentApprovals(box, id, state, refresh) {
  const approvalSignature = JSON.stringify(state.approvals || []);
  if (box.dataset.signature !== approvalSignature) {
    box.replaceChildren(); box.dataset.signature = approvalSignature;
    box.hidden = !(state.approvals || []).length;
    for (const approval of state.approvals || []) {
      const detail = document.createElement("div"), p = approval.params || {};
      detail.textContent = (p.reason || "Codex requests approval") + "\n" +
        (p.command || p.cwd || p.grantRoot || "File change in workspace") +
        ((approval.preview && approval.preview.changes) ? "\n" +
          approval.preview.changes.map((change) => change.path + "\n" + (change.diff || "")).join("\n").slice(0, 20000) : "");
      box.append(detail);
      for (const decision of hasDashboardPermission("approve") ? ["accept", "decline"] : []) {
        const button = document.createElement("button"); button.className = "act"; button.type = "button";
        button.textContent = decision === "accept" ? "Approve once" : "Decline";
        button.onclick = async () => { try { await api("chat/conversations/" + encodeURIComponent(id) +
          "/agent/approval", {request_id: approval.id, decision}); await refresh(); }
          catch (e) { toast("Approval failed: " + e.message, "bad"); } };
        box.append(button);
      }
    }
  }
}

let agentRefresh = null;
async function refreshCodexApprovals(id) {
  if (agentRefresh?.id === id) {
    agentRefresh.queued = true;
    return;
  }
  const request = {id, queued: false};
  agentRefresh = request;
  try { await updateCodexAgent(id); }
  finally {
    if (agentRefresh === request) {
      agentRefresh = null;
      if (request.queued && chatId === id && !document.hidden)
        setTimeout(() => refreshCodexApprovals(id), 150);
    }
  }
}
async function updateCodexAgent(id) {
  if (!id || chatId !== id || !isCodexChoice(chatBoundModel)) return;
  try {
    const opening = chatOpening;
    const request = agentRefresh;
    const state = await api("chat/conversations/" + encodeURIComponent(id) + "/agent", undefined, 12000);
    if (request !== agentRefresh) return;
    if (id !== chatId || opening !== chatOpening || !["chat", "coding"].includes(tab)) return;
    if (state.thread_id) watchCodexEvents(id);
    const finishedCompaction = pendingCodexCompaction?.id === id && (state.events || []).some((event) =>
      event.method === "thread/compacted" &&
      (Date.parse(event.received_at) || 0) >= pendingCodexCompaction.startedAt);
    if (finishedCompaction) {
      pendingCodexCompaction = null;
      await openChat(id, false, true);
      showChatCommandOutput("Codex context compaction finished.");
      return;
    }
    updateCodexLimitAlert(state.rate_limits);
    if (currentChatSnapshot?.id === id) {
      if (state.context) {
        currentChatSnapshot.context_length = state.context.context_window;
        currentChatSnapshot.last_total_tokens = state.context.used_tokens;
      }
      if ($("#chat-switch").hidden)
        $("#chat-status").textContent = chatContextStatus(
          currentChatSnapshot, state.context, state.context_pending);
    }
    const snapshotTurn = currentChatSnapshot?.id === id ? currentChatSnapshot.last_turn : null;
    if (state.turn && currentChatSnapshot?.id === id &&
        (snapshotTurn?.id !== state.turn.id || snapshotTurn?.state !== state.turn.state)) {
      await openChat(id, false, true);
      await loadChat();
      return;
    }
    const active = !!state.active || state.turn?.state === "running";
    if (active) busyChats.add(id);
    if (!active && state.turn && state.turn.state !== "running") {
      busyChats.delete(id);
      chatBusy = false;
      const snapshotState = currentChatSnapshot?.last_turn?.state;
      if (snapshotState === "running" || snapshotState !== state.turn.state) {
        await openChat(id, false, true);
        await loadChat();
        return;
      }
    }
    chatBusy = busyChats.has(id);
    $("#chat-stop").hidden = !(chatBusy || currentChatSnapshot?.auto_continue) || !hasDashboardPermission("interrupt");
    $("#chat-send").disabled = !codexConnected;
    $("#chat-send").title = chatBusy ? "Steer active turn" : "Send message";
    $("#chat-send").setAttribute("aria-label", $("#chat-send").title);
    const transcript = $("#chat-messages");
    const position = captureTranscriptPosition(transcript);
    const activity = state.turn?.state === "running"
      ? mergeCodexActivity(id, snapshotTurn ?? state.turn, [...(currentChatSnapshot?.last_turn?.activity || []), ...(state.events || [])])
      : [];
    const timeline = $("#chat-running-timeline");
    if (timeline) {
      renderCodexTurnTimeline(timeline, currentChatSnapshot?.last_turn, activity);
      $("#chat-agent-events").hidden = true;
    } else renderChatActivity($("#chat-agent-events"), activity, busyChats.has(id));
    applyDesktopToolPagination();
    const box = $("#chat-approvals");
    renderAgentApprovals(box, id, state, () => refreshCodexApprovals(id));
    const last = (state.events || []).at(-1);
    if (busyChats.has(id) && last && last.item && chatId === id)
      $("#chat-progress").textContent = "Codex: " + (last.item.diagnostic || last.item.status === "failed"
        ? codexActivityLine(last) : last.item.type + (last.item.command ? " — " + last.item.command : ""));
    syncChatLive();
    restoreTranscriptPosition(transcript, position);
  } catch (e) { /* A turn request reports failures. */ }
}
function updateClaudeProgress(turn) {
  const start = Date.parse(turn.created_at);
  const elapsed = Number.isFinite(start) ? " - " + loadDuration((Date.now() - start) / 1000) + " elapsed" : "";
  $("#chat-progress").textContent = "Claude Code is working" + elapsed;
}
const localTurnRefreshes = new Map();
async function refreshActiveLocalTurn(id) {
  if (!id || chatId !== id || isCodexChoice(chatBoundModel) || !busyChats.has(id)) return;
  if (bootPending(id) || localTurnRefreshes.has(id)) return;
  const token = {};
  localTurnRefreshes.set(id, token);
  try {
    const opening = chatOpening;
    const [conversation, options] = await Promise.all([fetchChatSnapshot(id),
      isClaudeCode(chatBoundModel) ? null : api("chat/options?include_providers=false", undefined, 10000).catch(() => null)]);
    if (localTurnRefreshes.get(id) !== token) return;
    if (opening !== chatOpening || chatId !== id || bootPending(id) || !busyChats.has(id)) return;
    if (options) chatPlacements = options.chat_placements || [];
    if (conversation.last_turn?.state === "running") {
      if ((isClaudeCode(chatBoundModel) || conversation.last_turn.activity?.length) && chatSnapshotChanged(currentChatSnapshot, conversation)) {
        rememberChatSnapshot(conversation);
        showChatSnapshot(conversation, true);
      }
      if (chatId === id) {
        if (isClaudeCode(chatBoundModel)) updateClaudeProgress(conversation.last_turn);
        const hasToolStep = (conversation.last_turn.activity || []).some((event) => event.type === "tool");
        $("#chat-status").textContent = chatContextStatus(conversation, null, hasToolStep);
      }
      return;
    }
    busyChats.delete(id); chatBusy = false;
    rememberChatSnapshot(conversation);
    showChatSnapshot(conversation, true);
    await loadChat();
  } catch (e) {
    if (id === chatId && busyChats.has(id) && isClaudeCode(chatBoundModel))
      $("#chat-status").textContent = "Message accepted. Reconnecting to Claude Code...";
  } finally { if (localTurnRefreshes.get(id) === token) localTurnRefreshes.delete(id); }
}
function recoverChat(resume = false) {
  if (!chatId || (tab !== "chat" && tab !== "coding") || document.hidden) return;
  if (resume) {
    localTurnRefreshes.delete(chatId);
    agentRefresh = null;
    watchCodexEvents("");
    if (currentChatSnapshot?.id === chatId) {
      if (currentChatSnapshot.thread_id && isCodexChoice(chatBoundModel)) watchCodexEvents(chatId);
      if (currentChatSnapshot.anchor_state === "linked") void refreshChatAnchor(currentChatSnapshot);
    }
    if (isCodexChoice(chatBoundModel) || !busyChats.has(chatId))
      void catchUpTranscript(chatId, chatOpening, currentChatSnapshot, reconnectEpoch);
  }
  if (isCodexChoice(chatBoundModel)) refreshCodexApprovals(chatId);
  else if (!busyChats.has(chatId)) return;
  else refreshActiveLocalTurn(chatId);
}
let nextRecovery = 0;
setInterval(() => {
  if (document.hidden || !chatId || (tab !== "chat" && tab !== "coding")) return;
  if (Date.now() < nextRecovery && (lightweight || !(busyChats.has(chatId) && (isCodexChoice(chatBoundModel) || isClaudeCode(chatBoundModel))))) return;
  // A connected stream already signals changes. Keep a slower idle safety poll.
  const streaming = codexEventChat === chatId && codexEventSource?.readyState === EventSource.OPEN;
  nextRecovery = Date.now() + (streaming && !busyChats.has(chatId) ? 30000 : 10000);
  recoverChat();
}, 2500);
// A Wi-Fi/cellular handoff can leave navigator.onLine true and the old
// stream apparently OPEN. Re-read durable state without replaying a send.
let reconnectTimer, reconnectEpoch = 0;
async function catchUpTranscript(id, opening, prior, epoch, attempt = 0) {
  const current = () => epoch === reconnectEpoch && id === chatId && opening === chatOpening &&
    prior === currentChatSnapshot && !document.hidden && ["chat", "coding"].includes(tab);
  if (!current() || bootPending(id)) return;
  try {
    const snapshot = await fetchChatSnapshot(id);
    if (!current() || bootPending(id) || (snapshot.mode || "chat") !== tab) return;
    if (chatSnapshotChanged(prior, snapshot)) {
      rememberChatSnapshot(snapshot);
      showChatSnapshot(snapshot, true);
    }
  } catch (error) {
    if (current() && attempt < 2 && (!error.status || error.status >= 500))
      setTimeout(() => catchUpTranscript(id, opening, prior, epoch, attempt + 1), 2000 * (attempt + 1));
  }
}
function scheduleChatReconnect() {
  clearTimeout(reconnectTimer);
  ++reconnectEpoch;
  if (document.hidden || navigator.onLine === false) return;
  reconnectTimer = setTimeout(() => {
    if (document.hidden || navigator.onLine === false || !["chat", "coding"].includes(tab)) return;
    nextRecovery = Date.now() + 5000;
    recoverChat(true);
    if (sideId && tab === "coding") {
      sideRequest = null;
      sideRefreshAt = 0;
      void refreshSideChat();
    }
  }, 250);
}
document.addEventListener("visibilitychange", scheduleChatReconnect);
window.addEventListener("online", scheduleChatReconnect);
window.addEventListener("focus", scheduleChatReconnect);
navigator.connection?.addEventListener?.("change", scheduleChatReconnect);
window.addEventListener("pageshow", event => { if (event.persisted) scheduleChatReconnect(); });

let codingChatId = "";
let codingFile = null, pendingCodingFiles = null;
window.addEventListener("pagehide", () => {
  // Remember only tab references in this browser tab. Never serialize buffers or terminal data.
  const layout = pendingCodingFiles || {
    root: codingExplorerRoot, editor: codingFile?.key, right: rightFile?.key,
    files: codingDocumentOrder.filter(key => key.startsWith("file:")).map(key => ({
      path: codingDocuments.get(key).path, right: !!codingDocuments.get(key).right
    }))
  };
  try {
    sessionStorage.setItem("dash-coding-selection", JSON.stringify({
      ...layout, main: selectedChats.get("coding"), side: sideId
    }));
  } catch (_) {}
});
let codingExpanded = new Set();
let codingDocuments = new Map();
let codingDocumentOrder = [];
const codingImagePattern = /\.(?:png|jpe?g|gif|webp)$/i;
function codingDocumentDirty(doc = codingFile) {
  return !!(doc?.kind === "text" && doc.draft !== undefined && doc.draft !== doc.content);
}
function snapshotCodingEditor() {
  if (codingFile?.kind === "text" && !$("#coding-editor").hidden) {
    codingFile.draft = $("#coding-editor").value;
    codingFile.editing = true;
  }
}
function codingHasDirtyDocuments() {
  snapshotCodingEditor();
  return [...codingDocuments.values()].some(codingDocumentDirty);
}
function resetCodingDocuments() {
  pendingCodingFiles = null;
  for (const doc of codingDocuments.values()) doc.dispose?.();
  codingDocuments = new Map(); codingDocumentOrder = []; codingFile = null;
  showRightFile(null);
  renderCodingDocumentTabs();
}
function explorerAbsolutePath(workspace, path) {
  if (!path || path === ".") return workspace;
  const separator = /^[A-Za-z]:[\\/]/.test(workspace) || workspace.startsWith("\\\\") ? "\\" : "/";
  return workspace.replace(/[\\/]+$/, "") + separator + path.replace(/\//g, separator);
}

async function copyExplorerPath(workspace, path) {
  const fullPath = explorerAbsolutePath(workspace, path);
  try {
    await navigator.clipboard.writeText(fullPath);
    toast("Path copied", "good");
  } catch (_) {
    prompt("Copy path", fullPath);
  }
}

const explorerPathMenu = $("#explorer-path-menu");
let explorerPathTarget = null;
function showExplorerPathMenu(event, workspace, path) {
  if (!workspace) return;
  event.preventDefault();
  explorerPathTarget = event.currentTarget;
  explorerPathMenu.hidden = false;
  explorerPathMenu.onclick = () => {
    explorerPathMenu.hidden = true;
    explorerPathTarget?.focus();
    void copyExplorerPath(workspace, path);
  };
  const bounds = explorerPathTarget.getBoundingClientRect();
  const x = event.clientX || bounds.left;
  const y = event.clientY || bounds.bottom;
  explorerPathMenu.style.left = Math.max(0, Math.min(x, innerWidth - explorerPathMenu.offsetWidth - 8)) + "px";
  explorerPathMenu.style.top = Math.max(0, Math.min(y, innerHeight - explorerPathMenu.offsetHeight - 8)) + "px";
  explorerPathMenu.focus();
}
document.addEventListener("pointerdown", (event) => {
  if (!explorerPathMenu.contains(event.target)) explorerPathMenu.hidden = true;
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !explorerPathMenu.hidden) {
    explorerPathMenu.hidden = true;
    explorerPathTarget?.focus();
  }
});

function explorerEntryRow(button, workspace, path) {
  const row = document.createElement("div");
  row.className = "explorer-entry";
  button.oncontextmenu = (event) => showExplorerPathMenu(event, workspace, path);
  const copy = document.createElement("button");
  copy.type = "button";
  copy.className = "explorer-copy";
  copy.textContent = "Copy";
  copy.title = "Copy path";
  copy.setAttribute("aria-label", "Copy path for " + path);
  copy.onclick = () => copyExplorerPath(workspace, path);
  row.append(button, copy);
  return row;
}

$("#coding-root").oncontextmenu = (event) => showExplorerPathMenu(event, codingExplorerRoot, "");
$("#coding-copy-path").onclick = () => {
  if (codingFile?.workspace) void copyExplorerPath(codingFile.workspace, codingFile.path);
};

function explorerPath(operation, workspace, params) {
  return "chat/workspaces/" + operation + "?" + new URLSearchParams({root: workspace, ...params});
}
async function renderCodingDirectory(workspace, path, list) {
  const tree = await api(explorerPath("tree", workspace, {path}));
  if (codingExplorerRoot !== workspace || tab !== "coding") return;
  list.replaceChildren();
  for (const entry of tree.entries) {
    const item = document.createElement("li");
    const button = document.createElement("button"); button.type = "button";
    button.title = entry.path;
    const row = explorerEntryRow(button, workspace, entry.path);
    if (entry.type === "directory") {
      const children = document.createElement("ul");
      const setExpanded = (open) => {
        button.textContent = (open ? "▾ " : "▸ ") + entry.name;
        button.setAttribute("aria-expanded", String(open));
        children.hidden = !open;
      };
      button.onclick = async () => {
        const open = button.getAttribute("aria-expanded") !== "true";
        if (open) codingExpanded.add(entry.path); else codingExpanded.delete(entry.path);
        setExpanded(open);
        if (open && !children.dataset.loaded) {
          try { await renderCodingDirectory(workspace, entry.path, children); children.dataset.loaded = "true"; }
          catch (error) { codingExpanded.delete(entry.path); setExpanded(false); toast(error.message, "bad"); }
        }
      };
      const open = codingExpanded.has(entry.path);
      setExpanded(open); item.append(row, children);
      if (open) {
        await renderCodingDirectory(workspace, entry.path, children);
        children.dataset.loaded = "true";
      }
    } else {
      button.textContent = "  " + entry.name;
      button.setAttribute("aria-current", String(codingFile?.path === entry.path));
      button.onclick = () => loadCodingFile(entry.path).catch((error) => toast(error.message, "bad"));
      item.append(row);
    }
    list.append(item);
  }
  if (tree.truncated) {
    const item = document.createElement("li"); item.className = "line";
    item.textContent = "Directory listing limited to 150 entries."; list.append(item);
  }
}
async function loadCodingTree() {
  if (!codingExplorerRoot || tab !== "coding") return;
  const box = $("#coding-tree"); box.replaceChildren();
  const root = document.createElement("ul"); box.append(root);
  await renderCodingDirectory(codingExplorerRoot, ".", root);
}
function renderCodingPreview(content, numbered = false, preview = $("#coding-file-content")) {
  preview.replaceChildren();
  if (!numbered) {
    const plain = document.createElement("div"); plain.className = "coding-preview-plain";
    plain.textContent = content; preview.append(plain); return;
  }
  const lines = content.split(/\r\n|\n|\r/);
  preview.style.setProperty("--coding-gutter-width", Math.max(3, String(lines.length).length + 2) + "ch");
  const fragment = document.createDocumentFragment();
  lines.forEach((line, index) => {
    const row = document.createElement("div"); row.className = "coding-preview-row";
    const number = document.createElement("span"); number.className = "coding-preview-number";
    number.textContent = String(index + 1); number.setAttribute("aria-hidden", "true");
    const text = document.createElement("span"); text.className = "coding-preview-text";
    text.textContent = line;
    row.append(number, text); fragment.append(row);
  });
  preview.append(fragment);
}
function renderCodingDocumentTabs() {
  if (paneDrag) return;
  const tabs = $("#coding-editor-tabs");
  const coding = tab === "coding";
  document.querySelectorAll("#coding-editor-tabs .coding-editor-tab, #chat-tabs .coding-editor-tab").forEach((el) => el.remove());
  for (const key of codingDocumentOrder) {
    const doc = codingDocuments.get(key);
    if (!doc || (doc.right && !coding)) continue;
    const tab = document.createElement("div");
    tab.className = "coding-editor-tab " + doc.kind + (codingDocumentDirty(doc) ? " dirty" : "");
    const right = splitLayout.matches && doc.right;
    doc.key = key;
    if (doc.kind !== "terminal") enablePaneDrag(tab, key, !right);
    tab.setAttribute("role", "tab"); tab.setAttribute("aria-selected", String(right ? rightFile === doc : (!splitLayout.matches || !sideId) && doc === codingFile));
    tab.title = doc.path;
    const label = document.createElement("button"); label.type = "button"; label.className = "coding-editor-tab-label";
    label.textContent = doc.label || doc.path.split("/").at(-1);
    label.onclick = () => right ? showRightFile(doc) : activateCodingDocument(doc);
    const close = document.createElement("button"); close.type = "button"; close.className = "coding-editor-tab-close";
    close.textContent = "×"; close.setAttribute("aria-label", "Close " + (doc.label || doc.path));
    close.onclick = (event) => { event.stopPropagation(); closeCodingDocument(key); };
    tab.append(label, close); (right ? $("#chat-tabs") : tabs).append(tab);
  }
}
function showCodingEmptyState(message = "Open a file, show the workspace diff, or drag a chat tab here.") {
  $("#coding-terminal").hidden = true;
  codingFile = null; renderCodingDocumentTabs();
  $("#coding-window-title").textContent = "Coding workspace";
  $("#coding-file-path").textContent = "";
  $("#coding-copy-path").hidden = true;
  renderCodingPreview(message); $("#coding-file-content").hidden = false;
  $("#coding-editor").hidden = true; $("#coding-image-preview").hidden = true;
  $("#coding-edit").hidden = true; $("#coding-save").hidden = true; $("#coding-discard").hidden = true;
}
function activateCodingDocument(doc) {
  if (doc.right && splitLayout.matches) { showRightFile(doc); return; }
  if (sideId) selectSideChat("");
  if (codingFile !== doc) snapshotCodingEditor();
  codingFile = doc;
  renderCodingDocumentTabs();
  document.querySelectorAll("#coding-tree button[aria-current]").forEach((button) =>
    button.setAttribute("aria-current", String(button.title === doc.path)));
  $("#coding-window-title").textContent = (doc.label || doc.path) + " — LLM Gateway";
  $("#coding-copy-path").hidden = !doc.workspace;
  $("#coding-file-path").textContent = (doc.linked ? explorerAbsolutePath(doc.workspace, doc.path) + " (read only)" : doc.path) + (doc.truncated ? " · preview truncated" : "");
  $("#coding-file-content").hidden = true; $("#coding-editor").hidden = true;
  $("#coding-image-preview").hidden = true;
  $("#coding-terminal").hidden = doc.kind !== "terminal";
  if (doc.kind === "terminal") {
    $("#coding-edit").hidden = $("#coding-save").hidden = $("#coding-discard").hidden = true;
    doc.focus();
  } else if (doc.kind === "image") {
    const image = $("#coding-image"); image.alt = doc.path;
    image.src = dashboardApiUrl(explorerPath("image", doc.workspace, {path: doc.path}));
    image.onerror = () => chatLinkDialog(explorerAbsolutePath(doc.workspace, doc.path), "Could not display this image.");
    $("#coding-image-preview").hidden = false;
    $("#coding-edit").hidden = true; $("#coding-save").hidden = true; $("#coding-discard").hidden = true;
  } else if (doc.editing) {
    $("#coding-editor").value = doc.draft ?? doc.content;
    $("#coding-editor").hidden = false;
    $("#coding-edit").hidden = true; $("#coding-save").hidden = false; $("#coding-discard").hidden = false;
  } else {
    renderCodingPreview(doc.content, doc.kind === "text");
    $("#coding-file-content").hidden = false;
    $("#coding-edit").hidden = !hasDashboardPermission("workspace-write") || doc.workspace !== activeChatWorkspace || doc.read_only || doc.kind !== "text" || doc.truncated;
    $("#coding-save").hidden = true; $("#coding-discard").hidden = true;
  }
  if (narrowCodingLayout.matches) setMobileCodingFileOpen(true);
}
function closeCodingDocument(key) {
  const doc = codingDocuments.get(key);
  snapshotCodingEditor();
  if (doc && codingDocumentDirty(doc) && !confirm("Discard unsaved edits to " + doc.path + "?")) return;
  if (doc === rightFile) showRightFile(null);
  const index = codingDocumentOrder.indexOf(key);
  doc?.dispose?.();
  codingDocuments.delete(key); codingDocumentOrder = codingDocumentOrder.filter((item) => item !== key);
  if (doc === codingFile) {
    const left = codingDocumentOrder.filter((item) => !codingDocuments.get(item).right);
    const nextKey = left[Math.min(index, left.length - 1)];
    if (nextKey) activateCodingDocument(codingDocuments.get(nextKey));
    else showCodingEmptyState();
  } else renderCodingDocumentTabs();
}
async function readCodingTab(workspace, path) {
  if (codingImagePattern.test(path)) return {path, kind: "image", truncated: false};
  return {...await api(explorerPath("file", workspace, {path})), kind: "text"};
}
// Desktop-only assets are served by the signed-in loopback browser launcher.
let terminalLibrary;
function loadTerminalLibrary() {
  const load = (name) => new Promise((resolve, reject) => {
    const css = name.endsWith(".css");
    const el = document.createElement(css ? "link" : "script");
    if (css) el.rel = "stylesheet";
    el[css ? "href" : "src"] = "/dashboard/terminal/" + name;
    el.onload = resolve;
    el.onerror = () => reject(new Error("Reopen the updated Windows Gateway from its desktop shortcut."));
    document.head.append(el);
  });
  return terminalLibrary ??= Promise.all([load("xterm.css"), load("xterm.js"), load("addon-fit.js")])
    .catch(error => { terminalLibrary = null; throw error; });
}
const terminalButton = $("#coding-open-terminal");
if (dashboardSurface === "local" && location.origin === "http://127.0.0.1:18444") {
  fetch("/dashboard/terminal/status", {cache: "no-store"})
    .then(response => response.ok ? response.json() : null)
    .then(status => { terminalButton.hidden = status?.enabled !== true; })
    .catch(() => { terminalButton.hidden = true; });
}
terminalButton.onclick = async () => {
  const existing = codingDocuments.get("terminal");
  if (existing) return activateCodingDocument(existing);
  terminalButton.disabled = true;
  try {
    await loadExplorerRoots(false);
    if (!codingExplorerRoot) throw new Error("Choose a local workspace first.");
    await loadTerminalLibrary();
    if (tab !== "coding") return;
    const root = codingExplorerRoot, host = $("#coding-terminal");
    const term = new Terminal({fontSize: 13, cursorBlink: true, scrollback: 5000,
      theme: {background: "#101216", foreground: "#e4e8ee"}});
    const fit = new FitAddon.FitAddon();
    term.loadAddon(fit);
    const socket = new WebSocket("ws://" + location.host + "/dashboard/terminal");
    const send = data => {
      if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(data));
    };
    const observer = new ResizeObserver(() => { if (host.clientWidth && host.clientHeight) fit.fit(); });
    const doc = {kind: "terminal", path: "PowerShell in " + root, label: "PowerShell",
      focus() { fit.fit(); term.focus(); },
      dispose() {
        socket.onclose = socket.onmessage = null;
        observer.disconnect(); socket.close(); term.dispose(); host.replaceChildren(); host.hidden = true;
      }};
    host.hidden = false;
    term.open(host);
    observer.observe(host);
    socket.onopen = () => send({root, cols: term.cols, rows: term.rows});
    socket.onmessage = event => term.write(event.data);
    socket.onclose = event => {
      term.options.disableStdin = true;
      term.writeln(event.code === 1000 ? "\r\n[Shell exited]" : "\r\n[Disconnected. Close this tab and reopen Terminal.]");
    };
    term.onResize(({cols, rows}) => send({cols, rows}));
    term.onData(input => {
      for (let i = 0; i < input.length; i += 16384) send({input: input.slice(i, i + 16384)});
    });
    codingDocuments.set("terminal", doc); codingDocumentOrder.push("terminal");
    activateCodingDocument(doc);
  } catch (error) { toast(error.message, "bad"); }
  finally { terminalButton.disabled = false; }
};

let restoringFiles = false;
async function restoreCodingFiles(root) {
  const state = pendingCodingFiles;
  if (!state || restoringFiles) return;
  if (state.root !== root) { pendingCodingFiles = null; return; }
  restoringFiles = true;
  const originalSide = sideId, originalChat = chatId;
  try {
    const loaded = [];
    for (const item of state.files) {
      if (!item || typeof item.path !== "string") continue;
      try {
        const file = await readCodingTab(root, item.path);
        loaded.push({...file, workspace: root, right: splitLayout.matches && item.right, key: "file:" + item.path});
      } catch (_) { /* A missing or inaccessible file should not block its neighbors. */ }
      if (state !== pendingCodingFiles || tab !== "coding" || root !== codingExplorerRoot) return;
    }
    pendingCodingFiles = null;
    for (const doc of loaded) {
      if (codingDocuments.has(doc.key)) continue;
      codingDocuments.set(doc.key, doc);
      codingDocumentOrder.push(doc.key);
    }
    const editor = codingDocuments.get(state.editor), right = codingDocuments.get(state.right);
    if (!codingFile && !sideId && !originalSide && editor && !editor.right) activateCodingDocument(editor);
    if (!rightFile && right?.right && chatId === originalChat) showRightFile(right);
    renderCodingDocumentTabs();
  } finally { restoringFiles = false; }
}
async function loadCodingFile(path) {
  const workspace = codingExplorerRoot, key = "file:" + path;
  if (!workspace || tab !== "coding") return;
  if (codingDocuments.has(key)) { activateCodingDocument(codingDocuments.get(key)); return; }
  const file = await readCodingTab(workspace, path);
  if (codingExplorerRoot !== workspace || tab !== "coding") return;
  if (!codingDocuments.has(key)) {
    codingDocuments.set(key, {...file, workspace}); codingDocumentOrder.push(key);
  }
  activateCodingDocument(codingDocuments.get(key));
}
function relativeChatWorkspacePath(raw, root = activeChatWorkspace) {
  if (typeof raw !== "string" || !raw.trim() || raw.length > 1200) return null;
  let path = raw.trim().replace(/^<|>$/g, "");
  try {
    if (/^file:\/\//i.test(path)) {
      const file = new URL(path);
      if (file.protocol !== "file:" || file.host && file.host !== "localhost") return null;
      path = decodeURIComponent(file.pathname);
      if (/^\/[A-Za-z]:\//.test(path)) path = path.slice(1);
    } else path = decodeURIComponent(path);
  } catch (error) { return null; }
  path = path.replace(/\\/g, "/").replace(/\/{2,}/g, "/");
  if (/^[a-z][a-z0-9+.-]*:/i.test(path) && !/^[A-Za-z]:\//.test(path)) return null;
  const absolute = path.startsWith("/") || /^[A-Za-z]:\//.test(path);
  if (absolute) {
    if (typeof root !== "string" || !root) return null;
    const normalizedRoot = root.replace(/\\/g, "/").replace(/\/+$/, "");
    const windows = /^[A-Za-z]:\//.test(normalizedRoot);
    const comparablePath = windows ? path.toLocaleLowerCase("en-US") : path;
    const comparableRoot = windows ? normalizedRoot.toLocaleLowerCase("en-US") : normalizedRoot;
    if (!comparablePath.startsWith(comparableRoot + "/")) return null;
    path = path.slice(normalizedRoot.length + 1);
  }
  path = path.replace(/^\.\//, "");
  const parts = path.split("/");
  if (!path || path.length > 400 || parts.some((part) => !part || part === ".." || part.startsWith(".") || part.includes("\0")))
    return null;
  return parts.join("/");
}
function linkedProjectFile(raw, roots, mounts = []) {
  if (!/^(?:file:\/\/|[a-z]:[\\/]|\/)/i.test(raw)) return null;
  const locations = roots.map((root) => ({root, target: root})).concat(mounts);
  for (const {root, target, name} of locations.sort((a, b) => b.target.length - a.target.length)) {
    const relative = relativeChatWorkspacePath(raw, target);
    if (relative) return {workspace: root, path: name ? name + "/" + relative : relative};
  }
  return null;
}
function chatLinkDialog(path, message, preview, file) {
  const dialog = document.createElement("dialog");
  dialog.className = "chat-link-dialog";
  const heading = document.createElement("strong"); heading.textContent = message;
  const location = document.createElement("p"); location.textContent = path;
  const copy = document.createElement("button"); copy.className = "act"; copy.textContent = "Copy path";
  copy.onclick = () => copyExplorerPath(path, "");
  const close = document.createElement("button"); close.className = "chat-link-close";
  close.textContent = "\u00d7"; close.title = "Close"; close.setAttribute("aria-label", "Close");
  close.onclick = () => dialog.close();
  const header = document.createElement("header"); header.append(heading, close);
  const actions = document.createElement("div"); actions.className = "chat-link-actions";
  const status = document.createElement("span"); status.setAttribute("role", "status");
  dialog.setAttribute("aria-label", message);
  dialog.append(header, location, actions, status);
  if (file) {
    const link = (title, extra) => {
      const a = document.createElement("a"); a.textContent = title;
      a.href = dashboardApiUrl(explorerPath("artifact", file.workspace, {path: file.path, ...extra}));
      if (!extra.download) { a.target = "_blank"; a.rel = "noopener noreferrer"; }
      actions.append(a);
      return a;
    };
    if (/\.(mp4|webm|mov|mp3|wav|ogg|m4a|pdf|png|jpe?g|gif|webp)$/i.test(file.path))
      link("Open in new tab", {});
    link("Download", {download: "true"}).download = file.path.split("/").at(-1);
    if (file.explorer && hasDashboardPermission("workspace-write")) {
      const reveal = document.createElement("button"); reveal.className = "act";
      reveal.textContent = dashboardSurface === "remote" ? "Show in Explorer on Gateway" : "Show in Explorer";
      reveal.onclick = async () => {
        reveal.disabled = true;
        try {
          await api(explorerPath("reveal", file.workspace, {path: file.path}), {});
          status.textContent = "Selected in Explorer on the Gateway computer.";
        } catch (error) { status.textContent = error.message; }
        finally { reveal.disabled = false; }
      };
      actions.append(reveal);
    }
  }
  actions.append(copy);
  let url;
  if (preview) {
    preview.onerror = () => { status.textContent = "Preview unavailable. Try downloading the file."; };
    dialog.append(preview);
  } else if (!file) {
    const help = document.createElement("p");
    help.textContent = "Check the path on the computer that created the file, or choose a local video, audio file, image or text file to preview here without uploading.";
    const picker = document.createElement("input"); picker.type = "file";
    const output = document.createElement("pre");
    picker.onchange = async () => {
      const file = picker.files[0];
      if (!file) return;
      if (url) URL.revokeObjectURL(url);
      if (/^(video|audio)\//.test(file.type)) {
        const media = document.createElement(file.type.split("/")[0]);
        media.controls = true; media.src = url = URL.createObjectURL(file);
        output.replaceChildren(media); return;
      }
      const image = /^image\/(png|jpeg|gif|webp)$/.test(file.type);
      if (file.size > (image ? 10000000 : 1000000)) { output.textContent = "File exceeds preview limit."; return; }
      if (image) {
        const img = document.createElement("img"); img.alt = file.name;
        img.src = url = URL.createObjectURL(file); output.replaceChildren(img);
      } else {
        try {
          const text = new TextDecoder("utf-8", {fatal: true}).decode(await file.arrayBuffer());
          output.textContent = text.includes("\0") ? "Unsupported binary file." : text;
        } catch (_) { output.textContent = "Could not read this file as UTF-8 text."; }
      }
    };
    dialog.append(help, picker, output);
  }
  dialog.onclose = () => { if (url) URL.revokeObjectURL(url); dialog.remove(); };
  document.body.append(dialog); dialog.showModal();
}
async function openLinkedProjectFile(raw, root, relative, optionsOnly = false) {
  const origin = chatId;
  const {workspaces, mounts, peer_roots = [], explorer} = await api("chat/workspaces");
  if (origin !== chatId) return;
  const roots = [...workspaces, ...peer_roots];
  const match = relative && roots.includes(root) ? {workspace: root, path: relative}
    : linkedProjectFile(raw, roots, mounts);
  if (!match) return chatLinkDialog(raw, "This path is outside registered projects or unavailable.");
  const {workspace, path} = match;
  const key = "linked:" + JSON.stringify([workspace, path]);
  const image = codingImagePattern.test(path);
  const peer = peer_roots.includes(workspace);
  const file = {workspace, path, explorer: explorer && !peer};
  const full = explorerAbsolutePath(workspace, path);
  if (explorer === undefined && (optionsOnly || isChatArtifact(path)))
    return chatLinkDialog(full, "Restart Gateway to enable file playback and downloads.");
  const video = /\.(mp4|webm|mov)$/i.test(path);
  const audio = /\.(mp3|wav|ogg|m4a)$/i.test(path);
  if (optionsOnly || isChatArtifact(path)) {
    const media = video || audio ? document.createElement(video ? "video" : "audio") : null;
    if (media) {
      media.controls = true; media.preload = "metadata";
      media.src = dashboardApiUrl(explorerPath("artifact", workspace, {path}));
    }
    return chatLinkDialog(full, (peer ? "Peer file - " : "") + path.split("/").at(-1), media, file);
  }
  let doc;
  try {
    doc = (!peer && codingDocuments.get(key)) || {
      ...(image ? {} : await api(explorerPath("file", workspace, {path}))),
      path, workspace, kind: image ? "image" : "text", read_only: true, linked: true
    };
  } catch (error) {
    if (origin === chatId) chatLinkDialog(full, error.message, null, file);
    return;
  }
  if (origin !== chatId) return;
  if (tab !== "coding") {
    const preview = document.createElement(image ? "img" : "pre");
    if (image) preview.src = dashboardApiUrl(explorerPath("image", workspace, {path}));
    else preview.textContent = doc.content;
    return chatLinkDialog(full, "Read-only preview", preview, file);
  }
  if (!codingDocuments.has(key)) { codingDocuments.set(key, doc); codingDocumentOrder.push(key); }
  if (peer) Object.assign(codingDocuments.get(key), doc, {label: "Peer - " + path.split("/").at(-1)});
  if (narrowCodingLayout.matches) setMobileCodingView("files");
  activateCodingDocument(codingDocuments.get(key));
}
function isChatArtifact(path) {
  return /\.(mp4|webm|mov|mp3|wav|ogg|m4a|pdf|zip|gz|7z|xlsx?|docx?|pptx?|parquet|avi|mkv)$/i.test(path);
}
async function openChatWorkspacePath(raw, side = false, optionsOnly = false) {
  const target = raw.replace(/(?:#L\d+(?:C\d+)?(?:-L?\d+)?|:\d+(?::\d+)?)$/i, "");
  const source = side ? sideSnapshot : currentChatSnapshot;
  const root = source?.cwd;
  const path = relativeChatWorkspacePath(target, root || "");
  try {
    if (!path || side || optionsOnly || source?.mode !== "coding" || !chatId ||
        isChatArtifact(path))
      return await openLinkedProjectFile(target, root, path, optionsOnly);
    if (currentChatSnapshot.cwd && !selectExplorerRoot(currentChatSnapshot.cwd)) return;
    if (narrowCodingLayout.matches) setMobileCodingView("files");
    const existing = codingDocuments.get("file:" + path);
    if (existing?.right) {
      existing.right = false;
      if (rightFile === existing) showRightFile(null);
    }
    try { await loadCodingFile(path); }
    catch (_) { await openLinkedProjectFile(target, root, path); }
  } catch (error) {
    chatLinkDialog(path && root ? explorerAbsolutePath(root, path) : raw, "Could not open file. " + error.message);
  }
}
$("#coding-edit").onclick = () => {
  if (!codingFile || codingFile.workspace !== activeChatWorkspace || codingFile.read_only || codingFile.kind !== "text" || codingFile.truncated) return;
  codingFile.editing = true; codingFile.draft ??= codingFile.content; activateCodingDocument(codingFile);
};
$("#coding-discard").onclick = () => {
  if (!codingFile) return;
  codingFile.draft = codingFile.content; codingFile.editing = false; activateCodingDocument(codingFile);
};
$("#coding-save").onclick = async () => {
  if (!codingFile || codingFile.kind !== "text" || !chatId) return;
  try {
    const doc = codingFile, savedContent = $("#coding-editor").value;
    if (codingFile.workspace !== activeChatWorkspace || codingFile.read_only)
      throw new Error("Open a Coding chat in this workspace to save changes.");
    const saved = await api("chat/conversations/" + encodeURIComponent(chatId) + "/workspace/file", {
      path: doc.path, content: savedContent, expected_sha256: doc.sha256});
    doc.content = savedContent; doc.sha256 = saved.sha256;
    doc.editing = codingDocumentDirty(doc);
    if (doc === codingFile && !sideId && !doc.editing) activateCodingDocument(doc);
    else renderCodingDocumentTabs();
    toast("Saved " + doc.path, "good");
  } catch (error) { toast("Save failed: " + error.message, "bad"); }
};
$("#coding-editor").oninput = () => { if (codingFile) { codingFile.draft = $("#coding-editor").value; renderCodingDocumentTabs(); } };
let codingExplorerRoot = "", codingRoots = null, codingRootsRequest = null;
let codingTreeRoot = "";
try { codingExplorerRoot = localStorage.getItem("dash-explorer-workspace") || ""; } catch (_) {}

function selectExplorerRoot(root) {
  const picker = $("#chat-workspace");
  if (!codingRoots?.includes(root)) {
    toast("This workspace is not registered on this Gateway.", "bad");
    return false;
  }
  if (root === codingExplorerRoot) return true;
  if (codingHasDirtyDocuments()) {
    picker.value = codingExplorerRoot;
    toast("Save or discard edits before changing workspaces.", "bad");
    return false;
  }
  if (codingDocuments.has("terminal") && !confirm("Close the active terminal and switch workspaces?")) {
    picker.value = codingExplorerRoot;
    return false;
  }
  codingExplorerRoot = root;
  picker.value = root;
  try { localStorage.setItem("dash-explorer-workspace", root); } catch (_) {}
  codingExpanded.clear(); resetCodingDocuments(); showCodingEmptyState();
  $("#coding-search").value = "";
  $("#coding-search-results").replaceChildren();
  $("#coding-tree").replaceChildren();
  codingTreeRoot = "";
  void loadCodingWorkspace();
  return true;
}

async function loadExplorerRoots(force) {
  if (codingRoots && !force) return;
  if (!codingRootsRequest) {
    codingRootsRequest = api("chat/workspaces").then(({workspaces}) => {
      codingRoots = workspaces;
      const picker = $("#chat-workspace");
      const selected = workspaces.includes(codingExplorerRoot) ? codingExplorerRoot :
        workspaces.includes(activeChatWorkspace) ? activeChatWorkspace : workspaces[0] || "";
      picker.replaceChildren(...workspaces.map((path) => {
        const option = document.createElement("option");
        option.value = path;
        option.textContent = path.split(/[\\\\/]/).filter(Boolean).at(-1) || path;
        option.title = path;
        return option;
      }));
      picker.disabled = !workspaces.length;
      codingExplorerRoot = selected;
      picker.value = selected;
      refreshConversationSetup("coding");
    }).finally(() => { codingRootsRequest = null; });
  }
  await codingRootsRequest;
}

$("#chat-workspace").onchange = (event) => selectExplorerRoot(event.target.value);
$("#coding-search-form").onsubmit = async (event) => {
  event.preventDefault();
  const root = codingExplorerRoot;
  if (!root || tab !== "coding") return;
  try {
    const found = await api(explorerPath("search", root, {q: $("#coding-search").value.trim()}));
    if (root !== codingExplorerRoot || tab !== "coding") return;
    const box = $("#coding-search-results"); box.replaceChildren();
    for (const match of found.matches) {
      const button = document.createElement("button"); button.type = "button";
      button.textContent = match.path + (match.line ? ":" + match.line + " " + match.preview : "");
      button.onclick = () => loadCodingFile(match.path).catch((error) => toast(error.message, "bad"));
      box.append(explorerEntryRow(button, root, match.path));
    }
    if (!found.matches.length) box.textContent = "No matches in " + found.files_scanned + " files.";
    if (found.truncated) box.append(" Search results truncated.");
  } catch (error) { toast(error.message, "bad"); }
};
async function loadCodingWorkspace(force = false) {
  if (tab !== "coding") return;
  if (!hasDashboardPermission("workspace-read")) {
    $("#coding-root").textContent = "This dashboard has no workspace read access.";
    $("#coding-search").disabled = true;
    return;
  }
  try {
    await loadExplorerRoots(force);
    if (tab !== "coding") return;
    const root = codingExplorerRoot;
    if (root) void restoreCodingFiles(root);
    codingChatId = chatId;
    $("#coding-root").textContent = root || "No workspace registered on this Gateway.";
    $("#coding-status-workspace").textContent = root || "No workspace selected";
    $("#coding-status-agent").textContent = currentChatSnapshot?.model || "No coding conversation";
    $("#coding-search").disabled = !root;
    if (!root || (!force && codingTreeRoot === root && $("#coding-tree").firstElementChild)) return;
    await loadCodingTree();
    if (root === codingExplorerRoot) codingTreeRoot = root;
  } catch (error) {
    if (tab === "coding") $("#coding-tree").textContent = error.message;
  }
}
$("#coding-refresh").onclick = () => loadCodingWorkspace(true);
$("#coding-diff").onclick = async () => {
  if (!hasDashboardPermission("agent-command")) {
    toast("Source control commands are unavailable on this remote dashboard.", "bad"); return;
  }
  if (!chatId || tab !== "coding") { toast("Select a Coding conversation first.", "bad"); return; }
  try {
    const result = await api("chat/conversations/" + encodeURIComponent(chatId) + "/agent/command", {command: "diff"});
    const key = "diff:workspace";
    const doc = {path: "Current Git status and tracked diff", label: "Workspace diff", kind: "diff", content: result.message};
    if (!codingDocuments.has(key)) codingDocumentOrder.push(key);
    codingDocuments.set(key, doc); activateCodingDocument(doc);
  } catch (error) { toast(error.message, "bad"); }
};

const codingLayout = $("#coding-layout");
const narrowCodingLayout = window.matchMedia("(max-width: 700px)");
function mobileDrawerView() {
  const classes = $("#coding-workbench").classList;
  return classes.contains("mobile-coding-setup") ? "setup" : classes.contains("mobile-coding-files") ? "files" : "";
}
function dismissCodingDrawer() {
  const trigger = mobileDrawerView();
  const preview = codingFile && $("#coding-workbench").classList.contains("mobile-coding-file-open");
  setMobileCodingView(preview ? "preview" : "chat");
  if (trigger) document.querySelector('[data-mobile-coding-view="' + trigger + '"]').focus({preventScroll: true});
}
function setMobileCodingFileOpen(open) {
  setMobileCodingView(open ? "preview" : "files");
}
function setMobileCodingView(view) {
  const workbench = $("#coding-workbench");
  const files = view === "files", setup = view === "setup", drawer = files || setup;
  const preview = view === "preview" || (drawer && !!codingFile && workbench.classList.contains("mobile-coding-file-open"));
  if (tab === "coding" && !mobileDrawerView() && view !== "chat") saveChatScroll();
  workbench.classList.toggle("mobile-coding-chat", view === "chat");
  workbench.classList.toggle("mobile-coding-files", files);
  workbench.classList.toggle("mobile-coding-setup", setup);
  workbench.classList.toggle("mobile-coding-file-open", preview);
  $("#coding-chat-host").inert = $(".coding-editor-panel").inert = drawer;
  if (drawer) {
    showCodingSidebar(setup ? "models" : "workspace", true);
    $("#coding-sidebar").scrollTop = 0;
  }
  for (const button of document.querySelectorAll("[data-mobile-coding-view]")) {
    const name = button.dataset.mobileCodingView;
    button.setAttribute("aria-selected", String(name === (view === "preview" ? "files" : view)));
    if (name !== "chat") button.setAttribute("aria-expanded", String(name === view));
  }
  if (tab === "coding" && view === "chat" && chatId === displayedChatId) restoreChatScroll(chatId);
  if (files) loadCodingWorkspace().catch((error) => toast(error.message, "bad"));
}
for (const button of document.querySelectorAll("[data-mobile-coding-view]"))
  button.onclick = () => mobileDrawerView() === button.dataset.mobileCodingView
    ? dismissCodingDrawer() : setMobileCodingView(button.dataset.mobileCodingView);
$("#coding-drawer-close").onclick = $("#coding-drawer-shade").onclick = dismissCodingDrawer;
$("#coding-mobile-back").onclick = () => setMobileCodingFileOpen(false);
const mobileTabObserver = new ResizeObserver(() => {
  const strip = $("#chat-tabs");
  if (strip.parentElement.id !== "tab-coding") return;
  delete strip.dataset.revealed;
  revealMobileChatTab();
});
mobileTabObserver.observe($("#chat-tabs"));
function positionChatTabs(mode) {
  const strip = $("#chat-tabs");
  if (mode === "coding" && narrowCodingLayout.matches) {
    $("#coding-setup-ready").before(strip);
    delete strip.dataset.revealed;
  } else if (strip.parentElement !== $(".chat-main")) {
    $(".chat-main").prepend(strip);
  }
}
narrowCodingLayout.addEventListener("change", (event) => {
  positionChatTabs(tab);
  if (tab === "coding") syncChatTabSelection();
  if (currentChatSnapshot?.id === chatId && $("#chat-switch").hidden)
    $("#chat-status").textContent = chatContextStatus(currentChatSnapshot);
  if (!event.matches) {
    setMobileCodingView("chat");
    showCodingSidebar(desktopSidebarView, true);
  }
});
let desktopSidebarView = "workspace";
function showCodingSidebar(name, temporary = false) {
  $("#coding-workspace-panel").hidden = name === "models";
  $("#coding-models-panel").hidden = name !== "models";
  const heading = $(".coding-side-heading h2");
  if (heading) heading.textContent = name === "models" ? "Models & chats" : "Explorer";
  if (!temporary) {
    desktopSidebarView = name;
    setCodingSidebarCollapsed(false);
    try { localStorage.setItem("dash-coding-sidebar", name); } catch (e) { /* private window */ }
  }
  document.querySelectorAll("[data-coding-activity]").forEach((button) =>
    button.setAttribute("aria-pressed", String(button.dataset.codingActivity === name)));
}
function setCodingSidebarCollapsed(collapsed) {
  codingLayout.classList.toggle("sidebar-collapsed", collapsed);
  const toggle = $("#coding-sidebar-toggle");
  toggle.textContent = collapsed ? "»" : "«";
  toggle.title = collapsed ? "Expand Explorer" : "Collapse Explorer";
  toggle.setAttribute("aria-label", toggle.title);
  toggle.setAttribute("aria-expanded", String(!collapsed));
  try { localStorage.setItem("dash-coding-sidebar-collapsed", collapsed ? "1" : "0"); } catch (e) { /* private window */ }
}
let initialCodingSidebarCollapsed = false;
try { initialCodingSidebarCollapsed = localStorage.getItem("dash-coding-sidebar-collapsed") === "1"; }
catch (e) { /* use expanded Explorer */ }
try { showCodingSidebar(localStorage.getItem("dash-coding-sidebar") === "models" ? "models" : "workspace"); }
catch (e) { showCodingSidebar("workspace"); }
setCodingSidebarCollapsed(initialCodingSidebarCollapsed);
$("#coding-sidebar-toggle").onclick = () => setCodingSidebarCollapsed(!codingLayout.classList.contains("sidebar-collapsed"));
document.querySelectorAll("[data-coding-activity]").forEach((button) => {
  button.onclick = async () => {
    const view = button.dataset.codingActivity;
    if (view === "models") showCodingSidebar("models");
    else {
      showCodingSidebar("workspace");
      document.querySelectorAll("[data-coding-activity]").forEach((candidate) =>
        candidate.setAttribute("aria-pressed", String(candidate === button)));
      if (view === "search") {
        await loadCodingWorkspace();
        $("#coding-search").focus();
      }
      if (view === "diff") $("#coding-diff").click();
    }
  };
});

// CSS Grid fits these preferred widths to the available space. A temporary
// window resize must never replace the user's saved divider positions.
const splitLayout = matchMedia("(width > 900px)");
const paneWidths = {left: 260, middle: 440};
const paneMinimum = {left: 180, middle: 260, right: 320};
const paneSplitters = {left: $("#coding-left-splitter"), middle: $("#coding-middle-splitter")};
function applyCodingWidths(widths, save = false) {
  for (const side of ["left", "middle"]) {
    if (!Number.isFinite(widths[side])) continue;
    const value = Math.max(paneMinimum[side], Math.round(widths[side]));
    if (paneWidths[side] === value) continue;
    paneWidths[side] = value;
    codingLayout.style.setProperty("--coding-" + side, value + "px");
  }
  if (save) {
    try { localStorage.setItem("dash-coding-widths", JSON.stringify(paneWidths)); } catch (_) {}
  }
}
try { applyCodingWidths(JSON.parse(localStorage.getItem("dash-coding-widths") || "{}")); }
catch (_) { /* use default sizes */ }

function codingPaneSizes() {
  const collapsed = codingLayout.classList.contains("sidebar-collapsed");
  const left = collapsed ? 0 : $(".coding-sidebar-panel").getBoundingClientRect().width;
  const middle = $(".coding-editor-panel").getBoundingClientRect().width;
  const right = $("#coding-chat-host").getBoundingClientRect().width;
  return {left, middle, budget: Math.floor(left + middle + right - paneMinimum.right)};
}
function resizeCodingPanes(sizes, side, delta) {
  const {left, middle, budget} = sizes;
  if (side === "middle") {
    // Pin the visible sidebar so Grid cannot absorb the drag into a larger saved width.
    const width = Math.max(paneMinimum.middle, Math.min(middle + delta, budget - left));
    return left ? {left, middle: width} : {middle: width};
  }
  // Let Explorer borrow space from the middle when the right pane is at its minimum.
  const width = Math.max(paneMinimum.left, Math.min(left + delta, budget - paneMinimum.middle));
  return {left: width, middle: Math.min(middle, budget - width)};
}
const paneObserver = new ResizeObserver(() => {
  if (!splitLayout.matches || !codingLayout.clientWidth) return;
  const sizes = codingPaneSizes();
  for (const [side, splitter] of Object.entries(paneSplitters)) {
    if (!sizes[side]) continue;
    const max = sizes.budget - (side === "left" ? paneMinimum.middle : sizes.left);
    splitter.setAttribute("aria-valuenow", String(Math.round(sizes[side])));
    splitter.setAttribute("aria-valuemax", String(Math.round(max)));
  }
});
for (const panel of [codingLayout, $(".coding-sidebar-panel"), $(".coding-editor-panel")])
  paneObserver.observe(panel);

for (const [side, splitter] of Object.entries(paneSplitters)) {
  let drag = null, frame = 0;
  splitter.onpointerdown = (event) => {
    if (event.button !== 0 || !splitLayout.matches || drag) return;
    drag = {id: event.pointerId, start: event.clientX, delta: 0, sizes: codingPaneSizes(), saved: {...paneWidths}};
    splitter.setPointerCapture(event.pointerId);
    splitter.classList.add("dragging"); codingLayout.classList.add("resizing");
  };
  splitter.onpointermove = (event) => {
    if (drag?.id !== event.pointerId) return;
    drag.delta = event.clientX - drag.start;
    if (!frame) frame = requestAnimationFrame(() => {
      frame = 0;
      applyCodingWidths(drag.delta ? resizeCodingPanes(drag.sizes, side, drag.delta) : drag.saved);
    });
  };
  const endDrag = (event) => {
    if (drag?.id !== event.pointerId) return;
    cancelAnimationFrame(frame); frame = 0;
    if (event.type === "pointerup") drag.delta = event.clientX - drag.start;
    applyCodingWidths(drag.delta ? resizeCodingPanes(drag.sizes, side, drag.delta) : drag.saved, true);
    drag = null;
    splitter.classList.remove("dragging"); codingLayout.classList.remove("resizing");
  };
  splitter.onpointerup = splitter.onpointercancel = splitter.onlostpointercapture = endDrag;
  splitter.onkeydown = (event) => {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    applyCodingWidths(resizeCodingPanes(codingPaneSizes(), side, event.key === "ArrowRight" ? 20 : -20), true);
  };
}

// Coding has two tab groups. Keep the workspace bound to the main conversation,
// even when its last tab is temporarily in the left group.
let paneDrag = null, rightFile = null, sideId = "", sideSnapshot = null;
const leftChats = new Set();
try {
  const saved = JSON.parse(localStorage.getItem("dash-coding-panes") || "{}");
  for (const id of saved.left || []) if (openChatTabs.includes(id)) leftChats.add(id);
  const state = JSON.parse(sessionStorage.getItem("dash-coding-selection") || "{}");
  if (openChatTabs.includes(state.main)) selectedChats.set("coding", state.main);
  if (leftChats.has(state.side)) sideId = state.side;
  if (Array.isArray(state.files) && state.root) {
    pendingCodingFiles = state;
    codingExplorerRoot = state.root;
  }
} catch (error) { /* Ignore invalid or disabled storage. */ }
function savePaneLayout() {
  try { localStorage.setItem("dash-coding-panes", JSON.stringify({left: [...leftChats], active: sideId})); }
  catch (error) { /* Private browsing. */ }
}
function sameCodingWorkspace(id) {
  const root = (key) => chatSavedConversations.find((item) => item.id === key)?.cwd || chatSnapshots.get(key)?.cwd;
  return !!codingChatId && !!root(id) && root(id) === root(codingChatId);
}
function mainPaneCovered() {
  return tab === "coding" && splitLayout.matches && (rightFile || leftChats.has(chatId));
}
function updatePaneViews() {
  const split = tab === "coding" && splitLayout.matches;
  const side = split && !!sideId;
  $(".coding-editor-panel").classList.toggle("side-active", side);
  $("#coding-side-chat").hidden = !side;
  const view = $("#coding-right-view");
  view.hidden = !mainPaneCovered();
  $(".chat-main").classList.toggle("file-active", !view.hidden);
  if (!view.hidden && !rightFile && !view.querySelector(".pane-empty")) {
    const empty = document.createElement("div"); empty.className = "pane-empty";
    empty.textContent = "Drag a chat or file here, or open another conversation.";
    view.replaceChildren(empty);
  }
  if (side && $("#side-input").dataset.owner !== sideId) mountSideChat();
  syncChatTabSelection();
}
function showRightFile(doc) {
  rightFile = doc;
  const view = $("#coding-right-view");
  view.replaceChildren();
  if (doc) {
    const header = document.createElement("div"); header.className = "chat-heading";
    const path = document.createElement("span"); path.className = "coding-path";
    path.textContent = doc.path + (doc.truncated ? " · truncated" : "");
    const back = document.createElement("button"); back.className = "act"; back.type = "button";
    back.textContent = "Move to editor"; back.onclick = () => movePaneTab(doc.key, true);
    header.append(path, back); view.append(header);
    if (doc.kind === "image") {
      const img = document.createElement("img"); img.alt = doc.path;
      img.src = dashboardApiUrl(explorerPath("image", doc.workspace, {path: doc.path}));
      view.append(img);
    } else {
      const preview = document.createElement("div"); preview.className = "coding-preview";
      renderCodingPreview(doc.draft ?? doc.content, doc.kind === "text", preview);
      view.append(preview);
    }
  }
  updatePaneViews();
  renderCodingDocumentTabs();
  if (doc) $("#chat-tabs [aria-selected=true]")?.scrollIntoView({block: "nearest", inline: "nearest"});
}

function enablePaneDrag(node, key, left) {
  node.dataset.paneKey = key; node.draggable = true;
  node.ondragstart = (event) => {
    if (event.target.closest("button")?.matches(".chat-tab-close,.coding-editor-tab-close")) {
      event.preventDefault(); return;
    }
    paneDrag = {key, left};
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("application/x-gateway-tab", key);
  };
  node.ondragend = finishPaneDrag;
  node.onkeydown = (event) => {
    if (!event.altKey || !event.shiftKey || !["ArrowLeft", "ArrowRight"].includes(event.key)) return;
    event.preventDefault();
    const step = event.key === "ArrowLeft" ? -1 : 1;
    const peer = step < 0 ? node.previousElementSibling : node.nextElementSibling;
    if (peer && peer.dataset.paneKey?.startsWith("chat:") === key.startsWith("chat:"))
      movePaneTab(key, left, peer.dataset.paneKey, step > 0);
    else if (tab === "coding" && splitLayout.matches && left === (step > 0))
      movePaneTab(key, !left);
    [...document.querySelectorAll("[data-pane-key]")].find((item) => item.dataset.paneKey === key)
      ?.querySelector("button")?.focus();
  };
}
function clearPaneMarkers() {
  document.querySelectorAll(".pane-drop,.insert-before,.insert-after").forEach((el) =>
    el.classList.remove("pane-drop", "insert-before", "insert-after"));
}
function finishPaneDrag() {
  paneDrag = null;
  clearPaneMarkers();
}
function reorderPaneItems(items, key, peer, after) {
  if (!items.includes(key) || key === peer) return items;
  const result = items.filter((item) => item !== key);
  const index = result.indexOf(peer);
  result.splice(index < 0 ? result.length : index + Number(after), 0, key);
  return result;
}
function movePaneTab(key, left, peer = "", after = false) {
  if (left && (tab !== "coding" || !splitLayout.matches)) return;
  if (key.startsWith("chat:")) {
    const id = key.slice(5);
    if (!openChatTabs.includes(id)) return;
    const crossing = tab === "coding" && splitLayout.matches && left !== leftChats.has(id);
    if (crossing && (sidePending.has(id) || pendingChatAttachments.has(id) || sideSettingsSaving.has(id))) {
      toast("Wait for pending changes to finish before moving the tab."); return;
    }
    const other = openChatTabs.find((item) => item !== id && !leftChats.has(item) &&
      chatSavedConversations.some((c) => c.id === item && c.mode === "coding"));
    const next = left && id === chatId ? other : !left ? id : "";
    if (crossing && next && next !== chatId && !sameCodingWorkspace(next) && codingHasDirtyDocuments()) {
      toast("Save or discard edits before changing workspaces.", "bad"); return;
    }
    openChatTabs = reorderPaneItems(openChatTabs, id, peer.startsWith("chat:") ? peer.slice(5) : "", after);
    saveChatTabs();
    if (crossing) {
      saveChatComposer();
      if (left) {
        leftChats.add(id);
        selectSideChat(id);
        if (next) openSavedChat(next, false);
      } else {
        leftChats.delete(id);
        if (id === sideId) selectSideChat([...leftChats].at(-1) || "");
        openSavedChat(id, false);
      }
      savePaneLayout();
    }
    renderChatTabs(chatSavedConversations, tab);
  } else {
    const doc = codingDocuments.get(key);
    if (!doc) return;
    snapshotCodingEditor();
    codingDocumentOrder = reorderPaneItems(codingDocumentOrder, key, peer, after);
    if (!!doc.right === left) {
      doc.right = !left;
      if (left) {
        if (rightFile === doc) showRightFile(null);
        activateCodingDocument(doc);
      } else {
        if (codingFile === doc) {
          const next = codingDocumentOrder.map((k) => codingDocuments.get(k)).find((item) => !item.right);
          if (next && !sideId) activateCodingDocument(next);
          else showCodingEmptyState();
        }
        showRightFile(doc);
      }
    }
    renderCodingDocumentTabs();
  }
}
for (const [host, left] of [[$(".coding-editor-panel"), true], [$(".chat-main"), false]]) {
  const strip = left ? $("#coding-editor-tabs") : $("#chat-tabs");
  for (const type of ["dragover", "drop"]) host.addEventListener(type, (event) => {
    if (!paneDrag || (left && (tab !== "coding" || !splitLayout.matches))) return;
    event.preventDefault(); event.stopPropagation();
    const {key} = paneDrag;
    event.dataTransfer.dropEffect = "move";
    const peer = event.target.closest("[data-pane-key]");
    const rect = peer?.getBoundingClientRect();
    const offset = rect && event.clientX - rect.left - rect.width / 2;
    const after = !!rect && (Math.abs(offset) < 2
      ? [...strip.children].findIndex((item) => item.dataset.paneKey === key) < [...strip.children].indexOf(peer)
      : offset > 0);
    if (type === "drop") {
      finishPaneDrag();
      movePaneTab(key, left, peer?.dataset.paneKey, after);
      return;
    }
    clearPaneMarkers();
    host.classList.add("pane-drop");
    if (peer) peer.classList.add(after ? "insert-after" : "insert-before");
    const bounds = strip.getBoundingClientRect();
    if (event.clientY <= bounds.bottom) {
      if (event.clientX < bounds.left + 30) strip.scrollLeft -= 18;
      if (event.clientX > bounds.right - 30) strip.scrollLeft += 18;
    }
  });
  host.addEventListener("dragleave", (event) => {
    if (paneDrag && !host.contains(event.relatedTarget)) clearPaneMarkers();
  });
}
document.addEventListener("dragend", finishPaneDrag);
splitLayout.addEventListener("change", () => {
  if (tab !== "coding") return;
  saveChatComposer();
  sideRequest = null;
  if (!splitLayout.matches) {
    for (const doc of codingDocuments.values()) doc.right = false;
    showRightFile(null);
  } else if (sideId && sideSnapshot?.id === sideId) {
    // Reuse the transcript when returning from a narrow window. The same
    // conversation may have been edited in the single-pane composer.
    const input = $("#side-input");
    input.value = chatDrafts.get(sideId) || "";
    checkChatLength(input.value.trim(), $("#side-length-warning"));
    renderSideAttachments();
    syncDesktopToolVisibility(true);
    sideRefreshAt = 0;
  }
  renderChatTabs(chatSavedConversations, tab);
});

// The secondary composer never changes the selected model or workspace in the main pane.
const sidePending = new Map(), sideScroll = new Map();
let sideRequest = null, sideRefreshAt = 0, sideVisibleToolRows = 80;
function selectSideChat(id) {
  if (sideId !== id) {
    if (sideId) sideScroll.set(sideId, captureTranscriptPosition($("#side-messages")));
    if (!id) $("#side-messages").replaceChildren();
    sideId = id;
    sideSnapshot = null;
    sideRequest = null;
    $("#side-input").dataset.owner = "";
    savePaneLayout();
  }
  updatePaneViews();
  renderCodingDocumentTabs();
}
function mountSideChat() {
  const input = $("#side-input");
  sideVisibleToolRows = 80;
  sideForm.querySelectorAll("details").forEach(picker => { picker.open = false; });
  $("#side-command-output").hidden = $("#side-slash-menu").hidden = $("#side-image-warning").hidden = true;
  $("#side-codex-controls").hidden = $("#side-local-controls").hidden = $("#side-attach-row").hidden = true;
  $("#side-context-meter").hidden = $("#side-limit-alert").hidden = true;
  $("#side-pending-images").replaceChildren();
  $("#side-pending-files").replaceChildren();
  $("#side-file-input").accept = $("#chat-file-input").accept;
  syncDesktopToolVisibility(true);
  input.dataset.owner = sideId;
  input.value = chatDrafts.get(sideId) || "";
  checkChatLength(input.value.trim(), $("#side-length-warning"));
  $("#side-chat-title").textContent = "Loading conversation…";
  $("#side-upload-status").textContent = pendingChatAttachments.has(sideId) ? "Preparing attachments…" : "";
  $("#side-status").textContent = "";
  $("#side-send").disabled = true;
  $("#side-stop").hidden = true;
  $("#side-form").hidden = !hasDashboardPermission("continue");
  $("#side-approvals").hidden = true; $("#side-approvals").dataset.signature = "";
  $("#side-messages").replaceChildren();
  const cached = chatSnapshots.get(sideId);
  if (cached) renderSideChat(cached);
  refreshSideChat(true);
}
function renderSideChat(c, state = null) {
  if (c.id !== sideId || c.mode !== "coding") return;
  const box = $("#side-messages"), prior = sideSnapshot;
  const position = prior ? captureTranscriptPosition(box) : sideScroll.get(c.id);
  const running = c.last_turn?.state === "running";
  const pending = sidePending.get(c.id);
  const title = $("#side-chat-title");
  setChatHeading(title, c);
  title.title = c.model + " · " + (c.cwd || "");
  const anchor = box.querySelector(".side-live");
  const append = anchor && prior?.id === c.id && prior._history_token && prior._history_token === c._history_token &&
    prior.events.length === c.events.length && prior.messages.length <= c.messages.length &&
    (!prior.messages.length || prior.messages.at(-1) === c.messages[prior.messages.length - 1]);
  if (append) anchor.remove();
  else box.replaceChildren();
  if (!append) earlierMessagesButton(box, c, refreshSideChat);
  appendSavedMessages(box, c, append ? prior : null);
  const live = document.createElement("div"); live.className = "side-live";
  if (c.last_turn && c.last_turn.state !== "completed") {
    const activity = mergeCodexActivity(c.id, c.last_turn,
      [...(c.last_turn.activity || []), ...(state?.events || [])]);
    renderCodexTurnTimeline(live, c.last_turn, activity);
    if (!running) {
      const notice = document.createElement("div"); notice.className = "line bad";
      notice.textContent = c.last_turn.error || c.last_turn.state;
      live.append(notice);
    }
  }
  if (pending && pending.turn === c._turn_token) {
    const user = document.createElement("div"); user.className = "chat-message user";
    user.textContent = pending.prompt || "Attached file"; live.append(user);
  }
  appendTaskWatchNotices(live, c);
  box.append(live);
  if (state) renderAgentApprovals($("#side-approvals"), c.id, state, refreshSideChat);
  else if (!running) $("#side-approvals").hidden = true;
  const cloud = isCodexChoice(c.model);
  syncDesktopToolVisibility(true);
  applyDesktopToolPagination(box);
  renderSideControls(c);
  if (readsImages(c.model) && prior?.model !== c.model) void loadCodexModels(c.model);
  if (state) updateCodexLimitAlert(state.rate_limits, $("#side-limit-alert"));
  const status = chatContextStatus(c, state?.context, state?.context_pending, $("#side-context-meter"));
  $("#side-status").textContent = pending ? "Sending…" : status;
  $("#side-send").disabled = !!pending || (running && !cloud && !isClaudeCode(c.model));
  $("#side-send").textContent = "↑";
  $("#side-send").title = running && (cloud || isClaudeCode(c.model)) ? "Steer active turn" : "Send message";
  $("#side-send").setAttribute("aria-label", $("#side-send").title);
  $("#side-stop").hidden = !((running || c.auto_continue) && canStopAgent(c.model));
  $("#side-attach-row").hidden = !hasDashboardPermission("transfer-write");
  $("#side-attach").hidden = !readsImages(c.model);
  sideSnapshot = c;
  renderSideAttachments();
  restoreTranscriptPosition(box, pending && !running ? null : position);
}
async function refreshSideChat(opening = false) {
  const id = sideId;
  if (!id || tab !== "coding" || !splitLayout.matches || document.hidden || sideRequest) return;
  const request = {};
  sideRequest = request;
  try {
    const c = await fetchChatSnapshot(id);
    if (sideRequest !== request || id !== sideId || c.mode !== "coding") return;
    const running = c.last_turn?.state === "running";
    if (running || bootPending(id)) busyChats.add(id); else busyChats.delete(id);
    rememberChatSnapshot(c);
    if (opening) void refreshChatAnchor(c);
    if (chatSnapshotChanged(sideSnapshot, c) || $("#side-status").textContent === "Reconnecting…" ||
        (!sidePending.has(id) && $("#side-status").textContent === "Sending…"))
      renderSideChat(c);
    if (running && isCodexChoice(c.model)) {
      const state = await api("chat/conversations/" + encodeURIComponent(id) + "/agent", undefined, 12000);
      if (sideRequest === request && id === sideId && state.turn?.id === c.last_turn.id)
        renderSideChat(c, state);
    }
    sideRefreshAt = Date.now() + (lightweight ? (running ? 5000 : 30000) : (running ? 2000 : 9500));
  } catch (error) {
    if (sideId !== id || sideRequest !== request) return;
    if ([401, 403, 404].includes(error.status)) {
      chatSnapshots.delete(id); selectSideChat("");
    } else $("#side-status").textContent = "Reconnecting…";
  } finally {
    if (sideRequest === request) sideRequest = null;
  }
}
setInterval(() => {
  if (!document.hidden) document.querySelectorAll("[data-task-start]").forEach(updateTaskTimer);
  if (sideId && Date.now() >= sideRefreshAt) refreshSideChat();
}, 1000);

$("#side-chat-expand").onclick = () => movePaneTab("chat:" + sideId, false);
$("#side-input").oninput = (event) => {
  renderCodexSlashMenu(true);
  checkChatLength(event.target.value.trim(), $("#side-length-warning"));
  unconfirmedClaudeDrafts.delete(sideId);
  chatDrafts.set(sideId, event.target.value);
  if (sideId === chatComposerKey) $("#chat-input").value = event.target.value;
};
$("#side-input").onkeydown = (event) => {
  if (event.key !== "Enter" || event.isComposing || event.shiftKey || event.ctrlKey || event.altKey || event.metaKey || $("#side-send").disabled || !chatEnterSends) return;
  event.preventDefault();
  $("#side-form").requestSubmit();
};
function sideFiles(images) {
  if (sideId === chatComposerKey) return images ? chatImages : chatFiles;
  return (images ? chatImageDrafts : chatFileDrafts).get(sideId) || [];
}
function renderSideAttachments() {
  $("#side-image-warning").hidden = readsImages(sideSnapshot?.model) || !sideFiles(true).length;
  renderDraftAttachments($("#side-pending-images"), $("#side-pending-files"), sideFiles(true), sideFiles(false), renderSideAttachments);
}
async function attachSideFiles(files) {
  const id = sideId;
  if (!id || sideSnapshot?.id !== id || !hasDashboardPermission("transfer-write") || pendingChatAttachments.has(id)) return;
  pendingChatAttachments.add(id);
  $("#side-upload-status").textContent = "Preparing attachments…";
  try {
    const images = files.filter((item) => item.type.startsWith("image/"));
    if (images.length) {
      if (!readsImages(sideSnapshot.model)) throw new Error("Images require Codex or Claude.");
      await addChatImages(images, id, sideSnapshot.model);
    }
    const documents = files.filter((item) => !images.includes(item));
    if (documents.length) await uploadDocuments(documents, true, id);
  } catch (error) { toast(error.message, "bad"); }
  finally {
    pendingChatAttachments.delete(id);
    if (id === sideId) {
      renderSideAttachments();
      $("#side-upload-status").textContent = "";
    }
  }
}
$("#side-attach").onclick = () => pickChatImages($("#side-image-input"), attachSideFiles);
$("#side-attach-file").onclick = () => $("#side-file-input").click();
$("#side-image-input").onchange = $("#side-file-input").onchange = (event) => {
  attachSideFiles([...event.target.files]); event.target.value = "";
};
$("#side-input").onpaste = (event) => {
  if (!event.clipboardData?.files.length) return;
  event.preventDefault(); attachSideFiles([...event.clipboardData.files]);
};
$("#side-form").onsubmit = async (event) => {
  event.preventDefault();
  if (navigator.onLine === false) { toast("Offline. Your message is still in the composer.", "bad"); return; }
  const id = sideId, c = sideSnapshot, input = $("#side-input");
  if (!id || c?.id !== id || sidePending.has(id) || !hasDashboardPermission("continue")) return;
  if (sideSettingsSaving.has(id)) return toast("Wait for settings to save.", "bad");
  if (pendingChatAttachments.has(id)) return toast("Wait for the upload to finish.", "bad");
  let prompt = input.value.trim();
  if (prompt.length > chatMessageLimit && Array.from(prompt).length > chatMessageLimit)
    return toast("Message too long. Shorten it or attach a file. Your draft is intact.", "bad");
  const images = sideFiles(true), files = sideFiles(false);
  if (!prompt && !images.length && !files.length) return;
  const running = c.last_turn?.state === "running", cloud = isCodexChoice(c.model);
  if (running && isClaudeCode(c.model) && (images.length || files.length))
    return toast("Steering accepts text only. Send attachments after this turn finishes.", "bad");
  if (!cloud && !isClaudeCode(c.model) && (running || images.length)) return;
  if (cloud && prompt.toLowerCase().startsWith("/local-agent")) {
    prompt = localAgentPrompt(prompt, showSideCommandOutput);
    if (!prompt || !checkChatLength(prompt, $("#side-length-warning"))) return;
  }
  if (cloud && prompt.startsWith("/")) {
    input.value = ""; input.dispatchEvent(new Event("input"));
    try { await runCodexSlashCommand(prompt, true); }
    catch (error) { if (sideId === id) showSideCommandOutput(error.message); }
    return;
  }
  showSideCommandOutput("");
  const body = {model: c.model, message: prompt, compact_response: true,
    images: images.filter((image) => !image.transfer_id).map(({name,type,data_url}) => ({name,type,data_url})),
    image_transfers: images.filter((image) => image.transfer_id).map((image) => image.transfer_id),
    transfers: files.map((file) => file.id)};
  const imageCount = images.length, fileCount = files.length;
  const pendingPrompt = input.value;
  sidePending.set(id, {prompt, turn: c._turn_token});
  clearSentText(id);
  renderSideChat(c);
  let delivered = false;
  try {
    if (cloud) await deliverCodexAtNextBoundary(id, body, running);
    else if (isClaudeCode(c.model) && running) await steerClaude(id, c.last_turn, prompt);
    else if (isClaudeCode(c.model)) await startClaudeTurn(id, body, c.last_turn);
    else await api("chat/conversations/" + encodeURIComponent(id) + "/turn", body);
    delivered = true;
    (id === chatComposerKey ? chatImages : chatImageDrafts.get(id))?.splice(0, imageCount);
    (id === chatComposerKey ? chatFiles : chatFileDrafts.get(id))?.splice(0, fileCount);
    if (id === chatId) renderPendingChatImages();
  } catch (error) {
    if (delivered) return;
    restoreUnsentText(id, pendingPrompt, error);
    toast(error.unconfirmed ? error.message : "Could not send: " + error.message, "bad");
  } finally {
    sidePending.delete(id);
    if (sideId === id) {
      sideRequest = null;
      await refreshSideChat();
      if (sideId === id && sideSnapshot && $("#side-send").disabled && !sidePending.has(id))
        renderSideChat(sideSnapshot);
    }
    if (chatId === id) await syncAcceptedChat(id);
  }
};
