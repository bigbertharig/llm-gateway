import asyncio
import json
import shutil
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from llm_gateway import execution as ex, workload as work, mobile_dashboard
from llm_gateway.orchestration_client import OrchestrationClient


def test_device_default_and_persistence(monkeypatch):
    monkeypatch.setattr(Path, 'read_bytes', lambda p: b'Raspberry Pi Zero 2 W Rev 1.0')
    assert ex.preference() == 'prefer_remote'
    monkeypatch.setattr(Path, 'read_bytes', lambda p: b'Laptop')
    assert ex.preference() == 'local'
    ex.save('remote_only')
    assert ex.preference() == 'remote_only'
    with pytest.raises(ValueError):
        ex.save('fallback')
    assert ex.preference() == 'remote_only'


@pytest.mark.parametrize('mode,approve', [('remote_only', True),('remote_only', False),('prefer_remote',False)])
def test_no_silent_local(mode, approve, tmp_path, monkeypatch, capsys):
    ex.save(mode)
    monkeypatch.setattr(work, 'admission', lambda *a: (None,'no worker'))
    monkeypatch.setattr(subprocess, 'run', lambda *a,**kw: pytest.fail('local execution'))
    for kind in work.KINDS:
        assert work.dispatch(kind,['false'],tmp_path,confirm=approve)==3
    assert 'no worker' in capsys.readouterr().err


def test_explicit_preferred_fallback(tmp_path,monkeypatch):
    ex.save('prefer_remote')
    monkeypatch.setattr(work,'admission',lambda *a:(None,'busy'))
    monkeypatch.setattr(subprocess,'run',lambda *a,**kw:subprocess.CompletedProcess([],7))
    assert work.dispatch('tests',['fake'],tmp_path,confirm=True)==7
    assert ex.preference()=='prefer_remote'


def test_uncertain_post_and_duplicate(tmp_path,monkeypatch):
    ex.save('prefer_remote')
    monkeypatch.setattr(work,'admission',lambda *a:('rig',''))
    monkeypatch.setattr(subprocess,'run',lambda *a,**kw:pytest.fail('local execution'))
    calls=[]
    def send(path,body=None):
        if body:
            calls.append(body)
            raise TimeoutError
        return {'runs':[{'run':'busy'}]}
    monkeypatch.setattr(work,'api',send)
    assert work.dispatch('benchmark',['foo'],tmp_path,job='busy')==4
    with pytest.raises(TimeoutError):
        work.dispatch('benchmark',['foo'],tmp_path,confirm=True,job='unknown')
    assert len(calls)==1


def test_cpu_worker_matching(tmp_path,monkeypatch):
    ex.save('remote_only')
    calls=[]
    def api(path,body=None):
        if body:
            calls.append(body)
            return {'state':'assigned'}
        return {'nodes':[dict(kinds=['digest'],seen=work.time.time(),slots=2,used_slots=1)]}
    monkeypatch.setattr(work,'api',api)
    assert work.dispatch('storage',['{}'],tmp_path,cpu_kind='digest')==0
    assert work.dispatch('benchmark',['{}'],tmp_path,cpu_kind='digest')==3
    assert work.dispatch('tests',['{}'],tmp_path,cpu_kind='unknown')==3
    assert len(calls)==1


def test_settings_api(monkeypatch):
    from llm_gateway.app import create_app
    monkeypatch.setenv('GATEWAY_MODE','cloud')
    monkeypatch.setattr(ex,'default_mode',lambda:'local')
    a=create_app()
    with TestClient(a) as c:
        path='/dashboard/api/execution'
        assert c.get(path).json()['mode']=='local'
        assert c.post(path,json={'mode':'remote_only'}).json()['mode']=='remote_only'
        assert c.post(path,json={'mode':'local','command':'ignored'}).status_code==400
        assert c.get(path).json()['mode']=='remote_only'
        assert mobile_dashboard.operation('POST','/mobile/api/execution')==('settings',path)


