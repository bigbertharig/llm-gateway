import asyncio
import json
import os

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from llm_gateway.device_identity import DeviceIdentityDirectory
from llm_gateway.recipient_api import recipient_router
from llm_gateway.recipient_service import (
    CREDENTIAL_SCHEMA,
    ENROLLMENT_REQUEST_SCHEMA,
    HEARTBEAT_SCHEMA,
    RecipientClient,
    RecipientConfig,
    RecipientServiceError,
    run,
)
from llm_gateway.recipient_registry import REGISTRY_SCHEMA, RecipientRegistry
from llm_gateway.settings import Settings


def recipient(tmp_path, *, heartbeat_seconds=0.01):
    directory, gateway_id = DeviceIdentityDirectory.create(
        tmp_path / "identity.json", machine_label="Travel laptop")
    settings = Settings(model_prefix="fixture", bind="127.0.0.1", port=0,
                        start_timeout_seconds=1, request_timeout_seconds=1,
                        device_role="recipient", offered_device_capabilities=("status",))
    config = RecipientConfig(
        identity_file=directory.path, gateway_instance_id=gateway_id,
        manager_url="http://manager/v1",
        credential_file=tmp_path / "recipient.credential",
        heartbeat_seconds=heartbeat_seconds)
    return settings, config


def manager(config, stop, *, fail_first_heartbeat=False):
    app = FastAPI()
    state = {"enrollments": 0, "heartbeats": 0, "pairing_secret": None}
    credential = "manager-issued-" + "c" * 32

    @app.post("/v1/recipients/enroll")
    async def enroll(request: Request):
        body = await request.json()
        assert request.headers["origin"] == "http://manager"
        assert request.headers["sec-fetch-site"] == "same-origin"
        assert body["schema"] == ENROLLMENT_REQUEST_SCHEMA
        assert body["descriptor"]["identity"]["gateway_instance_id"] == config.gateway_instance_id
        state["pairing_secret"] = body["code"]
        state["enrollments"] += 1
        return {"schema": REGISTRY_SCHEMA, "instance_id": config.gateway_instance_id,
                "credential": credential, "state": "enrolled"}

    @app.post("/v1/recipients/{instance_id}/heartbeat")
    async def heartbeat(instance_id: str, request: Request):
        body = await request.json()
        assert request.headers["origin"] == "http://manager"
        assert body["schema"] == HEARTBEAT_SCHEMA
        assert instance_id == config.gateway_instance_id
        assert request.headers["x-gateway-recipient-credential"] == credential
        state["heartbeats"] += 1
        if fail_first_heartbeat and state["heartbeats"] == 1:
            return JSONResponse({}, status_code=503)
        stop.set()
        return {"schema": REGISTRY_SCHEMA, "instance_id": instance_id,
                "state": "available", "observed_at": 1}

    return app, state, credential


def test_outbound_enrollment_stores_credential_then_heartbeats(tmp_path):
    settings, config = recipient(tmp_path)
    stop = asyncio.Event()
    app, state, credential = manager(config, stop)
    pairing_secret = "pairing-" + "s" * 32
    asyncio.run(run(
        settings, config, pairing_id="a" * 32, pairing_secret=pairing_secret,
        stop_event=stop, transport=httpx.ASGITransport(app=app)))
    assert state == {"enrollments": 1, "heartbeats": 1,
                     "pairing_secret": pairing_secret}
    stored = json.loads(config.credential_file.read_text())
    assert stored == {"schema": CREDENTIAL_SCHEMA,
                      "instance_id": config.gateway_instance_id,
                      "credential": credential}
    assert pairing_secret not in config.credential_file.read_text()
    if os.name != "nt":
        assert config.credential_file.stat().st_mode & 0o077 == 0


def test_client_matches_real_manager_registry_contract(tmp_path):
    settings, config = recipient(tmp_path)
    registry = RecipientRegistry(tmp_path / "manager.db")
    invitation = registry.invite()
    app = FastAPI()
    app.include_router(recipient_router(registry))
    client = RecipientClient(settings, config, transport=httpx.ASGITransport(app=app))
    asyncio.run(client.enroll(invitation["pairing_id"], invitation["code"]))
    result = asyncio.run(client.heartbeat())
    assert result["state"] == "available"
    [registered] = registry.inventory()
    assert registered["instance_id"] == config.gateway_instance_id
    assert registered["state"] == "available"


def test_restart_uses_stored_credential_without_pairing_again(tmp_path):
    settings, config = recipient(tmp_path)
    first_stop = asyncio.Event()
    app, state, _ = manager(config, first_stop)
    transport = httpx.ASGITransport(app=app)
    asyncio.run(run(settings, config, pairing_id="a" * 32,
                    pairing_secret="s" * 32, stop_event=first_stop, transport=transport))
    second_stop = asyncio.Event()
    second_app, second_state, credential = manager(config, second_stop)
    # The second manager fixture must accept the credential issued by the first.
    async def handler(request: httpx.Request):
        assert request.headers["x-gateway-recipient-credential"] == credential
        second_stop.set()
        return httpx.Response(200, json={"schema": REGISTRY_SCHEMA,
            "instance_id": config.gateway_instance_id, "state": "available"})
    asyncio.run(run(settings, config, stop_event=second_stop,
                    transport=httpx.MockTransport(handler)))
    assert state["enrollments"] == 1
    assert second_state["enrollments"] == 0


def test_transient_manager_failure_reconnects_with_same_session(tmp_path):
    settings, config = recipient(tmp_path)
    stop = asyncio.Event()
    app, state, _ = manager(config, stop, fail_first_heartbeat=True)
    asyncio.run(run(settings, config, pairing_id="a" * 32,
                    pairing_secret="s" * 32, stop_event=stop,
                    transport=httpx.ASGITransport(app=app)))
    assert state["heartbeats"] == 2


def test_real_client_requires_https_and_invalid_enrollment_is_not_saved(tmp_path):
    settings, config = recipient(tmp_path)
    with pytest.raises(RecipientServiceError, match="HTTPS"):
        RecipientClient(settings, config)

    async def invalid(request: httpx.Request):
        return httpx.Response(200, json={"schema": REGISTRY_SCHEMA,
                                        "credential": "x" * 40})

    client = RecipientClient(settings, config, transport=httpx.MockTransport(invalid))
    with pytest.raises(RecipientServiceError, match="response"):
        asyncio.run(client.enroll("a" * 32, "s" * 32))
    assert not config.credential_file.exists()
