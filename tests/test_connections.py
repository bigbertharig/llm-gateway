import asyncio
import json
from types import SimpleNamespace
import pytest
from fastapi.testclient import TestClient
from llm_gateway.dashboard import connections as reg, dashboard_mcp_servers as servers
from llm_gateway.dashboard import official_mcp as bridge, tool_runtime, chat, routes
from llm_gateway import mobile_dashboard, lan_dashboard
from fastapi import FastAPI


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("GATEWAY_MCP_DIR", str(tmp_path))
    monkeypatch.setenv("REMOTE_TOOL_SERVERS", "rig_search")


def setup(name="railway", tool="list_projects"):
    schema = {"type":"object","properties":{"limit":{"type":"integer"}}}
    row = {"name":tool, "schema":schema, "hash":reg.digest(schema)}
    reg.save(name, {"enabled":False, "url":reg.OFFICIAL[name][1], "tools":[row]})
    return row


def test_catalog_ownership_and_switches():
    app = FastAPI()
    app.include_router(routes.router(None,None,None))
    with TestClient(app) as c:
        url = "/dashboard/api/connections"
        rows = {r["id"]:r for r in c.get(url).json()["connections"]}
        assert rows["google_workspace"]["source"] == "Custom"
        assert rows["github_public"]["scope"] == "Outgoing"
        assert rows["rig_search"]["scope"] == "Internal"
        assert rows["wordpress"]["status"] == "Needs setup"
        for name in ["desktop","solidworks","wordpress","local_control","unregistered"]:
            assert c.post(url,json=dict(id=name,enabled=True,version="")).status_code == 409
        assert c.post(url,json={"command":"anything"}).status_code == 400
        body = dict(id="rig_search",enabled=False,version=rows["rig_search"]["version"])
        assert c.post(url, json=body,headers={"sec-fetch-site":"cross-site"}).status_code == 403
        assert c.post(url,json=body).status_code == 200
        assert c.post(url,json=body).status_code == 409
        assert "rig_search" not in servers.mode_servers("chat")
        assert not {"desktop","solidworks"} & servers.catalog_servers().keys()


def test_proxy_grants():
    assert mobile_dashboard.operation("GET","/mobile/api/connections")[0] == "observe"
    assert mobile_dashboard.operation("POST","/mobile/api/connections")[0] == "mcp-manage"
    assert "mcp-manage" not in mobile_dashboard.DEFAULT_PERMISSIONS
    assert lan_dashboard._allowed("POST","/dashboard/api/connections")
    assert not lan_dashboard._allowed("DELETE","/dashboard/api/connections")


def test_official_local_and_cloud_discovery_and_revocation():
    setup()
    assert "railway" not in servers.mode_servers("chat")
    reg.toggle("railway", True, reg.digest(reg.state("railway")))
    assert "railway" in chat.chat_tool_servers("Check Railway")
    assert "railway" not in chat.chat_tool_servers("hi")
    assert "railway" not in servers.surface_servers("chat","mobile")
    config = servers.cloud_config(mode="chat")["mcp_servers"]["railway"]
    assert config["enabled_tools"] == ["railway__list_projects"]
    tools, dispatch = tool_runtime.available("test",frozenset({"railway"}))
    assert tools[0]["function"]["name"] == "railway__list_projects"
    reg.toggle("railway",False,reg.digest(reg.state("railway")))
    with pytest.raises(tool_runtime.DashboardToolError):
        tool_runtime.call(dispatch,"railway__list_projects",{})


@pytest.mark.parametrize("name,tool", [
    ("cloudflare","docs"),("wordpress","wpcom-mcp-posts-list"),
    ("railway","list_projects"),("github","get_me")])
def test_read_and_reject_invalid_arguments(monkeypatch,name,tool):
    pytest.importorskip("jsonschema")
    row = setup(name,tool)
    reg.toggle(name,True,reg.digest(reg.state(name)))
    async def exchange(server, selected, arguments):
        assert server == name and selected == row and arguments == {"limit":1}
        return {"content":[{"type":"text","text":"ok"}]}
    monkeypatch.setattr(bridge,"exchange",exchange)
    def run(params):
        return asyncio.run(bridge.handle(name,"tools/call",params))
    params = dict(name=name+"__"+tool, arguments={"limit":1})
    assert run(params)["content"][0]["text"]=="ok"
    with pytest.raises(Exception):
        run(dict(params, arguments={"limit":"secret-marker"}))
    with pytest.raises(ValueError):
        run(dict(params,name=name+"__delete"))
    metrics = reg.stats()
    assert "secret-marker" not in json.dumps(metrics)
    assert metrics[name][0]["calls"]==2 and metrics[name][0]["errors"]==1


