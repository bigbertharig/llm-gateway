from fastapi import FastAPI
from fastapi.testclient import TestClient

from llm_gateway.app import create_app
from llm_gateway.recipient_api import operator_router, recipient_router
from llm_gateway.recipient_registry import RecipientRegistry
from llm_gateway.settings import Settings


INSTANCE = "gateway_" + "2" * 32
SESSION = "session_" + "3" * 32


def descriptor():
    return {
        "schema": "gateway-recipient-descriptor/1",
        "identity": {
            "schema": "gateway-device-claim/1",
            "machine_id": "machine_" + "1" * 32,
            "gateway_instance_id": INSTANCE,
            "credential_id": "credential_" + "5" * 32,
            "credential_generation": 1,
        },
        "label": "Travel laptop",
        "role": "recipient",
        "capabilities": ["status"],
    }


def client(tmp_path):
    registry = RecipientRegistry(tmp_path / "recipients.db")
    app = FastAPI()
    app.include_router(operator_router(registry))
    app.include_router(recipient_router(registry))
    return TestClient(app)


def invite(http, **updates):
    body = {"schema": "gateway-recipient-invitation-request/1", "ttl_seconds": 300}
    body.update(updates)
    return http.post("/v1/manager/recipients/invitations", json=body)


def enroll(http, invitation):
    return http.post("/v1/recipients/enroll", json={
        "schema": "gateway-recipient-enrollment-request/1",
        "pairing_id": invitation["pairing_id"],
        "code": invitation["code"],
        "descriptor": descriptor(),
    })


def test_operator_invites_and_outbound_recipient_enrolls(tmp_path):
    with client(tmp_path) as http:
        invitation = invite(http)
        assert invitation.status_code == 200
        paired = enroll(http, invitation.json())
        assert paired.status_code == 200
        credential = paired.json()["credential"]

        inventory = http.get("/v1/manager/recipients")
        assert inventory.status_code == 200
        assert inventory.json() == {
            "schema": "gateway-recipient-inventory/1",
            "recipients": [{
                "machine_id": "machine_" + "1" * 32,
                "instance_id": INSTANCE,
                "label": "Travel laptop",
                "role": "recipient",
                "capabilities": ["status"],
                "state": "enrolled",
                "last_seen": None,
            }],
        }
        assert credential not in inventory.text


def test_heartbeat_requires_device_credential_and_revoke_denies_it(tmp_path):
    with client(tmp_path) as http:
        paired = enroll(http, invite(http).json()).json()
        body = {"schema": "gateway-recipient-heartbeat/1", "session_id": SESSION}
        url = f"/v1/recipients/{INSTANCE}/heartbeat"
        missing = http.post(url, json=body)
        assert missing.status_code == 401
        wrong = http.post(url, json=body,
                          headers={"X-Gateway-Recipient-Credential": "x" * 48})
        assert wrong.status_code == 401

        accepted = http.post(url, json=body, headers={
            "X-Gateway-Recipient-Credential": paired["credential"]})
        assert accepted.status_code == 200
        assert accepted.json()["state"] == "available"
        assert http.get("/v1/manager/recipients").json()["recipients"][0]["state"] == "available"

        revoked = http.delete(f"/v1/manager/recipients/{INSTANCE}")
        assert revoked.json()["revoked"] is True
        denied = http.post(url, json=body, headers={
            "X-Gateway-Recipient-Credential": paired["credential"]})
        assert denied.status_code == 401


def test_pairing_failure_translates_registry_status_without_leaking_code(tmp_path):
    with client(tmp_path) as http:
        invitation = invite(http).json()
        request = {
            "schema": "gateway-recipient-enrollment-request/1",
            "pairing_id": invitation["pairing_id"],
            "code": "x" * 32,
            "descriptor": descriptor(),
        }
        response = http.post("/v1/recipients/enroll", json=request)
        assert response.status_code == 403
        assert response.json()["error"]["type"] == "recipient_registry_error"
        assert invitation["code"] not in response.text


def test_request_contracts_are_exact_and_bounded(tmp_path):
    with client(tmp_path) as http:
        extra = invite(http, extra=True)
        assert extra.status_code == 400
        wrong_schema = invite(http, schema="wrong")
        assert wrong_schema.status_code == 400
        wrong_media = http.post(
            "/v1/manager/recipients/invitations",
            content=b'{}', headers={"Content-Type": "text/plain"},
        )
        assert wrong_media.status_code == 415
        duplicate = http.post(
            "/v1/manager/recipients/invitations",
            content=(b'{"schema":"gateway-recipient-invitation-request/1",'
                     b'"ttl_seconds":300,"ttl_seconds":20}'),
            headers={"Content-Type": "application/json"},
        )
        assert duplicate.status_code == 400
        too_large = http.post(
            "/v1/manager/recipients/invitations",
            content=b"{" + b" " * 1024 + b"}",
            headers={"Content-Type": "application/json"},
        )
        assert too_large.status_code == 413


def test_operator_and_recipient_methods_are_not_interchangeable(tmp_path):
    with client(tmp_path) as http:
        assert http.post("/v1/recipients/invitations", json={}).status_code == 404
        assert http.get("/v1/recipients").status_code == 404
        assert http.post("/v1/manager/recipients/enroll", json={}).status_code == 405
        assert http.post(f"/v1/manager/recipients/{INSTANCE}/heartbeat", json={}).status_code == 404


def test_gateway_wires_recipient_registry_into_authenticated_fleet(tmp_path, monkeypatch):
    monkeypatch.setenv("GATEWAY_RECIPIENT_DB", str(tmp_path / "recipients.db"))
    monkeypatch.setenv("GATEWAY_FLEET_DISCOVERY", "0")
    monkeypatch.setenv("CHAT_DATA_ROOT", str(tmp_path / "chat"))
    settings = Settings(model_prefix="fixture", bind="127.0.0.1", port=0,
                        start_timeout_seconds=1, request_timeout_seconds=1,
                        api_keys=("operator-key",), device_role="manager")
    headers = {"Authorization": "Bearer operator-key"}
    with TestClient(create_app(settings)) as http:
        assert http.get("/v1/manager/recipients").status_code == 401
        invitation = http.post("/v1/manager/recipients/invitations", headers=headers, json={
            "schema": "gateway-recipient-invitation-request/1", "ttl_seconds": 300})
        paired = http.post("/v1/recipients/enroll", headers=headers, json={
            "schema": "gateway-recipient-enrollment-request/1",
            "pairing_id": invitation.json()["pairing_id"],
            "code": invitation.json()["code"], "descriptor": descriptor()})
        heartbeat = http.post(f"/v1/recipients/{INSTANCE}/heartbeat", headers={
            **headers, "X-Gateway-Recipient-Credential": paired.json()["credential"]}, json={
                "schema": "gateway-recipient-heartbeat/1", "session_id": SESSION})
        assert heartbeat.status_code == 200
        fleet = http.get("/dashboard/api/fleet", headers=headers).json()
        assert fleet["recipients"][0]["instance_id"] == INSTANCE
        assert fleet["recipients"][0]["state"] == "available"
