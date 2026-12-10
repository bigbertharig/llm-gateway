"""The remote front door must not inherit LAN admin routes or tool grants."""

import json
import httpx
from fastapi.testclient import TestClient

from llm_gateway.dashboard import dashboard_mcp_servers
from llm_gateway.mobile_dashboard import STATIC, create_app


def test_mobile_identity_and_permissions_are_checked_before_forwarding(monkeypatch):
    calls = []
    def upstream(request):
        calls.append((request.method, request.url.path,
                      request.headers.get("x-mobile-proxy-token")))
        return httpx.Response(200, json={"ok": True})
    monkeypatch.setenv("MOBILE_TAILSCALE_USER", "operator@example.invalid")
    monkeypatch.setenv("MOBILE_TAILSCALE_HOST", "pi.example.ts.net")
    monkeypatch.setenv("MOBILE_PROXY_TOKEN", "a" * 48)
    monkeypatch.delenv("MOBILE_PERMISSIONS", raising=False)
    identity = {"host": "pi.example.ts.net", "tailscale-user-login": "operator@example.invalid"}
    post = {**identity, "origin": "https://pi.example.ts.net", "sec-fetch-site": "same-origin"}
    cid = "b" * 32
    with TestClient(create_app(httpx.MockTransport(upstream))) as client:
        assert client.get("/mobile/api/conversations", headers={"host": "pi.example.ts.net"}).status_code == 403
        assert client.get("/mobile/api/conversations", headers={**identity,
            "tailscale-user-login": "unapproved@example.invalid"}).status_code == 403
        assert client.get("/mobile/api/conversations", headers=identity).status_code == 200
        assert client.get("/dashboard/api/chat/conversations", headers=identity).status_code == 404
        assert client.get("/mobile/api/rig/kill", headers=identity).status_code == 404
        assert client.get("/mobile/api/conversations/" + cid + "/agent/events", headers=identity).status_code == 200
        assert client.post("/mobile/api/rig/kill", headers=post, json={"gpu_ids": [0]}).status_code == 403
        assert client.post("/mobile/api/conversations/" + cid + "/turn",
                           headers={**post, "origin": "https://evil.invalid"}, json={}).status_code == 403
        assert client.post("/mobile/api/conversations/" + cid + "/turn",
                           headers=post, json={"model": "Codex", "message": "Continue"}).status_code == 200
        assert client.get("/mobile/api/conversations/" + cid + "/../rig", headers=identity).status_code == 404
    assert calls == [("GET", "/dashboard/api/chat/conversations", "a" * 48),
                     ("GET", "/dashboard/api/chat/conversations/" + cid + "/agent/events", "a" * 48),
                     ("POST", "/dashboard/api/chat/conversations/" + cid + "/turn", "a" * 48)]


def test_mobile_tool_catalog_does_not_inherit_local_controls(monkeypatch):
    monkeypatch.delenv("MOBILE_TOOL_SERVERS", raising=False)
    assert "local_control" not in dashboard_mcp_servers.surface_servers("chat", "mobile")
    assert "private_control" not in dashboard_mcp_servers.surface_servers("chat", "mobile")
    assert "local_agents" not in dashboard_mcp_servers.surface_servers("chat", "mobile")
    assert "local_agents" in dashboard_mcp_servers.surface_servers("chat", "local")


def test_mobile_streamed_turn_reaches_gateway_as_stream(monkeypatch):
    seen = []
    def upstream(request):
        seen.append((request.url.path, request.headers.get("x-mobile-proxy-token"),
                     request.read()))
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
                              content=b'data: {"type":"done"}\n\n')
    monkeypatch.setenv("MOBILE_TAILSCALE_USER", "operator@example.invalid")
    monkeypatch.setenv("MOBILE_TAILSCALE_HOST", "pi.example.ts.net")
    monkeypatch.setenv("MOBILE_PROXY_TOKEN", "a" * 48)
    cid = "b" * 32
    with TestClient(create_app(httpx.MockTransport(upstream))) as client:
        response = client.post(f"/mobile/api/conversations/{cid}/turn", headers={
            "host": "pi.example.ts.net", "tailscale-user-login": "operator@example.invalid",
            "origin": "https://pi.example.ts.net", "sec-fetch-site": "same-origin"},
            json={"model": "Local", "message": "continue", "stream": True})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.text == 'data: {"type":"done"}\n\n'
    assert seen[0][0] == f"/dashboard/api/chat/conversations/{cid}/turn"
    assert seen[0][1] == "a" * 48
    assert b'"stream":true' in seen[0][2]


