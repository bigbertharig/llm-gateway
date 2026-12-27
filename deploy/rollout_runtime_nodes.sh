#!/bin/bash
# Stop the local-model control plane, install one node contract, then start it cleanly.
set -euo pipefail

usage() {
  echo "Usage: $0 --node-id ID --runtime-origin http[s]://HOST [--check-only]" >&2
}

NODE_ID=""
RUNTIME_ORIGIN=""
CHECK_ONLY=0
while [ "$#" -gt 0 ]; do
  case "$1" in
    --node-id) NODE_ID="${2:?}"; shift 2 ;;
    --runtime-origin) RUNTIME_ORIGIN="${2:?}"; shift 2 ;;
    --check-only) CHECK_ONLY=1; shift ;;
    --help|-h) usage; exit 0 ;;
    *) usage; exit 64 ;;
  esac
done
[ -n "$NODE_ID" ] && [ -n "$RUNTIME_ORIGIN" ] || { usage; exit 64; }

GATEWAY_REPO="$(cd "$(dirname "$0")/.." && pwd)"
ORCHESTRATION_REPO="${ORCHESTRATION_REPO:-$HOME/llm_orchestration}"
CONNECTION_ENV="${ORCHESTRATION_CONNECTION_ENV:-$HOME/.config/llm-orchestration/gateway-connection.env}"
GATEWAY_UNIT="${GATEWAY_UNIT:-pi-gateway.service}"
ORCHESTRATION_UNIT="${ORCHESTRATION_UNIT:-orchestration-control.service}"
GATEWAY_DROPIN="/etc/systemd/system/${GATEWAY_UNIT}.d/runtime-node.conf"
ORCHESTRATION_DROPIN="/etc/systemd/system/${ORCHESTRATION_UNIT}.d/runtime-node.conf"

python_check() {
  "$GATEWAY_REPO/.venv/bin/python" - "$NODE_ID" "$RUNTIME_ORIGIN" <<'PY'
import sys
from llm_gateway.runtime_nodes import RuntimeNodeRegistry
RuntimeNodeRegistry({sys.argv[1]: sys.argv[2]})
PY
  "$ORCHESTRATION_REPO/.venv/bin/python" - "$NODE_ID" <<'PY'
import sys
from rig_control.node_contract import Node
Node(sys.argv[1])
PY
}

require_clean_source() {
  [ -z "$(git -C "$GATEWAY_REPO" status --porcelain)" ] || {
    echo "Gateway source has uncommitted changes; refusing rollout" >&2; exit 65; }
  [ -z "$(git -C "$ORCHESTRATION_REPO" status --porcelain)" ] || {
    echo "Orchestration source has uncommitted changes; refusing rollout" >&2; exit 65; }
}

preflight() {
  test -r "$CONNECTION_ENV" || { echo "Missing protected Orchestration connection environment" >&2; exit 66; }
  python_check
  require_clean_source
  systemctl is-active --quiet "$GATEWAY_UNIT"
  systemctl is-active --quiet "$ORCHESTRATION_UNIT"
  systemctl is-active --quiet pi-rig-tunnel.service
  curl -fsS http://127.0.0.1:11434/health >/dev/null
  curl -fsS http://127.0.0.1:11435/health >/dev/null
  echo "preflight passed: node=$NODE_ID runtime_origin=$RUNTIME_ORIGIN"
}

control_check() {
  set -a
  # Protected credentials stay in the process environment and are never printed.
  source "$CONNECTION_ENV"
  set +a
  NODE_ID="$NODE_ID" "$ORCHESTRATION_REPO/.venv/bin/python" <<'PY'
import json, os, uuid
import httpx

url = os.environ.get("ORCHESTRATION_URL", "http://127.0.0.1:8092").rstrip("/")
token = os.environ["ORCHESTRATION_CONTROL_TOKEN"]
node_id = os.environ["NODE_ID"]

def call(operation, arguments=None):
    request_id = "rollout-" + uuid.uuid4().hex
    response = httpx.post(url + "/v1/control", timeout=30,
        headers={"Authorization": "Bearer " + token},
        json={"schema": "orchestration-control/1", "request_id": request_id,
              "operation": operation, "arguments": arguments or {}})
    response.raise_for_status()
    value = response.json()
    if value.get("request_id") != request_id or not value.get("ok"):
        raise SystemExit("Orchestration contract check failed")
    return value["result"]

snapshot = call("snapshot")
node = snapshot.get("node") or {}
if node != {"schema": "orchestration-node/1", "node_id": node_id,
            "scope": "one-machine", "runtime_route_schema": "orchestration-runtime-route/1"}:
    raise SystemExit("Orchestration node descriptor mismatch")
status = call("rig.status")
profiles = status.get("profiles") or []
if isinstance(profiles, dict):
    profiles = [{"id": key, **row} for key, row in profiles.items()]
ready = next((row for row in profiles if row.get("state") == "ready" and
              row.get("id") in snapshot.get("profiles", {})), None)
if ready is None:
    raise SystemExit("No published ready profile is available for route verification")
route = call("route.prepare", {"profile": ready["id"], "ready_only": True}).get("route")
expected = {"schema": "orchestration-runtime-route/1", "node_id": node_id,
            "port": ready["port"]}
if route != expected:
    raise SystemExit("Orchestration runtime route mismatch")
print(json.dumps({"node_id": node_id, "profile": ready["id"], "port": ready["port"]}))
PY
}

