#!/usr/bin/env python3
"""Drive repo-analyzer shard work through Gateway leases and SSH transport.

The worker receives only a fixed repo-index shard payload. It cannot choose work,
submit jobs, merge results, or execute a controller-supplied shell program.
"""

from __future__ import annotations

import argparse
import json
import re
import shlex
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from llm_gateway.fleet import FleetScheduler


KIND = "repo_index_shard"
HOST_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+$")


def parse_node(value: str) -> tuple[str, str]:
    if "=" not in value:
        raise argparse.ArgumentTypeError("node must be NODE_ID=SSH_HOST")
    node, host = value.split("=", 1)
    if not HOST_PATTERN.fullmatch(node) or not HOST_PATTERN.fullmatch(host):
        raise argparse.ArgumentTypeError("node and host use only letters, digits, dot, dash, underscore")
    return node, host


def shared_path(value: str | Path, root: Path) -> Path:
    path = Path(value).resolve()
    try:
        path.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"fleet artifact must be under shared root {root}: {path}") from exc
    return path


def execute(host: str, deployment: Path, claim: dict, timeout: int) -> dict:
    payload = claim["payload"]
    command = [
        "env",
        f"PYTHONPATH={deployment / 'src'}",
        "python3",
        "-m",
        "repo_analyzer",
        "swarm-execute",
        "--manifest",
        payload["manifest"],
        "--shard",
        payload["shard"],
        "--claim",
        claim["claim"],
        "--out-dir",
        payload["results_dir"],
    ]
    remote = shlex.join(command)
    completed = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", host, remote],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if completed.returncode:
        message = (completed.stderr or completed.stdout or "worker command failed").strip()
        raise RuntimeError(message[-1800:])
    lines = [line for line in completed.stdout.splitlines() if line.strip()]
    if not lines:
        raise RuntimeError("worker returned no receipt")
    receipt = json.loads(lines[-1])
    if not isinstance(receipt, dict) or receipt.get("shard_id") != payload["shard"]:
        raise RuntimeError("worker returned an invalid shard receipt")
    return receipt


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser()
    result.add_argument("--manifest", required=True, type=Path)
    result.add_argument("--deployment", required=True, type=Path)
    result.add_argument("--results-dir", required=True, type=Path)
    result.add_argument("--receipts", required=True, type=Path)
    result.add_argument("--db", required=True, type=Path)
    result.add_argument("--shared-root", type=Path, default=Path("/media/bryan/shared"))
    result.add_argument("--node", action="append", required=True, type=parse_node)
    result.add_argument("--timeout", type=int, default=300)
    result.add_argument("--max-attempts", type=int, default=3)
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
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
    scheduler = FleetScheduler(db_path, node_ttl=max(30, args.timeout + 30), lease_ttl=args.timeout + 30)
    active_nodes = dict(nodes)
    for node in active_nodes:
        scheduler.register(node, [KIND], 1)
    prefix = str(manifest.get("manifest_sha256", ""))[:16]
    job_ids = []
    for shard in shards:
        job_id = f"{prefix}-{shard['id']}"
        job_ids.append(job_id)
        scheduler.submit(
            job_id,
            KIND,
            {
                "manifest": str(manifest_path),
                "shard": shard["id"],
                "results_dir": str(results_dir),
            },
        )

    while True:
        jobs = [scheduler.get(job_id) for job_id in job_ids]
        terminal = {job["state"] for job in jobs}
        if terminal <= {"completed", "failed", "cancelled"}:
            break
        claims = []
        for node, host in active_nodes.items():
            scheduler.register(node, [KIND], 1)
            claim = scheduler.claim(node)
            if claim:
                claims.append((node, host, claim))
        if not claims:
            failed = [job for job in jobs if job["state"] == "failed"]
            if failed:
                break
            raise RuntimeError("fleet made no progress: no worker could claim queued work")
        with ThreadPoolExecutor(max_workers=len(claims)) as pool:
            futures = {
                pool.submit(execute, host, deployment, claim, args.timeout): (node, claim)
                for node, host, claim in claims
            }
            for future, (node, claim) in futures.items():
                try:
                    receipt = future.result()
                    scheduler.complete(node, claim["id"], claim["claim"], receipt)
                except Exception as exc:  # failure becomes explicit scheduler state
                    scheduler.fail(
                        node,
                        claim["id"],
                        claim["claim"],
                        str(exc),
                        retryable=claim["attempts"] < args.max_attempts,
                    )
                    scheduler.unregister(node)
                    active_nodes.pop(node, None)
        if not active_nodes and any(
            scheduler.get(job_id)["state"] not in {"completed", "failed", "cancelled"}
            for job_id in job_ids
        ):
            raise RuntimeError("all fleet workers became unavailable")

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
        "attempts": sum(job["attempts"] for job in final),
        "receipts": str(receipts_path),
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
