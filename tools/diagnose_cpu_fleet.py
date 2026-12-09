#!/usr/bin/env python3
"""Ask CPU workers who they are and what concurrency they can offer."""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from run_analyzer_swarm import KINDS, discover_worker, parse_node, shared_path


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser()
    result.add_argument("--deployment", required=True, type=Path)
    result.add_argument("--shared-root", type=Path, default=Path("/media/bryan/shared"))
    result.add_argument("--node", action="append", required=True, type=parse_node)
    result.add_argument("--kind", choices=sorted(KINDS), default="repo_language_facts_shard")
    result.add_argument("--timeout", type=int, default=10)
    result.add_argument("--out", type=Path)
    return result


def _gib(value: object) -> str:
    return "?" if not isinstance(value, int) else f"{value / (1024 ** 3):.2f}"


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    root = args.shared_root.resolve()
    deployment = shared_path(args.deployment, root)
    nodes = dict(args.node)
    if len(nodes) != len(args.node):
        raise ValueError("duplicate worker node")
    observations = {}
    errors = {}
    with ThreadPoolExecutor(max_workers=len(nodes)) as pool:
        futures = {
            pool.submit(
                discover_worker,
                host,
                deployment,
                root,
                args.kind,
                "balanced",
                args.timeout,
            ): (node, host)
            for node, host in nodes.items()
        }
        for future, (node, host) in futures.items():
            try:
                observations[node] = {"host": host, "capability": future.result()}
            except Exception as exc:
                errors[node] = {"host": host, "error": str(exc)}
    result = {
        "schema": "cpu-fleet-diagnostics/1",
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "kind": args.kind,
        "deployment": str(deployment),
        "workers": observations,
        "errors": errors,
    }
    if args.out:
        output = shared_path(args.out, root)
        output.parent.mkdir(parents=True, exist_ok=True)
        temporary = output.with_name(f".{output.name}.tmp")
        temporary.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        temporary.replace(output)

    print("NODE       HOST          MODEL                    ARCH     CPU  RAM/AVAIL GiB  LINK  S/B/X")
    for node in sorted(nodes):
        if node in errors:
            print(f"{node:<10} {nodes[node]:<13} UNREACHABLE")
            continue
        capability = observations[node]["capability"]
        identity = capability.get("identity") or {}
        memory = capability.get("memory") or {}
        links = capability.get("links_mbps") or {}
        recommendations = capability.get("recommendations") or {}
        model = (identity.get("machine_model") or identity.get("hostname") or "unknown")[:24]
        link = max(links.values()) if links else "?"
        slots = "/".join(str(recommendations.get(name, "?")) for name in ("safe", "balanced", "saturate"))
        print(
            f"{node:<10} {nodes[node]:<13} {model:<24} {str(identity.get('architecture') or '?'):<8} "
            f"{capability.get('cpu_cores', '?'):>3}  {_gib(memory.get('total_bytes'))}/"
            f"{_gib(memory.get('available_bytes')):<10} {str(link):>4}  {slots}"
        )
    if args.out:
        print(f"JSON: {args.out}")
    return 1 if errors and not observations else 0


if __name__ == "__main__":
    raise SystemExit(main())
