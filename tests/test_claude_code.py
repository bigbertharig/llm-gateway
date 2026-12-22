"""Claude Code subscription bridge contracts without external model calls."""

import asyncio
import json

from llm_gateway.dashboard.claude_code import ClaudeCodeBridge


def test_account_status_reports_subscription_without_credentials(tmp_path):
    bridge = ClaudeCodeBridge()
    calls = []

    async def run(*args, **kwargs):
        calls.append(args)
        return 0, json.dumps({"loggedIn": True, "authMethod": "claude.ai",
                              "email": "operator@example.test", "subscriptionType": "pro"}), ""

    bridge._run = run
    async def check():
        status = await bridge.account()
        assert await bridge.account() == status
        return status
    status = asyncio.run(check())
    assert status["connected"] is True
    assert status["auth_method"] == "claude.ai"
    assert "token" not in json.dumps(status).lower()
    assert len(calls) == 1


def test_new_and_resumed_turns_use_persistent_claude_session(tmp_path, monkeypatch):
    bridge = ClaudeCodeBridge()
    calls = []
    monkeypatch.setattr("llm_gateway.dashboard.claude_code.dashboard_mcp_servers.cloud_config",
                        lambda *args, **kwargs: {"mcp_servers": {}})

    async def run(*args, **kwargs):
        calls.append(args)
        return 0, json.dumps({"type": "result", "subtype": "success", "result": "Done.",
                              "session_id": "11111111-1111-4111-8111-111111111111",
                              "usage": {"input_tokens": 5, "output_tokens": 2}}), ""

    bridge._run = run
    first = asyncio.run(bridge.turn(None, "First", workspace=tmp_path))
    second = asyncio.run(bridge.turn(first["session_id"], "Second", workspace=tmp_path))
    assert "--session-id" in calls[0] and "--resume" not in calls[0]
    assert "--resume" in calls[1]
    assert second["answer"] == "Done."


def test_native_mode_uses_cli_servers_without_exposing_credentials(tmp_path, monkeypatch):
    from pathlib import Path
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("GATEWAY_CLAUDE_NATIVE", "1")
    monkeypatch.setattr("llm_gateway.dashboard.claude_code.dashboard_mcp_servers.cloud_config",
                        lambda *args, **kwargs: {"mcp_servers": {}})
    config = tmp_path / ".claude.json"
    config.write_text('{"mcpServers":{"example":{"headers":{"Authorization":"secret-value"}}}}')
    bridge = ClaudeCodeBridge()
    calls = []

    async def run(*args, **kwargs):
        if args[0] == "auth":
            return 0, json.dumps({"loggedIn": True, "email": "test@example.test"}), ""
        calls.append((args, kwargs))
        return 0, '{"result":"ok"}', ""

    bridge._run = run
    for access, surface in [("local", "mobile"), ("full", "local"), ("workspace", "mobile")]:
        asyncio.run(bridge.turn("existing", "test", workspace=tmp_path, access=access, surface=surface))
    for args, kwargs in calls[:2]:
        assert args[args.index("--permission-mode") + 1] == "bypassPermissions"
        assert "--safe-mode" not in args and "--restricted" not in args
        assert str(config) in args and "secret-value" not in str(args)
        assert "--resume" in args and kwargs["env"]["CLAUDE_SECURESTORAGE_CONFIG_DIR"] == str(tmp_path / ".claude")
    assert "--strict-mcp-config" in calls[0][0] and "--settings" in calls[0][0]
    assert "--strict-mcp-config" not in calls[1][0] and "--settings" not in calls[1][0]
    args, kwargs = calls[2]
    assert "--safe-mode" in args and "--restricted" in args and kwargs["env"] is None
    assert "bypassPermissions" not in args and str(config) not in args


def test_access_levels_expand_only_registered_workspaces(tmp_path, monkeypatch):
    monkeypatch.delenv("GATEWAY_CLAUDE_NATIVE", raising=False)
    bridge = ClaudeCodeBridge()
    workspace = tmp_path / "selected"
    other = tmp_path / "other"
    missing = tmp_path / "missing"
    workspace.mkdir()
    other.mkdir()
    calls = []
    monkeypatch.setattr("llm_gateway.dashboard.claude_code.dashboard_mcp_servers.cloud_config",
                        lambda *args, **kwargs: {"mcp_servers": {}})

    async def run(*args, **kwargs):
        calls.append(args)
        return 0, json.dumps({"type": "result", "subtype": "success", "result": "Done.",
                              "session_id": "11111111-1111-4111-8111-111111111111",
                              "usage": {}}), ""

    bridge._run = run
    asyncio.run(bridge.turn(None, "Bound", workspace=workspace, access="workspace",
                            additional_workspaces=[other]))
    asyncio.run(bridge.turn(None, "Local", workspace=workspace, access="local",
                            additional_workspaces=[workspace, other, missing]))
    asyncio.run(bridge.turn(None, "Full", workspace=workspace, access="full",
                            additional_workspaces=[other]))

    assert "--restricted" in calls[0] and "--add-dir" not in calls[0]
    assert "--restricted" in calls[1]
    add_at = calls[1].index("--add-dir")
    assert calls[1][add_at + 1] == str(other.resolve())
    assert str(workspace.resolve()) not in calls[1][add_at + 1:]
    assert str(missing.resolve()) not in calls[1]
    assert "--restricted" not in calls[2] and "--add-dir" not in calls[2]


