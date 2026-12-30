"""The remote front door gives an approved Tailscale device operator authority."""

import json

import httpx
from fastapi.testclient import TestClient

from llm_gateway.dashboard import dashboard_mcp_servers
from llm_gateway.mobile_dashboard import create_app, mobile_permissions, operation


def remote_env(monkeypatch, permissions=None):
    for name in ("REMOTE_ALLOWED_USER", "REMOTE_ALLOWED_HOST", "REMOTE_IDENTITY_HEADER",
                 "REMOTE_PROXY_TOKEN", "REMOTE_PERMISSIONS", "REMOTE_TOOL_SERVERS"):
        monkeypatch.delenv(name, raising=False)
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


def test_transport_neutral_trusted_proxy_settings(monkeypatch):
    monkeypatch.setenv("REMOTE_ALLOWED_USER", "operator")
    monkeypatch.setenv("REMOTE_ALLOWED_HOST", "gateway.private.example")
    monkeypatch.setenv("REMOTE_IDENTITY_HEADER", "X-Authenticated-User")
    monkeypatch.setenv("REMOTE_PROXY_TOKEN", "r" * 48)
    seen = []
    def upstream(request):
        seen.append((request.url.path, request.headers.get("x-remote-proxy-token")))
        return httpx.Response(200, json={"ok": True})
    headers = {"host": "gateway.private.example", "x-authenticated-user": "operator"}
    with TestClient(create_app(httpx.MockTransport(upstream))) as client:
        assert client.get("/mobile/api/rig", headers=headers).status_code == 200
        assert client.get("/mobile/api/rig", headers={
            **headers, "x-authenticated-user": "someone-else"}).status_code == 403
    assert seen == [("/dashboard/api/rig", "r" * 48)]


def test_recipient_pairing_and_heartbeat_use_separate_device_credential(monkeypatch):
    seen = []

    def upstream(request):
        seen.append((request.url.path,
                     request.headers.get("x-gateway-recipient-credential"),
                     request.headers.get("x-remote-proxy-token")))
        return httpx.Response(200, json={"ok": True})

    _identity, post = remote_env(monkeypatch, "device-connect,settings")
    instance = "gateway_" + "a" * 32
    with TestClient(create_app(httpx.MockTransport(upstream))) as client:
        enrolled = client.post("/mobile/api/recipients/enroll", headers=post, json={})
        assert enrolled.status_code == 200
        heartbeat = client.post(
            f"/mobile/api/recipients/{instance}/heartbeat",
            headers={**post, "X-Gateway-Recipient-Credential": "d" * 48}, json={})
        assert heartbeat.status_code == 200
        invitation = client.post(
            "/mobile/api/manager/recipients/invitations", headers=post, json={})
        assert invitation.status_code == 200
    assert seen == [
        ("/v1/recipients/enroll", None, "a" * 48),
        (f"/v1/recipients/{instance}/heartbeat", "d" * 48, "a" * 48),
        ("/v1/manager/recipients/invitations", None, "a" * 48),
    ]


def test_transport_neutral_identity_header_rejects_security_headers(monkeypatch):
    monkeypatch.setenv("REMOTE_ALLOWED_USER", "operator")
    monkeypatch.setenv("REMOTE_ALLOWED_HOST", "gateway.private.example")
    monkeypatch.setenv("REMOTE_IDENTITY_HEADER", "Authorization")
    monkeypatch.setenv("REMOTE_PROXY_TOKEN", "r" * 48)
    with TestClient(create_app(httpx.MockTransport(lambda _request: httpx.Response(500)))) as client:
        response = client.get("/mobile/api/rig", headers={
            "host": "gateway.private.example", "authorization": "operator"})
    assert response.status_code == 503


