import asyncio

from fastapi.testclient import TestClient
import pytest

from llm_gateway.app import create_app
from llm_gateway.fleet import FleetError, FleetScheduler
from llm_gateway.settings import Settings


def test_balances_claims_and_rejects_late_result(tmp_path):
    now = [1000.0]
    db = tmp_path / "fleet.sqlite"
    fleet = FleetScheduler(db, clock=lambda: now[0], node_ttl=10, lease_ttl=5)
    fleet.register("cpu-11", ["digest"], 1)
    fleet.register("cpu-12", ["digest"], 1)
    first = fleet.submit("one", "digest", {"text": "alpha"})
    second = fleet.submit("two", "digest", {"text": "beta"})
    assert {first["node"], second["node"]} == {"cpu-11", "cpu-12"}
    claim = fleet.claim(first["node"])
    assert claim["id"] == "one"
    assert FleetScheduler(db, clock=lambda: now[0]).get("one")["claim"] == claim["claim"]
    now[0] += 11
    fleet.register(second["node"], ["digest"], 1)
    moved = fleet.get("one")
    assert moved["node"] == second["node"] or moved["state"] == "queued"
    with pytest.raises(FleetError, match="late or foreign"):
        fleet.complete(first["node"], "one", claim["claim"], {"digest": "stale"})
    fleet.complete(second["node"], "two", fleet.claim(second["node"])["claim"], {"digest": "fresh"})
    assert fleet.get("one")["node"] == second["node"]
    next_claim = fleet.claim(second["node"])
    assert next_claim["id"] == "one"
    fleet.complete(second["node"], "one", next_claim["claim"], {"digest": "accepted"})
    assert fleet.get("one")["result"]["digest"] == "accepted"


def test_idempotent_submit_and_api(tmp_path, monkeypatch):
    monkeypatch.setenv("GATEWAY_FLEET_DB", str(tmp_path / "fleet.sqlite"))
    with TestClient(create_app(Settings.from_env())) as client:
        assert client.post("/v1/fleet/nodes/worker-11/heartbeat",
                           json={"kinds": ["digest"], "slots": 1}).status_code == 200
        body = {"id": "job-1", "kind": "digest", "payload": {"text": "hello"}}
        first = client.post("/v1/fleet/jobs", json=body)
        assert first.status_code == 200
        assert client.post("/v1/fleet/jobs", json=body).json() == first.json()
        assert client.post("/v1/fleet/jobs", json={**body, "payload": {"text": "changed"}}).status_code == 409
        claim = client.post("/v1/fleet/nodes/worker-11/claim").json()
        assert claim["id"] == "job-1"
        assert client.post("/v1/fleet/nodes/worker-11/complete",
                           json={"id": "job-1", "claim": "wrong", "result": {}}).status_code == 409
        assert client.post("/v1/fleet/nodes/worker-11/complete",
                           json={"id": "job-1", "claim": claim["claim"], "result": {"ok": True}}).status_code == 200
        assert client.get("/v1/fleet/jobs/job-1").json()["state"] == "completed"



def test_idle_worker_without_completed_work_gets_next_job(tmp_path):
    fleet = FleetScheduler(tmp_path / "fair.sqlite")
    fleet.register("worker-11", ["digest"], 1)
    first = fleet.submit("first", "digest", {"text": "a"})
    claim = fleet.claim("worker-11")
    fleet.complete("worker-11", first["id"], claim["claim"], {"ok": True})
    fleet.register("worker-12", ["digest"], 1)
    second = fleet.submit("second", "digest", {"text": "b"})
    assert second["node"] == "worker-12"


def test_retryable_failure_requeues_and_cancel_rejects_late_completion(tmp_path):
    fleet = FleetScheduler(tmp_path / "failure.sqlite", lease_ttl=30)
    fleet.register("worker-11", ["repo_index_shard"], 1)
    fleet.register("worker-12", ["repo_index_shard"], 1)
    job = fleet.submit("shard-1", "repo_index_shard", {"shard": "one"})
    claim = fleet.claim(job["node"])
    retried = fleet.fail(job["node"], job["id"], claim["claim"], "temporary", retryable=True)
    assert retried["state"] in {"assigned", "queued"}
    assert retried["attempts"] == 1
    retry_node = retried["node"]
    if retry_node is None:
        retry_node = "worker-12"
        fleet.register(retry_node, ["repo_index_shard"], 1)
    retry_claim = fleet.claim(retry_node)
    cancelled = fleet.cancel(job["id"])
    assert cancelled["state"] == "cancelled"
    with pytest.raises(FleetError, match="late or foreign"):
        fleet.complete(retry_node, job["id"], retry_claim["claim"], {"ok": True})


