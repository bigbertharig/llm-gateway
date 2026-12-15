#!/usr/bin/env python3
"""CPU worker heartbeat and one-shot fleet scheduling probe."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import sys
import time
from uuid import uuid4
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


def request(base, method, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    with urlopen(Request(base + path, data=data, method=method,
                         headers={"Content-Type": "application/json"}), timeout=10) as response:
        return json.load(response)


def telemetry():
    temperature = []
    for zone in Path("/sys/class/thermal").glob("thermal_zone*"):
        try:
            if "cpu" in (zone / "type").read_text().strip().lower():
                temperature.append(int((zone / "temp").read_text()) / 1000)
        except (OSError, ValueError):
            continue
    result = {"schema": "cpu-worker-telemetry/1", "cpu_count": os.cpu_count(),
              "cpu_package_c": max(temperature, default=None), "load_1m": round(os.getloadavg()[0], 2)}
    try:
        memory = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, _, value = line.partition(":")
            if key in {"MemTotal", "MemAvailable"}:
                memory[key] = int(value.split()[0]) // 1024
        result["ram_mib"] = memory["MemTotal"]
        result["ram_available_mib"] = memory["MemAvailable"]
        result["uptime_s"] = int(float(Path("/proc/uptime").read_text().split()[0]))
    except (OSError, KeyError, IndexError, ValueError):
        pass
    return result


def discover(node):
    from zeroconf import IPVersion, ServiceInfo, Zeroconf

    service_type = "_llm-cpu._tcp.local."
    instance = uuid4().hex
    publisher = Zeroconf(ip_version=IPVersion.V4Only)
    first = True
    try:
        while True:
            info = ServiceInfo(service_type, f"{instance}.{service_type}", port=0,
                               properties={"node": node, "report": json.dumps(telemetry(), separators=(",", ":")),
                                           "tick": str(int(time.monotonic()))},
                               server=f"{instance}.local.", host_ttl=45, other_ttl=45)
            if first:
                publisher.register_service(info)
                first = False
            else:
                publisher.update_service(info)
            time.sleep(10)
    finally:
        publisher.close()


def observe(base, node):
    path = "/nodes/" + node + "/heartbeat"
    while True:
        try:
            request(base, "POST", path, {"kinds": ["observe-only"], "slots": 1,
                    "telemetry": telemetry()})
        except OSError as exc:
            print(f"Fleet heartbeat failed: {exc}", file=sys.stderr, flush=True)
        time.sleep(10)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--node", default=socket.gethostname())
    ap.add_argument("--gateway", default=os.getenv("GATEWAY_TUNNEL_URL"))
    ap.add_argument("--observe", action="store_true", help="Send heartbeats without accepting jobs")
    args = ap.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", args.node):
        ap.error("invalid node ID")
    if args.observe and not args.gateway:
        discover(args.node)
        return
    args.gateway = args.gateway or "http://127.0.0.1:18082"
    url = urlsplit(args.gateway)
    if (url.scheme != "http" or url.hostname not in ("127.0.0.1", "::1", "localhost")
            or url.username or url.password or url.query or url.fragment or url.path not in ("", "/")):
        ap.error("use the loopback endpoint of the trusted Gateway SSH tunnel")
    base = args.gateway.rstrip("/") + "/v1/fleet"
    if args.observe:
        observe(base, args.node)
        return
    request(base, "POST", "/nodes/" + args.node + "/heartbeat", {"kinds": ["digest"], "slots": 1})
    job = request(base, "POST", "/nodes/" + args.node + "/claim")
    if job is None:
        print(json.dumps({"node": args.node, "claimed": False}))
        return
    text = job["payload"]["text"]
    digest = hashlib.sha256(text.encode()).hexdigest()
    result = request(base, "POST", "/nodes/" + args.node + "/complete",
                     {"id": job["id"], "claim": job["claim"], "result": {"sha256": digest}})
    print(json.dumps({"node": args.node, "job": job["id"], "state": result["state"], "sha256": digest}))


if __name__ == "__main__":
    main()
