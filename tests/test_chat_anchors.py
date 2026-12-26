import asyncio
import json
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from llm_gateway.dashboard import anchors
from llm_gateway.dashboard.chat import ChatStore, codex_checkpoint_prompt, codex_prompt


LINK = "a" * 32


@pytest.fixture
def pair(tmp_path):
    def create(name):
        store = ChatStore(tmp_path / name)
        cid = store.create("Codex", "codex", name, "coding")["id"]
        anchors.bind(store.path, cid, LINK)
        return store, cid

    left, a = create("left")
    right, b = create("right")
    return left, a, right, b


def run(left, right):
    return anchors.sync(left.path, LINK, lambda packet: anchors.exchange(right.path, LINK, packet))


def test_only_saved_text_crosses_in_both_directions(pair):
    left, a, right, b = pair
    left.set_thread(a, "local-only")
    hidden = left.create("Codex", "codex")["id"]
    left.append_exchange(hidden, 0, "Codex", "unrelated", "secret")
    left.append_exchange(a, 0, "Codex", "question", "answer",
                         attachments=[{"name": "private"}], activity=[{"type": "secret"}])
    assert run(left, right) == "linked"
    assert run(left, right) == "linked"
    target = right.get(b)
    assert target["cwd"] == "right" and target["thread_id"] is None
    assert [m["content"] for m in target["messages"]] == ["question", "answer"]
    assert all(not m["attachments"] and not m["activity"] for m in target["messages"])
    assert "answer" in codex_prompt(target, "next")
    assert codex_prompt(left.get(a), "next") == "next"
    assert LINK not in json.dumps(right.list())
    assert "rows" not in anchors.exchange(left.path, LINK)
    right.append_exchange(b, 2, "Codex", "next", "reply")
    assert run(left, right) == "linked"
    assert left.get(a)["thread_id"] is None
    assert [m["content"] for m in left.get(a)["messages"]] == ["question", "answer", "next", "reply"]


@pytest.mark.parametrize("extra", ["left", "right", "neither"])
def test_fork_keeps_both_histories_and_stops_sync(pair, extra):
    left, a, right, b = pair
    left.append_exchange(a, 0, "Codex", "same", "first")
    right.append_exchange(b, 0, "Codex", "same", "second")
    if extra == "left":
        left.append_exchange(a, 2, "Codex", "three", "four")
    if extra == "right":
        right.append_exchange(b, 2, "Codex", "three", "four")
    before = [s.get(i)["messages"] for s, i in [(left, a), (right, b)]]
    assert run(left, right) == "forked"
    assert run(left, right) == "forked"
    assert all(s.list()[0]["anchor_state"] == "forked" for s in (left, right))
    assert before == [s.get(i)["messages"] for s, i in [(left, a), (right, b)]]


def test_busy_stale_and_malformed_tail_cannot_overwrite(pair):
    left, a, right, b = pair
    left.append_exchange(a, 0, "Codex", "one", "two")
    packet = anchors.exchange(left.path, LINK, anchors.exchange(right.path, LINK))
    with pytest.raises(ValueError):
        anchors.exchange(right.path, LINK, {**packet, "rows": [["system", "bad", "invalid"]]})
    turn = right.begin_turn(b, 0, "Codex", "different")
    assert run(left, right) == "busy"
    right.append_exchange(b, 0, "Codex", "different", "reply", turn_id=turn)
    assert anchors.exchange(right.path, LINK, packet)["state"] == "retry"
    assert run(left, right) == "forked"


def test_disconnect_unlink_and_delete(pair):
    left, a, right, b = pair
    with pytest.raises(TimeoutError):
        anchors.sync(left.path, LINK, lambda _: (_ for _ in ()).throw(TimeoutError()))
    assert left.get(a)["anchor_state"] == "linked"
    anchors.unlink(right.path, b)
    assert run(left, right) == "unlinked"
    assert left.list()[0]["anchor_state"] == "unlinked"
    right.delete(b)
    assert anchors.exchange(right.path, LINK)["state"] == "unlinked"


def test_offline_progress_syncs_later_but_two_sided_progress_forks(pair):
    left, a, right, b = pair
    left.append_exchange(a, 0, "Codex", "offline work", "completed locally")
    assert right.get(b)["messages"] == []
    assert run(left, right) == "linked"
    assert [row["content"] for row in right.get(b)["messages"]] == [
        "offline work", "completed locally",
    ]

    left.append_exchange(a, 2, "Codex", "left direction", "left result")
    right.append_exchange(b, 2, "Codex", "right direction", "right result")
    assert run(left, right) == "forked"
    assert [row["content"] for row in left.get(a)["messages"]][-2:] == [
        "left direction", "left result",
    ]
    assert [row["content"] for row in right.get(b)["messages"]][-2:] == [
        "right direction", "right result",
    ]


