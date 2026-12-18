"""The dashboard (docs/DASHBOARD.md): page, rig API and overrides, model/benchmark summaries."""

from __future__ import annotations

import json

from llm_gateway.dashboard import sources
import pytest
from fastapi.testclient import TestClient
from llm_gateway.app import create_app
from llm_gateway.settings import Settings
from runtime_fixture import fake_owner

@pytest.fixture
def menv():
    owner = fake_owner()
    with TestClient(create_app(Settings.from_env(), orchestration=owner)) as client:
        yield {'client': client, 'owner': owner}



def test_page_and_rig_status(menv):  # noqa: F811
    c = menv["client"]
    page = c.get("/dashboard/")
    assert page.status_code == 200
    assert "__DASHBOARD_TITLE__" not in page.text
    assert "<title>" in page.text and "<h1>" in page.text
    assert "__ASSET_VERSION__" not in page.text
    assets = {name: c.get("/dashboard/assets/" + name) for name in ("dashboard.css", "dashboard-core.js",
        "dashboard-rig.js", "dashboard-models.js", "dashboard-benchmarks.js", "dashboard-chat.js", "dashboard-app.js")}
    assert all(response.status_code == 200 for response in assets.values())
    assert all(response.headers["cache-control"] == "private, max-age=31536000, immutable"
               for response in assets.values())
    assert all("/dashboard/assets/" + name in page.text for name in assets)
    assert c.get("/dashboard/assets/not-allowed.js").status_code == 404
    source = page.text + "\n" + "\n".join(response.text for response in assets.values())
    assert 'data-api-base="/dashboard/api"' in source
    assert "dashboardApiUrl" in source
    for view in ("rig", "models", "benchmarks", "upload", "cloud", "chat", "coding"):
        route = c.get("/dashboard/" + view)
        assert route.status_code == 200 and route.text == page.text
    assert c.get("/dashboard/unknown").status_code == 404
    assert 'window.addEventListener("popstate"' in source
    assert 'history[navigation === "replace" ? "replaceState" : "pushState"]' in source
    assert 'id="dashboard-refresh"' in source
    assert 'data-tab="cloud"' in source and 'id="tab-cloud"' in source
    assert 'id="cloud-openrouter-form"' in source and 'id="cloud-claude-form"' in source
    assert 'id="cloud-openrouter-select-visible"' in source
    assert 'id="cloud-openrouter-clear-visible"' in source
    assert 'id="cloud-openrouter-selection-count"' in source
    assert 'class="cloud-card cloud-card-full"' in source
    assert 'className = "cloud-model-table"' in source
    assert '"Input $ / 1M"' in source and '"Output $ / 1M"' in source
    assert '"release_year", "Released"' in source
    assert 'id="cloud-codex-api-form"' in source
    assert 'id="cloud-claude-code-login"' in source
    assert 'id="cloud-claude-code-complete"' in source
    assert 'Codex (Subscription)' in source and 'Codex (API)' in source
    assert 'Claude (Subscription)' in source and 'Claude (API)' in source
    assert 'type="password"' in source and 'Leave blank to keep the stored key' in source
    assert '$("#dashboard-refresh").onclick = () => refresh(true)' in source
    assert '" · last updated " + localClock(last[refreshTab])' in source
    assert "if (refreshInFlight)" in source and "refreshQueuedNow = refreshQueuedNow || now" in source
    assert source.count('id="chat-context-meter"') == 1
    assert "Updating through the current tool/model step." in source
    assert 'api("chat/options")' in source
    assert "new EventSource" in source
    assert 'assistant · progress' in source
    assert '.chat-message.assistant { max-width: 100%; margin-left: 0; color: #fff; }' in source
    assert 'id="chat-toggle-tools"' in source and "desktop-show-tools" in source
    assert "chatToolDisclosure" in source and 'document.createElement("details")' in source
    assert "chat-tool-disclosure" in source and "Show earlier activity (" in source
    assert "chat-compaction-marker" in source and 'started.textContent = "Compaction started"' in source
    assert 'finished.textContent = "Compaction finished"' in source and 'className = "compaction-rule"' in source
    assert "color: var(--warm)" in source and "background: var(--warm)" in source
    assert "flushTranscriptHistory" in source and "historicalAt <= eventAt" in source
    assert "Date.parse(left.event.received_at" in source and ".map((row) => row.event)" in source
    assert 'showChatCommandOutput("Codex context compaction finished.")' in source
    assert 'event.method === "thread/compacted"' in source and "pendingCodexCompaction" in source
    assert "chatVisibleToolRows += 80" in source
    assert "deliverCodexAtNextBoundary" in source and "error.status = res.status" in source
    assert 'error.status !== 409' in source and 'steer = !steer' in source
    assert 'aria-valuetext", "Context usage pending"' in source
    assert 'windowDurationMins === 300' in source
    assert 'remaining <= 10 ? "bad" : remaining <= 25 ? "warn"' in source
    assert 'id="chat-limit-alert"' in source
    assert "renderChatMarkdown" in source and "Attach images" in source and "Enter sends" in source
    assert 'class="act chat-icon-button" id="chat-attach"' in source
    assert 'class="act chat-icon-button" id="chat-attach-file"' in source
    assert '.chat-icon-button svg' in source and 'grid-area: 1 / 1' in source
    assert 'id="chat-transfer-select"' not in source and 'id="chat-use-transfer"' not in source
    assert "#chat-codex-model-picker .chat-picker-menu" in source
    assert "#chat-codex-effort-picker .chat-picker-menu { left: auto; right: 0; }" in source
    assert "historical_turns" in source and "renderHistoricalTurn" in source
    assert 'name === "coding" ? "Start new coding conversation" : "Start new chat"' in source
    # Transcript/capacity polling must not replace an in-progress composer draft.
    assert "const refreshingDisplayedChat = displayedChatId === id" in source
    assert "clearChatView()" in source
    assert "chatListOpening" in source
    assert "showChatModeLoading" in source and '$("#chat-tabs").replaceChildren()' in source
    assert 'showChatModeLoading(expectedMode, {keepList: true})' in source
    assert 'showChatSnapshot(cached)' in source
    assert "expectedMode !== tab" in source
    assert '(c.mode || "chat") !== expectedMode' in source
    assert "refreshQueued" in source and "Promise.resolve().then(() => refresh(rerunNow))" in source
    assert "due(refreshTab)" in source and "last[refreshTab] = Date.now()" in source
    assert 'data-dashboard-theme="' in page.text
    assert ':root[data-dashboard-theme="purple"]' in source
    assert 'nav button[data-tab="chat"][aria-selected="true"]' not in source
    assert "stopActiveTurn(side)" in source and "stopActiveTurn(true)" in source
    assert 'event.key !== "Escape"' in source and 'tab === "chat" || tab === "coding"' in source
    assert c.get("/dashboard", follow_redirects=False).status_code in (301, 302, 307)
    rig = c.get("/dashboard/api/rig").json()
    assert rig["gpus"][0]["name"] == "fixture"


