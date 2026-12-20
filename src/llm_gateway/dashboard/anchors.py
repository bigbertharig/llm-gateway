"""Opt-in two-way sync of selected Codex transcripts over operator-configured SSH.

One end opens SSH for both directions. Its idle connection carries refresh
requests from the other Gateway. Only an already-bound link can select a chat.
"""
from __future__ import annotations

import argparse
import asyncio
from contextlib import closing, contextmanager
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
import select
import subprocess
import sys
import time
from uuid import uuid4

SCHEMA = """
CREATE TABLE IF NOT EXISTS chat_anchors (
    conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
    link TEXT UNIQUE NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('linked','forked','unlinked')),
    checked_at TEXT
)
"""
QUEUE = """CREATE TABLE IF NOT EXISTS chat_anchor_requests (
    id TEXT PRIMARY KEY, link TEXT NOT NULL, expires REAL NOT NULL, action TEXT NOT NULL, result TEXT
)"""
CHECKPOINTS = """CREATE TABLE IF NOT EXISTS chat_anchor_turn_checkpoints (
    turn_id TEXT PRIMARY KEY REFERENCES turns(id) ON DELETE CASCADE, payload TEXT NOT NULL
)"""
CHECKPOINT_LIMIT = 256 * 1024
ACTIONS = {"refresh", "continue", "preview"}
CHECK_STATES = {"linked", "busy", "retry", "unavailable", "forked", "unlinked"}
CHECK_ERRORS = (OSError, ValueError, KeyError, TypeError, sqlite3.Error, subprocess.SubprocessError)
STATUS = """(SELECT state FROM chat_anchors WHERE conversation_id=conversations.id) AS anchor_state,
            (SELECT checked_at FROM chat_anchors WHERE conversation_id=conversations.id) AS anchor_checked_at"""
LIMIT = 16 * 1024 * 1024
REMOTE = "python3 ~/llm-gateway/src/llm_gateway/dashboard/anchors.py "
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


def bounded_texts(values, width):
    return list(dict.fromkeys(value.strip()[:width] for value in values
                              if isinstance(value, str) and value.strip()))


def unfinished_checkpoint(db, cid, last_message_at, *, preview=False):
    turn = db.execute("SELECT id,prompt,state,created_at,stop_requested,steers,attachments,activity FROM turns "
                      "WHERE conversation_id=? ORDER BY created_at DESC,rowid DESC LIMIT 1", (cid,)).fetchone()
    states = ("running", "failed", "interrupted") if preview else ("failed", "interrupted")
    if not turn or turn["state"] not in states or turn["stop_requested"]:
        return None
    if last_message_at and datetime.fromisoformat(turn["created_at"]) < datetime.fromisoformat(last_message_at):
        return None
    db.execute(CHECKPOINTS)
    saved = db.execute("SELECT payload FROM chat_anchor_turn_checkpoints WHERE turn_id=?", (turn["id"],)).fetchone()
    previous = json.loads(saved[0]) if saved else {}
    requests = previous.get("requests", []) + [turn["prompt"]]
    requests.extend(item.get("content") for item in json.loads(turn["steers"] or "[]") if isinstance(item, dict))
    progress = previous.get("progress", [])
    files = previous.get("files", [])
    for event in json.loads(turn["activity"] or "[]"):
        item = event.get("item") if isinstance(event, dict) else None
        if not isinstance(item, dict) or event.get("method") != "item/completed":
            continue
        if item.get("type") in ("agentMessage", "plan"):
            progress.append(item.get("text"))
        if item.get("type") == "fileChange":
            files.extend(change.get("path") for change in item.get("changes", []) if isinstance(change, dict))
    requests = bounded_texts(requests, 3000)
    if len(requests) > 8:
        requests = requests[:1] + requests[-7:]
    checkpoint = {"requests": requests,
                  "progress": bounded_texts(progress, 1200)[-8:],
                  "files": bounded_texts(files, 240)[-16:],
                  "attachments": previous.get("attachments", 0) + len(json.loads(turn["attachments"] or "[]"))}
    if preview:
        due = db.execute("SELECT due_at FROM auto_continuations WHERE source_turn_id=? AND state='scheduled'",
                         (turn["id"],)).fetchone()
        checkpoint.update(turn_state=turn["state"], due_at=due[0] if due else None)
    return checkpoint