def test_lan_only():
    anchors.check_lan("192.168.50.0/24", "192.168.50.16", "192.168.50.32")
    for network, source, target in [
        ("192.168.50.0/24", "192.168.1.16", "192.168.50.32"),
        ("100.74.111.0/24", "100.74.111.1", "100.74.111.2"),
        ("192.168.0.0/16", "192.168.1.16", "192.168.50.32"),
        ("8.8.8.0/24", "8.8.8.1", "8.8.8.2"),
    ]:
        with pytest.raises(ValueError):
            anchors.check_lan(network, source, target)


def schedule(store, cid, prompt):
    turn = store.begin_turn(cid, len(store.get(cid)["messages"]), "Codex", prompt)
    store.set_turn_state(turn, "failed")
    store.schedule_auto_continue(cid, turn, datetime.now(timezone.utc) + timedelta(hours=1), "local")
    return turn


@pytest.mark.parametrize("requested_by_peer", [False, True])
def test_handoff_disarms_only_the_other_gateway_and_the_linked_chat(pair, monkeypatch, requested_by_peer):
    left, a, right, b = pair
    source, source_cid = (left, a) if requested_by_peer else (right, b)
    destination, destination_cid = (right, b) if requested_by_peer else (left, a)
    source.append_exchange(source_cid, 0, "Codex", "question", "answer")
    pending = schedule(source, source_cid, "resume later")
    other = source.create("Codex", "codex", "", "coding")["id"]
    other_pending = schedule(source, other, "unrelated")
    anchors.bind(source.path, other, "b" * 32)
    monkeypatch.setattr(anchors, "ssh_command", lambda *_: ["ssh"])

    def responder(args, *, input, **kwargs):
        payload = json.loads(input)
        return SimpleNamespace(stdout=anchors.encode(anchors.exchange(right.path, LINK, payload["packet"])))

    monkeypatch.setattr(anchors.subprocess, "run", responder)
    args = left.path, "pi", LINK, "192.168.50.32", "192.168.50.0/24"
    assert anchors.poll(*args, requested_by_peer=requested_by_peer) == "linked"
    assert source.get(source_cid)["auto_continue"]["state"] == "scheduled"
    handoff = anchors.poll(*args, action="continue", requested_by_peer=requested_by_peer)
    assert handoff["state"] == "linked"
    assert handoff["checkpoint"]["requests"] == ["resume later"]
    assert [m["content"] for m in destination.get(destination_cid)["messages"]] == ["question", "answer"]
    with source._db() as db:
        assert dict(db.execute("SELECT source_turn_id,state FROM auto_continuations")) == {
            pending: "cancelled", other_pending: "scheduled",
        }


def test_peer_continuation_already_running_is_not_cancelled(pair):
    left, a, right, b = pair
    pending = schedule(right, b, "resume")
    claimed = right.claim_due_auto_continuations(datetime.now(timezone.utc) + timedelta(hours=2))
    assert len(claimed) == 1
    claim = {**anchors.exchange(left.path, LINK), "state": "continue"}
    assert anchors.exchange(right.path, LINK, claim) == {"state": "busy"}
    with right._db() as db:
        assert db.execute("SELECT state FROM auto_continuations WHERE source_turn_id=?", (pending,)).fetchone()[0] == "running"


def test_refresh_uses_only_the_configured_anchor(pair, monkeypatch):
    left, a, _, _ = pair
    other = left.create("Codex", "codex")["id"]
    anchors.bind(left.path, other, "b" * 32)
    assert anchors.configured_links({"link": LINK}) == [LINK]
    (left.path.parent / "anchor-peer.json").write_text(json.dumps(
        {"host": "pi", "address": "192.168.50.32", "network": "192.168.50.0/24", "links": [LINK, LINK]}))
    calls = []

    def poll(*args):
        calls.append(args[2])
        return "linked"

    monkeypatch.setattr(anchors, "poll", poll)
    assert asyncio.run(anchors.refresh(left.path, a)) == "linked"
    assert asyncio.run(anchors.refresh(left.path, other)) == "unavailable"
    assert calls == [LINK]


