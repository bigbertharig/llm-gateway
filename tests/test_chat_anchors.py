import asyncio
import json

import pytest

from llm_gateway.dashboard import anchors
from llm_gateway.dashboard.chat import ChatStore, codex_prompt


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


def test_watch_isolates_forks_and_connection_errors(tmp_path, monkeypatch):
    first, second, third = "a" * 32, "b" * 32, "c" * 32
    assert anchors.configured_links({"link": first}) == [first]
    config = {"host": "pi", "address": "192.168.50.32", "network": "192.168.50.0/24",
              "links": [first, second, third, first]}
    (tmp_path / "anchor-peer.json").write_text(json.dumps(config))
    calls = []

    def poll(path, alias, link, address, network):
        calls.append(link)
        if link == second:
            raise TimeoutError()
        return "forked" if link == first else "linked"

    async def tick(seconds):
        if calls.count(third) == 2:
            raise asyncio.CancelledError()

    monkeypatch.setattr(anchors, "poll", poll)
    monkeypatch.setattr(anchors.asyncio, "sleep", tick)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(anchors.watch(tmp_path))
    assert calls.count(first) == 1
    assert calls.count(second) == calls.count(third) == 2
