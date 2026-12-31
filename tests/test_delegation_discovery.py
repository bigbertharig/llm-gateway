"""Exercise real launcher variants when the sibling Harness checkout is present."""
import os
from pathlib import Path

import pytest

from llm_gateway.dashboard import chat, dashboard_mcp_servers as servers, tool_runtime


@pytest.mark.parametrize("prompt", [
    "use agents", "Use an agent", "Use two local agents", "ask a subagent",
    "spawn parallel agents", "delegate this", "Use local model agents", "/local-agent inspect",
])
def test_direct_delegation(prompt):
    assert "local_agents" in chat.chat_tool_servers(prompt)


@pytest.mark.parametrize("prompt", [
    "Do not use local agents", "don't use agents", "Use agents? No agents please.",
    "The phrase 'use agents' is an example", 'Explain “use agents”', "`use agents`",
    "> use agents", "Use cloud agents", "how many local agents fit?", "spawn a process",
])
def test_no_delegation(prompt):
    assert "local_agents" not in chat.chat_tool_servers(prompt)


@pytest.mark.parametrize("parent", ["gpu-rig/example", "cloud/claude", "cloud/openrouter",
                                    "cloud/codex", "cloud/claude-code"])
@pytest.mark.parametrize("coding", [False, True])
def test_real_launcher(parent, coding, tmp_path, monkeypatch):
    default = Path(__file__).resolve().parents[2] / "llm-harness/tools/gateway_subagent_mcp.py"
    script = Path(os.getenv("TEST_HARNESS_MCP", default))
    if not script.exists():
        pytest.skip("set TEST_HARNESS_MCP for cross-repository discovery")
    monkeypatch.setenv("CODEX_LOCAL_AGENT_MCP_SCRIPT", str(script))
    monkeypatch.setenv("CODEX_LOCAL_AGENT_RECEIPTS", str(tmp_path / "receipts"))
    monkeypatch.delenv("GATEWAY_ALLOW_AGENT_MODEL_SWAP", raising=False)
    workspace = tmp_path if coding else None
    _, dispatch = tool_runtime.available(parent, frozenset({"local_agents"}), workspace)
    if parent.startswith("gpu-rig/"):
        assert set(dispatch) == {"list_local_agents"}
        return
    assert set(dispatch) == {"list_local_agents", "delegate_task"}
    command, schema = dispatch["delegate_task"]
    assert parent in command
    if parent in {"cloud/codex", "cloud/claude-code"}:
        route = None if parent == "cloud/codex" else parent
        config = servers.cloud_config(workspace, mode="coding" if coding else "chat", cloud_route=route)
        entry = config["mcp_servers"]["local_agents"]
        actual = tool_runtime._request([entry["command"], *entry["args"]], "tools/list")
        assert next(t["inputSchema"] for t in actual["tools"] if t["name"] == "delegate_task") == schema
    fields = schema["properties"]
    assert ("candidate_id" in fields) == parent.startswith("cloud/")
    assert fields["tool_profile"]["enum"] == (
        ["none", "workspace_read", "workspace_git"] if coding else ["none", "public_research", "google_workspace"])
    bad = {"agent_type": "coding", "task": "test", "tool_profile": "public_research" if coding else "workspace_read"}
    assert tool_runtime._request(command, "tools/call", {"name": "delegate_task", "arguments": bad})["isError"]


def test_launcher_schema_drift_rejected(monkeypatch):
    monkeypatch.setattr(tool_runtime, "_launch", lambda *args: ["unused"])
    rows = servers.catalog_servers()["local_agents"]["tools"]
    live = [{"name": r["name"], "inputSchema": r["input_schema"]} for r in rows]
    next(row for row in live if row["name"] == "list_local_agents")["inputSchema"] = {"type": "integer"}
    monkeypatch.setattr(tool_runtime, "_request", lambda *args: {"tools": live})
    with pytest.raises(tool_runtime.DashboardToolError, match="schemas disagree"):
        tool_runtime.available("gpu-rig/example", frozenset({"local_agents"}))
    with pytest.raises(tool_runtime.DashboardToolError, match="Unknown delegation parent"):
        tool_runtime.available("cloud/unknown", frozenset({"local_agents"}))
