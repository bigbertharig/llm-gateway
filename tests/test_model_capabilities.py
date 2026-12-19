"""The Gateway copy describes historical observations and has no runtime authority."""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from llm_gateway.model_capabilities import project, query, read_view

SCRIPT = Path(__file__).resolve().parents[1] / "tools/sync_model_library.py"


def write(path, updates=None):
    profile = {"command": "excluded", "gguf_path": "/example/model.gguf"}
    row = dict(model="m:1", profile="default", slots=4, context_per_slot=16384,
               verified_input_tokens=8192, task="recall", status="qualified", layout="single_gpu",
               evidence_id="recall-4", evidence_sha256="a" * 64, score=None, comparison_group=None,
               free_gpu_count=30, command="excluded")
    score = dict(row, task="code_analysis", profile="*", layout="model_only", slots=0,
                 verified_input_tokens=0, context_per_slot=0, score=0.8,
                 comparison_group="review-40", evidence_id="code-1")
    row.update(updates or {})
    data = {"schema": "gpu-rig-model-library/2", "registry": {"models": {
        "m:1": {"status": "active", "profiles": {"default": profile}}}},
        "scenario_library": {"schema": "model-scenarios/1", "rows": [row, score]}}
    data["source_sha256"] = hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    path.write_text(json.dumps(data))


def run(tmp_path, action, *args, expected=0):
    proc = subprocess.run([sys.executable, str(SCRIPT), action, "--source", str(tmp_path / "source"),
                           "--destination", str(tmp_path / "view"), *args], capture_output=True, text=True)
    assert proc.returncode == expected, proc.stderr
    if proc.stdout:
        return json.loads(proc.stdout)


def test_gateway_sync_and_offline_query(tmp_path):
    source, view = tmp_path / "source", tmp_path / "view"
    write(source)
    assert run(tmp_path, "what-new")["added"] == ["m:1"]
    assert run(tmp_path, "check", expected=1)["pending"]
    assert not view.exists()
    assert run(tmp_path, "sync")["synced"]
    assert not run(tmp_path, "sync")["synced"]
    assert not run(tmp_path, "check")["pending"]
    assert all(term not in view.read_text() for term in ("command", "gguf", "excluded", "free_gpu_count"))
    write(source, {"status": "failed"})
    assert run(tmp_path, "what-new")["changed"] == ["m:1"]
    assert run(tmp_path, "sync")["synced"]
    source.unlink()
    results = run(tmp_path, "query", "--task", "code_analysis", "--status", "qualified")
    assert results["historical_only"]
    assert results["models"]["m:1"]["scenarios"][0]["slots"] == 0
    assert query(view, task="recall", status="qualified")["models"] == {}
    assert query(view, model="m:1", status="failed")["models"]["m:1"]["scenarios"][0]["slots"] == 4


@pytest.mark.parametrize("changes", [
    {"profile": "unknown"}, {"profile": "*"}, {"model": "missing"}, {"slots": True}, {"verified_input_tokens": 18000},
    {"layout": "model_only"}, {"layout": "unsafe; echo"}, {"task": "../../path"}, {"status": "unreviewed"},
    {"evidence_sha256": "no"}, {"score": 8}, {"score": .25}, {"slots": -1},
])
def test_invalid_refresh_preserves_last_good_snapshot(tmp_path, changes):
    source, view = tmp_path / "source", tmp_path / "view"
    write(source)
    view.write_text(json.dumps(project(source)))
    old = view.read_bytes()
    write(source, changes)
    run(tmp_path, "sync", expected=2)
    assert view.read_bytes() == old


def test_ambiguous_or_changed_data_is_rejected(tmp_path):
    source, view = tmp_path / "source", tmp_path / "view"
    write(source)
    original = source.read_text()
    view.write_text(json.dumps(project(source)).replace("8192", "4096"))
    with pytest.raises(ValueError):
        read_view(view)
    source.write_text(original.replace("8192", "4096"))
    with pytest.raises(ValueError, match="hash"):
        project(source)
    source.write_text('{"schema":"ignored",' + original[1:])
    with pytest.raises(ValueError, match="duplicate"):
        project(source)


def test_legacy_unknown_profile_stays_incomplete(tmp_path):
    source = tmp_path / "source"
    write(source, {"profile": "*", "status": "incomplete"})
    row = project(source)["models"]["m:1"]["scenarios"][0]
    assert row["profile"] == "*" and row["status"] == "incomplete"


def test_offline_metrics_keep_split_results_separate(tmp_path):
    path = tmp_path / "source"
    write(path)
    doc = json.loads(path.read_text())
    row = dict(profile="default", workload="window-64k-fixed", context=65536, slots=1,
               samples=2, ubatch=128, devices=["3090 Ti"], layer_split=[40], decode_tps=80,
               prefill_tps=1400, end_to_end_tps=25, evidence_sha256="b"*64, command="excluded")
    split = dict(row, devices=["3090 Ti", "1070"], layer_split=[32, 8],
                 decode_tps=35, evidence_sha256="c"*64)
    doc["summary"] = {"models": [{"model": "m:1", "runtime_metrics": [row, split]}]}
    def save():
        doc.pop("source_sha256")
        doc["source_sha256"] = hashlib.sha256(json.dumps(
            doc, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        path.write_text(json.dumps(doc))
    save()
    view = tmp_path / "view"
    view.write_text(json.dumps(project(path)))
    records = query(view, model="m:1")["models"]["m:1"]["runtime_metrics"]
    assert [r["decode_tps"] for r in records] == [80, 35]
    assert "command" not in records[0]
    split["decode_tps"] = -1
    save()
    with pytest.raises(ValueError, match="runtime measurement"):
        project(path)


def test_public_quality_is_data_only(tmp_path):
    source = tmp_path / "source"
    write(source)
    data = json.loads(source.read_text())
    row = dict(score=0, n=50, run_class="smoke", methodology={"comparison_group":"public-v1"},
               reproduction={"command":["never-import"]})
    data["summary"] = {"models":[{"model":"m:1","scores":{"bbh":row}}]}
    for value in (0, 2, True):
        row["score"] = value
        data.pop("source_sha256")
        data["source_sha256"] = hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        source.write_text(json.dumps(data))
        if type(value) is int and value == 0:
            assert project(source)["models"]["m:1"]["scores"]["bbh"] == dict(
                score=0, n=50, run_class="smoke", group="public-v1")
        else:
            with pytest.raises(ValueError):
                project(source)
