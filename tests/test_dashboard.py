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
    assert 'id="fleet-recipients"' in source
    assert 'No recipients enrolled.' in source
    assert 'data-recipient=' in source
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
const checkChatLength = () => true;
const selectedChats = new Map();
let tab = "chat", shownTab = null, chatId = "", displayedChatId = "", chatBoundModel = "";
let currentChatSnapshot = null, activeChatWorkspace = null, forceChatScrollBottom, chatNoSelection;
let chatOpening = 0, chatListOpening = 0;
""" + composer + show + """
function restoreChatView(mode) { showChatComposer(mode, chatId); }
show("chat", "none");
assert.equal(chatId, "");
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


def test_sent_text_clears_in_both_panes_and_late_confirmation_respects_new_drafts():
    import subprocess
    from pathlib import Path
    js = (Path(__file__).parents[1] / "src/llm_gateway/dashboard/static/dashboard-chat.js").read_text(encoding="utf-8")
    composer = js[js.index("let chatComposerKey"):js.index("function showChatModeLoading")]
    reconcile = js[js.index("const unconfirmedClaudeDrafts"):js.index("function rememberChatSnapshot")]
    script = """
const assert = require("node:assert/strict");
const chatDrafts = new Map(), chatImageDrafts = new Map(), chatFileDrafts = new Map(), chatSnapshots = new Map();
let chatImages = [], chatFiles = [], chatImageWarning = "", sideId = "side";
const main = {value:""}, side = {value:"",dataset:{owner:sideId}};
const $ = name => name === "#chat-input" ? main : side;
const checkChatLength = () => {}, renderCodexSlashMenu = () => {};
""" + composer + reconcile + """
chatDrafts.set("main","sent");
showChatComposer("coding","main");
side.value = "separate";
clearSentText("main");
assert.equal(main.value,"");
assert.equal(side.value,"separate");
showChatComposer("coding","other");
showChatComposer("coding","main");
assert.equal(main.value,"");
clearSentText("side");
assert.equal(side.value,"");
const lost = {unconfirmed:true, previousId:"old"};
restoreUnsentText("side","sent",lost);
reconcileClaudeDraft({id:"side",last_turn:{id:"old",state:"completed",prompt:"sent"}});
assert.equal(side.value,"sent");
reconcileClaudeDraft({id:"side",last_turn:{id:"new",state:"running",prompt:"sent"}});
assert.equal(side.value,"");
restoreUnsentText("main","sent",lost);
main.value = "next";
saveChatComposer();
reconcileClaudeDraft({id:"main",last_turn:{id:"new",state:"completed",prompt:"sent"}});
assert.equal(main.value,"next");
restoreUnsentText("main","sent",{});
assert.equal(main.value,"next");
clearSentText("main");
restoreUnsentText("main","unsent",{});
assert.equal(main.value,"unsent");
"""
    subprocess.run(["node", "-e", script], check=True)


