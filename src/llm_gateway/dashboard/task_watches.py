"""Durable local task notifications. No subprocess or model needs to remain attached."""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import socket
import sqlite3
import subprocess
import time
import uuid

DEFAULT_ROOT = Path.home() / ".local/share/llm-gateway/chat"
LIMIT = 1024
SCHEMA = """
CREATE TABLE IF NOT EXISTS task_watches (
    id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    source TEXT NOT NULL REFERENCES turns(id) ON DELETE CASCADE,
    producer TEXT NOT NULL, task_group TEXT NOT NULL, run TEXT NOT NULL, expires REAL NOT NULL,
    state TEXT NOT NULL DEFAULT 'waiting', outcome TEXT, delivery_turn TEXT,
    UNIQUE(conversation_id,producer,task_group,run)
)"""


def initialize(db):
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    if "campaign" in {row[1] for row in db.execute("PRAGMA table_info(task_watches)")}:
        db.execute("ALTER TABLE task_watches RENAME TO legacy_watches")
        db.execute(SCHEMA)
        db.execute("""INSERT INTO task_watches SELECT id, conversation_id, source,
            CASE WHEN campaign='' THEN '' ELSE 'benchmarking' END, campaign, run, expires,
            state, outcome, delivery_turn FROM legacy_watches""")
        db.execute("DROP TABLE legacy_watches")
    else:
        db.execute(SCHEMA)


def routes():
    try:
        config = json.loads(os.getenv("GATEWAY_TASK_SOCKETS", "{}"))
    except ValueError:
        return {}
    if not isinstance(config, dict) or not hasattr(socket, "AF_UNIX"):
        return {}
    return {key: path for key, path in config.items()
            if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", key)
            and isinstance(path, str) and path.startswith("/")}


def hint(root, turn):
    producers = sorted(routes())
    if not producers and os.getenv("GATEWAY_TASK_WATCHES") != "1":
        return ""
    cmd = shlex.join(["python3", str(Path(__file__).resolve()), "--root", str(root)])
    register_cmd = f"{cmd} watch {turn} RUN_ID"
    managed = ""
    if producers:
        managed = (f"Only for jobs already running without a watch from {', '.join(producers)} use "
                   f"'{register_cmd} --producer PRODUCER --group GROUP' after launch. "
                   "Use the producer's exact group (campaign name) and run ID. "
                   "Exchange IDs only. Use the task summary, never open private receipts. ")
    config = os.getenv("GATEWAY_TASK_LAUNCHERS")
    if config and producers:
        managed = (f"For an authorized preinstalled campaign use ONE command: "
                   f"'{cmd} launch {turn} PRODUCER GROUP RUN_ID --config {shlex.quote(config)}'. "
                   "It submits and registers the watch together. Choose a fresh run ID for every repeat. Do not register twice or retry an uncertain submission. " + managed)
    return (f"\n\n[Gateway background tasks] {managed}"
            f"For independent callback jobs register with '{register_cmd}' and arrange for the worker to call "
            f"'{cmd} finish WATCH_ID completed' or 'failed'. Use unique run IDs. "
            "After verified registration, tell the user and END this turn. Gateway starts a fresh "
            "turn on completion. Do not poll or keep a terminal open. Use list or cancel WATCH_ID "
            "to inspect or stop notifications. Do not register another watch for the same result.")


def register(db, source, run, producer="", group="", hours=24):
    if bool(producer) != bool(group):
        raise ValueError("Provide both producer and group, or neither for a callback")
    for value in [run] + ([producer, group] if producer else []):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", value):
            raise ValueError("Use a unique alphanumeric job name with optional dots, dashes or underscores")
    if not 1 <= hours <= 168:
        raise ValueError("Choose a timeout between 1 and 168 hours")
    db.execute("BEGIN IMMEDIATE")
    row = db.execute("""SELECT t.conversation_id FROM turns t JOIN conversations c ON c.id=t.conversation_id
        WHERE t.id=? AND t.state='running' AND t.stop_requested=0 AND t.surface IN ('local','mobile')
        AND c.provider IN ('codex','codex_api') AND c.mode='coding'""", (source,)).fetchone()
    if not row:
        raise ValueError("Registration requires the current running Codex coding turn")
    cid = row[0]
    db.execute("""INSERT INTO task_watches(id,conversation_id,source,producer,task_group,run,expires)
        VALUES(?,?,?,?,?,?,?) ON CONFLICT(conversation_id,producer,task_group,run) DO NOTHING""",
               (uuid.uuid4().hex, cid, source, producer, group, run, time.time() + hours * 3600))
    return dict(db.execute("SELECT * FROM task_watches WHERE conversation_id=? AND producer=? AND task_group=? AND run=?",
                           (cid, producer, group, run)).fetchone())


