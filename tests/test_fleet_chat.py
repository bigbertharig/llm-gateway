import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from llm_gateway import mobile_dashboard
from llm_gateway.dashboard import chat, fleet_chat as fc
from llm_gateway.orchestration_client import ManagerError, Profiles

HOST = 'pi.owner.ts.net'


def app():
    a = FastAPI()

    @a.exception_handler(ManagerError)
    async def failure(request, error):
        return JSONResponse({'error': str(error)}, status_code=error.status)
    return a


def test_discovery_needs_local_trust(monkeypatch):
    found = [{'node': 'pi', 'url': 'http://evil'}, {'node': 'other'}]
    f = SimpleNamespace(peers={}, discovery=SimpleNamespace(inventory=lambda _: found))
    nodes = {HOST: 'ip', 'other.owner.ts.net': 'ip'}
    monkeypatch.setattr(fc, 'tailscale_nodes', lambda same_owner=False: {HOST: 'ip'} if same_owner else nodes)
    assert fc.origins(f) == [HOST]
    found.clear()
    assert not fc.origins(f)
    f.peers = {'Pi': 'https://' + HOST + '/mobile/'}
    assert fc.origins(f) == [HOST]


def test_bridge(monkeypatch, tmp_path):
    monkeypatch.setenv('CHAT_DATA_ROOT', str(tmp_path / 'local'))
    monkeypatch.setenv('REMOTE_ALLOWED_USER', 'operator')
    monkeypatch.setenv('REMOTE_ALLOWED_HOST', HOST)
    monkeypatch.setenv('REMOTE_IDENTITY_HEADER', 'Tailscale-User-Login')
    monkeypatch.setenv('REMOTE_PROXY_TOKEN', 'x' * 48)
    profiles = Profiles()
    profiles.chat_offers = {'chat-test': {'model': 'Test'}, 'shared': {'model': 'KV'}}
    profiles.shared = {'shared': {}}
    manager = SimpleNamespace(node_id='rig', refresh=AsyncMock(),
                              chat_availability=AsyncMock(return_value={'ready_profiles': []}),
                              prepare_chat_profile=AsyncMock(return_value={
                                  'state': 'ready', 'context_length': 8192,
                                  'runtime_route': {'port': 1234}}))
    forward = AsyncMock(return_value=JSONResponse({'choices': [{'message': {'content': 'answer'}}]}))
    source = app()
    source.include_router(fc.publisher(manager, profiles, forward))

    @source.middleware('http')
    async def surface(request, call_next):
        request.state.surface = 'mobile' if request.headers.get('x-remote-proxy-token') == 'x' * 48 else 'local'
        return await call_next(request)

    mobile = mobile_dashboard.create_app(transport=httpx.ASGITransport(app=source))
    monkeypatch.setattr(fc, 'origins', lambda fleet: [HOST])
    rigs = [{'id': 'rig', 'mode': 'controller', 'state': 'online'}]
    f = SimpleNamespace(discovery=SimpleNamespace(inventory=lambda _: rigs))

    with TestClient(mobile, base_url='https://' + HOST) as endpoint:
        def dispatch(request):
            assert request.url.host == HOST
            headers = {'Tailscale-User-Login': 'operator', 'content-type': 'application/json'}
            if request.method == 'POST':
                headers['origin'] = request.headers['origin']
            r = endpoint.request(request.method, request.url.path, headers=headers, content=request.content)
            return httpx.Response(r.status_code, content=r.content)

        bridge = fc.FleetChat(f, transport=httpx.MockTransport(dispatch))
        local = app()
        local.include_router(chat.router(None, None, None, fleet_chat=bridge))
        base = '/dashboard/api/chat'
        with TestClient(local) as client:
            options = client.get(base + '/options?include_providers=false').json()
            row, = options['models']
            assert row['rig'] == 'rig' and row['model'] == 'Test' and not row['ready']
            key = row['id']
            assert client.post(base + '/conversations', json={'model':key,'mode':'coding'}).status_code == 400
            saved = client.post(base + '/conversations', json={'model':key}).json()
            chat_url = base + '/conversations/' + saved['id']
            receipt = client.post(chat_url + '/prepare', json={})
            assert receipt.json()['state'] == 'ready' and 'runtime_route' not in receipt.json()
            for i in range(2):
                r = client.post(chat_url + '/turn', json={'message':'hello', 'model':key})
                assert r.status_code == 200, r.text
                assert r.json()['conversation']['messages'][-1]['content'] == 'answer'
            sent = json.loads(forward.await_args.args[2])['messages']
            assert [m['role'] for m in sent] == ['system', 'user', 'assistant', 'user']
            assert 'Harness' in sent[0]['content'] and 'request: none' in sent[0]['content']
            assert forward.await_args.args[3] == {'port':1234}
            manager.prepare_chat_profile.side_effect = ManagerError(409, 'busy')
            assert client.post(chat_url + '/prepare', json={}).status_code == 409
            profiles.chat_offers.clear()
            assert client.post(chat_url + '/prepare', json={}).status_code == 409
            assert manager.prepare_chat_profile.await_count == 4
            monkeypatch.setenv('REMOTE_PERMISSIONS', 'observe')
            bridge.expires = 0
            assert not client.get(base + '/options?include_providers=false').json()['models']
            assert client.post(chat_url + '/prepare', json={}).status_code == 409


def test_observer_and_mismatched_authority(monkeypatch):
    row = {'mode':'hardware monitor','state':'online','id':'rig'}
    fleet = SimpleNamespace(discovery=SimpleNamespace(inventory=lambda _: [row]))
    monkeypatch.setattr(fc, 'origins', lambda _: [HOST])
    bridge = fc.FleetChat(fleet)
    bridge.request = AsyncMock(return_value={'schema':'fleet-chat/1','node':'other',
                                            'models':[{'id':'x','model':'test'}]})
    assert not asyncio.run(bridge.offers())
    bridge.request.assert_not_awaited()
    row['mode'] = 'controller'
    bridge.expires = 0
    assert not asyncio.run(bridge.offers())
    bridge.request.assert_awaited_once()