def test_mobile_creation_forwards_explicit_chat_and_coding_modes(monkeypatch):
    seen = []
    def upstream(request):
        body = request.read()
        seen.append((request.url.path, body))
        payload = json.loads(body)
        return httpx.Response(201, json={"id": "b" * 32, "mode": payload["mode"]})
    monkeypatch.setenv("MOBILE_TAILSCALE_USER", "operator@example.invalid")
    monkeypatch.setenv("MOBILE_TAILSCALE_HOST", "pi.example.ts.net")
    monkeypatch.setenv("MOBILE_PROXY_TOKEN", "a" * 48)
    headers = {"host": "pi.example.ts.net", "tailscale-user-login": "operator@example.invalid",
               "origin": "https://pi.example.ts.net", "sec-fetch-site": "same-origin"}
    with TestClient(create_app(httpx.MockTransport(upstream))) as client:
        chat = client.post("/mobile/api/conversations", headers=headers,
                           json={"model": "Codex", "mode": "chat"})
        coding = client.post("/mobile/api/conversations", headers=headers,
                             json={"model": "Codex", "mode": "coding", "cwd": "/repo"})
    assert chat.status_code == coding.status_code == 201
    assert chat.json()["mode"] == "chat"
    assert coding.json()["mode"] == "coding"
    assert [path for path, _body in seen] == ["/dashboard/api/chat/conversations"] * 2
    assert b'"mode":"chat"' in seen[0][1]
    assert b'"mode":"coding"' in seen[1][1] and b'"cwd":"/repo"' in seen[1][1]


def test_mobile_chat_has_distinct_tool_style_attachments_and_live_turn_check():
    page = STATIC.read_text(encoding="utf-8")
    assert '<button id="chatTab">Chat</button>' in page
    assert '<button id="codingTab">Coding</button>' in page
    assert 'id="workTab"' not in page and '>Work</button>' not in page
    assert "activeMode='chat'" in page
    assert ".filter(row=>(row.mode||'chat')===mode)" in page
    assert "name==='coding'?'Coding':'Chat'" in page
    assert "name==='coding'?'Continue coding work':'Continue this chat'" in page
    assert 'id="newConversation"' in page and 'id="createConversationPanel"' in page
    assert "creationMode=activeMode" in page
    assert "post('/mobile/api/conversations',{model,mode,cwd})" in page
    assert "if(created.mode!==mode)" in page
    assert "mode==='coding'&&!cwd" in page
    assert "Save to Transfer" in page and "new File([item.content]" in page
    assert ".message.assistant{color:#fff}" in page
    assert ".tool-message" in page and "color:#9eabb2" in page and "'tool-message'" in page
    assert ".tool-message summary" in page and "document.createElement('details')" in page
    assert "document.createElement('summary')" in page and "JSON.stringify(event,null,2)" in page
    assert "String(value).split('\\n')[0]" in page
    assert "deliverCodexAtNextBoundary" in page and "error.status!==409" in page
    assert "steer=!steer" in page and "Your message was not duplicated" in page
    assert 'id="toggleTools"' in page and "mobile-show-tools" in page
    assert "current.historical_turns" in page and "addHistorical" in page
    assert "The dashboard response was interrupted. Refresh and try again." in page
    assert "return json(path,options,false)" in page and "await response.text()" in page
    assert ".messages.hide-tools .tool-message{display:none}" in page
    assert "messages.classList.toggle('hide-tools',!showTools)" in page
    assert "showTools?'Hide tools':'Show tools'" in page
    assert "visibleToolRows=80" in page and "Show earlier activity" in page
    assert "compaction-marker" in page and "addCompaction" in page
    assert "Compaction started" in page and "Compaction finished" in page and "compaction-rule" in page
    assert "color:#f2ba67" in page and "background:#f2ba67" in page
    assert "flushTranscriptHistory" in page and "historicalAt<=eventAt" in page
    assert "const latest=new Map()" in page and "latest.set(key,{event,index})" in page
    assert "toolsToSkip>0" in page and "visibleToolRows+=80" in page
    assert "Automatic Continue scheduled for" in page and "timeZoneName:'short'" in page
    assert ".messages .older-tool" in page
    assert 'id="attachImage"' in page and 'id="attachFile"' in page
    assert 'id="uploadTab"' in page and 'id="uploadView"' in page
    assert "File located here:" in page and "Copy path" in page
    assert "/mobile/api/transfers" in page
    assert 'accept="image/png,image/jpeg,image/webp"' in page
    assert "state.active===true&&state.turn?.state==='running'" in page
    assert "if(error.status!==409)throw error" in page
    assert 'id="composerStatus"' in page
    assert "catch(error){composerError(error.message)}" in page
    assert "event.method==='thread/compacted'?'compaction':event.item?.type==='agentMessage'?'assistant':'activity'" in page
    assert "new EventSource(`/mobile/api/conversations/${id}/agent/events`)" in page
    assert "document.addEventListener('visibilitychange',refreshVisibleConversation)" in page
    assert "timeline([...(turn.activity||[]),...liveEvents],turn.steers||[])" in page
    assert "records.sort((a,b)=>(Date.parse(a.at)||0)-(Date.parse(b.at)||0)" in page
    assert "workListSerial" in page and "mode!==activeMode||serial!==workListSerial" in page
    assert "workListSerial++;lastAgentRenderKey='';stopAgentEvents()" in page and "Loading ${activeMode==='coding'?'Coding':'Chat'} conversations" in page
    assert "(current.mode||'chat')!==expectedMode" in page
    assert "button.onclick=()=>setRoute(mode,row.id)" in page
    assert "document.body.classList.toggle('mode-chat',name==='chat')" in page
    assert "body.mode-chat #chatTab.active" in page and "body.mode-coding #codingTab.active" in page
    assert "interruptActiveTurn(confirmFirst=true)" in page
    assert "event.key!=='Escape'" in page and "interruptActiveTurn(false)" in page
    assert "Rig occupancy" in page
    assert "Math.round(occupied/gpus.length*100)" in page
    assert "cards occupied" in page and "metric('Available',free)" in page