def finish(db, wid, result):
    if result not in ("completed", "failed"):
        raise ValueError("Unknown task outcome")
    if not db.execute("""UPDATE task_watches SET state='ready',outcome=?
        WHERE id=? AND producer='' AND state='waiting'""", (result, wid)).rowcount:
        row = db.execute("SELECT outcome FROM task_watches WHERE id=? AND producer=''", (wid,)).fetchone()
        if not row or row[0] != result:
            raise ValueError("Unknown, cancelled or conflicting task")


def exchange(endpoint, query):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(2)
        client.connect(endpoint)
        client.sendall(json.dumps(query, separators=(",", ":")).encode() + b"\n")
        with client.makefile("rb") as stream:
            raw = stream.readline(LIMIT + 1)
    if len(raw) > LIMIT or not raw.endswith(b"\n"):
        raise ValueError("Invalid status frame")
    return json.loads(raw)


def result_summary(identity, reply):
    fields = {"model", "benchmark", "metric", "methodology", "thinking", "validation",
              "qualification", "score", "samples", "previous_score", "schema"}
    if (not isinstance(reply, dict) or set(reply) != fields | set(identity)
            or reply["schema"] != "task-result/1" or any(reply[k] != v for k, v in identity.items())
            or reply["validation"] != "validated" or reply["qualification"] not in ("passed", "failed", "not_assessed")
            or reply["thinking"] not in ("on", "off", "default")
            or type(reply["samples"]) is not int or not 0 < reply["samples"] <= 1000000):
        return ""
    for k in ("model", "benchmark", "methodology", "metric"):
        if not isinstance(reply[k], str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9:._-]{0,95}", reply[k]):
            return ""
    score, old = reply["score"], reply["previous_score"]
    if any(type(v) not in (int, float) or not 0 <= v <= 1 for v in ([score] if old is None else [score, old])):
        return ""
    comparison = "" if old is None else f", previous {old:.2%} ({100*(score-old):+.2f} pp)"
    return (f". {reply['model']} {reply['benchmark']} {score:.2%} on {reply['samples']} samples{comparison}. "
            f"{reply['metric']}, {reply['methodology']}, thinking {reply['thinking']}. "
            f"Validated score. Qualification {reply['qualification']}")


def task_outcome(job):
    if not job["producer"]:
        return None
    try:
        endpoint = routes()[job["producer"]]
        identity = {"producer": job["producer"], "group": job["task_group"], "task_id": job["run"]}
        reply = exchange(endpoint, dict(identity, schema="task-status-request/1"))
        if (not isinstance(reply, dict) or set(reply) != {*identity, "state", "completed", "total", "schema"}
                or reply["schema"] != "task-status/1" or any(reply[k] != v for k, v in identity.items())
                or reply["state"] not in ("completed", "partial", "interrupted", "failed")):
            return None
        done, total = reply["completed"], reply["total"]
        if type(done) is not int or type(total) is not int or not 0 <= done <= total <= 1000000:
            return None
        if reply["state"] == "completed" and (not total or done != total):
            return None
        text = f"{reply['state']} ({done}/{total} completed)"
        if reply["state"] == "completed":
            try:
                text += result_summary(identity, exchange(endpoint, dict(identity, schema="task-result-request/1")))
            except (OSError, KeyError, TypeError, ValueError, RecursionError):
                pass  # A status-only producer is sufficient to wake the chat.
        return text
    except (OSError, KeyError, TypeError, ValueError, RecursionError):
        return None


def ready(store):
    with store._db() as db:
        waiting = db.execute("SELECT * FROM task_watches WHERE state='waiting'").fetchall()
    for job in waiting:
        outcome = task_outcome(job)
        if not outcome and time.time() >= job["expires"]:
            outcome = "notification timeout (task outcome unknown)"
        if outcome:
            with store._db() as db:
                db.execute("UPDATE task_watches SET state='ready',outcome=? WHERE id=? AND state='waiting'",
                           (outcome, job["id"]))
    with store._db() as db:
        return [dict(r) for r in db.execute("""SELECT w.*,t.surface FROM task_watches w
            JOIN turns t ON t.id=w.source WHERE w.state='ready' AND t.stop_requested=0
            AND NOT EXISTS (SELECT 1 FROM turns WHERE conversation_id=w.conversation_id AND state='running')
            AND NOT EXISTS (SELECT 1 FROM auto_continuations WHERE conversation_id=w.conversation_id
                            AND state IN ('scheduled','running')) ORDER BY w.rowid""")]


