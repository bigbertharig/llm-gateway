import os
import httpx
import pytest
from fastapi.testclient import TestClient

from llm_gateway import profile
from llm_gateway.app import create_app
from llm_gateway.mobile_dashboard import create_app as mobile_app
from llm_gateway.device_identity import DeviceIdentityDirectory
from llm_gateway.settings import lost_device_directions


@pytest.fixture
def config(tmp_path, monkeypatch):
    # configure() sets process variables before importing either server.
    monkeypatch.setattr(os, "environ", dict(os.environ))
    path = tmp_path / "my.toml"
    monkeypatch.setenv("GATEWAY_PROFILE", str(path))
    profile.main(["init"])
    return path


def test_init_and_checks(config, capsys):
    generated_key = (config.parent / "desktop.keys").read_text().strip()
    generated_mobile_key = (config.parent / "mobile-proxy.key").read_text().strip()
    assert len(generated_key) >= 32 and not any(c.isspace() for c in generated_key)
    assert len(generated_mobile_key) >= 32 and generated_mobile_key != generated_key
    profile.main(["check"])
    cfg = profile.load_profile(config)
    assert cfg["device"]["role"] == "manager"
    assert cfg["device"]["offered_capabilities"] == []
    identity = DeviceIdentityDirectory(cfg["device"]["identity_file"])
    assert identity.claim(cfg["device"]["gateway_instance_id"])["machine_id"].startswith(
        "machine_")
    with pytest.raises(SystemExit):
        profile.main(["init"])
    os.environ.update(MOBILE_PROXY_TOKEN="x" * 48, ORCHESTRATION_URL="invalid")
    profile.main(["check"])
    assert "MOBILE_PROXY_TOKEN" not in os.environ
    assert "ORCHESTRATION_URL" not in os.environ
    output = capsys.readouterr().out
    assert generated_key not in output and generated_mobile_key not in output
    with pytest.raises(SystemExit):
        profile.main(["mobile"])


def test_desktop_terminal_profile(config):
    config.write_text(profile.TEMPLATE.replace("desktop_terminal = true\n", ""))
    assert profile.load_profile(config)["desktop_terminal"] is True
    config.write_text(profile.TEMPLATE.replace("desktop_terminal = true", 'desktop_terminal = "false"'))
    with pytest.raises(ValueError, match="desktop_terminal"):
        profile.load_profile(config)


def test_profile_created_before_mobile_token_file_remains_readable(config):
    config.write_text(profile.TEMPLATE.replace('mobile_proxy_token_file = "mobile-proxy.key"\n', ""))
    cfg = profile.load_profile(config)
    assert cfg["mobile_proxy_token_file"] == config.parent / "mobile-proxy.key"


def test_profile_created_before_device_roles_remains_manager(config):
    before, after = profile.TEMPLATE.split("[device]", 1)
    config.write_text(before + "[mobile]" + after.split("[mobile]", 1)[1])
    cfg = profile.load_profile(config)
    assert cfg["device"]["role"] == "manager"
    assert cfg["device"]["offered_capabilities"] == []
    assert cfg["device"]["gateway_instance_id"] == ""


def test_role_directions_define_cleanup_boundary():
    assert lost_device_directions("hybrid", "manager") == {"receive"}
    assert lost_device_directions("hybrid", "recipient") == {"manage"}
    assert lost_device_directions("manager", "recipient") == {"manage"}
    assert not lost_device_directions("recipient", "hybrid")


def test_recipient_process_needs_no_backend_key_or_orchestration(config, monkeypatch):
    config.write_text(config.read_text().replace(
        'role = "manager"', 'role = "recipient"').replace(
        'manager_url = ""', 'manager_url = "https://manager.example.ts.net/mobile/api"').replace(
        'mode = "cloud"', 'mode = "integrated"').replace(
        'enabled = false', 'enabled = true').replace(
        'tailscale_host = ""', 'tailscale_host = "laptop.example.ts.net"').replace(
        'tailscale_user = ""', 'tailscale_user = "owner@example.invalid"'))
    (config.parent / "desktop.keys").unlink()
    (config.parent / "mobile-proxy.key").unlink()
    monkeypatch.setenv("ORCHESTRATION_URL", "http://unavailable.invalid")
    monkeypatch.setenv("ORCHESTRATION_CONTROL_TOKEN", "must-be-cleared")
    cfg = profile.load_profile(config)
    settings = profile.configure(cfg, surface="recipient")
    assert not settings.runtime_enabled
    assert settings.api_keys == ()
    assert "ORCHESTRATION_URL" not in os.environ