def test_chat_file_links_open_in_the_bounded_workspace_viewer():
    from pathlib import Path
    import subprocess

    static = Path(__file__).resolve().parents[1] / "src/llm_gateway/dashboard/static"
    chat = (static / "dashboard-chat.js").read_text(encoding="utf-8")
    normalize = chat[chat.index("function relativeChatWorkspacePath"):chat.index("async function openChatWorkspacePath")]
    script = """
const assert = require("node:assert/strict");
""" + normalize + """
const projects = ["C:/Work", "C:/Work/global map-main"];
assert.deepEqual(linkedProjectFile("c:/Work/global%20map-main/tools/mapping/README.md", projects),
  {workspace: projects[1], path: "tools/mapping/README.md"});
assert.deepEqual(linkedProjectFile("D:/data/plot.png", projects,
  [{root: projects[1], name: "data-link", target: "D:/data"}]),
  {workspace: projects[1], path: "data-link/plot.png"});
assert.equal(linkedProjectFile("C:/Work-private/README.md", projects), null);
assert.equal(linkedProjectFile("C:/Work/../secret", projects), null);
assert.equal(linkedProjectFile("relative.txt", projects), null);
assert.equal(relativeChatWorkspacePath("results/plot.png", "/home/example/benchmarking"), "results/plot.png");
assert.equal(relativeChatWorkspacePath("/home/example/benchmarking/results/plot.png", "/home/example/benchmarking"), "results/plot.png");
assert.equal(relativeChatWorkspacePath("file:///C:/Users/Example/Work/notes.txt", "C:\\\\Users\\\\Example\\\\Work"), "notes.txt");
assert.equal(relativeChatWorkspacePath("C:\\\\Users\\\\Example\\\\Work\\\\results\\\\plot.png", "C:\\\\Users\\\\Example\\\\Work"), "results/plot.png");
assert.equal(relativeChatWorkspacePath("/home/example/private.txt", "/home/example/benchmarking"), null);
assert.equal(relativeChatWorkspacePath("../private.txt", "/home/example/benchmarking"), null);
assert.equal(relativeChatWorkspacePath("https://example.test/plot.png", "/home/example/benchmarking"), null);
"""
    subprocess.run(["node", "-e", script], check=True, capture_output=True, text=True)


def test_chat_file_links_target_the_middle_editor_pane():
    from pathlib import Path
    import subprocess

    static = Path(__file__).resolve().parents[1] / "src/llm_gateway/dashboard/static"
    chat = (static / "dashboard-chat.js").read_text(encoding="utf-8")
    start = chat.index("function isChatArtifact")
    opened = chat[start:chat.index('$("#coding-edit")', start)]
    script = """
const assert = require("node:assert/strict");
let currentChatSnapshot = {mode: "coding"}, chatId = "chat-1";
let rightFile, rightCleared = false, loaded = "";
const sideSnapshot = {mode:"coding", cwd:"other"};
let linked;
const openLinkedProjectFile = (...args) => { linked = args; };
const existing = {right: true};
const codingDocuments = new Map([["file:results/plot.png", existing]]);
const narrowCodingLayout = {matches: false};
const relativeChatWorkspacePath = () => "results/plot.png";
const setMobileCodingView = () => assert.fail("desktop link changed the mobile view");
const showRightFile = (doc) => { assert.equal(doc, null); rightCleared = true; rightFile = doc; };
const loadCodingFile = async (path) => { loaded = path; assert.equal(existing.right, false); };
const toast = () => assert.fail("valid workspace link raised a toast");
rightFile = existing;
""" + opened + """
(async () => {
  await openChatWorkspacePath("/workspace/results/plot.png");
  assert.equal(loaded, "results/plot.png");
  assert.equal(rightCleared, true);
  assert.equal(existing.right, false);
  await openChatWorkspacePath("results/plot.png", true);
  assert.equal(linked[1], "other");
  await openChatWorkspacePath("results/plot.png", false, true);
  assert.equal(linked[3], true);
  assert.ok(isChatArtifact("recordings/demo.MP4"));
})().catch((error) => { console.error(error); process.exit(1); });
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


def test_saved_steers_stay_between_progress_updates():
    from pathlib import Path
    import subprocess

    static = Path(__file__).resolve().parents[1] / "src/llm_gateway/dashboard/static"
    source = (static / "dashboard-chat.js").read_text(encoding="utf-8")
    renderer = source[source.index("function renderChatActivity("):source.index("function codexActivityLine(")]
    renderer += source[source.index("function appendSavedMessages("):source.index("function earlierMessagesButton(")]
    script = """
