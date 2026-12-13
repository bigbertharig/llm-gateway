import pytest
from llm_gateway.fleet_monitor import TraceGuard


def sample(*values):
    return {"thermal_zones": [{"type": "cpu-thermal", "temp_millidegrees_c": v} for v in values]}


@pytest.mark.parametrize("bad", [sample(90568), sample(50000,90000), sample(-1,42000),
                                 sample(), sample(None), sample(True), {}, None])
def test_latches_invalid_or_hot_first_sample_even_after_cooldown(bad):
    guard = TraceGuard()
    guard.record(bad)
    reason = guard.status()["failure"]
    guard.record(sample(50500))
    guard.record(sample(51000))
    assert reason and guard.status()["failure"] == reason
    assert guard.status()["samples"] == 3


def test_latches_gap_between_reads_without_observer():
    now = [1.0]
    guard = TraceGuard(clock=lambda: now[0])
    assert guard.status()["failure"]
    guard.record(sample(54000))
    assert guard.status()["failure"] is None
    now[0] += 4
    guard.record(sample(53000))
    assert "stale" in guard.status()["failure"]


def test_uses_hottest_cpu_zone_and_retains_high_water_mark():
    guard = TraceGuard()
    guard.record(sample(53000, 89999))
    guard.record(sample(53000))
    assert guard.status() == {"samples": 2, "peak_c": 89.999, "failure": None}
