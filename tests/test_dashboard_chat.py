"""Dashboard chat storage, generation bridge, and LAN route scope."""

import asyncio
import base64
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from llm_gateway.dashboard import anchors
from llm_gateway.dashboard.chat import (APP_SERVER_RECOVERY_PROMPT, ChatStore, _collect_stream, _compact_tool_history,
                                        _model_tool_result, _image_attachments, _file_context,
                                        _materialize_codex_attachments, _remove_codex_attachments,
                                        context_history, active_context, context_checkpoint_cut,
                                        shared_history_handoff, requested_page_url,
                                        malformed_reasoning, router)
from llm_gateway.dashboard.cloud_settings import CloudSettings
from llm_gateway.lan_dashboard import _allowed
from llm_gateway.orchestration_client import RigUnavailable
from llm_gateway.orchestration_client import ManagerError


def test_cloud_gateway_keeps_legacy_history_without_running_a_local_endpoint(tmp_path, monkeypatch):
    root = tmp_path / "chat"
    monkeypatch.setenv("CHAT_DATA_ROOT", str(root))
    monkeypatch.setenv("GATEWAY_LOCAL_CHAT_URL", "http://127.0.0.1:18083")
    model = "local-endpoint/old"
    store = ChatStore(root)
    legacy = store.create(model, "local_endpoint")
    store.append_exchange(legacy["id"], 0, model, "Hello", "Old reply")
    app = FastAPI()

    @app.exception_handler(ManagerError)
    async def manager_error(_request, exc):
        return JSONResponse({"error": str(exc)}, status_code=exc.status)

    app.include_router(router(None, None, None))
    base = "/dashboard/api/chat"
    with TestClient(app) as client:
        options = client.get(base + "/options").json()
        assert options["models"] == []
        assert "local_endpoint_models" not in options and "starter_models" not in options
        assert client.post(base + "/conversations", json={"model": model}).status_code == 400
        path = base + "/conversations/" + legacy["id"]
        assert client.get(path).json()["messages"][-1]["content"] == "Old reply"
        for route in ("/prepare", "/turn"):
            reply = client.post(path + route, json={"model": model, "message": "Hello", "stream": True})
            assert reply.status_code == 503
            assert "Orchestration" in reply.json()["error"]


def test_cloud_provider_choices_do_not_wait_for_orchestration(tmp_path, monkeypatch):
    monkeypatch.setenv("CHAT_DATA_ROOT", str(tmp_path / "chat"))

    class Manager:
        async def chat_availability(self):
            raise AssertionError("provider discovery must not contact Orchestration")

    class Profiles:
        shared = {}
        chat_offers = {}

    class Codex:
        workspaces = []
        async def account(self):
            return {"connected": False}

    class ClaudeCode:
        async def account(self):
            return {"connected": True, "auth_method": "claude.ai"}

    app = FastAPI()
    app.include_router(router(Manager(), Profiles(), None, Codex(),
                              cloud_settings=CloudSettings(tmp_path / "cloud"),
                              claude_code=ClaudeCode()))
    with TestClient(app) as client:
        providers = client.get("/dashboard/api/chat/providers")
    assert providers.status_code == 200
    assert providers.json()["claude_code_available"] is True
    assert providers.json()["codex_subscription_available"] is False


def test_dashboard_exposes_workspace_selection_only_in_coding():
    page = (Path(__file__).parents[1] / "src/llm_gateway/dashboard/static/index.html").read_text(encoding="utf-8")
    static = Path(__file__).parents[1] / "src/llm_gateway/dashboard/static"
    page += "\n" + "\n".join(path.read_text(encoding="utf-8") for path in static.glob("dashboard-*.js"))
    page += "\n" + (static / "dashboard.css").read_text(encoding="utf-8")
    assert 'data-tab="upload"' in page and 'id="tab-upload"' in page
    assert "File located here:" in page and "Copy path" in page
    assert 'timeZoneName: "short"' in page
    assert "Automatic Continue scheduled for" in page
    assert "Background task registered:" in page
    assert "Agent workspace" not in page
    assert 'id="chat-workspace-picker" hidden' in page
    assert page.index('id="coding-workspace-panel"') < page.index('id="chat-workspace-picker"')
    assert 'id="chat-workspace" aria-label="Explorer workspace"' in page
    assert '$("#chat-workspace-picker").hidden = name !== "coding";' in page
    assert 'data-mobile-coding-view="setup"' in page
    assert '<h2>Availability</h2><div id="chat-rig-summary">' in page
    assert "Currently loaded" not in page
    assert "Local agent capacity" not in page
    assert "The manager controls model loading and GPU placement" not in page
    assert "box.append(activity, item)" in page
    assert 'claude_code: "Claude"' in page
    assert "Read registered projects without shell or WebFetch" in page


def test_codex_attachment_original_is_private_complete_and_conversation_scoped(tmp_path):
    workspace = tmp_path / "repo"
    workspace.mkdir()
    (workspace / ".git").mkdir()
    cid = "a" * 32
    original = ("first section\n" + "complete evidence\n" * 900).encode()
    encoded = base64.b64encode(original).decode()
    raw = [{"name": "report.md", "type": "text/markdown",
            "data_url": "data:text/markdown;base64," + encoded}]
    converted = [{"name": "report.md", "type": "text/markdown", "method": "plain_text",
                  "text": original.decode()[:10000], "source_chars": len(original),
                  "truncated": True, "note": "Read as UTF-8 text. Content was truncated."}]

    class Codex:
        def workspace(self, value):
            assert value == str(workspace)
            return workspace

    conversation = {"cwd": str(workspace), "mode": "coding"}
    files = _materialize_codex_attachments(raw, converted, conversation, cid, Codex())
    stored = Path(files[0]["path"])
    assert stored.read_bytes() == original
    assert stored.is_relative_to(workspace / ".git" / "llm-gateway-attachments" / cid)
    assert files[0]["size_bytes"] == len(original)
    assert files[0]["sha256"] == hashlib.sha256(original).hexdigest()
    if os.name == "nt":
        from llm_gateway.windows_acl import require_private_acl
        require_private_acl(stored)
    else:
        assert os.stat(stored).st_mode & 0o777 == 0o600
    context = _file_context(files)
    assert str(stored) in context
    assert "Read it in bounded sections" in context
    assert "SHA-256" in context

    _remove_codex_attachments(conversation, cid, Codex())
    assert not (workspace / ".git" / "llm-gateway-attachments" / cid).exists()


def test_shared_model_whitespace_loop_is_malformed():
    stalled = ("I'll start by searching for the relevant function.\n" + " \n" * 120) * 3
    assert malformed_reasoning(stalled)
    assert not malformed_reasoning("I inspected the relevant function and found one guarded context meter.")


def test_chat_store_persists_and_checks_concurrent_turns(tmp_path):
    root = tmp_path / "chat"
    store = ChatStore(root)
    c = store.create("small")
    image = {"name": "screen.png", "type": "image/png", "data_url": "data:image/png;base64,iVBORw0KGgo="}
    saved = store.append_exchange(c["id"], 0, "small", "hello", "world", attachments=[image])
    assert saved["title"] == "hello"
    assert [m["role"] for m in saved["messages"]] == ["user", "assistant"]
    assert saved["messages"][0]["attachments"] == [image]
    assert saved["messages"][1]["attachments"] == []
    assert ChatStore(root).get(c["id"])["messages"][1]["content"] == "world"
    claude = store.create("Claude Code", "claude_code")
    assert store.set_local_access(claude["id"], "full")["local_access"] == "full"
    store.delete(claude["id"])
    assert store.switch_model(c["id"], "small", "large")["model"] == "large"
    assert store.list()[0]["last_message_at"] == saved["messages"][-1]["created_at"]
    try:
        store.append_exchange(c["id"], 2, "small", "stale model", "answer")
    except Exception as exc:
        assert "model changed" in str(exc)
    else:
        raise AssertionError("turn overwrote an explicit model switch")
    try:
        store.switch_model(c["id"], "small", "another")
    except Exception as exc:
        assert "changed in another tab" in str(exc)
    else:
        raise AssertionError("stale model switch accepted")
    try:
        store.append_exchange(c["id"], 0, "large", "stale", "answer")
    except Exception as exc:
        assert "changed in another tab" in str(exc)
    else:
        raise AssertionError("stale turn accepted")
    store.delete(c["id"])
    assert store.list() == []
    if os.name != "nt":  # Windows stat does not expose POSIX access bits.
        assert root.stat().st_mode & 0o777 == 0o700
        assert store.path.stat().st_mode & 0o777 == 0o600


def test_completed_turn_keeps_request_time_before_midturn_events_and_answer(tmp_path):
    store = ChatStore(tmp_path / "chat")
    cid = store.create("Codex", "codex", str(tmp_path))["id"]
    turn_id = store.begin_turn(cid, 0, "Codex", "Inspect ordering")
    request_at = "2020-01-01T12:00:00.100+00:00"
    event_at = "2020-01-01T12:00:00.200+00:00"
    with store._db() as db:
        db.execute("UPDATE turns SET created_at=? WHERE id=?", (request_at, turn_id))
        db.execute("INSERT INTO conversation_events(conversation_id,type,created_at) VALUES (?,?,?)",
                   (cid, "compacted", event_at))

    saved = store.append_exchange(
        cid, 0, "Codex", "Inspect ordering", "Ordered.", turn_id=turn_id)

    assert saved["messages"][0]["created_at"] == request_at
    assert saved["events"][0]["created_at"] == event_at
    assert datetime.fromisoformat(saved["messages"][1]["created_at"]) > datetime.fromisoformat(event_at)
    assert saved["messages"][0]["created_at"] < saved["events"][0]["created_at"] \
        < saved["messages"][1]["created_at"]


def test_auto_continue_job_is_persistent_claimed_once_and_superseded_by_user(tmp_path):
    store = ChatStore(tmp_path / "chat")
    conversation = store.create("Codex", provider="codex", cwd=str(tmp_path), mode="coding")
    first = store.begin_turn(conversation["id"], 0, "Codex", "research")
    store.set_turn_state(first, "failed", "usage limit")
    due = datetime(2026, 11, 22, 22, 27, tzinfo=timezone.utc)
    store.schedule_auto_continue(conversation["id"], first, due, "mobile")
    reopened = ChatStore(tmp_path / "chat")
    assert reopened.get(conversation["id"])["auto_continue"] == {
        "source_turn_id": first, "due_at": "2026-11-22T22:27:00+00:00", "surface": "mobile",
        "state": "scheduled", "created_at": reopened.get(conversation["id"])["auto_continue"]["created_at"],
        "updated_at": reopened.get(conversation["id"])["auto_continue"]["updated_at"], "error": None,
        "kind": "usage_limit"}
    assert reopened.claim_due_auto_continuations(datetime(2026, 11, 22, 22, 26, tzinfo=timezone.utc)) == []
    claimed = reopened.claim_due_auto_continuations(due)
    assert [(row["source_turn_id"], row["surface"]) for row in claimed] == [(first, "mobile")]
    assert reopened.claim_due_auto_continuations(due) == []
    same_process = ChatStore(tmp_path / "chat")
    assert same_process.get(conversation["id"])["auto_continue"]["state"] == "running"
    with same_process._db() as db:
        db.execute("UPDATE auto_continuations SET runner_pid=?,runner_identity=? WHERE source_turn_id=?",
                   (99999999, "dead-process", first))
    recovered = ChatStore(tmp_path / "chat")
    assert recovered.get(conversation["id"])["auto_continue"]["state"] == "scheduled"
    assert recovered.claim_due_auto_continuations(due)[0]["source_turn_id"] == first
    recovered.finish_auto_continuation(first, "cancelled", "test")
    assert reopened.get(conversation["id"])["auto_continue"] is None

    second = reopened.begin_turn(conversation["id"], 0, "Codex", "manual retry")
    reopened.set_turn_state(second, "failed", "usage limit")
    reopened.schedule_auto_continue(conversation["id"], second, due, "local")
    reopened.begin_turn(conversation["id"], 0, "Codex", "user sent something else")
    assert reopened.get(conversation["id"])["auto_continue"] is None


def test_chat_image_validation_accepts_supported_data_urls():
    image = {"name": "screen.png", "type": "image/png", "data_url": "data:image/png;base64,iVBORw0KGgo="}
    assert _image_attachments([image]) == [image]
    try:
        _image_attachments([{**image, "data_url": "data:text/html;base64,PHNjcmlwdD4="}])
    except ManagerError as exc:
        assert exc.status == 400
    else:
        raise AssertionError("non-image data URL was accepted")