const assert = require("node:assert/strict");
const make = () => ({dataset: {}, kids: [], append(...kids) {this.kids.push(...kids);}, replaceChildren() {}});
const document = {createElement: make}, setChatMeta = () => {};
const renderChatMarkdown = (node, value) => {node.text = value;};
const at = i => "2026-12-28T12:00:0" + i + "Z";
const activity = [5, 1, 3].map(i => ({received_at: at(i), item: {type:"agentMessage", id:"p"+i, text:"p"+i}}));
const messages = [0, 2, 4].map(i => ({role:"user", content:"u"+i, created_at:at(i)}));
messages.push({role:"assistant", content:"done", created_at:at(6), activity});
""" + renderer + """
for (const prior of [null, {messages:[]}]) {
  const box = make();
  appendSavedMessages(box, {messages}, prior);
  const text = n => n.text ? [n.text] : n.kids.flatMap(text);
  assert.deepEqual(text(box), ["u0","p1","u2","p3","u4","p5","done"]);
}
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
const make = () => ({dataset: {}, kids: [], append(...kids) {this.kids.push(...kids);}, replaceChildren() {this.kids = [];}});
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


def test_catalog_download_and_recovery(tmp_path, monkeypatch):
    import hashlib
    import httpx
    from contextlib import contextmanager
    from llm_gateway import model_library
    from llm_gateway.mobile_dashboard import operation

    monkeypatch.setenv("CHAT_DATA_ROOT", str(tmp_path / "chat"))
    monkeypatch.setenv("GATEWAY_MODE", "cloud")
    monkeypatch.delenv("GATEWAY_MODEL_LIBRARY", raising=False)
    path = "/dashboard/api/benchmarks/install"
    assert operation("POST", "/mobile/api/benchmarks/install") is None
    payload = {"schema": "gpu-rig-model-library/2", "registry": {"models": {}},
               "summary": {"models": [], "key_tests": []}}
    payload["source_sha256"] = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    content = json.dumps(payload).encode()
    received = b"invalid"

    @contextmanager
    def download(method, url, **kwargs):
        yield httpx.Response(200, content=received, request=httpx.Request(method, url))

    monkeypatch.setattr(model_library.httpx, "stream", download)
    monkeypatch.setattr(model_library, "EXPORT_SHA256", hashlib.sha256(content).hexdigest())
    with TestClient(create_app(Settings.from_env())) as client:
        assert client.post(path, json={"url": "other"}).status_code == 400
        assert client.post(path, json={}).status_code == 502
        assert not (tmp_path / "benchmarking/model_library_export.json").exists()
        received = content
        assert client.post(path, json={}).json()["can_install"] is False
        assert client.get("/dashboard/api/models").json()["source_sha256"] == payload["source_sha256"]
    with TestClient(create_app(Settings.from_env())) as client:
        assert client.get("/dashboard/api/benchmarks").json()["source_sha256"] == payload["source_sha256"]
        components = "/dashboard/api/components"
        assert operation("POST", "/mobile/api/components") is None
        assert client.get(components).json()["benchmarking"]["state"] == "ready"
        remove = {"id": "benchmarking", "action": "remove"}
        assert client.post(components, json=remove).json()["benchmarking"]["actions"] == ["install"]
        assert not (tmp_path / "benchmarking/model_library_export.json").exists()
        assert client.post(components, json=remove).status_code == 409


def test_direct_library_is_display_only_and_rejects_tampering(tmp_path, monkeypatch):
    import hashlib
    path = tmp_path / "library.json"
    monkeypatch.setenv("GATEWAY_MODE", "cloud")
    monkeypatch.setenv("CHAT_DATA_ROOT", str(tmp_path / "chat"))
    monkeypatch.setenv("GATEWAY_MODEL_LIBRARY", str(path))
    row = {"model": "fixture", "status": "active", "profiles": ["default"]}
    payload = {"schema": "gpu-rig-model-library/2",
               "registry": {"models": {"fixture": {"profiles": {"default": {}}, "status": "active"}}},
               "summary": {"models": [row], "key_tests": []}}
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    path.write_text(json.dumps({**payload, "source_sha256": digest}))
    with TestClient(create_app(Settings.from_env())) as client:
        assert client.post("/dashboard/api/benchmarks/install", json={}).status_code == 403
        for tab in ("models", "benchmarks"):
            result = client.get("/dashboard/api/" + tab).json()
            assert result["source"] == "benchmarking_export"
            assert result["source_sha256"] == digest
            assert result["models"][0]["profiles"] == ["default"]
            assert result["connection"]["state"] == "not_configured"
            assert "registry" not in result
    path.write_text(path.read_text().replace("fixture", "tampered"))
    with TestClient(create_app(Settings.from_env())) as client:
        result = client.get("/dashboard/api/models").json()
        assert result["models"] == [] and result["evidence_error"]


