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
            assert discovery.inventory(CPU) == []

    asyncio.run(verify())


def test_only_local_proxy_forwards_orchestration_installer():
    path = "/dashboard/api/fleet/install-orchestration"
    assert _allowed("GET", path)
    assert _allowed("POST", path)
    assert operation("POST", path.replace("/dashboard", "/mobile", 1)) is None
