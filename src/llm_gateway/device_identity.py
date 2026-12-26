"""Gateway-owned local machine, installation, and capability identities."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import secrets
import tempfile


SCHEMA = "gateway-device-directory/1"
CLAIM_SCHEMA = "gateway-device-claim/1"
_ID = re.compile(r"(?:machine|gateway|capability|credential)_[0-9a-f]{32}")
_KIND = re.compile(r"[a-z][a-z0-9_.-]{0,63}")
_GROUP = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}")
_TARGETS = frozenset({"machine", "gateway", "capability"})


class DeviceIdentityError(ValueError):
    pass


class DeviceIdentityConflict(DeviceIdentityError):
    pass


def _new_id(kind: str) -> str:
    return f"{kind}_{secrets.token_hex(16)}"


def _text(value: object, field: str, *, maximum: int = 120, empty: bool = False) -> str:
    if (not isinstance(value, str) or len(value) > maximum or (not empty and not value.strip())
            or any(ord(character) < 32 or ord(character) == 127 for character in value)):
        raise DeviceIdentityError(f"Invalid {field}")
    return value.strip()


def _identifier(value: object, kind: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value) or not value.startswith(kind + "_"):
        raise DeviceIdentityError(f"Invalid {kind} identity")
    return value


@contextmanager
def _locked(path: Path):
    """Serialize writers with the platform's advisory file lock."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock = path.with_name(path.name + ".lock")
    with lock.open("a+b") as stream:
        try:
            os.chmod(lock, 0o600)
        except OSError:
            pass
        if os.name == "nt":  # pragma: no cover - exercised by Windows acceptance
            import msvcrt
            if stream.seek(0, os.SEEK_END) == 0:
                stream.write(b"0")
                stream.flush()
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":  # pragma: no cover - exercised by Windows acceptance
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _write(path: Path, document: dict) -> None:
    encoded = json.dumps(document, sort_keys=True, indent=2) + "\n"
    temporary = None
    try:
        fd, temporary = tempfile.mkstemp(prefix=".device-identity-", dir=path.parent)
        if hasattr(os, "fchmod"):
            os.fchmod(fd, 0o600)
        else:  # pragma: no cover - Windows inherits the protected directory ACL
            os.chmod(temporary, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        temporary = None
        try:
            directory = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        except OSError:
            pass
    finally:
        if temporary is not None:
            Path(temporary).unlink(missing_ok=True)


def _read(path: Path) -> dict:
    try:
        stat = path.stat()
        if stat.st_size > 1024 * 1024:
            raise DeviceIdentityError("Device identity directory is too large")
        if os.name != "nt" and stat.st_mode & 0o077:
            raise DeviceIdentityError("Device identity directory must be owner-private")
        value = json.loads(path.read_text(encoding="utf-8"))
    except DeviceIdentityError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise DeviceIdentityError("Cannot read device identity directory") from exc
    return validate_directory(value)


def _exact(value: object, keys: set[str], field: str) -> dict:
    if not isinstance(value, dict) or set(value) != keys:
        raise DeviceIdentityError(f"Invalid {field}")
    return value


def validate_directory(value: object) -> dict:
    document = _exact(value, {"schema", "machine", "gateway_instances",
                              "capability_instances", "bindings"}, "device directory")
    if document["schema"] != SCHEMA:
        raise DeviceIdentityError("Unsupported device identity directory")
    machine = _exact(document["machine"], {"id", "label", "groups"}, "machine")
    machine_id = _identifier(machine["id"], "machine")
    _text(machine["label"], "machine label")
    groups = machine["groups"]
    if (not isinstance(groups, list) or len(groups) > 64
            or any(not isinstance(group, str) or not _GROUP.fullmatch(group)
                                            for group in groups)
            or len(groups) != len(set(groups)) or groups != sorted(groups)):
        raise DeviceIdentityError("Invalid machine groups")

    gateways = document["gateway_instances"]
    if not isinstance(gateways, dict) or len(gateways) > 256:
        raise DeviceIdentityError("Invalid Gateway instances")
    credential_ids = set()
    for key, raw in gateways.items():
        gateway_id = _identifier(key, "gateway")
        item = _exact(raw, {"id", "label", "credential_id", "credential_generation"},
                      "Gateway instance")
        if item["id"] != gateway_id:
            raise DeviceIdentityError("Gateway instance key differs from its identity")
        _text(item["label"], "Gateway label")
        credential = _identifier(item["credential_id"], "credential")
        if credential in credential_ids:
            raise DeviceIdentityConflict("Credential identity belongs to multiple Gateway instances")
        credential_ids.add(credential)
        if type(item["credential_generation"]) is not int or item["credential_generation"] < 1:
            raise DeviceIdentityError("Invalid credential generation")

    capabilities = document["capability_instances"]
    if not isinstance(capabilities, dict) or len(capabilities) > 1024:
        raise DeviceIdentityError("Invalid capability instances")
    for key, raw in capabilities.items():
        capability_id = _identifier(key, "capability")
        item = _exact(raw, {"id", "kind", "label", "provider_gateway_id"},
                      "capability instance")
        if item["id"] != capability_id:
            raise DeviceIdentityError("Capability instance key differs from its identity")
        if not isinstance(item["kind"], str) or not _KIND.fullmatch(item["kind"]):
            raise DeviceIdentityError("Invalid capability kind")
        _text(item["label"], "capability label")
        provider = item["provider_gateway_id"]
        if provider is not None and provider not in gateways:
            raise DeviceIdentityError("Capability provider is not a local Gateway instance")

    bindings = document["bindings"]
    if not isinstance(bindings, list) or len(bindings) > 4096:
        raise DeviceIdentityError("Invalid service bindings")
    seen = {}
    targets = {"machine": {machine_id}, "gateway": set(gateways),
               "capability": set(capabilities)}
    for raw in bindings:
        item = _exact(raw, {"authority", "external_id", "target_type", "target_id"},
                      "service binding")
        authority = item["authority"]
        if not isinstance(authority, str) or not _KIND.fullmatch(authority):
            raise DeviceIdentityError("Invalid binding authority")
        external_id = _text(item["external_id"], "external service identity", maximum=256)
        target_type = item["target_type"]
        if target_type not in _TARGETS or item["target_id"] not in targets[target_type]:
            raise DeviceIdentityError("Binding target is not local")
        identity = authority, external_id
        target = target_type, item["target_id"]
        if identity in seen and seen[identity] != target:
            raise DeviceIdentityConflict("External service identity has conflicting bindings")
        if identity in seen:
            raise DeviceIdentityError("Duplicate service binding")
        seen[identity] = target
    return json.loads(json.dumps(document))


def validate_claim(value: object) -> dict:
    claim = _exact(value, {"schema", "machine_id", "gateway_instance_id",
                           "credential_id", "credential_generation"}, "identity claim")
    if claim["schema"] != CLAIM_SCHEMA:
        raise DeviceIdentityError("Unsupported identity claim")
    _identifier(claim["machine_id"], "machine")
    _identifier(claim["gateway_instance_id"], "gateway")
    _identifier(claim["credential_id"], "credential")
    if type(claim["credential_generation"]) is not int or claim["credential_generation"] < 1:
        raise DeviceIdentityError("Invalid credential generation")
    return dict(claim)


def compare_claims(known: object, presented: object) -> None:
    """Reject identity reuse or stale cloned-installation credentials."""
    expected, actual = validate_claim(known), validate_claim(presented)
    if expected["gateway_instance_id"] != actual["gateway_instance_id"]:
        if expected["credential_id"] == actual["credential_id"]:
            raise DeviceIdentityConflict("Credential identity was reused by another Gateway")
        return
    if expected["machine_id"] != actual["machine_id"]:
        raise DeviceIdentityConflict("Gateway instance moved to a different machine identity")
    if actual["credential_generation"] < expected["credential_generation"]:
        raise DeviceIdentityConflict("Gateway presented a stale cloned credential")
    if (actual["credential_generation"] == expected["credential_generation"]
            and actual["credential_id"] != expected["credential_id"]):
        raise DeviceIdentityConflict("Gateway credential differs at the same generation")


class DeviceIdentityDirectory:
    def __init__(self, path: str | Path):
        self.path = Path(path)

    @classmethod
    def create(cls, path: str | Path, *, machine_label: str,
               groups=(), gateway_label: str = "Gateway") -> tuple["DeviceIdentityDirectory", str]:
        target = Path(path)
        machine = {"id": _new_id("machine"), "label": _text(machine_label, "machine label"),
                   "groups": sorted({_group(group) for group in groups})}
        gateway_id = _new_id("gateway")
        gateway = {"id": gateway_id, "label": _text(gateway_label, "Gateway label"),
                   "credential_id": _new_id("credential"), "credential_generation": 1}
        document = {"schema": SCHEMA, "machine": machine,
                    "gateway_instances": {gateway_id: gateway},
                    "capability_instances": {}, "bindings": []}
        validate_directory(document)
        with _locked(target):
            if target.exists():
                raise FileExistsError(target)
            _write(target, document)
        return cls(target), gateway_id

    def read(self) -> dict:
        return _read(self.path)

    def _mutate(self, change):
        with _locked(self.path):
            document = _read(self.path)
            result = change(document)
            validate_directory(document)
            _write(self.path, document)
            return result

    def add_gateway_instance(self, label: str) -> str:
        def change(document):
            gateway_id = _new_id("gateway")
            document["gateway_instances"][gateway_id] = {
                "id": gateway_id, "label": _text(label, "Gateway label"),
                "credential_id": _new_id("credential"), "credential_generation": 1}
            return gateway_id
        return self._mutate(change)

    def update_machine_metadata(self, *, label: str, groups=()) -> None:
        clean_label = _text(label, "machine label")
        clean_groups = sorted({_group(group) for group in groups})
        def change(document):
            document["machine"]["label"] = clean_label
            document["machine"]["groups"] = clean_groups
        self._mutate(change)

    def add_capability(self, kind: str, label: str, *, provider_gateway_id: str | None) -> str:
        if not isinstance(kind, str) or not _KIND.fullmatch(kind):
            raise DeviceIdentityError("Invalid capability kind")
        def change(document):
            if provider_gateway_id is not None and provider_gateway_id not in document["gateway_instances"]:
                raise DeviceIdentityError("Capability provider is not a local Gateway instance")
            capability_id = _new_id("capability")
            document["capability_instances"][capability_id] = {
                "id": capability_id, "kind": kind,
                "label": _text(label, "capability label"),
                "provider_gateway_id": provider_gateway_id}
            return capability_id
        return self._mutate(change)

    def bind(self, authority: str, external_id: str, target_type: str, target_id: str) -> None:
        def change(document):
            candidate = {"authority": authority, "external_id": external_id,
                         "target_type": target_type, "target_id": target_id}
            for item in document["bindings"]:
                if (item["authority"], item["external_id"]) == (authority, external_id):
                    if item == candidate:
                        return
                    raise DeviceIdentityConflict("External service identity has conflicting bindings")
            document["bindings"].append(candidate)
        self._mutate(change)

    def rotate_gateway_credential(self, gateway_id: str) -> dict:
        def change(document):
            try:
                gateway = document["gateway_instances"][gateway_id]
            except KeyError as exc:
                raise DeviceIdentityError("Unknown Gateway instance") from exc
            gateway["credential_generation"] += 1
            gateway["credential_id"] = _new_id("credential")
            return self.claim(gateway_id, document=document)
        return self._mutate(change)

    def claim(self, gateway_id: str, *, document: dict | None = None) -> dict:
        source = document if document is not None else self.read()
        try:
            gateway = source["gateway_instances"][gateway_id]
        except KeyError as exc:
            raise DeviceIdentityError("Unknown Gateway instance") from exc
        return {"schema": CLAIM_SCHEMA, "machine_id": source["machine"]["id"],
                "gateway_instance_id": gateway_id, "credential_id": gateway["credential_id"],
                "credential_generation": gateway["credential_generation"]}


def _group(value: object) -> str:
    if not isinstance(value, str) or not _GROUP.fullmatch(value):
        raise DeviceIdentityError("Invalid machine group")
    return value