def test_role_rejects_wrong_process_surface(config, monkeypatch):
    config.write_text(config.read_text().replace(
        'role = "manager"', 'role = "recipient"').replace(
        'manager_url = ""', 'manager_url = "https://manager.example.ts.net/mobile/api"'))
    with pytest.raises(SystemExit):
        profile.main(["dashboard", "--config", str(config)])
    config.write_text(profile.TEMPLATE)
    with pytest.raises(SystemExit):
        profile.main(["recipient", "--config", str(config)])


@pytest.mark.parametrize("old,new", [
    ("18080", "18844"), ("18080", "65536"), ("18844", "false"),
    ("observe", "admin"), ("false", "true"), ('host = ""', 'host = "https://wrong"'),
    ("[mobile]", 'token = "secret"\\n[mobile]'),
    ('role = "manager"', 'role = "admin"'),
    ('role = "manager"', 'role = ["manager"]'),
    ('offered_capabilities = []', 'offered_capabilities = ["shell"]'),
    ('offered_capabilities = []', 'offered_capabilities = [["status"]]'),
    ('offered_capabilities = []', 'offered_capabilities = ["status"]'),
])
def test_invalid(config, old, new):
    config.write_text(profile.TEMPLATE.replace(old, new))
    with pytest.raises(ValueError):
        profile.load_profile(config)


def test_second_gateway(config):
    host = "desktop.example.ts.net"
    user = "reader@example.invalid"
    config.write_text(config.read_text().replace("18080", "19081").replace("false", "true")
                      .replace('role = "manager"', 'role = "hybrid"')
                      .replace('offered_capabilities = []', 'offered_capabilities = ["status"]')
                      .replace('manager_url = ""',
                               'manager_url = "https://manager.example.ts.net/mobile/api"')
                      .replace('host = ""', f'host = "{host}"')
                      .replace('user = ""', f'user = "{user}"'))
    (config.parent / "desktop.keys").write_text("k" * 48)
    cfg = profile.load_profile(config)
    os.environ.pop("MOBILE_PROXY_TOKEN", None)
    os.environ.pop("REMOTE_PROXY_TOKEN", None)
    settings = profile.configure(cfg)
    assert os.environ["MOBILE_PROXY_TOKEN"] == (config.parent / "mobile-proxy.key").read_text().strip()
    assert os.environ["REMOTE_PROXY_TOKEN"] == os.environ["MOBILE_PROXY_TOKEN"]
    assert os.environ["REMOTE_ALLOWED_HOST"] == host
    assert os.environ["REMOTE_IDENTITY_HEADER"] == "Tailscale-User-Login"
    assert settings.port == 19081 and settings.bind == "127.0.0.1"
    assert not settings.runtime_enabled
    assert settings.device_role == "hybrid"
    assert settings.offered_device_capabilities == ("status",)
    assert cfg["data_dir"] == config.parent / "desktop-data"
    core = create_app(settings)
    identity = {"host": host, "tailscale-user-login": user}
    with TestClient(core) as local:
        assert local.get("/dashboard/api/chat/conversations").status_code == 401
        capabilities = local.get("/v1/capabilities", headers={
            "Authorization": "Bearer " + "k" * 48}).json()
        assert capabilities["device"] == {
            "role": "hybrid", "offered_capabilities": ["status"]}
        app = mobile_app(httpx.ASGITransport(app=core), gateway_key=settings.api_keys[0])
        with TestClient(app) as phone:
            assert app.state.client.base_url.port == 19081
            assert phone.get("/mobile/api/conversations").status_code == 403
            response = phone.get("/mobile/api/conversations", headers=identity)
            assert response.status_code == 200
            assert "k" * 48 not in response.text
            admitted = phone.post("/mobile/api/transfers", headers={
                **identity, "origin": f"https://{host}", "sec-fetch-site": "same-origin"}, json={})
            assert admitted.status_code != 403
