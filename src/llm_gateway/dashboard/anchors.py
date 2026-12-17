"""Opt-in two-way sync of selected Codex transcripts over operator-configured SSH.

One end polls for both directions. The other is a stdio responder, with no
listening socket. Only an already-bound link may select a conversation.
"""
from __future__ import annotations

import argparse
import asyncio
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import ipaddress
import os
import socket
import json
import logging
from pathlib import Path
import re
import sqlite3
import subprocess
import sys

SCHEMA = """
CREATE TABLE IF NOT EXISTS chat_anchors (
    conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
    link TEXT UNIQUE NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('linked','forked','unlinked')),
    checked_at TEXT
)
"""
STATUS = """(SELECT state FROM chat_anchors WHERE conversation_id=conversations.id) AS anchor_state,
            (SELECT checked_at FROM chat_anchors WHERE conversation_id=conversations.id) AS anchor_checked_at"""
LIMIT = 16 * 1024 * 1024
REMOTE = "python3 ~/llm-gateway/src/llm_gateway/dashboard/anchors.py respond"
log = logging.getLogger(__name__)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


@contextmanager
def transaction(path):
    db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=rw", uri=True, timeout=5)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        yield db
        db.commit()
    finally:
        db.close()


def bind(path, cid, link):
    if not re.fullmatch("[0-9a-f]{32}", link):
        raise ValueError("Expected a fresh 32-character lowercase hex link ID")
    with transaction(path) as db:
        db.execute(SCHEMA)
        row = db.execute("SELECT provider FROM conversations WHERE id=?", (cid,)).fetchone()
        if not row or row[0] != "codex":
            raise ValueError("Select a saved Codex conversation")
        db.execute("INSERT INTO chat_anchors(conversation_id,link,state) VALUES (?,?,'linked')", (cid, link))


def unlink(path, cid):
    with transaction(path) as db:
        db.execute("UPDATE chat_anchors SET state='unlinked' WHERE conversation_id=? AND state='linked'", (cid,))


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def digest(messages):
    return hashlib.sha256(encode(messages)).hexdigest()


def check_rows(rows):
    if not isinstance(rows, list) or not rows or len(encode(rows)) > LIMIT:
        raise ValueError("Invalid transcript size")
    for row in rows:
        if (not isinstance(row, list) or len(row) != 3 or
                not all(isinstance(field, str) for field in row) or
                row[0] not in ("user", "assistant") or
                datetime.fromisoformat(row[2]).tzinfo is None):
            raise ValueError("Invalid transcript row")
    if rows[0][0] != "user" or rows[-1][0] != "assistant":
        raise ValueError("Incomplete exchange")


def exchange(path, link, request=None):
    """Compare exact prefixes and append only under the same write lock as begin_turn."""
    with transaction(path) as db:
        anchor = db.execute("SELECT * FROM chat_anchors WHERE link=?", (link,)).fetchone()
        if not anchor:
            return {"state": "unlinked"}
        cid = anchor["conversation_id"]

        def mark(state):
            db.execute("UPDATE chat_anchors SET state=?,checked_at=? WHERE link=?", (state, now(), link))
            return {"state": state}

        if anchor["state"] != "linked":
            return {"state": anchor["state"]}
        if request and request.get("state") in ("forked", "unlinked"):
            return mark(request["state"])
        chat = db.execute("SELECT mode,provider,model FROM conversations WHERE id=?", (cid,)).fetchone()
        if not chat or chat["provider"] != "codex":
            return mark("unlinked")
        rows = [list(r) for r in db.execute(
            "SELECT role,content,created_at FROM messages WHERE conversation_id=? ORDER BY id", (cid,))]
        head = {"state": "head", "mode": chat["mode"], "count": len(rows), "hash": digest(rows)}
        if request is None:
            return head
        if request.get("mode") != chat["mode"]:
            raise ValueError("Conversation modes differ")
        n = request["count"]
        if type(n) is not int or n < 0 or not re.fullmatch("[0-9a-f]{64}", request["hash"]):
            raise ValueError("Invalid history fingerprint")
        if request["state"] == "append":
            # Export only committed exchanges. Never import over a pending or running turn.
            if db.execute("SELECT 1 FROM turns WHERE conversation_id=? AND state='running'", (cid,)).fetchone() or db.execute(
                    "SELECT 1 FROM auto_continuations WHERE conversation_id=? AND state IN ('running','scheduled')",
                    (cid,)).fetchone():
                return {"state": "busy"}
            # The destination may have accepted a turn while the packet was travelling.
            if head["count"] != n or head["hash"] != request["hash"]:
                return {"state": "retry"}
            tail = request["rows"]
            check_rows(tail)
            if digest(tail) != request["tail_hash"]:
                raise ValueError("Invalid transcript checksum")
            db.executemany("INSERT INTO messages(conversation_id,role,content,model,created_at) "
                           "VALUES (?,?,?,?,?)", [(cid, role, text, chat["model"], at) for role, text, at in tail])
            # A machine-local Codex thread cannot see messages produced on its peer.
            db.execute("UPDATE conversations SET thread_id=NULL,updated_at=?,last_prompt_tokens=NULL,"
                       "last_completion_tokens=NULL,last_total_tokens=NULL WHERE id=?", (now(), cid))
            return mark("linked")
        if request["state"] != "head":
            raise ValueError("Invalid request")
        if n > len(rows):
            return head
        if (head["hash"] if n == len(rows) else digest(rows[:n])) != request["hash"]:
            return mark("forked")
        if n == len(rows):
            return mark("linked")
        tail = rows[n:]
        check_rows(tail)
        return {"mode": chat["mode"], "count": n, "hash": request["hash"],
                "state": "append", "rows": tail, "tail_hash": digest(tail)}