def test_mobile_identity_and_permissions_are_checked_before_forwarding(monkeypatch):
    calls = []

    def upstream(request):
        calls.append((request.method, request.url.path,
                      request.headers.get("x-mobile-proxy-token")))
        return httpx.Response(200, json={"ok": True})

    identity, post = remote_env(monkeypatch, "observe,continue")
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
        assert "__DASHBOARD_TITLE__" not in page.text
        assert "<title>" in page.text and "<h1>" in page.text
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
        assert "mobile-coding-file-open #coding-chat-host" in css.text
        assert page.text.index('data-mobile-coding-view="setup"') < page.text.index('data-mobile-coding-view="chat"')
        assert 'id="coding-drawer-close"' in page.text and 'id="coding-drawer-shade"' in page.text
        assert 'dismissCodingDrawer()' in chat.text
        assert "body.coding-active" in css.text and "overscroll-behavior: contain" in css.text
        assert "setMobileChatSidebar(!chatId)" in app.text
        assert 'classList.toggle("coding-active", name === "coding")' in app.text
        assert 'setMobileCodingView(chatId ? "chat" : "setup")' in app.text
        assert 'data-mobile-coding-view="setup"' in page.text
        assert '.mobile-coding-setup .coding-sidebar-panel' in css.text
        assert "narrowChatLayout" in chat.text and "setMobileChatSidebar(false)" in chat.text
        assert "setMobileCodingFileOpen(true)" in chat.text
        assert '$("#coding-setup-ready").before(strip)' in chat.text
        assert '#tab-coding > #chat-tabs' in css.text
        assert 'id="chat-attach"' in page.text and 'id="chat-attach-file"' in page.text
        assert 'id="chat-attachment-help" class="sr-only"' in page.text
        assert '#chat-form .chat-icon-button svg' in css.text
        assert 'savedToolVisibility === null ? !window.matchMedia("(max-width: 700px)").matches' in chat.text
        assert client.get("/mobile/assets/mobile.html", headers=identity).status_code == 404
        assert client.get("/mobile/not-a-view", headers=identity).status_code == 404
        capabilities = client.get("/mobile/api/capabilities", headers=identity).json()
        assert capabilities["surface"] == "remote"
        assert capabilities["permissions"] == ["continue", "observe", "workspace-read"]


def test_trusted_operator_defaults_and_delete_forwarding(monkeypatch):
    identity, mutation = remote_env(monkeypatch)
    expected = {"rig-control", "model-control", "agent-command", "settings",
                "workspace-write", "transfer-delete", "conversation-delete"}
    assert expected <= mobile_permissions()
    seen = []
    def upstream(request):
        seen.append((request.method, request.url.path))
        return httpx.Response(204)
    transfer_id = "a" * 32
    cid = "b" * 32
    with TestClient(create_app(httpx.MockTransport(upstream))) as client:
        assert client.request("DELETE", "/mobile/api/transfers/" + transfer_id,
                              headers=mutation, json={}).status_code == 204
        assert client.request("DELETE", "/mobile/api/chat/conversations/" + cid,
                              headers=mutation, json={}).status_code == 204
        assert client.request("DELETE", "/mobile/api/transfers/" + transfer_id,
                              headers={**identity, "origin": "https://evil.invalid"},
                              json={}).status_code == 403
    assert seen == [
        ("DELETE", "/dashboard/api/transfers/" + transfer_id),
        ("DELETE", "/dashboard/api/chat/conversations/" + cid),
    ]


def test_mobile_tool_catalog_defaults_to_trusted_operator_tools(monkeypatch):
    monkeypatch.delenv("MOBILE_TOOL_SERVERS", raising=False)
    assert "local_agents" in dashboard_mcp_servers.surface_servers("chat", "mobile")
    assert "rig_search" in dashboard_mcp_servers.surface_servers("chat", "mobile")
    assert "workspace_git" in dashboard_mcp_servers.surface_servers("coding", "mobile")
    assert dashboard_mcp_servers.surface_control_servers("mobile", "local") == {"local_control"}
    assert dashboard_mcp_servers.surface_control_servers("mobile", "full") == {
        "local_control", "private_control"}
    assert "local_agents" in dashboard_mcp_servers.surface_servers("chat", "local")


