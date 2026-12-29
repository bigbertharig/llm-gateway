"""The Windows browser uses a private profile and a one-time local session."""
import os
import sys

import httpx
import pytest
from fastapi.testclient import TestClient

if sys.platform != "win32":
    pytest.skip("Windows browser launcher", allow_module_level=True)

from llm_gateway import desktop_browser as browser


@pytest.fixture
def gateway(tmp_path, monkeypatch):
    monkeypatch.setattr(os, "environ", dict(os.environ))
    monkeypatch.delenv("CODEX_CHAT_WORKSPACES", raising=False)
    config = tmp_path / "private" / "desktop.toml"
    browser.prepare(config)
    return browser.Gateway(config)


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
