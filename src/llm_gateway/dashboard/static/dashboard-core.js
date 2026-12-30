const $ = (s) => document.querySelector(s);
const dashboardSurface = document.body?.dataset?.surface || "local";
function showSetupReady(tabName, message) {
  const ready = $("#" + tabName + "-setup-ready");
  const help = $("#" + tabName + "-setup-help");
  ready.textContent = message;
  ready.hidden = !message;
  help.hidden = !!message;
}
const dashboardApiBase = document.body?.dataset?.apiBase || "/dashboard/api";
const dashboardPageBase = document.body?.dataset?.pageBase || "/dashboard";
const dashboardPermissions = new Set((document.body?.dataset?.permissions || "").split(",").filter(Boolean));
const dashboardApiUrl = (path) => dashboardApiBase + "/" + String(path).replace(/^\//, "");
const hasDashboardPermission = (permission) => dashboardSurface === "local" || dashboardPermissions.has(permission);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
function appendChatInline(parent, text) {
  const pattern = /(`[^`\n]+`|!?\[([^\]\n]+)\]\(([^)\n]+)\)|(https?:\/\/[^\s<]+)|\*\*[^*\n]+\*\*)/g;
  let offset = 0;
  for (const match of text.matchAll(pattern)) {
    if (match.index > offset) parent.append(document.createTextNode(text.slice(offset, match.index)));
    if (match[0].startsWith("**")) {
      const strong = document.createElement("strong"); strong.textContent = match[0].slice(2, -2); parent.append(strong);
    } else if (match[0].startsWith("`")) {
      const code = document.createElement("code"); code.textContent = match[0].slice(1, -1); parent.append(code);
    } else {
      const label = match[2] || match[0];
      const href = (match[3] || match[0]).trim().replace(/^<|>$/g, "");
      if (/^https?:\/\//i.test(href)) {
        const link = document.createElement("a"); link.href = href; link.textContent = label;
        link.target = "_blank"; link.rel = "noopener noreferrer"; parent.append(link);
      } else {
        const path = document.createElement("button"); path.type = "button"; path.className = "chat-path-link";
        path.textContent = label; path.title = "Open file (right-click for options): " + href;
        path.setAttribute("aria-label", "Open " + label + " in the workspace viewer");
        path.oncontextmenu = event => {
          if (typeof openChatWorkspacePath !== "function") return;
          event.preventDefault();
          return openChatWorkspacePath(href, !!path.closest("#side-messages"), true);
        };
        path.onclick = async () => {
          if (typeof openChatWorkspacePath === "function") return openChatWorkspacePath(href, !!path.closest("#side-messages"));
          try { await navigator.clipboard.writeText(href); toast("Copied path: " + href, "good"); }
          catch (e) { toast("Path: " + href); }
        };
        parent.append(path);
      }
    }
    offset = match.index + match[0].length;
  }
  if (offset < text.length) parent.append(document.createTextNode(text.slice(offset)));
}
function renderChatMarkdown(target, source) {
  target.replaceChildren();
  const lines = String(source || "").replace(/\r\n?/g, "\n").split("\n");
  let paragraph = [], list = null, code = null;
  const tableCells = (line) => line.trim().replace(/^\|/, "").replace(/\|$/, "").split(/(?<!\\)\|/).map((cell) => cell.trim().replace(/\\\|/g, "|"));
  const isTableDivider = (line) => /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(line);
  const flushParagraph = () => { if (!paragraph.length) return;
    const p = document.createElement("p"); appendChatInline(p, paragraph.join("\n")); target.append(p); paragraph = []; };
  const flushList = () => { if (list) { target.append(list); list = null; } };
  let listStack = [];
  const finishList = () => { flushList(); listStack = []; };
  for (let index = 0; index < lines.length; index++) {
    const line = lines[index];
    if (line.startsWith("```")) {
      flushParagraph(); finishList();
      if (code) { const pre = document.createElement("pre"), node = document.createElement("code");
        node.textContent = code.join("\n"); pre.append(node); target.append(pre); code = null; }
      else code = [];
      continue;
    }
    if (code) { code.push(line); continue; }
    if (!line.trim()) { flushParagraph(); finishList(); continue; }
    if (line.includes("|") && index + 1 < lines.length && isTableDivider(lines[index + 1])) {
      flushParagraph(); finishList();
      const headings = tableCells(line), wrap = document.createElement("div"), table = document.createElement("table");
      wrap.className = "chat-table-wrap";
      const header = document.createElement("thead"), headerRow = document.createElement("tr");
      for (const heading of headings) { const cell = document.createElement("th"); appendChatInline(cell, heading); headerRow.append(cell); }
      header.append(headerRow); table.append(header);
      const body = document.createElement("tbody"); index++;
      while (index + 1 < lines.length && lines[index + 1].includes("|") && lines[index + 1].trim()) {
        const row = document.createElement("tr");
        for (const value of tableCells(lines[++index])) { const cell = document.createElement("td"); appendChatInline(cell, value); row.append(cell); }
        body.append(row);
      }
      table.append(body); wrap.append(table); target.append(wrap); continue;
    }
    const heading = line.match(/^(#{1,3})\s+(.+)$/);
    if (heading) { flushParagraph(); finishList(); const h = document.createElement("h" + heading[1].length);
      appendChatInline(h, heading[2]); target.append(h); continue; }
    const bullet = line.match(/^(\s*)[-*]\s+(.+)$/), ordered = line.match(/^(\s*)\d+\.\s+(.+)$/);
    if (bullet || ordered) { flushParagraph(); const match = bullet || ordered;
      const indent = match[1].replace(/\t/g, "  ").length, tag = ordered ? "ol" : "ul";
      while (listStack.length && (indent < listStack.at(-1).indent ||
          indent === listStack.at(-1).indent && tag !== listStack.at(-1).tag)) listStack.pop();
      if (!listStack.length) { finishList(); list = document.createElement(tag); listStack.push({indent, tag, node: list}); }
      else if (indent > listStack.at(-1).indent) {
        const parent = listStack.at(-1).node.lastElementChild;
        if (parent) { const nested = document.createElement(tag); parent.append(nested);
          listStack.push({indent, tag, node: nested}); }
      }
      const item = document.createElement("li"); appendChatInline(item, match[2]); listStack.at(-1).node.append(item); continue; }
    const quote = line.match(/^>\s?(.*)$/);
    if (quote) { flushParagraph(); finishList(); const block = document.createElement("blockquote");
      appendChatInline(block, quote[1]); target.append(block); continue; }
    finishList();
    paragraph.push(line);
  }
  if (code) { const pre = document.createElement("pre"), node = document.createElement("code");
    node.textContent = code.join("\n"); pre.append(node); target.append(pre); }
  flushParagraph(); finishList();
}
const fmt = (v, d = 0) => (v === null || v === undefined || v === "") ? "-" : Number(v).toFixed(d);
const age = (s) => s == null ? "-" : s < 90 ? `${s}s` : s < 5400 ? `${Math.round(s / 60)}m` : `${(s / 3600).toFixed(1)}h`;
let toastTimer;
function toast(text, cls = "") {
  const t = $("#toast"); t.textContent = text; t.className = "show " + cls;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.className = "", 9000);
}
async function api(path, body, timeoutMs = 0) {
  const opt = body === undefined ? {cache: "no-store"} : {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)};
  if (timeoutMs && AbortSignal.timeout) opt.signal = AbortSignal.timeout(timeoutMs);
  const res = await fetch(dashboardApiUrl(path), opt);
  let data = {};
  try { data = await res.json(); } catch (e) { data = {}; }
  if (!res.ok) { const error = new Error((typeof data.error === "string" ? data.error : data.error?.message) || `${res.status} ${res.statusText}`);
    error.status = res.status; throw error; }
  return data;
}
async function managerApi(path, body) {
  const opt = body === undefined ? {cache: "no-store"} :
    {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)};
  const url = dashboardSurface === "remote" ? dashboardApiUrl("manager/" + path) : "/v1/manager/" + path;
  const res = await fetch(url, opt);
  const data = await res.json();
  if (!res.ok) throw new Error(data.error?.message || `${res.status} ${res.statusText}`);
  return data;
}
async function act(label, path, body, confirmText) {
  if (confirmText && !confirm(confirmText)) return;
  toast(label + "...");
  try {
    const out = await api(path, body);
    toast(label + ": done\n" + (out.message || JSON.stringify(out).slice(0, 400)), "good");
    refresh(true);
  } catch (e) { toast(label + " failed: " + e.message, "bad"); }
}
async function cloudRequest(path, method = "GET", body) {
  const options = {method, cache: "no-store", headers: {"Content-Type": "application/json"}};
  if (body !== undefined) options.body = JSON.stringify(body);
  const response = await fetch(dashboardApiUrl("cloud/" + path), options);
  let data = {};
  try { data = await response.json(); } catch (e) { /* handled below */ }
  if (!response.ok) throw new Error(data.error?.message || `${response.status} ${response.statusText}`);
  return data;
}
let cloudSettings = null, openRouterCatalog = [], openRouterSelection = new Set();
let openRouterSort = {key: "name", direction: "asc"};
function filteredOpenRouterModels() {
  const byId = new Map(openRouterCatalog.map((row) => [row.id, row]));
  for (const id of openRouterSelection) if (!byId.has(id)) byId.set(id, {id, name: id, description: "Selected model"});
  const query = $("#cloud-openrouter-search").value.trim().toLowerCase();
  const rows = [...byId.values()].filter((row) =>
    !query || row.id.toLowerCase().includes(query) || String(row.name || "").toLowerCase().includes(query));
  const value = (row) => openRouterSort.key === "name" ? String(row.name || row.id).toLowerCase() :
    row[openRouterSort.key];
  return rows.sort((left, right) => {
    const a = value(left), b = value(right);
    if (a == null && b == null) return left.id.localeCompare(right.id);
    if (a == null) return 1;
    if (b == null) return -1;
    const order = typeof a === "string" ? a.localeCompare(b) : a - b;
    return (openRouterSort.direction === "asc" ? order : -order) || left.id.localeCompare(right.id);
  });
}
function updateOpenRouterSelectionCount() {
  const count = openRouterSelection.size;
  $("#cloud-openrouter-selection-count").textContent = `${count} model${count === 1 ? "" : "s"} selected`;
}
function renderCodexAccount(state) {
  codexConnected = !!state.connected;
  $("#chat-account-state").textContent = state.error || (state.connected
    ? "Connected" + (state.email ? ": " + state.email : "") + (state.plan ? " (" + state.plan + ")" : "")
    : "Not connected");
  $("#chat-connect").hidden = false;
  if (!$("#chat-connect").disabled) $("#chat-connect").textContent = state.connected ? "Reconnect ChatGPT" : "Connect ChatGPT";
  $("#chat-disconnect").hidden = !state.connected;
}
function renderOpenRouterModels() {
  const target = $("#cloud-openrouter-models");
  const rows = filteredOpenRouterModels();
  updateOpenRouterSelectionCount();
  if (!rows.length) { target.textContent = openRouterCatalog.length ? "No models match the filter." :
    "Save an API key, then refresh the catalog."; return; }
  const table = document.createElement("table"); table.className = "cloud-model-table";
  const head = document.createElement("thead"), headerRow = document.createElement("tr");
  const checkHeader = document.createElement("th"); checkHeader.scope = "col";
  checkHeader.setAttribute("aria-label", "Model selection"); headerRow.append(checkHeader);
  const columns = [["name", "Model"], ["context_length", "Context"],
    ["prompt_price_per_million", "Input $ / 1M"],
    ["completion_price_per_million", "Output $ / 1M"], ["release_year", "Released"]];
  for (const [key, label] of columns) {
    const th = document.createElement("th"); th.scope = "col";
    th.setAttribute("aria-sort", openRouterSort.key === key
      ? (openRouterSort.direction === "asc" ? "ascending" : "descending") : "none");
    const button = document.createElement("button"); button.type = "button";
    button.textContent = label + (openRouterSort.key === key
      ? (openRouterSort.direction === "asc" ? " ▲" : " ▼") : "");
    button.onclick = () => {
      openRouterSort = {key, direction: openRouterSort.key === key && openRouterSort.direction === "asc" ? "desc" : "asc"};
      renderOpenRouterModels();
    };
    th.append(button); headerRow.append(th);
  }
  head.append(headerRow); table.append(head);
  const body = document.createElement("tbody");
  const price = (value) => value == null ? "—" : value === 0 ? "Free" :
    "$" + (value < 0.001 ? value.toPrecision(2) : value < 1 ? value.toFixed(3) : value.toFixed(2));
  for (const row of rows) {
    const tr = document.createElement("tr"), checkCell = document.createElement("td");
    const input = document.createElement("input"); input.type = "checkbox"; input.value = row.id;
    input.setAttribute("aria-label", "Enable " + (row.name || row.id));
    input.checked = openRouterSelection.has(row.id);
    input.onchange = () => {
      if (input.checked) openRouterSelection.add(row.id); else openRouterSelection.delete(row.id);
      updateOpenRouterSelectionCount();
    };
    checkCell.append(input); tr.append(checkCell);
    const text = document.createElement("td"), name = document.createElement("b");
    name.textContent = row.name || row.id; const id = document.createElement("small"); id.textContent = row.id;
    text.append(name, id);
    const context = document.createElement("td"); context.textContent = Number.isFinite(row.context_length)
      ? Number(row.context_length).toLocaleString() : "—";
    const promptPrice = document.createElement("td"); promptPrice.textContent = price(row.prompt_price_per_million);
    const completionPrice = document.createElement("td"); completionPrice.textContent = price(row.completion_price_per_million);
    const released = document.createElement("td"); released.textContent = row.release_year || "—";
    tr.append(text, context, promptPrice, completionPrice, released); body.append(tr);
  }
  table.append(body); target.replaceChildren(table);
}
const subscriptionResetClock = new Intl.DateTimeFormat(undefined, {
  weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
  timeZoneName: "short",
});
function subscriptionWindowLabel(windowDurationMins, fallback) {
  if (windowDurationMins === 300) return "5-hour";
  if (windowDurationMins === 10080) return "Weekly";
  if (!Number.isInteger(windowDurationMins) || windowDurationMins <= 0) return fallback;
  return windowDurationMins % 60 === 0 ? (windowDurationMins / 60) + "-hour" : windowDurationMins + "-minute";
}
function subscriptionResetTime(seconds) {
  const reset = new Date(seconds * 1000);
  return Number.isFinite(seconds) && seconds > 0 && Number.isFinite(reset.getTime())
    ? subscriptionResetClock.format(reset) : null;
}
async function loadSubscriptionLimits(provider) {
  const name = provider === "claude" ? "Claude" : "Codex";
  const target = $("#" + provider + "-subscription-limits");
  try {
    const status = await api("chat/" + provider + "/status");
    if (!status.windows.length) {
      target.textContent = status.state === "disconnected"
        ? "Connect a " + name + " subscription in local Settings to see its limits."
        : name + " usage limits are currently unavailable.";
      return;
    }
    const percent = new Intl.NumberFormat(undefined, {style: "percent", maximumFractionDigits: 1});
    const table = document.createElement("table");
    const heading = table.createTHead().insertRow();
    for (const label of ["Limit", "Remaining", "Resets"]) {
      const cell = document.createElement("th");
      cell.scope = "col"; cell.textContent = label;
      heading.append(cell);
    }
    const rows = table.createTBody();
    for (const window of status.windows) {
      const label = subscriptionWindowLabel(window.window_minutes,
        window.name === "primary" ? "Primary window" : "Secondary window");
      const reset = subscriptionResetTime(window.resets_at) || "Unknown";
      const row = rows.insertRow();
      for (const value of [window.label || label, percent.format((100 - window.used_percent) / 100), reset])
        row.insertCell().textContent = value;
    }
    target.replaceChildren(table);
  } catch (_) {
    target.textContent = name + " usage limits are currently unavailable.";
  }
}

