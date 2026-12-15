"""The remote front door reuses the dashboard UI without inheriting LAN authority."""

import json

import httpx
from fastapi.testclient import TestClient

from llm_gateway.dashboard import dashboard_mcp_servers
from llm_gateway.mobile_dashboard import create_app, operation


def remote_env(monkeypatch, permissions=None):
    monkeypatch.setenv("MOBILE_TAILSCALE_USER", "operator@example.invalid")
    monkeypatch.setenv("MOBILE_TAILSCALE_HOST", "pi.example.ts.net")
    monkeypatch.setenv("MOBILE_PROXY_TOKEN", "a" * 48)
    if permissions is None:
        monkeypatch.delenv("MOBILE_PERMISSIONS", raising=False)
    else:
        monkeypatch.setenv("MOBILE_PERMISSIONS", permissions)
    identity = {"host": "pi.example.ts.net", "tailscale-user-login": "operator@example.invalid"}
    post = {**identity, "origin": "https://pi.example.ts.net", "sec-fetch-site": "same-origin"}
    return identity, post


def test_mobile_identity_and_permissions_are_checked_before_forwarding(monkeypatch):
    calls = []

    def upstream(request):
        calls.append((request.method, request.url.path,
                      request.headers.get("x-mobile-proxy-token")))
        return httpx.Response(200, json={"ok": True})

    identity, post = remote_env(monkeypatch)
    cid = "b" * 32
    with TestClient(create_app(httpx.MockTransport(upstream))) as client:
        assert client.get("/mobile/api/chat/conversations",
                          headers={"host": "pi.example.ts.net"}).status_code == 403
        assert client.get("/mobile/api/chat/conversations", headers={**identity,
            "tailscale-user-login": "unapproved@example.invalid"}).status_code == 403
        assert client.get("/mobile/api/chat/conversations", headers=identity).status_code == 200
        assert client.get("/dashboard/api/chat/conversations", headers=identity).status_code == 404
        assert client.get("/mobile/api/rig/kill", headers=identity).status_code == 404
        assert client.get(f"/mobile/api/chat/conversations/{cid}/agent/events",
                          headers=identity).status_code == 200
        assert client.post("/mobile/api/rig/kill", headers=post,
                           json={"gpu_ids": [0]}).status_code == 403
        assert client.post(f"/mobile/api/chat/conversations/{cid}/turn",
                           headers={**post, "origin": "https://evil.invalid"}, json={}).status_code == 403
        assert client.post(f"/mobile/api/chat/conversations/{cid}/turn", headers=post,
                           json={"model": "Codex", "message": "Continue"}).status_code == 200
        assert client.get(f"/mobile/api/chat/conversations/{cid}/../rig",
                          headers=identity).status_code == 404
    assert calls == [
        ("GET", "/dashboard/api/chat/conversations", "a" * 48),
        ("GET", f"/dashboard/api/chat/conversations/{cid}/agent/events", "a" * 48),
        ("POST", f"/dashboard/api/chat/conversations/{cid}/turn", "a" * 48),
    ]


def test_remote_front_door_serves_the_shared_responsive_dashboard(monkeypatch):
    identity, _post = remote_env(monkeypatch, "observe,continue,workspace-read")
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={}))
    with TestClient(create_app(transport)) as client:
        page = client.get("/mobile/chat", headers=identity)
        assert page.status_code == 200
        assert "Rig dashboard" in page.text
        assert 'data-surface="remote"' in page.text
        assert 'data-api-base="/mobile/api"' in page.text
        assert 'data-page-base="/mobile"' in page.text
        assert 'data-permissions="continue,observe,workspace-read"' in page.text
        assert 'initial-scale=0.67' in page.text and 'user-scalable=yes' in page.text
        assert "/mobile/assets/dashboard-core.js" in page.text
        assert "/dashboard/assets/" not in page.text
        assert "script-src 'self'" in page.headers["content-security-policy"]
        assert "style-src 'self' 'unsafe-inline'" in page.headers["content-security-policy"]
        asset = client.get("/mobile/assets/dashboard-core.js", headers=identity)
        assert asset.status_code == 200
        assert "dashboardApiBase" in asset.text and "hasDashboardPermission" in asset.text
        assert asset.headers["cache-control"] == "private, max-age=31536000, immutable"
        css = client.get("/mobile/assets/dashboard.css", headers=identity)
        app = client.get("/mobile/assets/dashboard-app.js", headers=identity)
        chat = client.get("/mobile/assets/dashboard-chat.js", headers=identity)
        assert "@media (max-width: 700px)" in css.text
        assert ".mobile-sidebar-open" in css.text and "env(safe-area-inset-bottom)" in css.text
        assert "--mobile-inline-bound: 100%" in css.text and "overflow-x: clip" in css.text
        assert ".mobile-coding-nav" in css.text and ".mobile-coding-file-open" in css.text
        assert "mobile-coding-files #coding-chat-host" in css.text
        assert "body.coding-active" in css.text and "overscroll-behavior: contain" in css.text
        assert "setMobileChatSidebar(!chatId)" in app.text
        assert 'classList.toggle("coding-active", name === "coding")' in app.text
        assert 'setMobileCodingView(chatId ? "chat" : "setup")' in app.text
        assert 'data-mobile-coding-view="setup"' in page.text
        assert '.mobile-coding-setup .coding-sidebar-panel' in css.text
        assert "narrowChatLayout" in chat.text and "setMobileChatSidebar(false)" in chat.text
        assert "setMobileCodingFileOpen(true)" in chat.text
        assert 'savedToolVisibility === null ? !window.matchMedia("(max-width: 700px)").matches' in chat.text
        assert client.get("/mobile/assets/mobile.html", headers=identity).status_code == 404
        assert client.get("/mobile/not-a-view", headers=identity).status_code == 404
        capabilities = client.get("/mobile/api/capabilities", headers=identity).json()
        assert capabilities["surface"] == "remote"
        assert capabilities["permissions"] == ["continue", "observe", "workspace-read"]


