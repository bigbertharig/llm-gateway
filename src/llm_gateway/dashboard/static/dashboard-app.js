// ---------------------------------------------------------------- tabs, forms, refresh
const dashboardTabs = new Set(["rig", "models", "benchmarks", "upload", "cloud", "chat", "coding"]);
const rigConfigured = document.body?.dataset?.runtimeEnabled !== "false";
if (dashboardSurface === "remote") {
  if (!hasDashboardPermission("transfer-read"))
    dashboardTabs.delete("upload");
  const access = $("#access-surface");
  access.hidden = false;
  access.textContent = "Remote operator access · Tailscale";
  document.body.classList.add("remote-dashboard");
}
for (const button of document.querySelectorAll("nav button[data-tab]"))
  if (!dashboardTabs.has(button.dataset.tab)) button.hidden = true;
const dashboardBase = location.pathname.startsWith("/gpurig") ? "/gpurig" : dashboardPageBase;
function tabFromPath() {
  const path = location.pathname.replace(/\/$/, "");
  const name = path.startsWith(dashboardBase + "/") ? path.slice(dashboardBase.length + 1) : "";
  return dashboardTabs.has(name) ? name : null;
}
let tab = (() => {
  const pathTab = tabFromPath();
  if (pathTab) return pathTab;
  try { const saved = localStorage.getItem("dash-tab"); return dashboardTabs.has(saved) ? saved :
    (dashboardTabs.has("rig") ? "rig" : "chat"); }
  catch (e) { return dashboardTabs.has("rig") ? "rig" : "chat"; }
})();
let shownTab = null;
function show(name, navigation = "push") {
  if (!dashboardTabs.has(name)) name = dashboardTabs.has("rig") ? "rig" : "chat";
  if (navigation !== "none") {
    const target = dashboardBase + "/" + name;
    if (location.pathname !== target)
      history[navigation === "replace" ? "replaceState" : "pushState"](null, "", target);
  }
  if (shownTab !== name && (shownTab === "chat" || shownTab === "coding")) {
    saveChatScroll();
    saveChatComposer();
    chatOpening++;
    chatListOpening++;
    watchCodexEvents("");
  }
  const enteringChat = (name === "coding" || name === "chat") && shownTab !== name;
  if (enteringChat) {
    chatId = selectedChats.get(name) || "";
    chatNoSelection = !chatId;
  }
  shownTab = name;
  tab = name;
  document.body.classList.toggle("coding-active", name === "coding");
  $("#chat-workspace-picker").hidden = name !== "coding";
  if (name === "chat" || name === "coding")
    $("#chat-new").textContent = name === "coding" ? "Start new coding conversation" : "Start new chat";
  if (name === "chat" && narrowChatLayout.matches) setMobileChatSidebar(!chatId);
  if (name === "coding") {
    if (narrowCodingLayout.matches) setMobileCodingView(chatId ? "chat" : "setup");
    $("#coding-models-panel").append($(".chat-sidebar"));
    $("#coding-chat-host").append($("#chat-shell"));
  } else if (name === "chat") {
    $("#chat-shell").prepend($(".chat-sidebar"));
    $("#tab-chat").append($("#chat-shell"));
  }
  try { localStorage.setItem("dash-tab", name); } catch (e) { /* private window */ }
  document.querySelectorAll("nav button").forEach((b) => b.setAttribute("aria-selected", b.dataset.tab === name));
  document.querySelectorAll("main > section").forEach((s) => s.hidden = s.id !== "tab-" + name);
  if (enteringChat) restoreChatView(name);
  refresh(true);
}
document.querySelectorAll("nav button").forEach((b) => b.onclick = () => show(b.dataset.tab));
window.addEventListener("popstate", () => show(tabFromPath() || tab, "none"));
// Settings contains live authorization links and unsaved edits. Refresh on entry or by request.
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && tab !== "cloud") refresh(true);
});
$("#load-form").onsubmit = (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  const body = {model: f.get("model"), gpu_ids: f.get("gpu_ids"), cards: f.get("cards"), use: f.get("use"), wait_s: Number(f.get("wait_s") || 0),
                args: f.get("args"), force: f.get("force") === "on"};
  act(`Load ${body.model}`, "rig/load", body, body.force ? `Kill whatever runs on cards ${body.gpu_ids} and load ${body.model}?` : "");
};
const every = {rig: 5000, models: 60000, benchmarks: 15000, upload: 10000, chat: 10000, coding: 10000};
const lightweight = document.body.dataset.lightweight === "true";
if (lightweight) Object.assign(every, {chat: 30000, coding: 30000, rig: 15000, benchmarks: 60000, upload: 30000});
let last = {};
const localClock = (stamp) => new Intl.DateTimeFormat(undefined, {
  hour: "numeric", minute: "2-digit", second: "2-digit", timeZoneName: "short"
}).format(new Date(stamp));
function showRigConnection(title, message, connected = false) {
  $("#rig-connection-title").textContent = title;
  $("#rig-connection-message").textContent = message;
  $("#rig-connection-troubleshooting").hidden = connected || !rigConfigured;
  $("#rig-content").hidden = !connected;
  $("#fleet-primary-unavailable").hidden = connected;
}
const fleetInstall = $("#fleet-install");
let fleetInstalled = false;
function showFleetSetup() {
  fleetInstall.hidden = rigConfigured || fleetInstalled || dashboardSurface === "remote";
  showRigConnection(fleetInstalled ? "Orchestration installed" : "Fleet setup",
    fleetInstalled ? "Fleet reporting is ready. See Models to connect a controller for local models. For cloud providers, open Settings." :
    dashboardSurface === "remote" ? "Open the local dashboard to install Orchestration for Fleet reporting. For cloud providers, open Settings." :
    "Install Orchestration to report this machine to Fleet. See Models to connect a controller for local models. For cloud providers, open Settings.");
}
if (dashboardSurface !== "remote" && !rigConfigured) {
  fleetInstall.hidden = false;
  const installButton = $("#fleet-install-orchestration");
  const status = $("#fleet-install-status");
  let installPoll;
  function showInstall(result) {
    clearTimeout(installPoll);
    const busy = ["installing", "scanning"].includes(result.state);
    fleetInstalled = result.state === "ready";
    showFleetSetup();
    installButton.disabled = busy;
    installButton.classList.toggle("installing", busy);
    installButton.textContent = busy ? (result.state === "scanning" ? "Scanning hardware..." : "Installing...")
      : result.state === "error" ? "Retry Orchestration setup" : "Install Orchestration";
    status.textContent = result.message || "";
    if (busy) installPoll = setTimeout(() => checkInstall(false), 1000);
  }
  async function checkInstall(start) {
    try {
      if (start) showInstall({state: "installing"});
      showInstall(await api("fleet/install-orchestration", start ? {} : undefined));
    } catch (error) {
      showInstall({state: "error", message: error.message});
    }
  }
  installButton.onclick = () => checkInstall(true);
  if (tab === "rig") checkInstall(false);
  else document.querySelector('nav button[data-tab="rig"]').addEventListener("click", () => checkInstall(false), {once:true});
}
async function refreshRig() {
  let fleet;
  try {
    fleet = await api("fleet");
  } catch (error) {
    $("#fleet-gateways").textContent = "Gateway status unavailable";
    throw error;
  }
  renderFleet(fleet);
  if (!fleet.primary_rig) {
    if (rigConfigured) showRigConnection("Rig status unavailable", "Gateway could not read the primary Orchestration controller.");
    else {
      if (fleetInstalled && fleet.local_orchestration_installed === false && dashboardSurface !== "remote") {
        $("#fleet-install-orchestration").textContent = "Retry Orchestration setup";
        $("#fleet-install-status").textContent = "Fleet reporting stopped. Retry to start it again.";
      }
      fleetInstalled = !!fleet.local_orchestration_installed;
      showFleetSetup();
    }
    return false;
  }
  renderRig(fleet.primary_rig);
  showRigConnection("Orchestration connected", "", true);
  return true;
}
let refreshInFlight = null;
let refreshQueued = false, refreshQueuedNow = false;
async function refresh(now) {
  if (refreshInFlight) {
    refreshQueued = true;
    refreshQueuedNow = refreshQueuedNow || now;
    return refreshInFlight;
  }
  const refreshTab = tab;
  const button = $("#dashboard-refresh");
  button.disabled = true;
  refreshInFlight = (async () => {
    const due = (k) => now || !last[k] || Date.now() - last[k] > every[k];
    try {
      if (refreshTab === "rig" && due("rig")) {
        const connected = await refreshRig();
        last.rig = Date.now();
        if (connected && !modelsData) renderModels(await api("models"));
      }
      if (refreshTab === "models" && due("models")) { renderModels(await api("models")); last.models = Date.now(); }
      if (refreshTab === "benchmarks" && due("benchmarks")) { renderBenchmarks(await api("benchmarks")); last.benchmarks = Date.now(); }
      if (refreshTab === "upload" && due("upload")) { await loadUploads(); last.upload = Date.now(); }
      if (refreshTab === "cloud" && now) {
        void executionSettings();
        if ($("#component-settings").open) void checkComponents();
        if ($("#mcp-settings").open) void loadConnections();
        await Promise.all([loadCloud(), loadSubscriptionLimits("codex"), loadSubscriptionLimits("claude")]);
        last.cloud = Date.now();
      }
      if ((refreshTab === "chat" || refreshTab === "coding") && due(refreshTab) && !chatBusy) {
        await loadChat();
        if (tab === refreshTab) {
          if (!lightweight || now || due("upload")) {
            loadUploads().then(() => { last.upload = Date.now(); }).catch(() => {});
          }
          if (refreshTab === "coding") loadCodingWorkspace().catch(() => {});
        }
        if (tab === refreshTab) last[refreshTab] = Date.now();
      }
      if (tab === refreshTab && last[refreshTab]) $("#stamp").textContent = "updated " + localClock(last[refreshTab]);
    } catch (e) {
      if (tab === refreshTab) {
        const prior = last[refreshTab] ? " · last updated " + localClock(last[refreshTab]) : "";
        $("#stamp").textContent = "refresh failed: " + e.message + prior;
      }
    }
  })();
  try { await refreshInFlight; }
  finally {
    const rerun = refreshQueued || tab !== refreshTab;
    const rerunNow = refreshQueuedNow || tab !== refreshTab;
    refreshQueued = false; refreshQueuedNow = false;
    refreshInFlight = null; button.disabled = false;
    if (rerun) Promise.resolve().then(() => refresh(rerunNow));
  }
}
$("#dashboard-refresh").onclick = () => refresh(true);
if (dashboardSurface === "remote") {
  $("#chat-delete").hidden = !hasDashboardPermission("conversation-delete");
  $("#chat-local-access-picker").hidden = !hasDashboardPermission("settings");
  $("#chat-access-picker").hidden = !hasDashboardPermission("settings");
  $("#chat-permission-picker").hidden = !hasDashboardPermission("settings");
  if (!hasDashboardPermission("create")) $("#chat-new").hidden = true;
  if (!hasDashboardPermission("continue")) $("#chat-form").hidden = true;
  if (!hasDashboardPermission("transfer-write")) {
    $("#upload-choose").hidden = true;
    $("#chat-attach-file").hidden = true;
    $("#upload-status").textContent = "Remote uploads are disabled.";
  }
  if (!hasDashboardPermission("model-control")) {
    $("#chat-restore").hidden = true;
    $("#chat-switch").hidden = true;
  }
  if (!hasDashboardPermission("workspace-write")) {
    $("#coding-edit").hidden = true;
    $("#coding-save").hidden = true;
    $("#coding-discard").hidden = true;
  }
  if (!hasDashboardPermission("agent-command")) $("#coding-diff").hidden = true;
  if (!hasDashboardPermission("rig-control")) $("#load-form").hidden = true;
}
let executionPending = false;
async function executionSettings(mode) {
  if (executionPending || !hasDashboardPermission("settings")) return;
  const select = $("#execution-mode"), status = $("#execution-status");
  $("#execution-panel").hidden = false;
  select.disabled = executionPending = true;
  try {
    const d = await api("execution", mode ? {mode} : undefined);
    select.value = d.mode;
    select.dataset.saved = d.mode;
    status.textContent = (mode ? "Saved. " : "") + (d.mode === "local" ? "Runs on this device." :
      d.rig_configured || d.fleet_configured ? "Worker availability is checked at submission." :
      "No execution worker configured. Chat discovery does not grant job access.");
  } catch (error) {
    select.value = select.dataset.saved || "";
    status.textContent = "Could not access execution preference. " + error.message;
  } finally {
    executionPending = false;
    select.disabled = !select.dataset.saved;
  }
}
$("#execution-mode").onchange = event => executionSettings(event.target.value);
const componentPanel = $("#component-settings");
const componentLabels = {
  orchestration: "Orchestration · Fleet reporter",
  benchmarking: "Benchmarking · Model catalog",
  harness: "Harness · Window tools"
};
let componentPoll, componentPending = false;
componentPanel.hidden = dashboardSurface !== "local";
componentPanel.ontoggle = () => {
  if (componentPanel.open) void checkComponents();
  else clearTimeout(componentPoll);
};
$("#component-refresh").onclick = () => checkComponents();
$("#mcp-settings").ontoggle = () => {
  if ($("#mcp-settings").open) void loadConnections();
};
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && componentPanel.open && tab === "cloud") void checkComponents();
});