def test_nonretryable_failure_is_terminal_and_api_exposes_failure(tmp_path, monkeypatch):
    monkeypatch.setenv("GATEWAY_FLEET_DB", str(tmp_path / "api-failure.sqlite"))
    with TestClient(create_app(Settings.from_env())) as client:
        client.post(
            "/v1/fleet/nodes/worker-11/heartbeat",
            json={"kinds": ["repo_index_shard"], "slots": 1},
        ).raise_for_status()
        client.post(
            "/v1/fleet/jobs",
            json={"id": "bad-shard", "kind": "repo_index_shard", "payload": {}},
        ).raise_for_status()
        claim = client.post("/v1/fleet/nodes/worker-11/claim").json()
        failed = client.post(
            "/v1/fleet/nodes/worker-11/fail",
            json={
                "id": claim["id"],
                "claim": claim["claim"],
                "error": "invalid manifest",
                "retryable": False,
            },
        )
        assert failed.status_code == 200
        assert failed.json()["state"] == "failed"
        assert failed.json()["result"]["error"] == "invalid manifest"


def test_unregister_reassigns_work_and_api_removes_worker(tmp_path, monkeypatch):
    db = tmp_path / "unregister.sqlite"
    fleet = FleetScheduler(db)
    fleet.register("worker-11", ["digest"], 1)
    fleet.register("worker-12", ["digest"], 1)
    first = fleet.submit("first", "digest", {})
    fleet.submit("second", "digest", {})
    removed = fleet.unregister(first["node"])
    assert removed["removed"]
    assert fleet.get("first")["node"] in {"worker-12", None}

    monkeypatch.setenv("GATEWAY_FLEET_DB", str(tmp_path / "unregister-api.sqlite"))
    with TestClient(create_app(Settings.from_env())) as client:
        client.post(
            "/v1/fleet/nodes/worker-11/heartbeat",
            json={"kinds": ["digest"], "slots": 1},
        ).raise_for_status()
        response = client.delete("/v1/fleet/nodes/worker-11")
        assert response.status_code == 200
        assert response.json()["removed"]


def test_records_node_telemetry_and_work_class_timing(tmp_path):
    fleet = FleetScheduler(tmp_path / "telemetry.sqlite")
    initial = {
        "schema": "cpu-worker-telemetry/1",
        "memory": {"available_bytes": 1_500_000_000},
    }
    fleet.register("worker-11", ["repo_language_facts_shard"], 2, initial)
    fleet.submit("fact-1", "repo_language_facts_shard", {})
    claim = fleet.claim("worker-11")
    interval = {
        "schema": "cpu-worker-telemetry-interval/1",
        "cpu_busy_pct": 92.5,
        "before": initial,
        "after": {
            "schema": "cpu-worker-telemetry/1",
            "memory": {"available_bytes": 1_200_000_000},
        },
    }
    fleet.complete(
        "worker-11",
        claim["id"],
        claim["claim"],
        {"elapsed_seconds": 2.5, "source_bytes": 1000},
        telemetry=interval,
    )
    observed = fleet.nodes()["nodes"][0]
    assert observed["slots"] == 2
    assert observed["telemetry"]["memory"]["available_bytes"] == 1_200_000_000
    assert observed["work_class_timings"]["repo_language_facts_shard"] == {
        "samples": 1,
        "average_elapsed_seconds": 2.5,
        "source_bytes_per_second": 400.0,
        "admitted_slots": [2],
    }


def test_fleet_api_exposes_observed_nodes(tmp_path, monkeypatch):
    monkeypatch.setenv("GATEWAY_FLEET_DB", str(tmp_path / "observed-api.sqlite"))
    with TestClient(create_app(Settings.from_env())) as client:
        response = client.post(
            "/v1/fleet/nodes/worker-11/heartbeat",
            json={
                "kinds": ["digest"],
                "slots": 1,
                "telemetry": {"schema": "cpu-worker-telemetry/1", "load_average": [0, 0, 0]},
            },
        )
        response.raise_for_status()
        observed = client.get("/v1/fleet/nodes").json()
        assert observed["schema"] == "gateway-fleet-observation/1"
        assert observed["nodes"][0]["telemetry"]["schema"] == "cpu-worker-telemetry/1"