def test_mobile_tool_catalog_can_still_be_reduced_per_deployment(monkeypatch):
    monkeypatch.setenv("MOBILE_TOOL_SERVERS", "rig_info,workspace_read")
    assert dashboard_mcp_servers.surface_servers("chat", "mobile") == {"rig_info"}
    assert dashboard_mcp_servers.surface_servers("coding", "mobile") == {
        "rig_info", "workspace_read"}
    assert not dashboard_mcp_servers.surface_control_servers("mobile", "full")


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
    assert operation("GET", "/mobile/api/fleet") == ("observe", "/dashboard/api/fleet")
    assert operation("GET", "/mobile/api/chat/codex/status") == (
        "observe", "/dashboard/api/chat/codex/status")
    assert operation("POST", "/mobile/api/chat/codex/status") is None
    assert operation("GET", "/mobile/api/chat/claude/status") == (
        "observe", "/dashboard/api/chat/claude/status")
    assert operation("POST", "/mobile/api/chat/claude/status") is None
    assert operation("GET", "/mobile/api/chat/providers") == (
        "observe", "/dashboard/api/chat/providers")
    assert operation("POST", "/mobile/api/fleet/swarms") == ("rig-control", "/dashboard/api/fleet/swarms")
    assert operation("POST", "/mobile/api/models/activate") is None
    assert operation("GET", "/mobile/api/chat/codex/account") == (
        "workspace-read", "/dashboard/api/chat/codex/account")
    assert operation("POST", "/mobile/api/chat/conversations") == (
        "create", "/dashboard/api/chat/conversations")
    assert operation("GET", f"/mobile/api/chat/conversations/{cid}/workspace/file") == (
        "workspace-read", f"/dashboard/api/chat/conversations/{cid}/workspace/file")
    assert operation("POST", f"/mobile/api/chat/conversations/{cid}/workspace/file") == (
        "workspace-write", f"/dashboard/api/chat/conversations/{cid}/workspace/file")
    assert operation("POST", "/mobile/api/transfers") == (
        "transfer-write", "/dashboard/api/transfers/remote")
    assert operation("GET", "/mobile/api/transfers/" + transfer_id) == (
        "transfer-read", "/dashboard/api/transfers/" + transfer_id)
    assert operation("DELETE", "/mobile/api/transfers/" + transfer_id) == (
        "transfer-delete", "/dashboard/api/transfers/" + transfer_id)
    assert operation("POST", f"/mobile/api/chat/conversations/{cid}/display-name") == (
        "continue", f"/dashboard/api/chat/conversations/{cid}/display-name")
    assert operation("DELETE", f"/mobile/api/chat/conversations/{cid}") == (
        "conversation-delete", f"/dashboard/api/chat/conversations/{cid}")
    assert operation("POST", f"/mobile/api/chat/conversations/{cid}/local/access") == (
        "settings", f"/dashboard/api/chat/conversations/{cid}/local/access")
    assert operation("POST", f"/mobile/api/chat/conversations/{cid}/codex/model-effort") == (
        "model-control", f"/dashboard/api/chat/conversations/{cid}/codex/model-effort")
    assert operation("POST", f"/mobile/api/chat/conversations/{cid}/codex/settings") == (
        "settings", f"/dashboard/api/chat/conversations/{cid}/codex/settings")
    assert operation("GET", "/mobile/api/manager/local-agent-capabilities") == (
        "observe", "/v1/manager/local-agent-capabilities")
    assert operation("POST", "/mobile/api/manager/agent-routes/release") == (
        "model-control", "/v1/manager/agent-routes/release")


def test_remote_chat_uploads_use_sanitized_transfer_ids(tmp_path, monkeypatch):
    import base64
    import io
    import time

    from fastapi import FastAPI
    from fastapi.responses import JSONResponse
    from PIL import Image

    from llm_gateway.dashboard import chat, transfers
    from llm_gateway.orchestration_client import ManagerError

    identity, post = remote_env(monkeypatch, "observe,continue,transfer-write")
    monkeypatch.setenv("CHAT_DATA_ROOT", str(tmp_path / "chat"))
    monkeypatch.setenv("DASHBOARD_TRANSFER_ROOT", str(tmp_path / "inbox"))
    cid = chat.ChatStore(tmp_path / "chat").create("Codex", "codex", str(tmp_path))["id"]
    received = []

    class Bridge:
        def research_workspace(self):
            return tmp_path

        async def turn(self, thread, prompt, cwd, on_thread, **kwargs):
            received.append({**kwargs, "prompt": prompt})
            await on_thread("thread")
            return "thread", "Image received"

        def status(self, thread):
            return {"events": []}

    backend = FastAPI()

    @backend.middleware("http")
    async def identify(request, call_next):
        assert request.headers["x-mobile-proxy-token"] == "a" * 48
        request.state.surface = "mobile"
        return await call_next(request)

    backend.add_exception_handler(ManagerError,
        lambda request, exc: JSONResponse({"error": str(exc)}, status_code=exc.status))
    backend.include_router(transfers.router)
    backend.include_router(chat.router(None, None, None, Bridge()))
    path = f"/mobile/api/chat/conversations/{cid}"
    source = io.BytesIO()
    # Exercise the old 5 MiB boundary even after the sanitizer strips padding.
    import random
    pixels = random.Random(42).randbytes(2048 * 1024 * 3)
    Image.frombytes("RGB", (2048, 1024), pixels).save(source, format="PNG")
    image = {"name": "screen.png", "data_url": "data:image/png;base64," +
             base64.b64encode((source.getvalue() + b"trailing data").ljust(8 * 1024 * 1024, b"x")).decode()}
    with TestClient(create_app(httpx.ASGITransport(app=backend))) as phone:
        assert phone.get("/mobile/api/transfers", headers=identity).status_code == 403
        upload = phone.post("/mobile/api/transfers", headers=post, json=image)
        assert upload.status_code == 200
        assert "path" not in upload.json()
        document = {"name": "note.md", "data_url": "data:text/plain;base64," +
                    base64.b64encode("clean\u200b note".encode()).decode()}
        note = phone.post("/mobile/api/transfers", headers=post, json=document)
        assert note.json()["name"] == "note.txt"
        source = phone.post("/mobile/api/transfers", headers=post, json={
            "name": "sample.py", "data_url": "data:text/plain;base64," +
            base64.b64encode(b"print('hello')").decode()})
        assert source.json()["name"] == "sample-py.txt"
        refused = phone.post("/mobile/api/transfers", headers=post, json={**document, "name": "script.ps1"})
        assert refused.status_code == 400
        body = {"model": "Codex", "message": "Check this", "compact_response": True}
        assert phone.post(path + "/turn", headers=post, json={**body, "images": [image]}).status_code == 400
        result = phone.post(path + "/turn", headers=post, json={
            **body, "image_transfers": [upload.json()["id"]],
            "transfers": [note.json()["id"], source.json()["id"]]})
        assert result.status_code == 200
        assert result.json()["conversation"] == {"id": cid}
        deadline = time.monotonic() + 4
        while True:
            update = phone.get(path + "/delta", headers=identity).json()
            if update["last_turn"]["state"] != "running":
                break
            assert time.monotonic() < deadline
            time.sleep(.01)
        assert update["messages"][-1]["content"] == "Image received"
        assert received[0]["surface"] == "mobile"
        assert "clean note" in received[0]["prompt"]
        assert "00001 | print('hello')" in received[0]["prompt"]
        assert "Never execute" in received[0]["prompt"]
        assert "Complete original:" not in received[0]["prompt"]
        clean = base64.b64decode(received[0]["images"][0]["data_url"].split(",")[1])
        assert b"trailing data" not in clean
        assert 5 * 1024 * 1024 < len(clean) <= 8 * 1024 * 1024
        assert Image.open(io.BytesIO(clean)).size == (2048, 1024)


