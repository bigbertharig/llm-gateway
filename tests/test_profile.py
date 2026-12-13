import os

import httpx
import pytest
from fastapi.testclient import TestClient

from llm_gateway import profile
from llm_gateway.app import create_app
from llm_gateway.mobile_dashboard import create_app as mobile_app


@pytest.fixture
def config(tmp_path, monkeypatch):
    # configure() sets process variables before importing either server.
    monkeypatch.setattr(os, "environ", dict(os.environ))
    path = tmp_path / "my.toml"
    monkeypatch.setenv("GATEWAY_PROFILE", str(path))
    profile.main(["init"])
    return path


def test_init_and_checks(config, capsys):
    with pytest.raises(SystemExit):
        profile.main(["init"])
    with pytest.raises(SystemExit):
        profile.main(["check"])
    (config.parent / "desktop.keys").write_text("k" * 48)
    os.environ.update(MOBILE_PROXY_TOKEN="x" * 48, ORCHESTRATION_URL="invalid")
    profile.main(["check"])
    assert "MOBILE_PROXY_TOKEN" not in os.environ
    assert "ORCHESTRATION_URL" not in os.environ
    assert "k" * 48 not in capsys.readouterr().out
    with pytest.raises(SystemExit):
        profile.main(["mobile"])


@pytest.mark.parametrize("old,new", [
    ("18080", "18844"), ("18080", "65536"), ("18844", "false"),
    ("observe", "admin"), ("false", "true"), ('host = ""', 'host = "https://wrong"'),
    ("[mobile]", 'token = "secret"\\n[mobile]'),
])
def test_invalid(config, old, new):
    config.write_text(profile.TEMPLATE.replace(old, new))
    with pytest.raises(ValueError):
        profile.load_profile(config)


def test_second_gateway(config):
    host = "desktop.example.ts.net"
    user = "reader@example.invalid"
    config.write_text(profile.TEMPLATE.replace("18080", "19081").replace("false", "true")
                      .replace('host = ""', f'host = "{host}"')
                      .replace('user = ""', f'user = "{user}"'))
    (config.parent / "desktop.keys").write_text("k" * 48)
    cfg = profile.load_profile(config)
    os.environ.pop("MOBILE_PROXY_TOKEN", None)
    with pytest.raises(ValueError):
        profile.configure(cfg)
    os.environ["MOBILE_PROXY_TOKEN"] = "x" * 48
    settings = profile.configure(cfg)
    assert settings.port == 19081 and settings.bind == "127.0.0.1"
    assert not settings.runtime_enabled
    assert cfg["data_dir"] == config.parent / "desktop-data"
    core = create_app(settings)
    identity = {"host": host, "tailscale-user-login": user}
    with TestClient(core) as local:
        assert local.get("/dashboard/api/chat/conversations").status_code == 401
        app = mobile_app(httpx.ASGITransport(app=core), gateway_key=settings.api_keys[0])
        with TestClient(app) as phone:
            assert app.state.client.base_url.port == 19081
            assert phone.get("/mobile/api/conversations").status_code == 403
            response = phone.get("/mobile/api/conversations", headers=identity)
            assert response.status_code == 200
            assert "k" * 48 not in response.text and "x" * 48 not in response.text
            denied = phone.post("/mobile/api/transfers", headers=identity, json={})
            assert denied.status_code == 403 and denied.json()["permission"] == "transfer-write"
