"""Exercise the actual scheduler without a provider account or live chat."""
import asyncio
import json
import subprocess
import sys

import pytest

from llm_gateway.dashboard import anchors, task_watches as watches
from llm_gateway.dashboard.chat import ChatStore, router
from llm_gateway.orchestration_client import ManagerError


@pytest.fixture
def chat(tmp_path, monkeypatch):
    monkeypatch.setenv("CHAT_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("GATEWAY_TASK_WATCHES", "1")
    monkeypatch.setenv("GATEWAY_TASK_SOCKETS", '{"benchmarking":"/run/test.sock"}')
    store = ChatStore(tmp_path)
    cid = store.create("Codex", "codex", str(tmp_path), "coding")["id"]
    tid = store.begin_turn(cid, 0, "Codex", "run benchmark", surface="mobile")
    store.set_thread(cid, "original-thread")
    return store, cid, tid


def end(chat):
    store, cid, tid = chat
    store.append_exchange(cid, 0, "Codex", "run benchmark", "Launched", turn_id=tid)


def cli(store, *args):
    return json.loads(subprocess.check_output([sys.executable, watches.__file__, "--root",
                                              str(store.path.parent), *args]))


def test_campaign_busy_restart_and_duplicate(chat, tmp_path, monkeypatch):
    store, cid, tid = chat
    args = ("watch", tid, "run1", "--producer", "benchmarking", "--group", "compare")
    job = cli(store, *args)
    assert cli(store, *args) == job
    result = {"schema": "task-status/1", "producer": "benchmarking", "group": "compare",
              "task_id": "other", "state": "completed", "completed": 1, "total": 1}

    def exchange(endpoint, query):
        assert endpoint == "/run/test.sock"
        assert query == {"schema": "task-status-request/1", "producer": "benchmarking",
                         "group": "compare", "task_id": "run1"}
        return result

    monkeypatch.setattr(watches, "exchange", exchange)
    assert not watches.ready(store)
    result["task_id"] = "run1"
    assert not watches.ready(store)
    end(chat)
    result.clear()
    assert watches.ready(ChatStore(tmp_path))[0]["outcome"] == "completed (1/1 completed)"
    with store._db() as db:
        db.execute("INSERT INTO chat_anchors VALUES (?,?,?,?)", (cid, "test-link", "linked", None))
    replies = ["busy", "linked", "linked"]

    async def peer(path, conversation, action):
        assert conversation == cid
        return replies.pop(0)

    monkeypatch.setattr(anchors, "refresh", peer)

    class Agent:
        calls = []

        async def turn(self, session, prompt, *args, **kwargs):
            self.calls.append((session, prompt, kwargs))
            return session, "Reported"

        def status(self, session):
            return {"events": []}

    async def run(busy):
        routes = router(None, None, None, codex=Agent())
        task = asyncio.create_task(routes.auto_continue_loop())
        try:
            for _ in range(200):
                if busy and len(replies) == 2:
                    break
                if not busy and len(store.get(cid)["messages"]) == 4:
                    break
                await asyncio.sleep(.01)
            else:
                pytest.fail("scheduler did not process task")
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(run(True))
    assert not Agent.calls and watches.ready(store)
    asyncio.run(run(False))
    assert len(Agent.calls) == 1
    session, prompt, kwargs = Agent.calls[0]
    assert session == "original-thread" and "compare/run1" in prompt and "1/1 completed" in prompt
    assert kwargs["surface"] == "mobile" and "task_watches.py" in prompt
    assert not watches.ready(ChatStore(tmp_path))
    with pytest.raises(ManagerError):
        store.begin_turn(cid, 4, "Codex", "duplicate", surface="mobile", watch_id=job["id"])
    assert store.get(cid)["last_turn"]["state"] == "completed"


def test_worker_signal_after_turn(chat):
    store, cid, tid = chat
    watch = cli(store, "watch", tid, "build-1")["id"]
    end(chat)
    assert not watches.ready(store)
    for _ in range(2):
        cli(store, "finish", watch, "failed")
    assert [r["outcome"] for r in watches.ready(store)] == ["failed"]
    assert cli(store, "cancel", watch)["cancelled"] == 1
    assert not watches.ready(store)


def test_stop_and_validation(chat):
    store, cid, tid = chat
    with pytest.raises(ValueError):
        with store._db() as db:
            watches.register(db, tid, "..", "trial")
    cli(store, "watch", tid, "trial")
    store.request_stop(cid, tid)
    assert cli(store, "list")[0]["state"] == "cancelled"


def test_timeout_and_quota_priority(chat):
    store, cid, tid = chat
    cli(store, "watch", tid, "missing")
    end(chat)
    with store._db() as db:
        db.execute("UPDATE task_watches SET expires=0")
        db.execute("INSERT INTO auto_continuations(source_turn_id,conversation_id,due_at,surface,state,"
                   "created_at,updated_at) VALUES(?,?,'2099','mobile','scheduled','now','now')", (tid, cid))
    assert not watches.ready(store)
    with store._db() as db:
        db.execute("UPDATE auto_continuations SET state='dispatched'")
    assert "unknown" in watches.ready(store)[0]["outcome"]


@pytest.mark.parametrize("change", [
    {"schema": "task-status/2"}, {"task_id": "other"}, {"group": "other"}, {"producer": "other"},
    {"completed": True}, {"completed": 2}, {"total": -1}, {"state": "pending"},
    {"state": "do something"}, {"receipt": "/private"}, {"logs": "untrusted text"}])
def test_reject_unexpected_bundles(chat, monkeypatch, change):
    store, cid, tid = chat
    job = cli(store, "watch", tid, "run1", "--producer", "benchmarking", "--group", "compare")
    result = {"schema": "task-status/1", "producer": "benchmarking", "group": "compare",
              "task_id": "run1", "state": "completed", "completed": 1, "total": 1}
    monkeypatch.setattr(watches, "exchange", lambda *_: {**result, **change})
    assert watches.task_outcome(job) is None


def test_upgrade_existing_watches(chat):
    store, cid, tid = chat
    with store._db() as db:
        db.execute("DROP TABLE task_watches")
        db.execute("CREATE TABLE task_watches(id,conversation_id,source,campaign,run,expires,state,outcome,delivery_turn)")
        db.execute("INSERT INTO task_watches VALUES('x',?,?,'compare','r',1,'waiting',NULL,NULL)", (cid, tid))
    ChatStore(store.path.parent)
    assert cli(store, "list")[0]["producer"] == "benchmarking"