def test_overrides_are_requests_to_orchestration(menv):
    c = menv['client']
    response = c.post('/dashboard/api/rig/kill', json={'gpu_ids': '2', 'reason': 'test'})
    assert response.json() == {'killed': [2]}
    request = next(call for call in menv['owner'].calls if call['operation'] == 'manager.kill')
    assert request['arguments'] == {'args': [[2], 'test'], 'kwargs': {}}
    assert c.post('/dashboard/api/rig/kill', json={'gpu_ids': []}).status_code == 400


def test_model_evidence_is_projected_from_owner(menv):
    c = menv['client']
    models = c.get('/dashboard/api/models').json()
    assert models['schema'] == 'gateway-model-catalog/1'
    assert models['connection']['state'] == 'connected'
    assert models['models'][0]['model'] == 'fixture'
    assert 'starters' not in models and 'starter_library' not in models
    benchmarks = c.get('/dashboard/api/benchmarks').json()
    assert benchmarks['schema'] == 'gateway-benchmark-evidence/1'
    assert benchmarks['source'] == 'orchestration_model_catalog'


def test_model_and_benchmark_tabs_are_useful_without_orchestration(monkeypatch, tmp_path):
    monkeypatch.setenv('CHAT_DATA_ROOT', str(tmp_path / 'chat'))
    monkeypatch.setenv('GATEWAY_MODE', 'cloud')
    settings = Settings.from_env()
    with TestClient(create_app(settings, orchestration=None)) as client:
        models = client.get('/dashboard/api/models').json()
        assert models['connection']['state'] == 'not_configured'
        assert models['models'] == []
        assert 'starters' not in models and 'starter_library' not in models
        assert client.post('/dashboard/api/models/activate', json={'id': 'https://example.com/model.gguf'}).status_code == 404
        benchmarks = client.get('/dashboard/api/benchmarks').json()
        assert benchmarks['connection']['state'] == 'not_configured'
        assert benchmarks['models'] == []
        app = client.get('/dashboard/assets/dashboard-app.js').text
        assert 'dashboardTabs.delete("models")' not in app
        assert 'dashboardTabs.delete("benchmarks")' not in app