def test_agent_status_reconciles_a_saved_turn_without_a_live_runner(tmp_path, monkeypatch):
    root = tmp_path / "history"
    monkeypatch.setenv("CHAT_DATA_ROOT", str(root))
    store = ChatStore(root)
    conversation = store.create("Codex", provider="codex", cwd=str(tmp_path), mode="coding")
    store.set_thread(conversation["id"], "thread-stale")
    store.begin_turn(conversation["id"], 0, "Codex", "unfinished")

    class Codex:
        def status(self, thread_id):
            assert thread_id == "thread-stale"
            return {"events": [], "approvals": [], "active": False}

    class Profiles:
        shared = {}
        @property
        def chat_offers(self):
            return self.all()
        def all(self):
            return {}

    app = FastAPI()
    app.add_exception_handler(ManagerError,
        lambda request, exc: JSONResponse({"error": str(exc)}, status_code=exc.status))
    app.include_router(router(object(), Profiles(), None, Codex()))

    async def check():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                f"/dashboard/api/chat/conversations/{conversation['id']}/agent")
            assert response.status_code == 200, response.text
            assert response.json()["turn"]["state"] == "interrupted"
            opened = await client.get(
                f"/dashboard/api/chat/conversations/{conversation['id']}")
            assert "runner is no longer active" in opened.json()["last_turn"]["error"]

    asyncio.run(check())


def test_linked_codex_turn_starts_without_contacting_peer(tmp_path, monkeypatch):
    root = tmp_path / "history"
    workspace = tmp_path / "repo"
    workspace.mkdir()
    (workspace / ".git").mkdir()
    monkeypatch.setenv("CHAT_DATA_ROOT", str(root))

    class Codex:
        def __init__(self):
            self.workspaces = [workspace]
        def workspace(self, value):
            assert value == str(workspace)
            return workspace
        def research_workspace(self):
            return workspace
        async def account(self):
            return {"connected": True}
        async def turn(self, thread_id, prompt, cwd, on_thread, **kwargs):
            await on_thread(thread_id or "local-thread")
            return thread_id or "local-thread", "local reply"
        def status(self, thread_id):
            return {"events": [], "approvals": []}

    class Profiles:
        shared = {}
        chat_offers = {}

    class Manager:
        async def chat_availability(self):
            return {"busy": False, "reason": "", "ready_profiles": []}

    async def peer_contact_is_a_bug(*args, **kwargs):
        raise AssertionError("a local turn must not contact its anchor peer")

    monkeypatch.setattr(anchors, "refresh", peer_contact_is_a_bug)
    app = FastAPI()
    app.add_exception_handler(ManagerError,
        lambda request, exc: JSONResponse({"error": str(exc)}, status_code=exc.status))
    app.include_router(router(Manager(), Profiles(), None, Codex()))
    base = "/dashboard/api/chat/conversations"
    with TestClient(app) as client:
        created = client.post(base, json={
            "model": "Codex", "mode": "coding", "cwd": str(workspace),
        }).json()
        anchors.bind(ChatStore(root).path, created["id"], "c" * 32)
        response = client.post(base + f"/{created['id']}/turn", json={
            "model": "Codex", "message": "continue locally",
        })
        assert response.status_code == 200, response.text
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            saved = client.get(base + f"/{created['id']}").json()
            if saved.get("messages"):
                break
            time.sleep(.01)
        assert [row["content"] for row in saved["messages"]] == [
            "continue locally", "local reply",
        ]
        assert saved["anchor_state"] == "linked"


def test_codex_usage_limit_failure_schedules_visible_automatic_continue(tmp_path, monkeypatch):
    from llm_gateway.dashboard import chat as chat_module
    from llm_gateway.dashboard.codex_bridge import CodexUsageLimitError

    monkeypatch.setenv("CHAT_DATA_ROOT", str(tmp_path / "history"))
    due = datetime.now(timezone.utc) + timedelta(minutes=5)
    monkeypatch.setattr(chat_module, "usage_limit_resume_at",
                        lambda error, **kwargs: due if isinstance(error, CodexUsageLimitError) else None)

    class Codex:
        workspaces = [tmp_path]
        def workspace(self, value): return tmp_path
        def research_workspace(self): return tmp_path
        async def account(self): return {"connected": True}
        async def turn(self, thread_id, prompt, cwd, on_thread, **kwargs):
            await on_thread(thread_id or "thread-limited")
            raise CodexUsageLimitError("You've hit your usage limit. Try again at 4:00 AM.",
                                       {"codexErrorInfo": "usageLimitExceeded"})
        def status(self, thread_id): return {"events": [], "approvals": []}

    class Profiles:
        shared = {}
        @property
        def chat_offers(self):
            return self.all()
        def all(self): return {}
    class Manager:
        async def chat_availability(self):
            return {"busy": False, "reason": "", "ready_profiles": []}

    app = FastAPI()
    app.add_exception_handler(ManagerError,
        lambda request, exc: JSONResponse({"error": str(exc)}, status_code=exc.status))
    app.include_router(router(Manager(), Profiles(), None, Codex()))
    with TestClient(app) as client:
        conversation = client.post("/dashboard/api/chat/conversations",
                                   json={"model": "Codex", "mode": "chat"}).json()
        response = client.post(f"/dashboard/api/chat/conversations/{conversation['id']}/turn",
                               json={"model": "Codex", "message": "Do the research"})
        assert response.status_code == 200
        deadline = time.monotonic() + 3
        while True:
            saved = client.get(f"/dashboard/api/chat/conversations/{conversation['id']}").json()
            if saved["last_turn"]["state"] != "running" and saved.get("auto_continue"):
                break
            assert time.monotonic() < deadline
            time.sleep(.01)
        assert saved["last_turn"]["state"] == "failed"
        assert saved["auto_continue"]["due_at"] == due.replace(microsecond=0).isoformat()
        assert saved["auto_continue"]["surface"] == "local"


def test_codex_app_server_exit_schedules_immediate_safe_recovery(tmp_path, monkeypatch):
    from llm_gateway.dashboard.codex_bridge import CodexAppServerExited
    monkeypatch.setenv("CHAT_DATA_ROOT", str(tmp_path / "history"))

    class Codex:
        workspaces = [tmp_path]
        rate_limits = {}
        def workspace(self, value): return tmp_path
        def research_workspace(self): return tmp_path
        async def account(self): return {"connected": True}
        async def turn(self, thread_id, prompt, cwd, on_thread, **kwargs):
            await on_thread(thread_id or "thread-crashed")
            raise CodexAppServerExited("Codex app-server exited during the turn")
        def status(self, thread_id): return {"events": [], "approvals": []}

    class Profiles:
        shared = {}
        @property
        def chat_offers(self):
            return self.all()
        def all(self): return {}
    class Manager:
        async def chat_availability(self):
            return {"busy": False, "reason": "", "ready_profiles": []}

    app = FastAPI()
    app.add_exception_handler(ManagerError,
        lambda request, exc: JSONResponse({"error": str(exc)}, status_code=exc.status))
    app.include_router(router(Manager(), Profiles(), None, Codex()))
    with TestClient(app) as client:
        conversation = client.post("/dashboard/api/chat/conversations",
                                   json={"model": "Codex", "mode": "chat"}).json()
        response = client.post(f"/dashboard/api/chat/conversations/{conversation['id']}/turn",
                               json={"model": "Codex", "message": "Keep working"})
        assert response.status_code == 200
        deadline = time.monotonic() + 3
        while True:
            saved = client.get(f"/dashboard/api/chat/conversations/{conversation['id']}").json()
            if saved["last_turn"]["state"] != "running":
                break
            assert time.monotonic() < deadline
            time.sleep(.01)
        assert saved["last_turn"]["state"] == "failed"
        assert saved["auto_continue"]["kind"] == "app_server_exit"
        assert saved["auto_continue"]["surface"] == "local"
        assert datetime.fromisoformat(saved["auto_continue"]["due_at"]) <= datetime.now(timezone.utc)


def test_failed_local_turn_keeps_attachment_retry_requirement(tmp_path):
    store = ChatStore(tmp_path / "chat")
    cid = store.create("shared-nemo")["id"]
    attachment = {"name": "notes.pdf", "type": "application/pdf",
                  "method": "needs_reattach", "note": "Reattach before retry"}
    store.record_local_turn(cid, "shared-nemo", "Read this", "failed", "model failed", [attachment])
    failed = ChatStore(tmp_path / "chat").get(cid)["last_turn"]
    assert failed["state"] == "failed"
    assert failed["prompt"] == "Read this"
    assert failed["attachments"] == [attachment]
    store.record_local_turn(cid, "shared-nemo", "Read this", "completed")
    assert store.get(cid)["last_turn"]["state"] == "completed"


def test_completed_retry_shows_prior_tool_history_and_timing(tmp_path):
    store = ChatStore(tmp_path / "chat")
    cid = store.create("local-test")["id"]
    failed_id = store.begin_turn(cid, 0, "local-test", "Inspect project")
    prior_event = {"type": "tool", "name": "read_workspace_file", "result": "completed",
                   "path": "README.md", "started_ms": 100, "elapsed_ms": 3000,
                   "output": '{"content":"project notes"}'}
    store.set_turn_state(failed_id, "failed", "temporary error", [prior_event], 4000)
    retry_id = store.begin_turn(cid, 0, "local-test", "Inspect project")
    store.append_exchange(cid, 0, "local-test", "Inspect project", "Project summary",
                          turn_id=retry_id, duration_ms=1500)
    answer = store.get(cid)["messages"][-1]
    assert answer["reused_activity"] == [{**prior_event, "reused": True}]
    assert answer["timing"]["attempts"] == 2
    assert answer["timing"]["measured_tool_ms"] == 2900
    assert answer["timing"]["answer_ms"] == 1500
    assert store.get(cid)["historical_turns"] == []


def test_failed_request_stays_in_history_after_different_followup_completes(tmp_path):
    store = ChatStore(tmp_path / "chat")
    cid = store.create("Codex", mode="chat")["id"]
    failed_id = store.begin_turn(cid, 0, "Codex", "Research harness design")
    activity = [{"type": "tool", "name": "read_document", "result": "partial"}]
    store.set_turn_state(failed_id, "failed", "usage limit reached", activity, 5000)
    continue_id = store.begin_turn(cid, 0, "Codex", "continue")
    saved = store.append_exchange(cid, 0, "Codex", "continue", "Research saved to Transfer.",
                                  turn_id=continue_id)

    assert saved["last_turn"]["state"] == "completed"
    assert [turn["prompt"] for turn in saved["historical_turns"]] == ["Research harness design"]
    assert saved["historical_turns"][0]["error"] == "usage limit reached"
    assert saved["historical_turns"][0]["activity"] == activity
    assert saved["historical_turns"][0]["attachments"] == []


def test_explicit_page_url_detection():
    assert requested_page_url("Can you read [www.daedalmap.com](http://www.daedalmap.com)?") == "https://www.daedalmap.com"
    assert requested_page_url("Summarize https://example.org/docs?q=1.") == "https://example.org/docs?q=1"
    assert requested_page_url("I mentioned https://example.org but did not ask you to read it") is None
    assert requested_page_url("My website is https://example.org") is None


def test_model_handoff_keeps_saved_dialogue_within_context_budget():
    messages = [{"role": "user", "content": "earlier " + "x" * 2400},
                {"role": "assistant", "content": "later " + "y" * 2400}]
    assert context_history(messages, 4096) == messages[-1:]
    assert context_history(messages, 262144) == messages
    handoff = shared_history_handoff(messages, 4096)
    assert "1 of 2 messages" in handoff and "older content omitted" in handoff
    assert "earlier" not in handoff and "later" in handoff


def test_shared_handoff_preserves_checkpoint_with_large_recent_turns():
    summary = "Current owner Nila; Mara is obsolete; code amber-birch-17."
    messages = [{"id": 1, "role": "assistant", "content": summary}]
    messages += [{"id": n + 2, "role": "user", "content": "routine " + "x" * 7000}
                 for n in range(32)]
    budget = 65536 - 7078 - 4096
    handoff = shared_history_handoff(
        messages, 262144, max_bytes=budget, checkpoint_summary=summary)
    assert len(handoff.encode("utf-8")) <= 12000
    assert len(handoff.encode("utf-8")) + 7078 < 65536
    assert summary in handoff
    assert "older content omitted" in handoff
    assert "routine" in handoff


def test_tool_results_sent_to_model_are_bounded_and_older_reads_compact():
    result = _model_tool_result({"path": "src/main.py", "content": "a" * 9000}, 2000)
    assert result.startswith("src/main.py\n")
    assert len(result) < 2100 and "shortened for model context" in result
    messages = [{"role": "user", "content": "Inspect"}]
    for i in range(10):
        messages.extend([
            {"role": "assistant", "tool_calls": [{"id": f"call-{i}"}]},
            {"role": "tool", "tool_call_id": f"call-{i}", "content": "x" * 2000},
        ])
    _compact_tool_history(messages, 8192)
    assert sum(len(m.get("content", "")) for m in messages if m["role"] == "tool") < 10000
    assert messages[-1]["content"] == "x" * 2000
    assert any("Older tool result compacted" in m.get("content", "") for m in messages)


