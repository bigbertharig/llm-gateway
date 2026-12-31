"""Serve tool discovery locally. Send only validated MCP calls over the pinned rig SSH route."""
import json
import subprocess
import sys
from rig_search import mcp

COMMAND = ["ssh", "-T", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes", "-oConnectTimeout=6",
           "rig", "cd ~/.cache/gateway-test-worker/readonly-e56b09d && exec ../search-env/bin/python -B search.py"]


def dispatch(packet):
    if packet.get("method") != "tools/call":
        return mcp.handle(packet, "")
    params = packet.get("params") or {}
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": params.get("name"), "arguments": params.get("arguments", {})}}
    try:
        run = subprocess.run(COMMAND, input=json.dumps(call)+"\n", timeout=45, check=True,
                             capture_output=True, text=True)
        result = json.loads(run.stdout)["result"]
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        result = {"isError": True, "content": [{"type": "text", "text": "Public research worker unavailable"}]}
    return {"jsonrpc": "2.0", "id": packet["id"], "result": result}


if __name__ == "__main__":
    for line in sys.stdin:
        reply = dispatch(json.loads(line))
        if reply:
            print(json.dumps(reply), flush=True)
