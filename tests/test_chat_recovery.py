"""Restart recovery using isolated stores and simulated provider sessions."""
import asyncio
import os
from pathlib import Path

import pytest

from llm_gateway.dashboard.chat import ChatStore, router
from llm_gateway.orchestration_client import ManagerError


def lose_owner(store, tid):
    with store._db() as db:
        db.execute("UPDATE turns SET runner_pid=?,runner_identity='gone' WHERE id=?", (999999999, tid))


@pytest.mark.parametrize("provider", ["codex", "codex_api", "claude_code"])
def test_restart_continues_original_turn_once(tmp_path, monkeypatch, provider):
    monkeypatch.setenv("CHAT_DATA_ROOT", str(tmp_path))
    store = ChatStore(tmp_path)
    model = {"codex": "Codex", "codex_api": "Codex API", "claude_code": "Claude Code"}[provider]
    cid = store.create(model, provider, str(tmp_path), "coding")["id"]
    tid = store.begin_turn(cid, 0, model, "finish this", surface="mobile")
    if provider == "claude_code":
        store.save_claude_session(tid, "saved-session", 999999999, [])
    else:
        store.set_thread(cid, "saved-session")
        store.add_turn_steer(cid, "also check tests")
    lose_owner(store, tid)

    class Agent:
        calls = []

        async def turn(self, session, prompt, *args, **kwargs):
            self.calls.append((session, prompt, kwargs))
            if provider == "claude_code":
                await kwargs["on_started"](session, 999999999)
                return {"session_id": session, "answer": "finished", "usage": {}}
            return session, "finished"

        def status(self, _):
            return {"events": []}

    agent = Agent()

    async def run():
        routes = router(None, None, None, codex=agent, codex_api=agent, claude_code=agent)
        task = asyncio.create_task(routes.auto_continue_loop())
        try:
            for _ in range(200):
                if store.get(cid)["last_turn"]["state"] == "completed":
                    break
                await asyncio.sleep(.01)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(run())
    session, prompt, options = agent.calls[0]
    assert len(agent.calls) == 1 and session == "saved-session"
    assert "finish this" in prompt and "side effect" in prompt
    assert options["surface"] == "mobile" and options["mode"] == "coding"
    saved = store.get(cid)
    assert saved["last_turn"]["id"] == tid and saved["last_turn"]["resumed"]
    assert saved["auto_continue"] is None
    assert saved["historical_turns"] == []
    expected = ["finish this"]
    if provider != "claude_code":
        assert "also check tests" in prompt
        expected.append("also check tests")
    assert [m["content"] for m in saved["messages"]] == expected + ["finished"]


@pytest.mark.parametrize("when", ["before_shutdown", "crash", "scheduled", "claimed", "retry_crash", "newer"])
def test_stop_and_retry_boundaries(tmp_path, when):
    store = ChatStore(tmp_path)
    cid = store.create("Codex", "codex")["id"]
    tid = store.begin_turn(cid, 0, "Codex", "first", surface="local")
    if when in ("before_shutdown", "crash"):
        assert store.request_stop(cid, tid)
    if when == "crash":
        lose_owner(store, tid)
    else:
        store.set_turn_state(tid, "interrupted", "shutdown", recover=True)
    store = ChatStore(tmp_path)
    if when == "scheduled":
        assert not store.request_stop(cid, tid)
    if when in ("claimed", "retry_crash", "newer"):
        assert len(store.claim_due_auto_continuations()) == 1
        if when == "retry_crash":
            store.resume_turn(cid, tid, 0)
            lose_owner(store, tid)
        else:
            if when == "newer":
                store.begin_turn(cid, 0, "Codex", "new instructions", surface="local")
            else:
                assert not store.request_stop(cid, tid)
            with pytest.raises(ManagerError):
                store.resume_turn(cid, tid, 0)
    assert ChatStore(tmp_path).claim_due_auto_continuations() == []


def test_live_claude_child_blocks_recovery(tmp_path):
    store = ChatStore(tmp_path)
    cid = store.create("Claude Code", "claude_code")["id"]
    tid = store.begin_turn(cid, 0, "Claude Code", "work", surface="mobile")
    store.save_claude_session(tid, "old-session", os.getpid(), [])
    lose_owner(store, tid)
    reopened = ChatStore(tmp_path)
    assert reopened.get(cid)["auto_continue"]["state"] == "scheduled"
    assert reopened.claim_due_auto_continuations() == []


def test_claude_persists_session_before_first_answer(tmp_path, monkeypatch):
    from llm_gateway.dashboard.claude_code import ClaudeCodeBridge
    monkeypatch.setattr("llm_gateway.dashboard.claude_code.dashboard_mcp_servers.cloud_config",
                        lambda *args, **kwargs: {"mcp_servers": {}})
    agent = ClaudeCodeBridge()
    started = []

    async def launch(*args, **kwargs):
        await kwargs["on_started"](1234)
        assert started == [(args[args.index("--session-id") + 1], 1234)]
        return 0, '{"result":"saved"}', ""

    async def remember(session, pid):
        started.append((session, pid))

    agent._run = launch
    answer = asyncio.run(agent.turn(None, "start", workspace=Path(tmp_path), access="workspace", on_started=remember))
    assert answer["session_id"] == started[0][0]



@pytest.mark.parametrize("stop", [False, True])
def test_shutdown_and_explicit_stop_are_distinct(tmp_path, monkeypatch, stop):
    import httpx
    from fastapi import FastAPI
    from llm_gateway.dashboard.codex_bridge import CodexAppServerExited

    monkeypatch.setenv("CHAT_DATA_ROOT", str(tmp_path))
    store = ChatStore(tmp_path)
    cid = store.create("Codex", "codex", str(tmp_path), "coding")["id"]
    url = f"/dashboard/api/chat/conversations/{cid}"

    async def run():
        started, lost = asyncio.Event(), asyncio.Event()

        class Agent:
            async def turn(self, thread, prompt, cwd, on_thread, **kwargs):
                await on_thread("thread")
                started.set()
                await lost.wait()
                raise CodexAppServerExited("app-server died during stop")

            async def interrupt(self, thread):
                assert store.get(cid)["last_turn"]["stop_requested"]
                lost.set()
                return "provider-turn"

            def status(self, thread):
                return {"events": []}

        app = FastAPI()
        routes = router(None, None, None, codex=Agent())
        app.include_router(routes)
        scheduler = asyncio.create_task(routes.auto_continue_loop())
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                response = await client.post(url + "/turn", json={"model": "Codex", "message": "first"})
                assert response.status_code == 200
                await asyncio.wait_for(started.wait(), 3)
                if stop:
                    reply = await client.post(url + "/agent/interrupt", json={"turn_id": response.json()["turn_id"]})
                    assert reply.status_code == 200
                    for _ in range(100):
                        if store.get(cid)["last_turn"]["state"] != "running":
                            break
                        await asyncio.sleep(.01)
        finally:
            scheduler.cancel()
            await asyncio.gather(scheduler, return_exceptions=True)

    asyncio.run(run())
    result = ChatStore(tmp_path).get(cid)
    assert bool(result["last_turn"]["stop_requested"]) == stop
    assert (result["auto_continue"] is None) == stop
    assert result["last_turn"]["state"] != "running"