def test_retired_queue_routes_are_absent(menv):  # noqa: F811
    client = menv["client"]
    page = client.get("/dashboard/").text
    assert 'data-tab="orchestration"' not in page
    assert 'api("orchestration' not in page
    assert client.get("/dashboard/api/rig").status_code == 200
    assert client.get("/dashboard/api/orchestration").status_code == 404
    assert client.post("/dashboard/api/orchestration/kill_plan", json={}).status_code == 404


def test_saved_activity_uses_surviving_event_time_in_shared_dashboard():
    """A completed tool belongs after progress emitted while it was running."""
    from pathlib import Path
    import subprocess
    static = Path(__file__).resolve().parents[1] / "src/llm_gateway/dashboard/static"
    desktop = (static / "dashboard-chat.js").read_text()
    activity = desktop[desktop.index("function renderChatActivity("):desktop.index("function codexActivityLine(")]
    events = [
        {"method": "item/started", "received_at": "2026-11-24T12:00:01Z",
         "item": {"id": "tool-1", "type": "commandExecution", "command": "read file"}},
        {"method": "item/completed", "received_at": "2026-11-24T12:00:02Z",
         "item": {"id": "progress-1", "type": "agentMessage", "phase": "commentary", "text": "Checking"}},
        {"method": "item/completed", "received_at": "2026-11-24T12:00:03Z",
         "item": {"id": "tool-1", "type": "commandExecution", "command": "read file"}},
    ]
    script = """
const element = () => ({dataset: {}, append() {}, replaceChildren() {}, setAttribute() {}, classList: {add() {}}});
const document = {createElement: element};
const renderChatMarkdown = () => {};
const chatToolDisclosure = () => element();
const loadDuration = String;
const setChatMeta = (meta, label) => { meta.textContent = label; };
const target = element();
""" + activity + "\nconst events = " + json.dumps(events) + ";\n" + """
renderChatActivity(target, events);
const desktopOrder = JSON.parse(target.dataset.signature).map(event => event.item.id);
console.log(JSON.stringify({desktopOrder}));
"""
    result = subprocess.run(["node", "-e", script], check=True, capture_output=True, text=True)
    assert json.loads(result.stdout) == {"desktopOrder": ["progress-1", "tool-1"]}


