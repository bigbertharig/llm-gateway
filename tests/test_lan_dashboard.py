"""Route and browser-origin checks for the Wi-Fi dashboard front door."""

import httpx
from fastapi.testclient import TestClient

from llm_gateway.lan_dashboard import MAX_BODY, create_app


def test_only_dashboard_routes_are_forwarded(monkeypatch):
    calls = []

    def upstream(request):
        calls.append((request.method, request.url.path))
        return httpx.Response(200, text="Rig dashboard",
                              headers={"cache-control": "private, max-age=31536000, immutable"}
                              if request.url.path.startswith("/dashboard/assets/") else {})

    transport = httpx.MockTransport(upstream)
    monkeypatch.setenv("LAN_DASHBOARD_ALLOWED_HOSTS", "raspberrypi.local")
    with TestClient(create_app(transport)) as client:
        headers = {"host": "raspberrypi.local"}
        assert client.get("/gpurig", headers=headers).status_code == 200
        delta = "/dashboard/api/chat/conversations/" + "a" * 32 + "/delta"
        assert client.get(delta + "?after_message_id=42", headers=headers).status_code == 200
        assert client.get(delta + "/extra", headers=headers).status_code == 404
        for view in ("rig", "models", "benchmarks", "upload", "cloud", "chat", "coding"):
            assert client.get("/gpurig/" + view, headers=headers).status_code == 200
        assert client.get("/gpurig/unknown", headers=headers).status_code == 404
        for asset in ("dashboard.css", "dashboard-core.js", "dashboard-rig.js", "dashboard-models.js",
                      "dashboard-benchmarks.js", "dashboard-chat.js", "dashboard-app.js"):
            response = client.get("/dashboard/assets/" + asset, headers=headers)
            assert response.status_code == 200
            assert response.headers["cache-control"] == "private, max-age=31536000, immutable"
        assert client.get("/dashboard/assets/unknown.js", headers=headers).status_code == 404
        assert client.get("/v1/manager/status", headers=headers).status_code == 404
        assert client.get("/v1/manager/local-agent-capabilities", headers=headers).status_code == 200
        assert client.get("/dashboard/api/cloud/settings", headers=headers).status_code == 200
        assert client.get("/dashboard/api/cloud/openrouter/models", headers=headers).status_code == 200
        assert client.get("/health", headers=headers).status_code == 404
        assert client.get("/dashboard/%2e%2e/v1/manager/status", headers=headers).status_code == 404
        post_headers = {**headers, "origin": "https://raspberrypi.local",
                        "content-type": "application/json", "sec-fetch-site": "same-origin"}
        assert client.post("/dashboard/api/rig/kill", headers=post_headers, json={"gpu_ids": []}).status_code == 200
        assert client.post("/v1/manager/agent-routes/release", headers=post_headers, json={}).status_code == 200
        assert client.post("/dashboard/api/cloud/openrouter", headers=post_headers, json={}).status_code == 200
        assert client.post("/dashboard/api/cloud/claude", headers=post_headers, json={}).status_code == 200
        for route in ("codex/api-key", "codex/login", "codex/logout", "codex/api-logout",
                      "claude-code/logout", "claude-code/login", "claude-code/login/complete"):
            assert client.post("/dashboard/api/cloud/" + route,
                               headers=post_headers, json={}).status_code == 200
        assert client.post("/dashboard/api/rig/kill", headers={**post_headers, "origin": "https://evil.test"}, json={}).status_code == 403
        assert client.post("/dashboard/api/rig/kill", headers={**post_headers, "sec-fetch-site": "cross-site"}, json={}).status_code == 403
        assert client.post("/dashboard/api/rig/rm_rf", headers=post_headers, json={}).status_code == 404
        assert client.post("/dashboard/api/rig/kill", headers=post_headers,
                           content=b"x" * (MAX_BODY + 1)).status_code == 413
        assert calls == [("GET", "/dashboard/"),
                         ("GET", delta),
                         *(("GET", "/dashboard/" + view) for view in
                           ("rig", "models", "benchmarks", "upload", "cloud", "chat", "coding")),
                         *(("GET", "/dashboard/assets/" + name) for name in
                           ("dashboard.css", "dashboard-core.js", "dashboard-rig.js", "dashboard-models.js",
                            "dashboard-benchmarks.js", "dashboard-chat.js", "dashboard-app.js")),
                         ("GET", "/v1/manager/local-agent-capabilities"),
                         ("GET", "/dashboard/api/cloud/settings"),
                         ("GET", "/dashboard/api/cloud/openrouter/models"),
                         ("POST", "/dashboard/api/rig/kill"),
                         ("POST", "/v1/manager/agent-routes/release"),
                         ("POST", "/dashboard/api/cloud/openrouter"),
                         ("POST", "/dashboard/api/cloud/claude"),
                         ("POST", "/dashboard/api/cloud/codex/api-key"),
                         ("POST", "/dashboard/api/cloud/codex/login"),
                         ("POST", "/dashboard/api/cloud/codex/logout"),
                         ("POST", "/dashboard/api/cloud/codex/api-logout"),
                         ("POST", "/dashboard/api/cloud/claude-code/logout"),
                         ("POST", "/dashboard/api/cloud/claude-code/login"),
                         ("POST", "/dashboard/api/cloud/claude-code/login/complete")]


def test_chat_stream_passes_through_lan_front_door(monkeypatch):
    monkeypatch.setenv("LAN_DASHBOARD_ALLOWED_HOSTS", "raspberrypi.local")
    class Chunks(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'data: {"type":"delta","text":"Hi"}\n\n'
    transport = httpx.MockTransport(lambda request: httpx.Response(200,
        headers={"content-type": "text/event-stream"},
        stream=Chunks()))
    headers = {"host": "raspberrypi.local", "origin": "https://raspberrypi.local",
               "content-type": "application/json", "accept": "text/event-stream",
               "sec-fetch-site": "same-origin"}
    with TestClient(create_app(transport)) as client:
        response = client.post("/dashboard/api/chat/conversations/" + "a" * 32 + "/turn",
                               headers=headers, json={"model": "local", "stream": True})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["x-accel-buffering"] == "no"
    assert '"text":"Hi"' in response.text


def test_anchor_unlink_only_for_same_origin_lan_post(monkeypatch):
    from llm_gateway.mobile_dashboard import operation

    path = "/dashboard/api/chat/conversations/" + "a" * 32 + "/unlink"
    calls = []

    def upstream(request):
        calls.append((request.method, request.url.path))
        return httpx.Response(200, json={"anchor_state": "unlinked"})

    monkeypatch.setenv("LAN_DASHBOARD_ALLOWED_HOSTS", "raspberrypi.local")
    with TestClient(create_app(httpx.MockTransport(upstream))) as client:
        headers = {"host": "raspberrypi.local"}
        assert client.post(path, headers=headers, json={}).status_code == 403
        headers["origin"] = "https://raspberrypi.local"
        assert client.get(path, headers=headers).status_code == 404
        assert client.post(path + "/extra", headers=headers, json={}).status_code == 404
        assert client.post(path, headers=headers, json={}).json() == {"anchor_state": "unlinked"}
    assert calls == [("POST", path)]
    assert operation("POST", path.replace("/dashboard/", "/mobile/")) is None
