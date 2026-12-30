"""The desktop browser uses a private profile and a one-time local session."""
import asyncio
import json
import os
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from llm_gateway import desktop_browser as browser


@pytest.fixture
def gateway(tmp_path, monkeypatch):
    monkeypatch.setattr(os, "environ", dict(os.environ))
    monkeypatch.delenv("CODEX_CHAT_WORKSPACES", raising=False)
    config = tmp_path / "private" / "desktop.toml"
    browser.prepare(config)
    return browser.Gateway(config)


@pytest.mark.parametrize("enabled", [True, False])
def test_desktop_terminal_switch(gateway, enabled):
    gateway.cfg["desktop_terminal"] = enabled
    enabled = enabled and os.name == "nt"
    app = browser.create_app(gateway, "ticket")
    assert any(route.path == "/dashboard/terminal" for route in app.routes) is enabled
    with TestClient(app, base_url=browser.ORIGIN, client=("127.0.0.1", 12345)) as client:
        assert client.get("/dashboard/terminal/status").status_code == 401
        assert client.post("/session", json={"ticket": "ticket"}, headers={"Origin": browser.ORIGIN}).status_code == 204
        assert client.get("/dashboard/terminal/status").json() == {"enabled": enabled}
        assert client.get("/dashboard/terminal/xterm.js").status_code == (200 if enabled else 404)


def test_new_profile_is_local_and_reused(gateway):
    config = gateway.config
    files = [config, gateway.cfg["api_keys_file"], gateway.cfg["mobile_proxy_token_file"],
             gateway.cfg["device"]["identity_file"]]
    original = [path.read_bytes() for path in files]
    browser.prepare(config)
    assert [path.read_bytes() for path in files] == original
    assert original[1] != original[2]
    assert gateway.cfg["mode"] == "cloud"
    assert gateway.cfg["device"]["role"] == "manager"
    assert not gateway.cfg["mobile"]["enabled"]
    assert os.environ["CODEX_CHAT_WORKSPACES"] == str(gateway.cfg["data_dir"] / "workspace")


def test_harness_setup_requires_local_session_and_fixed_action(gateway, monkeypatch):
    path = "/dashboard/api/harness-install"
    headers = {"Origin": browser.ORIGIN}
    app = browser.create_app(gateway, "ticket")
    monkeypatch.setattr(gateway.harness, "start", lambda: {"state": "installing"})
    with TestClient(app, base_url=browser.ORIGIN, client=("127.0.0.1", 12345)) as client:
        assert client.get(path).status_code == 401
        assert client.post("/session", json={"ticket": "ticket"}, headers=headers).status_code == 204
        assert client.post(path, json={"action": "install"}).status_code == 403
        assert client.post(path, json={"action": "install", "url": "other"}, headers=headers).status_code == 400
        assert client.post(path, json={"action": "install"}, headers=headers).json()["state"] == "installing"


def test_harness_setup_preserves_external_service(gateway, monkeypatch):
    monkeypatch.setenv("HARNESS_CONNECTION_FILE", "operator-managed.json")
    assert gateway.harness.start()["state"] == "external"
    assert gateway.harness.job is None


def test_browser_authentication(gateway, monkeypatch):
    calls = []

    def upstream(request):
        calls.append(request)
        return httpx.Response(200, text="Settings")

    original = browser.lan_dashboard.create_app
    monkeypatch.setattr(browser.lan_dashboard, "create_app",
                        lambda **kwargs: original(httpx.MockTransport(upstream), **kwargs))
    app = browser.create_app(gateway, "test-ticket")
    with TestClient(app, base_url=browser.ORIGIN, client=("127.0.0.1", 12345)) as client:
        assert client.get(browser.PAGE).status_code == 401
        assert client.get("/", headers={"Host": "other.invalid"}).status_code == 403
        body = {"ticket": "test-ticket"}
        headers = {"Origin": browser.ORIGIN}
        assert client.post("/session", json=body, headers={"Origin": "https://other.invalid"}).status_code == 403
        assert client.post("/session", json=body, headers=headers).status_code == 204
        assert client.post("/session", json=body, headers=headers).status_code == 403
        assert client.get(browser.PAGE).status_code == 200
        assert client.post("/dashboard/api/cloud/codex/login", json={}, headers=headers).status_code == 200
        assert client.get("/v1/models").status_code == 401
        assert client.post("/dashboard/api/cloud/codex/login", json={}).status_code == 403
        assert len(calls) == 2
        assert calls[0].headers["authorization"] == "Bearer " + gateway.settings.api_keys[0]
        assert "cookie" not in calls[0].headers


