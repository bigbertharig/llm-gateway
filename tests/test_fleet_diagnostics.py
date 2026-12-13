import importlib.util
import json
from pathlib import Path

import pytest


@pytest.fixture
def diagnostic(monkeypatch):
    directory = Path(__file__).parents[1] / "tools"
    monkeypatch.syspath_prepend(str(directory))
    spec = importlib.util.spec_from_file_location("diagnostic", directory / "diagnose_cpu_fleet.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("links", [None, {}, {"end0": -1}, {"end0": True}, {"eth0": "1000"}])
def test_missing_or_bad_speed_is_unknown(diagnostic, links):
    assert diagnostic.admission_warnings("x", {"links_mbps": links}, 1000, False) == ["unknown_link_speed"]


def test_observed_speed_does_not_prove_route_or_identity(diagnostic):
    capability = {"identity": {"hostname": "other"}, "links_mbps": {"end0": 100, "lo": -1}}
    assert diagnostic.admission_warnings("a", capability, 1000, True) == [
        "identity_mismatch", "below_expected_link_speed",
    ]
    assert diagnostic.admission_warnings("other", capability, 100, True) == []
    assert diagnostic.admission_warnings("a", capability, None, False) == []


def test_partial_inventory_preserves_report_with_strict_failure(diagnostic, tmp_path, monkeypatch):
    def discover(host, *args):
        if host == "down":
            raise RuntimeError("offline")
        return {"identity": {"hostname": "a"}, "links_mbps": {"end0": 100}}
    monkeypatch.setattr(diagnostic, "discover_worker", discover)
    out = tmp_path / "result.json"
    args = ["--shared-root", str(tmp_path), "--deployment", str(tmp_path), "--out", str(out),
            "--node", "a=up", "--node", "b=down"]
    assert diagnostic.main(args) == 0
    assert diagnostic.main(args + ["--require-all-nodes"]) == 1
    assert diagnostic.main(args + ["--check-hostnames", "--expect-link-mbps", "1000"]) == 1
    report = json.loads(out.read_text())
    assert report["warnings"] == {"a": ["below_expected_link_speed"]}
    assert report["errors"]["b"]["error"] == "offline"
    assert list(report["workers"]) == ["a"]