def test_mobile_tool_catalog_does_not_inherit_local_controls(monkeypatch):
    monkeypatch.delenv("MOBILE_TOOL_SERVERS", raising=False)
    assert "local_control" not in dashboard_mcp_servers.surface_servers("chat", "mobile")
    assert "private_control" not in dashboard_mcp_servers.surface_servers("chat", "mobile")
    assert "local_agents" not in dashboard_mcp_servers.surface_servers("chat", "mobile")
    assert "local_agents" in dashboard_mcp_servers.surface_servers("chat", "local")


def test_mobile_streamed_turn_reaches_gateway_as_stream(monkeypatch):
    seen = []

    def upstream(request):
        seen.append((request.url.path, request.headers.get("x-mobile-proxy-token"), request.read()))
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
                              content=b'data: {"type":"done"}\n\n')

    _identity, post = remote_env(monkeypatch)
    cid = "b" * 32
    with TestClient(create_app(httpx.MockTransport(upstream))) as client:
        response = client.post(f"/mobile/api/chat/conversations/{cid}/turn", headers=post,
                               json={"model": "Local", "message": "continue", "stream": True})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.text == 'data: {"type":"done"}\n\n'
    assert seen[0][0] == f"/dashboard/api/chat/conversations/{cid}/turn"
    assert seen[0][1] == "a" * 48
    assert b'"stream":true' in seen[0][2]


def test_mobile_creation_forwards_explicit_chat_and_coding_modes(monkeypatch):
    seen = []

    def upstream(request):
        body = request.read()
        seen.append((request.url.path, body))
        payload = json.loads(body)
        return httpx.Response(201, json={"id": "b" * 32, "mode": payload["mode"]})

    _identity, post = remote_env(monkeypatch)
    with TestClient(create_app(httpx.MockTransport(upstream))) as client:
        chat = client.post("/mobile/api/chat/conversations", headers=post,
                           json={"model": "Codex", "mode": "chat"})
        coding = client.post("/mobile/api/chat/conversations", headers=post,
                             json={"model": "Codex", "mode": "coding", "cwd": "/repo"})
    assert chat.status_code == coding.status_code == 201
    assert chat.json()["mode"] == "chat" and coding.json()["mode"] == "coding"
    assert [path for path, _body in seen] == ["/dashboard/api/chat/conversations"] * 2


def test_shared_dashboard_routes_keep_remote_permissions_exact():
    transfer_id = "a" * 32
    cid = "b" * 32
    assert operation("GET", "/mobile/api/benchmarks") == (
        "observe", "/dashboard/api/benchmarks")
    assert operation("GET", "/mobile/api/chat/codex/account") == (
        "workspace-read", "/dashboard/api/chat/codex/account")
    assert operation("POST", "/mobile/api/chat/conversations") == (
        "create", "/dashboard/api/chat/conversations")
    assert operation("GET", f"/mobile/api/chat/conversations/{cid}/workspace/file") == (
        "workspace-read", f"/dashboard/api/chat/conversations/{cid}/workspace/file")
    assert operation("POST", f"/mobile/api/chat/conversations/{cid}/workspace/file") == (
        "workspace-write", f"/dashboard/api/chat/conversations/{cid}/workspace/file")
    assert operation("POST", "/mobile/api/transfers") == (
        "transfer-write", "/dashboard/api/transfers")
    assert operation("GET", "/mobile/api/transfers/" + transfer_id) == (
        "transfer-read", "/dashboard/api/transfers/" + transfer_id)
    assert operation("DELETE", "/mobile/api/transfers/" + transfer_id) is None
    assert operation("DELETE", f"/mobile/api/chat/conversations/{cid}") is None