def test_settings_wait_for_user_action(gateway, monkeypatch):
    def unexpected():
        pytest.fail("Opening local Settings must not contact Tailscale")

    monkeypatch.setattr(gateway, "network", unexpected)
    app = browser.create_app(gateway, "test-ticket")
    with TestClient(app, base_url=browser.ORIGIN, client=("127.0.0.1", 12345)) as client:
        headers = {"Origin": browser.ORIGIN}
        assert client.get(browser.LOCAL_API).status_code == 401
        client.post("/session", headers=headers, json={"ticket": "test-ticket"})
        assert client.get(browser.LOCAL_API).json()["action"] == "login"
        assert client.post(browser.LOCAL_API, json={"action": "enable"}).status_code == 403
        assert client.post(browser.LOCAL_API, headers=headers, json={"action": "other"}).status_code == 400


def test_login_does_not_publish_and_enable_requires_same_identity(gateway, monkeypatch):
    status = {"BackendState": "Running", "Self": {"DNSName": "host.example.ts.net.",
              "TailscaleIPs": ["100.64.0.1"], "UserID": 1}, "User": {"1": {"LoginName": "user@example.invalid"}}}
    monkeypatch.setattr(browser.shutil, "which", lambda _: "tailscale")
    monkeypatch.setattr(browser.socket, "gethostbyname", lambda _: "100.64.0.1")
    monkeypatch.setattr(browser.subprocess, "run", lambda *args, **kwargs:
                        SimpleNamespace(stdout=json.dumps(status).encode(), stderr=b""))
    assert asyncio.run(gateway.action("login"))["action"] == "enable"
    status["User"]["1"]["LoginName"] = "other@example.invalid"
    assert asyncio.run(gateway.action("enable"))["action"] == "enable"
    assert not browser.profile.load_profile(gateway.config)["mobile"]["enabled"]


def test_existing_serve_configuration_is_preserved(gateway, monkeypatch):
    gateway.identity = ("host.example.ts.net", "user@example.invalid")
    original = gateway.config.read_bytes()
    monkeypatch.setattr(browser.subprocess, "check_output", lambda *args, **kwargs: b'{"TCP":{"443":{}}}')
    with pytest.raises(RuntimeError, match="already has a web service"):
        asyncio.run(gateway.enable())
    assert gateway.config.read_bytes() == original


def test_listener_shutdown_with_live_dashboard_stream():
    from fastapi import FastAPI
    from fastapi.responses import StreamingResponse

    async def exercise():
        app = FastAPI()
        closed = asyncio.Event()

        @app.get("/agent/events")
        async def events():
            async def stream():
                try:
                    yield b"data: ready\n\n"
                    await asyncio.Event().wait()
                finally:
                    closed.set()
            return StreamingResponse(stream(), media_type="text/event-stream")

        listener = browser.Listener(app, 0)
        assert 0 < listener.server.config.timeout_graceful_shutdown <= 5
        port = listener.socket.getsockname()[1]
        await listener.start()
        async with httpx.AsyncClient(trust_env=False) as client:
            async with client.stream("GET", f"http://127.0.0.1:{port}/agent/events") as response:
                lines = response.aiter_lines()
                assert await anext(lines) == "data: ready"
                await asyncio.wait_for(listener.stop(), timeout=7)
                await asyncio.wait_for(closed.wait(), timeout=1)
        assert listener.task.done()

    asyncio.run(exercise())


def test_browser_fleet_discovery_is_opt_in(gateway, monkeypatch):
    topology = gateway.config.parent / "fleet-topology.json"
    monkeypatch.delenv("GATEWAY_FLEET_TOPOLOGY", raising=False)
    monkeypatch.delenv("GATEWAY_FLEET_DISCOVERY", raising=False)
    browser.prepare(gateway.config)
    assert os.environ["GATEWAY_FLEET_DISCOVERY"] == "0"
    topology.write_text('{"schema":"gateway-fleet-topology/1","discovery":"browse"}')
    browser.prepare(gateway.config)
    assert os.environ["GATEWAY_FLEET_DISCOVERY"] == "0"
    monkeypatch.delenv("GATEWAY_FLEET_DISCOVERY")
    browser.prepare(gateway.config)
    assert os.environ["GATEWAY_FLEET_DISCOVERY"] == "browse"


def test_existing_private_codex_home(gateway, monkeypatch):
    home = gateway.config.parent / "existing-codex"
    monkeypatch.setenv("GATEWAY_CODEX_HOME", str(home))
    browser.prepare(gateway.config)
    assert home.is_dir() and os.environ["CODEX_HOME"] == str(home)
    monkeypatch.setenv("GATEWAY_CODEX_HOME", "relative")
    with pytest.raises(ValueError, match="absolute private"):
        browser.prepare(gateway.config)