def test_composer_survives_navigation_and_keeps_mode_drafts_separate():
    from pathlib import Path
    import subprocess
    static = Path(__file__).resolve().parents[1] / "src/llm_gateway/dashboard/static"
    chat = (static / "dashboard-chat.js").read_text(encoding="utf-8")
    app = (static / "dashboard-app.js").read_text(encoding="utf-8")
    composer = chat[chat.index("let chatComposerKey"):chat.index("function showChatModeLoading")]
    show = app[app.index("function show(name"):app.index('document.querySelectorAll("nav button").forEach((b) => b.onclick')]
    script = """
const assert = require("node:assert/strict");
const chatDrafts = new Map(), chatImageDrafts = new Map(), chatFileDrafts = new Map();
let chatImages = [], chatFiles = [], chatImageWarning = "";
const elements = new Map();
const $ = (selector) => {
  if (!elements.has(selector)) elements.set(selector, {value: "", append() {}, prepend() {}});
  return elements.get(selector);
};
const document = {querySelectorAll: () => [], body: {classList: {toggle() {}}}};
const storage = new Map([["dash-chat-id-chat", "chat-a"], ["dash-chat-id-coding", ""]]);
const localStorage = {getItem: (key) => storage.get(key), setItem: (key, value) => storage.set(key, value)};
const dashboardTabs = new Set(["chat", "coding", "rig", "models", "cloud"]);
const narrowChatLayout = {matches: false}, narrowCodingLayout = {matches: false};
const showCodingSidebar = () => {}, refresh = () => {}, watchCodexEvents = () => {};
const saveChatScroll = () => {};
let tab = "chat", shownTab = null, chatId = "", displayedChatId = "", chatBoundModel = "";
let currentChatSnapshot = null, activeChatWorkspace = null, forceChatScrollBottom, chatNoSelection;
let chatOpening = 0, chatListOpening = 0;
""" + composer + show + """
function restoreChatView(mode) { showChatComposer(mode, chatId); }
show("chat", "none");
$("#chat-input").value = "unfinished chat";
chatImages.push({name: "diagram.png"});
chatFiles.push({id: "notes"});
const opening = chatOpening;
show("rig", "none");
assert.equal(chatOpening, opening + 1);
show("chat", "none");
assert.equal($("#chat-input").value, "unfinished chat");
assert.equal(chatImages[0].name, "diagram.png");
assert.equal(chatFiles[0].id, "notes");
show("coding", "none");
assert.equal($("#chat-input").value, "");
$("#chat-input").value = "unfinished new coding conversation";
show("models", "none");
show("chat", "none");
assert.equal($("#chat-input").value, "unfinished chat");
show("coding", "none");
assert.equal($("#chat-input").value, "unfinished new coding conversation");
showChatComposer("coding", "coding-b");
assert.equal($("#chat-input").value, "");
showChatComposer("coding", "");
assert.equal($("#chat-input").value, "unfinished new coding conversation");
"""
    subprocess.run(["node", "-e", script], check=True, capture_output=True, text=True)


def test_chat_file_links_open_in_the_bounded_workspace_viewer():
    from pathlib import Path
    import subprocess

    static = Path(__file__).resolve().parents[1] / "src/llm_gateway/dashboard/static"
    chat = (static / "dashboard-chat.js").read_text(encoding="utf-8")
    normalize = chat[chat.index("function relativeChatWorkspacePath"):chat.index("async function openChatWorkspacePath")]
    script = """
const assert = require("node:assert/strict");
""" + normalize + """
assert.equal(relativeChatWorkspacePath("results/plot.png", "/home/bryan/benchmarking"), "results/plot.png");
assert.equal(relativeChatWorkspacePath("/home/bryan/benchmarking/results/plot.png", "/home/bryan/benchmarking"), "results/plot.png");
assert.equal(relativeChatWorkspacePath("file:///C:/Users/Bryan/Work/notes.txt", "C:\\\\Users\\\\Bryan\\\\Work"), "notes.txt");
assert.equal(relativeChatWorkspacePath("C:\\\\Users\\\\Bryan\\\\Work\\\\results\\\\plot.png", "C:\\\\Users\\\\Bryan\\\\Work"), "results/plot.png");
assert.equal(relativeChatWorkspacePath("/home/bryan/private.txt", "/home/bryan/benchmarking"), null);
assert.equal(relativeChatWorkspacePath("../private.txt", "/home/bryan/benchmarking"), null);
assert.equal(relativeChatWorkspacePath("https://example.test/plot.png", "/home/bryan/benchmarking"), null);
"""
    subprocess.run(["node", "-e", script], check=True, capture_output=True, text=True)


def test_models_table_uses_only_the_orchestration_catalog():
    from pathlib import Path
    import subprocess

    static = Path(__file__).resolve().parents[1] / "src/llm_gateway/dashboard/static"
    model_code = (static / "dashboard-models.js").read_text(encoding="utf-8")
    script = """
const assert = require('node:assert/strict');
const nodes = new Map();
const $ = (selector) => {
  if (!nodes.has(selector)) nodes.set(selector, {querySelectorAll: () => []});
  return nodes.get(selector);
};
const esc = String, fmt = String;
""" + model_code + """
const fixture = [{model: "phi-4:14b", status: "candidate"}];
renderModels({connection: {state: "not_configured"}, models: []});
assert.equal($("#model-library").hidden, true);
renderModels({connection: {state: "connected"}, models: fixture});
assert.equal($("#model-library").hidden, false);
assert.match($("#models").innerHTML, /phi-4:14b/);
assert.match($("#models").innerHTML, /candidate/);
assert.doesNotMatch($("#models").innerHTML, /Gateway CPU|MiniCPM|Install/);
"""
    subprocess.run(["node", "-e", script], check=True, capture_output=True, text=True)