def test_long_pastes_and_file_drops_in_shared_composer():
    from pathlib import Path
    import subprocess
    from llm_gateway.dashboard.chat import MAX_MESSAGE
    from llm_gateway.dashboard.routes import dashboard_html
    for surface in ("local", "remote"):
        page = dashboard_html(surface=surface)
        assert f'data-message-limit="{MAX_MESSAGE}"' in page
        assert "maxlength" not in page.split('<textarea id="chat-input"', 1)[1].split(">", 1)[0]
    source = (Path(__file__).resolve().parents[1] / "src/llm_gateway/dashboard/static/dashboard-chat.js").read_text()
    uploads = source[source.index("async function uploadDocuments"):source.index("async function loadUploads")]
    events = source[source.index("const pendingChatAttachments"):source.index("function selectSavedChatModel")]
    script = """
const assert = require("node:assert/strict");
const listeners = {}, elements = {};
const document = {body:{dataset:{messageLimit:64000}},addEventListener:(name,cb)=>listeners[name]=cb};
const $ = selector => elements[selector] ||= {addEventListener:(name,cb)=>listeners[name]=cb};
let tab = "coding", chatComposerKey = "a", chatFiles = [], allowed = true, uploads = 0, imageCount = 0;
const chatFileDrafts = new Map(), unconfirmedClaudeDrafts = new Map();
const dashboardSurface="local", mainPaneCovered=()=>false;
const hasDashboardPermission = () => allowed;
const toast = () => {}, loadUploads = async () => {}, renderPendingChatImages = () => {};
const addChatImages = async files => imageCount += files.length;
class FileReader { readAsDataURL() { this.result = "data:text/plain;base64,YQ=="; this.onload(); } }
async function api(path, file) { assert.equal(path, "transfers"); uploads++; return {id:"1", name:file.name}; }
""" + uploads + events + """
(async () => {
  const input = $("#chat-input");
  const file = {name:"plan.md",size:12825,type:"text/markdown"};
  const image = {name:"photo.png",size:10,type:"image/png"};
  let prevented = 0;
  const event = {target:{closest:s=>s!=="#coding-side-chat"}, preventDefault:()=>prevented++,
    dataTransfer:{types:["Files"],files:[file,image]}, clipboardData:{files:[]}};
  listeners.paste(event);
  assert.equal(prevented,0);
  for (const [draft,ok] of [["x".repeat(12825),true],["😀".repeat(64000),true],["x".repeat(64001),false]]) {
    input.value = draft;
    listeners.input({target:input});
    assert.equal($("#chat-length-warning").hidden,ok);
    assert.equal(input.value,draft);
  }
  listeners.dragover(event);
  assert.equal(event.dataTransfer.dropEffect,"copy");
  let pending = listeners.drop(event);
  assert(pendingChatAttachments.has("a"));
  chatComposerKey = "b"; tab = "chat";
  await pending;
  assert.equal(prevented,2);
  assert.equal(chatFiles.length,0);
  assert.equal(chatFileDrafts.get("a")[0].name,"plan.md");
  assert.equal(imageCount,1);
  assert.equal(pendingChatAttachments.size,0);
  event.dataTransfer.files = [file];
  allowed = false;
  await listeners.drop(event);
  assert.equal(uploads,1);
  allowed = true;
  await listeners.drop(event);
  assert.equal(uploads,2);
  assert.equal(chatFiles[0].name,"plan.md");
  tab = "rig";
  await listeners.drop(event);
  assert.equal(prevented,5);
  assert.equal(uploads,2);
  event.dataTransfer={types:["text/plain"],files:[]};
  listeners.drop(event);
  assert.equal(prevented,5);
})().catch(e=>{console.error(e);process.exitCode=1;});
"""
    subprocess.run(["node", "-e", script], check=True)