def test_mobile_dashboard_keeps_mobile_defaults_and_uses_desktop_design_tokens():
    page = STATIC.read_text(encoding="utf-8")
    desktop = page[page.index("@media (min-width:900px)"):page.index("</style>")]
    baseline = page[page.index("<style>"):page.index("@media (min-width:900px)")]
    assert 'max-width:960px' in baseline
    assert 'grid-template-columns:minmax(0,1fr)' in baseline
    assert '--bg:#061827' in desktop and '--cool:#4fc3ff' in desktop
    assert 'max-width:1600px' in desktop
    assert '#statusView{grid-template-columns:' in desktop
    assert '[id^="conversationList"]{grid-template-columns:minmax(0,1fr)' in desktop
    assert 'max-height:calc(100vh - 380px)' in desktop
    assert 'grid-template-columns:280px minmax(0,1fr)' in desktop
    assert '.work:is(.wide-list,.conversation-open)>[id^="createConversationPanel"]{grid-column:1;grid-row:2' in desktop
    assert '.work>[id^="createConversationPanel"]{grid-column:1/-1}' not in desktop
    assert '.work:is(.wide-list,.conversation-open)>[id^="listPanel"]' in desktop
    assert '.work.wide-list>[id^="emptyConversationPanel"]' in desktop
    assert 'wide-brand' in page and 'compact-brand' in page
    assert "const wideConversationLayout=window.matchMedia('(min-width:900px)')" in page
    assert "$('listPanel').classList.toggle('hide',!wide)" in page
    assert "button.dataset.conversationId=row.id" in page
    assert "const isCodexProvider=provider=>provider==='codex'||provider==='codex_api'" in page
    assert "if(images&&!isCodexProvider(conversation?.provider))" in page
    assert "addEventListener('paste',pasteComposerAttachments)" in page
    assert "view.querySelector('textarea[id^=message]')" in page
    assert 'id="emptyConversationPanel"' in page and '.work.wide-list>' in desktop
    assert "work.classList.toggle('wide-list',wide&&!selected)" in page
    assert 'id="contextHealth"' in page and 'id="contextBar"' in page
    assert 'id="conversationHealth"' in page and 'aria-label="Codex allowances"' in page
    assert "text($('contextRemaining'),`${compact(remaining)} remaining`)" in page
    assert "command==='/status'" in page and 'conversationStatusText(state)' in page
    assert "state?.rate_limits" in page and 'Five-hour allowance' in page


