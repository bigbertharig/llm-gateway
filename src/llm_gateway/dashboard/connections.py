"""Reviewed MCP connections. Keep service ownership separate from the execution host."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3

# No URL, executable or credential can be supplied by a model or dashboard request.
CONTRACT = json.loads(Path(__file__).with_name("mcp_connections.json").read_text())
OFFICIAL = {name: (spec["label"], spec["url"], frozenset(spec["tools"]))
            for name, spec in CONTRACT["official"].items()}
PLANNED = {name: spec["label"] for name, spec in CONTRACT["planned"].items()}
# Existing deployment grants stay authoritative. These switches can only narrow them.
SWITCHES = {"harness_tools", "rig_search", "google_workspace", "github_public", "local_agents",
            "rig_info", "workspace_read", "workspace_git"}


def home():
    return Path(os.environ.get("GATEWAY_MCP_DIR", Path.home()/".local/share/llm-gateway/mcp"))


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def state(server):
    path = home() / (server + ".json")
    if not path.exists():
        return {"enabled": server in SWITCHES}
    value = json.loads(path.read_text())
    if type(value.get("enabled")) is not bool:
        raise ValueError("Invalid connection state")
    return value


def save(server, data):
    import tempfile
    root = home()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=root, mode="w", delete=False) as f:
        json.dump(data, f)
    os.replace(f.name, root / (server + ".json"))


def reviewed(server, data):
    if data.get("url") != OFFICIAL[server][1]:
        return []
    rows = data.get("tools", [])
    for row in rows:
        if (row["name"] not in OFFICIAL[server][2] or
                row["hash"] != digest(row["schema"]) or
                row["schema"].get("type") != "object"):
            raise ValueError("Invalid reviewed tool")
    return rows


def toggle(server, enabled, expected):
    if server not in SWITCHES | OFFICIAL.keys() or type(enabled) is not bool:
        raise ValueError("Connection cannot be changed")
    data = state(server)
    if digest(data) != expected:
        raise ValueError("Connection changed. Refresh settings.")
    if enabled and server in OFFICIAL and not reviewed(server, data):
        raise ValueError("Review provider tools on the controller first")
    save(server, dict(data, enabled=enabled))


def enabled(server):
    if server not in SWITCHES and server not in OFFICIAL:
        return server in {"local_control", "private_control", "gateway_reset"}
    data = state(server)
    return data["enabled"] and (server in SWITCHES or bool(reviewed(server, data)))


def entries():
    for name in OFFICIAL:
        data = state(name)
        if data["enabled"] and (rows := reviewed(name, data)):
            yield name, dict(family=name, origin="external", source_bundle="official",
                             tools=[dict(name=name+"__"+row["name"], approval="automatic",
                                         input_schema=row["schema"], input_schema_sha256=row["hash"])
                                    for row in rows])


def stats(server=None, tool=None, elapsed=0, ok=False):
    """Aggregate counts only. Never persist arguments, responses or authentication data."""
    path = home()/"usage.sqlite"
    if server is None and not path.exists():
        return {}
    home().mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=2)
    try:
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS usage (
                server TEXT, tool TEXT, calls INTEGER, errors INTEGER, ms INTEGER,
                PRIMARY KEY(server,tool))""")
            if server:
                db.execute("""INSERT INTO usage VALUES(?,?,1,?,?)
                    ON CONFLICT(server,tool) DO UPDATE SET calls=calls+1,
                    errors=errors+excluded.errors,ms=ms+excluded.ms""",
                           (server,tool,int(not ok),round(elapsed*1000)))
                return
            result = {}
            for key, name, calls, errors, ms in db.execute("SELECT * FROM usage ORDER BY tool"):
                result.setdefault(key, []).append(dict(tool=name, calls=calls, errors=errors,
                                                       mean_ms=round(ms/calls)))
            return result
    finally:
        db.close()


def inventory(catalog, mobile, can_manage):
    usage = stats()
    records = []
    def add(name, label, scope, source, status, names, data=None):
        records.append(dict(id=name, label=label, scope=scope, source=source,
                            mobile=name in mobile, status=status, tools=names,
                            usage=usage.get(name, []), editable=can_manage and data is not None,
                            enabled=bool(data and data["enabled"]), version=digest(data)))
    for name, entry in catalog.items():
        if name in OFFICIAL:
            continue
        data = state(name) if name in SWITCHES else None
        status = "Access policy" if data is None else "Allowed" if data["enabled"] else "Off"
        add(name, name.replace("_", " ").title(), "Outgoing" if entry["origin"]=="external"
            else "Internal", "Custom", status, [t["name"] for t in entry["tools"]], data)
    for name, (label, _, _) in OFFICIAL.items():
        data = state(name)
        names = [t["name"] for t in reviewed(name, data)]
        add(name, label, "Outgoing", "Official",
            ("Allowed" if data["enabled"] else "Off") if names else "Needs setup",
            names, data if names else None)
    for name, label in PLANNED.items():
        add(name, label, "Internal", "Custom", "Planned", [])
    for path in sorted((home()/"candidates").glob("*.json")):
        if re.fullmatch(r"[a-z0-9_-]{1,48}", path.stem):
            try:
                candidate = json.loads(path.read_text())
                if not isinstance(candidate, dict) or candidate.get("scope") not in ("Internal","Outgoing"):
                    continue
            except (OSError, ValueError):
                continue
            add("candidate_"+path.stem, path.stem, candidate["scope"], "Community",
                "Review required", [])
    return records