function componentRow(id, item) {
  const row = document.createElement("div");
  row.className = "component-row";
  const info = document.createElement("div");
  info.className = "component-info";
  const title = document.createElement("h3");
  title.textContent = componentLabels[id];
  const versions = document.createElement("div");
  versions.className = "line";
  const version = value => value ? value.slice(0, 10) : "—";
  versions.textContent = "Installed " + version(item.installed) + " · Available " + version(item.available);
  const message = document.createElement("p");
  message.className = "line";
  message.textContent = item.message || item.state;
  if (item.actions.includes("install") && id === "harness")
    message.textContent += " Downloads Harness and Freefall. Window access requires a separate grant.";
  if (item.actions.includes("install") && id === "orchestration")
    message.textContent += " Installation advertises this computer to Fleet on the LAN.";
  info.append(title, versions, message);
  const controls = document.createElement("div");
  controls.className = "component-actions";
  for (const action of item.actions) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = action === "remove" ? "act danger" : "act";
    button.textContent = action[0].toUpperCase() + action.slice(1);
    button.setAttribute("aria-label", button.textContent + " " + componentLabels[id]);
    button.onclick = () => {
      if (action === "remove" && !confirm("Remove " + componentLabels[id] + " from this Gateway?")) return;
      void checkComponents(id, action);
    };
    controls.append(button);
  }
  row.append(info, controls);
  return row;
}

