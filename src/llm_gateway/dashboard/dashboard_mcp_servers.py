"""One launch and permission contract for local and cloud dashboard turns."""

from __future__ import annotations

import json
import os
import sys
from . import connections
from pathlib import Path
from urllib.parse import urlsplit

TOOL_CATALOG = Path(__file__).with_name("tool_catalog.json")


def readonly_script(filename):
    """Opt-in headless deployment. Only the read-only subset is installed here."""
    root = Path.home() / ".local/share/llm-gateway/readonly-e56b09d"
    path = root / filename
    if filename in {"public.py", "status.py", "workspace_read_mcp.py", "workspace_git_mcp.py",
                    "github_public_mcp.py"} and path.is_file():
        return path
    return None


def harness_tool_script(override: str, filename: str) -> Path:
    """Resolve a Harness server without binding Gateway to one user's home."""
    configured = os.getenv(override)
    if configured:
        return Path(configured).resolve()
    root = os.getenv('HARNESS_TOOLS_DIR')
    if root:
        return (Path(root) / filename).resolve()
    try:
        from llm_harness.tools import script
        return script(filename.removesuffix('.py'))
    except (ImportError, ValueError):
        return readonly_script(filename)



MODE_SERVERS = {
    "chat": frozenset({"local_agents", "rig_info", "rig_search", "google_workspace", "github_public"}),
    "coding": frozenset({"local_agents", "rig_info", "workspace_read", "workspace_git"}),
}
DEFAULT_MOBILE_SERVERS = frozenset({
    "local_agents", "rig_info", "rig_search", "google_workspace", "github_public",
    "workspace_read", "workspace_git", "local_control", "private_control",
})


def remote_tool_servers() -> set[str]:
    configured = os.getenv(
        "REMOTE_TOOL_SERVERS",
        os.getenv("MOBILE_TOOL_SERVERS", ",".join(sorted(DEFAULT_MOBILE_SERVERS))),
    )
    return {name.strip() for name in configured.split(",")}


def catalog_servers() -> dict:
    try:
        data = json.loads(TOOL_CATALOG.read_text(encoding="utf-8"))
        if data.get("schema_version") != 1 or not isinstance(data.get("servers"), dict):
            raise ValueError("unsupported catalog")
        return {**data["servers"], **dict(connections.entries())}
    except (OSError, ValueError, TypeError) as exc:
        raise ValueError("Dashboard tool catalog is unavailable; sync from harness") from exc


def mode_servers(mode: str) -> frozenset[str]:
    """Select the permitted surfaces from the one harness-owned dashboard catalog."""
    if mode not in MODE_SERVERS:
        raise ValueError("invalid dashboard tool mode")
    return frozenset(name for name in catalog_servers()
                     if (name == "harness_tools" or name in MODE_SERVERS[mode] or name in connections.OFFICIAL)
                     and connections.enabled(name))


def surface_servers(mode: str, surface: str = "local") -> frozenset[str]:
    """Keep mobile tool grants independent from the local conversation settings."""
    base = mode_servers(mode)
    if surface == "local":
        return base
    if surface != "mobile":
        raise ValueError("invalid dashboard surface")
    return (base & remote_tool_servers()) - {"harness_tools"}


def surface_control_servers(surface: str, access: str) -> frozenset[str]:
    """Return operator command tools while preserving the remote deployment override."""
    if access not in ("workspace", "local", "full"):
        raise ValueError("invalid dashboard access")
    requested = ({"local_control"} if access in ("local", "full") else set())
    if access == "full":
        requested.add("private_control")
    if surface == "local":
        return frozenset(requested)
    if surface != "mobile":
        raise ValueError("invalid dashboard surface")
    return frozenset(requested & remote_tool_servers())