gateway_check() {
  NODE_ID="$NODE_ID" "$GATEWAY_REPO/.venv/bin/python" <<'PY'
import json, os
from pathlib import Path
import httpx

headers = {}
key_path = Path(os.environ.get("GATEWAY_API_KEYS_FILE", "/etc/llm-gateway/api_keys"))
try:
    key = next(line.strip() for line in key_path.read_text().splitlines()
               if line.strip() and not line.lstrip().startswith("#"))
except (OSError, StopIteration):
    key = ""
if key:
    headers["Authorization"] = "Bearer " + key

node_id = os.environ["NODE_ID"]
with httpx.Client(base_url="http://127.0.0.1:8080", headers=headers, timeout=30) as client:
    client.get("/health").raise_for_status()
    roster = client.get("/v1/rig/ready-roster")
    roster.raise_for_status()
    row = next((item for item in roster.json().get("data", [])
                if item.get("node_id") == node_id and item.get("tokenizer_path") == "/tokenize"), None)
    if row is None:
        raise SystemExit("Gateway ready roster has no tokenizer-capable route for the node")
    tokenized = client.post("/tokenize", headers={**headers, "X-Require-Ready": "true"},
                            json={"model": row["id"], "content": "coordinated rollout check"})
    tokenized.raise_for_status()
    if not isinstance(tokenized.json().get("tokens"), list):
        raise SystemExit("Gateway tokenizer route returned no tokens")
    print(json.dumps({"node_id": node_id, "model": row["id"],
                      "token_count": len(tokenized.json()["tokens"])}))
PY
}

install_dropins() {
  local temp_dir
  temp_dir="$(mktemp -d)"
  sed -e "s|@NODE_ID@|$NODE_ID|g" \
    "$ORCHESTRATION_REPO/deploy/orchestration-runtime-node.conf.template" \
    > "$temp_dir/orchestration.conf"
  sed -e "s|@NODE_ID@|$NODE_ID|g" -e "s|@RUNTIME_ORIGIN@|$RUNTIME_ORIGIN|g" \
    "$GATEWAY_REPO/deploy/pi-gateway-runtime-node.conf.template" \
    > "$temp_dir/gateway.conf"
  sudo -n install -d -m 755 "$(dirname "$ORCHESTRATION_DROPIN")" "$(dirname "$GATEWAY_DROPIN")"
  python3 "$GATEWAY_REPO/deploy/render_unit.py" pi-gateway.service > "$temp_dir/pi-gateway.service"
  sudo -n install -m 644 "$temp_dir/pi-gateway.service" "/etc/systemd/system/$GATEWAY_UNIT"
  sudo -n install -m 644 "$temp_dir/orchestration.conf" "$ORCHESTRATION_DROPIN"
  sudo -n install -m 644 "$temp_dir/gateway.conf" "$GATEWAY_DROPIN"
  rm -rf "$temp_dir"
  sudo -n systemctl daemon-reload
}

wait_http() {
  local url="$1"
  for _ in $(seq 1 40); do
    curl -fsS "$url" >/dev/null 2>&1 && return 0
    sleep 0.25
  done
  return 1
}

preflight
[ "$CHECK_ONLY" -eq 0 ] || exit 0
install_dropins
# No mixed contract window: take both control services down before either new process starts.
sudo -n systemctl stop "$GATEWAY_UNIT" "$ORCHESTRATION_UNIT"
sudo -n systemctl start "$ORCHESTRATION_UNIT"
wait_http http://127.0.0.1:8092/health
control_check
sudo -n systemctl start "$GATEWAY_UNIT"
wait_http http://127.0.0.1:8080/health
gateway_check
echo "coordinated runtime-node rollout passed"
