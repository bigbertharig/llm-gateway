"""The same host and tools may serve local and trusted cloud routes."""
import pytest
from llm_gateway.dashboard import tool_runtime as rt, dashboard_mcp_servers as servers


@pytest.mark.parametrize("route", ["gpu-rig/flash-next-q2", "gpu-rig/shared-35b", "fleet/fixture/model"])
def test_local_command_and_mutating_servers_never_launch(route, monkeypatch):
    def forbidden(*args):
        pytest.fail("unsafe server launched")
    monkeypatch.setattr(rt, "_launch", forbidden)
    names = {"local_control", "private_control", "gateway_reset", "google_workspace",
             "harness_tools", "railway", "unknown"}
    tools, dispatch = rt.available(route, names)
    assert tools == [] and not dispatch
    for server, name in [
        ("local_control", "run_local_command"), ("private_control", "run_private_command"),
        ("github_public", "new_write_function"), ("harness_tools", "window_click"),
        ("local_agents", "delegate_task"), ("google_workspace", "send_email"),
        ("workspace_read", "read_workspace_file"), ("google_workspace", "search_web"),
        ("gateway_reset", "restart_gateway_and_resume"), (None, "get_rig_status")
    ]:
        # Even an unexpected entry at dispatch must not authorize execution.
        dispatch[name] = (["never"], {})
        dispatch.owners[name] = server
        monkeypatch.setattr(rt, "_invoke", forbidden)
        with pytest.raises(rt.DashboardToolError, match="read-only"):
            rt.call(dispatch, name, {})


@pytest.mark.parametrize("route", ["cloud/claude", "cloud/openrouter", "cloud/codex", "cloud/claude-code"])
def test_cloud_catalog_unchanged(route, monkeypatch):
    server = "google_workspace"
    rows = servers.catalog_servers()[server]["tools"]
    assert any(r["name"] == "send_email" for r in rows)
    monkeypatch.setattr(rt, "_launch", lambda *args: ["fixture"])
    monkeypatch.setattr(rt, "_request", lambda *args: {"tools": [
        {"name": row["name"], "inputSchema": row["input_schema"]} for row in rows]})
    _, cloud = rt.available(route, {server})
    assert set(cloud) == {r["name"] for r in rows if servers.tool_enabled(server, r)}
    assert not rt.available("gpu-rig/example", {server})[1]


def test_read_only_tools_require_correct_server_and_scope():
    plain = rt.Dispatch(local_model=True)
    coding = rt.Dispatch(local_model=True, workspace=True)
    for server, name in [("workspace_git", "get_workspace_git_diff"),
                         ("workspace_read", "read_workspace_file")]:
        assert coding.permits(server, name)
        assert not plain.permits(server, name)
    for server,name in [("rig_info","get_rig_status"), ("rig_search","search_web"),
                        ("github_public","read_github_file")]:
        assert plain.permits(server, name)
        assert not plain.permits("other", name)