def test_active_codex_timeline_displays_attached_image():
    from pathlib import Path
    import subprocess

    static = Path(__file__).resolve().parents[1] / "src/llm_gateway/dashboard/static"
    source = (static / "dashboard-chat.js").read_text(encoding="utf-8")
    renderer = source[source.index("function renderCodexTurnTimeline"):source.index("function syncChatLive")]
    script = """
const assert = require("node:assert/strict");
const make = () => ({kids: [], append(...kids) {this.kids.push(...kids);}, replaceChildren() {this.kids = [];}});
const document = {createElement: make};
const renderChatMarkdown = (node, value) => { node.textContent = value; };
const renderChatImages = (node, attachments) => { node.attachments = attachments; };
const setChatMeta = (meta, label) => { meta.textContent = label; };
""" + renderer + """
const target = make();
const image = {name: "photo.png", data_url: "data:image/png;base64,AAA="};
renderCodexTurnTimeline(target, {prompt: "Check this", attachments: [image]}, []);
assert.equal(target.kids[0].kids[2].attachments[0], image);
"""
    subprocess.run(["node", "-e", script], check=True, capture_output=True, text=True)


def test_message_metadata_shows_time_duration_and_full_date_on_hover():
    from pathlib import Path
    import subprocess

    static = Path(__file__).resolve().parents[1] / "src/llm_gateway/dashboard/static"
    source = (static / "dashboard-chat.js").read_text(encoding="utf-8")
    helpers = source[source.index("function chatTimestamp"):source.index("function setChatContextMeter")]
    script = r"""
const assert = require("node:assert/strict");
const loadDuration = (seconds) => seconds === 253 ? "4m 13s" : String(seconds);
""" + helpers + r"""
const meta = {};
setChatMeta(meta, "assistant · Codex", "2026-12-18T04:42:00Z", 253000);
assert.match(meta.textContent, /^assistant · Codex · .+ \(4m 13s\)$/);
assert.match(meta.title, /2026/);
const user = {};
setChatMeta(user, "user · Codex", "2026-12-18T04:40:00Z");
assert.match(user.textContent, /^user · Codex · .+/);
assert.doesNotMatch(user.textContent, /\(/);
"""
    subprocess.run(["node", "-e", script], check=True, capture_output=True, text=True)


def test_dashboard_tabs_reorder_move_and_protect_dirty_workspace():
    from pathlib import Path
    import subprocess

    static = Path(__file__).resolve().parents[1] / "src/llm_gateway/dashboard/static"
    source = (static / "dashboard-chat.js").read_text(encoding="utf-8")
    moves = source[source.index("function reorderPaneItems"):source.index("for (const [host, left]")]
    script = """
const assert = require("node:assert/strict");
let openChatTabs = ["a","b","c"], chatId = "a", sideId = "", dirty = false, saves = 0;
const leftChats = new Set(), sidePending = new Map(), uploadingChats = new Set();
const chatSavedConversations = openChatTabs.map(id => ({id, mode: "coding"}));
const splitLayout = {matches: true}, tab = "coding";
const sameCodingWorkspace = () => false, codingHasDirtyDocuments = () => dirty;
const saveChatComposer = () => saves++, openSavedChat = id => chatId = id;
const selectSideChat = id => sideId = id;
const toast = () => {}, saveChatTabs = () => {}, savePaneLayout = () => {}, renderChatTabs = () => {};
""" + moves + """
movePaneTab("chat:c", false, "chat:a", false);
assert.deepEqual(openChatTabs, ["c","a","b"]);
movePaneTab("chat:c", false, "chat:b", true);
assert.deepEqual(openChatTabs, ["a","b","c"]);
dirty = true;
movePaneTab("chat:a", true);
assert.equal(leftChats.size, 0);
assert.equal(saves, 0);
dirty = false;
movePaneTab("chat:a", true);
assert.deepEqual([chatId, sideId, saves], ["b","a",1]);
movePaneTab("chat:c", true);
assert.deepEqual([chatId, sideId], ["b","c"]);
movePaneTab("chat:c", false, "chat:b", false);
assert.deepEqual([chatId, sideId], ["c","a"]);
assert.deepEqual([...leftChats], ["a"]);
splitLayout.matches = false;
movePaneTab("chat:a", false, "chat:c", false);
assert.deepEqual([...leftChats], ["a"]);
assert.deepEqual(openChatTabs, ["a","c","b"]);
"""
    subprocess.run(["node", "-e", script], check=True, capture_output=True, text=True)


