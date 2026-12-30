"""Operator-configured Fleet inventory and CPU swarm views."""
from __future__ import annotations

import asyncio
from collections import Counter
import json
from datetime import datetime, timezone
import os
import time
from pathlib import Path
from urllib.parse import urlsplit

from ..orchestration_client import ManagerError, OrchestrationClient, RigUnavailable
from ..runtime_nodes import RuntimeNodeError, validate_node_descriptor
from .fleet_links import live_links
from .fleet_discovery import CPU, GATEWAY, RIG, FleetDiscovery, gpu_metrics


def lightweight_mode():
    setting = os.getenv("GATEWAY_LIGHTWEIGHT")
    if setting is not None:
        return setting == "1"
    try:
        memory = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
        return 0 < memory <= 1024 ** 3
    except (AttributeError, OSError, ValueError):
        return False


class FleetInventory:
    def __init__(self, primary, scheduler, recipients=None):
        self.primary = primary
        self.scheduler = scheduler
        self.recipient_registry = recipients
        self.title = os.getenv("GATEWAY_DASHBOARD_TITLE", "").strip() or "Gateway"
        self.discovery = FleetDiscovery(self.title)
        self.controllers = {}
        self.peers = {}
        self.lan_peers = {}
        self._lightweight = lightweight_mode()
        self._links_lock = asyncio.Lock()
        self._cached_links = None
        config = os.getenv("GATEWAY_FLEET_TOPOLOGY")
        if config:
            path = Path(config)
            document = json.loads(path.read_text(encoding="utf-8"))
            if document.get("schema") != "gateway-fleet-topology/1":
                raise ValueError("Unsupported Gateway fleet topology")
            for node_id, entry in document.get("controllers", {}).items():
                if node_id == getattr(primary, "node_id", None):
                    raise ValueError("Fleet controllers must omit the primary Orchestration node")
                token_path = path.parent / entry["token_file"]
                self.controllers[node_id] = OrchestrationClient(
                    entry["url"], token_path.read_text(encoding="utf-8").strip(),
                    node_id=node_id, timeout=3,
                )
            self.lan_peers = document.get("lan_peers", {})
            for name, url in document.get("peers", {}).items():
                parsed = urlsplit(url)
                if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                        or parsed.password is not None or parsed.query or parsed.fragment):
                    raise ValueError("Fleet peers require an HTTPS dashboard URL")
                self.peers[name] = url

    @staticmethod
    def rig_summary(node_id, role, status):
        gpus = status.get("gpus") or []
        guard = status.get("guard") or {}
        rig = status.get("rig") or {}
        if status.get("from_copy") or rig.get("reachable") is False:
            state = "offline"
        elif guard.get("loads_admitted") is False or (status.get("gpu_scan") or {}).get("ok") is False:
            state = "limited"
        else:
            state = "online"
        devices = []
        for gpu in gpus:
            observed = gpu.get("observed") or {}
            devices.append(gpu_metrics({"name": gpu.get("name") or "GPU", "total_mib": gpu.get("vram_mb"),
                                        "used_mib": observed.get("used_mb"), "temp_c": observed.get("temp_c"),
                                        "util_pct": observed.get("util_pct")}))
        plan = status.get("plan") or {}
        return {
            "id": node_id, "role": role, "state": state, "devices": devices,
            "loaded_models": sum(profile.get("state") == "ready" for profile in (status.get("profiles") or {}).values()),
            "active_jobs": sum(item.get("state") in ("running", "queued") for item in plan.get("items", [])),
            "gpus": len(gpus), "free_gpus": sum(gpu.get("verdict") == "free" for gpu in gpus),
            "mode": status.get("mode"), "observed_at": status.get("observed_at"),
        }

    async def observe(self, node_id, controller):
        try:
            snapshot = await controller.call("snapshot")
            node = validate_node_descriptor(snapshot.get("node"))
            if node["node_id"] != node_id:
                return {"id": node_id, "role": "monitor", "state": "identity mismatch"}
            return self.rig_summary(node_id, "monitor", await controller.status())
        except (AttributeError, TypeError, ManagerError, RigUnavailable, RuntimeNodeError):
            return {"id": node_id, "role": "monitor", "state": "unreachable"}

    def discovered_worker_ids(self):
        return {node['id'] for node in self.discovery.inventory(CPU)}

    def workers(self):
        if self.scheduler is None:
            return {"enabled": False, "nodes": [], "swarms": []}
        return self.scheduler.inventory()

    def recipients(self):
        if self.recipient_registry is None:
            return []
        rows = self.recipient_registry.inventory()
        result = []
        for row in rows:
            last_seen = row.get("last_seen")
            if type(last_seen) in (int, float):
                last_seen = datetime.fromtimestamp(last_seen, timezone.utc).isoformat()
            result.append({key: row.get(key) for key in (
                "machine_id", "instance_id", "label", "role", "capabilities", "state")})
            result[-1]["last_seen"] = last_seen
        return result

    async def dashboard_links(self, discovered):
        if not self._lightweight:
            return await live_links(self.peers, self.lan_peers, discovered)
        # The configured topology is fixed for this instance. Recheck immediately
        # when a discovery record changes, and share probes among concurrent tabs.
        async with self._links_lock:
            if self._cached_links:
                expiry, previous, links = self._cached_links
                if previous == discovered and time.monotonic() < expiry:
                    return links
            links = await live_links(self.peers, self.lan_peers, discovered)
            self._cached_links = (time.monotonic() + 30, discovered, links)
            return links

    async def snapshot(self, primary_status):
        workers, recipients, announced, *monitors = await asyncio.gather(
            asyncio.to_thread(self.workers),
            asyncio.to_thread(self.recipients),
            asyncio.to_thread(self.scheduler.rig_inventory) if self.scheduler else asyncio.sleep(0, result=[]),
            *(self.observe(node_id, controller) for node_id, controller in self.controllers.items()),
        )
        if self.primary:
            node_id = getattr(self.primary, "node_id", None) or "primary"
            primary = (self.rig_summary(node_id, "primary", primary_status) if primary_status is not None
                       else {"id": node_id, "role": "primary", "state": "unreachable"})
            monitors.insert(0, primary)
        configured = {rig["id"] for rig in monitors}
        for rig in announced:
            if rig["id"] not in configured:
                rig["observed_at"] = datetime.fromtimestamp(rig.pop("seen"), timezone.utc).isoformat()
                monitors.append(rig)
        configured = {rig["id"] for rig in monitors}
        discovered = {rig["id"]: rig for rig in self.discovery.inventory(RIG)}
        monitors.extend(rig for node, rig in sorted(discovered.items()) if node not in configured)
        node_ids = {worker["id"] for worker in workers["nodes"]}
        discovered_workers = {node["id"]: node for node in self.discovery.inventory(CPU)}
        workers["nodes"].extend(node for node_id, node in sorted(discovered_workers.items()) if node_id not in node_ids)
        broadcasts = self.discovery.inventory(GATEWAY)
        counts = Counter(peer["name"] for peer in broadcasts)
        discovered = {}
        for peer in broadcasts:
            name = peer["name"]
            if counts[name] > 1:
                name = f"{name} ({peer['node']})"
            if name not in self.peers and name not in self.lan_peers:
                discovered[name] = peer
        peers = {name: "" for name in discovered}
        peers.update(self.peers)
        links = dict(await self.dashboard_links(discovered))
        own = links.pop(None, [])
        rows = []
        for name in sorted(peers.keys() | links.keys()):
            if name not in links or (name in discovered and not links[name]):
                rows.append({"name": name, "url": peers[name]})
            elif links[name]:
                rows.append({"name": name, "url": links[name][-1]["url"], "links": links[name]})
        return {"gateway": self.title, "gateway_links": own, "recipients": recipients,
                "rigs": monitors, "workers": workers, "peers": rows}