def test_portable_checkpoint_preserves_public_progress_and_survives_another_handoff(pair):
    left, a, right, b = pair
    activity = [
        {"method": "item/completed", "item": {"type": "agentMessage", "text": "Focused tests passed."}},
        {"method": "item/completed", "item": {"type": "reasoning", "text": "private reasoning"}},
        {"method": "item/completed", "item": {"type": "commandExecution", "aggregatedOutput": "private tool output"}},
        {"method": "item/completed", "item": {"type": "fileChange", "changes": [
            {"path": "tests/test_gateway.py", "diff": "private patch bytes"}]}},
    ]
    pending = left.begin_turn(a, 0, "Codex", "Fix the picker", [{"data_url": "private bytes"}])
    left.set_turn_state(pending, "failed", activity=activity)
    left.schedule_auto_continue(a, pending, datetime.now(timezone.utc) + timedelta(hours=1), "local")
    request = {**anchors.exchange(right.path, LINK), "state": "continue"}
    result = anchors.handoff_result(anchors.exchange(left.path, LINK, request))
    checkpoint = result["checkpoint"]
    assert checkpoint == {"requests": ["Fix the picker"], "progress": ["Focused tests passed."],
                          "files": ["tests/test_gateway.py"], "attachments": 1}
    assert "private" not in json.dumps(checkpoint)
    assert anchors.exchange(left.path, LINK, request) == result
    text = codex_checkpoint_prompt("Continue the full suite.", checkpoint)
    assert "Focused tests passed." in text and text.endswith("Continue the full suite.")

    handoff_turn = right.begin_turn(b, 0, "Codex", "Continue", peer_checkpoint=checkpoint)
    assert right.turn_checkpoint(handoff_turn) == checkpoint
    right.set_turn_state(handoff_turn, "failed", activity=[
        {"method": "item/completed", "item": {"type": "agentMessage", "text": "Full suite finished."}}])
    returned = anchors.exchange(right.path, LINK, {**anchors.exchange(left.path, LINK), "state": "continue"})
    assert returned["checkpoint"]["requests"] == ["Fix the picker", "Continue"]
    assert returned["checkpoint"]["progress"] == ["Focused tests passed.", "Full suite finished."]

@pytest.mark.parametrize("running", [True, False])
def test_preview_shows_saved_progress_without_claiming_the_turn(pair, running):
    left, a, right, b = pair
    pending = right.begin_turn(b, 0, "Codex", "Verify the benchmark results")
    activity = [
        {"method": "item/completed", "item": {"type": "agentMessage", "text": "Focused tests passed."}},
        {"method": "item/completed", "item": {"type": "reasoning", "text": "private"}},
    ]
    if running:
        right.set_turn_progress(pending, activity)
    else:
        right.set_turn_state(pending, "failed", activity=activity)
        right.schedule_auto_continue(b, pending, datetime.now(timezone.utc) + timedelta(hours=1), "local")
    packet = {**anchors.exchange(left.path, LINK), "state": "preview"}
    result = anchors.handoff_result(anchors.exchange(right.path, LINK, packet))
    preview = result["checkpoint"]
    assert preview["requests"] == ["Verify the benchmark results"]
    assert preview["progress"] == ["Focused tests passed."]
    assert preview["turn_state"] == ("running" if running else "failed")
    assert bool(preview["due_at"]) != running
    assert right.get(b)["messages"] == left.get(a)["messages"] == []
    assert right.get(b)["last_turn"]["state"] == preview["turn_state"]
    if not running:
        assert right.get(b)["auto_continue"]["state"] == "scheduled"


def test_request_head_uses_existing_connection_only_when_histories_match(pair, monkeypatch):
    import asyncio
    left, a, right, b = pair
    entry = {"links": [LINK]}
    calls = []

    async def fallback(*args, **kwargs):
        calls.append(args)
        return "fallback"

    monkeypatch.setattr(anchors, "check_peer", fallback)
    head = anchors.exchange(right.path, LINK)
    for action in ("preview", "continue"):
        result = asyncio.run(anchors.respond_to_peer(left.path, entry, LINK, action, head))
        assert result == {"state": "linked"}
    assert not calls
    assert asyncio.run(anchors.respond_to_peer(left.path, entry, LINK, "preview")) == "fallback"
    left.append_exchange(a, 0, "Codex", "new", "reply")
    assert asyncio.run(anchors.respond_to_peer(left.path, entry, LINK, "continue", head)) == "fallback"
    assert len(calls) == 2


