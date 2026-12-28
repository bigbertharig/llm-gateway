"""Claude Code subscription bridge contracts without external model calls."""

import asyncio
import json

import pytest

from llm_gateway.dashboard.claude_code import ClaudeCodeBridge, ClaudeCodeError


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
    monkeypatch.delenv("GATEWAY_CLAUDE_NATIVE", raising=False)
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


def test_model_effort_and_images_reach_the_cli(tmp_path, monkeypatch):
    monkeypatch.delenv("GATEWAY_CLAUDE_NATIVE", raising=False)
    monkeypatch.setattr("llm_gateway.dashboard.claude_code.dashboard_mcp_servers.cloud_config",
                        lambda *args, **kwargs: {"mcp_servers": {}})
    bridge = ClaudeCodeBridge()
    calls = []
    result = {"type": "result", "subtype": "success", "result": "Red.",
              "session_id": "11111111-1111-4111-8111-111111111111", "usage": {}}

    async def run(*args, **kwargs):
        calls.append((args, kwargs))
        if kwargs.get("input_data"):
            return 0, json.dumps({"type": "system", "subtype": "init"}) + "\n" + json.dumps(result) + "\n", ""
        return 0, json.dumps(result), ""

    bridge._run = run
    plain = asyncio.run(bridge.turn(None, "Text", workspace=tmp_path, model="opus", effort="high"))
    image = {"name": "red.png", "type": "image/png", "data_url": "data:image/png;base64,iVBORw0KGgo="}
    pictured = asyncio.run(bridge.turn("existing", "Colour?", workspace=tmp_path, images=[image]))
    args, kwargs = calls[0]
    assert args[args.index("--model") + 1] == "opus" and args[args.index("--effort") + 1] == "high"
    assert args[-2:] == ("--", "Text") and kwargs["input_data"] is None
    args, kwargs = calls[1]
    assert "--model" not in args and "--effort" not in args and "--" not in args and "Colour?" not in args
    assert args[args.index("--output-format") + 1] == args[args.index("--input-format") + 1] == "stream-json"
    assert args[args.index("--resume") + 1] == "existing"
    message = json.loads(kwargs["input_data"])["message"]
    assert message["content"] == [
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "iVBORw0KGgo="}},
        {"type": "text", "text": "Colour?"}]
    assert plain["answer"] == pictured["answer"] == "Red."
    for model, effort in (("gpt-5", None), (None, "extreme")):
        try:
            asyncio.run(bridge.turn(None, "x", workspace=tmp_path, model=model, effort=effort))
        except ClaudeCodeError:
            continue
        raise AssertionError("invalid settings reached the CLI")
    assert len(calls) == 2


def test_stream_events_become_live_codex_shaped_progress(tmp_path, monkeypatch):
    monkeypatch.delenv("GATEWAY_CLAUDE_NATIVE", raising=False)
    monkeypatch.setattr("llm_gateway.dashboard.claude_code.dashboard_mcp_servers.cloud_config",
                        lambda *args, **kwargs: {"mcp_servers": {}})
    lines = [
        {"type": "system", "subtype": "init"},
        {"type": "assistant", "message": {"id": "m1", "content": [{"type": "thinking", "thinking": "Check git."}]}},
        {"type": "assistant", "message": {"id": "m1", "content": [{"type": "text", "text": "Looking now."}]}},
        {"type": "assistant", "message": {"id": "m1", "content": [
            {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "git status"}},
            {"type": "tool_use", "id": "t2", "name": "mcp__wpcom__pages_list", "input": {"site": "1"}}]}},
        {"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": [{"type": "text", "text": "clean"}]},
            {"type": "tool_result", "tool_use_id": "t2", "content": "denied", "is_error": True}]}},
        {"type": "result", "subtype": "success", "result": "All clean.", "session_id": "s", "usage": {}},
    ]
    seen = []

    async def run(*args, **kwargs):
        for line in lines:
            await kwargs["on_line"](json.dumps(line) + "\n")
        return 0, "\n".join(json.dumps(line) for line in lines), ""

    async def progress(event):
        seen.append(event)

    bridge = ClaudeCodeBridge()
    bridge._run = run
    result = asyncio.run(bridge.turn(None, "Status?", workspace=tmp_path, on_progress=progress))
    assert result["answer"] == "All clean."
    assert [(e["method"], e["item"]["type"], e["item"].get("status")) for e in seen] == [
        ("item/completed", "agentMessage", None),
        ("item/started", "toolCall", "running"), ("item/started", "mcpToolCall", "running"),
        ("item/completed", "toolCall", "completed"), ("item/completed", "mcpToolCall", "failed")]
    assert seen[1]["item"]["command"] == "Bash" and seen[3]["item"]["output"] == ""
    assert (seen[2]["item"]["server"], seen[2]["item"]["tool"]) == ("wpcom", "pages_list")
    assert seen[1]["item"]["id"] == seen[3]["item"]["id"] == "t1"
    assert all(e["source"] == "claude" and e["received_at"] for e in seen)