def test_review_and_drift():
    setup(tool="delete_project")
    with pytest.raises(ValueError):
        reg.toggle("railway", True, reg.digest(reg.state("railway")))
    setup()
    data = reg.state("railway")
    data["tools"][0]["schema"]["properties"].clear()
    with pytest.raises(ValueError):
        reg.reviewed("railway",data)
    assert not reg.reviewed("railway",dict(data,url="https://example.org"))


def test_paginated_discovery():
    def tool(name, **kw):
        return SimpleNamespace(name=name,inputSchema={"type":"object"},annotations=None,**kw)
    class Fixture:
        async def list_tools(self, cursor):
            if cursor:
                return SimpleNamespace(tools=[tool("list_services")],nextCursor=None)
            return SimpleNamespace(tools=[tool("list_projects"),tool("create_project")],nextCursor="2")
    assert set(asyncio.run(bridge.discover(Fixture(),"railway")))=={"list_projects","list_services"}

def test_mcp_http_handshake_and_schema_change(monkeypatch):
    pytest.importorskip("mcp")
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from copy import deepcopy
    calls = []
    schema = {"type":"object","properties":{"limit":{"type":"integer"}}}
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append(req["method"])
            if req["method"] == "initialize":
                result = dict(protocolVersion=req["params"]["protocolVersion"],
                              serverInfo=dict(name="fixture",version="1"),capabilities={"tools":{}})
            elif req["method"] == "tools/list":
                result = {"tools":[dict(name="list_projects",inputSchema=deepcopy(schema)),
                                   dict(name="delete_project",inputSchema=schema)]}
            elif req["method"] == "tools/call":
                result = {"content":[{"type":"text","text":"fixture project"}]}
            else:
                self.send_response(202)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type","application/json")
            self.end_headers()
            self.wfile.write(json.dumps(dict(jsonrpc="2.0",id=req["id"],result=result)).encode())
    server = ThreadingHTTPServer(("127.0.0.1",0),Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setitem(reg.OFFICIAL,"railway",("Fixture",
                            f"http://127.0.0.1:{server.server_port}/mcp",{"list_projects"}))
        row = setup()
        reg.toggle("railway",True,reg.digest(reg.state("railway")))
        assert asyncio.run(bridge.exchange("railway")) == {"list_projects":row}
        params = {"name":"railway__list_projects","arguments":{}}
        assert "fixture project" in str(asyncio.run(bridge.handle("railway","tools/call",params)))
        schema["properties"].clear()
        with pytest.raises(ExceptionGroup):
            asyncio.run(bridge.handle("railway","tools/call",params))
        assert calls.count("tools/call")==1 and calls.count("initialize")==3
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_community_candidate_never_launches(tmp_path):
    (tmp_path/"candidates").mkdir()
    (tmp_path/"candidates"/"demo.json").write_text(json.dumps({"scope":"Outgoing","command":"ignored"}))
    rows = reg.inventory(servers.catalog_servers(),set(),True)
    row = next(x for x in rows if x["id"]=="candidate_demo")
    assert row["source"]=="Community" and not row["editable"]
    assert not servers.launch("candidate_demo")
    assert not reg.enabled("desktop") and not reg.enabled("solidworks")
    assert "candidate_demo" not in servers.mode_servers("chat")


def test_noninteractive_does_not_register_oauth_client():
    pytest.importorskip("mcp")
    assert bridge.auth_for("wordpress", False) == {}
    assert bridge.auth_for("cloudflare", False) == {}
    with pytest.raises(ValueError):
        bridge.auth_for("github", False)


def test_builtin_metrics_exclude_content_and_revocation_stops_dispatch(monkeypatch):
    dispatch = tool_runtime.Dispatch()
    dispatch["search_web"] = (["fixture"], {"properties":{"query":{"type":"string"}}})
    dispatch.owners["search_web"] = "rig_search"
    monkeypatch.setattr(tool_runtime,"_request",lambda *a,**kw: {"content":[]})
    tool_runtime.call(dispatch,"search_web",{"query":"private fixture query"})
    assert reg.stats()["rig_search"][0]["calls"] == 1
    assert "private fixture" not in json.dumps(reg.stats())
    reg.toggle("rig_search",False,reg.digest(reg.state("rig_search")))
    with pytest.raises(tool_runtime.DashboardToolError):
        tool_runtime.call(dispatch,"search_web",{})