def test_approved_paths_fall_back_after_connectivity_errors():
    entry = {"paths": [
        {"host": "pi", "address": "10.0.0.2", "network": "10.0.0.0/24"},
        {"host": "pi-wifi", "address": "192.168.50.32", "network": "192.168.50.0/24"},
    ]}
    tried = []

    def check(host, address, network):
        tried.append(host)
        if host == "pi":
            raise ConnectionError("wired path is offline")
        return {"state": "linked"}

    assert anchors.try_paths(entry, check) == {"state": "linked"}
    assert tried == ["pi", "pi-wifi"]

    def busy(host, address, network):
        assert host == "pi"
        return {"state": "busy"}

    assert anchors.try_paths(entry, busy) == {"state": "busy"}
    assert anchors.configured_paths(entry["paths"][0]) == [("pi", "10.0.0.2", "10.0.0.0/24")]


def test_receiver_uses_approved_network_for_both_endpoints():
    entry = {"networks": ["10.0.0.0/24", "192.168.50.0/24"]}
    anchors.check_receiver_network(entry, "10.0.0.4", "10.0.0.2")
    anchors.check_receiver_network(entry, "192.168.50.16", "192.168.50.32")
    anchors.check_receiver_network({"network": "10.0.0.0/24"}, "10.0.0.4", "10.0.0.2")
    with pytest.raises(ValueError, match="approved private LAN"):
        anchors.check_receiver_network(entry, "192.168.50.16", "10.0.0.2")


def test_request_listener_falls_back_to_next_approved_path(tmp_path, monkeypatch):
    (tmp_path / "anchor-peer.json").write_text(json.dumps({
        "links": [LINK],
        "paths": [
            {"host": "pi", "address": "10.0.0.2", "network": "10.0.0.0/24"},
            {"host": "pi-wifi", "address": "192.168.50.32", "network": "192.168.50.0/24"},
        ],
    }))
    tried = []

    async def listen(root, path, route):
        tried.append(route[0])
        if route[0] == "pi":
            raise ConnectionError("wired path is offline")
        raise asyncio.CancelledError()

    monkeypatch.setattr(anchors, "listen_for_requests", listen)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(anchors.watch(tmp_path))
    assert tried == ["pi", "pi-wifi"]


@pytest.mark.skipif(os.name == "nt", reason="Linux SSH responder uses pipes")
@pytest.mark.parametrize("partial", [b"", b'["pending",'])
def test_receiver_exits_on_missing_or_partial_reply(partial):
    import time

    reader, writer = os.pipe()
    try:
        if partial:
            os.write(writer, partial)
        assert anchors.read_request_reply(reader, time.time() + 0.04) is None
        os.write(writer, b'["next","linked"]\n')
        assert anchors.read_request_reply(reader, time.time() + 1) == b'["next","linked"]\n'
        os.close(writer)
        writer = None
        assert anchors.read_request_reply(reader, time.time() + 1) is None
    finally:
        os.close(reader)
        if writer is not None:
            os.close(writer)


def test_listener_terminates_json_with_newline(tmp_path, monkeypatch):
    written = []

    async def noop():
        pass

    async def spawn(*args, **kwargs):
        reader = asyncio.StreamReader()
        reader.feed_data(anchors.encode(["r", LINK, "preview"]) + b"\n")
        reader.feed_eof()
        return SimpleNamespace(stdout=reader, returncode=0, wait=noop,
                               stdin=SimpleNamespace(write=written.append, drain=noop))

    monkeypatch.setattr(anchors.asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(anchors, "ssh_command", lambda *args: ["ssh", "requests"])
    asyncio.run(anchors.listen_for_requests(tmp_path, tmp_path / "db", ("pi", "host", "lan")))
    assert written == [anchors.encode(["r", "unavailable"]) + b"\n"]


def test_receiver_accepts_old_desktop_delimiter_only_after_complete_packet(monkeypatch):
    import time

    packet = anchors.encode(["r", {"preview": "a]\nb"}])
    split = packet.index(b"]\\n") + 3
    chunks = iter([packet[:split], packet[split:] + b"\\", b"n"])
    monkeypatch.setattr(anchors.select, "select", lambda *args: ([42], [], []))
    monkeypatch.setattr(anchors.os, "read", lambda fd, size: next(chunks))
    assert anchors.read_request_reply(42, time.time() + 1) == packet