def test_admission_uses_resource_class_memory_and_historical_curves(tmp_path):
    fleet = FleetScheduler(tmp_path / "admission.sqlite")
    recommendations = {"safe": 1, "balanced": 2, "saturate": 4}
    memory = fleet.admit_slots(
        "worker-11",
        "facts",
        recommendations,
        "memory",
        available_memory_bytes=900 * 1024 * 1024,
        memory_bytes_per_slot=512 * 1024 * 1024,
    )
    assert memory["slots"] == 1
    assert fleet.admit_slots("worker-11", "facts", recommendations, "cpu")["slots"] == 4

    for slots, elapsed in ((1, 2.0), (2, 1.5)):
        fleet.register("worker-11", ["facts"], slots)
        for index in range(2):
            job = fleet.submit(f"job-{slots}-{index}", "facts", {})
            claim = fleet.claim("worker-11")
            fleet.complete(
                "worker-11",
                job["id"],
                claim["claim"],
                {"elapsed_seconds": elapsed, "source_bytes": 100},
            )
    adaptive = fleet.admit_slots("worker-11", "facts", recommendations, "unknown")
    assert adaptive["slots"] == 2
    assert adaptive["reason"] == "historical_curve"



def test_memory_admission_excludes_historical_curves_above_cap(tmp_path):
    fleet = FleetScheduler(tmp_path / "memory-admission.sqlite")
    recommendations = {"safe": 1, "balanced": 3, "saturate": 4}
    memory = {
        "available_memory_bytes": 1536 * 1024 * 1024,
        "memory_bytes_per_slot": 512 * 1024 * 1024,
    }
    unmeasured = fleet.admit_slots("worker-11", "facts", recommendations, "memory", **memory)
    assert unmeasured["slots"] == 2

    for slots, elapsed in ((1, 1.0), (2, 3.0), (4, 0.5)):
        fleet.register("worker-11", ["facts"], slots)
        for index in range(2):
            fleet.submit(f"job-{slots}-{index}", "facts", {})
            claim = fleet.claim("worker-11")
            fleet.complete(
                "worker-11",
                claim["id"],
                claim["claim"],
                {"elapsed_seconds": elapsed, "source_bytes": 100},
            )

    cpu_admission = fleet.admit_slots("worker-11", "facts", recommendations, "cpu")
    assert cpu_admission["slots"] == 4
    memory_admission = fleet.admit_slots("worker-11", "facts", recommendations, "memory", **memory)
    assert memory_admission["slots"] == 1


def test_placement_filter_preserves_existing_lease_and_skips_cached_hot_node(tmp_path):
    db = tmp_path / "fleet.sqlite"
    previous = FleetScheduler(db)
    previous.register("hot", ["digest"], 2)
    previous.submit("running", "digest", {})
    lease = previous.claim("hot")
    current = FleetScheduler(db)
    current.placement_nodes = frozenset({"ready"})
    current.register("ready", ["digest"], 1)
    assert current.submit("one", "digest", {})["node"] == "ready"
    assert current.submit("two", "digest", {})["state"] == "queued"
    claim = current.claim("ready")
    current.complete("ready", claim["id"], claim["claim"], {})
    assert current.claim("ready")["id"] == "two"
    assert previous.get("running")["claim"] == lease["claim"]
    previous.complete("hot", "running", lease["claim"], {})


def test_filtered_resubmit_queues_without_capacity_and_preserves_claim(tmp_path):
    fleet = FleetScheduler(tmp_path / "resume.sqlite")
    fleet.register("hot", ["facts"], 2)
    fleet.submit("active", "facts", {})
    lease = fleet.claim("hot")
    fleet.submit("waiting", "facts", {})
    fleet.placement_nodes = frozenset({"cold"})
    assert fleet.submit("active", "facts", {})["claim"] == lease["claim"]
    queued = fleet.submit("waiting", "facts", {})
    assert queued["state"] == "queued" and queued["node"] is None
    fleet.register("cold", ["facts"], 1)
    resumed = fleet.claim("cold")
    assert resumed["id"] == "waiting" and resumed["attempts"] == 1
    fleet.complete("cold", "waiting", resumed["claim"], {})
    fleet.complete("hot", "active", lease["claim"], {})


def test_drain_does_not_move_foreign_assignments_or_running_leases(tmp_path):
    fleet = FleetScheduler(tmp_path / "drain.sqlite")
    fleet.register("warm", ["facts"], 3)
    fleet.submit("busy", "facts", {})
    active = fleet.claim("warm")
    fleet.submit("ours", "facts", {})
    fleet.submit("foreign", "facts", {})
    fleet.register("cool", ["facts"], 1)
    assert fleet.restrict_placement({"cool"}, ["busy", "ours"]) == 1
    assert fleet.get("foreign")["node"] == "warm"
    assert fleet.get("busy")["claim"] == active["claim"]
    moved = fleet.claim("cool")
    assert moved["id"] == "ours" and moved["attempts"] == 1
    fleet.complete("warm", "busy", active["claim"], {})
    fleet.complete("cool", "ours", moved["claim"], {})
    assert fleet.get("ours")["state"] == "completed"


