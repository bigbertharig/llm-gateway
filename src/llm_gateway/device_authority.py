"""Recipient-owned grants, fenced leases, and operation receipts.

This module is intentionally transport-neutral.  A manager may request authority,
but only the recipient's local operator can create grants or change the local
capability ceiling.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from uuid import uuid4


SCHEMA = "gateway-device-authority/1"
LOCAL_OPERATOR = object()
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
_ACTION = re.compile(r"[a-z][a-z0-9_.-]{0,79}")


class AuthorityError(Exception):
    def __init__(self, status: int, message: str, kind: str):
        super().__init__(message)
        self.status = status
        self.kind = kind


class DeviceAuthority:
    """Persistent authority owned by one recipient installation.

    Constructing the store represents a recipient service start. Any lease left
    active by an earlier process is invalidated and fenced before use.
    """

    def __init__(self, path: str | Path, *, clock=time.time, max_lease_seconds=900):
        self.path = str(path)
        self.clock = clock
        if type(max_lease_seconds) not in (int, float) or not 1 <= max_lease_seconds <= 86400:
            raise ValueError("max_lease_seconds must be between 1 and 86400")
        self.max_lease_seconds = float(max_lease_seconds)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        new_database = not Path(self.path).exists()
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS capabilities (
                    id TEXT PRIMARY KEY,
                    actions TEXT NOT NULL,
                    paused INTEGER NOT NULL CHECK(paused IN (0,1)),
                    generation INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS grants (
                    capability TEXT NOT NULL,
                    controller TEXT NOT NULL,
                    actions TEXT NOT NULL,
                    expires REAL,
                    PRIMARY KEY(capability, controller),
                    FOREIGN KEY(capability) REFERENCES capabilities(id) ON DELETE CASCADE);
                CREATE TABLE IF NOT EXISTS leases (
                    capability TEXT PRIMARY KEY,
                    controller TEXT NOT NULL,
                    lease_id TEXT NOT NULL UNIQUE,
                    generation INTEGER NOT NULL,
                    actions TEXT NOT NULL,
                    purpose TEXT NOT NULL,
                    expires REAL NOT NULL,
                    FOREIGN KEY(capability) REFERENCES capabilities(id) ON DELETE CASCADE);
                CREATE TABLE IF NOT EXISTS operations (
                    id TEXT PRIMARY KEY,
                    capability TEXT NOT NULL,
                    controller TEXT NOT NULL,
                    action TEXT NOT NULL,
                    lease_id TEXT NOT NULL,
                    generation INTEGER NOT NULL,
                    request_sha256 TEXT NOT NULL,
                    state TEXT NOT NULL,
                    result TEXT,
                    created REAL NOT NULL,
                    finished REAL);
            """)
            # A process restart never preserves interactive control implicitly.
            db.execute("BEGIN IMMEDIATE")
            active = [row[0] for row in db.execute("SELECT capability FROM leases")]
            if active:
                db.executemany(
                    "UPDATE capabilities SET generation=generation+1 WHERE id=?",
                    ((capability,) for capability in active),
                )
                db.execute("DELETE FROM leases")
            restart_result = json.dumps({"reason": "recipient restarted"}, sort_keys=True,
                                        separators=(",", ":"))
            db.execute(
                "UPDATE operations SET state='uncertain',result=?,finished=? WHERE state='accepted'",
                (restart_result, self.clock()),
            )
        if os.name != "nt":
            Path(self.path).chmod(0o600)

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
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

    @staticmethod
    def _identifier(value, field="identity") -> str:
        if not isinstance(value, str) or not _ID.fullmatch(value):
            raise AuthorityError(400, f"Invalid {field}", "invalid_request")
        return value

    @staticmethod
    def _actions(values) -> tuple[str, ...]:
        if (not isinstance(values, (list, tuple, set, frozenset)) or not values
                or any(not isinstance(value, str) or not _ACTION.fullmatch(value)
                       for value in values)):
            raise AuthorityError(400, "Invalid capability actions", "invalid_request")
        actions = tuple(sorted(set(values)))
        if len(actions) > 64:
            raise AuthorityError(400, "Too many capability actions", "invalid_request")
        return actions

    @staticmethod
    def _operator(actor):
        if actor is not LOCAL_OPERATOR:
            raise AuthorityError(403, "Only the local operator may change recipient authority",
                                 "operator_required")

    @staticmethod
    def _encoded(value: dict, field: str) -> str:
        if not isinstance(value, dict):
            raise AuthorityError(400, f"{field} must be an object", "invalid_request")
        encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        if len(encoded.encode("utf-8")) > 65536:
            raise AuthorityError(413, f"{field} is too large", "payload_too_large")
        return encoded

    def configure_capability(self, capability: str, actions, *, actor: str) -> dict:
        self._operator(actor)
        capability = self._identifier(capability, "capability identity")
        actions = self._actions(actions)
        encoded = json.dumps(actions)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT actions FROM capabilities WHERE id=?",
                                 (capability,)).fetchone()
            if current is None:
                db.execute("INSERT INTO capabilities(id,actions,paused) VALUES (?,?,0)",
                           (capability, encoded))
            elif current["actions"] != encoded:
                # A changed local ceiling fences every outstanding action lease.
                db.execute("UPDATE capabilities SET actions=?,generation=generation+1 WHERE id=?",
                           (encoded, capability))
                db.execute("DELETE FROM leases WHERE capability=?", (capability,))
        return self.capability(capability)

    def set_paused(self, capability: str, paused: bool, *, actor: str) -> dict:
        self._operator(actor)
        capability = self._identifier(capability, "capability identity")
        if type(paused) is not bool:
            raise AuthorityError(400, "paused must be a boolean", "invalid_request")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT paused FROM capabilities WHERE id=?", (capability,)).fetchone()
            if row is None:
                raise AuthorityError(404, "Unknown capability", "not_found")
            if bool(row["paused"]) != paused:
                db.execute("UPDATE capabilities SET paused=?,generation=generation+1 WHERE id=?",
                           (int(paused), capability))
                db.execute("DELETE FROM leases WHERE capability=?", (capability,))
        return self.capability(capability)

    def grant(self, controller: str, capability: str, actions, *, actor: str,
              expires: float | None = None) -> dict:
        self._operator(actor)
        controller = self._identifier(controller, "controller identity")
        capability = self._identifier(capability, "capability identity")
        actions = self._actions(actions)
        if expires is not None and (type(expires) not in (int, float) or expires <= self.clock()):
            raise AuthorityError(400, "Grant expiry must be in the future", "invalid_request")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            local = db.execute("SELECT actions FROM capabilities WHERE id=?",
                               (capability,)).fetchone()
            if local is None:
                raise AuthorityError(404, "Unknown capability", "not_found")
            if not set(actions).issubset(json.loads(local["actions"])):
                raise AuthorityError(403, "Grant exceeds the local capability ceiling", "denied")
            db.execute(
                "INSERT INTO grants(capability,controller,actions,expires) VALUES (?,?,?,?) "
                "ON CONFLICT(capability,controller) DO UPDATE SET "
                "actions=excluded.actions,expires=excluded.expires",
                (capability, controller, json.dumps(actions), expires),
            )
            lease = db.execute(
                "SELECT actions FROM leases WHERE capability=? AND controller=?",
                (capability, controller),
            ).fetchone()
            if lease and not set(json.loads(lease["actions"])).issubset(actions):
                db.execute("DELETE FROM leases WHERE capability=?", (capability,))
                db.execute("UPDATE capabilities SET generation=generation+1 WHERE id=?",
                           (capability,))
        return self.grant_status(controller, capability)

    def revoke(self, controller: str, capability: str, *, actor: str) -> dict:
        self._operator(actor)
        controller = self._identifier(controller, "controller identity")
        capability = self._identifier(capability, "capability identity")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            removed = db.execute(
                "DELETE FROM grants WHERE capability=? AND controller=?",
                (capability, controller),
            ).rowcount
            lease = db.execute(
                "DELETE FROM leases WHERE capability=? AND controller=?",
                (capability, controller),
            ).rowcount
            if lease:
                db.execute("UPDATE capabilities SET generation=generation+1 WHERE id=?",
                           (capability,))
        return {"schema": SCHEMA, "capability": capability, "controller": controller,
                "revoked": bool(removed), "lease_fenced": bool(lease)}

    def acquire(self, controller: str, capability: str, actions, purpose: str,
                ttl_seconds: float) -> dict:
        controller = self._identifier(controller, "controller identity")
        capability = self._identifier(capability, "capability identity")
        actions = self._actions(actions)
        if not isinstance(purpose, str) or not purpose.strip() or len(purpose) > 240:
            raise AuthorityError(400, "A bounded lease purpose is required", "invalid_request")
        if type(ttl_seconds) not in (int, float) or not 0 < ttl_seconds <= self.max_lease_seconds:
            raise AuthorityError(400, "Invalid lease duration", "invalid_request")
        now = self.clock()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            local = db.execute("SELECT * FROM capabilities WHERE id=?", (capability,)).fetchone()
            if local is None:
                raise AuthorityError(404, "Unknown capability", "not_found")
            if local["paused"]:
                raise AuthorityError(409, "Capability is locally paused", "paused")
            grant = db.execute(
                "SELECT * FROM grants WHERE capability=? AND controller=?",
                (capability, controller),
            ).fetchone()
            if grant is None or (grant["expires"] is not None and grant["expires"] <= now):
                raise AuthorityError(403, "No active capability grant", "denied")
            if (not set(actions).issubset(json.loads(local["actions"]))
                    or not set(actions).issubset(json.loads(grant["actions"]))):
                raise AuthorityError(403, "Requested actions exceed the capability grant", "denied")
            existing = db.execute("SELECT * FROM leases WHERE capability=?", (capability,)).fetchone()
            if existing and existing["expires"] <= now:
                db.execute("DELETE FROM leases WHERE capability=?", (capability,))
                existing = None
            if existing:
                raise AuthorityError(409, "Capability already has an active controller", "lease_conflict")
            generation = local["generation"] + 1
            expires = now + float(ttl_seconds)
            if grant["expires"] is not None:
                expires = min(expires, grant["expires"])
            lease_id = uuid4().hex
            db.execute("UPDATE capabilities SET generation=? WHERE id=?", (generation, capability))
            db.execute(
                "INSERT INTO leases(capability,controller,lease_id,generation,actions,purpose,expires) "
                "VALUES (?,?,?,?,?,?,?)",
                (capability, controller, lease_id, generation, json.dumps(actions),
                 purpose.strip(), expires),
            )
        return {"schema": SCHEMA, "capability": capability, "controller": controller,
                "lease_id": lease_id, "generation": generation, "actions": list(actions),
                "purpose": purpose.strip(), "expires": expires}

    def release(self, controller: str, capability: str, lease_id: str, generation: int) -> dict:
        controller = self._identifier(controller, "controller identity")
        capability = self._identifier(capability, "capability identity")
        lease_id = self._identifier(lease_id, "lease identity")
        if type(generation) is not int or generation < 1:
            raise AuthorityError(400, "Invalid lease generation", "invalid_request")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            removed = db.execute(
                "DELETE FROM leases WHERE capability=? AND controller=? AND lease_id=? AND generation=?",
                (capability, controller, lease_id, generation),
            ).rowcount
            if not removed:
                raise AuthorityError(409, "Lease is no longer current", "stale_lease")
        return {"schema": SCHEMA, "capability": capability, "released": True,
                "generation": generation}

    def begin_operation(self, operation_id: str, controller: str, capability: str,
                        action: str, lease_id: str, generation: int, request: dict) -> dict:
        operation_id = self._identifier(operation_id, "operation identity")
        controller = self._identifier(controller, "controller identity")
        capability = self._identifier(capability, "capability identity")
        lease_id = self._identifier(lease_id, "lease identity")
        if not isinstance(action, str) or not _ACTION.fullmatch(action):
            raise AuthorityError(400, "Invalid capability action", "invalid_request")
        if type(generation) is not int or generation < 1:
            raise AuthorityError(400, "Invalid lease generation", "invalid_request")
        encoded = self._encoded(request, "request")
        digest = hashlib.sha256(encoded.encode("ascii")).hexdigest()
        now = self.clock()
        identity = (capability, controller, action, lease_id, generation, digest)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute("SELECT * FROM operations WHERE id=?", (operation_id,)).fetchone()
            if prior:
                saved = (prior["capability"], prior["controller"], prior["action"],
                         prior["lease_id"], prior["generation"], prior["request_sha256"])
                if saved != identity:
                    raise AuthorityError(409, "Operation identity belongs to another request",
                                         "operation_conflict")
                return self._receipt(prior, duplicate=True)
            local = db.execute("SELECT * FROM capabilities WHERE id=?", (capability,)).fetchone()
            lease = db.execute("SELECT * FROM leases WHERE capability=?", (capability,)).fetchone()
            grant = db.execute(
                "SELECT * FROM grants WHERE capability=? AND controller=?",
                (capability, controller),
            ).fetchone()
            if local is None or local["paused"]:
                raise AuthorityError(409, "Capability is unavailable", "paused")
            if (lease is None or lease["expires"] <= now or lease["controller"] != controller
                    or lease["lease_id"] != lease_id or lease["generation"] != generation
                    or local["generation"] != generation):
                raise AuthorityError(409, "Lease is no longer current", "stale_lease")
            if (grant is None or (grant["expires"] is not None and grant["expires"] <= now)
                    or action not in json.loads(local["actions"])
                    or action not in json.loads(grant["actions"])
                    or action not in json.loads(lease["actions"])):
                raise AuthorityError(403, "Action is not granted", "denied")
            db.execute(
                "INSERT INTO operations(id,capability,controller,action,lease_id,generation," 
                "request_sha256,state,created) VALUES (?,?,?,?,?,?,?,?,?)",
                (operation_id, capability, controller, action, lease_id, generation,
                 digest, "accepted", now),
            )
            row = db.execute("SELECT * FROM operations WHERE id=?", (operation_id,)).fetchone()
            return self._receipt(row, duplicate=False)

    def finish_operation(self, operation_id: str, state: str, result: dict) -> dict:
        operation_id = self._identifier(operation_id, "operation identity")
        if state not in ("completed", "failed", "uncertain"):
            raise AuthorityError(400, "Invalid terminal operation state", "invalid_request")
        encoded = self._encoded(result, "result")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM operations WHERE id=?", (operation_id,)).fetchone()
            if row is None:
                raise AuthorityError(404, "Unknown operation", "not_found")
            if row["state"] == "accepted":
                db.execute("UPDATE operations SET state=?,result=?,finished=? WHERE id=?",
                           (state, encoded, self.clock(), operation_id))
                row = db.execute("SELECT * FROM operations WHERE id=?", (operation_id,)).fetchone()
                return self._receipt(row, duplicate=False)
            if row["state"] != state or row["result"] != encoded:
                raise AuthorityError(409, "Operation already has a different terminal receipt",
                                     "operation_conflict")
            return self._receipt(row, duplicate=True)

    def operation(self, operation_id: str) -> dict:
        operation_id = self._identifier(operation_id, "operation identity")
        with self._db() as db:
            row = db.execute("SELECT * FROM operations WHERE id=?", (operation_id,)).fetchone()
        if row is None:
            raise AuthorityError(404, "Unknown operation", "not_found")
        return self._receipt(row, duplicate=False)

    def capability(self, capability: str) -> dict:
        capability = self._identifier(capability, "capability identity")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM capabilities WHERE id=?", (capability,)).fetchone()
            lease = db.execute("SELECT * FROM leases WHERE capability=?", (capability,)).fetchone()
            if lease and lease["expires"] <= self.clock():
                db.execute("DELETE FROM leases WHERE capability=?", (capability,))
                lease = None
        if row is None:
            raise AuthorityError(404, "Unknown capability", "not_found")
        return {"schema": SCHEMA, "id": capability, "actions": json.loads(row["actions"]),
                "paused": bool(row["paused"]), "generation": row["generation"],
                "lease": self._lease(lease) if lease else None}

    def grant_status(self, controller: str, capability: str) -> dict:
        controller = self._identifier(controller, "controller identity")
        capability = self._identifier(capability, "capability identity")
        with self._db() as db:
            row = db.execute(
                "SELECT * FROM grants WHERE capability=? AND controller=?",
                (capability, controller),
            ).fetchone()
        if row is None:
            raise AuthorityError(404, "Unknown capability grant", "not_found")
        return {"schema": SCHEMA, "capability": capability, "controller": controller,
                "actions": json.loads(row["actions"]), "expires": row["expires"]}

    @staticmethod
    def _lease(row) -> dict:
        return {"controller": row["controller"], "lease_id": row["lease_id"],
                "generation": row["generation"], "actions": json.loads(row["actions"]),
                "purpose": row["purpose"], "expires": row["expires"]}

    @staticmethod
    def _receipt(row, *, duplicate: bool) -> dict:
        return {"schema": SCHEMA, "operation_id": row["id"],
                "capability": row["capability"], "controller": row["controller"],
                "action": row["action"], "lease_id": row["lease_id"],
                "generation": row["generation"], "request_sha256": row["request_sha256"],
                "state": row["state"],
                "result": json.loads(row["result"]) if row["result"] else None,
                "created": row["created"], "finished": row["finished"],
                "duplicate": duplicate}
