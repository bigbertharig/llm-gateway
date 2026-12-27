#!/usr/bin/env python3
"""Ask CPU workers who they are and what concurrency they can offer."""

from __future__ import annotations

import argparse
import os
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from run_analyzer_swarm import KINDS, discover_worker, parse_node, shared_path


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser()
    result.add_argument("--deployment", required=True, type=Path)
    result.add_argument("--shared-root", type=Path, default=Path(os.getenv("GATEWAY_SHARED_ROOT") or f"/media/{Path.home().name}/shared"))
    result.add_argument("--node", action="append", required=True, type=parse_node)
    result.add_argument("--kind", choices=sorted(KINDS), default="repo_language_facts_shard")
    result.add_argument("--timeout", type=int, default=10)
    result.add_argument("--expect-link-mbps", type=int,
                        help="flag boards lacking an observed link at this speed or faster")
    result.add_argument("--check-hostnames", action="store_true",
                        help="flag hostnames that do not match declared worker IDs")
    result.add_argument("--require-all-nodes", action="store_true",
                        help="return a failure if any requested worker is absent")
    result.add_argument("--out", type=Path)
    return result


def _gib(value: object) -> str:
    return "?" if not isinstance(value, int) else f"{value / (1024 ** 3):.2f}"


def link_speed(capability):
    links = capability.get("links_mbps")
    if not isinstance(links, dict):
        return None
    return max((v for v in links.values() if type(v) is int and v > 0), default=None)


def admission_warnings(node, capability, expected, check_hostname):
    warnings = []
    if check_hostname and (capability.get("identity") or {}).get("hostname") != node:
        warnings.append("identity_mismatch")
    if expected is not None:
        speed = link_speed(capability)
        if speed is None:
            warnings.append("unknown_link_speed")
        elif speed < expected:
            warnings.append("below_expected_link_speed")
    return warnings


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    root = args.shared_root.resolve()
    deployment = shared_path(args.deployment, root)
    nodes = dict(args.node)
    if len(nodes) != len(args.node):
        raise ValueError("duplicate worker node")
    if args.expect_link_mbps is not None and args.expect_link_mbps < 1:
        raise ValueError("expected link speed must be positive")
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
    warnings = {}
    for node, item in observations.items():
        flags = admission_warnings(node, item["capability"], args.expect_link_mbps, args.check_hostnames)
        if flags:
            warnings[node] = flags
    result = {
        "schema": "cpu-fleet-diagnostics/1",
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "kind": args.kind,
        "deployment": str(deployment),
        "workers": observations,
        "warnings": warnings,
        "requested_checks": {"expect_link_mbps": args.expect_link_mbps,
                             "check_hostnames": args.check_hostnames,
                             "require_all_nodes": args.require_all_nodes},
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
        recommendations = capability.get("recommendations") or {}
        model = (identity.get("machine_model") or identity.get("hostname") or "unknown")[:24]
        link = link_speed(capability) or "?"
        slots = "/".join(str(recommendations.get(name, "?")) for name in ("safe", "balanced", "saturate"))
        print(
            f"{node:<10} {nodes[node]:<13} {model:<24} {str(identity.get('architecture') or '?'):<8} "
            f"{capability.get('cpu_cores', '?'):>3}  {_gib(memory.get('total_bytes'))}/"
            f"{_gib(memory.get('available_bytes')):<10} {str(link):>4}  {slots}"
        )
    for node, flags in sorted(warnings.items()):
        print(f"{node}  {', '.join(flags)}")
    if args.out:
        print(f"JSON: {args.out}")
    return 1 if warnings or (errors and (args.require_all_nodes or not observations)) else 0


if __name__ == "__main__":
    raise SystemExit(main())