def test_dashboard_fleet_swarm_persistence_and_offline_members(tmp_path, monkeypatch):
    # Only the fixture topology should participate in this persistence test.
    monkeypatch.setenv("GATEWAY_FLEET_DISCOVERY", "0")
    path = tmp_path / "workers.sqlite"
    monkeypatch.setenv("GATEWAY_FLEET_DB", str(path))
    monkeypatch.setenv("CHAT_DATA_ROOT", str(tmp_path / "chat"))
    topology = tmp_path / "topology.json"
    topology.write_text('{"schema":"gateway-fleet-topology/1","peers":{"Desktop":"https://desktop.example/mobile"}}')
    monkeypatch.setenv("GATEWAY_FLEET_TOPOLOGY", str(topology))
    scheduler = FleetScheduler(path, clock=lambda: 100)
    scheduler.register("cpu-11", ["observe-only"], 1)
    with pytest.raises(FleetError, match="cannot accept jobs"):
        scheduler.submit("job", "observe-only", {})
    with TestClient(create_app(Settings.from_env())) as client:
        path = "/dashboard/api/fleet"
        data = client.get(path).json()
        assert data["peers"] == [{"name": "Desktop", "url": "https://desktop.example/mobile"}]
        assert [worker["id"] for worker in data["workers"]["nodes"]] == ["cpu-11"]
        swarm = {"name": "CPU lab", "members": ["cpu-11"]}
        assert client.post(path + "/swarms", json=swarm).status_code == 200
        assert client.post(path + "/swarms", json={**swarm, "name": "Other"}).status_code == 409
        assert client.get(path).json()["workers"]["swarms"] == [swarm]
        scheduler.unregister("cpu-11")
        assert client.get(path).json()["workers"]["swarms"] == [swarm]
        assert client.post(path + "/swarms/dissolve", json={"name": "CPU lab"}).status_code == 200
        assert client.get(path).json()["workers"]["swarms"] == []


def test_fleet_rejects_monitor_identity_mismatch():
    from llm_gateway.dashboard.fleet import FleetInventory

    class Controller:
        async def call(self, operation):
            return {"node": {"schema": "orchestration-node/1", "node_id": "rig-b",
                             "scope": "one-machine", "runtime_route_schema": "orchestration-runtime-route/1"}}

        async def status(self):
            pytest.fail("must verify identity before reading monitor status")

    result = asyncio.run(FleetInventory(None, None).observe("rig-a", Controller()))
    assert result["state"] == "identity mismatch"


def test_fleet_presents_recipients_separately_from_compute_and_peers(monkeypatch):
    from llm_gateway.dashboard.fleet import FleetInventory

    class Recipients:
        def inventory(self):
            return [{"machine_id": "machine_" + "a" * 32,
                     "instance_id": "gateway_" + "b" * 32,
                     "label": "Travel laptop", "role": "recipient",
                     "capabilities": ["status"], "state": "available",
                     "last_seen": 100.0}]

    monkeypatch.setenv("GATEWAY_FLEET_DISCOVERY", "0")
    monkeypatch.delenv("GATEWAY_FLEET_TOPOLOGY", raising=False)
    fleet = FleetInventory(None, None, Recipients())
    result = asyncio.run(fleet.snapshot(None))
    assert result["recipients"] == [{
        "machine_id": "machine_" + "a" * 32,
        "instance_id": "gateway_" + "b" * 32,
        "label": "Travel laptop", "role": "recipient",
        "capabilities": ["status"], "state": "available",
        "last_seen": "1970-01-01T00:01:40+00:00"}]
    assert result["peers"] == []
    assert result["rigs"] == []
    assert result["workers"] == {"enabled": False, "nodes": [], "swarms": []}


def test_browse_only_fleet_requests_replies_without_advertising(monkeypatch):
    from unittest.mock import AsyncMock, patch
    from types import SimpleNamespace
    from llm_gateway.dashboard.fleet_discovery import FleetDiscovery, GATEWAY

    async def exercise():
        discovery = FleetDiscovery("Local")
        with patch("zeroconf.asyncio.AsyncZeroconf") as client, patch("zeroconf.asyncio.AsyncServiceBrowser") as browser:
            client.return_value.async_close = AsyncMock()
            browser.return_value.async_cancel = AsyncMock()
            await discovery.start()
            assert client.call_args.kwargs["unicast"] is True
            client.return_value.async_register_service.assert_not_called()
            discovery.read = AsyncMock()
            discovery.changed(None, GATEWAY, "peer", SimpleNamespace(name="Added"))
            await asyncio.sleep(0)
            discovery.read.assert_awaited_once()
            await discovery.close()
            client.return_value.async_unregister_service.assert_not_called()
            client.return_value.async_close.assert_awaited_once()

    monkeypatch.setenv("GATEWAY_FLEET_DISCOVERY", "browse")
    asyncio.run(exercise())
