import asyncio
from ipaddress import IPv4Network
import json

import httpx

from llm_gateway.dashboard import fleet_links
from llm_gateway.dashboard.fleet import FleetInventory


def test_independent_routes_and_recovery(monkeypatch, tmp_path):
    config = tmp_path / "topology.json"
    config.write_text(json.dumps({
        "schema": "gateway-fleet-topology/1",
        "peers": {"Zero": "https://zero.example.ts.net/mobile/"},
        "lan_peers": {"Zero": "10.0.0.22", "Away": "10.0.1.10", "Invalid": "127.0.0.1"},
    }))
    monkeypatch.setenv("GATEWAY_FLEET_TOPOLOGY", str(config))
    monkeypatch.setenv("MOBILE_TAILSCALE_HOST", "local.example.ts.net")
    monkeypatch.setattr(fleet_links, "local_networks", lambda: [IPv4Network("10.0.0.0/24")])
    nodes = {"zero.example.ts.net": "100.100.1.1", "local.example.ts.net": "100.100.1.2"}
    monkeypatch.setattr(fleet_links, "tailscale_nodes", lambda: nodes)
    up = {"http", "https"}

    async def probe(client, url):
        assert "127.0.0.1" not in url and "10.0.1.10" not in url
        return url.split(":")[0] in up

    monkeypatch.setattr(fleet_links, "responding", probe)
    # These tests expect immediate reprobes after each network change.
    monkeypatch.setenv("GATEWAY_LIGHTWEIGHT", "0")
    fleet = FleetInventory(None, None)
    monkeypatch.setattr(fleet.discovery, "inventory", lambda kind: [])

    def snapshot():
        return asyncio.run(fleet.snapshot(None))

    first = snapshot()
    assert first["gateway_links"][0]["ip"] == "100.100.1.2"
    assert [x["kind"] for x in first["peers"][0]["links"]] == ["LAN", "Tailscale"]
    up.remove("http")
    assert [x["kind"] for x in snapshot()["peers"][0]["links"]] == ["Tailscale"]
    nodes.clear()
    assert snapshot()["peers"] == []
    up.add("http")
    assert snapshot()["peers"][0]["url"] == "http://10.0.0.22:18444/dashboard/rig"


def test_require_gateway_page():
    async def run():
        for code, body, expected in [(200, "fleet-gateways", True), (200, "Router", False),
                                     (302, "fleet-gateways", False), (503, "", False)]:
            transport = httpx.MockTransport(lambda req: httpx.Response(code, text=body))
            async with httpx.AsyncClient(transport=transport) as client:
                assert await fleet_links.responding(client, "https://example.org/") is expected

    asyncio.run(run())


def test_discovered_gateway_routes_without_topology(monkeypatch):
    from llm_gateway.dashboard.fleet_discovery import FleetDiscovery, GATEWAY

    monkeypatch.delenv("GATEWAY_FLEET_TOPOLOGY", raising=False)
    monkeypatch.delenv("MOBILE_TAILSCALE_HOST", raising=False)
    # These tests expect immediate reprobes after each network change.
    monkeypatch.setenv("GATEWAY_LIGHTWEIGHT", "0")
    fleet = FleetInventory(None, None)
    peer = FleetDiscovery.decode(GATEWAY, {b"node": b"zero", b"title": b"Pi"})
    monkeypatch.setattr(fleet.discovery, "inventory", lambda kind: [peer] if kind == GATEWAY else [])
    monkeypatch.setattr(fleet_links, "local_networks", lambda: [IPv4Network("10.0.0.0/24")])
    nodes = {"zero.example.ts.net": "100.100.1.1"}
    monkeypatch.setattr(fleet_links, "tailscale_nodes", lambda: nodes)
    monkeypatch.setattr(fleet_links.socket, "gethostbyname", lambda name: "10.0.0.22")
    checked = set()

    async def probe(client, url):
        checked.add(url)
        return True

    monkeypatch.setattr(fleet_links, "responding", probe)
    [row] = asyncio.run(fleet.snapshot(None))["peers"]
    assert row["url"] == "https://zero.example.ts.net/mobile/"
    assert checked == {row["url"], "http://10.0.0.22:18444/dashboard/rig"}
    checked.clear()
    peer["node"] = "other"
    peer["tailnode"] = "zero"
    monkeypatch.setattr(fleet_links.socket, "gethostbyname", lambda name: "127.0.0.1")
    assert asyncio.run(fleet.snapshot(None))["peers"][0]["url"] == row["url"]
    assert checked == {row["url"]}
    nodes.clear()
    assert asyncio.run(fleet.snapshot(None))["peers"] == [{"name": "Pi", "url": ""}]


def test_lightweight_caches_until_discovery_changes(monkeypatch):
    from unittest.mock import AsyncMock
    from llm_gateway.dashboard import fleet as module
    monkeypatch.setenv("GATEWAY_LIGHTWEIGHT", "1")
    probe = AsyncMock(return_value=[])
    monkeypatch.setattr(module, "live_links", probe)
    fleet = FleetInventory(None, None)

    async def check():
        await asyncio.gather(fleet.dashboard_links([]), fleet.dashboard_links([]))
        assert probe.await_count == 1
        await fleet.dashboard_links([{"node": "new"}])
        assert probe.await_count == 2
    asyncio.run(check())
