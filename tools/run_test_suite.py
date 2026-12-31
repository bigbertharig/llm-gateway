#!/usr/bin/env python3
"""Run one reviewed, change-scoped pytest suite from tests/suites.json."""

import argparse
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "tests/suites.json"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", nargs="*")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--allow-local-once", action="store_true")
    args = parser.parse_args()
    suites = json.loads(MANIFEST.read_text(encoding="utf-8"))
    if args.list:
        for name, details in suites.items():
            print(f"{name}: {details['purpose']}")
        return 0
    if not args.suite or any(name not in suites for name in args.suite):
        parser.error("choose a suite from: " + ", ".join(sorted(suites)))
    tests = []
    for name in args.suite:
        selected = suites[name].get("tests")
        if (not isinstance(selected, list) or not selected or
                any(not isinstance(test, str) or not test.startswith("tests/") or ".." in test
                    for test in selected)):
            parser.error(f"suite {name} contains an invalid test selector")
        tests.extend(test for test in selected if test not in tests)
    sys.path.insert(0, str(ROOT / "src"))
    from llm_gateway.workload import dispatch, job_share
    return dispatch("tests", ["@python", "-m", "pytest", "-q", *tests],
                    job_share(),
                    confirm=args.allow_local_once)


if __name__ == "__main__":
    raise SystemExit(main())