def sync(path, link, send):
    """Probe, then transfer a suffix in whichever direction is behind."""
    local = exchange(path, link)
    peer = send(local)
    if local["state"] != "head":
        return local["state"]
    if peer["state"] == "head":
        packet = exchange(path, link, peer)
        if packet["state"] in ("append", "forked", "unlinked"):
            result = send(packet)
            if result["state"] in ("forked", "unlinked"):
                exchange(path, link, result)
            elif result["state"] == "linked" and packet["state"] == "append":
                exchange(path, link, local)
            return result["state"]
        return packet["state"]
    if peer["state"] == "linked":
        # Record the check only if the local view is still current.
        return exchange(path, link, local)["state"]
    if peer["state"] in ("append", "forked", "unlinked"):
        return exchange(path, link, peer)["state"]
    return peer["state"]


def check_lan(network, source, target):
    lan = ipaddress.IPv4Network(network)
    private = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
    if (lan.prefixlen < 24 or not any(lan.subnet_of(ipaddress.IPv4Network(net)) for net in private)
            or ipaddress.IPv4Address(source) not in lan or ipaddress.IPv4Address(target) not in lan
            or source == target):
        raise ValueError("Both endpoints must use the configured private LAN")


def poll(path, alias, link, address, network):
    address = str(ipaddress.IPv4Address(address))
    # A UDP route lookup sends no traffic. Bind SSH to this interface even on a dual-homed host.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
        route.connect((address, 22))
        source = route.getsockname()[0]
    check_lan(network, source, address)
    if not re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}", alias):
        raise ValueError("Invalid SSH host alias")

    def send(packet):
        data = encode({"version": 1, "link": link, "packet": packet})
        if len(data) > LIMIT:
            raise ValueError("Anchor packet too large")
        result = subprocess.run(
            ["ssh", "-T", "-b", source, "-oHostname=" + address, "-oProxyCommand=none",
             "-oControlPath=none", "-oPermitLocalCommand=no", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes", "-oConnectTimeout=5",
             "-oClearAllForwardings=yes", "-oForwardAgent=no", alias, REMOTE],
            input=data, capture_output=True, timeout=20, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if len(result.stdout) > LIMIT:
            raise ValueError("Anchor response too large")
        return json.loads(result.stdout)

    return sync(path, link, send)


def configured_links(entry):
    """Support the original single-link configuration during rolling updates."""
    links = entry.get("links", [entry.get("link")])
    if not isinstance(links, list) or not all(
            isinstance(link, str) and re.fullmatch("[0-9a-f]{32}", link) for link in links):
        raise ValueError("Expected a list of anchor IDs")
    return list(dict.fromkeys(links))


async def watch(root):
    config = root / "anchor-peer.json"
    retired = set()
    limit = asyncio.Semaphore(4)

    async def check(entry, link):
        async with limit:
            try:
                result = await asyncio.to_thread(poll, root / "conversations.sqlite3", entry["host"], link,
                                                 entry["address"], entry["network"])
                if result in ("unlinked", "forked"):
                    retired.add(link)
            except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, subprocess.SubprocessError) as exc:
                log.warning("Chat anchor check deferred (%s)", type(exc).__name__)

    while True:
        try:
            if config.is_file():
                entry = json.loads(config.read_text(encoding="utf-8-sig"))
                links = configured_links(entry)
                await asyncio.gather(*(check(entry, link) for link in links if link not in retired))
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            log.warning("Cannot read chat anchor configuration (%s)", type(exc).__name__)
        await asyncio.sleep(15)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("bind")
    setup.add_argument("database", type=Path)
    setup.add_argument("conversation")
    setup.add_argument("link")
    commands.add_parser("respond")
    args = parser.parse_args()
    if args.command == "bind":
        bind(args.database, args.conversation, args.link)
        return
    config = Path.home() / ".config/llm-gateway/anchor-receiver.json"
    entry = json.loads(config.read_text())
    source, _, target, _ = os.environ["SSH_CONNECTION"].split()
    check_lan(entry["network"], source, target)
    path = Path(entry["database"])
    data = sys.stdin.buffer.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError("Anchor packet too large")
    request = json.loads(data)
    if request["version"] != 1 or not re.fullmatch("[0-9a-f]{32}", request["link"]):
        raise ValueError("Invalid anchor request")
    sys.stdout.buffer.write(encode(exchange(path, request["link"], request["packet"])))


if __name__ == "__main__":
    main()
