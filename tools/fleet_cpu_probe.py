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
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


def request(base, method, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    with urlopen(Request(base + path, data=data, method=method,
                         headers={"Content-Type": "application/json"}), timeout=10) as response:
        return json.load(response)


def observe(base, node):
    path = "/nodes/" + node + "/heartbeat"
    while True:
        temperature = []
        for zone in Path("/sys/class/thermal").glob("thermal_zone*"):
            try:
                if "cpu" in (zone / "type").read_text().strip().lower():
                    temperature.append(int((zone / "temp").read_text()) / 1000)
            except (OSError, ValueError):
                continue
        try:
            request(base, "POST", path, {"kinds": ["observe-only"], "slots": 1,
                    "telemetry": {"schema": "cpu-worker-telemetry/1", "cpu_count": os.cpu_count(),
                                  "cpu_package_c": max(temperature, default=None)}})
        except OSError as exc:
            print(f"Fleet heartbeat failed: {exc}", file=sys.stderr, flush=True)
        time.sleep(10)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--node", default=socket.gethostname())
    ap.add_argument("--gateway", default="http://127.0.0.1:18082")
    ap.add_argument("--observe", action="store_true", help="Send heartbeats without accepting jobs")
    args = ap.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", args.node):
        ap.error("invalid node ID")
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