def test_mobile_transfer_routes_are_exact_and_separately_permissioned():
    from llm_gateway.mobile_dashboard import operation
    transfer_id = "a" * 32
    assert operation("POST", "/mobile/api/transfers") == (
        "transfer-write", "/dashboard/api/transfers")
    assert operation("GET", "/mobile/api/transfers") == (
        "transfer-read", "/dashboard/api/transfers")
    assert operation("GET", "/mobile/api/transfers/" + transfer_id) == (
        "transfer-read", "/dashboard/api/transfers/" + transfer_id)
    assert operation("DELETE", "/mobile/api/transfers/" + transfer_id) is None
    assert operation("GET", "/mobile/api/transfers/not-an-id") is None
    assert operation("GET", "/mobile/api/workspaces") == (
        "workspace-read", "/dashboard/api/chat/codex/account")


def test_mobile_delta_route_preserves_cursor_and_uses_cached_transcript(monkeypatch):
    seen = []
    def upstream(request):
        seen.append((request.url.path, request.url.query))
        return httpx.Response(200, json={'messages': [], 'events': []})
    monkeypatch.setenv('MOBILE_TAILSCALE_USER', 'operator@example.invalid')
    monkeypatch.setenv('MOBILE_TAILSCALE_HOST', 'pi.example.ts.net')
    monkeypatch.setenv('MOBILE_PROXY_TOKEN', 'a' * 48)
    cid = 'b' * 32
    with TestClient(create_app(httpx.MockTransport(upstream))) as client:
        response = client.get(f'/mobile/api/conversations/{cid}/delta',
                              params={'after_message_id': 42},
                              headers={'host': 'pi.example.ts.net',
                                       'tailscale-user-login': 'operator@example.invalid'})
    assert response.status_code == 200
    assert seen == [(f'/dashboard/api/chat/conversations/{cid}/delta', b'after_message_id=42')]
    page = STATIC.read_text(encoding='utf-8')
    assert 'conversationCache=new Map()' in page
    assert 'prior.messages.push(...delta.messages)' in page
    assert 'refreshVisibleConversation()' in page
    assert 'refreshConversation(selected)' in page
    assert "block.addEventListener('toggle'" in page


def test_mobile_tab_and_conversation_urls_survive_refresh():
    page = STATIC.read_text(encoding='utf-8')
    assert "const routeHash=(name,id=null)=>`#${name}${id?'/'+id:''}`" in page
    assert "function mobileRoute(hash)" in page
    assert "function applyRoute()" in page and "function setRoute(name,id=null,replace=false)" in page
    assert "window.addEventListener('popstate',applyRoute)" in page
    assert "window.addEventListener('hashchange',applyRoute)" in page
    assert "$('statusTab').onclick=()=>setRoute('status')" in page
    assert "$('uploadTab').onclick=()=>setRoute('upload')" in page
    assert "$('chatTab').onclick=()=>setRoute('chat')" in page
    assert "$('codingTab').onclick=()=>setRoute('coding')" in page
    assert "button.onclick=()=>setRoute(mode,row.id)" in page
    assert "await setRoute(mode,created.id)" in page
    assert "if(history.state?.fromList)history.back()" in page
    assert "}applyRoute();setInterval(refreshVisibleConversation,5000);" in page


def test_mobile_send_shows_pending_feedback_before_network_ack():
    html = STATIC.read_text(encoding='utf-8')
    assert "$('message').value='';pendingSubmission={target,value};renderMessages(current);composerError('Sending...',false)" in html
    assert "pending.setAttribute('aria-label','Message sending')" in html
    assert "function acknowledgeSubmission(target,turnId=null)" in html
    assert "renderMessages(conversation);composerError('Sent. Waiting for the reply...',false)" in html
    assert "prior.last_turn?.id===acceptedSubmission.turnId" in html
    assert "Check the chat before retrying; delivery may have succeeded." in html


def test_chat_and_coding_have_isolated_panels_and_opening_state():
    page = STATIC.read_text(encoding='utf-8')
    assert "const codingWorkView=chatWorkView.cloneNode(true)" in page
    assert "chatWorkView.classList.toggle('hide',name!=='chat')" in page
    assert "codingWorkView.classList.toggle('hide',name!=='coding')" in page
    assert "$('messages').replaceChildren();$('approvals').replaceChildren()" in page
    assert "$('sendForm').classList.add('hide')" in page
    assert "target[handler]=source[handler]" in page
    assert "for(const view of [chatWorkView,codingWorkView]){const select=" in page
