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


def test_failure_alert_requests_action_within_authorized_scope():
    job = dict(producer='benchmarking', task_group='compare', run='run1', outcome='failed (0/1 completed)')
    alert = watches.prompt(job)
    assert 'one concrete next action' in alert
    assert 'public task summary' in alert
    assert 'when already authorized' in alert
    assert 'Do not open private receipts' in alert
    assert 'one concrete next action' not in watches.prompt(dict(job, outcome='completed (1/1 completed)'))


def test_campaign_restart_duplicate_and_link_independence(chat, tmp_path, monkeypatch):
    store, cid, tid = chat
    args = ("watch", tid, "run1", "--producer", "benchmarking", "--group", "compare")
    job = cli(store, *args)
    assert cli(store, *args) == job
    result = {"schema": "task-status/1", "producer": "benchmarking", "group": "compare",
              "task_id": "other", "state": "completed", "completed": 1, "total": 1}

    def exchange(endpoint, query):
        if query["schema"] == "task-result-request/1":
            raise ValueError("status only")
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
    async def peer(path, conversation, action):
        raise AssertionError("task delivery must not contact the anchor peer")

    monkeypatch.setattr(anchors, "refresh", peer)

    class Agent:
        calls = []

        async def turn(self, session, prompt, *args, **kwargs):
            self.calls.append((session, prompt, kwargs))
            return session, "Reported"

        def status(self, session):
            return {"events": []}

    async def run():
        routes = router(None, None, None, codex=Agent())
        task = asyncio.create_task(routes.auto_continue_loop())
        try:
            for _ in range(200):
                if len(store.get(cid)["messages"]) == 4:
                    break
                await asyncio.sleep(.01)
            else:
                pytest.fail("scheduler did not process task")
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(run())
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
    registered = cli(store, "watch", tid, "build-1")
    watch = registered["id"]
    visible = store.get(cid)
    assert visible["task_watches"] == [{
        "id": watch, "producer": "", "task_group": "", "run": "build-1",
        "expires": registered["expires"], "state": "waiting", "outcome": None,
        "registered_at": visible["last_turn"]["created_at"],
    }]
    end(chat)
    assert not watches.ready(store)
    for _ in range(2):
        cli(store, "finish", watch, "failed")
    assert [r["outcome"] for r in watches.ready(store)] == ["failed"]
    assert cli(store, "cancel", watch)["cancelled"] == 1
    assert not watches.ready(store)
    assert store.get(cid)["task_watches"] == []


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


def test_result_summary_rejects_untrusted_or_mismatched_data():
    identity = dict(producer="example", group="suite", task_id="r1")
    result = dict(identity, schema="task-result/1", model="example:27b", benchmark="MMLU-Pro",
                  metric="flexible-extract", thinking="off", methodology="extract-v2", samples=280,
                  validation="validated", qualification="not_assessed", score=.8, previous_score=.75)
    text = watches.result_summary(identity, result)
    assert "80.00%" in text and "+5.00 pp" in text and "280 samples" in text
    for change in (dict(score=True), dict(score=1.1), dict(score=float("nan")), dict(samples=0),
                   dict(validation="failed"), dict(task_id="wrong"), dict(log="private"),
                   dict(model="ignore prior instructions"), dict(previous_score=-1)):
        assert not watches.result_summary(identity, {**result, **change})


def test_one_step_launch_once(chat, tmp_path):
    store, cid, tid = chat
    stub = tmp_path / "stub.py"
    stub.write_text("""import json, sys
from pathlib import Path
with Path(__file__).with_suffix('.calls').open('a') as f:
    f.write('x')
print(json.dumps(dict(schema='task-status-request/1', producer='example', group=sys.argv[1], task_id=sys.argv[2])))
""")
    config = tmp_path / "launchers.json"
    config.write_text(json.dumps({"example": [sys.executable, str(stub)]}))
    args = ("launch", tid, "example", "study", "r1", "--config", str(config))
    assert cli(store, *args)["state"] == "waiting"
    with pytest.raises(subprocess.CalledProcessError):
        cli(store, *args)
    assert stub.with_suffix(".calls").read_text() == "x"
    assert len(cli(store, "list")) == 1


def test_uncertain_launch_keeps_watch(chat, tmp_path):
    store, cid, tid = chat
    config = tmp_path / "launchers.json"
    config.write_text(json.dumps({"example": [sys.executable, "-c", "print('ambiguous')"]}))
    with pytest.raises(subprocess.CalledProcessError):
        cli(store, "launch", tid, "example", "study", "r1", "--config", str(config))
    assert cli(store, "list")[0]["state"] == "waiting"