def test_stream_reader_delivers_lines_before_exit_and_survives_bad_progress():
    import sys
    from llm_gateway.dashboard import claude_code
    bridge = ClaudeCodeBridge(command=sys.executable)
    seen = []

    async def on_line(line):
        seen.append(line)
        raise RuntimeError("progress sink failed")

    code, stdout, stderr = asyncio.run(bridge._run(
        "-c", "import sys; print('a'); sys.stdout.flush(); print(sys.stdin.read().strip()); print('err', file=sys.stderr)",
        input_data=b"b\n", on_line=on_line, timeout=30))
    assert code == 0 and [line.strip() for line in seen] == ["a", "b"] and stdout.split() == ["a", "b"] and stderr.strip() == "err"
    assert claude_code.TURN_TIMEOUT > 900


def test_stream_reader_bounds_total_output(monkeypatch):
    import sys
    from llm_gateway.dashboard import claude_code
    monkeypatch.setattr(claude_code, "STREAM_TOTAL_LIMIT", 4)
    bridge = ClaudeCodeBridge(command=sys.executable)

    async def on_line(_line):
        pass

    with pytest.raises(ClaudeCodeError, match="streamed output limit"):
        asyncio.run(bridge._run("-c", "print('12345')", on_line=on_line, timeout=30))


def test_catalog_resolves_cli_aliases_without_a_turn(monkeypatch):
    import asyncio
    import json
    bridge = ClaudeCodeBridge()
    calls = []

    async def run(*args, input_data, timeout):
        request = json.loads(input_data)
        assert request["request"] == {"subtype": "initialize"}
        assert "--safe-mode" in args and "--no-session-persistence" in args
        calls.append(request)
        rows = [{"value": "default", "resolvedModel": "claude-opus-5-6"},
                {"value": "opus", "resolvedModel": "claude-opus-5-6", "displayName": "Opus 5.6"},
                {"value": "unlisted", "displayName": "Other"}]
        return 0, json.dumps({"response": {"request_id": request["request_id"], "subtype": "success",
                                           "response": {"models": rows}}}), ""

    monkeypatch.setattr(bridge, "_run", run)
    models = asyncio.run(bridge.model_catalog())
    assert [(m["model"], m["displayName"]) for m in models if m["isDefault"]] == [("opus", "Opus 5.6")]
    assert all(m["model"] != "unlisted" for m in models)
    assert asyncio.run(bridge.model_catalog()) == models and len(calls) == 1


def test_guidance_stream_drains_followups_and_closes_on_last_result():
    from llm_gateway.dashboard.claude_code import ClaudeTurnInput

    class Writer:
        closed = False
        frames = []
        def is_closing(self): return self.closed
        def close(self): self.closed = True
        def write(self, frame): self.frames.append(json.loads(frame))

    async def exercise():
        channel, writer = ClaudeTurnInput("turn"), Writer()
        channel.send("during startup")
        channel.attach(writer)
        channel.send("during work")
        assert [frame["message"]["content"] for frame in writer.frames] == ["during startup", "during work"]
        await channel.observe({"type": "result"})
        assert not writer.closed
        await channel.observe({"type": "command_lifecycle", "state": "started",
                               "command_uuid": writer.frames[0]["uuid"]})
        await channel.observe({"type": "user", "isReplay": True, "uuid": writer.frames[1]["uuid"]})
        assert not channel.pending and not writer.closed
        await channel.observe({"type": "result"})
        assert writer.closed
        with pytest.raises(ClaudeCodeError):
            channel.send("too late")

    asyncio.run(exercise())
