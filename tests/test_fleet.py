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