async function checkComponents(id, action) {
  if (componentPending || componentPanel.hidden || !componentPanel.open || tab !== "cloud" || document.hidden) return;
  componentPending = true;
  clearTimeout(componentPoll);
  const status = $("#component-status");
  status.textContent = action ? "Applying change…" : "Checking installed versions…";
  const buttons = componentPanel.querySelectorAll("button");
  buttons.forEach(button => button.disabled = true);
  try {
    const components = await api("components", id && id !== "harness" ? {id, action} : undefined);
    try {
      components.harness = await api("components/harness", id === "harness" ? {action} : undefined);
    } catch (error) {
      if (id === "harness" || ![403, 404, 405].includes(error.status)) throw error;
      components.harness = {message: "Manage window tools from the local desktop launcher.", actions: []};
    }
    $("#component-list").replaceChildren(...Object.keys(componentLabels).map(key => componentRow(key, components[key])));
    const busy = Object.values(components).some(item => ["installing", "scanning", "removing"].includes(item.state));
    status.textContent = "";
    if (busy) componentPoll = setTimeout(() => checkComponents(), 2500);
    else {
      last.rig = last.models = last.benchmarks = 0;
      if ($("#mcp-settings").open) void loadConnections();
    }
  } catch (error) {
    status.textContent = error.message + " Check versions to refresh the list.";
  } finally {
    componentPending = false;
    buttons.forEach(button => button.disabled = false);
  }
}
show(tab, "replace");
setInterval(() => { if (!document.hidden && tab !== "cloud") refresh(false); }, 2500);

