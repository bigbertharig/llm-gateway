import asyncio
import json
import httpx
import pytest
from llm_gateway.harness_client import HarnessClient,SCHEMA


def test_versioned_transport_and_unknown_version_refusal():
    def upstream(request):
        assert request.headers['Authorization']=='Bearer fixture'
        assert request.url.path=='/v1/runs'
        return httpx.Response(200,json={'schema':SCHEMA,'run_id':'one','state':'queued'})
    code,result=asyncio.run(HarnessClient('http://harness','fixture').request('POST','/v1/runs',{'schema':SCHEMA},transport=httpx.MockTransport(upstream)))
    assert code==200 and result['run_id']=='one'
    with pytest.raises(ValueError,match='schema'):
        asyncio.run(HarnessClient('http://harness','fixture').request('GET','/v1/runs',transport=httpx.MockTransport(lambda r:httpx.Response(200,json={'schema':'future'}))))


def test_reconnect_duplicate_gap_and_version():
    events=[{'schema_version':'harness-event/v1','sequence':i} for i in range(3)]
    rows,cursor=HarnessClient.validate_events({'schema':SCHEMA,'events':events},1)
    assert [r['sequence'] for r in rows]==[1,2] and cursor==3
    with pytest.raises(ValueError,match='gap'):
        HarnessClient.validate_events({'schema':SCHEMA,'events':[events[2]]},0)
    with pytest.raises(ValueError,match='schema'):
        HarnessClient.validate_events({'schema':SCHEMA,'events':[{'schema_version':'future','sequence':0}]},0)

def test_host_harness_connection_is_local_and_reviewed(tmp_path, monkeypatch):
    import sys
    from llm_gateway import harness_client
    from llm_gateway.dashboard import dashboard_mcp_servers as servers
    from llm_gateway.dashboard import connections
    path=tmp_path/'connection.json'
    monkeypatch.setenv("HARNESS_CONNECTION_FILE", str(path))
    monkeypatch.setenv("GATEWAY_MCP_DIR", str(tmp_path/'mcp'))
    monkeypatch.setenv("REMOTE_TOOL_SERVERS","harness_tools")
    assert servers.launch("harness_tools") is None
    assert "harness_tools" not in servers.surface_servers("coding", "mobile")
    path.write_text(json.dumps(dict(python=sys.executable, token="s"*48, port=8091)))
    monkeypatch.setattr(harness_client,"tool_status",lambda:dict(status="Connected",tools=["window_observe","unknown"]))
    spec=servers.cloud_config(mode="coding")["mcp_servers"]["harness_tools"]
    assert spec["enabled_tools"]==["window_observe"]
    assert "s"*48 not in str(spec)
    assert "unknown" not in str(spec)
    connections.toggle("harness_tools",False,connections.digest(connections.state("harness_tools")))
    assert servers.launch("harness_tools") is None