def handoff_result(result):
    """Read a peer's result without treating its checkpoint as local instructions."""
    if isinstance(result, str):
        result = {"state": result}
    if not isinstance(result, dict):
        raise ValueError("Invalid anchor check result")
    state = result.get("state")
    if not isinstance(state, str) or state not in CHECK_STATES:
        raise ValueError("Invalid anchor check result")
    checkpoint = result.get("checkpoint")
    if checkpoint is not None:
        if state != "linked" or not isinstance(checkpoint, dict) or len(encode(checkpoint)) > CHECKPOINT_LIMIT:
            raise ValueError("Invalid anchor checkpoint")
        for key, count, width in (("requests", 8, 3000), ("progress", 8, 1200), ("files", 16, 240)):
            values = checkpoint.get(key)
            if not isinstance(values, list) or len(values) > count or any(
                    not isinstance(value, str) or len(value) > width for value in values):
                raise ValueError("Invalid anchor checkpoint fields")
        if type(checkpoint.get("attachments")) is not int or checkpoint["attachments"] < 0:
            raise ValueError("Invalid anchor checkpoint attachments")
        if "turn_state" in checkpoint:
            if checkpoint["turn_state"] not in ("running", "interrupted", "failed"):
                raise ValueError("Invalid peer turn state")
            due_at = checkpoint.get("due_at")
            if due_at is not None and (not isinstance(due_at, str) or len(due_at) > 40
                                       or datetime.fromisoformat(due_at).tzinfo is None):
                raise ValueError("Invalid peer retry time")
    return {"state": state, **({"checkpoint": checkpoint} if checkpoint else {})}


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
        if request["state"] in ("continue", "preview"):
            if head["count"] != n or head["hash"] != request["hash"]:
                return {"state": "retry"}
            if request["state"] == "preview":
                checkpoint = unfinished_checkpoint(db, cid, rows[-1][2] if rows else None, preview=True)
                return {"state": "linked", **({"checkpoint": checkpoint} if checkpoint else {})}
            if db.execute("SELECT 1 FROM turns WHERE conversation_id=? AND state='running'", (cid,)).fetchone() or db.execute(
                    "SELECT 1 FROM auto_continuations WHERE conversation_id=? AND state='running'", (cid,)).fetchone():
                return {"state": "busy"}
            db.execute("UPDATE auto_continuations SET state='cancelled',updated_at=?,"
                       "error='Superseded by a continuation on the linked Gateway' "
                       "WHERE conversation_id=? AND state='scheduled'", (now(), cid))
            checkpoint = unfinished_checkpoint(db, cid, rows[-1][2] if rows else None)
            result = mark("linked")
            if checkpoint:
                result["checkpoint"] = checkpoint
            return result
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


def configured_paths(entry):
    paths = entry.get("paths")
    if paths is None:
        paths = [entry]
    if not isinstance(paths, list) or not 1 <= len(paths) <= 4 or not all(isinstance(route, dict) for route in paths):
        raise ValueError("Expected one to four approved LAN paths")
    return list(dict.fromkeys((route["host"], route["address"], route["network"]) for route in paths))


def check_receiver_network(entry, source, target):
    networks = entry.get("networks", [entry.get("network")])
    if not isinstance(networks, list) or not 1 <= len(networks) <= 4:
        raise ValueError("Expected one to four approved receiver networks")
    for network in networks:
        try:
            check_lan(network, source, target)
            return
        except ValueError:
            continue
    raise ValueError("Both endpoints must share an approved private LAN")


def try_paths(entry, operation):
    last_error = None
    for route in configured_paths(entry):
        try:
            return operation(*route)
        except (OSError, subprocess.SubprocessError) as exc:
            last_error = exc
    raise ConnectionError("No configured LAN path reached the peer") from last_error


def lan_ssh(alias, address, network):
    address = str(ipaddress.IPv4Address(address))
    # A UDP route lookup sends no traffic. Bind SSH to this interface even on a dual-homed host.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
        route.connect((address, 22))
        source = route.getsockname()[0]
    try:
        check_lan(network, source, address)
    except ValueError as exc:
        raise ConnectionError("This interface is not on the approved peer LAN") from exc
    if not re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}", alias):
        raise ValueError("Invalid SSH host alias")

    return ["ssh", "-T", "-b", source, "-oHostname=" + address, "-oProxyCommand=none",
            "-oControlPath=none", "-oPermitLocalCommand=no", "-oBatchMode=yes",
            "-oStrictHostKeyChecking=yes", "-oConnectTimeout=5", "-oServerAliveInterval=30", "-oServerAliveCountMax=2",
            "-oClearAllForwardings=yes",
            "-oForwardAgent=no", alias]


