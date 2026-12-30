"""Fleet-only LAN discovery. Announcements never create controller credentials."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import logging
import os
import re
import socket
from uuid import uuid4

from ..fleet import cpu_metrics

log = logging.getLogger(__name__)
GATEWAY = "_llm-gateway._tcp.local."
RIG = "_llm-rig._tcp.local."
CPU = "_llm-cpu._tcp.local."
NODE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")


def gpu_metrics(card):
    if not isinstance(card, dict) or not isinstance(card.get("name"), str) or not card["name"].strip():
        return {}
    limits = {"total_mib": (0, 2**24), "used_mib": (0, 2**24),
              "temp_c": (-40, 150), "util_pct": (0, 100)}
    return {"name": card["name"][:60], **{
        name: value for name, (low, high) in limits.items()
        if type(value := card.get(name)) in (int, float) and low <= value <= high
    }}


class FleetDiscovery:
    def __init__(self, title):
        self.title = title
        self.instance = uuid4().hex
        self.rows = {}
        self.versions = {}
        self.client = self.browser = self.info = None
        self.tasks = set()

    async def start(self):
        mode = os.getenv("GATEWAY_FLEET_DISCOVERY", "1")
        if mode == "0":
            return
        try:
            from zeroconf import IPVersion, ServiceInfo
            from zeroconf.asyncio import AsyncServiceBrowser, AsyncZeroconf
        except ImportError:
            log.warning("Install Gateway dependencies to enable Fleet LAN discovery")
            return
        try:
            # A roaming laptop can receive replies on its query socket without
            # opening inbound multicast or publishing its name to the LAN.
            browse = mode == "browse"
            self.client = AsyncZeroconf(ip_version=IPVersion.V4Only, unicast=browse)
            if not browse:
                properties = {"node": socket.gethostname(), "title": self.title[:120]}
                host = os.getenv("MOBILE_TAILSCALE_HOST", "").lower().rstrip(".")
                if host.endswith(".ts.net"):
                    properties["tailnode"] = host.split(".", 1)[0]
                self.info = ServiceInfo(
                    GATEWAY, f"{self.instance}.{GATEWAY}", port=0,
                    properties=properties,
                    server=f"{self.instance}.local.", host_ttl=45, other_ttl=45,
                )
                await self.client.async_register_service(self.info)
            self.browser = AsyncServiceBrowser(self.client.zeroconf, [GATEWAY, RIG, CPU],
                                               handlers=[self.changed])
        except OSError:
            log.warning("Could not start Fleet LAN discovery", exc_info=True)
            await self.close()

    def changed(self, zeroconf, service_type, name, state_change):
        if self.info and name == self.info.name:
            return
        if state_change.name == "Removed":
            self.rows.pop(name, None)
            self.versions.pop(name, None)
            return
        version = object()
        self.versions[name] = version
        task = asyncio.create_task(self.read(service_type, name, version))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def read(self, service_type, name, version):
        from zeroconf.asyncio import AsyncServiceInfo

        info = AsyncServiceInfo(service_type, name)
        # Fleet advertisements carry only TXT data and have no address to resolve.
        info.load_from_cache(self.client.zeroconf)
        if not info.properties:
            await info.async_request(self.client.zeroconf, 2000)
        if self.versions.get(name) is not version:
            return
        try:
            row = self.decode(service_type, info.properties)
        except (UnicodeError, ValueError, TypeError):
            return
        if row:
            self.rows[name] = service_type, row

    @staticmethod
    def decode(service_type, properties):
        node = properties.get(b"node", b"").decode()
        if not NODE_ID.fullmatch(node):
            return None
        if service_type == GATEWAY:
            return {"name": properties.get(b"title", b"").decode()[:120] or node,
                    "node": node.lower(), "tailnode": (properties.get(b"tailnode") or b"").decode().lower(),
                    "url": ""}
        data = json.loads(properties.get(b"report", b"{}"))
        if not isinstance(data, dict):
            return None
        observed_at = datetime.now(timezone.utc).isoformat()
        if service_type == CPU:
            return {"id": node, "online": True, "kinds": ["observe-only"], "slots": 1, "used_slots": 0,
                    "observed_at": observed_at, **cpu_metrics(data)}
        state, mode = data.get("state"), data.get("mode")
        gpus, free_gpus = data.get("gpus"), data.get("free_gpus")
        if state not in ("online", "limited", "unreachable") or mode not in ("controller", "hardware monitor"):
            return None
        if gpus is not None and (type(gpus) is not int or not 0 <= gpus <= 256):
            return None
        if free_gpus is not None and (type(free_gpus) is not int or gpus is None or not 0 <= free_gpus <= gpus):
            return None
        devices = []
        for index in range(8):
            try:
                measured = gpu_metrics(json.loads(properties.get(f"gpu{index}".encode(), b"null")))
            except (TypeError, ValueError):
                continue
            if measured:
                devices.append(measured)
        counts = {key: value for key in ("loaded_models", "active_jobs")
                  if type(value := data.get(key)) is int and 0 <= value <= 100000}
        return {"id": node, "role": "monitor", "state": state, "mode": mode,
                "gpus": gpus, "free_gpus": free_gpus, "devices": devices, "observed_at": observed_at,
                **counts}

    def inventory(self, service_type):
        return [row for kind, row in self.rows.values() if kind == service_type]

    async def close(self):
        if self.browser:
            await self.browser.async_cancel()
        for task in list(self.tasks):
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        if self.client:
            if self.info:
                await self.client.async_unregister_service(self.info)
            await self.client.async_close()