def test_native_mcp_is_scoped_to_session_surface_and_access(tmp_path, monkeypatch):
    monkeypatch.delenv("GATEWAY_CLAUDE_NATIVE", raising=False)
    from pathlib import Path
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr("llm_gateway.dashboard.claude_code.dashboard_mcp_servers.cloud_config",
                        lambda *args, **kwargs: {"mcp_servers": {}})
    endpoint = {"type": "http", "url": "https://example.test/mcp"}
    (tmp_path / ".claude.json").write_text(json.dumps({"mcpServers": {
        "blog": endpoint, "shell": {"command": "no"}, "other": endpoint,
        "secret": {**endpoint, "headers": {"Authorization": "private"}},
    }}))
    monkeypatch.setenv("GATEWAY_CLAUDE_MCP_MOBILE", json.dumps({
        "blog": ["profile"], "shell": ["run"], "secret": ["test"]}))
    monkeypatch.setenv("GATEWAY_CLAUDE_MCP_SESSIONS", "linked")
    monkeypatch.delenv("GATEWAY_CLAUDE_MCP_LOCAL", raising=False)
    bridge = ClaudeCodeBridge()
    calls = []

    async def run(*args, **kwargs):
        if args[0] == "auth":
            return 0, json.dumps({"loggedIn": True, "email": "test@example.test"}), ""
        calls.append((args, kwargs))
        return 0, json.dumps({"result": "ok"}), ""

    bridge._run = run
    for sid, surface, access in [("linked", "local", "local"), ("other", "mobile", "local"),
                                 ("linked", "mobile", "workspace"), ("linked", "mobile", "local")]:
        asyncio.run(bridge.turn(sid, "test", workspace=tmp_path, surface=surface, access=access))
    for args, kwargs in calls[:-1]:
        assert "--safe-mode" in args and kwargs["env"] is None
    args, kwargs = calls[-1]
    assert "--safe-mode" not in args and "--restricted" in args and "--strict-mcp-config" in args
    assert args[args.index("--resume") + 1] == "linked"
    assert args[args.index("--permission-mode") + 1] == "dontAsk"
    assert args[args.index("--allowedTools") + 1] == "mcp__blog__profile"
    assert json.loads(args[args.index("--mcp-config") + 1]) == {"mcpServers": {"blog": endpoint}}
    assert kwargs["env"]["CLAUDE_SECURESTORAGE_CONFIG_DIR"] == str(tmp_path / ".claude")


def test_subscription_usage_reads_only_meter_data_without_a_prompt():
    bridge = ClaudeCodeBridge()
    calls = []

    async def run(*args, **kwargs):
        calls.append(args)
        assert "--no-session-persistence" in args
        requests = [json.loads(line) for line in kwargs["input_data"].splitlines()]
        assert requests[1]["request"] == {"subtype": "get_usage", "skip_behaviors": True}
        assert all(request["type"] == "control_request" for request in requests)
        return 0, json.dumps({"type": "control_response", "response": {
            "request_id": "usage", "subtype": "success", "response": {"rate_limits": {
                "extra_usage": {"used_credits": 100},
                "limits": [
                    {"kind": "session", "group": "session", "percent": 24, "resets_at": None},
                    {"kind": "weekly_all", "group": "weekly", "percent": 31,
                     "resets_at": "2026-12-22T00:00:00Z"},
                    {"kind": "weekly_scoped", "group": "weekly", "percent": 17,
                     "scope": {"model": {"display_name": "Sonnet"}}},
                ],
            }}
        }}), ""

    bridge._run = run
    async def check():
        status = await bridge.subscription_limits()
        assert status == {"state": "available", "windows": [
            {"label": "5-hour", "used_percent": 24, "resets_at": None},
            {"label": "Weekly", "used_percent": 31, "resets_at": 1797897600},
            {"label": "Weekly · Sonnet", "used_percent": 17, "resets_at": None},
        ]}
        assert await bridge.subscription_limits() == status
    asyncio.run(check())
    assert len(calls) == 1