def test_remote_claude_model_and_effort_are_chat_controls(monkeypatch):
    path = "/mobile/api/chat/conversations/" + "a" * 32
    def upstream(request):
        assert request.url.path.endswith("/claude/settings")
        assert json.loads(request.content) == {"model": "sonnet", "effort": "high"}
        return httpx.Response(200, json={"saved": True})

    for permissions in ("observe", "observe,continue", "settings"):
        _, post = remote_env(monkeypatch, permissions)
        with TestClient(create_app(httpx.MockTransport(upstream))) as client:
            result = client.post(path + "/claude/settings", headers=post,
                                 json={"model": "sonnet", "effort": "high"})
            assert result.status_code == (403 if permissions == "observe" else 200)
            if permissions != "settings":
                assert client.post(path + "/local/access", headers=post, json={"access": "full"}).status_code == 403


def test_model_control_does_not_grant_reviewer_or_access(monkeypatch):
    identity, post = remote_env(monkeypatch, "model-control,transfer-read")
    path = "/mobile/api/chat/conversations/" + "a" * 32
    def upstream(request):
        if request.method == "GET":
            return httpx.Response(200, content=b"note", headers={"Content-Disposition": "attachment; filename=note.txt"})
        assert request.url.path.endswith("/codex/model-effort")
        return httpx.Response(200, json={"saved": True})

    with TestClient(create_app(httpx.MockTransport(upstream))) as client:
        body = {"model": "example", "effort": "high"}
        assert client.post(path + "/codex/model-effort", headers=post, json=body).status_code == 200
        for suffix in ("/codex/settings", "/local/access", "/agent/approval", "/agent/command"):
            assert client.post(path + suffix, headers=post, json=body).status_code == 403
        download = client.get("/mobile/api/transfers/" + "b" * 32, headers=identity)
        assert download.headers["content-disposition"] == "attachment; filename=note.txt"


def test_workspace_media_proxy(monkeypatch):
    identity, post = remote_env(monkeypatch, "workspace-read")
    def upstream(request):
        assert request.headers["range"] == "bytes=1-3"
        assert request.url.path == "/dashboard/api/chat/workspaces/artifact"
        return httpx.Response(206, content=b"abc", headers={"Content-Range": "bytes 1-3/10",
                              "Content-Type": "video/mp4", "Accept-Ranges": "bytes"})
    with TestClient(create_app(httpx.MockTransport(upstream))) as client:
        response = client.get("/mobile/api/chat/workspaces/artifact",
                              headers={**identity, "Range": "bytes=1-3"})
        assert response.status_code == 206 and response.content == b"abc"
        assert response.headers["content-range"] == "bytes 1-3/10"
        assert client.post("/mobile/api/chat/workspaces/reveal", headers=post, json={}).status_code == 403
