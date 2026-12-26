"""Small manager-side registry for outbound Gateway recipients.

This is deliberately separate from Fleet workers and Orchestration nodes.  It
owns pairing credentials and connection state, but no workload placement.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time

from .device_identity import CLAIM_SCHEMA, compare_claims, validate_claim

PAIRING_SCHEMA = "gateway-recipient-pairing/1"
DESCRIPTOR_SCHEMA = "gateway-recipient-descriptor/1"
REGISTRY_SCHEMA = "gateway-recipient-registry/1"
TOKEN_IDENTITY = re.compile(r"[a-f0-9]{32}")
GATEWAY_IDENTITY = re.compile(r"gateway_[a-f0-9]{32}")
SESSION_IDENTITY = re.compile(r"session_[a-f0-9]{32}")
ROLES = frozenset({"recipient", "hybrid"})
CAPABILITIES = frozenset({"status"})


class RecipientRegistryError(ValueError):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def _token_identity(value: object, field: str) -> str:
    if not isinstance(value, str) or not TOKEN_IDENTITY.fullmatch(value):
        raise RecipientRegistryError(400, f"invalid {field}")
    return value


def _label(value: object) -> str:
    if (not isinstance(value, str) or not value.strip() or len(value) > 120
            or any(ord(character) < 32 for character in value)):
        raise RecipientRegistryError(400, "invalid recipient label")
    return value.strip()


def validate_descriptor(value: object) -> dict:
    if not isinstance(value, dict) or value.get("schema") != DESCRIPTOR_SCHEMA:
        raise RecipientRegistryError(400, "unsupported recipient descriptor")
    if set(value) != {"schema", "identity", "label", "role", "capabilities"}:
        raise RecipientRegistryError(400, "recipient descriptor fields differ from the contract")
    try:
        identity = validate_claim(value["identity"])
    except ValueError as exc:
        raise RecipientRegistryError(400, str(exc)) from exc
    label, role, capabilities = value["label"], value["role"], value["capabilities"]
    label = _label(label)
    if role not in ROLES:
        raise RecipientRegistryError(400, "recipient connection requires recipient or hybrid role")
    if (not isinstance(capabilities, list)
            or any(not isinstance(item, str) or item not in CAPABILITIES for item in capabilities)
            or len(set(capabilities)) != len(capabilities)):
        raise RecipientRegistryError(400, "invalid recipient capabilities")
    return {"schema": DESCRIPTOR_SCHEMA, "identity": identity,
            "machine_id": identity["machine_id"],
            "instance_id": identity["gateway_instance_id"],
            "label": label, "role": role,
            "capabilities": sorted(capabilities)}


class RecipientRegistry:
    """Pair recipients and derive availability from authenticated check-ins."""

    def __init__(self, path: str | Path, *, clock=time.time, heartbeat_ttl: float = 45):
        if heartbeat_ttl <= 0:
            raise ValueError("heartbeat_ttl must be positive")
        self.path = str(path)
        self.clock = clock
        self.heartbeat_ttl = heartbeat_ttl
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS recipient_pairings (
                    id TEXT PRIMARY KEY, code_hash TEXT NOT NULL, expires REAL NOT NULL,
                    consumed REAL);
                CREATE TABLE IF NOT EXISTS recipients (
                    instance_id TEXT PRIMARY KEY, machine_id TEXT NOT NULL,
                    credential_id TEXT NOT NULL, credential_generation INTEGER NOT NULL,
                    label TEXT NOT NULL, role TEXT NOT NULL, capabilities TEXT NOT NULL,
                    credential_hash TEXT NOT NULL, state TEXT NOT NULL,
                    session_id TEXT, last_seen REAL);
                CREATE INDEX IF NOT EXISTS recipients_machine ON recipients(machine_id);
            """)
        if os.name != "nt":
            os.chmod(self.path, 0o600)

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=10000")
        try:
            yield db
            if db.in_transaction:
                db.commit()
        except BaseException:
            if db.in_transaction:
                db.rollback()
            raise
        finally:
            db.close()

    def invite(self, *, ttl: float = 300) -> dict:
        if type(ttl) not in (int, float) or not 1 <= ttl <= 900:
            raise RecipientRegistryError(400, "pairing lifetime must be 1 through 900 seconds")
        pairing_id, code = secrets.token_hex(16), secrets.token_urlsafe(24)
        expires = self.clock() + ttl
        with self._db() as db:
            db.execute("INSERT INTO recipient_pairings(id,code_hash,expires) VALUES (?,?,?)",
                       (pairing_id, _digest(code), expires))
        return {"schema": PAIRING_SCHEMA, "pairing_id": pairing_id,
                "code": code, "expires_at": expires}

    def enroll(self, pairing_id: str, code: str, descriptor: object) -> dict:
        pairing_id = _token_identity(pairing_id, "pairing identity")
        if not isinstance(code, str) or not code.isascii() or len(code) < 24:
            raise RecipientRegistryError(403, "invalid pairing code")
        recipient = validate_descriptor(descriptor)
        credential = secrets.token_urlsafe(36)
        now = self.clock()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            pairing = db.execute("SELECT * FROM recipient_pairings WHERE id=?", (pairing_id,)).fetchone()
            if (pairing is None or pairing["consumed"] is not None or pairing["expires"] < now
                    or not hmac.compare_digest(pairing["code_hash"], _digest(code))):
                raise RecipientRegistryError(403, "pairing is invalid, expired, or already used")
            existing = db.execute("SELECT * FROM recipients WHERE instance_id=?",
                                  (recipient["instance_id"],)).fetchone()
            if existing is not None:
                known = {"schema": CLAIM_SCHEMA, "machine_id": existing["machine_id"],
                         "gateway_instance_id": existing["instance_id"],
                         "credential_id": existing["credential_id"],
                         "credential_generation": existing["credential_generation"]}
                try:
                    compare_claims(known, recipient["identity"])
                except ValueError as exc:
                    raise RecipientRegistryError(409, str(exc)) from exc
            db.execute("UPDATE recipient_pairings SET consumed=? WHERE id=?", (now, pairing_id))
            db.execute("""
                INSERT INTO recipients(instance_id,machine_id,credential_id,credential_generation,
                                       label,role,capabilities,
                                       credential_hash,state,session_id,last_seen)
                VALUES (?,?,?,?,?,?,?,?,'enrolled',NULL,NULL)
                ON CONFLICT(instance_id) DO UPDATE SET
                    credential_id=excluded.credential_id,
                    credential_generation=excluded.credential_generation,
                    label=excluded.label, role=excluded.role,
                    capabilities=excluded.capabilities,
                    credential_hash=excluded.credential_hash,
                    state='enrolled', session_id=NULL, last_seen=NULL
            """, (recipient["instance_id"], recipient["machine_id"],
                  recipient["identity"]["credential_id"],
                  recipient["identity"]["credential_generation"], recipient["label"],
                  recipient["role"], json.dumps(recipient["capabilities"]), _digest(credential)))
        return {"schema": REGISTRY_SCHEMA, "instance_id": recipient["instance_id"],
                "credential": credential, "state": "enrolled"}

    def _authenticated(self, db, instance_id: str, credential: str):
        if not isinstance(instance_id, str) or not GATEWAY_IDENTITY.fullmatch(instance_id):
            raise RecipientRegistryError(400, "invalid Gateway instance identity")
        if not isinstance(credential, str) or not credential.isascii() or len(credential) < 32:
            raise RecipientRegistryError(401, "invalid recipient credential")
        row = db.execute("SELECT * FROM recipients WHERE instance_id=?", (instance_id,)).fetchone()
        if (row is None or row["state"] == "revoked"
                or not hmac.compare_digest(row["credential_hash"], _digest(credential))):
            raise RecipientRegistryError(401, "invalid recipient credential")
        return row

    def heartbeat(self, instance_id: str, credential: str, session_id: str) -> dict:
        if not isinstance(session_id, str) or not SESSION_IDENTITY.fullmatch(session_id):
            raise RecipientRegistryError(400, "invalid recipient session identity")
        now = self.clock()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self._authenticated(db, instance_id, credential)
            if (row["session_id"] and row["session_id"] != session_id
                    and row["last_seen"] is not None
                    and row["last_seen"] >= now - self.heartbeat_ttl):
                raise RecipientRegistryError(409, "Gateway instance is active in another session")
            db.execute("UPDATE recipients SET session_id=?,last_seen=?,state='enrolled' WHERE instance_id=?",
                       (session_id, now, instance_id))
        return {"schema": REGISTRY_SCHEMA, "instance_id": instance_id,
                "state": "available", "observed_at": now}

    def rename(self, instance_id: str, credential: str, label: str) -> None:
        descriptor_label = _label(label)
        with self._db() as db:
            self._authenticated(db, instance_id, credential)
            db.execute("UPDATE recipients SET label=? WHERE instance_id=?",
                       (descriptor_label, instance_id))

    def revoke(self, instance_id: str) -> bool:
        if not isinstance(instance_id, str) or not GATEWAY_IDENTITY.fullmatch(instance_id):
            raise RecipientRegistryError(400, "invalid Gateway instance identity")
        with self._db() as db:
            changed = db.execute(
                "UPDATE recipients SET state='revoked',session_id=NULL,last_seen=NULL "
                "WHERE instance_id=? AND state!='revoked'", (instance_id,)).rowcount
        return bool(changed)

    def inventory(self) -> list[dict]:
        now = self.clock()
        with self._db() as db:
            rows = db.execute("SELECT * FROM recipients ORDER BY label,instance_id").fetchall()
        result = []
        for row in rows:
            if row["state"] == "revoked":
                state = "revoked"
            elif row["last_seen"] is None:
                state = "enrolled"
            elif row["last_seen"] < now - self.heartbeat_ttl:
                state = "unavailable"
            else:
                state = "available"
            result.append({"machine_id": row["machine_id"], "instance_id": row["instance_id"],
                           "label": row["label"], "role": row["role"],
                           "capabilities": json.loads(row["capabilities"]), "state": state,
                           "last_seen": row["last_seen"]})
        return result
