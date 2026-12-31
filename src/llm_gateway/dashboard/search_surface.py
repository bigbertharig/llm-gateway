"""Narrow the reviewed Harness discovery tool for model clients, keeping provider controls internal."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

FIELDS = {"query", "max_results"}


def exposed(tool):
    if tool["name"] != "search_web":
        return tool
    schema = tool["inputSchema"]
    props = {key: value for key, value in schema["properties"].items() if key in FIELDS}
    return {**tool, "description": "Search the public web. Use only public search terms. "
            "Check the returned source URLs before relying on snippets. Never include private data.",
            "inputSchema": {**schema, "properties": props, "additionalProperties": False}}


def route(packet, command):
    """Forward one stateless Harness MCP request. The operator retains the full Harness CLI."""
    method = packet.get("method")
    params = packet.get("params") or {}
    searching = method == "tools/call" and params.get("name") == "search_web"
    if searching:
        args = params.get("arguments")
        if not isinstance(args, dict) or set(args) - FIELDS:
            raise ValueError("unexpected model-facing search option")
        count = args.get("max_results", 5)
        if type(count) is not int or not 1 <= count <= 10:
            raise ValueError("invalid result count")
        packet = {**packet, "params": {**params, "arguments": {**args, "min_results": min(3, count)}}}
    if method == "tools/call" and not searching and params.get("name") not in ("fetch_page", "fetch_pdf_text"):
        raise ValueError("unknown research tool")
    if method not in ("initialize", "ping", "tools/list", "tools/call"):
        raise ValueError("unsupported MCP request")
    proc = subprocess.run(command, input=json.dumps(packet)+"\n", text=True, capture_output=True,
                          check=True, timeout=55 if method == "tools/call" else 8)
    reply = json.loads(proc.stdout)
    if reply.get("id") != packet.get("id"):
        raise ValueError("response identity mismatch")
    result = reply.get("result", {})
    if method == "tools/list":
        catalog = json.loads(Path(__file__).with_name("tool_catalog.json").read_text())
        reviewed = {row["name"]: row["input_schema_sha256"]
                    for row in catalog["servers"]["rig_search"]["tools"] if row["approval"] == "automatic"}
        for tool in result["tools"]:
            raw = json.dumps(tool["inputSchema"], sort_keys=True, separators=(",", ":")).encode()
            if hashlib.sha256(raw).hexdigest() != reviewed.get(tool["name"]):
                raise ValueError("unreviewed search tool schema")
        result["tools"] = [exposed(tool) for tool in result["tools"]]
    if searching and "result" in reply:
        data = result.get("structuredContent") or {}
        hits = [{k: row[k] for k in ("url", "title", "snippet") if k in row}
                for row in data.get("results", []) if isinstance(row, dict) and row.get("url")]
        public = {"results": hits, "result_count": len(hits)}
        if not hits:
            public["error"] = "No public results available for this query."
        reply["result"] = {"structuredContent": public, "isError": not hits,
                           "content": [{"type": "text", "text": json.dumps(public)}]}
    return reply


if __name__ == "__main__":
    for line in sys.stdin:
        packet = {}
        try:
            packet = json.loads(line)
            if not isinstance(packet, dict) or "id" not in packet:
                continue
            reply = route(packet, sys.argv[1:])
        except (OSError, TypeError, ValueError, KeyError, AttributeError, subprocess.SubprocessError):
            reply = {"jsonrpc": "2.0", "id": packet.get("id"),
                     "error": {"code": -32602, "message": "Invalid request or research tool unavailable"}}
        print(json.dumps(reply), flush=True)
