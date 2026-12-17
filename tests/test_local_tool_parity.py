"""Opt-in cross-check against a local Harness checkout. No inference or provider access."""
import json
import os
from pathlib import Path
import subprocess

import pytest

from llm_gateway.dashboard import tool_runtime


@pytest.mark.parametrize(("profile", "name", "arguments"), [
    ("workspace_read", "read_workspace_file", {"path": "sample.txt"}),
    ("workspace_git", "get_workspace_git_status", {}),
    ("workspace_git", "get_workspace_git_diff", {"path": "sample.txt"}),
])
def test_local_chat_matches_delegated_worker(profile, name, arguments, tmp_path, monkeypatch):
    tools = Path(os.getenv("TEST_HARNESS_TOOLS", Path(__file__).resolve().parents[2] / "llm-harness/tools"))
    if not (tools / "gateway_subagent.py").is_file():
        pytest.skip("set TEST_HARNESS_TOOLS for local Harness integration")
    monkeypatch.syspath_prepend(str(tools))
    import gateway_subagent as worker
    from child_public_tools import call_tool, discover_tools
    from project_agent import _openai_tools

    root = tmp_path / "repo"
    root.mkdir()
    def git(*args):
        subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid",
                        "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args],
                       cwd=root, check=True, capture_output=True)
    git("init", "-q")
    sample = root / "sample.txt"
    sample.write_text("original\n")
    git("add", "sample.txt")
    git("commit", "-qm", "fixture")
    sample.write_text("updated\n")
    monkeypatch.setenv("GATEWAY_MCP_DIR", str(tmp_path / "mcp"))
    monkeypatch.setenv("CODEX_" + profile.upper() + "_MCP_SCRIPT", str(tools / (profile + "_mcp.py")))
    direct, dispatch = tool_runtime.available("gpu-rig/example", frozenset({profile}), root)
    worker._child_tools(tmp_path, tmp_path, profile, root)
    config = json.loads((tmp_path / "mcp.json").read_text())["mcpServers"][profile]
    bridge = {"name": profile, "tools": list(config["toolExposure"]),
              "command": [config["command"], *config["args"]],
              "reviewed_catalog": tools / "dashboard_tool_catalog.json"}
    bridge["definitions"] = discover_tools(bridge)
    def functions(rows):
        return {item["function"]["name"]: item["function"] for item in rows}
    assert functions(direct) == functions(_openai_tools(bridge))
    result = tool_runtime.call(dispatch, name, arguments)["structuredContent"]
    assert call_tool(bridge, name, arguments)["structuredContent"] == result
    assert "updated" in result.get("content", result.get("output", "")) or (
        name == "get_workspace_git_status" and "sample.txt" in result["output"])
