#!/usr/bin/env python3
"""Drive repo-analyzer shard work through Gateway leases and SSH transport.

The worker receives only a fixed repo-index shard payload. It cannot choose work,
submit jobs, merge results, or execute a controller-supplied shell program.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import select
import shlex
import subprocess
import sys
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import ExitStack, contextmanager
from pathlib import Path

from llm_gateway.fleet import FleetError, FleetScheduler
from llm_gateway.fleet_ssh import PooledHost, private_control_path, ssh_command, worker_connections


KINDS = {"repo_index_shard", "repo_language_facts_shard"}
SLOT_POLICIES = {"fixed", "safe", "balanced", "saturate", "adaptive"}
CAPABILITY_SCHEMA = "repo-analyzer-worker-capabilities/1"
HOST_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+$")


def parse_node(value: str) -> tuple[str, str]:
    if "=" not in value:
        raise argparse.ArgumentTypeError("node must be NODE_ID=SSH_HOST")
    node, host = value.split("=", 1)
    if not HOST_PATTERN.fullmatch(node) or not HOST_PATTERN.fullmatch(host):
        raise argparse.ArgumentTypeError("node and host use only letters, digits, dot, dash, underscore")
    return node, host


def parse_node_slots(value: str) -> tuple[str, int]:
    node, separator, count = value.partition("=")
    if not separator or not HOST_PATTERN.fullmatch(node) or not re.fullmatch(r"[0-9]{1,2}", count):
        raise argparse.ArgumentTypeError("node slots must be NODE_ID=COUNT with COUNT from 1 to 64")
    slots = int(count)
    if not 1 <= slots <= 64:
        raise argparse.ArgumentTypeError("node slots must be from 1 to 64")
    return node, slots


def shared_path(value: str | Path, root: Path) -> Path:
    path = Path(value).resolve()
    try:
        path.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"fleet artifact must be under shared root {root}: {path}") from exc
    return path


def verify_worker_identity(node, host):
    result = subprocess.run(
        ssh_command(host, "cat /proc/sys/kernel/hostname"),
        capture_output=True, text=True, timeout=10, check=False,
    )
    if result.returncode or result.stdout.strip() != node:
        raise RuntimeError(f"worker identity check failed for {node}")


@contextmanager
def reserve_workers(root, nodes):
    """Cooperating runners share advisory locks on the Pi's ext4 volume."""
    import fcntl

    if len(set(nodes.values())) != len(nodes):
        raise ValueError("duplicate worker host")
    directory = shared_path(root / ".gateway-worker-reservations", root)
    directory.mkdir(mode=0o700, exist_ok=True)
    with ExitStack() as owners:
        for node in sorted(nodes):
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", node):
                raise ValueError("invalid reservation identity")
            # Keep the inode across owners. Unlinking a locked file can split ownership.
            descriptor = os.open(directory / (node + ".lock"),
                                 os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            owners.callback(os.close, descriptor)
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError(f"worker already reserved: {node}") from exc
        with ThreadPoolExecutor() as pool:
            checks = [pool.submit(verify_worker_identity, node, host) for node, host in nodes.items()]
            for check in checks:
                check.result()
        yield


def read_cpu_temperature(host: str | PooledHost) -> float:
    """Read the hottest named CPU zone in degrees Celsius over one bounded SSH call."""
    # Use only shell builtins on the board. Launching an interpreter for each
    # reading adds load to the CPU being measured.
    probe = """
for zone in /sys/class/thermal/thermal_zone*; do
    read -r kind < "$zone/type" || exit 1
    if [ "$kind" = cpu-thermal ]; then
        read -r temp < "$zone/temp" || exit 1
        echo "$temp"
    fi
done
"""
    result = subprocess.run(
        ssh_command(host, probe),
        capture_output=True, text=True, timeout=10, check=False,
    )
    if result.returncode:
        raise RuntimeError("CPU temperature probe failed")
    readings = result.stdout.splitlines()
    if not readings or not all(re.fullmatch(r"[0-9]{1,9}", value) for value in readings):
        raise RuntimeError("CPU temperature readings missing or invalid")
    return max(map(int, readings)) / 1000


def temperature_check(host: str | PooledHost, maximum: float) -> dict:
    try:
        temperature = read_cpu_temperature(host)
    except (OSError, subprocess.SubprocessError, RuntimeError, ValueError):
        return {"admitted": False, "temperature_c": None, "reason": "probe_failed"}
    if not math.isfinite(temperature) or temperature < 0:
        return {"admitted": False, "temperature_c": None, "reason": "invalid_reading"}
    admitted = temperature <= maximum
    return {
        "admitted": admitted,
        "temperature_c": temperature,
        "reason": "within_limit" if admitted else "above_limit",
    }


class ThermalGuard:
    """Gate new work using controller time. Never interrupt an existing claim."""

    interval = 3.0
    freshness = 8.0
    cooldown_timeout = 60.0

    def __init__(self, maximum, resume):
        self.maximum = maximum
        self.resume = resume
        self.samples = {}
        self.cool = {}
        self.blocked = set()
        self.probes = {}
        self.started = time.monotonic()
        self.counts = {}
        self.peaks = {}
        self.events = []

    def transition(self, node, blocked, reason, temperature, now):
        if blocked == (node in self.blocked):
            return
        if blocked:
            self.blocked.add(node)
        else:
            self.blocked.remove(node)
        event = {"node": node, "blocked": blocked, "reason": reason,
                 "temperature_c": temperature, "seconds": round(now - self.started, 3)}
        self.events.append(event)
        print(json.dumps({"thermal_transition": event}), file=sys.stderr, flush=True)

    def observe(self, node, result, started, now):
        self.counts[node] = self.counts.get(node, 0) + 1
        self.samples[node] = started
        temp = result["temperature_c"]
        stale = now - started >= self.freshness
        if not stale and temp is not None:
            self.peaks[node] = max(self.peaks.get(node, temp), temp)
        if stale or not result["admitted"]:
            self.cool[node] = 0
            self.transition(node, True, "stale" if stale else result["reason"], temp, now)
        elif node in self.blocked:
            self.cool[node] = self.cool.get(node, 0) + 1 if temp <= self.resume else 0
            if self.cool[node] >= 2:
                self.transition(node, False, "cooled", temp, now)

    def poll(self, pool, nodes):
        now = time.monotonic()
        ready = set()
        for node, host in nodes.items():
            last = self.samples.get(node)
            if last is not None and now - last >= self.freshness:
                self.cool[node] = 0
                self.transition(node, True, "stale", None, now)
            if node in self.probes and self.probes[node][1].done():
                started, future = self.probes.pop(node)
                self.observe(node, future.result(), started, now)
            last = self.samples.get(node)
            if node not in self.probes and (last is None or now - last >= self.interval):
                self.probes[node] = (now, pool.submit(temperature_check, host, self.maximum))
            if last is not None and node not in self.blocked:
                ready.add(node)
        return frozenset(ready)


def discover_worker(
    host: str | PooledHost,
    deployment: Path,
    shared_root: Path,
    kind: str,
    policy: str,
    timeout: int = 10,
) -> dict:
    """Ask the fixed-function worker to measure and recommend its own capacity."""
    command = [
        "env",
        f"PYTHONPATH={deployment / 'src'}",
        "python3",
        "-m",
        "repo_analyzer.swarm_worker",
        "--shared-root",
        str(shared_root),
        "--capabilities",
        "--kind",
        kind,
        "--slot-policy",
        policy,
    ]
    completed = subprocess.run(
        ssh_command(host, shlex.join(command)),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if completed.returncode:
        raise RuntimeError((completed.stderr or "worker discovery failed")[-1800:])
    try:
        capability = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError("worker returned invalid capability JSON") from exc
    if not isinstance(capability, dict):
        raise RuntimeError("worker returned invalid capabilities")
    slots = capability.get("recommended_slots")
    if capability.get("schema") != CAPABILITY_SCHEMA or type(slots) is not int or not 1 <= slots <= 64:
        raise RuntimeError("worker returned invalid capabilities")
    return capability


class WorkerSession:
    """One fixed-function process on a worker; Gateway still owns every lease."""

    def __init__(self, host: str | PooledHost, deployment: Path, shared_root: Path):
        command = [
            "env",
            f"PYTHONPATH={deployment / 'src'}",
            "python3",
            "-m",
            "repo_analyzer.swarm_worker",
            "--shared-root",
            str(shared_root),
        ]
        self.process = subprocess.Popen(
            ssh_command(host, shlex.join(command), stream=True),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )

    def execute(self, claim: dict, timeout: int) -> dict:
        if self.process.poll() is not None:
            raise RuntimeError("worker session exited before receiving work")
        payload = claim["payload"]
        unit = {
            "schema": "gateway-analyzer-work/1",
            "kind": claim["kind"],
            "claim": claim["claim"],
            "manifest": payload["manifest"],
            "shard": payload["shard"],
            "results_dir": payload["results_dir"],
        }
        assert self.process.stdin is not None and self.process.stdout is not None
        self.process.stdin.write(json.dumps(unit, sort_keys=True) + "\n")
        self.process.stdin.flush()
        ready, _, _ = select.select([self.process.stdout], [], [], timeout)
        if not ready:
            raise TimeoutError(f"worker exceeded {timeout} seconds")
        line = self.process.stdout.readline()
        if not line:
            error = self.process.stderr.read()[-1800:] if self.process.stderr else ""
            raise RuntimeError(error or "worker session closed without a result")
        response = json.loads(line)
        if not isinstance(response, dict) or not response.get("ok"):
            raise RuntimeError(str(response.get("error", "worker rejected work unit"))[:1800])
        receipt = response.get("receipt")
        if not isinstance(receipt, dict) or receipt.get("shard_id") != payload["shard"]:
            raise RuntimeError("worker returned an invalid shard receipt")
        telemetry = response.get("telemetry")
        if not isinstance(telemetry, dict) or telemetry.get("schema") != "cpu-worker-telemetry-interval/1":
            raise RuntimeError("worker returned invalid telemetry")
        return receipt, telemetry

    def close(self) -> None:
        if self.process.stdin and not self.process.stdin.closed:
            self.process.stdin.close()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()


def close_worker_sessions(sessions: dict[str, dict[int, WorkerSession]]) -> None:
    # Every session can finish its SSH EOF handshake while the others exit.
    with ThreadPoolExecutor() as pool:
        closing = [
            pool.submit(session.close)
            for node_sessions in sessions.values()
            for session in node_sessions.values()
        ]
        for future in closing:
            future.result()


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser()
    result.add_argument("--manifest", required=True, type=Path)
    result.add_argument("--deployment", required=True, type=Path)
    result.add_argument("--results-dir", required=True, type=Path)
    result.add_argument("--receipts", required=True, type=Path)
    result.add_argument("--db", required=True, type=Path)
    result.add_argument("--shared-root", type=Path, default=Path(os.getenv("GATEWAY_SHARED_ROOT") or f"/media/{Path.home().name}/shared"))
    result.add_argument("--node", action="append", required=True, type=parse_node)
    transport = result.add_mutually_exclusive_group()
    transport.add_argument("--reuse-ssh", action="store_true",
                           help="share a private SSH transport per host during this invocation")
    transport.add_argument("--ssh-control-dir", type=Path,
                           help="reuse an existing worker_connections context across batches")
    result.add_argument("--reserve-workers", action="store_true",
                        help="lock declared board names and verify their SSH hostnames on Linux")
    result.add_argument("--require-all-nodes", action="store_true",
                        help="abort before assignment if startup checks exclude any requested node")
    result.add_argument("--temp-poll-seconds", type=float,
                        help="runtime check interval 0.5 to 3 s, faster checks require pooled SSH")
    result.add_argument("--max-run-temp-c", type=float,
                        help="poll CPU temperatures during dispatch and drain hot workers")
    result.add_argument("--resume-wait-seconds", type=float, default=0,
                        help="maximum idle wait for surviving leases on controller restart")
    result.add_argument("--timeout", type=int, default=300)
    result.add_argument("--max-attempts", type=int, default=3)
    result.add_argument(
        "--max-start-temp-c", type=float,
        help="only start workers reporting a valid CPU temperature at or below this Celsius limit",
    )
    result.add_argument(
        "--slots-per-node",
        type=int,
        default=1,
        help="persistent worker processes to run on each physical node (1..64)",
    )
    result.add_argument(
        "--node-slots",
        action="append",
        type=parse_node_slots,
        default=[],
        help="fixed policy override for one declared NODE_ID=COUNT",
    )
    result.add_argument(
        "--slot-policy",
        choices=sorted(SLOT_POLICIES),
        default="fixed",
        help="fixed uses --slots-per-node; other policies ask each worker",
    )
    result.add_argument(
        "--resource-class",
        choices=("unknown", "cpu", "memory", "io"),
        default="unknown",
    )
    result.add_argument("--memory-mib-per-slot", type=int, default=0)
    result.add_argument("--run-id", help="optional stable prefix for a distinct repeated run")
    result.add_argument("--kind", choices=sorted(KINDS), default="repo_index_shard")
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    with ExitStack() as reservations:
        return dispatch(args, reservations)


def dispatch(args, reservations):
    root = args.shared_root.resolve()
    manifest_path = shared_path(args.manifest, root)
    deployment = shared_path(args.deployment, root)
    results_dir = shared_path(args.results_dir, root)
    receipts_path = shared_path(args.receipts, root)
    db_path = shared_path(args.db, root)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    shards = manifest.get("shards")
    if not isinstance(shards, list) or not shards:
        raise ValueError("manifest has no shards")
    nodes = dict(args.node)
    if len(nodes) != len(args.node):
        raise ValueError("duplicate worker node")
    if not 1 <= args.slots_per_node <= 64:
        raise ValueError("slots per node must be 1..64")
    slot_overrides = dict(args.node_slots)
    if len(slot_overrides) != len(args.node_slots):
        raise ValueError("duplicate node slot override")
    if slot_overrides.keys() - nodes.keys():
        raise ValueError("node slot overrides must reference a declared worker node")
    if slot_overrides and args.slot_policy != "fixed":
        raise ValueError("node slot overrides require fixed slot policy")
    if not 0 <= args.memory_mib_per_slot <= 1_048_576:
        raise ValueError("memory MiB per slot must be 0..1048576")
    if args.run_id and not HOST_PATTERN.fullmatch(args.run_id):
        raise ValueError("run id uses only letters, digits, dot, dash, underscore")
    if not math.isfinite(args.resume_wait_seconds) or args.resume_wait_seconds < 0:
        raise ValueError("resume wait must be finite and nonnegative")
    guard = None
    if args.max_run_temp_c is not None:
        if (args.max_start_temp_c is None or not math.isfinite(args.max_run_temp_c)
                or not args.max_run_temp_c > args.max_start_temp_c):
            raise ValueError("runtime temperature must exceed the required startup limit")
        guard = ThermalGuard(args.max_run_temp_c, args.max_start_temp_c)
    if args.temp_poll_seconds is not None:
        if guard is None or not 0.5 <= args.temp_poll_seconds <= 3.0:
            raise ValueError("polling requires a runtime limit and an interval from 0.5 to 3 seconds")
        if args.temp_poll_seconds < 3 and not (args.reuse_ssh or args.ssh_control_dir):
            raise ValueError("faster polling requires pooled SSH")
        guard.interval = args.temp_poll_seconds
    if args.max_start_temp_c is not None and (
        not math.isfinite(args.max_start_temp_c) or args.max_start_temp_c <= 0
    ):
        raise ValueError("maximum start temperature must be finite and positive")
    directory = args.ssh_control_dir
    if args.reuse_ssh:
        directory = reservations.enter_context(worker_connections(nodes.values()))
    if directory is not None:
        path = private_control_path(directory)
        nodes = {node: PooledHost(host, path) for node, host in nodes.items()}
    if args.reserve_workers:
        reservations.enter_context(reserve_workers(root, nodes))
    checks = {}
    if args.max_start_temp_c is not None:
        with ThreadPoolExecutor() as pool:
            pending_checks = {
                node: pool.submit(temperature_check, host, args.max_start_temp_c)
                for node, host in nodes.items()
            }
            checks = {node: future.result() for node, future in pending_checks.items()}
        nodes = {node: host for node, host in nodes.items() if checks[node]["admitted"]}
        if not nodes or (args.require_all_nodes and len(nodes) != len(args.node)):
            print(json.dumps({"temperature_checks": checks}, sort_keys=True), file=sys.stderr)
            if nodes:
                raise RuntimeError("temperature admission excluded a required worker")
            raise RuntimeError("no fleet workers passed temperature admission")
    scheduler = FleetScheduler(db_path, node_ttl=max(30, args.timeout + 30), lease_ttl=args.timeout + 30)
    capabilities = {}
    admissions = {}
    if args.slot_policy == "fixed":
        node_slots = {node: slot_overrides.get(node, args.slots_per_node) for node in nodes}
    else:
        with ThreadPoolExecutor(max_workers=len(nodes)) as pool:
            futures = {
                pool.submit(
                    discover_worker,
                    host,
                    deployment,
                    root,
                    args.kind,
                    "balanced" if args.slot_policy == "adaptive" else args.slot_policy,
                ): node
                for node, host in nodes.items()
            }
            for future, node in futures.items():
                try:
                    capabilities[node] = future.result()
                except Exception as exc:
                    print(json.dumps({"node": node, "discovery_error": str(exc)}), file=sys.stderr)
        if args.require_all_nodes and len(capabilities) != len(nodes):
            raise RuntimeError("discovery excluded a required worker")
        if not capabilities:
            raise RuntimeError("no fleet workers passed capability discovery")
        nodes = {node: host for node, host in nodes.items() if node in capabilities}
        if args.slot_policy == "adaptive":
            for node, capability in capabilities.items():
                admissions[node] = scheduler.admit_slots(
                    node,
                    args.kind,
                    capability["recommendations"],
                    args.resource_class,
                    available_memory_bytes=capability.get("available_memory_bytes", 0),
                    memory_bytes_per_slot=args.memory_mib_per_slot * 1024 * 1024,
                )
            node_slots = {node: admission["slots"] for node, admission in admissions.items()}
        else:
            node_slots = {node: capability["recommended_slots"] for node, capability in capabilities.items()}
    # Historical databases can retain heartbeats for nodes outside this run.
    scheduler.placement_nodes = frozenset(nodes)
    for node in nodes:
        scheduler.register(node, [args.kind], node_slots[node])
    prefix = str(manifest.get("manifest_sha256", ""))[:16]
    if args.run_id:
        prefix = f"{args.run_id}-{prefix}"
    job_ids = [f"{prefix}-{shard['id']}" for shard in shards]
    scheduler.job_scope = frozenset(job_ids)
    if len(scheduler.job_scope) != len(job_ids):
        raise ValueError("duplicate shard id")
    for job_id, shard in zip(job_ids, shards):
        scheduler.submit(
            job_id,
            args.kind,
            {
                "manifest": str(manifest_path),
                "shard": shard["id"],
                "results_dir": str(results_dir),
            },
        )
    resume_started = None
    waited = 0.0
    stale_results = 0
    terminal = {"completed", "failed", "cancelled"}
    with ThreadPoolExecutor(max_workers=sum(node_slots.values())) as pool, ExitStack() as cleanup:
        sessions: dict[str, dict[int, WorkerSession]] = {}
        cleanup.callback(close_worker_sessions, sessions)
        for node, host in nodes.items():
            sessions[node] = {}
            for slot in range(node_slots[node]):
                sessions[node][slot] = WorkerSession(host, deployment, root)

        pending = {}
        busy = set()
        cooling_since = None
        if guard:
            probes = cleanup.enter_context(ThreadPoolExecutor(max_workers=len(nodes)))
        while True:
            for node, node_sessions in sessions.items():
                scheduler.register(node, [args.kind], len(node_sessions))
            if guard:
                ready = guard.poll(probes, {node: nodes[node] for node in sessions})
                if ready != scheduler.placement_nodes:
                    scheduler.restrict_placement(ready, job_ids)
            for node, node_sessions in sessions.items():
                if guard and node not in ready:
                    continue
                for slot, session in node_sessions.items():
                    if (node, slot) in busy:
                        continue
                    claim = scheduler.claim(node)
                    if claim is None:
                        break
                    future = pool.submit(session.execute, claim, args.timeout)
                    pending[future] = (node, slot, claim)
                    busy.add((node, slot))

            if not pending:
                states = scheduler.scoped_states()
                if len(states) == len(job_ids) and all(state in terminal for state in states.values()):
                    break
                if not sessions:
                    raise RuntimeError("all fleet workers became unavailable")
                if guard and not ready:
                    now = time.monotonic()
                    if cooling_since is None:
                        cooling_since = now
                    if now - cooling_since >= guard.cooldown_timeout:
                        raise RuntimeError("no healthy workers after thermal cooldown")
                    time.sleep(0.2)
                    continue
                # A lease can expire during this reconciliation pass.
                if "assigned" in states.values():
                    continue
                if "running" in states.values() and args.resume_wait_seconds:
                    now = time.monotonic()
                    if resume_started is None:
                        resume_started = now
                    idle = now - resume_started
                    if idle >= args.resume_wait_seconds:
                        raise RuntimeError("resume wait exceeded with active leases")
                    time.sleep(min(0.25, args.resume_wait_seconds - idle))
                    waited += time.monotonic() - now
                    continue
                raise RuntimeError("fleet made no progress: no worker could claim queued work")

            resume_started = None
            cooling_since = None
            completed, _ = wait(pending, timeout=0.2 if guard else None, return_when=FIRST_COMPLETED)
            for future in completed:
                node, slot, claim = pending.pop(future)
                busy.remove((node, slot))
                try:
                    receipt, telemetry = future.result()
                    scheduler.complete(
                        node,
                        claim["id"],
                        claim["claim"],
                        receipt,
                        telemetry=telemetry,
                    )
                except Exception as exc:
                    # A cancellation or expired claim can race a late worker response.
                    # Never invalidate its replacement or retire a healthy session.
                    if isinstance(exc, FleetError) and exc.status == 409:
                        stale_results += 1
                        continue
                    try:
                        scheduler.fail(
                            node, claim["id"], claim["claim"], str(exc)[:2000] or type(exc).__name__,
                            retryable=claim["attempts"] < args.max_attempts,
                        )
                    except FleetError as conflict:
                        if conflict.status != 409:
                            raise
                        stale_results += 1
                    sessions[node][slot].close()
                    del sessions[node][slot]
                    remaining = len(sessions[node])
                    if remaining:
                        scheduler.register(node, [args.kind], remaining)
                    else:
                        scheduler.unregister(node)
                        sessions.pop(node)

    final = [scheduler.get(job_id) for job_id in job_ids]
    failed = [job for job in final if job["state"] != "completed"]
    if failed:
        print(json.dumps({"failed": failed}, sort_keys=True), file=sys.stderr)
        return 1
    receipts = [job["result"] for job in final]
    receipts_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = receipts_path.with_name(f".{receipts_path.name}.tmp")
    temporary.write_text(json.dumps(receipts, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(receipts_path)
    print(json.dumps({
        "schema": "gateway-analyzer-swarm/1",
        "jobs": len(final),
        "nodes": sorted({job["node"] for job in final}),
        "slot_policy": args.slot_policy,
        "slots_by_node": node_slots,
        "ssh_transport": "private" if args.reuse_ssh else "shared" if directory else "default",
        "reserved_workers": sorted(dict(args.node)) if args.reserve_workers else [],
        "admissions": admissions,
        **({"temperature_checks": checks, "max_start_temp_c": args.max_start_temp_c} if checks else {}),
        **({"thermal_guard": {"max_run_temp_c": guard.maximum, "samples": guard.counts,
                              "interval_seconds": guard.interval, "peak_c": guard.peaks,
                              "transitions": guard.events}} if guard else {}),
        "resume_idle_seconds": round(waited, 3),
        "stale_results": stale_results,
        "attempts": sum(job["attempts"] for job in final),
        "receipts": str(receipts_path),
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