def test_explorer_retries_after_gateway_restart_and_caches_success():
    from pathlib import Path
    import subprocess

    static = Path(__file__).resolve().parents[1] / "src/llm_gateway/dashboard/static"
    source = (static / "dashboard-chat.js").read_text(encoding="utf-8")
    loader = source[source.index("async function loadCodingWorkspace"):source.index('$("#coding-refresh").onclick')]
    script = """
const assert = require("node:assert/strict");
const chatId = "a", codingChatId = "a", tab = "coding";
const chatSnapshots = new Map([[chatId, {cwd:"workspace", model:"Codex"}]]);
const tree = {}, $ = selector => selector === "#coding-tree" ? tree : {};
let attempts = 0;
async function loadCodingTree() {
  if (++attempts === 1) throw new Error("temporarily unavailable");
  tree.firstElementChild = {tagName:"UL"};
}
""" + loader + """
(async () => {
  await loadCodingWorkspace();
  assert.equal(tree.textContent, "temporarily unavailable");
  tree.firstChild = {nodeType:3};
  await loadCodingWorkspace();
  await loadCodingWorkspace();
  assert.equal(attempts, 2);
})();
"""
    subprocess.run(["node", "-e", script], check=True, capture_output=True, text=True)


def test_codex_allowance_uses_actual_duration_and_local_reset_date():
    from pathlib import Path
    import subprocess

    static = Path(__file__).resolve().parents[1] / "src/llm_gateway/dashboard/static"
    core = (static / "dashboard-core.js").read_text(encoding="utf-8")
    chat = (static / "dashboard-chat.js").read_text(encoding="utf-8")
    helpers = core[core.index("const subscriptionResetClock"):core.index("async function loadSubscriptionLimits")]
    alert = chat[chat.index("function updateCodexLimitAlert"):chat.index("function chatPlacement")]
    script = """
const assert = require("node:assert/strict");
const target = {}, $ = () => target, codexLimitAlerts = new Map(), toasts = [];
const toast = (message) => toasts.push(message);
Date.now = () => Date.parse("2026-12-17T19:00:00Z");
const formatter = Intl.DateTimeFormat;
Intl.DateTimeFormat = function(_, opts) {
  return new formatter("en-US", {...opts, timeZone:"America/Denver"});
};
""" + helpers + alert + """
const primary = {usedPercent:79, windowDurationMins:10080, resetsAt:Date.parse("2026-12-21T21:20:50Z")/1000};
updateCodexLimitAlert({primary});
assert.match(target.textContent, /weekly allowance: 21% remaining.*Mon.*Dec 21.*2:20.*PM MST/);
assert.equal(target.hidden, false);
updateCodexLimitAlert({primary});
assert.equal(toasts.length, 1);
const secondary = {usedPercent:91.5, windowDurationMins:300, resetsAt:primary.resetsAt};
updateCodexLimitAlert({primary, secondary});
assert.match(target.textContent, /weekly allowance.*5-hour allowance: 8.5%/);
assert.equal(target.className, "line bad");
assert.equal(toasts.length, 2);
updateCodexLimitAlert({secondary: {usedPercent:80}});
assert.match(target.textContent, /secondary allowance.*Reset time unavailable/);
updateCodexLimitAlert({primary:{...primary, resetsAt:1}, secondary:{usedPercent:5}});
assert.equal(target.hidden, true);
"""
    subprocess.run(["node", "-e", script], check=True, capture_output=True, text=True)