def test_collects_live_chat_deltas_and_usage():
    from fastapi.responses import StreamingResponse
    async def chunks():
        yield b'data: {"choices":[{"delta":{"content":"Hel"}}]}\n\n'
        yield b'data: {"choices":[{"delta":{"content":"lo"},"finish_reason":"stop"}]}\n\n'
        yield b'data: {"choices":[],"usage":{"prompt_tokens":3,"completion_tokens":2}}\n\n'
    seen = []
    async def emit(text):
        seen.append(text)
    result = asyncio.run(_collect_stream(StreamingResponse(chunks()), emit))
    assert seen == ["Hel", "lo"]
    assert result["choices"][0]["message"]["content"] == "Hello"
    assert result["usage"]["completion_tokens"] == 2


def test_chat_store_migrates_existing_conversations(tmp_path):
    import sqlite3

    root = tmp_path / "chat"
    root.mkdir()
    db = sqlite3.connect(root / "conversations.sqlite3")
    db.execute(
        "CREATE TABLE conversations (id TEXT PRIMARY KEY, title TEXT NOT NULL, model TEXT NOT NULL, "
        "created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"
    )
    db.execute(
        "INSERT INTO conversations VALUES (?,?,?,?,?)",
        ("older", "Older chat", "small", "2026-11-01", "2026-11-01"),
    )
    db.commit()
    db.close()
    store = ChatStore(root)
    assert store.get("older")["last_total_tokens"] is None
    assert store.get("older")["display_name"] is None
    assert store.create("small")["context_length"] is None
    saved = store.append_exchange("older", 0, "small", "hi", "hello", 16384, 12, 4, 16)
    assert (saved["context_length"], saved["last_total_tokens"]) == (16384, 16)




def test_display_name_survives_first_reply_without_changing_transcript_revision(tmp_path, monkeypatch):
    from llm_gateway.app import create_app
    from llm_gateway.settings import Settings

    root = tmp_path / "chat"
    monkeypatch.setenv("CHAT_DATA_ROOT", str(root))
    monkeypatch.setenv("GATEWAY_MODE", "cloud")
    store = ChatStore(root)
    original = store.create("small", mode="coding")
    cid = original["id"]
    base = "/dashboard/api/chat/conversations"
    with TestClient(create_app(Settings.from_env(), orchestration=None)) as client:
        path = f"{base}/{cid}/display-name"
        assert client.post(path, json={"display_name": "  Debug the rig  "}).json() == {
            "id": cid, "display_name": "Debug the rig",
        }
        summary = client.get(base).json()["conversations"][0]
        assert summary["updated_at"] == original["updated_at"]
        assert client.post(path, json={"display_name": "multiline\nname"}).status_code == 400
        saved = store.append_exchange(cid, 0, "small", "First prompt", "First answer")
        assert saved["title"] == "First prompt"
        assert saved["display_name"] == "Debug the rig"
        before = client.get(f"{base}/{cid}").json()
        assert client.post(path, json={"display_name": ""}).json()["display_name"] is None
        after = client.get(f"{base}/{cid}").json()
        assert after == {**before, "display_name": None}
        assert client.get(f"{base}/{cid}/delta").json()["display_name"] is None
    assert _allowed("POST", path)


def test_chat_tool_intent_keeps_ordinary_question_conversational():
    from llm_gateway.dashboard.chat import chat_tool_servers
    assert chat_tool_servers("Can you help plan a 44x44 academic poster?") == frozenset()
    assert chat_tool_servers("Spawn a research agent to check this") == frozenset({"local_agents"})
    assert chat_tool_servers("Search for current poster guidelines") == frozenset({"rig_search"})
    assert chat_tool_servers("Can you read www.daedalmap.com?") == frozenset({"rig_search"})


def test_codex_prompt_is_not_interrupted_by_a_second_gateway_process(tmp_path):
    root = tmp_path / "chat"
    store = ChatStore(root)
    cid = store.create("Codex", "codex", str(tmp_path))["id"]
    pending = store.begin_turn(cid, 0, "Codex", "change the gateway")
    store.set_turn_progress(pending, [{"type": "tool", "name": "read_workspace_file",
                                       "result": "completed", "excerpt": "saved finding"}])
    assert store.get(cid)["last_turn"]["state"] == "running"
    assert store.list()[0]["last_turn_state"] == "running"
    try:
        store.begin_turn(cid, 0, "Codex", "duplicate")
    except ManagerError as exc:
        assert exc.status == 409
    else:
        raise AssertionError("concurrent turn accepted")
    # A separate preview/router process opening the same SQLite history must not steal a live turn.
    subprocess.run([
        sys.executable, "-c",
        "from pathlib import Path; from llm_gateway.dashboard.chat import ChatStore; ChatStore(Path(__import__('sys').argv[1]))",
        str(root),
    ], check=True, env={**os.environ, "PYTHONPATH": str(Path(__file__).parents[1] / "src")})
    assert store.get(cid)["last_turn"]["state"] == "running"
    with store._db() as db:
        db.execute("UPDATE turns SET runner_pid=?,runner_identity=? WHERE id=?",
                   (999_999_999, "dead-process", pending))
    reopened = ChatStore(root)
    assert reopened.get(cid)["last_turn"]["prompt"] == "change the gateway"
    assert reopened.get(cid)["last_turn"]["state"] == "interrupted"
    assert "owned this turn stopped" in reopened.get(cid)["last_turn"]["error"]
    assert reopened.get(cid)["last_turn"]["activity"][0]["excerpt"] == "saved finding"
    assert reopened.get(cid)["messages"] == []
    next_turn = reopened.begin_turn(cid, 0, "Codex", "follow up")
    saved = reopened.append_exchange(cid, 0, "Codex", "follow up", "done", turn_id=next_turn)
    assert saved["last_turn"]["state"] == "completed"
    assert [m["content"] for m in saved["messages"]] == ["follow up", "done"]
    assert reopened.get(cid)["last_turn"]["id"] != pending


def test_dead_gateway_codex_turn_schedules_one_surface_preserving_recovery(tmp_path):
    root = tmp_path / "chat"
    store = ChatStore(root)
    cid = store.create("Codex", "codex", str(tmp_path))["id"]
    pending = store.begin_turn(cid, 0, "Codex", "finish the task", surface="mobile")
    with store._db() as db:
        db.execute("UPDATE turns SET runner_pid=?,runner_identity=? WHERE id=?",
                   (999_999_999, "dead-process", pending))
    recovered = ChatStore(root)
    job = recovered.get(cid)["auto_continue"]
    assert job["kind"] == "app_server_exit"
    assert job["surface"] == "mobile"
    assert job["state"] == "scheduled"
    assert recovered.get(cid)["last_turn"]["state"] == "interrupted"

    # A failed recovery is a circuit breaker, not an infinite retry loop.
    recovered.finish_auto_continuation(
        recovered.claim_due_auto_continuations()[0]["source_turn_id"], "dispatched")
    retry = recovered.begin_turn(cid, 0, "Codex", APP_SERVER_RECOVERY_PROMPT, surface="mobile")
    with recovered._db() as db:
        db.execute("UPDATE turns SET runner_pid=?,runner_identity=? WHERE id=?",
                   (999_999_999, "dead-process", retry))
    reopened = ChatStore(root)
    assert reopened.get(cid)["last_turn"]["state"] == "interrupted"
    assert reopened.get(cid)["auto_continue"] is None


def test_all_saved_conversations_remain_in_sidebar_list(tmp_path):
    store = ChatStore(tmp_path / "chat")
    for _ in range(201):
        store.create("Codex", "codex", str(tmp_path))
    assert len(store.list()) == 201


def test_local_model_uses_coding_workspace_and_coding_tools(tmp_path, monkeypatch):
    monkeypatch.setenv("CHAT_DATA_ROOT", str(tmp_path / "history"))
    monkeypatch.delenv("GATEWAY_LOCAL_CODING_ENGINE", raising=False)
    workspace = tmp_path / "repo"
    workspace.mkdir()
    (workspace / "example.py").write_text("answer = 42\n", newline="\n")
    (workspace / "preview.png").write_bytes(b"\x89PNG\r\n\x1a\npreview")
    sibling = tmp_path / "orchestration"
    sibling.mkdir()
    profile = {"model": "local-test", "status": "active", "use": "chat", "good_for": ["chatbot"]}

    class Profiles:
        shared = {}
        @property
        def chat_offers(self):
            return self.all()
        def all(self):
            return {"local-chat": profile}

    class Manager:
        async def chat_availability(self):
            return {"busy": False, "reason": "", "ready_profiles": ["local-chat"]}
        async def prepare_chat_profile(self, model, spec=None, **kwargs):
            assert model == "local-chat"
            return {"state": "ready", "runtime_route": {
                "schema": "orchestration-runtime-route/1", "node_id": "local", "port": 11434},
                "context_length": 8192}

    class Codex:
        def __init__(self):
            self.workspaces = [workspace, sibling]
        def workspace(self, value):
            if value != str(workspace):
                raise ValueError("unknown workspace")
            return workspace
        def research_workspace(self, value=None):
            research = tmp_path / "research"
            research.mkdir(exist_ok=True)
            if value is not None and value != str(research):
                raise ValueError("unknown research directory")
            return research

    from llm_gateway.dashboard import tool_runtime
    seen = []
    def available(route, servers=None, root=None):
        seen.append((route, servers, root))
        schema = {"type": "object", "properties": {"path": {"type": "string"}}}
        return ([{"type": "function", "function": {"name": "read_workspace_file",
                 "description": "Read a file", "parameters": schema}}],
                {"read_workspace_file": (["fixture"], schema)})
    monkeypatch.setattr(tool_runtime, "available", available)
    def call(dispatch, name, args):
        if args["path"] == str(sibling):
            raise tool_runtime.DashboardToolError(
                "Tool read_workspace_file reported an error: workspace path is not visible")
        return {"structuredContent": {"path": args["path"], "content": "answer = 42"}}
    monkeypatch.setattr(tool_runtime, "call", call)

    async def upstream(request, path, payload, port, stream, model):
        messages = json.loads(payload)["messages"]
        current_user = next(m["content"] for m in reversed(messages) if m.get("role") == "user")
        if current_user.startswith("Stop using tools."):
            assert not json.loads(payload).get("tools")
            if "Inspect then fail" in current_user:
                return JSONResponse({"error": "temporary synthesis outage"}, status_code=502)
            return JSONResponse({"choices": [{"message": {"content":
                "The file contains answer = 42; no further files were inspected."}}]})
        if "User request:\nInspect then fail" in current_user:
            if not json.loads(payload).get("tools"):
                assert "completed tool work saved from the failed attempt" in current_user.lower()
                return JSONResponse({"choices": [{"message": {"content":
                    "From the saved read, example.py contains answer = 42."}}]})
            completed = sum(m.get("role") == "tool" and "Tool call failed" not in m.get("content", "")
                            for m in messages)
            path = f"example{min(completed, 2)}.py"
            return JSONResponse({"choices": [{"message": {"content": None, "tool_calls": [
                {"id": "repeat", "function": {"name": "read_workspace_file",
                 "arguments": json.dumps({"path": path})}}]}}]})
        if current_user.endswith("User request:\nRead another repo"):
            return JSONResponse({"choices": [{"message": {"content": None, "tool_calls": [
                {"id": "outside", "function": {"name": "read_workspace_file",
                 "arguments": json.dumps({"path": str(sibling)})}}]}}]})
        if current_user.endswith("User request:\nInspect twice"):
            if not json.loads(payload).get("tools"):
                return JSONResponse({"choices": [{"message": {"content":
                    "The file contains answer = 42; no further files were inspected."}}]})
            return JSONResponse({"choices": [{"message": {"content": None, "tool_calls": [
                {"id": "repeat", "function": {"name": "read_workspace_file",
                 "arguments": '{"path":"example.py"}'}}]}}]})
        assert current_user.endswith("User request:\nInspect example.py")
        assert f"Coding workspace: {workspace}" in current_user
        return JSONResponse({"choices": [{"message": {"content": "answer = 42"}}]})

    app = FastAPI()
    app.add_exception_handler(ManagerError,
        lambda request, exc: JSONResponse({"error": str(exc)}, status_code=exc.status))
    app.include_router(router(Manager(), Profiles(), upstream, Codex()))
    base = "/dashboard/api/chat/conversations"
    with TestClient(app) as client:
        assert [model["id"] for model in client.get("/dashboard/api/chat/options").json()["models"]][:1] == ["local-chat"]
        assert client.post(base, json={"model": "local-chat", "mode": "coding", "cwd": str(tmp_path)}).status_code == 400
        coding = client.post(base, json={"model": "local-chat", "mode": "coding", "cwd": str(workspace)}).json()
        assert (coding["model"], coding["mode"], coding["cwd"]) == ("local-chat", "coding", str(workspace))
        for unsafe in ("local", "full"):
            assert client.post(base + f"/{coding['id']}/local/access", json={"access": unsafe}).status_code == 403
        assert client.post(base + f"/{coding['id']}/local/access", json={"access": "workspace"}).status_code == 200
        assert client.get(base + f"/{coding['id']}/workspace/file", params={"path": "example.py"}).json()["content"] == "answer = 42\n"
        image = client.get(base + f"/{coding['id']}/workspace/image", params={"path": "preview.png"})
        assert image.status_code == 200 and image.headers["content-type"] == "image/png"
        assert image.content.startswith(b"\x89PNG")
        response = client.post(base + f"/{coding['id']}/turn", json={"model": "local-chat", "message": "Inspect example.py"})
        assert response.status_code == 200, response.text
        assert response.json()["conversation"]["messages"][-1]["content"] == "answer = 42"
        repeated = client.post(base + f"/{coding['id']}/turn", json={"model": "local-chat", "message": "Inspect twice"})
        assert repeated.status_code == 200, repeated.text
        finished = client.get(base + f"/{coding['id']}").json()
        assert "answer = 42" in finished["messages"][-1]["content"]
        assert [event["result"] for event in finished["messages"][-1]["activity"]] == [
            "completed", "repeated", "repeated", "repeated"]
        assert all(event["path"] == "example.py" for event in finished["messages"][-1]["activity"])
        assert '"content": "answer = 42"' in finished["messages"][-1]["activity"][0]["output"]
        failed_synthesis = client.post(base + f"/{coding['id']}/turn",
            json={"model": "local-chat", "message": "Inspect then fail"})
        assert failed_synthesis.status_code == 502
        assert len(client.get(base + f"/{coding['id']}").json()["last_turn"]["activity"]) == 6
        saved_retry = client.post(base + f"/{coding['id']}/turn",
            json={"model": "local-chat", "message": "Inspect then fail"})
        assert saved_retry.status_code == 200, saved_retry.text
        assert "saved read" in saved_retry.json()["conversation"]["messages"][-1]["content"]
        assert not saved_retry.json()["conversation"]["messages"][-1]["activity"]
        outside = client.post(base + f"/{coding['id']}/turn",
                              json={"model": "local-chat", "message": "Read another repo"})
        assert outside.status_code == 200, outside.text
        assert str(sibling) in outside.json()["conversation"]["messages"][-1]["content"]
        blocked_event = outside.json()["conversation"]["messages"][-1]["activity"][0]
        assert (blocked_event["name"], blocked_event["path"], blocked_event["result"]) == (
            "read_workspace_file", str(sibling), "blocked by workspace scope")
        assert blocked_event["elapsed_ms"] >= 0
    assert seen == [("gpu-rig/local-chat", frozenset({"rig_info", "local_agents", "workspace_read", "workspace_git"}), workspace)] * 5