def test_refresh_coalesces_only_inflight_reads():
    c=OrchestrationClient('http://fixture','test',node_id='rig')
    c._refresh=AsyncMock()
    async def slow():
        await asyncio.sleep(0.01)
    c._refresh.side_effect=slow
    async def check():
        await asyncio.gather(c.refresh(),c.refresh())
        assert c._refresh.await_count==1
        await c.refresh()
        assert c._refresh.await_count==2
    asyncio.run(check())


def test_javascript_syntax():
    if not shutil.which('node'):
        pytest.skip('node unavailable')
    for name in ['dashboard-chat.js','dashboard-app.js']:
        subprocess.run(['node','--check',str(work.ROOT/'src/llm_gateway/dashboard/static'/name)],check=True)


def test_repeat_and_corrupt_preference(tmp_path, monkeypatch):
    ex.save('remote_only')
    monkeypatch.setattr(work, 'admission', lambda *a: ('rig', ''))
    runs = []
    def manager(path, body=None):
        if body:
            runs.append(dict(run=body['run'], state='running'))
        return {'runs': runs}
    monkeypatch.setattr(work, 'api', manager)
    assert work.dispatch('storage', ['df'], tmp_path) == 0
    assert work.dispatch('storage', ['df'], tmp_path) == 4
    assert len(runs) == 1
    ex.path().write_text('corrupt')
    with pytest.raises(ValueError):
        work.dispatch('storage', ['df'], tmp_path, confirm=True)
    assert 'Never run heavy work locally' in ex.guidance()


def test_worker_rejects_modified_input(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    from llm_gateway import job_worker
    import os
    for name in ['CLAUDE_CODE_COMMAND', 'CODEX_CHAT_COMMAND']:
        assert not Path(os.environ[name]).exists()
    (tmp_path / 'bad.tar').write_bytes(b'wrong source')
    assert job_worker.run(dict(id='bad', kind='tests', share=str(tmp_path),
                               sha256='0'*64, argv=['false'], timeout=2)) == 1
    receipt = json.loads((tmp_path / 'bad.result.json').read_text())
    assert receipt['error'] == 'ValueError'
    assert not Path(receipt['log_path']).exists()


def test_boot_progress_read_only(monkeypatch):
    from types import SimpleNamespace
    from llm_gateway.dashboard import chat
    manager = SimpleNamespace(rig=SimpleNamespace(status=AsyncMock()), prepare_chat_profile=AsyncMock())
    from llm_gateway.orchestration_client import Profiles
    profiles = Profiles()
    profiles.chat_offers = {'flash': {'model': 'q2'}}
    app = FastAPI()
    app.include_router(chat.router(manager, profiles, None))
    url = '/dashboard/api/chat/load-status?profile=flash'
    row = dict(id='flash', model='q2', state='loading', progress_percent=37, port=123)
    with TestClient(app) as c:
        manager.rig.status.return_value = dict(profiles=[row])
        assert c.get(url).json() == dict(state='loading', percent=37)
        row.update(state='preparing_tables', progress_percent=100)
        assert c.get(url).json() == dict(state='preparing_tables', percent=None)
        row.update(model='wrong')
        assert c.get(url).json() == dict(state='unknown')
    manager.prepare_chat_profile.assert_not_awaited()


def test_boot_text():
    if not shutil.which('node'):
        pytest.skip('node unavailable')
    js = (work.ROOT / 'src/llm_gateway/dashboard/static/dashboard-chat.js').read_text(encoding='utf-8')
    helper = js[js.index('function bootText('):js.index('let chatBoundModel =')]
    subprocess.run(['node', '-e', helper + """
    const loadDuration = n => n + 's', assert = require('assert');
    assert(!bootText('flash', 5, null, null).includes('%'));
    assert(bootText('flash', 5, 10, null).includes('estimated 50%'));
    assert(bootText('flash', 5, 10, {state:'preparing_tables', percent:61}).includes('Preparing tables · 61%'));
    assert(!bootText('flash', 10, 10, {state:'ready'}).includes('100%'));
    """], check=True)
