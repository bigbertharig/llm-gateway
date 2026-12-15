// ---------------------------------------------------------------- tabs, forms, refresh
const dashboardTabs = new Set(["rig", "models", "benchmarks", "upload", "cloud", "chat", "coding"]);
const rigConfigured = document.body?.dataset?.runtimeEnabled !== "false";
if (dashboardSurface === "remote") {
  if (!hasDashboardPermission("transfer-read") && !hasDashboardPermission("transfer-write"))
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
    try {
      const saved = localStorage.getItem("dash-chat-id-" + name);
      chatNoSelection = saved === "";
      chatId = saved || "";
    } catch (e) { chatId = ""; chatNoSelection = false; }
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
    else if (!chatId) showCodingSidebar("models");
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
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) refresh(true);
});
$("#load-form").onsubmit = (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  const body = {model: f.get("model"), gpu_ids: f.get("gpu_ids"), cards: f.get("cards"), use: f.get("use"), wait_s: Number(f.get("wait_s") || 0),
                args: f.get("args"), force: f.get("force") === "on"};
  act(`Load ${body.model}`, "rig/load", body, body.force ? `Kill whatever runs on cards ${body.gpu_ids} and load ${body.model}?` : "");
};
const every = {rig: 5000, models: 60000, benchmarks: 15000, upload: 10000, cloud: 30000, chat: 10000, coding: 10000};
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
    !fleetInstalled && dashboardSurface === "remote" ? "Open the local dashboard to install Orchestration." : "");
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
    installButton.textContent = busy ? (result.state === "scanning" ? "Scanning hardware?" : "Installing?")
      : "Install Orchestration";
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
  checkInstall(false);
}
async function refreshRig() {
  const fleet = await api("fleet");
  renderFleet(fleet);
  if (!fleet.primary_rig) {
    if (rigConfigured) showRigConnection("Rig status unavailable", "Gateway could not read the primary Orchestration controller.");
    else {
      if (fleet.local_orchestration_installed) fleetInstalled = true;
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
      if (refreshTab === "cloud" && due("cloud")) {
        await Promise.all([loadCloud(), loadSubscriptionLimits("codex"), loadSubscriptionLimits("claude")]);
        last.cloud = Date.now();
      }
      if ((refreshTab === "chat" || refreshTab === "coding") && due(refreshTab) && !chatBusy) {
        await loadChat();
        if (tab === refreshTab) {
          loadUploads().catch(() => {});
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
  if (!hasDashboardPermission("transfer-read")) {
    $("#chat-transfer-select").hidden = true;
    $("#chat-use-transfer").hidden = true;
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
show(tab, "replace");
setInterval(() => { if (!document.hidden) refresh(false); }, 2500);