def test_chat_api_uses_ready_manager_profile_and_saves_reply(tmp_path, monkeypatch):
    monkeypatch.setenv("CHAT_DATA_ROOT", str(tmp_path / "history"))
    from llm_gateway.dashboard import chat as chat_module
    async def extracted_files(files):
        if not files:
            return []
        assert files[0]["name"] == "paper.pdf"
        return [{"name": "paper.pdf", "type": "application/pdf", "method": "pdf_text",
                 "text": "The finding is 42.", "note": "Extracted PDF text; page images omitted."}]
    monkeypatch.setattr(chat_module, "_document_attachments", extracted_files)
    monkeypatch.setattr(chat_module, "selected_items", lambda ids, remote=False: ([{
        "name": "paper.pdf", "type": "application/pdf",
        "data_url": "data:application/pdf;base64,JVBERi0=", "transfer_id": ids[0]}] if ids else []))
    profile = {"id": "harness-gemma4-e4b-64k", "model": "gemma-test", "status": "active", "use": "chat", "good_for": ["chatbot"]}
    other = {"id": "gpt-oss-20b", "model": "other-test", "status": "active", "use": "chat", "good_for": ["chatbot"]}
    unmarked = {"id": "code-only", "model": "code-test", "status": "active", "use": "chat", "good_for": ["coding"]}
    class Profiles:
        shared = {}
        @property
        def chat_offers(self):
            return self.all()
        def all(self):
            return {profile["id"]: profile, other["id"]: other, unmarked["id"]: unmarked}
    class Manager:
        def __init__(self):
            self.loads = []
            self.busy = False
            self.ready = [profile["id"]]
            self.rig = self
        async def status(self):
            return {}
        async def unload_profile(self, pid):
            self.ready.remove(pid)
            return {"unloaded": pid}
        async def chat_availability(self, profile_id=None):
            if self.busy:
                return {"busy": True, "reason": "active rig job", "ready_profiles": [], "requested_ready": False}
            return {"busy": False, "reason": "", "ready_profiles": self.ready, "requested_ready": True}
        async def switch_chat(self, target, owner, reset_loaded=False):
            assert target == other['id'] and reset_loaded is True
            self.switched = (target, owner)
            return {'target': target}
        async def prepare_chat_profile(self, pid, spec=None, **kwargs):
            if self.busy:
                raise ManagerError(409, "rig busy: active rig job", rig_busy=True)
            assert pid == profile["id"] and spec is None
            self.loads.append(pid)
            return {"profile": pid, "state": "ready", "runtime_route": {
                "schema": "orchestration-runtime-route/1", "node_id": "local", "port": 11434},
                "context_length": 65536}
    manager = Manager()
    requests = []
    from llm_gateway.dashboard import tool_runtime
    tool_calls = []
    schema = {"type": "object", "properties": {"agent_type": {"type": "string"},
                                                 "task": {"type": "string"}},
              "required": ["agent_type", "task"]}
    def available(parent_route, allowed_servers=None):
        assert parent_route == "gpu-rig/" + profile["id"]
        if "local_agents" not in (allowed_servers or ()):
            return [], {}
        return ([{"type": "function", "function": {"name": "delegate_task",
                 "description": "Delegate", "parameters": schema}}],
                {"delegate_task": (["fixture"], schema)})
    def call(dispatch, name, arguments):
        assert name in dispatch
        tool_calls.append((name, arguments))
        if arguments.get("task") == "temporary failure":
            raise tool_runtime.DashboardToolError("temporary tool error")
        return {"structuredContent": {"answer": "42"}}
    monkeypatch.setattr(tool_runtime, "available", available)
    monkeypatch.setattr(tool_runtime, "call", call)
    def upstream(request):
        requests.append(json.loads(request.content))
        messages = requests[-1]["messages"]
        current_user = next((m["content"] for m in reversed(messages) if m.get("role") == "user"), "")
        if current_user.startswith("Stop using tools."):
            assert not requests[-1].get("tools")
            return httpx.Response(200, json={"choices": [{"message": {"content":
                "I completed the first check and stopped after repeated tool requests."}}]})
        if current_user == "Delegate recover tool error":
            count = sum(m["role"] == "tool" for m in messages)
            if messages[-1].get("role") == "tool" and '"answer": "42"' in messages[-1]["content"]:
                return httpx.Response(200, json={"choices": [{"message": {"content": "Recovered."}}]})
            task = "temporary failure" if count == 0 else "working retry"
            return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": None,
                "tool_calls": [{"id": f"recover-{count}", "type": "function", "function": {
                    "name": "delegate_task", "arguments": json.dumps({"agent_type": "coding", "task": task})}}]}}]})
        if current_user in ("Delegate 3 checks", "Delegate 8 checks", "Delegate forever"):
            if not requests[-1].get("tools"):
                return httpx.Response(200, json={"choices": [{"message": {"content":
                    "I completed the first check and stopped after repeated tool requests."}}]})
            if current_user == "Delegate 8 checks":
                count = sum(m["role"] == "tool" for m in messages)
                if count == 8:
                    return httpx.Response(200, json={"choices": [{"message": {"content": "Eight checks finished."}}]})
                return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": None,
                    "tool_calls": [{"id": f"call-{count}", "type": "function", "function": {
                        "name": "delegate_task", "arguments": json.dumps({"agent_type": "coding", "task": f"check {count}"})}}]}}]})
            if current_user == "Delegate forever" or sum(m["role"] == "tool" for m in messages) < 3:
                assert "tools" in requests[-1]
                count = sum(m["role"] == "tool" for m in messages)
                task = "7 times 6" if current_user == "Delegate forever" else f"check {count}"
                return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": None,
                    "tool_calls": [{"id": "call-next", "type": "function", "function": {
                        "name": "delegate_task", "arguments": json.dumps({"agent_type": "coding", "task": task})}}]}}]})
            return httpx.Response(200, json={"choices": [{"message": {"content": "Three checks finished."}}]})
        if requests[-1]["messages"][-1].get("content") == "Delegate this":
            return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": None,
                "tool_calls": [{"id": "call-1", "type": "function", "function": {
                    "name": "delegate_task", "arguments": '{"agent_type":"coding","task":"7 times 6"}'}}]}}]})
        if requests[-1]["messages"][-1].get("role") == "tool":
            return httpx.Response(200, json={"choices": [{"message": {"role": "assistant",
                "content": "The child answered 42."}}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": "Hello from the model."}}],
                                         "usage": {"prompt_tokens": 42, "completion_tokens": 9, "total_tokens": 51}})
    @asynccontextmanager
    async def lifespan(app):
        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            app.state.http = client
            yield
    app = FastAPI(lifespan=lifespan)
    app.add_exception_handler(ManagerError,
        lambda request, exc: JSONResponse({"error": str(exc)}, status_code=exc.status))
    async def forward(request, path, raw, port, stream, profile_id):
        assert path == "/v1/chat/completions"
        assert port == {"schema": "orchestration-runtime-route/1",
                        "node_id": "local", "port": 11434}
        assert profile_id == profile["id"]
        body = json.loads(raw)
        assert body["model"] == "gpu-rig/" + profile["id"]
        if stream:
            from fastapi.responses import StreamingResponse
            assert body["stream_options"] == {"include_usage": True}
            async def events():
                yield b'data: {"choices":[{"delta":{"content":"Streamed "}}]}\n\n'
                yield b'data: {"choices":[{"delta":{"content":"answer"},"finish_reason":"stop"}]}\n\n'
                yield b'data: {"choices":[],"usage":{"prompt_tokens":8,"completion_tokens":2,"total_tokens":10}}\n\n'
                yield b'data: [DONE]\n\n'
            return StreamingResponse(events(), media_type="text/event-stream")
        upstream_response = upstream(httpx.Request("POST", "http://rig/v1/chat/completions", content=raw))
        from fastapi.responses import Response
        return Response(upstream_response.content, status_code=upstream_response.status_code,
                        media_type="application/json")
    app.include_router(router(manager, Profiles(), forward))
    with TestClient(app) as client:
        opts = client.get("/dashboard/api/chat/options").json()
        assert opts["models"][0]["id"] == profile["id"]
        assert opts["models"][0]["native_inputs"] == ["text"]
        assert opts["models"][0]["converted_inputs"] == ["pdf", "text_file"]
        assert "image/png" in opts["codex_attachment_capabilities"]["native_inputs"]
        assert [model["id"] for model in opts["models"]][:2] == [profile["id"], other["id"]]
        c = client.post("/dashboard/api/chat/conversations", json={"model": profile["id"]}).json()
        test_chat = client.post("/dashboard/api/chat/conversations",
                                json={"model": profile["id"], "history": "tests"}).json()
        assert client.get("/dashboard/api/chat/conversations").json()["conversations"][0]["id"] == c["id"]
        assert [row["id"] for row in client.get("/dashboard/api/chat/conversations?history=tests").json()["conversations"]] == [test_chat["id"]]
        assert client.get(f"/dashboard/api/chat/conversations/{test_chat['id']}").json()["id"] == test_chat["id"]
        assert (tmp_path / "history" / "tests" / "conversations.sqlite3").is_file()
        assert client.post("/dashboard/api/chat/conversations",
                           json={"model": profile["id"], "history": "unknown"}).status_code == 400
        prepared = client.post(f"/dashboard/api/chat/conversations/{c['id']}/prepare", json={})
        assert prepared.status_code == 200
        assert prepared.json()["state"] == "ready"
        assert manager.loads == [profile["id"]]
        assert client.get(f"/dashboard/api/chat/conversations/{c['id']}").json()["messages"] == []
        out = client.post(f"/dashboard/api/chat/conversations/{c['id']}/turn",
                          json={"model": profile["id"], "message": "Hi"}).json()
        assert out["conversation"]["messages"][-1]["content"] == "Hello from the model."
        assert out["conversation"]["messages"][-1]["duration_ms"] >= 0
        assert out["conversation"]["last_turn"]["duration_ms"] >= 0
        assert out["conversation"]["context_length"] == 65536
        assert out["conversation"]["last_prompt_tokens"] == 42
        assert out["conversation"]["last_completion_tokens"] == 9
        assert out["conversation"]["last_total_tokens"] == 51
        assert client.get(f"/dashboard/api/chat/conversations/{c['id']}").json()["last_total_tokens"] == 51
        assert manager.loads == [profile["id"], profile["id"]]
        document = client.post(f"/dashboard/api/chat/conversations/{c['id']}/turn",
            json={"model": profile["id"], "message": "", "transfers": ["a" * 32]})
        assert document.status_code == 200, document.text
        uploaded = document.json()["conversation"]["messages"][-2]
        assert uploaded["content"] == "Please analyze the attached file."
        assert uploaded["attachments"][0]["note"] == "Extracted PDF text; page images omitted."
        assert "The finding is 42." in requests[-1]["messages"][-1]["content"]
        assert "page images omitted" in requests[-1]["messages"][-1]["content"]
        manager.busy = True
        assert client.get("/dashboard/api/chat/options").json()["rig_busy"] is True
        blocked = client.post(f"/dashboard/api/chat/conversations/{c['id']}/turn",
                              json={"model": profile["id"], "message": "blocked"})
        assert blocked.status_code == 409
        assert manager.loads == [profile["id"], profile["id"], profile["id"]]
        assert client.post(f"/dashboard/api/chat/conversations/{c['id']}/prepare", json={}).status_code == 409
        assert len(client.get(f"/dashboard/api/chat/conversations/{c['id']}").json()["messages"]) == 4
        manager.busy = False
        initial, user = requests[0]["messages"]
        assert initial["role"] == "system" and "Harness" in initial["content"]
        assert user == {"role": "user", "content": "Hi"}
        delegated = client.post(f"/dashboard/api/chat/conversations/{c['id']}/turn",
                                json={"model": profile["id"], "message": "Delegate this"}).json()
        assert delegated["conversation"]["messages"][-1]["content"] == "The child answered 42."
        delegated_event = delegated["conversation"]["messages"][-1]["activity"][0]
        assert (delegated_event["name"], delegated_event["result"]) == ("delegate_task", "completed")
        assert "42" in delegated_event["excerpt"]
        assert tool_calls == [("delegate_task", {"agent_type": "coding", "task": "7 times 6"})]
        multi = client.post(f"/dashboard/api/chat/conversations/{c['id']}/turn",
                            json={"model": profile["id"], "message": "Delegate 3 checks"})
        assert multi.status_code == 200, multi.text
        assert multi.json()["conversation"]["messages"][-1]["content"] == "Three checks finished."
        assert len(multi.json()["conversation"]["messages"][-1]["activity"]) == 3
        extended = client.post(f"/dashboard/api/chat/conversations/{c['id']}/turn",
                               json={"model": profile["id"], "message": "Delegate 8 checks"})
        assert extended.status_code == 200, extended.text
        assert extended.json()["conversation"]["messages"][-1]["content"] == "Eight checks finished."
        assert len(extended.json()["conversation"]["messages"][-1]["activity"]) == 8
        streamed_tools = client.post(f"/dashboard/api/chat/conversations/{c['id']}/turn",
            json={"model": profile["id"], "message": "Delegate 3 checks", "stream": True})
        assert streamed_tools.status_code == 200, streamed_tools.text
        assert streamed_tools.text.count('"type": "activity"') == 3
        assert '"output"' in streamed_tools.text
        assert '"type": "done"' in streamed_tools.text
        recovered = client.post(f"/dashboard/api/chat/conversations/{c['id']}/turn",
                                json={"model": profile["id"], "message": "Delegate recover tool error"})
        assert recovered.status_code == 200, recovered.text
        assert recovered.json()["conversation"]["messages"][-1]["content"] == "Recovered."
        assert [event["result"] for event in recovered.json()["conversation"]["messages"][-1]["activity"]] == [
            "failed", "completed"]
        assert any("temporary tool error" in (m.get("content") or "")
                   for request_body in requests for m in request_body["messages"])
        assert not any("Tool unavailable" in (m.get("content") or "")
                       for m in requests[-1]["messages"])
        limit = client.post(f"/dashboard/api/chat/conversations/{c['id']}/turn",
                            json={"model": profile["id"], "message": "Delegate forever"})
        assert limit.status_code == 200, limit.text
        finished = client.get(f"/dashboard/api/chat/conversations/{c['id']}").json()
        assert "first check" in finished["messages"][-1]["content"]
        assert [event["result"] for event in finished["messages"][-1]["activity"]] == [
            "completed", "repeated", "repeated", "repeated"]
        streamed = client.post(f"/dashboard/api/chat/conversations/{c['id']}/turn",
            json={"model": profile["id"], "message": "Answer briefly", "stream": True})
        assert streamed.status_code == 200, streamed.text
        assert json.loads(streamed.text.split("\n\n", 1)[0].removeprefix("data: "))["type"] == "accepted"
        assert '"type": "delta"' in streamed.text
        assert '"type": "done"' in streamed.text
        assert client.get(f"/dashboard/api/chat/conversations/{c['id']}").json()["messages"][-1]["content"] == "Streamed answer"
        image = {"name": "screen.png", "type": "image/png", "data_url": "data:image/png;base64,iVBORw0KGgo="}
        image_blocked = client.post(f"/dashboard/api/chat/conversations/{c['id']}/turn",
                                    json={"model": profile["id"], "message": "look", "images": [image]})
        assert image_blocked.status_code == 400
        assert client.post(f"/dashboard/api/chat/conversations/{c['id']}/turn",
                           json={"model": other["id"], "message": "Hi"}).status_code == 409
        switched = client.post(f"/dashboard/api/chat/conversations/{c['id']}/model",
                               json={"expected_model": profile["id"], "model": other["id"], "reset_loaded": True})
        assert switched.status_code == 200
        assert switched.json()["model"] == other["id"]
        assert switched.json()["last_total_tokens"] is None
        assert client.post(f"/dashboard/api/chat/conversations/{c['id']}/model",
                           json={"expected_model": profile["id"], "model": other["id"]}).status_code == 409
        assert client.get("/dashboard/api/chat/conversations").json()["conversations"][0]["id"] == c["id"]
        async def rig_down(profile_id=None):
            raise RigUnavailable(502, "rig offline")
        manager.chat_availability = rig_down
        assert client.get("/dashboard/api/chat/options").json()["rig_available"] is False
        assert client.get("/dashboard/api/chat/conversations").json()["conversations"][0]["id"] == c["id"]
        assert client.delete(f"/dashboard/api/chat/conversations/{c['id']}").status_code == 200
        test_turn = client.post(f"/dashboard/api/chat/conversations/{test_chat['id']}/turn",
                                json={"model": profile["id"], "message": "test history turn"})
        assert test_turn.status_code == 200
        assert test_turn.json()["conversation"]["messages"][-1]["content"] == "Hello from the model."
        assert client.get("/dashboard/api/chat/conversations").json()["conversations"] == []
        assert client.get("/dashboard/api/chat/conversations?history=tests").json()["conversations"][0]["id"] == test_chat["id"]


def test_lan_chat_routes_are_explicit():
    cid = "a" * 32
    assert _allowed("GET", "/dashboard/api/chat/options")
    assert _allowed("GET", "/dashboard/api/chat/providers")
    assert _allowed("POST", "/dashboard/api/chat/conversations")
    assert _allowed("GET", "/dashboard/api/transfers")
    assert _allowed("POST", "/dashboard/api/transfers")
    assert _allowed("GET", "/dashboard/api/transfers/" + "a" * 32)
    assert _allowed("DELETE", "/dashboard/api/transfers/" + "a" * 32)
    assert not _allowed("POST", "/dashboard/api/transfers/" + "a" * 32)
    assert not _allowed("GET", "/dashboard/api/transfers/not-an-id")
    assert _allowed("POST", f"/dashboard/api/chat/conversations/{cid}/turn")
    assert _allowed("POST", f"/dashboard/api/chat/conversations/{cid}/model")
    assert _allowed("POST", "/dashboard/api/chat/loaded-model/reset")
    assert _allowed("POST", "/dashboard/api/chat/loaded-model/unload")
    assert _allowed("POST", f"/dashboard/api/chat/conversations/{cid}/prepare")
    assert _allowed("POST", f"/dashboard/api/chat/conversations/{cid}/park")
    assert _allowed("DELETE", f"/dashboard/api/chat/conversations/{cid}")
    assert _allowed("GET", "/dashboard/api/chat/codex/account")
    assert _allowed("GET", "/v1/manager/local-agent-capabilities")
    assert _allowed("POST", "/v1/manager/agent-routes/release")
    assert _allowed("POST", "/dashboard/api/chat/codex/login")
    assert _allowed("POST", "/dashboard/api/chat/codex/logout")
    assert _allowed("GET", f"/dashboard/api/chat/conversations/{cid}/agent")
    assert _allowed("POST", f"/dashboard/api/chat/conversations/{cid}/agent/approval")
    assert _allowed("POST", f"/dashboard/api/chat/conversations/{cid}/agent/command")
    assert _allowed("POST", f"/dashboard/api/chat/conversations/{cid}/agent/steer")
    assert _allowed("POST", f"/dashboard/api/chat/conversations/{cid}/agent/interrupt")
    assert _allowed("GET", f"/dashboard/api/chat/conversations/{cid}/workspace/tree")
    assert _allowed("GET", f"/dashboard/api/chat/conversations/{cid}/workspace/file")
    assert _allowed("GET", f"/dashboard/api/chat/conversations/{cid}/workspace/image")
    assert _allowed("GET", f"/dashboard/api/chat/conversations/{cid}/workspace/search")
    assert _allowed("POST", f"/dashboard/api/chat/conversations/{cid}/workspace/file")
    assert not _allowed("POST", f"/dashboard/api/chat/conversations/{cid}/workspace/tree")
    assert not _allowed("GET", "/v1/chat/completions")
    assert not _allowed("POST", "/dashboard/api/chat/admin")


def test_codex_chat_uses_account_workspace_and_separate_threads(tmp_path, monkeypatch):
    monkeypatch.setenv("CHAT_DATA_ROOT", str(tmp_path / "history"))
    workspace = tmp_path / "repo"
    workspace.mkdir()
    (workspace / ".git").mkdir()
    (workspace / "example.py").write_text("answer = 42\n", newline="\n")
    from llm_gateway.dashboard import chat as chat_module
    document_bytes = b"beginning only\n" + b"full report evidence\n" * 1000
    document = {"name": "report.md", "type": "text/markdown",
                "data_url": "data:text/markdown;base64," + base64.b64encode(document_bytes).decode(),
                "transfer_id": "d" * 32}
    async def extracted_files(files):
        if not files:
            return []
        return [{"name": files[0]["name"], "type": "text/markdown", "method": "plain_text",
                 "text": "beginning only", "source_chars": 20000, "truncated": True,
                 "note": "Read as UTF-8 text. Content was truncated to 10,000 characters."}]
    monkeypatch.setattr(chat_module, "_document_attachments", extracted_files)
    monkeypatch.setattr(chat_module, "selected_items", lambda ids, remote=False: [document] if ids else [])

    class Codex:
        def __init__(self):
            self.workspaces = [workspace]
            self.calls = []
            self.images = []
            self.deleted = []
            self.steers = []
            self.interrupts = []
            self.gate = threading.Event()
            self.gate.set()
        def workspace(self, value):
            if value != str(workspace):
                raise ValueError("unknown workspace")
            return workspace
        def research_workspace(self):
            return tmp_path / "research"
        async def account(self):
            return {"connected": True, "email": "operator@example.test", "plan": "plus"}
        async def start_login(self):
            return {"verification_url": "https://auth.openai.com/codex/device", "user_code": "TEST-1234"}
        async def logout(self):
            return None
        async def turn(self, thread_id, prompt, cwd, on_thread, images=None, model=None,
                       effort=None, reviewer=None, mode="coding", access="local",
                       conversation_id=None):
            tid = thread_id or f"thread-{len(self.calls) + 1}"
            await on_thread(tid)
            await asyncio.to_thread(self.gate.wait)
            self.calls.append((tid, prompt, cwd, mode))
            self.images.append(images or [])
            return tid, "Codex answer: " + prompt
        def status(self, thread_id):
            return {"events": [], "approvals": []}
        async def steer(self, thread_id, prompt):
            self.steers.append((thread_id, prompt))
            return "active-turn"
        async def interrupt(self, thread_id):
            self.interrupts.append(thread_id)
            return "active-turn"
        async def decide(self, thread_id, request_id, decision):
            return None
        async def delete_thread(self, thread_id):
            self.deleted.append(thread_id)
        async def compact(self, thread_id):
            self.compacted = thread_id
        async def models(self):
            return [{"model": "test-codex", "displayName": "Test Codex"}]

    class Profiles:
        shared = {}
        @property
        def chat_offers(self):
            return self.all()
        def all(self):
            return {}
    class Manager:
        async def chat_availability(self):
            return {"busy": False, "reason": "", "ready_profiles": []}
    cloud = Codex()
    app = FastAPI()
    app.add_exception_handler(ManagerError,
        lambda request, exc: JSONResponse({"error": str(exc)}, status_code=exc.status))
    app.include_router(router(None, Profiles(), None, cloud))
    with TestClient(app) as client:
        assert client.get("/dashboard/api/chat/codex/account").json()["connected"]
        research = client.post("/dashboard/api/chat/conversations", json={"model": "Codex"}).json()
        assert research["mode"] == "chat"
        assert research["cwd"] == str(tmp_path / "research")
        assert client.get(f"/dashboard/api/chat/conversations/{research['id']}/workspace/tree").status_code == 400
        first = client.post("/dashboard/api/chat/conversations",
                            json={"model": "Codex", "cwd": str(workspace), "mode": "coding"}).json()
        second = client.post("/dashboard/api/chat/conversations",
                             json={"model": "Codex", "cwd": str(workspace), "mode": "coding"}).json()
        assert first["provider"] == second["provider"] == "codex"
        assert first["mode"] == second["mode"] == "coding"
        base = f"/dashboard/api/chat/conversations/{first['id']}/workspace"
        assert client.get(base + "/tree").json()["entries"][0]["name"] == "example.py"
        opened = client.get(base + "/file", params={"path": "example.py"}).json()
        assert opened["content"] == "answer = 42\n"
        assert client.get(base + "/search", params={"q": "answer"}).json()["matches"][0]["line"] == 1
        assert client.post(base + "/file", json={"path": "example.py", "content": "answer = 43\n",
                                                 "expected_sha256": opened["sha256"]}).status_code == 200
        assert client.post(base + "/file", json={"path": "example.py", "content": "stale",
                                                 "expected_sha256": opened["sha256"]}).status_code == 409
        image = {"name": "screen.png", "type": "image/png", "data_url": "data:image/png;base64,iVBORw0KGgo="}
        for index, (cid, message) in enumerate(((first["id"], "first"), (second["id"], "second"),
                                                (first["id"], "follow up"))):
            if index == 0:
                cloud.gate.clear()
            response = client.post(f"/dashboard/api/chat/conversations/{cid}/turn",
                                   json={"model": "Codex", "message": message,
                                         "images": [image] if index == 0 else [],
                                         "transfers": [document["transfer_id"]] if index == 0 else []})
            assert response.status_code == 200
            assert response.json()["turn_id"]
            if index == 0:
                try:
                    assert client.get(f"/dashboard/api/chat/conversations/{cid}").json()["last_turn"]["state"] == "running"
                    assert client.post(f"/dashboard/api/chat/conversations/{cid}/turn",
                                       json={"model": "Codex", "message": "duplicate"}).status_code == 409
                    steered = client.post(f"/dashboard/api/chat/conversations/{cid}/agent/steer",
                                          json={"message": "Focus on the dashboard UI"})
                    assert steered.status_code == 200
                    assert steered.json()["accepted"]
                    settings = client.post(f"/dashboard/api/chat/conversations/{cid}/codex/settings",
                                           json={"model": "test-codex", "effort": None,
                                                 "reviewer": "user", "access": "local"})
                    assert settings.status_code == 200
                    narrow = f"/dashboard/api/chat/conversations/{cid}/codex/model-effort"
                    for field, value in (("access", "workspace"), ("reviewer", "auto_review"), ("model", "unknown")):
                        assert client.post(narrow, json={"model": "test-codex", "effort": None,
                                                         field: value}).status_code == 400
                    saved = client.post(narrow, json={"model": None, "effort": None})
                    assert saved.status_code == 200
                    assert saved.json()["codex_model"] is None
                    assert saved.json()["codex_access"] == "local" and saved.json()["codex_reviewer"] == "user"
                    stopped = client.post(f"/dashboard/api/chat/conversations/{cid}/agent/interrupt", json={})
                    assert stopped.status_code == 200
                finally:
                    cloud.gate.set()
            deadline = time.monotonic() + 3
            while client.get(f"/dashboard/api/chat/conversations/{cid}").json()["last_turn"]["state"] == "running":
                assert time.monotonic() < deadline
                time.sleep(.01)
        assert [call[0] for call in cloud.calls] == ["thread-1", "thread-2", "thread-1"]
        assert all(call[3] == "coding" for call in cloud.calls)
        long_prompt = "Research this " + "x" * 12825 + " end of plan"
        response = client.post(f"/dashboard/api/chat/conversations/{research['id']}/turn",
                               json={"model": "Codex", "message": long_prompt})
        assert response.status_code == 200
        deadline = time.monotonic() + 3
        while client.get(f"/dashboard/api/chat/conversations/{research['id']}").json()["last_turn"]["state"] == "running":
            assert time.monotonic() < deadline
            time.sleep(.01)
        assert cloud.calls[-1][3] == "chat"
        assert long_prompt in cloud.calls[-1][1]
        oversized = client.post(f"/dashboard/api/chat/conversations/{research['id']}/turn",
                                json={"model": "Codex", "message": "x" * (chat_module.MAX_MESSAGE + 1)})
        assert oversized.status_code == 400
        assert cloud.images[0] == [image]
        first_saved = client.get(f"/dashboard/api/chat/conversations/{first['id']}").json()
        stored = Path(first_saved["messages"][0]["attachments"][1]["path"])
        assert stored.read_bytes() == document_bytes
        assert stored.is_relative_to(workspace / ".git" / "llm-gateway-attachments" / first["id"])
        assert str(stored) in cloud.calls[0][1]
        assert "Read it in bounded sections" in cloud.calls[0][1]
        assert cloud.steers == [("thread-1", "Focus on the dashboard UI")]
        assert cloud.interrupts == ["thread-1"]
        assert client.get(f"/dashboard/api/chat/conversations/{first['id']}").json()["messages"][1]["content"] == "Focus on the dashboard UI"
        assert client.get(f"/dashboard/api/chat/conversations/{first['id']}").json()["messages"][0]["attachments"][0] == image
        assert "attachments" not in client.get(f"/dashboard/api/chat/conversations/{first['id']}/agent").json()["turn"]
        assert client.get(f"/dashboard/api/chat/conversations/{first['id']}").json()["thread_id"] == "thread-1"
        assert client.post(f"/dashboard/api/chat/conversations/{first['id']}/prepare", json={}).status_code == 400
        assert client.post(f"/dashboard/api/chat/conversations/{first['id']}/agent/command",
                           json={"command": "compact"}).status_code == 200
        assert cloud.compacted == "thread-1"
        cloud.compaction_listener("thread-1", "2026-11-22T12:00:00.000+00:00")
        compacted = client.get(f"/dashboard/api/chat/conversations/{first['id']}").json()
        assert compacted["events"][-1]["type"] == "compacted"
        assert compacted["events"][-1]["created_at"].endswith("+00:00")
        models = client.post(f"/dashboard/api/chat/conversations/{first['id']}/agent/command",
                             json={"command": "model"}).json()
        assert "test-codex" in models["message"]
        assert client.post(f"/dashboard/api/chat/conversations/{first['id']}/agent/command",
                           json={"command": "model", "value": "test-codex"}).status_code == 200
        assert client.get(f"/dashboard/api/chat/conversations/{first['id']}").json()["codex_model"] == "test-codex"
        assert client.post(f"/dashboard/api/chat/conversations/{first['id']}/agent/command",
                           json={"command": "delete"}).status_code == 400
        assert client.delete(f"/dashboard/api/chat/conversations/{second['id']}").status_code == 200
        assert cloud.deleted == ["thread-2"]
        assert client.delete(f"/dashboard/api/chat/conversations/{first['id']}").status_code == 200
        assert cloud.deleted == ["thread-2", "thread-1"]
        assert not stored.exists()


def test_completed_prompt_keeps_start_time_across_compaction_and_steer(tmp_path, monkeypatch):
    from llm_gateway.dashboard import chat
    store = ChatStore(tmp_path / "chat")
    cid = store.create("Codex", mode="coding")["id"]
    monkeypatch.setattr(chat, "_now", lambda: "2026-11-24T12:00:00.100+00:00")
    turn_id = store.begin_turn(cid, 0, "Codex", "Original request")
    monkeypatch.setattr(chat, "_now", lambda: "2026-11-24T12:00:01.200+00:00")
    store.add_conversation_event(cid, "compacted")
    with store._db() as db:
        db.execute("UPDATE turns SET steers=? WHERE id=?", (json.dumps([
            {"content": "Correction", "created_at": "2026-11-24T12:00:02.300+00:00"}
        ]), turn_id))
    monkeypatch.setattr(chat, "_now", lambda: "2026-11-24T12:00:03.400+00:00")
    saved = store.append_exchange(cid, 0, "Codex", "Original request", "Done", turn_id=turn_id)
    prompt, steer, answer = saved["messages"]
    assert prompt["created_at"] < saved["events"][0]["created_at"] < steer["created_at"] < answer["created_at"]
    assert prompt["created_at"] == "2026-11-24T12:00:00.100+00:00"

    # Simulate a pre-fix exchange without rewriting the user's saved database.
    with store._db() as db:
        db.execute("UPDATE messages SET created_at=? WHERE id=?", (answer["created_at"], prompt["id"]))
    reopened = ChatStore(tmp_path / "chat").get(cid)
    assert reopened["messages"][0]["created_at"] == prompt["created_at"]
    assert reopened["messages"][1]["created_at"] == steer["created_at"]
    with store._db() as db:
        assert db.execute("SELECT created_at FROM messages WHERE id=?", (prompt["id"],)).fetchone()[0] == answer["created_at"]


def test_legacy_prompt_without_matching_turn_keeps_recorded_time(tmp_path):
    store = ChatStore(tmp_path / "chat")
    cid = store.create("Codex")["id"]
    saved = store.append_exchange(cid, 0, "Codex", "Unlinked request", "Answer")
    assert saved["messages"][0]["created_at"] == saved["messages"][1]["created_at"]


def test_shared_binding_checks_conversation_identity_without_local_model_policy(tmp_path):
    store = ChatStore(tmp_path / 'history')
    cid = store.create('owner-approved-model', 'local', str(tmp_path))['id']
    store.bind_shared(cid, 'owner-chat', 'instance-one', 'owner-approved-model')
    assert store.get(cid)['shared_chat_id'] == 'owner-chat'
    store.switch_model(cid, 'owner-approved-model', 'another-owner-model')
    try:
        store.bind_shared(cid, 'old-chat', 'instance-one', 'owner-approved-model')
    except ManagerError as error:
        assert error.status == 409
    else:
        raise AssertionError('stale conversation binding accepted')


def test_local_coding_dropdown_uses_optional_harness(tmp_path, monkeypatch):
    monkeypatch.setenv('CHAT_DATA_ROOT', str(tmp_path / 'history'))
    monkeypatch.setenv('GATEWAY_LOCAL_CODING_ENGINE', 'harness')
    monkeypatch.setenv('HARNESS_SERVICE_URL', 'http://harness.local')
    monkeypatch.setenv('HARNESS_SERVICE_TOKEN', 'test-token')
    workspace = tmp_path / 'repo'
    workspace.mkdir()
    class Profiles:
        shared = {}
        chat_offers = {'local-chat': {'model': 'local-test', 'status': 'active',
                                     'use': 'chat', 'good_for': ['chatbot']}}
    class Manager:
        async def prepare_chat_profile(self, model, spec=None, **kwargs):
            assert model == 'local-chat'
            return {'state': 'ready', 'runtime_route': {
                'schema': 'orchestration-runtime-route/1', 'node_id': 'local', 'port': 11434},
                'context_length': 8192}
    class Codex:
        def __init__(self):
            self.workspaces = [workspace]
        def workspace(self, value):
            if value != str(workspace):
                raise ValueError('unknown workspace')
            return workspace
        def research_workspace(self, value=None):
            return workspace
    from llm_gateway import harness_client
    requests = []
    async def fake_request(self, method, path, body=None, **kwargs):
        requests.append((method, path, body))
        if len(requests) == 1:
            return 503, {'schema': 'harness-control/1', 'message': 'temporary outage'}
        return 200, {'schema': 'harness-control/1', 'run_id': 'run-1',
                     'state': 'succeeded', 'receipt': {'answer': 'Harness answer'}}
    monkeypatch.setattr(harness_client.HarnessClient, 'request', fake_request)
    async def forbidden_upstream(*args):
        raise AssertionError('Gateway local loop must not run when Harness is selected')
    app = FastAPI()
    app.add_exception_handler(ManagerError,
        lambda request, exc: JSONResponse({'error': str(exc)}, status_code=exc.status))
    app.include_router(router(Manager(), Profiles(), forbidden_upstream, Codex()))
    base = '/dashboard/api/chat/conversations'
    with TestClient(app) as client:
        coding = client.post(base, json={'model': 'local-chat', 'mode': 'coding',
                                          'cwd': str(workspace)}).json()
        first = client.post(base + f"/{coding['id']}/turn",
                            json={'model': 'local-chat', 'message': 'Edit the file'})
        assert first.status_code == 503
        response = client.post(base + f"/{coding['id']}/turn",
                               json={'model': 'local-chat', 'message': 'Edit the file'})
        followup = client.post(base + f"/{coding['id']}/turn",
                               json={'model': 'local-chat', 'message': 'Review your edit'})
    assert response.status_code == 200, response.text
    assert followup.status_code == 200, followup.text
    assert requests[2][2]['parent_run_id'] == 'run-1'
    assert 'Previous conversation context:' not in requests[2][2]['prompt']
    assert response.json()['answer'] == 'Harness answer'
    assert response.json()['conversation']['messages'][-1]['content'] == 'Harness answer'
    assert requests[0][2]['request_id'] == requests[1][2]['request_id']
    task = requests[1][2]
    assert (task['route'], task['expected_model'], task['workspace_root'],
            task['tool_profile']) == ('gpu-rig/local-chat', 'local-test',
                                      str(workspace), 'workspace_read')


def test_local_conversation_checkpoint_persists_and_replays_same_for_chat_and_coding(tmp_path):
    store = ChatStore(tmp_path / "chat")
    chat = store.create("local-model", mode="chat")
    coding = store.create("local-model", mode="coding")
    for conversation in (chat, coding):
        cid = conversation["id"]
        store.append_exchange(cid, 0, "local-model", "Owner was Mara.", "Noted.")
        store.append_exchange(cid, 2, "local-model", "Correction: owner Nila.", "Nila is current.")
        messages = store.get(cid)["messages"]
        assert context_checkpoint_cut(messages, 4096, incoming_text="next") is None
        store.save_context_checkpoint(cid, messages[1]["id"], "local-model",
                                      "Owner was Mara; later corrected to Nila.", {"prompt_tokens": 80})
        checkpoint = store.context_checkpoint(cid)
        assert store.get(cid)['events'][-1]['type'] == 'compacted'
        view = active_context(messages, checkpoint)
        assert view[0]["content"].endswith("Nila.")
        assert [row["content"] for row in view[1:]] == [
            "Correction: owner Nila.", "Nila is current."]
        reopened = ChatStore(tmp_path / "chat")
        assert reopened.context_checkpoint(cid)["through_message_id"] == messages[1]["id"]


def test_local_context_cut_keeps_recent_complete_exchange():
    messages = [
        {"id": index + 1, "role": "user" if index % 2 == 0 else "assistant",
         "content": f"turn-{index} " + "x" * 800}
        for index in range(12)]
    cut = context_checkpoint_cut(messages, 4096, incoming_text="next")
    assert cut is not None and cut % 2 == 0
    assert messages[cut - 1]["role"] == "assistant"
    assert messages[-1] in messages[cut:]


def test_local_chat_turn_compacts_durable_history_before_inference(tmp_path, monkeypatch):
    from fastapi.responses import Response
    monkeypatch.setenv("CHAT_DATA_ROOT", str(tmp_path / "chat"))
    class Profiles:
        shared = {}
        chat_offers = {"local-chat": {"model": "local-test", "status": "active",
                                      "use": "chat", "good_for": ["chatbot"]}}
    class Manager:
        async def prepare_chat_profile(self, model, **kwargs):
            assert model == "local-chat"
            return {"state": "ready", "runtime_route": {
                "schema": "orchestration-runtime-route/1", "node_id": "local", "port": 11434},
                "context_length": 4096}
    requests = []
    async def forward(request, path, raw, port, stream, profile_id):
        body = json.loads(raw)
        requests.append(body)
        if body["messages"][0].get("role") == "system":
            packet = {"choices": [{"finish_reason": "stop", "message": {
                "content": "Current owner is Nila; Mara is obsolete."}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 12}}
        else:
            packet = {"choices": [{"finish_reason": "stop", "message": {
                "content": "Nila."}}]}
        return Response(json.dumps(packet), media_type="application/json")
    app = FastAPI()
    app.add_exception_handler(ManagerError,
        lambda request, exc: JSONResponse({"error": str(exc)}, status_code=exc.status))
    app.include_router(router(Manager(), Profiles(), forward))
    with TestClient(app) as client:
        created = client.post("/dashboard/api/chat/conversations",
                              json={"model": "local-chat", "mode": "chat"}).json()
        cid = created["id"]
        store = ChatStore(tmp_path / "chat")
        for index in range(8):
            prompt = ("Owner was Mara." if index == 0 else
                      "Correction: owner Nila." if index == 1 else
                      f"Routine note {index}: " + "x" * 1500)
            store.append_exchange(cid, index * 2, "local-chat", prompt, "ACK")
        response = client.post(f"/dashboard/api/chat/conversations/{cid}/turn",
                               json={"model": "local-chat", "message": "Who is the current owner?"})
        assert response.status_code == 200, response.text
        assert len(requests) == 2
        assert requests[0]["messages"][0]["role"] == "system"
        assert any("Nila" in row["content"] for row in requests[1]["messages"])
        checkpoint = store.context_checkpoint(cid)
        assert checkpoint and checkpoint["summary"].startswith("Current owner")
        assert store.get(cid)["events"][-1]["type"] == "compacted"


def test_shared_chat_compacts_in_its_own_slot_and_recovers_pending_reset(tmp_path, monkeypatch):
    from fastapi.responses import Response
    monkeypatch.setenv("CHAT_DATA_ROOT", str(tmp_path / "chat"))
    class Profiles:
        shared = {"shared-35b": {"model": "local-shared", "prefix": "shared-35b-"}}
        chat_offers = {"shared-35b": {"model": "local-shared", "status": "active",
                                      "use": "chat", "good_for": ["chatbot"]}}
    class Manager:
        def __init__(self):
            self.used = 6500
            self.resets = []
        async def prepare_chat_profile(self, model, **kwargs):
            assert kwargs["context_tokens"] == 16384
            return {"state": "ready", "route": "shared-35b-main",
                    "chat_id": "main", "instance_id": "instance-1",
                    "context_length": 8192, "used_tokens": self.used}
        async def compact_chat(self, cid, instance, chat, expected_used_tokens=None):
            assert instance == "instance-1" and chat == "main"
            assert expected_used_tokens == self.used
            self.resets.append(self.used)
            self.used = 0
            return {"chat_id": chat, "used_tokens": 0}
    manager = Manager()
    requests = []
    fail_summary = [False]
    async def shared(route, body):
        assert route == "shared-35b-main"
        requests.append(body)
        if "Summarize this chat" in body["messages"][-1]["content"]:
            manager.used += 250
            packet = {"choices": [{"finish_reason": "length" if fail_summary[0] else "stop",
                                    "message": {"content": "Current owner is Nila; Mara is obsolete."}}],
                      "usage": {"total_tokens": 250}}
        else:
            manager.used += 100
            packet = {"choices": [{"finish_reason": "stop",
                                    "message": {"content": "Nila."}}],
                      "usage": {"total_tokens": 100}}
        return Response(json.dumps(packet), media_type="application/json")
    async def forbidden(*args):
        raise AssertionError("shared model must not use ordinary inference")
    app = FastAPI()
    app.add_exception_handler(ManagerError,
        lambda request, exc: JSONResponse({"error": str(exc)}, status_code=exc.status))
    app.include_router(router(manager, Profiles(), forbidden, shared_inference=shared))
    base = "/dashboard/api/chat/conversations"
    with TestClient(app) as client:
        created = client.post(base, json={"model": "shared-35b", "mode": "chat"}).json()
        cid = created["id"]
        store = ChatStore(tmp_path / "chat")
        for index in range(8):
            prompt = ("Owner was Mara." if index == 0 else
                      "Correction: owner Nila." if index == 1 else
                      f"Routine note {index}: " + "x" * 300)
            store.append_exchange(cid, index * 2, "shared-35b", prompt, "ACK")
        response = client.post(base + f"/{cid}/turn",
                               json={"model": "shared-35b", "message": "Who is the owner?"})
        assert response.status_code == 200, response.text
        assert manager.resets == [6750]
        checkpoint = store.context_checkpoint(cid)
        assert checkpoint and "Nila" in checkpoint["summary"]
        assert not store.shared_handoff_pending(cid)
        assert "Saved conversation handoff" in requests[1]["messages"][-1]["content"]
        assert "Nila" in requests[1]["messages"][-1]["content"]
        manager.used = 6500
        store.mark_shared_handoff_pending(cid)
        recovery = client.post(base + f"/{cid}/turn",
                               json={"model": "shared-35b", "message": "Continue"})
        assert recovery.status_code == 200, recovery.text
        assert manager.resets == [6750, 6500]
        assert not store.shared_handoff_pending(cid)
        manager.used = 6500
        fail_summary[0] = True
        incomplete = client.post(base + f"/{cid}/turn",
                                 json={"model": "shared-35b", "message": "Continue"})
        assert incomplete.status_code == 502
        assert store.shared_handoff_pending(cid)
        fail_summary[0] = False
        retry = client.post(base + f"/{cid}/turn",
                            json={"model": "shared-35b", "message": "Continue"})
        assert retry.status_code == 200, retry.text
        assert manager.resets == [6750, 6500, 6750]
        assert not store.shared_handoff_pending(cid)


def test_mobile_delta_appends_across_clients_without_reloading_history(tmp_path, monkeypatch):
    monkeypatch.setenv('CHAT_DATA_ROOT', str(tmp_path / 'chat'))
    store = ChatStore(tmp_path / 'chat')
    cid = store.create('Codex', 'codex')['id']
    store.append_exchange(cid, 0, 'Codex', 'first', 'first answer')
    app = FastAPI()
    app.add_exception_handler(ManagerError,
        lambda request, exc: JSONResponse({'error': str(exc)}, status_code=exc.status))
    app.include_router(router(None, None, None))
    base = f'/dashboard/api/chat/conversations/{cid}'
    with TestClient(app) as phone, TestClient(app) as desktop:
        initial = phone.get(base).json()
        assert len(initial['messages']) == 2
        cursor = {'after_message_id': initial['messages'][-1]['id'],
                  'after_event_id': 0, 'history_token': initial['_history_token'],
                  'turn_token': initial['_turn_token']}
        idle = phone.get(base + '/delta', params=cursor)
        assert idle.status_code == 200
        assert idle.json()['messages'] == []
        assert idle.json()['historical_turns'] == []
        assert idle.json()['last_turn'] is None
        store.append_exchange(cid, 2, 'Codex', 'second', 'second answer')
        desktop_view = desktop.get(base).json()
        update = phone.get(base + '/delta', params=cursor).json()
        assert [row['content'] for row in update['messages']] == ['second', 'second answer']
        assert initial['messages'] + update['messages'] == desktop_view['messages']
        assert update['_turn_token'] == desktop_view['_turn_token']
        cursor['after_message_id'] = update['messages'][-1]['id']
        cursor['turn_token'] = update['_turn_token']
        assert phone.get(base + '/delta', params=cursor).json()['messages'] == []
        assert phone.get(base + '/delta', params={'after_message_id': -1}).status_code == 400


def test_unchanged_turn_progress_does_not_invalidate_mobile_delta(tmp_path):
    store = ChatStore(tmp_path / 'chat')
    cid = store.create('Codex', 'codex')['id']
    pending = store.begin_turn(cid, 0, 'Codex', 'inspect')
    activity = [{'type': 'tool', 'name': 'read_workspace_file'}]
    store.set_turn_progress(pending, activity)
    first = store.get(cid)['last_turn']['updated_at']
    store.set_turn_progress(pending, activity)
    assert store.get(cid)['last_turn']['updated_at'] == first
    time.sleep(0.005)
    store.set_turn_progress(pending, activity + [{'type': 'tool', 'name': 'search_files'}])
    assert store.get(cid)['last_turn']['updated_at'] != first


def test_codex_status_reports_subscription_windows_without_account_details(monkeypatch, tmp_path):
    from llm_gateway.dashboard.codex_bridge import CodexBridge

    monkeypatch.setenv("CHAT_DATA_ROOT", str(tmp_path / "chat"))
    bridge = CodexBridge()
    calls = []

    async def call(method, params):
        calls.append(method)
        if method == "account/read":
            return {"account": {"type": "chatgpt", "email": "owner@example.test"}}
        assert method == "account/rateLimits/read"
        return {"rateLimits": {
            "primary": {"usedPercent": 23, "windowDurationMins": 300, "resetsAt": 1797314400},
            "secondary": {"usedPercent": 41.5, "windowDurationMins": 10080, "resetsAt": 1797919200},
            "credits": {"balance": "12"},
        }}

    bridge._call = call
    app = FastAPI()
    app.include_router(router(None, None, None, codex=bridge))
    with TestClient(app) as client:
        status = client.get("/dashboard/api/chat/codex/status")
        assert status.json() == {"state": "available", "windows": [
            {"name": "primary", "used_percent": 23, "window_minutes": 300, "resets_at": 1797314400},
            {"name": "secondary", "used_percent": 41.5, "window_minutes": 10080, "resets_at": 1797919200},
        ]}
        assert client.get("/dashboard/api/chat/codex/status").json() == status.json()
    assert calls == ["account/read", "account/rateLimits/read"]


def test_compact_chat_images_are_scoped_and_full_transcript_is_unchanged(tmp_path, monkeypatch):
    monkeypatch.setenv("CHAT_DATA_ROOT", str(tmp_path / "chat"))
    store = ChatStore(tmp_path / "chat")
    cid = store.create("Codex", "codex")["id"]
    other = store.create("Codex", "codex")["id"]
    import io
    from PIL import Image
    source = io.BytesIO()
    Image.new("RGB", (1200, 600), "green").save(source, format="PNG")
    payload = source.getvalue()
    image = {"name": "map.png", "type": "image/png",
             "data_url": "data:image/png;base64," + base64.b64encode(payload).decode()}
    turn = store.begin_turn(cid, 0, "Codex", "inspect", [image])
    app = FastAPI()
    app.add_exception_handler(ManagerError,
        lambda request, exc: JSONResponse({"error": str(exc)}, status_code=exc.status))
    app.include_router(router(None, None, None))
    base = "/dashboard/api/chat/conversations/"
    with TestClient(app) as client:
        active = client.get(base + cid + "?recent=true&compact_images=true").json()
        ref = active["last_turn"]["attachments"][0]["image_ref"]
        assert client.get(base + cid, params={"image": ref}).content == payload
        store.append_exchange(cid, 0, "Codex", "inspect", "done", turn_id=turn, attachments=[image])
        full = client.get(base + cid).json()
        assert full["messages"][0]["attachments"] == [image]
        for suffix in ("?recent=true&compact_images=true", "/delta?compact_images=true"):
            result = client.get(base + cid + suffix)
            assert b"data:image" not in result.content
            compact = result.json()
            assert compact["_turn_token"] == full["_turn_token"]
            ref = compact["messages"][0]["attachments"][0]["image_ref"]
            response = client.get(base + cid, params={"image": ref})
            assert response.headers["content-type"] == "image/png"
            assert response.content == payload
            thumb = client.get(base + cid, params={"image": ref, "preview": True})
            assert thumb.headers["content-type"] == "image/webp"
            assert Image.open(io.BytesIO(thumb.content)).size == (440, 220)
            assert client.get(base + other, params={"image": ref, "preview": True}).status_code == 404
            assert client.get(base + other, params={"image": ref}).status_code == 404
            assert client.get(base + cid, params={"image": "../file"}).status_code == 404
        assert client.get(base + cid).json() == full


def test_sidebar_and_recent_transcript_leave_full_history_intact(tmp_path, monkeypatch):
    monkeypatch.setenv("CHAT_DATA_ROOT", str(tmp_path / "chat"))
    store = ChatStore(tmp_path / "chat")
    cid = store.create("Codex", "codex")["id"]
    for n in range(11):
        store.append_exchange(cid, 2*n, "Codex", f"request {n}", f"answer {n}",
                              attachments=[{"name": "old", "data_url": "x"*50000}] if not n else [])
    app = FastAPI()
    app.include_router(router(None, None, None))
    base = "/dashboard/api/chat/conversations"
    with TestClient(app) as client:
        index = client.get(base + "?summary=true").json()["conversations"]
        assert len(index) == 1 and index[0]["id"] == cid
        assert {"title", "display_name", "updated_at", "last_turn_state"} <= index[0].keys()
        assert not {"messages", "thread_id", "cwd", "activity"}.intersection(index[0])
        recent = client.get(f"{base}/{cid}?recent=true").json()
        full = client.get(f"{base}/{cid}").json()
        assert recent["message_count"] == len(full["messages"]) == 22
        assert recent["messages"] == full["messages"][-16:]
        assert len(full["messages"][0]["attachments"][0]["data_url"]) == 50000
        assert len(json.dumps(recent)) < len(json.dumps(full)) / 4


def test_shared_demand_counts_file_bytes_and_cold_handoff_only():
    from llm_gateway.dashboard.chat import chat_context_demand, shared_replay_bytes

    assert shared_replay_bytes(16384, 26000) == 0
    assert shared_replay_bytes(262144, 72000) == 64000

    assert chat_context_demand({}, shared=True) is None
    assert chat_context_demand({}, "hello", shared=True) == 16384
    assert chat_context_demand({}, "hello", "文" * 12000, shared=True) == 32768
    assert chat_context_demand({}, "hello", shared=False) is None
    saved = {"messages": [{"role": "user", "content": "a" * 45000}]}
    assert chat_context_demand(saved, "hello", shared=True) == 32768
    saved["shared_chat_id"] = "dash-1"
    assert chat_context_demand(saved, "hello", shared=True) == 16384


def test_shared_options_require_explicit_fresh_slot_observation(tmp_path, monkeypatch):
    monkeypatch.setenv("CHAT_DATA_ROOT", str(tmp_path / "chat"))

    class Profiles:
        shared = {"shared-35b": {"model": "example", "prefix": "shared-35b-"}}
        chat_offers = shared

    class Manager:
        def __init__(self):
            self.rig = self
            self.status_fields = {}
            self.capacity = {"status": "observed", "free_gpu_count": 1,
                             "free_gpu_ids": [1], "context_capacity": 32768}

        async def chat_availability(self):
            return {"ready_profiles": [], "reason": "", "busy": False}

        async def status(self):
            return {**self.status_fields, "shared_kv_service": {
                "instance_id": "instance1", "status": "ready", "model": "example",
                "worker_capacity": self.capacity, "chats": []}}

    manager = Manager()
    app = FastAPI()
    app.include_router(router(manager, Profiles(), None))
    with TestClient(app) as client:
        def options():
            return client.get("/dashboard/api/chat/options").json()

        assert options()["loaded_models"][0]["available_chat_slots"] is None
        for slots, expected in [(False, None), (-1, None), (0, 0), (4, 4)]:
            manager.capacity["available_chat_slots"] = slots
            assert options()["loaded_models"][0]["available_chat_slots"] == expected
        manager.status_fields = {"guard": {"loads_admitted": False}}
        assert options()["loaded_models"][0]["available_chat_slots"] is None
        manager.status_fields = {"from_copy": True}
        stale = options()
        assert stale["loaded_models"] == [] and stale["rig_available"] is False
        assert not stale["models"][0]["ready"]

def test_explorer_reads_registered_root_without_a_conversation(tmp_path, monkeypatch):
    from llm_gateway.app import create_app
    from llm_gateway.settings import Settings
    from llm_gateway.mobile_dashboard import operation

    first, selected, outside = (tmp_path / name for name in ("default", "global map", "outside"))
    for root in (first, selected, outside):
        root.mkdir()
    (selected / "map-index.txt").write_text("Single workspace test\n")
    (first / "map-index.txt").write_text("Other workspace")
    monkeypatch.setenv("CHAT_DATA_ROOT", str(tmp_path / "chat-data"))
    monkeypatch.setenv("GATEWAY_MODE", "cloud")
    monkeypatch.setenv("CODEX_CHAT_WORKSPACES", os.pathsep.join(map(str, (first, selected))))
    base = "/dashboard/api/chat/workspaces"
    with TestClient(create_app(Settings.from_env(), orchestration=None)) as client:
        assert set(client.get(base).json()["workspaces"]) == {str(first), str(selected)}
        assert client.get(base + "/tree", params={"root": selected}).json()["entries"][0]["name"] == "map-index.txt"
        file = client.get(base + "/file", params={"root": selected, "path": "map-index.txt"}).json()
        assert "Single workspace test" in file["content"]
        result = client.get(base + "/search", params={"root": selected, "q": "map-index"}).json()
        assert result["matches"] == [{"path": "map-index.txt", "line": None, "preview": ""}]
        assert client.get(base + "/tree", params={"root": outside}).status_code == 400
        assert client.get(base + "/file", params={"root": selected, "path": "../outside"}).status_code == 400
    path = "/mobile/api/chat/workspaces/search"
    assert operation("GET", path) == ("workspace-read", base + "/search")
    assert operation("POST", path) is None


def test_peer_preview_is_opt_in_read_only_and_uncached(tmp_path, monkeypatch):
    import json
    import subprocess
    from llm_gateway.dashboard import peer_preview, anchors
    from llm_gateway.app import create_app
    from llm_gateway.settings import Settings

    root = "/home/peer/results"
    monkeypatch.setenv("CHAT_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("GATEWAY_MODE", "cloud")
    monkeypatch.setenv("CODEX_CHAT_WORKSPACES", str(tmp_path))
    monkeypatch.setattr(anchors, "lan_ssh", lambda *_: ["ssh", "paired-host"])
    calls = []

    def run(command, *, input, **kwargs):
        calls.append(json.loads(input))
        assert "test name" not in command[-1]
        return subprocess.CompletedProcess(command, 0, b"hello")

    base = "/dashboard/api/chat/workspaces"
    params = {"root": root, "path": "test name.md"}
    with TestClient(create_app(Settings.from_env(), orchestration=None)) as client:
        assert client.get(base).json()["peer_roots"] == []
        assert client.get(base + "/file", params=params).status_code == 400
        (tmp_path / "anchor-peer.json").write_text(json.dumps({
            "host": "peer", "network": "local", "address": "host", "preview_roots": [root]}))
        assert client.get(base).json()["peer_roots"] == [root]
        monkeypatch.setattr(peer_preview.subprocess, "run", run)
        for path in ("../outside", ".env", "/absolute", "a//b", "a\\b", "a\x00b"):
            assert client.get(base + "/file", params=dict(params, path=path)).status_code == 400
        assert client.get(base + "/tree", params=params).status_code == 400
        assert not calls
        response = client.get(base + "/file", params=params)
        assert response.json()["read_only"] and response.json()["content"] == "hello"
        assert "no-store" in response.headers["cache-control"]
        assert calls == [[["home", "peer", "results", "test name.md"], 1000000]]
        assert client.get(base + "/image", params=params).status_code == 400


def test_workspace_artifacts(tmp_path, monkeypatch):
    from llm_gateway.app import create_app
    from llm_gateway.settings import Settings
    from llm_gateway.dashboard import chat_artifacts

    root = tmp_path / "project"
    root.mkdir()
    (root / "demo clip.mp4").write_bytes(b"0123456789")
    (root / "page.html").write_bytes(b"<script>alert(1)</script>")
    monkeypatch.setenv("GATEWAY_MODE", "cloud")
    monkeypatch.setenv("CHAT_DATA_ROOT", str(tmp_path / "chat"))
    monkeypatch.setenv("CODEX_CHAT_WORKSPACES", str(root))
    monkeypatch.setenv("GATEWAY_API_KEYS_FILE", str(tmp_path / "missing"))
    url = "/dashboard/api/chat/workspaces/artifact"
    params = {"root": str(root), "path": "demo clip.mp4"}
    with TestClient(create_app(Settings.from_env(), orchestration=None)) as client:
        for value, expected in [("bytes=2-4", b"234"), ("bytes=-3", b"789"), ("bytes=6-", b"6789")]:
            result = client.get(url, params=params, headers={"Range": value})
            assert result.status_code == 206 and result.content == expected
            assert result.headers["content-type"] == "video/mp4"
            assert result.headers["content-range"].endswith("/10")
        assert client.get(url, params=params, headers={"Range": "bytes=10-"}).status_code == 416
        download = client.get(url, params=dict(params, download=True))
        assert download.content == b"0123456789"
        assert download.headers["content-disposition"].startswith("attachment;")
        html = client.get(url, params=dict(params, path="page.html"))
        assert html.headers["content-type"] == "application/octet-stream"
        assert html.headers["content-disposition"].startswith("attachment;")
        for bad in [dict(params, root=str(tmp_path)), dict(params, path="../demo clip.mp4"),
                    dict(params, path=".env")]:
            assert client.get(url, params=bad).status_code == 400
        calls = []
        monkeypatch.setattr(chat_artifacts, "reveal", lambda *args: calls.append(args))
        reveal = url.replace("/artifact", "/reveal")
        assert client.post(reveal, params=params, json={}).status_code == 200
        assert client.post(reveal, params=dict(params, path="../bad"), json={}).status_code == 400
        assert calls == [(root, "demo clip.mp4")]