def test_incomplete_chat_download_retries_without_poisoning_cache():
    from pathlib import Path
    import subprocess
    js = (Path(__file__).resolve().parents[1] /
          "src/llm_gateway/dashboard/static/dashboard-chat.js").read_text(encoding="utf-8")
    helpers = js[js.index("const expandedTranscripts"):js.index("const narrowChatLayout")]
    script = """
const assert = require("node:assert/strict");
const chatSnapshots = new Map(), codexActivityCache = new Map();
let calls = 0;
async function api(path) {
  assert.match(path, /compact_images=true/);
  calls++;
  return calls === 2 ? {id:"a", messages:[{id:1}], events:[], _history_token:"h"} : {};
}
""" + helpers + """
(async()=>{
 const c = await fetchChatSnapshot("a");
 assert.equal(calls,2);
 rememberChatSnapshot(c);
 await assert.rejects(fetchChatSnapshot("a"), /download was incomplete/);
 assert.equal(calls,4);
 assert.equal(chatSnapshots.get("a").messages.length,1);
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    subprocess.run(["node", "-e", script], check=True)


def test_dashboard_lazy_selection_cache_and_expand():
    from pathlib import Path
    import subprocess
    js = (Path(__file__).resolve().parents[1] /
          "src/llm_gateway/dashboard/static/dashboard-chat.js").read_text()
    helpers = js[js.index("const expandedTranscripts"):js.index("const narrowChatLayout")]
    opening = js[js.index("async function openChat("):js.index("function appendSavedMessages(")]
    loading = js[js.index("async function loadChat()"):js.index("function clearChatCache(")]
    script = """
const assert = require("node:assert/strict");
let tab="chat", chatId="", displayedChatId="", currentChatSnapshot=null, chatOpening=0,
 chatListOpening=0, chatNoSelection=false, chatListCached=false, chatOptions=null,
 chatSavedConversations=[], chatVisibleToolRows=0, sideSnapshot=null, version=1, reads=0;
let anchorRefreshes = 0;
const bootPending = () => false, refreshChatAnchor = () => { anchorRefreshes++; };
const chatSnapshots=new Map(), selectedChats=new Map(), chatScrollPositions=new Map(), busyChats=new Set();
const $=()=>({hidden:true}), saveChatScroll=()=>{}, showChatCommandOutput=()=>{}, showChatComposer=()=>{},
 showChatModeLoading=()=>{}, connectChatActivity=()=>{}, refreshChatOptions=()=>{},
 updateCachedConversationName=()=>{}, renderSavedConversationList=()=>{}, clearChatView=()=>{},
 updateChatSwitchUI=()=>{}, chatContextStatus=()=>"", placementLabel=()=>"";
