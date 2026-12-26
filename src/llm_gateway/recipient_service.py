"""Outbound-only recipient enrollment and heartbeat client."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
import os
from pathlib import Path
import secrets
import signal
import tempfile
from urllib.parse import urlsplit

import httpx

from .device_identity import DeviceIdentityDirectory
from .recipient_registry import DESCRIPTOR_SCHEMA, REGISTRY_SCHEMA
from .settings import Settings, device_role_directions

CREDENTIAL_SCHEMA = "gateway-recipient-credential/1"
ENROLLMENT_REQUEST_SCHEMA = "gateway-recipient-enrollment-request/1"
HEARTBEAT_SCHEMA = "gateway-recipient-heartbeat/1"


class RecipientServiceError(RuntimeError):
    pass


class RecipientConnectionError(RecipientServiceError):
    pass


@dataclass(frozen=True)
class RecipientConfig:
    identity_file: Path
    gateway_instance_id: str
    manager_url: str
    credential_file: Path
    heartbeat_seconds: float = 15

    def validate(self, *, test_transport: bool = False) -> None:
        if (not isinstance(self.gateway_instance_id, str)
                or not self.gateway_instance_id.startswith("gateway_")
                or len(self.gateway_instance_id) != 40):
            raise RecipientServiceError("Invalid recipient Gateway instance identity")
        parsed = urlsplit(self.manager_url)
        allowed_scheme = parsed.scheme == "https" or (test_transport and parsed.scheme == "http")
        if (not allowed_scheme or not parsed.hostname or parsed.username is not None
                or parsed.password is not None or parsed.query or parsed.fragment
                or parsed.path.rstrip("/") not in ("/mobile/api", "/v1")):
            raise RecipientServiceError("Recipient manager URL must be an HTTPS API endpoint")
        if type(self.heartbeat_seconds) not in (int, float) or self.heartbeat_seconds <= 0:
            raise RecipientServiceError("Recipient heartbeat interval must be positive")


def _credential_document(path: Path, instance_id: str) -> dict | None:
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    if stat.st_size > 4096 or (os.name != "nt" and stat.st_mode & 0o077):
        raise RecipientServiceError("Recipient credential file must be small and owner-private")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RecipientServiceError("Cannot read recipient credential") from exc
    if (not isinstance(value, dict) or set(value) != {"schema", "instance_id", "credential"}
            or value.get("schema") != CREDENTIAL_SCHEMA
            or value.get("instance_id") != instance_id
            or not isinstance(value.get("credential"), str)
            or not value["credential"].isascii() or len(value["credential"]) < 32):
        raise RecipientServiceError("Recipient credential does not match this Gateway instance")
    return value


def _store_credential(path: Path, instance_id: str, credential: str) -> None:
    document = {"schema": CREDENTIAL_SCHEMA, "instance_id": instance_id,
                "credential": credential}
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = None
    try:
        fd, temporary = tempfile.mkstemp(prefix=".recipient-credential-", dir=path.parent)
        if hasattr(os, "fchmod"):
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(document, stream, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError as exc:
            raise RecipientServiceError("Recipient credential already exists") from exc
    finally:
        if temporary is not None:
            Path(temporary).unlink(missing_ok=True)


class RecipientClient:
    def __init__(self, settings: Settings, config: RecipientConfig, *, transport=None):
        if "receive" not in device_role_directions(settings.device_role):
            raise RecipientServiceError("Recipient client requires the recipient or hybrid role")
        config.validate(test_transport=transport is not None)
        self.settings = settings
        self.config = config
        self.transport = transport
        self.directory = DeviceIdentityDirectory(config.identity_file)
        document = self.directory.read()
        if config.gateway_instance_id not in document["gateway_instances"]:
            raise RecipientServiceError("Gateway instance is absent from the device identity file")
        self.descriptor = {
            "schema": DESCRIPTOR_SCHEMA,
            "identity": self.directory.claim(config.gateway_instance_id),
            "label": document["machine"]["label"],
            "role": settings.device_role,
            "capabilities": list(settings.offered_device_capabilities),
        }
        self.session_id = "session_" + secrets.token_hex(16)

    async def _post(self, path: str, *, body: dict, credential: str | None = None) -> dict:
        parsed = urlsplit(self.config.manager_url)
        headers = {"Origin": f"{parsed.scheme}://{parsed.netloc}",
                   "Sec-Fetch-Site": "same-origin"}
        if credential:
            headers["X-Gateway-Recipient-Credential"] = credential
        try:
            async with httpx.AsyncClient(
                    base_url=self.config.manager_url + "/", transport=self.transport,
                    timeout=15, follow_redirects=False) as client:
                response = await client.post(path, json=body, headers=headers)
        except httpx.HTTPError as exc:
            raise RecipientConnectionError("Recipient manager connection failed") from exc
        if len(response.content) > 65536:
            raise RecipientServiceError("Recipient manager response is too large")
        if response.status_code >= 400:
            if response.status_code >= 500:
                raise RecipientConnectionError("Recipient manager is unavailable")
            raise RecipientServiceError("Recipient manager rejected the request")
        try:
            value = response.json()
        except ValueError as exc:
            raise RecipientServiceError("Recipient manager returned invalid JSON") from exc
        if not isinstance(value, dict):
            raise RecipientServiceError("Recipient manager returned an invalid response")
        return value

    async def enroll(self, pairing_id: str, pairing_secret: str) -> None:
        if _credential_document(self.config.credential_file,
                                self.config.gateway_instance_id) is not None:
            raise RecipientServiceError("Recipient is already enrolled")
        if (not isinstance(pairing_id, str) or len(pairing_id) != 32
                or any(character not in "0123456789abcdef" for character in pairing_id)
                or not isinstance(pairing_secret, str) or not pairing_secret.isascii()
                or len(pairing_secret) < 24):
            raise RecipientServiceError("Invalid one-time pairing values")
        value = await self._post("recipients/enroll", body={
            "schema": ENROLLMENT_REQUEST_SCHEMA,
            "pairing_id": pairing_id, "code": pairing_secret,
            "descriptor": self.descriptor})
        credential = value.get("credential")
        if (value.get("schema") != REGISTRY_SCHEMA
                or value.get("instance_id") != self.config.gateway_instance_id
                or value.get("state") != "enrolled"
                or not isinstance(credential, str) or not credential.isascii()
                or len(credential) < 32):
            raise RecipientServiceError("Recipient enrollment response is invalid")
        _store_credential(self.config.credential_file,
                          self.config.gateway_instance_id, credential)

    async def heartbeat(self) -> dict:
        stored = _credential_document(self.config.credential_file,
                                      self.config.gateway_instance_id)
        if stored is None:
            raise RecipientServiceError("Recipient is not enrolled")
        value = await self._post(
            f"recipients/{self.config.gateway_instance_id}/heartbeat",
            body={"schema": HEARTBEAT_SCHEMA, "session_id": self.session_id},
            credential=stored["credential"])
        if (value.get("schema") != REGISTRY_SCHEMA
                or value.get("instance_id") != self.config.gateway_instance_id
                or value.get("state") != "available"):
            raise RecipientServiceError("Recipient heartbeat response is invalid")
        return value


async def run(settings: Settings, config: RecipientConfig, *, pairing_id: str | None = None,
              pairing_secret: str | None = None, stop_event: asyncio.Event | None = None,
              transport=None) -> None:
    client = RecipientClient(settings, config, transport=transport)
    if _credential_document(config.credential_file, config.gateway_instance_id) is None:
        if pairing_id is None or pairing_secret is None:
            raise RecipientServiceError("Recipient enrollment requires one-time pairing values")
        await client.enroll(pairing_id, pairing_secret)
    stop = stop_event or asyncio.Event()
    if stop_event is None:
        loop = asyncio.get_running_loop()
        for name in ("SIGINT", "SIGTERM"):
            signum = getattr(signal, name, None)
            if signum is None:
                continue
            try:
                loop.add_signal_handler(signum, stop.set)
            except (NotImplementedError, RuntimeError):
                pass
    while not stop.is_set():
        try:
            await client.heartbeat()
        except RecipientConnectionError:
            pass
        try:
            await asyncio.wait_for(stop.wait(), timeout=config.heartbeat_seconds)
        except TimeoutError:
            pass