def ssh_command(alias, address, network, action):
    return lan_ssh(alias, address, network) + [REMOTE + action]


def poll(path, alias, link, address, network, action="refresh", requested_by_peer=False):
    command = ssh_command(alias, address, network, "respond")

    def send(packet):
        data = encode({"version": 1, "link": link, "packet": packet})
        if len(data) > LIMIT:
            raise ValueError("Anchor packet too large")
        result = subprocess.run(
            command,
            input=data, capture_output=True, timeout=8, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if len(result.stdout) > LIMIT:
            raise ValueError("Anchor response too large")
        return json.loads(result.stdout)

    result = sync(path, link, send)
    if result != "linked" or action == "refresh":
        return result
    if requested_by_peer:
        peer = send(None)
        if peer["state"] != "head":
            return peer["state"]
        return handoff_result(exchange(path, link, {**peer, "state": action}))
    local = exchange(path, link)
    if local["state"] != "head":
        return local["state"]
    return handoff_result(send({**local, "state": action}))


def configured_links(entry):
    """Support the original single-link configuration during rolling updates."""
    links = entry.get("links", [entry.get("link")])
    if not isinstance(links, list) or not all(
            isinstance(link, str) and re.fullmatch("[0-9a-f]{32}", link) for link in links):
        raise ValueError("Expected a list of anchor IDs")
    return list(dict.fromkeys(links))


def load_peer(root):
    config = root / "anchor-peer.json"
    if config.is_file():
        return json.loads(config.read_text(encoding="utf-8-sig"))
    return None


def read_one(path, sql, params):
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        return db.execute(sql, params).fetchone()


def queue_update(path, sql, params):
    with transaction(path) as db:
        db.execute(sql, params)


def enqueue(path, link, request_id, expires, action):
    with transaction(path) as db:
        db.execute(QUEUE)
        db.execute("DELETE FROM chat_anchor_requests WHERE expires<=?", (time.time(),))
        db.execute("INSERT INTO chat_anchor_requests VALUES (?,?,?,?,NULL)", (request_id, link, expires, action))


async def check_peer(path, entry, link, action, requested_by_peer=False):
    try:
        return await asyncio.to_thread(
            try_paths, entry, lambda alias, address, network:
                poll(path, alias, link, address, network, action, requested_by_peer))
    except CHECK_ERRORS as exc:
        log.warning("Chat anchor check deferred (%s)", type(exc).__name__)
        return "unavailable"


async def refresh(path, cid, action="refresh", *, timeout=30):
    if action not in ACTIONS:
        raise ValueError("Invalid anchor action")
    anchor = await asyncio.to_thread(
        read_one, path, "SELECT link,state FROM chat_anchors WHERE conversation_id=?", (cid,))
    if not anchor or anchor[1] != "linked":
        return anchor[1] if anchor else "unlinked"
    link = anchor[0]
    entry = load_peer(path.parent)
    if entry is not None:
        if link not in configured_links(entry):
            return "unavailable"
        return await check_peer(path, entry, link, action)
    receiver = Path.home() / ".config/llm-gateway/anchor-receiver.json"
    if not receiver.is_file() or Path(json.loads(receiver.read_text())["database"]).resolve() != path.resolve():
        return "unavailable"
    request_id = uuid4().hex
    expires = time.time() + timeout
    await asyncio.to_thread(enqueue, path, link, request_id, expires, action)
    try:
        while time.time() < expires:
            row = await asyncio.to_thread(
                read_one, path, "SELECT result FROM chat_anchor_requests WHERE id=?", (request_id,))
            if row and row[0]:
                result = handoff_result(json.loads(row[0]) if row[0].startswith("{") else row[0])
                return result["state"] if action == "refresh" else result
            await asyncio.sleep(.4)
        return "unavailable"
    finally:
        await asyncio.to_thread(queue_update, path, "DELETE FROM chat_anchor_requests WHERE id=?", (request_id,))


async def respond_to_peer(path, entry, link, action, head=None):
    if not entry or action not in ACTIONS or link not in configured_links(entry):
        return "unavailable"
    # Matching histories need only the existing authenticated connection.
    # exchange checks the digest and running turns under the same write lock.
    if action in ("continue", "preview") and isinstance(head, dict) and head.get("state") == "head":
        result = await asyncio.to_thread(exchange, path, link, {**head, "state": action})
        if result["state"] != "retry":
            return handoff_result(result)
    return await check_peer(path, entry, link, action, requested_by_peer=True)


async def listen_for_requests(root, path, route):
    command = ssh_command(*route, "requests")
    # Older receivers ignore this opt-in and send the original three fields.
    command[-1] = "GATEWAY_ANCHOR_HEAD=1 " + command[-1]
    proc = await asyncio.create_subprocess_exec(
        *command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        while line := await proc.stdout.readline():
            request_id, link, action, *extra = json.loads(line)
            result = await respond_to_peer(path, load_peer(root), link, action, *extra)
            proc.stdin.write(encode([request_id, result]) + b"\n")
            await proc.stdin.drain()
    finally:
        if proc.returncode is None:
            try:
                proc.terminate()
            except ProcessLookupError:
                pass
        await proc.wait()


async def watch(root):
    """Receive refresh requests on an idle outbound SSH connection."""
    path = root / "conversations.sqlite3"
    while True:
        try:
            entry = load_peer(root)
            if entry and configured_links(entry):
                for route in configured_paths(entry):
                    try:
                        await listen_for_requests(root, path, route)
                    except CHECK_ERRORS as exc:
                        log.warning("Chat anchor request path deferred (%s)", type(exc).__name__)
        except CHECK_ERRORS as exc:
            log.warning("Chat anchor request connection deferred (%s)", type(exc).__name__)
        await asyncio.sleep(15)


def read_request_reply(fd, expires):
    """Bound even a partial line to the queue deadline so SSH can reconnect."""
    deadline = time.monotonic() + max(0, expires - time.time())
    data = bytearray()
    limit = CHECKPOINT_LIMIT + 1024
    while len(data) < limit:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
            return None
        chunk = os.read(fd, min(65536, limit - len(data)))
        if not chunk:
            return None
        data.extend(chunk)
        if b"\n" in chunk:
            return bytes(data)
        # Desktop e69251a wrote a literal backslash-n. Only accept it after
        # a complete JSON array, never inside a split checkpoint string.
        if data.endswith(b"]\\n"):
            try:
                json.loads(data[:-2])
            except ValueError:
                continue
            return bytes(data[:-2])
    raise ValueError("Anchor reply too large")


def respond_to_requests(path):
    with transaction(path) as db:
        db.execute(QUEUE)
    while True:
        row = read_one(path, """SELECT q.id,q.link,q.action,q.expires FROM chat_anchor_requests q
            JOIN chat_anchors a ON a.link=q.link AND a.state='linked'
            WHERE q.result IS NULL AND q.expires>? ORDER BY q.expires LIMIT 1""", (time.time(),))
        if not row:
            if select.select([sys.stdin.buffer], [], [], .4)[0]:
                return
            continue
        expires = row[3]
        row = row[:3]
        if os.getenv("GATEWAY_ANCHOR_HEAD") == "1" and row[2] in ("continue", "preview"):
            row = [*row, exchange(path, row[1])]
        sys.stdout.buffer.write(encode(row) + b"\n")
        sys.stdout.buffer.flush()
        reply = read_request_reply(sys.stdin.buffer.fileno(), expires)
        if not reply:
            return
        request_id, result = json.loads(reply)
        if request_id != row[0]:
            raise ValueError("Invalid anchor check response")
        result = handoff_result(result)
        queue_update(path, "UPDATE chat_anchor_requests SET result=? WHERE id=?",
                     (encode(result).decode(), request_id))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("bind")
    setup.add_argument("database", type=Path)
    setup.add_argument("conversation")
    setup.add_argument("link")
    commands.add_parser("respond")
    commands.add_parser("requests")
    args = parser.parse_args()
    if args.command == "bind":
        bind(args.database, args.conversation, args.link)
        return
    config = Path.home() / ".config/llm-gateway/anchor-receiver.json"
    entry = json.loads(config.read_text())
    source, _, target, _ = os.environ["SSH_CONNECTION"].split()
    check_receiver_network(entry, source, target)
    path = Path(entry["database"])
    if args.command == "requests":
        respond_to_requests(path)
        return
    data = sys.stdin.buffer.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError("Anchor packet too large")
    request = json.loads(data)
    if request["version"] != 1 or not re.fullmatch("[0-9a-f]{32}", request["link"]):
        raise ValueError("Invalid anchor request")
    sys.stdout.buffer.write(encode(exchange(path, request["link"], request["packet"])))


if __name__ == "__main__":
    main()
