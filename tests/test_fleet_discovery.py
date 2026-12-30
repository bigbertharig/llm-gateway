import asyncio

from llm_gateway.dashboard.fleet_discovery import CPU, RIG, FleetDiscovery
from llm_gateway.lan_dashboard import _allowed
from llm_gateway.mobile_dashboard import operation


def test_discovery_uses_txt_only_without_a_controller_address(monkeypatch):
    import zeroconf.asyncio

    class TxtOnlyInfo:
        def __init__(self, service_type, name):
            self.properties = {}

        def load_from_cache(self, zeroconf):
            self.properties = {
                b"node": b"desktop-rig",
                b"report": b'{"state":"online","mode":"hardware monitor","gpus":1}',
                b"gpu0": b'{"name":"NVIDIA GeForce GTX 1060 6GB","total_mib":6144,"used_mib":221,"temp_c":38,"util_pct":4}',
            }
            return False

        async def async_request(self, *args):
            raise AssertionError("TXT is available and no address should be required")

    monkeypatch.setattr(zeroconf.asyncio, "AsyncServiceInfo", TxtOnlyInfo)

    async def verify():
        for title in ("First Gateway", "Second Gateway"):
            discovery = FleetDiscovery(title)
            discovery.client = type("Client", (), {"zeroconf": object()})()
            token = object()
            discovery.versions["desktop"] = token
            await discovery.read(RIG, "desktop", token)
            [rig] = discovery.inventory(RIG)
            assert rig["id"] == "desktop-rig"
            assert rig["gpus"] == 1
            assert rig["role"] == "monitor"
            assert rig["devices"][0]["total_mib"] == 6144
            assert discovery.inventory(CPU) == []

    asyncio.run(verify())


def test_worker_discovery_reports_measured_stats():
    node = FleetDiscovery.decode(CPU, {
        b"node": b"worker-10",
        b"report": b'{"cpu_count":4,"ram_mib":1992,"ram_available_mib":1572,"load_1m":0.1,"cpu_package_c":40}',
    })
    assert node["cpu_count"] == 4
    assert node["ram_available_mib"] == 1572
    assert node["load_1m"] == 0.1
    assert node["observed_at"]


def test_installer_repairs_a_current_marker_with_an_old_package(tmp_path, monkeypatch):
    from llm_gateway.dashboard import orchestration_install as module

    monkeypatch.setenv("CHAT_DATA_ROOT", str(tmp_path / "chat"))
    installer = module.OrchestrationInstall()
    installer.python.parent.mkdir(parents=True)
    installer.python.touch()
    installer.marker.write_text(module.ORCHESTRATION)
    revisions = iter(("old-revision", module.ORCHESTRATION_REVISION))
    monkeypatch.setattr(installer, "installed_revision", lambda *_: next(revisions))
    commands = []
    monkeypatch.setattr(module.subprocess, "run", lambda args, **_: commands.append(args))
    monkeypatch.setattr(module.subprocess, "Popen", lambda *_, **__: object())

    installer.install()

    assert installer.state == "ready"
    assert commands[0][-1] == module.ORCHESTRATION
    assert commands[1][-1] == "--once"


def test_installer_recovers_from_unwritable_directory(monkeypatch, tmp_path):
    from llm_gateway.dashboard.orchestration_install import OrchestrationInstall

    installer = OrchestrationInstall()
    installer.root = tmp_path / "blocked"
    installer.root.touch()

    async def check():
        installer.start()
        await installer.job
        assert installer.status()["state"] == "error"
        installer.root.unlink()
        monkeypatch.setattr(installer, "install", lambda: setattr(installer, "state", "scanning"))
        installer.start()
        await installer.job
        assert installer.status()["state"] == "scanning"

    asyncio.run(check())


def test_only_local_proxy_forwards_orchestration_installer():
    path = "/dashboard/api/fleet/install-orchestration"
    assert _allowed("GET", path)
    assert _allowed("POST", path)
    assert operation("POST", path.replace("/dashboard", "/mobile", 1)) is None