async function loadConnections() {
  const panel = $("#mcp-rows");
  if (!panel || !hasDashboardPermission("observe")) return;
  try {
    const {connections} = await api("connections");
    const section = document.createDocumentFragment();
    const expanded = new Set(Array.from(panel.querySelectorAll("details[open]"), item => item.dataset.id));
    for (const scope of ["Outgoing", "Internal"]) {
      const heading = document.createElement("h3");
      heading.textContent = scope;
      section.append(heading);
      for (const row of connections.filter(item => item.scope === scope)) {
        const box = document.createElement("div");
        box.className = "mcp-row";
        const details = document.createElement("details");
        details.dataset.id = row.id;
        details.open = expanded.has(row.id);
        const label = document.createElement("summary");
        label.textContent = [row.label, row.source, row.status].join(" · ");
        details.append(label);
        const description = document.createElement("p");
        description.className = "line";
        description.textContent = row.id === "harness_tools"
          ? "Local Harness service. Window access requires a time-limited grant on this computer. " + row.tools.join(", ")
          : row.status === "Needs setup"
          ? "On the controller, run official_mcp.py " + (row.id === "github" ? "token github, then " : "") + "inspect " + row.id + ". Review the schemas and approve specific reads before enabling."
          : row.status === "Planned" ? "Reserved for a future desktop adapter. No access."
          : row.status === "Review required" ? "Community candidate. No tools installed."
          : (row.mobile ? "On mobile allowlist" : "Outside mobile allowlist") + " · " + row.tools.join(", ");
        details.append(description);
        for (const item of row.usage) {
          const line = document.createElement("div");
          line.className = "line";
          line.textContent = [item.tool, item.calls + " calls", item.errors + " errors", item.mean_ms + " ms average"].join(" · ");
          details.append(line);
        }
        box.append(details);
        if (row.editable && hasDashboardPermission("mcp-manage")) {
          const action = document.createElement("button");
          action.className = "act";
          action.textContent = row.enabled ? "Disable" : "Enable";
          action.onclick = async () => {
            if (!confirm(action.textContent + " " + row.label + " across Gateway sessions?")) return;
            action.disabled = true;
            try {
              await api("connections", {id:row.id, enabled:!row.enabled, version:row.version});
            } catch (e) { toast("Could not save. Check connection settings and refresh.", "bad"); }
            await loadConnections();
          };
          box.append(action);
        }
        section.append(box);
      }
    }
    const footer = document.createElement("p");
    footer.className = "line";
    footer.textContent = "Community projects require review before use. Usage covers Gateway-dispatched calls and official connections.";
    section.append(footer);
    panel.replaceChildren(section);
  } catch (e) {
    panel.textContent = "Unable to load tool connections. Check Gateway availability and permissions.";
  }
}
