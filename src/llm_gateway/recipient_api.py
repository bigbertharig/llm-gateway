"""HTTP boundary for manager-owned enrollment and recipient check-ins.

Operator routes remain behind Gateway's normal bearer authentication. Recipient
routes use the one-time pairing code for enrollment and the issued per-device
credential for later check-ins. They never expose grant or lease mutation.
"""
from __future__ import annotations

import json

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .recipient_registry import RecipientRegistry, RecipientRegistryError


INVITATION_REQUEST_SCHEMA = "gateway-recipient-invitation-request/1"
ENROLLMENT_REQUEST_SCHEMA = "gateway-recipient-enrollment-request/1"
HEARTBEAT_SCHEMA = "gateway-recipient-heartbeat/1"
INVENTORY_SCHEMA = "gateway-recipient-inventory/1"
REVOCATION_SCHEMA = "gateway-recipient-revocation/1"
CREDENTIAL_HEADER = "X-Gateway-Recipient-Credential"


class _RequestError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _response_error(status: int, message: str) -> JSONResponse:
    return JSONResponse(
        {"error": {"message": message, "type": "recipient_registry_error", "code": status}},
        status_code=status,
    )


def _pairs(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise _RequestError(400, "JSON object contains a duplicate field")
        value[key] = item
    return value


async def _body(request: Request, *, limit: int, fields: set[str], schema: str) -> dict:
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        raise _RequestError(415, "Content-Type must be application/json")
    declared = request.headers.get("content-length")
    if declared:
        try:
            length = int(declared)
            if length < 0:
                raise _RequestError(400, "Invalid Content-Length")
            if length > limit:
                raise _RequestError(413, "Request body is too large")
        except ValueError as exc:
            raise _RequestError(400, "Invalid Content-Length") from exc
    payload = bytearray()
    async for chunk in request.stream():
        payload.extend(chunk)
        if len(payload) > limit:
            raise _RequestError(413, "Request body is too large")
    try:
        value = json.loads(payload, object_pairs_hook=_pairs)
    except _RequestError:
        raise
    except (UnicodeError, ValueError, TypeError) as exc:
        raise _RequestError(400, "Request body must be valid JSON") from exc
    if not isinstance(value, dict) or set(value) != fields or value.get("schema") != schema:
        raise _RequestError(400, "Request fields differ from the contract")
    return value


def _credential(request: Request) -> str:
    credential = request.headers.get(CREDENTIAL_HEADER, "")
    if (not credential.isascii() or not 32 <= len(credential) <= 128
            or any(character.isspace() for character in credential)):
        raise _RequestError(401, "Invalid recipient credential")
    return credential


def operator_router(registry: RecipientRegistry) -> APIRouter:
    """Create routes that must remain under normal Gateway operator auth."""
    api = APIRouter(prefix="/v1/manager/recipients", tags=["recipient-operator"])

    @api.post("/invitations")
    async def invite(request: Request):
        async def action():
            body = await _body(
                request, limit=1024,
                fields={"schema", "ttl_seconds"}, schema=INVITATION_REQUEST_SCHEMA,
            )
            return registry.invite(ttl=body["ttl_seconds"])

        try:
            return await action()
        except (RecipientRegistryError, _RequestError) as exc:
            return _response_error(exc.status, str(exc))

    @api.get("")
    def inventory():
        try:
            return {"schema": INVENTORY_SCHEMA, "recipients": registry.inventory()}
        except RecipientRegistryError as exc:
            return _response_error(exc.status, str(exc))

    @api.delete("/{instance_id}")
    def revoke(instance_id: str):
        try:
            return {"schema": REVOCATION_SCHEMA, "instance_id": instance_id,
                    "revoked": registry.revoke(instance_id)}
        except RecipientRegistryError as exc:
            return _response_error(exc.status, str(exc))

    return api


def recipient_router(registry: RecipientRegistry) -> APIRouter:
    """Create pairing and device-authenticated routes for outbound recipients."""
    api = APIRouter(prefix="/v1/recipients", tags=["recipient-device"])

    @api.post("/enroll")
    async def enroll(request: Request):
        try:
            body = await _body(
                request, limit=8192,
                fields={"schema", "pairing_id", "code", "descriptor"},
                schema=ENROLLMENT_REQUEST_SCHEMA,
            )
            return registry.enroll(body["pairing_id"], body["code"], body["descriptor"])
        except (RecipientRegistryError, _RequestError) as exc:
            return _response_error(exc.status, str(exc))

    @api.post("/{instance_id}/heartbeat")
    async def heartbeat(instance_id: str, request: Request):
        try:
            credential = _credential(request)
            body = await _body(
                request, limit=1024,
                fields={"schema", "session_id"}, schema=HEARTBEAT_SCHEMA,
            )
            return registry.heartbeat(instance_id, credential, body["session_id"])
        except (RecipientRegistryError, _RequestError) as exc:
            return _response_error(exc.status, str(exc))

    return api
