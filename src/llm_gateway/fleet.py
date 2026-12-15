"""Gateway-owned cross-machine task scheduler.

Workers advertise workload kinds, claim assigned tasks, and return results with claim IDs.
This module never selects devices within a node.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import re
from contextlib import contextmanager
import sqlite3
import time
import uuid
from pathlib import Path

SCHEMA = "gateway-fleet/1"


class FleetError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def cpu_metrics(data):
    limits = {
        "cpu_package_c": (-40, 150), "cpu_count": (1, 4096), "load_1m": (0, 100000),
        "ram_mib": (1, 10**8), "ram_available_mib": (0, 10**8), "uptime_s": (0, 10**10),
    }
    return {name: value for name, (low, high) in limits.items()
            if type(value := data.get(name)) in (int, float) and low <= value <= high}


class FleetScheduler:
    def __init__(self, path: str | Path, *, clock=time.time, node_ttl=30, lease_ttl=120):
        self.path = str(path)
        self.placement_nodes: frozenset[str] | None = None
        self.job_scope: frozenset[str] | None = None
        self.clock = clock
        self.node_ttl = node_ttl
        self.lease_ttl = lease_ttl
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS nodes (
                    id TEXT PRIMARY KEY, kinds TEXT NOT NULL, slots INTEGER NOT NULL,
                    seen REAL NOT NULL, telemetry TEXT);
                CREATE TABLE IF NOT EXISTS fleet_rigs (
                    id TEXT PRIMARY KEY, state TEXT NOT NULL, mode TEXT NOT NULL,
                    gpus INTEGER, free_gpus INTEGER, seen REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS swarms (name TEXT PRIMARY KEY COLLATE NOCASE);
                CREATE TABLE IF NOT EXISTS swarm_members (
                    node TEXT PRIMARY KEY, swarm TEXT NOT NULL COLLATE NOCASE);
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL,
                    state TEXT NOT NULL, node TEXT, claim TEXT, expires REAL,
                    attempts INTEGER NOT NULL DEFAULT 0, result TEXT, created REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS jobs_node_state ON jobs(node, state);
                CREATE TABLE IF NOT EXISTS job_metrics (
                    job_id TEXT PRIMARY KEY, node TEXT NOT NULL, kind TEXT NOT NULL,
                    elapsed_seconds REAL, telemetry TEXT, completed REAL NOT NULL,
                    admitted_slots INTEGER);
            """)
            columns = {row[1] for row in db.execute("PRAGMA table_info(nodes)")}
            if "telemetry" not in columns:
                db.execute("ALTER TABLE nodes ADD COLUMN telemetry TEXT")
            metric_columns = {row[1] for row in db.execute("PRAGMA table_info(job_metrics)")}
            if "admitted_slots" not in metric_columns:
                db.execute("ALTER TABLE job_metrics ADD COLUMN admitted_slots INTEGER")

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

    def _place(self, db, kind: str, excluded=()):
        now = self.clock()
        candidates = []
        for node in db.execute("SELECT * FROM nodes WHERE seen >= ?", (now - self.node_ttl,)):
            if self.placement_nodes is not None and node["id"] not in self.placement_nodes:
                continue
            if node["id"] in excluded or kind not in json.loads(node["kinds"]):
                continue
            used = db.execute("SELECT COUNT(*) FROM jobs WHERE node=? AND state IN ('assigned','running')",
                              (node["id"],)).fetchone()[0]
            if used < node["slots"]:
                completed = db.execute("SELECT COUNT(*) FROM jobs WHERE node=? AND state='completed'",
                                       (node["id"],)).fetchone()[0]
                candidates.append((used / node["slots"], completed, node["id"]))
        return min(candidates)[2] if candidates else None

    @staticmethod
    def _encoded_telemetry(telemetry: dict | None) -> str | None:
        if telemetry is None:
            return None
        if not isinstance(telemetry, dict) or not isinstance(telemetry.get("schema"), str):
            raise FleetError(400, "invalid telemetry")
        encoded = json.dumps(telemetry, sort_keys=True)
        if len(encoded) > 65536:
            raise FleetError(413, "telemetry too large")
        return encoded

    def register(self, node_id: str, kinds: list[str], slots: int, telemetry: dict | None = None):
        if not isinstance(node_id, str) or not node_id or not node_id.replace("-", "").replace("_", "").isalnum():
            raise FleetError(400, "invalid node id")
        if not kinds or any(not isinstance(k, str) or not k or len(k) > 80 for k in kinds):
            raise FleetError(400, "invalid workload kinds")
        if type(slots) is not int or not 1 <= slots <= 64:
            raise FleetError(400, "slots must be 1..64")
        encoded_telemetry = self._encoded_telemetry(telemetry)
        with self._db() as db:
            db.execute(
                "INSERT INTO nodes(id,kinds,slots,seen,telemetry) VALUES (?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET kinds=excluded.kinds, slots=excluded.slots, "
                "seen=excluded.seen, telemetry=COALESCE(excluded.telemetry,nodes.telemetry)",
                (node_id, json.dumps(sorted(set(kinds))), slots, self.clock(), encoded_telemetry),
            )
        return {"schema": SCHEMA, "node": node_id}

    def unregister(self, node_id: str):
        """Remove a worker from admission and immediately requeue its work."""
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            removed = db.execute("DELETE FROM nodes WHERE id=?", (node_id,)).rowcount
            self._reconcile(db)
        return {"schema": SCHEMA, "node": node_id, "removed": bool(removed)}

    def submit(self, job_id: str, kind: str, payload: dict):
        if not isinstance(job_id, str) or not job_id or len(job_id) > 128 or not isinstance(kind, str) or not kind or len(kind) > 80 or not isinstance(payload, dict):
            raise FleetError(400, "invalid job")
        if kind == "observe-only":
            raise FleetError(400, "Observation-only workers cannot accept jobs")
        encoded = json.dumps(payload, sort_keys=True)
        if len(encoded) > 65536:
            raise FleetError(413, "job payload too large")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if existing:
                if existing["kind"] != kind or existing["payload"] != encoded:
                    raise FleetError(409, "job id already belongs to different work")
                # A resumed manifest can still have unclaimed assignments on a
                # freshly excluded worker. Only move this validated job, never a lease.
                if (existing["state"] == "assigned" and self.placement_nodes is not None
                        and existing["node"] not in self.placement_nodes):
                    node = self._place(db, kind)
                    db.execute("UPDATE jobs SET state=?,node=? WHERE id=?",
                               ("assigned" if node else "queued", node, job_id))
                    existing = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
                return self._job(existing)
            node = self._place(db, kind)
            db.execute("INSERT INTO jobs(id,kind,payload,state,node,created) VALUES (?,?,?,?,?,?)",
                       (job_id, kind, encoded, "assigned" if node else "queued", node, self.clock()))
            return self._job(db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone())

    def restrict_placement(self, allowed, job_ids):
        """Release only this run's unclaimed assignments on draining workers."""
        self.placement_nodes = frozenset(allowed)
        selected = set(job_ids)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            release = [(row["id"],) for row in db.execute(
                "SELECT id,node FROM jobs WHERE state='assigned'"
            ) if row["id"] in selected and row["node"] not in self.placement_nodes]
            db.executemany("UPDATE jobs SET state='queued',node=NULL WHERE id=?", release)
            return len(release)

    def scoped_states(self):
        """Read all states for this controller with one reconciliation transaction."""
        if self.job_scope is None:
            raise ValueError("job scope required")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._reconcile(db)
            return {row["id"]: row["state"] for row in db.execute("SELECT id,state FROM jobs")
                    if row["id"] in self.job_scope}

    def _reconcile(self, db):
        now = self.clock()
        for row in db.execute("SELECT * FROM jobs WHERE state IN ('assigned','running')").fetchall():
            if self.job_scope is not None and row["id"] not in self.job_scope:
                continue
            node = db.execute("SELECT seen FROM nodes WHERE id=?", (row["node"],)).fetchone()
            lost = node is None or node["seen"] < now - self.node_ttl
            expired = row["state"] == "running" and row["expires"] is not None and row["expires"] < now
            if not (lost or expired):
                continue
            if row["attempts"] >= 3:
                db.execute("UPDATE jobs SET state='failed',node=NULL,claim=NULL,expires=NULL WHERE id=?", (row["id"],))
                continue
            replacement = self._place(db, row["kind"], excluded=(row["node"],))
            db.execute("UPDATE jobs SET state=?,node=?,claim=NULL,expires=NULL WHERE id=?",
                       ("assigned" if replacement else "queued", replacement, row["id"]))
        for row in db.execute("SELECT * FROM jobs WHERE state='queued'").fetchall():
            if self.job_scope is not None and row["id"] not in self.job_scope:
                continue
            node = self._place(db, row["kind"])
            if node:
                db.execute("UPDATE jobs SET state='assigned',node=? WHERE id=?", (node, row["id"]))

    def claim(self, node_id: str):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            node = db.execute("SELECT seen FROM nodes WHERE id=?", (node_id,)).fetchone()
            if node is None or node["seen"] < self.clock() - self.node_ttl:
                raise FleetError(409, "node heartbeat required")
            self._reconcile(db)
            candidates = db.execute(
                "SELECT * FROM jobs WHERE node=? AND state='assigned' ORDER BY created,id", (node_id,)
            )
            row = next((item for item in candidates
                        if self.job_scope is None or item["id"] in self.job_scope), None)
            candidates.close()
            if not row:
                return None
            claim = uuid.uuid4().hex
            db.execute("UPDATE jobs SET state='running',claim=?,expires=?,attempts=attempts+1 WHERE id=?",
                       (claim, self.clock() + self.lease_ttl, row["id"]))
            return self._job(db.execute("SELECT * FROM jobs WHERE id=?", (row["id"],)).fetchone())

    def renew(self, node_id: str, job_id: str, claim: str):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            n = db.execute("UPDATE nodes SET seen=? WHERE id=?", (self.clock(), node_id)).rowcount
            updated = db.execute("UPDATE jobs SET expires=? WHERE id=? AND node=? AND claim=? AND state='running' "
                                 "AND expires>=?", (self.clock()+self.lease_ttl, job_id, node_id, claim, self.clock())).rowcount
            if not n or not updated:
                raise FleetError(409, "claim no longer current")
        return {"ok": True}

    def complete(
        self,
        node_id: str,
        job_id: str,
        claim: str,
        result: dict,
        telemetry: dict | None = None,
    ):
        if not isinstance(result, dict):
            raise FleetError(400, "result must be an object")
        encoded = json.dumps(result)
        if len(encoded) > 65536:
            raise FleetError(413, "result too large")
        encoded_telemetry = self._encoded_telemetry(telemetry)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute(
                "SELECT kind FROM jobs WHERE id=? AND node=? AND claim=? AND state='running' AND expires>=?",
                (job_id, node_id, claim, self.clock()),
            ).fetchone()
            if current is None:
                raise FleetError(409, "late or foreign result rejected")
            updated = db.execute("UPDATE jobs SET state='completed',result=?,expires=NULL WHERE id=? AND node=? "
                                 "AND claim=? AND state='running' AND expires>=?",
                                 (encoded, job_id, node_id, claim, self.clock())).rowcount
            if not updated:
                raise FleetError(409, "late or foreign result rejected")
            elapsed = result.get("elapsed_seconds")
            if not isinstance(elapsed, (int, float)) or isinstance(elapsed, bool) or elapsed < 0:
                elapsed = None
            node_slots = db.execute("SELECT slots FROM nodes WHERE id=?", (node_id,)).fetchone()
            db.execute(
                "INSERT OR REPLACE INTO job_metrics"
                "(job_id,node,kind,elapsed_seconds,telemetry,completed,admitted_slots) "
                "VALUES (?,?,?,?,?,?,?)",
                (
                    job_id, node_id, current["kind"], elapsed, encoded_telemetry,
                    self.clock(), node_slots["slots"] if node_slots else None,
                ),
            )
            if encoded_telemetry is not None:
                latest = telemetry.get("after", telemetry)
                db.execute(
                    "UPDATE nodes SET telemetry=?,seen=? WHERE id=?",
                    (json.dumps(latest, sort_keys=True), self.clock(), node_id),
                )
        return self.get(job_id)

    def nodes(self):
        """Return observed capacity and historical work-class timing."""
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._reconcile(db)
            result = []
            for node in db.execute("SELECT * FROM nodes ORDER BY id"):
                used = db.execute(
                    "SELECT COUNT(*) FROM jobs WHERE node=? AND state IN ('assigned','running')",
                    (node["id"],),
                ).fetchone()[0]
                timings = {}
                samples_by_kind = {}
                for row in db.execute(
                    "SELECT m.kind,m.elapsed_seconds,m.admitted_slots,j.result FROM job_metrics m "
                    "JOIN jobs j ON j.id=m.job_id WHERE m.node=? AND m.elapsed_seconds IS NOT NULL",
                    (node["id"],),
                ):
                    samples_by_kind.setdefault(row["kind"], []).append(row)
                for kind, samples in samples_by_kind.items():
                    elapsed = sum(row["elapsed_seconds"] for row in samples)
                    source_bytes = sum(
                        value.get("source_bytes", 0)
                        for value in (json.loads(row["result"]) for row in samples)
                    )
                    timings[kind] = {
                        "samples": len(samples),
                        "average_elapsed_seconds": round(elapsed / len(samples), 6),
                        "source_bytes_per_second": (
                            round(source_bytes / elapsed, 3) if source_bytes and elapsed else None
                        ),
                        "admitted_slots": sorted({
                            row["admitted_slots"] for row in samples
                            if row["admitted_slots"] is not None
                        }),
                    }
                result.append({
                    "id": node["id"],
                    "kinds": json.loads(node["kinds"]),
                    "slots": node["slots"],
                    "used_slots": used,
                    "seen": node["seen"],
                    "telemetry": json.loads(node["telemetry"]) if node["telemetry"] else None,
                    "work_class_timings": timings,
                })
        return {"schema": "gateway-fleet-observation/1", "nodes": result}

    def announce_rig(self, node_id: str, status: dict):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", node_id):
            raise FleetError(400, "invalid rig ID")
        state, mode = status.get("state"), status.get("mode")
        gpus, free = status.get("gpus"), status.get("free_gpus")
        if state not in ("online", "limited", "unreachable") or mode not in ("hardware monitor", "controller"):
            raise FleetError(400, "invalid rig status or mode")
        if gpus is not None and (type(gpus) is not int or not 0 <= gpus <= 256):
            raise FleetError(400, "invalid GPU count")
        if free is not None and (type(free) is not int or gpus is None or not 0 <= free <= gpus):
            raise FleetError(400, "invalid free GPU count")
        with self._db() as db:
            db.execute(
                "INSERT INTO fleet_rigs(id,state,mode,gpus,free_gpus,seen) VALUES (?,?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET state=excluded.state,mode=excluded.mode,gpus=excluded.gpus,"
                "free_gpus=excluded.free_gpus,seen=excluded.seen",
                (node_id, state, mode, gpus, free, self.clock()),
            )
        return {"id": node_id}

    def rig_inventory(self):
        with self._db() as db:
            now = self.clock()
            return [dict(row) for row in db.execute(
                "SELECT id, 'monitor' AS role, CASE WHEN seen < ? THEN 'offline' ELSE state END AS state, "
                "mode, gpus, free_gpus, seen FROM fleet_rigs ORDER BY id",
                (now - self.node_ttl,),
            )]

    def inventory(self):
        with self._db() as db:
            db.execute("BEGIN")
            now = self.clock()
            nodes = [dict(row) for row in db.execute("""
                SELECT nodes.id, kinds, slots, seen, telemetry, COUNT(j.id) AS used_slots FROM nodes
                LEFT JOIN jobs j ON j.node = nodes.id AND j.state IN ('assigned', 'running')
                    AND j.expires > ?
                GROUP BY nodes.id ORDER BY nodes.id
            """, (now,))]
            swarms = {row["name"]: [] for row in db.execute("SELECT name FROM swarms ORDER BY name")}
            for row in db.execute("SELECT node, swarm FROM swarm_members ORDER BY node"):
                swarms[row["swarm"]].append(row["node"])
        for node in nodes:
            node["kinds"] = json.loads(node["kinds"])
            node["online"] = now - node["seen"] <= self.node_ttl
            telemetry = json.loads(node.pop("telemetry") or "{}")
            node["observed_at"] = datetime.fromtimestamp(node.pop("seen"), timezone.utc).isoformat()
            if telemetry.get("schema") == "cpu-worker-telemetry/1":
                node.update(cpu_metrics(telemetry))
        return {"enabled": True, "nodes": nodes,
                "swarms": [{"name": name, "members": members} for name, members in swarms.items()]}

    def create_swarm(self, name, members, discovered=()):
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 64 or not name.isprintable():
            raise FleetError(400, "Enter a swarm name of up to 64 printable characters")
        if (not isinstance(members, list) or not 1 <= len(members) <= 128
                or any(not isinstance(node, str) for node in members) or len(set(members)) != len(members)):
            raise FleetError(400, "Select distinct enrolled workers")
        name = name.strip()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            for node in members:
                if node not in discovered and db.execute("SELECT id FROM nodes WHERE id = ?", (node,)).fetchone() is None:
                    raise FleetError(400, "Select enrolled workers")
                if db.execute("SELECT node FROM swarm_members WHERE node = ?", (node,)).fetchone():
                    raise FleetError(409, "A selected worker already belongs to a swarm")
            try:
                db.execute("INSERT INTO swarms VALUES (?)", (name,))
            except sqlite3.IntegrityError as exc:
                raise FleetError(409, "This swarm name already exists") from exc
            db.executemany("INSERT INTO swarm_members VALUES (?, ?)", [(node, name) for node in members])
        return {"name": name, "members": members}

    def dissolve_swarm(self, name):
        if not isinstance(name, str):
            raise FleetError(400, "Choose a swarm")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("DELETE FROM swarms WHERE name = ?", (name,)).rowcount:
                raise FleetError(404, "Swarm not found")
            db.execute("DELETE FROM swarm_members WHERE swarm = ?", (name,))
        return {"name": name}

    def admit_slots(
        self,
        node_id: str,
        kind: str,
        recommendations: dict,
        resource_class: str,
        *,
        available_memory_bytes: int = 0,
        memory_bytes_per_slot: int = 0,
    ) -> dict:
        """Choose node concurrency from its offer, resource class, and measured curves."""
        if resource_class not in {"unknown", "cpu", "memory", "io"}:
            raise FleetError(400, "invalid resource class")
        if not isinstance(recommendations, dict) or any(
            type(recommendations.get(name)) is not int or not 1 <= recommendations[name] <= 64
            for name in ("safe", "balanced", "saturate")
        ):
            raise FleetError(400, "invalid slot recommendations")
        policy = "saturate" if resource_class == "cpu" else "balanced"
        selected = recommendations[policy]
        slot_ceiling = recommendations["saturate"]
        reason = f"{resource_class}:{policy}"
        if resource_class == "memory":
            per_slot = memory_bytes_per_slot or 512 * 1024 * 1024
            reserve = min(512 * 1024 * 1024, max(0, available_memory_bytes // 4))
            memory_cap = max(1, (max(0, available_memory_bytes - reserve)) // per_slot)
            selected = min(selected, memory_cap)
            slot_ceiling = min(slot_ceiling, memory_cap)
            reason += f":memory_cap={memory_cap}"

        curves = {}
        with self._db() as db:
            rows = db.execute(
                "SELECT m.admitted_slots,m.elapsed_seconds,j.result FROM job_metrics m "
                "JOIN jobs j ON j.id=m.job_id WHERE m.node=? AND m.kind=? "
                "AND m.admitted_slots IS NOT NULL AND m.elapsed_seconds>0",
                (node_id, kind),
            ).fetchall()
        grouped = {}
        for row in rows:
            result = json.loads(row["result"])
            source_bytes = result.get("source_bytes")
            if not isinstance(source_bytes, int) or source_bytes <= 0:
                continue
            grouped.setdefault(row["admitted_slots"], []).append((source_bytes, row["elapsed_seconds"]))
        for slots, samples in grouped.items():
            if len(samples) >= 2:
                elapsed = sum(item[1] for item in samples)
                curves[slots] = {
                    "samples": len(samples),
                    "estimated_aggregate_bytes_per_second": round(
                        sum(item[0] for item in samples) / elapsed * slots, 3
                    ),
                }
        eligible = {slots: curve for slots, curve in curves.items() if slots <= slot_ceiling}
        if len(eligible) >= 2:
            selected = max(
                eligible,
                key=lambda slots: (eligible[slots]["estimated_aggregate_bytes_per_second"], -slots),
            )
            reason = "historical_curve"
        return {
            "schema": "gateway-fleet-admission/1",
            "node": node_id,
            "kind": kind,
            "resource_class": resource_class,
            "slots": selected,
            "reason": reason,
            "curves": curves,
        }

    def fail(
        self,
        node_id: str,
        job_id: str,
        claim: str,
        error: str,
        *,
        retryable: bool = True,
    ):
        if not isinstance(error, str) or not error or len(error) > 2000:
            raise FleetError(400, "invalid failure message")
        if type(retryable) is not bool:
            raise FleetError(400, "retryable must be boolean")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM jobs WHERE id=? AND node=? AND claim=? AND state='running' "
                "AND expires>=?",
                (job_id, node_id, claim, self.clock()),
            ).fetchone()
            if row is None:
                raise FleetError(409, "late or foreign failure rejected")
            terminal = not retryable or row["attempts"] >= 3
            result = json.dumps({"error": error, "retryable": retryable}) if terminal else None
            db.execute(
                "UPDATE jobs SET state=?,node=NULL,claim=NULL,expires=NULL,result=? WHERE id=?",
                ("failed" if terminal else "queued", result, job_id),
            )
            self._reconcile(db)
            current = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            return self._job(current)

    def cancel(self, job_id: str):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None:
                raise FleetError(404, "job not found")
            if row["state"] in {"completed", "failed", "cancelled"}:
                return self._job(row)
            db.execute(
                "UPDATE jobs SET state='cancelled',node=NULL,claim=NULL,expires=NULL WHERE id=?",
                (job_id,),
            )
            return self._job(db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone())

    def get(self, job_id: str):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._reconcile(db)
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not row:
                raise FleetError(404, "job not found")
            return self._job(row)

    @staticmethod
    def _job(row):
        return {"schema": SCHEMA, "id": row["id"], "kind": row["kind"],
                "payload": json.loads(row["payload"]), "state": row["state"],
                "node": row["node"], "claim": row["claim"], "attempts": row["attempts"],
                "result": json.loads(row["result"]) if row["result"] else None}