def launch(server: str, parent_route: str | None = None, *, cloud: bool = False,
           workspace: Path | None = None, conversation_id: str | None = None) -> list[str] | None:
    """Build the same harness MCP server for either dashboard model family."""
    if not connections.enabled(server):
        return None
    if server == "harness_tools":
        from ..harness_client import local_connection, tool_status
        config = local_connection()
        if not config:
            return None
        status = tool_status()
        approved = [row["name"] + "=" + row["input_schema_sha256"]
                    for row in catalog_servers()[server]["tools"]
                    if row["name"] in status["tools"] and tool_enabled(server, row)]
        if not approved:
            return None
        return [str(config[1]), "-I", "-m", "llm_harness.tool_client",
                "--config", str(config[0]), "--approved", *approved]
    if server in connections.OFFICIAL:
        return [sys.executable, "-I", str(Path(__file__).with_name("official_mcp.py")), "serve", server]
    if server == "local_agents":
        configured = os.getenv("CODEX_LOCAL_AGENT_MCP_SCRIPT")
        if not configured:
            return None
        script = Path(configured).resolve()
        if not script.is_file():
            raise ValueError("Local agent MCP script is unavailable")
        receipts = Path(os.getenv("CODEX_LOCAL_AGENT_RECEIPTS") or
                        (Path.home() / ".local/share/llm-gateway/local-agent-receipts"))
        receipts.mkdir(parents=True, exist_ok=True)
        parent = ["--cloud-parent"] if cloud and parent_route is None else ["--parent-route", str(parent_route)]
        scope = (["--workspace-root", str(workspace), "--coding-only"]
                 if workspace is not None else [])
        return [sys.executable, str(script), *parent, "--receipt-dir", str(receipts), *scope]
    if server == "rig_search":
        adapter = [sys.executable, str(Path(__file__).with_name("search_surface.py")), sys.executable]
        configured = os.getenv("CODEX_SEARCH_MCP_SCRIPT")
        if not configured:
            script = readonly_script("public.py")
            return [*adapter, str(script)] if script else None
        script = Path(configured).resolve()
        env_file = os.getenv("CODEX_SEARCH_MCP_ENV_FILE")
        if not script.is_file() or not env_file or not Path(env_file).is_file():
            raise ValueError("Search MCP provider config is unavailable")
        endpoint = os.getenv("CODEX_SEARCH_MCP_ENDPOINT", "http://127.0.0.1:8888")
        parsed = urlsplit(endpoint)
        if parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost"):
            raise ValueError("Search MCP endpoint must be Pi loopback HTTP")
        return [*adapter, str(script), "--env-file", env_file, "--endpoint", endpoint]
    if server == "rig_info":
        configured = os.getenv("CODEX_RIG_INFO_MCP_SCRIPT")
        if not configured and os.getenv("CODEX_LOCAL_AGENT_MCP_SCRIPT"):
            sibling = Path(os.environ["CODEX_LOCAL_AGENT_MCP_SCRIPT"]).with_name("rig_info_mcp.py")
            configured = str(sibling) if sibling.is_file() else None
        if not configured:
            script = readonly_script("status.py")
            return [sys.executable, str(script)] if script else None
        script = Path(configured).resolve()
        if not script.is_file():
            raise ValueError("Rig information MCP script is unavailable")
        return [sys.executable, str(script)]
    if server == "google_workspace":
        if os.getenv("GOOGLE_WORKSPACE_ENABLED") != "1":
            return None
        script = harness_tool_script("GOOGLE_WORKSPACE_MCP_SCRIPT", "google_workspace_mcp.py")
        if script is None:
            return None
        if not script.is_file():
            raise ValueError("Google Workspace MCP script is unavailable")
        return [sys.executable, str(script)]
    if server == "github_public":
        script = harness_tool_script("GITHUB_PUBLIC_MCP_SCRIPT", "github_public_mcp.py")
        if script is None:
            return None
        if not script.is_file():
            raise ValueError("Public GitHub MCP script is unavailable")
        return [sys.executable, str(script)]
    if server in ("local_control", "private_control"):
        script = harness_tool_script("CODEX_HOST_CONTROL_MCP_SCRIPT", "host_control_mcp.py")
        if script is None:
            return None
        if not script.is_file():
            raise ValueError("Host control MCP script is unavailable")
        return [sys.executable, str(script), "--scope",
                "local" if server == "local_control" else "full"]
    if server == "workspace_read":
        if workspace is None:
            return None
        configured = os.getenv("CODEX_WORKSPACE_READ_MCP_SCRIPT")
        if not configured and os.getenv("CODEX_LOCAL_AGENT_MCP_SCRIPT"):
            sibling = Path(os.environ["CODEX_LOCAL_AGENT_MCP_SCRIPT"]).with_name("workspace_read_mcp.py")
            configured = str(sibling) if sibling.is_file() else None
        script = (Path(configured).resolve() if configured else
                  harness_tool_script('CODEX_WORKSPACE_READ_MCP_SCRIPT', 'workspace_read_mcp.py'))
        if script is None:
            return None
        if not script.is_file():
            raise ValueError("Workspace read MCP script is unavailable")
        return [sys.executable, str(script), "--root", str(workspace)]
    if server == "workspace_git":
        if workspace is None:
            return None
        script = harness_tool_script("CODEX_WORKSPACE_GIT_MCP_SCRIPT", "workspace_git_mcp.py")
        if script is None:
            return None
        if not script.is_file():
            raise ValueError("Workspace Git MCP script is unavailable")
        return [sys.executable, str(script), "--root", str(workspace)]
    if server == "gateway_reset":
        if not cloud or not conversation_id or not conversation_id.isalnum():
            return None
        script = harness_tool_script("CODEX_GATEWAY_RESET_MCP_SCRIPT", "gateway_reset_mcp.py")
        if script is None:
            return None
        if not script.is_file():
            raise ValueError("Gateway reset MCP script is unavailable")
        return [sys.executable, str(script), '--conversation-id', conversation_id,
                '--gateway', os.getenv('LLM_GATEWAY_URL', 'http://127.0.0.1:8080')]

    return None


def tool_enabled(server: str, tool: dict) -> bool:
    """An imported artifact cannot silently widen the deployment's existing grants."""
    if tool.get('approval') != 'automatic':
        return False
    if server == 'local_agents' and tool.get('name') == 'swap_local_agent_model':
        return os.getenv('GATEWAY_ALLOW_AGENT_MODEL_SWAP') == '1'
    return True


def cloud_config(workspace: Path | None = None, *, cloud_route: str | None = None, mode: str = 'coding',
                 conversation_id: str | None = None, surface: str = "local") -> dict:
    allowed = surface_servers(mode, surface) | ({"gateway_reset"} if conversation_id and surface == "local" else set())
    servers = {}
    for name, entry in catalog_servers().items():
        if name not in allowed:
            continue
        command = launch(name, cloud_route if name == "local_agents" else None, cloud=True, workspace=workspace, conversation_id=conversation_id)
        if command is None:
            continue
        enabled = [row["name"] for row in entry["tools"] if tool_enabled(name, row)]
        if name == "harness_tools":
            enabled = [item.split("=", 1)[0] for item in command[command.index("--approved")+1:]]
        servers[name] = {"command": command[0], "args": command[1:],
                         "enabled_tools": enabled,
                         "tool_timeout_sec": 480 if name == "local_agents" else 60 if name == "rig_search" or name in connections.OFFICIAL else 30}
    return {"mcp_servers": servers}