def claim(db, cid, wid, turn):
    # Same transaction as INSERT INTO turns. A concurrent scheduler or cancellation wins only once.
    return db.execute("""UPDATE task_watches SET state='dispatched', delivery_turn=?
        WHERE id=? AND conversation_id=? AND state='ready'
        AND NOT EXISTS (SELECT 1 FROM auto_continuations WHERE conversation_id=?
                        AND state IN ('scheduled','running'))
        AND EXISTS (SELECT 1 FROM turns WHERE id=task_watches.source AND stop_requested=0)""",
                      (turn, wid, cid, cid)).rowcount


def prompt(job):
    name = "/".join(filter(None, (job["producer"], job["task_group"], job["run"])))
    outcome = job["outcome"]
    follow_up = (
        "Report the supplied score, sample count and comparison if present. Otherwise report execution status."
        if outcome.split()[0] == "completed" else
        "Report the execution outcome and one concrete next action. Use the producer's public task summary "
        "if available. Continue diagnosis and repair when already authorized. A retry requires an identified "
        "fix or separate authorization."
    )
    return (f"[Gateway task update] {name} — {outcome}. {follow_up} "
            "Do not open private receipts. Follow the latest user instructions and stay within their authorized scope.")


def launch(db, args):
    argv = json.loads(args.config.read_text()).get(args.producer)
    if not isinstance(argv, list) or not argv or not all(isinstance(v, str) and v for v in argv):
        raise ValueError("No configured launcher for producer")
    job = register(db, args.turn, args.run, args.producer, args.group)
    if db.execute("SELECT changes()").fetchone()[0] != 1:
        raise ValueError("Already registered. Check existing watch before retrying")
    db.commit()  # Never hold the chat write lock across a remote submission.
    try:
        proc = subprocess.run([*argv, args.group, args.run], capture_output=True, timeout=90)
        expected = dict(schema="task-status-request/1", producer=args.producer, group=args.group, task_id=args.run)
        if proc.returncode or len(proc.stdout) > LIMIT or json.loads(proc.stdout) != expected:
            raise ValueError("unconfirmed")
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        raise ValueError(f"Submission unconfirmed. Watch {job['id']} retained. Check before retrying") from exc
    return {"watch": job["id"], "state": job["state"], "task": expected}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(os.getenv("CHAT_DATA_ROOT", DEFAULT_ROOT)))
    commands = parser.add_subparsers(dest="action", required=True)
    start = commands.add_parser("launch")
    for field in ("turn", "producer", "group", "run"):
        start.add_argument(field)
    start.add_argument("--config", type=Path, required=True)
    watch = commands.add_parser("watch")
    watch.add_argument("turn")
    watch.add_argument("run")
    watch.add_argument("--producer", default="")
    watch.add_argument("--group", default="")
    watch.add_argument("--hours", type=int, default=24)
    end = commands.add_parser("finish")
    end.add_argument("id")
    end.add_argument("result", choices=["completed", "failed"])
    commands.add_parser("cancel").add_argument("id")
    commands.add_parser("list")
    args = parser.parse_args()
    try:
        with sqlite3.connect((args.root / "conversations.sqlite3").resolve().as_uri() + "?mode=rw",
                             uri=True, timeout=10) as db:
            db.row_factory = sqlite3.Row
            if args.action == "launch":
                output = launch(db, args)
            elif args.action == "watch":
                output = register(db, args.turn, args.run, args.producer, args.group, args.hours)
            elif args.action == "finish":
                finish(db, args.id, args.result)
                output = {"id": args.id, "result": args.result}
            elif args.action == "cancel":
                count = db.execute("UPDATE task_watches SET state='cancelled' WHERE id=? "
                                   "AND state IN ('waiting','ready')", (args.id,)).rowcount
                output = {"cancelled": count}
            else:
                output = [dict(r) for r in db.execute("SELECT * FROM task_watches ORDER BY rowid DESC LIMIT 100")]
        print(json.dumps(output))
    except (sqlite3.Error, ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
