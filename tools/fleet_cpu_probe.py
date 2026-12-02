#!/usr/bin/env python3
"""One-shot CPU worker used to verify Gateway fleet scheduling over the network."""
import argparse
import hashlib
import json
from urllib.request import Request, urlopen


def request(base, method, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    with urlopen(Request(base + path, data=data, method=method,
                         headers={"Content-Type": "application/json"}), timeout=10) as response:
        return json.load(response)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--node", required=True)
    ap.add_argument("--gateway", default="http://127.0.0.1:18082")
    args = ap.parse_args()
    base = args.gateway + "/v1/fleet"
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
