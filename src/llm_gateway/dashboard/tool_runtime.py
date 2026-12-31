"""Run reviewed harness MCP tools for a local dashboard model turn."""

from __future__ import annotations

import json
import hashlib
import subprocess
import time
import sqlite3
from . import connections
from pathlib import Path
from . import dashboard_mcp_servers


# Only these reviewed server/tool pairs may be used by local dashboard models.
# A new connector or tool does not implicitly gain local-model access.
LOCAL_READS = {
    "rig_info": {"get_rig_status", "get_model_status", "get_benchmark_status"},
    "rig_search": {"search_web", "fetch_page", "fetch_pdf_text"},
    "github_public": {"inspect_github_repo", "list_github_directory", "find_github_files",
                      "read_github_file", "get_github_commit", "compare_github_revisions",
                      "get_github_file_history"},
    "workspace_read": {"list_workspace_files", "find_workspace_files", "read_workspace_file",
                       "read_workspace_document_chunk", "search_workspace_text"},
    "workspace_git": {"get_workspace_git_status", "get_workspace_git_log", "get_workspace_git_diff",
                      "get_workspace_git_commit", "compare_workspace_git_revisions",
                      "read_workspace_file_at_revision", "get_workspace_file_history"},
    "local_agents": {"list_local_agents"},
}


class Dispatch(dict):
    def __init__(self, *, local_model=False, workspace=False):
        super().__init__()
        self.owners = {}
        self.local_model = local_model
        self.workspace = workspace

    def permits(self, server, name):
        if not self.local_model:
            return True
        if server in ("workspace_read", "workspace_git") and not self.workspace:
            return False
        return name in LOCAL_READS.get(server, ())


class DashboardToolError(RuntimeError):
    pass


def _launch(server: str, parent_route: str, workspace: Path | None = None) -> list[str] | None:
    try:
        return dashboard_mcp_servers.launch(server, parent_route, workspace=workspace)
    except ValueError as exc:
        raise DashboardToolError(str(exc)) from exc


def _request(command: list[str], method: str, params: dict | None = None, timeout: int = 10) -> dict:
    packet = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        packet["params"] = params
    try:
        run = subprocess.run(command, input=json.dumps(packet) + "\n", text=True,
                             capture_output=True, timeout=timeout)
        if run.returncode or not run.stdout.strip():
            raise DashboardToolError(f"MCP {method} failed (exit {run.returncode})")
        response = json.loads(run.stdout.splitlines()[0])
        if response.get("id") != 1 or "result" not in response:
            raise DashboardToolError(f"MCP {method} returned an invalid response")
        return response["result"]
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        raise DashboardToolError(f"MCP {method} failed: {type(exc).__name__}") from exc


def available(parent_route: str, allowed_servers: frozenset[str] | None = None,
              workspace: Path | None = None) -> tuple[list[dict], dict[str, tuple[list[str], dict]]]:
    """Use the gateway snapshot for permission and live tools/list for schemas."""
    try:
        catalog = dashboard_mcp_servers.catalog_servers()
    except ValueError as exc:
        raise DashboardToolError("Dashboard tool catalog is unavailable") from exc
    advertised = []
    dispatch = Dispatch(local_model=parent_route.startswith(("gpu-rig/", "fleet/")),
                        workspace=workspace is not None)
    allowed_servers = allowed_servers or frozenset()
    for server, entry in catalog.items():
        if allowed_servers is not None and server not in allowed_servers:
            continue
        if dispatch.local_model and server not in LOCAL_READS:
            continue
        if server == 'local_agents':
            if parent_route in ("cloud/codex", "cloud/claude-code", "cloud/claude", "cloud/openrouter"):
                parent_kind = 'cloud'
            elif parent_route.startswith('gpu-rig/') and parent_route != 'gpu-rig/':
                parent_kind = 'route'
            else:
                raise DashboardToolError('Unknown delegation parent')
            variant = parent_kind + ('/coding' if workspace is not None else '/chat')
        command = _launch(server, parent_route, workspace)
        if command is None:
            continue
        live = _request(command, "tools/list")
        schemas = {tool["name"]: tool for tool in live.get("tools", [])}
        for row in entry["tools"]:
            name = row["name"]
            if server == 'local_agents' and name == 'swap_local_agent_model' and parent_kind == 'route':
                continue
            if not dashboard_mcp_servers.tool_enabled(server, row):
                continue
            if server == "harness_tools" and name not in schemas:
                if any(item.startswith(name + "=") for item in command):
                    raise DashboardToolError("Harness tool contract changed; refresh the reviewed catalog")
                continue
            if not dispatch.permits(server, name):
                continue
            if name not in schemas or name in dispatch:
                raise DashboardToolError(f"Catalog and MCP tools disagree on {server}.{name}")
            schema = schemas[name]
            digest = hashlib.sha256(json.dumps(schema.get('inputSchema'),sort_keys=True,separators=(',',':')).encode()).hexdigest()
            expected = row.get('input_schema_sha256')
            if server == "rig_search" and name == "search_web":
                # search_surface checks the full upstream contract before narrowing it.
                from .search_surface import exposed
                view = exposed({"name": name, "inputSchema": row["input_schema"]})
                expected = connections.digest(view["inputSchema"])
            if server == 'local_agents' and name == 'delegate_task':
                variants = row.get('launcher_schemas')
                if not isinstance(variants, dict) or variants.get('version') != 1 or not isinstance(variants.get('sha256'), dict):
                    raise DashboardToolError('Unsupported delegation launcher schemas')
                expected = variants['sha256'].get(variant)
            if not expected or expected != digest:
                raise DashboardToolError(f'Reviewed and live MCP schemas disagree on {server}.{name}; refresh the reviewed catalog')
            advertised.append({"type": "function", "function": {
                "name": name, "description": schema.get("description", ""),
                "parameters": schema["inputSchema"]}})
            dispatch[name] = (command, schema["inputSchema"])
            dispatch.owners[name] = server
    return advertised, dispatch


def call(dispatch: dict, name: str, arguments: dict) -> dict:
    server = getattr(dispatch, "owners", {}).get(name)
    if isinstance(dispatch, Dispatch) and not dispatch.permits(server, name):
        raise DashboardToolError("Local models can only use approved read-only tools")
    if not server or server in connections.OFFICIAL:
        return _invoke(dispatch, name, arguments)
    if not connections.enabled(server):
        raise DashboardToolError("Connection disabled")
    start = time.monotonic()
    ok = False
    try:
        result = _invoke(dispatch, name, arguments)
        ok = True
        return result
    finally:
        try:
            connections.stats(server, name, time.monotonic()-start, ok)
        except (OSError, sqlite3.Error):
            pass  # Metrics must never cause an already completed action to be retried.


def _invoke(dispatch, name, arguments):
    if name not in dispatch or not isinstance(arguments, dict):
        raise DashboardToolError("Tool is unavailable")
    command, schema = dispatch[name]
    if set(arguments) - set(schema.get("properties", {})) or any(
            field not in arguments for field in schema.get("required", [])):
        raise DashboardToolError("Tool arguments do not match the published schema")
    result = _request(command, "tools/call", {"name": name, "arguments": arguments}, timeout=480)
    if result.get("isError"):
        details = result.get("content") or []
        reason = next((item.get("text", "") for item in details
                       if isinstance(item, dict) and item.get("type") == "text"), "")
        raise DashboardToolError(f"Tool {name} reported an error" +
                                 (f": {reason[:240]}" if isinstance(reason, str) and reason else ""))
    return result
