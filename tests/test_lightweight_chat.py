from fastapi import FastAPI
from fastapi.testclient import TestClient

from llm_gateway.dashboard.chat import router
from llm_gateway.dashboard.cloud_settings import CloudSettings


def test_unused_isolated_profile_waits_for_login(tmp_path, monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock
    from llm_gateway.dashboard.codex_bridge import CodexBridge

    home = tmp_path / "codex-api"
    bridge = CodexBridge(auth_home=home)
    call = AsyncMock(return_value={"account": {"type": "apiKey"}})
    monkeypatch.setattr(bridge, "_call", call)
    assert not asyncio.run(bridge.account())["connected"]
    call.assert_not_awaited()
    home.mkdir()
    assert asyncio.run(bridge.account())["connected"]
    call.assert_awaited_once()


def test_file_profile_defers_probes_but_allows_login(tmp_path, monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock
    from llm_gateway.dashboard.codex_bridge import CodexBridge

    monkeypatch.setenv("GATEWAY_CODEX_API_FILE_AUTH", "1")
    bridge = CodexBridge(auth_home=tmp_path)
    call = AsyncMock(return_value={"account": {"type": "apiKey"}})
    monkeypatch.setattr(bridge, "_call", call)
    assert not asyncio.run(bridge.account())["connected"]
    assert asyncio.run(bridge.models()) == []
    call.assert_not_awaited()

    async def login(method, params):
        if method == "account/login/start":
            bridge.process = object()
            return {}
        return {"account": {"type": "apiKey"}}

    call.side_effect = login
    assert asyncio.run(bridge.login_api_key("test"))["connected"]
    assert [c.args[0] for c in call.await_args_list] == ["account/login/start", "account/read"]
    (tmp_path / "auth.json").touch()
    restarted = CodexBridge(auth_home=tmp_path)
    monkeypatch.setattr(restarted, "_call", call)
    assert asyncio.run(restarted.account())["connected"]


class Account:
    def __init__(self, connected=False):
        self.reads = 0
        self.connected = connected

    async def account(self):
        self.reads += 1
        return {"connected": self.connected}


def test_local_polls_skip_cloud_bridges_and_shared_bridge_reads_once(tmp_path, monkeypatch):
    monkeypatch.setenv("CHAT_DATA_ROOT", str(tmp_path / "chat"))
    codex, claude = Account(), Account(True)
    app = FastAPI()
    app.include_router(router(None, None, None, codex, claude_code=claude,
                              cloud_settings=CloudSettings(tmp_path / "cloud")))
    base = "/dashboard/api/chat"
    with TestClient(app) as client:
        local = client.get(base + "/options?include_providers=false").json()
        assert local["models"] == []
        assert "cloud_models" not in local
        assert codex.reads == claude.reads == 0

        full = client.get(base + "/options").json()
        assert full["claude_code_available"] is True
        assert full["codex_api_available"] is full["codex_subscription_available"] is False
        assert codex.reads == claude.reads == 1

        codex.connected, claude.connected = True, False
        updated = client.get(base + "/providers").json()
        assert updated["codex_api_available"] is updated["codex_subscription_available"] is True
        assert updated["claude_code_available"] is False
        assert codex.reads == claude.reads == 2


def test_cloud_only_refresh_skips_rig_and_ignores_pre_login_response():
    from pathlib import Path
    import subprocess

    js = (Path(__file__).parents[1] / "src/llm_gateway/dashboard/static/dashboard-chat.js").read_text(encoding="utf-8")
    refresh = js[js.index("function refreshChatOptions()"):js.index("async function loadChat()")]
    script = """
const assert = require("node:assert/strict");
const rigConfigured = false, tab = "chat", pending = [], calls = [];
let chatProvidersRequest = null, chatProvidersAt = 0, chatProviders = null, chatOptions = null;
function api(path) {
  calls.push(path);
  return new Promise(resolve => pending.push(resolve));
}
function applyChatOptions() {}
""" + refresh + """
(async () => {
  refreshChatOptions();
  refreshChatOptions();
  const beforeLogin = chatProvidersRequest;
  assert.deepEqual(calls, ["chat/providers"]);
  refreshChatProvidersAfterAuth();
  pending[1]({codex_subscription_available: true});
  await chatProvidersRequest;
  pending[0]({codex_subscription_available: false});
  await beforeLogin;
  refreshChatOptions();
  assert.deepEqual(calls, ["chat/providers", "chat/providers"]);
  assert.equal(chatOptions.codex_subscription_available, true);
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    subprocess.run(["node", "-e", script], check=True)


def test_claude_file_only_probe(tmp_path, monkeypatch):
    import asyncio
    from pathlib import Path
    from unittest.mock import AsyncMock
    from llm_gateway.dashboard.claude_code import ClaudeCodeBridge

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    for name in ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
                 "CLAUDE_CONFIG_DIR", "CLAUDE_SECURESTORAGE_CONFIG_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GATEWAY_CLAUDE_FILE_AUTH", "1")
    bridge = ClaudeCodeBridge()
    run = AsyncMock(return_value=(0, '{"loggedIn":true}', ''))
    monkeypatch.setattr(bridge, "_run", run)
    assert not asyncio.run(bridge._account())["connected"]
    run.assert_not_awaited()
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / ".credentials.json").touch()
    assert asyncio.run(bridge._account())["connected"]
    run.assert_awaited_once()