function showChatSnapshot(c){currentChatSnapshot=c; displayedChatId=c.id;}
async function api(path) {
 const summary = id => ({id, mode:"chat", updated_at:version,last_turn_state:null,anchor_state:"linked"});
 if(path==="chat/conversations?summary=true") return {conversations:["a","b"].map(summary)};
 reads++;
 if(path.includes("/delta?")) {
   assert.match(path,/after_message_id=29/);
   return {...summary("a"),messages:[{id:30}],events:[],_history_token:"a"};
 }
 return {...summary(path.split("/").pop().split("?")[0]),events:[],_history_token:"a",
   messages:Array.from({length:version===1?30:31},(_,id)=>({id}))};
}
""" + helpers + opening + loading + """
(async()=>{
 await loadChat();
 assert.equal(reads,0);
 for (const id of ["a","b","a"]) await openChat(id,true,false,"chat",true);
 assert.equal(reads,2);
 assert.equal(anchorRefreshes,3);
 assert.equal(currentChatSnapshot.messages.length,16);
 version++; await loadChat();
 assert.equal(reads,3);
 assert.equal(currentChatSnapshot.message_count,31);
 assert.equal(currentChatSnapshot.anchor_state,"linked");
 assert.equal(currentChatSnapshot.messages.length,17);
 expandedTranscripts.add("a"); await openChat("a",false,true);
 assert.equal(currentChatSnapshot.messages.length,31);
 assert.equal(transcriptQuery("a"),"");
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    subprocess.run(["node", "-e", script], check=True)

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


def test_new_turn_rejects_previous_activity_during_resume():
    from pathlib import Path
    import subprocess

    static = Path(__file__).resolve().parents[1] / "src/llm_gateway/dashboard/static"
    source = (static / "dashboard-chat.js").read_text(encoding="utf-8")
    merge = source[source.index("const codexActivityCache"):source.index("const chatDrafts")]
    script = merge + """
const assert = require("node:assert/strict");
const turn = {id:"next", created_at:"2026-12-18T16:31:11.000-07:00"};
const old = {item:{id:"prev",text:"Checking"}, received_at:"2026-12-18T23:07:42Z"};
const current = {item:{id:"cur",text:"Checking"}, received_at:"2026-12-18T23:31:11Z"};
const legacy = {item:{id:"undated"}};
assert.deepEqual(mergeCodexActivity("chat",turn,[old]), []);
assert.deepEqual(mergeCodexActivity("chat",turn,[current,legacy]), [current,legacy]);
assert.deepEqual(mergeCodexActivity("chat",turn,[old,current]), [current,legacy]);
"""
    subprocess.run(["node", "-e", script], check=True, capture_output=True, text=True)


def test_tool_visibility_follows_conversation_between_panes():
    from pathlib import Path
    import subprocess

    static = Path(__file__).resolve().parents[1] / "src/llm_gateway/dashboard/static"
    source = (static / "dashboard-chat.js").read_text(encoding="utf-8")
    controls = source[source.index("const toolVisibility"):source.index("function watchCodexEvents")]
    script = """
const assert = require("node:assert/strict");
let chatId = "a", sideId = "b", chatShowTools = true;
const elements = {}, $ = key => elements[key] ??= {
  setAttribute() {}, classList: {toggle(name, value) { this[name] = value; }}
};
""" + controls + """
syncDesktopToolVisibility();
syncDesktopToolVisibility(true);
$("#side-toggle-tools").onclick();
assert.equal($("#side-toggle-tools").textContent, "Show tools");
assert.equal($("#side-messages").classList["hide-tools"], true);
assert.equal($("#chat-messages").classList["hide-tools"], false);
[chatId, sideId] = [sideId, chatId];
syncDesktopToolVisibility();
syncDesktopToolVisibility(true);
assert.equal($("#chat-messages").classList["hide-tools"], true);
assert.equal($("#side-messages").classList["hide-tools"], false);
assert.equal($("#side-toggle-tools").textContent, "Hide tools");
"""
    subprocess.run(["node", "-e", script], check=True, capture_output=True, text=True)


def test_coding_dividers_use_visible_widths_and_available_space():
    from pathlib import Path
    import subprocess

    static = Path(__file__).resolve().parents[1] / "src/llm_gateway/dashboard/static"
    source = (static / "dashboard-chat.js").read_text(encoding="utf-8")
    limits = source[source.index("const paneMinimum"):source.index("const paneSplitters")]
    resize = source[source.index("function resizeCodingPanes"):source.index("const paneObserver")]
    script = limits + resize + """
const assert = require("node:assert/strict");
const wide = {left:260, middle:440, budget:2024};
assert.deepEqual(resizeCodingPanes(wide, "middle", 800), {left:260, middle:1240});
assert.deepEqual(resizeCodingPanes(wide, "left", 600), {left:860, middle:440});
const compressed = {left:297, middle:377, budget:674};
assert.deepEqual(resizeCodingPanes(compressed, "middle", -80), {left:297, middle:297});
assert.deepEqual(resizeCodingPanes(compressed, "left", 800), {left:414, middle:260});
assert.deepEqual(resizeCodingPanes(compressed, "left", -800), {left:180, middle:377});
const collapsed = {left:0, middle:800, budget:2028};
assert.deepEqual(resizeCodingPanes(collapsed, "middle", 1500), {middle:2028});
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
const leftChats = new Set(), sidePending = new Map(), pendingChatAttachments = new Set(), sideSettingsSaving = new Set();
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
const chatId = "a", tab = "coding", currentChatSnapshot = {model:"Codex"};
let codingChatId = "", codingTreeRoot = "", codingExplorerRoot = "workspace";
const hasDashboardPermission = () => true, loadExplorerRoots = async () => {}, restoreCodingFiles = async () => {};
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


def test_explorer_copies_native_absolute_paths():
    import subprocess
    from pathlib import Path
    path = Path(__file__).resolve().parents[1] / "src/llm_gateway/dashboard/static/dashboard-chat.js"
    code = path.read_text(encoding="utf-8")
    helper = code[code.index("function explorerAbsolutePath"):code.index("async function copyExplorerPath")]
    assertions = r"""
const assert = require("node:assert/strict");
assert.equal(explorerAbsolutePath("C:\\Users\\Example\\Desktop\\global map-main", "county-map/docs/index.md"),
             "C:\\Users\\Example\\Desktop\\global map-main\\county-map\\docs\\index.md");
assert.equal(explorerAbsolutePath("/home/example/repo", "county-map-data"), "/home/example/repo/county-map-data");
assert.equal(explorerAbsolutePath("D:\\", "."), "D:\\");
"""
    subprocess.run(["node","-e",helper+assertions],check=True,capture_output=True,text=True)


def test_codex_delivery_only_switches_on_local_turn_boundaries():
    import subprocess
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1] / "src/llm_gateway/dashboard/static/dashboard-chat.js").read_text(encoding="utf8")
    helper = js[js.index("async function deliverCodexAtNextBoundary"):js.index("function scrollChatToEnd")]
    subprocess.run(["node", "-e", helper + """
const assert = require("node:assert/strict");
const chatSnapshots = new Map();
let calls = [], conflict;
async function api(path) {
  calls.push(path);
  if (calls.length === 1) throw Object.assign(new Error(conflict), {status: 409});
  return {accepted:true};
}
(async () => {
  for (conflict of ["Could not confirm the handoff with the linked Gateway.", "The linked Gateway is running a turn", "conversation changed"]) {
    calls = [];
    await assert.rejects(deliverCodexAtNextBoundary("id", {}, false), e => e.message === conflict);
    assert.equal(calls.length, 1);
  }
  calls = []; conflict = "This Codex conversation already has a running turn";
  assert.equal((await deliverCodexAtNextBoundary("id", {}, false)).delivery, "steer");
  calls = []; conflict = "This Codex conversation no longer has a running turn";
  assert.equal((await deliverCodexAtNextBoundary("id", {}, true)).delivery, "turn");
})().catch(e => {console.error(e); process.exit(1)});
"""], check=True)


def test_dashboard_themes_and_fallback(monkeypatch):
    from llm_gateway.dashboard.routes import STATIC, dashboard_html

    for theme in ("pink", "black"):
        monkeypatch.setenv("GATEWAY_DASHBOARD_THEME", theme.title())
        for surface in ("local", "remote"):
            assert f'data-dashboard-theme="{theme}"' in dashboard_html(surface=surface)
        assert f':root[data-dashboard-theme="{theme}"]' in (STATIC / "dashboard.css").read_text(encoding="utf-8")
    monkeypatch.setenv("GATEWAY_DASHBOARD_THEME", "unknown")
    assert 'data-dashboard-theme="blue"' in dashboard_html()

def test_settings_sign_in_actions_serialize_delayed_clicks():
    import shutil
    import subprocess
    from llm_gateway.dashboard.routes import STATIC

    if not shutil.which("node"):
        pytest.skip("Node required for dashboard JavaScript")
    source = (STATIC / "dashboard-core.js").read_text(encoding="utf-8")
    helper = source[source.index("async function signInAction"):source.index('$("#cloud-claude-code-login").onclick')]
    subprocess.run(["node", "-e", helper + """
const assert = require("node:assert/strict");
(async () => {
  const button = {textContent: "Connect", disabled: false}, status = {};
  let calls = 0, finish;
  const start = () => signInAction(button, "Starting", status, () => {
    calls++;
    return new Promise(resolve => { finish = resolve; });
  });
  const pending = start();
  await start();
  assert.equal(calls, 1);
  assert.equal(button.textContent, "Starting");
  assert.equal(button.disabled, true);
  finish();
  await pending;
  assert.equal(button.textContent, "Connect");
  assert.equal(button.disabled, false);
  await signInAction(button, "Starting", status, async () => { throw Error("offline"); });
  assert.match(status.textContent, /offline/);
  assert.equal(button.disabled, false);
})().catch(error => { console.error(error); process.exit(1); });
"""], check=True)


def test_chat_handoff_reopens_stream_and_reads_without_reposting():
    import subprocess
    from pathlib import Path

    js = (Path(__file__).resolve().parents[1] / "src/llm_gateway/dashboard/static/dashboard-chat.js").read_text(encoding="utf8")
    recovery = js[js.index("function recoverChat("):js.index("let codingChatId =")]
    delivery = js[js.index("async function deliverCodexAtNextBoundary"):js.index("function scrollChatToEnd")]
    subprocess.run(["node", "-e", r"""
const assert = require("node:assert/strict");
const listeners = {}, timers = new Map(), streams = [], reads = [], displayed = [];
const window = {addEventListener(name, fn) {listeners[name] = fn;}};
const document = {...window, hidden:false};
const navigator = {onLine:true, connection:window};
const setInterval = () => {}, clearTimeout = id => timers.delete(id);
const setTimeout = fn => {timers.set(fn, fn); return fn};
function tick() {for (const fn of [...timers.keys()]) {timers.delete(fn); fn();}}
let chatId="A", chatOpening=1, tab="coding", chatBoundModel="Codex", sideId="B";
let currentChatSnapshot={id:"A",thread_id:"thread",last_turn:{id:"old"}};
const chatSnapshots = new Map([["A",currentChatSnapshot]]);
const busyChats=new Set(), localTurnRefreshes=new Map(), lightweight=true;
let agentRefresh={}, sideRequest={}, sideRefreshAt=1, sides=0, posts=0;
const bootPending=()=>false, isCodexChoice=()=>true, watchCodexEvents=id=>streams.push(id);
const refreshCodexApprovals=()=>{}, refreshSideChat=()=>sides++;
const fetchChatSnapshot=id=>new Promise(resolve=>reads.push(resolve));
const chatSnapshotChanged=()=>true, rememberChatSnapshot=()=>{}, showChatSnapshot=c=>displayed.push(c);
async function api(path,body,timeout) { posts++; assert.equal(timeout,30000); throw new TypeError("Failed to fetch"); }
""" + recovery + delivery + r"""
(async()=>{
  listeners.change(); listeners.focus(); listeners.online();
  assert.equal(timers.size,1);
  tick();
  assert.deepEqual(streams,["","A"]);
  assert.equal(sides,1);
  assert.equal(sideRequest,null);
  listeners.change(); tick();
  reads[1]({mode:"coding",id:"A",answer:"new"});
  reads[0]({mode:"coding",id:"A",answer:"stale"});
  await Promise.resolve();
  assert.deepEqual(displayed.map(x=>x.answer),["new"]);
  listeners.focus(); tick(); chatOpening++;
  reads[2]({mode:"coding",id:"A",answer:"previous tab"});
  await Promise.resolve();
  assert.equal(displayed.length,1);
  await assert.rejects(deliverCodexAtNextBoundary("A",{message:"one"},false),
    e=>e.unconfirmed && e.previousId==="old");
  tick();
  assert.equal(posts,1);
  assert.equal(reads.length,4);
  document.hidden=true; listeners.visibilitychange(); tick();
  assert.equal(reads.length,4);
})().catch(e=>{console.error(e);process.exit(1)});
"""], check=True)