async function updateTailscale(action) {
  const card = $("#tailscale-settings");
  const button = $("#tailscale-action");
  const refresh = $("#tailscale-refresh");
  const status = $("#tailscale-status");
  const link = $("#tailscale-url");
  if (dashboardSurface !== "local" || !card || button.disabled) return;
  button.disabled = refresh.disabled = true;
  if (action === "enable") {
    button.textContent = "Enabling remote access…";
    status.textContent = "Starting the remote dashboard and verifying the private HTTPS address…";
  } else if (action === "login") {
    status.textContent = "Checking your Tailscale connection…";
  }
  try {
    const state = await api("tailscale", action ? {action} : undefined);
    card.hidden = false;
    if (state.pending && !link.hidden && link.dataset.signin === "true") {
      status.textContent = "Finish signing in, then select Refresh.";
      return;
    }
    link.dataset.signin = String(Boolean(state.login_url));
    status.textContent = state.url ? state.message + " Open the link below from another device." : state.message;
    button.hidden = !state.action;
    button.textContent = state.label || "";
    button.onclick = () => updateTailscale(state.action);
    refresh.onclick = () => updateTailscale();
    link.hidden = !state.url && !state.login_url;
    link.removeAttribute("href");
    if (state.login_url) {
      link.textContent = "Sign in to Tailscale";
      link.rel = "noopener noreferrer";
      link.href = state.login_url;
      return;
    }
    link.textContent = state.url ? "Open Gateway · " + state.url : "";
    if (state.url) link.href = state.url;
  } catch (error) {
    if (error.status === 404) card.hidden = true;
    else {
      status.textContent = "Could not update Tailscale. " + error.message;
      if (action === "enable") button.textContent = "Retry remote access";
    }
  } finally {
    button.disabled = refresh.disabled = false;
  }
}
async function loadCloud() {
  if (dashboardSurface === "local") void updateTailscale();
  if (dashboardSurface === "remote") {
    const providers = [
      ["chat-account-state", (options) => options.codex_subscription_available],
      ["cloud-codex-api-status", (options) => options.codex_api_available],
      ["cloud-claude-code-status", (options) => options.claude_code_available],
      ["cloud-claude-status", (options) => options.claude_api_available],
      ["cloud-openrouter-status", (options) => options.cloud_models?.length > 0],
    ];
    try {
      // A running Gateway can serve newer static assets before its next restart.
      const options = await api("chat/providers").catch(error => {
        if (error.status === 404) return api("chat/options");
        throw error;
      });
      for (const [id, available] of providers) $("#" + id).textContent = available(options) ? "Available" : "Unavailable";
      showSetupReady("settings", providers.some(([, available]) => available(options)) ? "Cloud access configured" : "");
    } catch (_) {
      for (const [id] of providers) $("#" + id).textContent = "Could not check availability.";
    }
    return;
  }
  try {
    cloudSettings = await cloudRequest("settings");
    const openrouter = cloudSettings.openrouter, claude = cloudSettings.claude;
    openRouterSelection = new Set(openrouter.models || []);
    $("#cloud-openrouter-status").textContent = openrouter.api_key_configured
      ? `API key configured · ${openrouter.models.length} model${openrouter.models.length === 1 ? "" : "s"} enabled`
      : "API key not configured";
    $("#cloud-claude-status").textContent = claude.api_key_configured
      ? "Configured" : "Not configured";
    $("#cloud-claude-model").value = claude.model || "";
    $("#cloud-claude-clear").hidden = !claude.api_key_configured;
    $("#cloud-openrouter-clear").hidden = !openrouter.api_key_configured;
    const claudeCode = cloudSettings.claude_code || {};
    $("#cloud-claude-code-status").textContent = claudeCode.connected
      ? `Connected: ${claudeCode.email || "Claude account"}${claudeCode.subscription ? " (" + claudeCode.subscription + ")" : ""}`
      : (claudeCode.error || "Not connected");
    $("#cloud-claude-code-logout").hidden = !claudeCode.connected;
    if (!$("#cloud-claude-code-login").disabled) $("#cloud-claude-code-login").textContent = claudeCode.connected
      ? "Switch Claude account" : "Connect Claude";
    renderCodexAccount(cloudSettings.codex_subscription || {});
    const codexApi = cloudSettings.codex_api || {};
    $("#cloud-codex-api-status").textContent = codexApi.connected
      ? "Configured" : (codexApi.error || "Not configured");
    $("#cloud-codex-api-logout").hidden = !codexApi.connected;
    const connected = openrouter.api_key_configured || claude.api_key_configured || claudeCode.connected ||
      codexApi.connected || cloudSettings.codex_subscription?.connected;
    showSetupReady("settings", connected ? "Cloud access configured" : "");
    renderOpenRouterModels();
  } catch (error) {
    $("#cloud-openrouter-status").textContent = "Could not load Cloud settings: " + error.message;
    $("#cloud-claude-status").textContent = "Could not load Cloud settings: " + error.message;
    $("#cloud-claude-code-status").textContent = "Could not load Cloud settings: " + error.message;
    throw error;
  }
}
for (const button of document.querySelectorAll("[data-secret-toggle]")) {
  button.onclick = () => {
    const input = document.getElementById(button.dataset.secretToggle);
    const visible = input.type === "text"; input.type = visible ? "password" : "text";
    button.textContent = visible ? "◉" : "◎";
    const provider = input.id.includes("openrouter") ? "OpenRouter" :
      input.id.includes("codex") ? "OpenAI" : "Claude";
    button.setAttribute("aria-label", (visible ? "Show " : "Hide ") + provider + " API key");
    button.title = visible ? "Show API key" : "Hide API key";
  };
}
$("#cloud-openrouter-key").oninput = () => {
  if ($("#cloud-openrouter-key").value) $("#cloud-openrouter-status").textContent = "Key entered — save to configure.";
  else if (cloudSettings) $("#cloud-openrouter-status").textContent = cloudSettings.openrouter.api_key_configured
    ? `API key configured · ${cloudSettings.openrouter.models.length} model${cloudSettings.openrouter.models.length === 1 ? "" : "s"} enabled`
    : "API key not configured";
};
$("#cloud-claude-key").oninput = () => {
  if ($("#cloud-claude-key").value) $("#cloud-claude-status").textContent = "Key entered — save to configure.";
  else if (cloudSettings) $("#cloud-claude-status").textContent = cloudSettings.claude.api_key_configured
    ? "Configured" : "Not configured";
};
$("#cloud-openrouter-search").oninput = renderOpenRouterModels;
$("#cloud-openrouter-select-visible").onclick = () => {
  for (const row of filteredOpenRouterModels()) openRouterSelection.add(row.id);
  renderOpenRouterModels();
};
$("#cloud-openrouter-clear-visible").onclick = () => {
  for (const row of filteredOpenRouterModels()) openRouterSelection.delete(row.id);
  renderOpenRouterModels();
};
$("#cloud-openrouter-discover").onclick = async () => {
  try {
    $("#cloud-openrouter-discover").disabled = true;
    openRouterCatalog = (await cloudRequest("openrouter/models")).models || [];
    renderOpenRouterModels(); toast(`Loaded ${openRouterCatalog.length} OpenRouter models.`, "good");
  } catch (error) { toast("OpenRouter discovery failed: " + error.message, "bad"); }
  finally { $("#cloud-openrouter-discover").disabled = false; }
};
$("#cloud-openrouter-form").onsubmit = async (event) => {
  event.preventDefault();
  const models = [...openRouterSelection];
  try {
    await cloudRequest("openrouter", "POST", {api_key: $("#cloud-openrouter-key").value, models});
    $("#cloud-openrouter-key").value = ""; await loadCloud(); last.chat = last.coding = 0;
    toast("OpenRouter settings saved.", "good");
  } catch (error) { toast("OpenRouter settings failed: " + error.message, "bad"); }
};
$("#cloud-openrouter-clear").onclick = async () => {
  if (!confirm("Remove the Gateway's stored OpenRouter API key?")) return;
  try {
    await cloudRequest("openrouter", "POST", {clear_api_key: true,
      models: cloudSettings?.openrouter?.models || []});
    await loadCloud(); last.chat = last.coding = 0; toast("Stored OpenRouter key removed.", "good");
  } catch (error) { toast("OpenRouter key removal failed: " + error.message, "bad"); }
};
$("#cloud-claude-form").onsubmit = async (event) => {
  event.preventDefault();
  try {
    await cloudRequest("claude", "POST", {api_key: $("#cloud-claude-key").value,
      model: $("#cloud-claude-model").value});
    $("#cloud-claude-key").value = ""; await loadCloud(); last.chat = last.coding = 0;
    toast("Claude settings saved.", "good");
  } catch (error) { toast("Claude settings failed: " + error.message, "bad"); }
};
$("#cloud-claude-clear").onclick = async () => {
  if (!confirm("Remove the Gateway's stored Claude API key?")) return;
  try {
    await cloudRequest("claude", "POST", {clear_api_key: true,
      model: $("#cloud-claude-model").value});
    await loadCloud(); last.chat = last.coding = 0; toast("Stored Claude key removed.", "good");
  } catch (error) { toast("Claude key removal failed: " + error.message, "bad"); }
};
$("#cloud-codex-api-form").onsubmit = async (event) => {
  event.preventDefault();
  const input = $("#cloud-codex-api-key");
  if (!input.value) { toast("Enter an OpenAI API key.", "bad"); return; }
  try {
    await cloudRequest("codex/api-key", "POST", {api_key: input.value});
    input.value = ""; await loadCloud(); last.chat = last.coding = 0;
    toast("Codex API key configured.", "good");
  } catch (error) { toast("Codex API login failed: " + error.message, "bad"); }
};
$("#cloud-codex-api-logout").onclick = async () => {
  if (!confirm("Remove the Codex OpenAI API key from the Gateway?")) return;
  try { await cloudRequest("codex/api-logout", "POST", {}); await loadCloud();
    toast("Codex API key removed.", "good"); }
  catch (error) { toast("Codex API sign-out failed: " + error.message, "bad"); }
};
$("#cloud-claude-code-refresh").onclick = () => loadCloud().catch(() => {});
// Give slow provider CLIs immediate feedback and serialize each sign-in action.
async function signInAction(button, label, status, action) {
  if (button.disabled) return;
  const original = button.textContent;
  button.disabled = true;
  button.textContent = label;
  try {
    await action();
  } catch (error) {
    status.textContent = "Sign-in failed: " + error.message;
  } finally {
    button.disabled = false;
    if (button.textContent === label) button.textContent = original;
  }
}
$("#cloud-claude-code-login").onclick = (event) => signInAction(
  event.currentTarget, "Starting Claude…", $("#cloud-claude-code-status"), async () => {
    const box = $("#cloud-claude-code-auth"), link = $("#cloud-claude-code-auth-link");
    box.hidden = true;
    $("#cloud-claude-code-auth-code").value = "";
    const result = await cloudRequest("claude-code/login", "POST", {});
    link.href = result.verification_url;
    box.hidden = false;
    $("#cloud-claude-code-status").textContent = "Open the link below, then paste the code here.";
    link.focus({preventScroll: true});
  });
$("#cloud-claude-code-complete").onclick = (event) => signInAction(
  event.currentTarget, "Verifying…", $("#cloud-claude-code-status"), async () => {
    const input = $("#cloud-claude-code-auth-code");
    if (!input.value.trim()) { toast("Paste the Claude authorization code.", "bad"); return; }
    await cloudRequest("claude-code/login/complete", "POST", {code: input.value});
    input.value = ""; $("#cloud-claude-code-auth").hidden = true;
    last.chat = last.coding = 0;
    $("#cloud-claude-code-status").textContent = "Claude subscription connected.";
    await Promise.allSettled([loadCloud(), loadSubscriptionLimits("claude")]);
  });
$("#cloud-claude-code-logout").onclick = async () => {
  if (!confirm("Sign Claude Code out on the Gateway?")) return;
  try { await cloudRequest("claude-code/logout", "POST", {}); await loadCloud();
    toast("Claude Code signed out.", "good"); }
  catch (error) { toast("Claude Code sign-out failed: " + error.message, "bad"); }
};
function heat(t) { return t == null ? "var(--line)" : t < 60 ? "var(--cool)" : t < 78 ? "var(--warm)" : "var(--hot)"; }
