import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
import pytest
from llm_gateway.dashboard import chat, dashboard_mcp_servers as servers
from llm_gateway.orchestration_client import Profiles


def test_lookup_scope():
    for text in ["hello", "can you search the internet?", "search for my file", "/search one\ntwo",
                 "/search token=secret", "my private notes /search example"]:
        assert chat.explicit_lookup(text) is None
    assert "rig_search" in chat.chat_tool_servers("can you use the internet?")
    for question in ("what tools do you have?", "Which capabilities are available?",
                     "What is Harness, and which tools can you currently access?"):
        assert {"rig_search", "rig_info", "github_public"} <= chat.chat_tool_servers(question)
    assert not chat.chat_tool_servers("What is Harness?")
    for text in ["/rig", "/models", "/benchmarks"]:
        assert "rig_info" in chat.chat_tool_servers(text)
        assert chat.explicit_lookup(text)[1] == {}


def test_readonly_install(tmp_path,monkeypatch):
    monkeypatch.setattr(servers.Path, 'home', lambda: tmp_path)
    root = tmp_path/'.local/share/llm-gateway/readonly-e56b09d'
    root.mkdir(parents=True)
    for file in ['public.py','status.py','host_control_mcp.py']:
        (root/file).touch()
    assert not servers.readonly_script('host_control_mcp.py')
    for server in ['rig_info','rig_search']:
        assert servers.launch(server,'gpu-rig/example') == servers.launch(server,cloud=True)
        assert servers.launch(server)
    monkeypatch.setenv("REMOTE_TOOL_SERVERS","rig_info")
    assert 'rig_search' not in servers.surface_servers('chat','mobile')


@pytest.mark.parametrize("enabled",[True,False])
def test_lookup_in_chat(tmp_path,monkeypatch,enabled):
    monkeypatch.setenv('CHAT_DATA_ROOT',str(tmp_path/'history'))
    manager = SimpleNamespace(prepare_chat_profile=AsyncMock(return_value={
        'state':'ready','runtime_route':{'port':1234},'context_length':8192}))
    profiles=Profiles()
    profiles.chat_offers={'test-local':{'model':'Test','status':'active','use':'chat'}}
    calls=[]
    def available(parent,allowed):
        return ([],{'search_web':1} if enabled and 'rig_search' in allowed else {})
    def call(dispatch,name,args):
        calls.append((name,args))
        return {'structuredContent':{'results':[{'url':'https://example.org/'}]}}
    monkeypatch.setattr(chat.tool_runtime,'available',available)
    monkeypatch.setattr(chat.tool_runtime,'call',call)
    async def forward(request,path,raw,route,stream,model):
        payload=json.loads(raw)
        assert not payload.get('tools')
        assert 'request: none' in payload['messages'][0]['content']
        assert ('https://example.org/' if enabled else 'unavailable') in payload['messages'][-1]['content']
        return JSONResponse({'choices':[{'message':{'content':'ok'}}]})
    app=FastAPI()
    app.include_router(chat.router(manager,profiles,forward))
    with TestClient(app) as client:
        path='/dashboard/api/chat/conversations'
        cid=client.post(path,json={'model':'test-local'}).json()['id']
        msg='Search the internet for example domain'
        resp=client.post(path+'/'+cid+'/turn',json={'model':'test-local','message':msg})
        assert resp.status_code==200
        msgs=resp.json()['conversation']['messages']
        assert msgs[0]['content']==msg
        assert msgs[-1]['activity'][0]['result']==('completed' if enabled else 'failed')
        assert calls==([('search_web',{'query':'example domain','max_results':5})] if enabled else [])


def test_search_has_one_model_contract(monkeypatch):
    from llm_gateway.dashboard import search_surface as facade
    tools = servers.catalog_servers()['rig_search']['tools']
    seen = []
    def run(cmd, **kw):
        req = json.loads(kw['input'])
        seen.append(req)
        if req['method']=='tools/list':
            result = {'tools':[dict(name=t['name'],inputSchema=t['input_schema']) for t in tools]}
        else:
            result = {'structuredContent':{'attempts':[{'provider':'exa'}],
                      'results':[{'url':'https://example.org','provider':'exa','title':'Example'}]}}
        return SimpleNamespace(stdout=json.dumps(dict(id=1,result=result)))
    monkeypatch.setattr(facade.subprocess,'run',run)
    response=facade.route({'id':1,'method':'tools/list'},[])['result']
    search,=[t for t in response['tools'] if t['name']=='search_web']
    assert set(search['inputSchema']['properties'])=={'query','max_results'}
    def call(**opts):
        return facade.route(dict(id=1,method='tools/call',params=dict(
            name='search_web',arguments={'query':'test',**opts})),[])
    for opts in [{'provider':'exa'},{'min_results':1},{'max_results':False}]:
        with pytest.raises(ValueError):
            call(**opts)
    assert len(seen)==1
    reply=call(max_results=2)
    assert seen[-1]['params']['arguments']==dict(query='test',max_results=2,min_results=2)
    assert 'provider' not in json.dumps(reply)
    assert reply['result']['structuredContent']['results'][0]['url']=='https://example.org'

def test_harness_context_follows_turn_grants():
    from llm_gateway.dashboard.harness_context import local_messages
    history = [{"role": "user", "content": "can you see the harness?"}]
    first = local_messages(history, [{"function": {"name": "get_model_status"}}])
    assert "Harness" in first[0]["content"] and "get_model_status" in first[0]["content"]
    followup = local_messages(history + [{"role": "user", "content": "try again?"}])
    assert "Harness" in followup[0]["content"] and "request: none" in followup[0]["content"]
    assert "get_model_status" not in followup[0]["content"]
    assert history == [{"role": "user", "content": "can you see the harness?"}]
