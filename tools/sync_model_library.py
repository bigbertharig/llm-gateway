#!/usr/bin/env python3
"""Import a small Gateway view of Benchmarking and query its local snapshot."""
import argparse
import json
import os
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from llm_gateway.model_capabilities import STATES, project, query, read_view  # noqa: E402

SOURCE = ROOT.parent / "benchmarking/model_library_export.json"
DESTINATION = Path.home() / ".local/share/llm-gateway/model_capabilities.json"


@contextmanager
def writer(destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.with_suffix(destination.suffix + ".lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield  # closing the handle releases the lock


def publish(destination, view):
    with tempfile.NamedTemporaryFile(dir=destination.parent, mode="w", encoding="utf-8",
                                     delete=False) as tmp:
        path = Path(tmp.name)
        try:
            json.dump(view, tmp, indent=2, sort_keys=True, allow_nan=False)
            tmp.write("\n")
            tmp.flush()
            os.fsync(tmp.fileno())
        except BaseException:
            tmp.close()
            path.unlink(missing_ok=True)
            raise
    try:
        os.replace(path, destination)
    finally:
        path.unlink(missing_ok=True)


def compare(source, destination, update=False):
    if source.resolve() == destination.resolve() or destination.is_symlink():
        raise ValueError("choose a separate regular Gateway snapshot file")
    view = project(source)
    old = read_view(destination) if destination.exists() else {}
    before, after = old.get("models", {}), view["models"]
    pending = view != old
    report = {"source_sha256": view["source_sha256"], "models": len(after),
              "scenarios": sum(len(entry["scenarios"]) for entry in after.values()),
              "added": sorted(after.keys() - before.keys()), "removed": sorted(before.keys() - after.keys()),
              "changed": sorted(k for k in before.keys() & after.keys() if before[k] != after[k]),
              "pending": pending, "synced": False}
    if update and pending:
        publish(destination, view)
        report.update(pending=False, synced=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("what-new", "sync", "check", "query"))
    parser.add_argument("--source", type=Path, default=os.getenv("GATEWAY_MODEL_LIBRARY") or SOURCE)
    parser.add_argument("--destination", type=Path, default=DESTINATION)
    parser.add_argument("--model")
    parser.add_argument("--task")
    parser.add_argument("--status", choices=STATES)
    args = parser.parse_args()
    try:
        if args.action == "query":
            report = query(args.destination, model=args.model, task=args.task, status=args.status)
        elif args.model or args.task or args.status:
            parser.error("filters are only available for query")
        elif args.action == "sync":
            with writer(args.destination):
                report = compare(args.source, args.destination, update=True)
        else:
            report = compare(args.source, args.destination)
        print(json.dumps(report, indent=2, sort_keys=True))
        return int(args.action == "check" and report["pending"])
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
