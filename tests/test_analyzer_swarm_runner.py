import json
import importlib.util
import subprocess
from pathlib import Path

import pytest

MODULE_PATH = Path(__file__).parents[1] / "tools" / "run_analyzer_swarm.py"
SPEC = importlib.util.spec_from_file_location("run_analyzer_swarm", MODULE_PATH)
assert SPEC and SPEC.loader
RUNNER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(RUNNER)
CAPABILITY_SCHEMA = RUNNER.CAPABILITY_SCHEMA
discover_worker = RUNNER.discover_worker


def test_discover_worker_accepts_fixed_capability_contract(monkeypatch, tmp_path: Path):
    capability = {
        "schema": CAPABILITY_SCHEMA,
        "recommended_slots": 4,
        "cpu_cores": 4,
    }

    def run(*args, **kwargs):
        return subprocess.CompletedProcess(args[0], 0, json.dumps(capability), "")

    monkeypatch.setattr(subprocess, "run", run)
    assert discover_worker(
        "worker-11", tmp_path / "deployment", tmp_path, "repo_index_shard", "saturate"
    ) == capability


def test_discover_worker_rejects_unbounded_capacity(monkeypatch, tmp_path: Path):
    def run(*args, **kwargs):
        value = {"schema": CAPABILITY_SCHEMA, "recommended_slots": 1000}
        return subprocess.CompletedProcess(args[0], 0, json.dumps(value), "")

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(RuntimeError, match="invalid capabilities"):
        discover_worker(
            "worker-11", tmp_path / "deployment", tmp_path, "repo_index_shard", "saturate"
        )
