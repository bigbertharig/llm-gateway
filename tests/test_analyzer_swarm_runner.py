import json
import importlib.util
import subprocess
from collections import Counter
from pathlib import Path
from threading import Event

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


def swarm_args(tmp_path: Path) -> list[str]:
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps({
            "manifest_sha256": "test-manifest",
            "shards": [{"id": shard} for shard in ("1-slow", "2-fast", "3-next")],
        }),
        encoding="utf-8",
    )
    return [
        "--manifest", str(manifest),
        "--deployment", str(tmp_path / "deployment"),
        "--results-dir", str(tmp_path / "results"),
        "--receipts", str(tmp_path / "receipts.json"),
        "--db", str(tmp_path / "fleet.sqlite"),
        "--shared-root", str(tmp_path),
        "--node", "cpu-11=fake-cpu",
        "--slots-per-node", "2",
    ]


def test_main_dispatches_on_a_free_slot_while_another_is_busy(monkeypatch, tmp_path: Path):
    next_started = Event()
    next_started_before_slow_finished = Event()
    sessions = []

    class FakeWorkerSession:
        def __init__(self, host, deployment, shared_root):
            self.close_count = 0
            sessions.append(self)

        def execute(self, claim, timeout):
            shard = claim["payload"]["shard"]
            if shard == "1-slow" and next_started.wait(3):
                next_started_before_slow_finished.set()
            if shard == "3-next":
                next_started.set()
            return {"shard_id": shard}, {"schema": "cpu-worker-telemetry-interval/1"}

        def close(self):
            self.close_count += 1

    monkeypatch.setattr(RUNNER, "WorkerSession", FakeWorkerSession)

    assert RUNNER.main(swarm_args(tmp_path)) == 0
    receipts = json.loads((tmp_path / "receipts.json").read_text(encoding="utf-8"))
    assert [receipt["shard_id"] for receipt in receipts] == ["1-slow", "2-fast", "3-next"]
    assert next_started_before_slow_finished.is_set(), "third shard waited for the slow shard"
    assert [session.close_count for session in sessions] == [1, 1]


@pytest.mark.parametrize("failure", [RuntimeError, KeyboardInterrupt])
def test_main_closes_started_sessions_when_startup_fails(monkeypatch, tmp_path: Path, failure):
    started = []
    closed = []

    class FakeWorkerSession:
        def __init__(self, host, deployment, shared_root):
            if started:
                raise failure("second worker session failed to start")
            started.append(self)

        def close(self):
            closed.append(self)

    monkeypatch.setattr(RUNNER, "WorkerSession", FakeWorkerSession)

    with pytest.raises(failure, match="second worker session failed to start"):
        RUNNER.main(swarm_args(tmp_path))
    assert len(started) == 1
    assert closed == started



def test_main_closes_worker_sessions_concurrently(monkeypatch, tmp_path: Path):
    first_close_started = Event()
    second_close_started = Event()
    closes_overlapped = Event()
    sessions = []

    class FakeWorkerSession:
        def __init__(self, host, deployment, shared_root):
            self.slot = len(sessions)
            self.close_count = 0
            sessions.append(self)

        def execute(self, claim, timeout):
            shard = claim["payload"]["shard"]
            return {"shard_id": shard}, {"schema": "cpu-worker-telemetry-interval/1"}

        def close(self):
            self.close_count += 1
            if self.slot == 0:
                first_close_started.set()
                if second_close_started.wait(3):
                    closes_overlapped.set()
            elif first_close_started.wait(3):
                second_close_started.set()

    monkeypatch.setattr(RUNNER, "WorkerSession", FakeWorkerSession)

    assert RUNNER.main(swarm_args(tmp_path)) == 0
    assert [session.close_count for session in sessions] == [1, 1]
    assert closes_overlapped.is_set(), "worker sessions closed serially"



def test_main_uses_independent_fixed_slot_counts(monkeypatch, tmp_path: Path, capsys):
    sessions_by_host = Counter()

    class FakeWorkerSession:
        def __init__(self, host, deployment, shared_root):
            sessions_by_host[host] += 1

        def execute(self, claim, timeout):
            shard = claim["payload"]["shard"]
            return {"shard_id": shard}, {"schema": "cpu-worker-telemetry-interval/1"}

        def close(self):
            pass

    def unexpected_temperature_probe(*args, **kwargs):
        pytest.fail("temperature probe ran without --max-start-temp-c")

    monkeypatch.setattr(RUNNER, "WorkerSession", FakeWorkerSession)
    monkeypatch.setattr(RUNNER, "read_cpu_temperature", unexpected_temperature_probe)
    args = swarm_args(tmp_path) + [
        "--node", "cpu-12=fake-cpu-12",
        "--node", "cpu-13=fake-cpu-13",
        "--node-slots", "cpu-11=1",
        "--node-slots", "cpu-13=3",
    ]

    assert RUNNER.main(args) == 0
    assert sessions_by_host == {"fake-cpu": 1, "fake-cpu-12": 2, "fake-cpu-13": 3}
    assert json.loads(capsys.readouterr().out)["slots_by_node"] == {
        "cpu-11": 1, "cpu-12": 2, "cpu-13": 3,
    }


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        (["--node-slots", "cpu-11=1", "--node-slots", "cpu-11=2"], "duplicate"),
        (["--node-slots", "cpu-12=1"], "declared worker node"),
        (["--node-slots", "cpu-11=1", "--slot-policy", "adaptive"], "fixed"),
    ],
)
def test_main_rejects_incompatible_node_slot_overrides(monkeypatch, tmp_path: Path, overrides, message):
    def unexpected_worker(*args, **kwargs):
        pytest.fail("invalid node slot overrides started a worker")

    monkeypatch.setattr(RUNNER, "WorkerSession", unexpected_worker)
    monkeypatch.setattr(RUNNER, "discover_worker", unexpected_worker)

    with pytest.raises(ValueError, match=message):
        RUNNER.main(swarm_args(tmp_path) + overrides)


@pytest.mark.parametrize("count", ["0", "-1", "65", "1.5"])
def test_parser_rejects_invalid_node_slot_counts(tmp_path: Path, capsys, count):
    with pytest.raises(SystemExit) as error:
        RUNNER.parser().parse_args(swarm_args(tmp_path) + ["--node-slots", f"cpu-11={count}"])
    assert error.value.code == 2
    message = capsys.readouterr().err
    assert "argument --node-slots:" in message


def test_start_temperature_admits_only_eligible_workers(monkeypatch, tmp_path: Path, capsys):
    readings = {
        "fake-cpu": 70.0,
        "fake-hot": 71.0,
        "fake-negative": -1.0,
        "fake-nonfinite": float("nan"),
        "fake-missing": RuntimeError("CPU thermal sensor missing"),
    }
    probed = []
    started = []

    def probe(host):
        probed.append(host)
        value = readings[host]
        if isinstance(value, RuntimeError):
            raise value
        return value

    class FakeWorkerSession:
        def __init__(self, host, deployment, shared_root):
            assert set(probed) == set(readings)
            started.append(host)

        def execute(self, claim, timeout):
            shard = claim["payload"]["shard"]
            return {"shard_id": shard}, {"schema": "cpu-worker-telemetry-interval/1"}

        def close(self):
            pass

    monkeypatch.setattr(RUNNER, "read_cpu_temperature", probe)
    monkeypatch.setattr(RUNNER, "WorkerSession", FakeWorkerSession)
    args = swarm_args(tmp_path) + [
        "--node", "cpu-12=fake-hot",
        "--node", "cpu-13=fake-negative",
        "--node", "cpu-14=fake-nonfinite",
        "--node", "cpu-15=fake-missing",
        "--max-start-temp-c", "70.0",
    ]

    assert RUNNER.main(args) == 0
    assert Counter(probed) == dict.fromkeys(readings, 1)
    assert started == ["fake-cpu", "fake-cpu"]
    result = json.loads(capsys.readouterr().out)
    assert result["slots_by_node"] == {"cpu-11": 2}
    assert result["jobs"] == 3
    assert all(type(reading["admitted"]) is bool for reading in result["temperature_checks"].values())
    checks = {
        node: (reading["admitted"], reading["temperature_c"])
        for node, reading in result["temperature_checks"].items()
    }
    assert checks == {
        "cpu-11": (True, 70.0),
        "cpu-12": (False, 71.0),
        "cpu-13": (False, None),
        "cpu-14": (False, None),
        "cpu-15": (False, None),
    }


def test_start_temperature_rejection_precedes_scheduler_and_discovery(monkeypatch, tmp_path: Path):
    probed = []

    def probe(host):
        probed.append(host)
        return 71.0

    def unexpected_start(*args, **kwargs):
        pytest.fail("rejected workers reached setup")

    monkeypatch.setattr(RUNNER, "read_cpu_temperature", probe)
    monkeypatch.setattr(RUNNER, "FleetScheduler", unexpected_start)
    monkeypatch.setattr(RUNNER, "discover_worker", unexpected_start)
    monkeypatch.setattr(RUNNER, "WorkerSession", unexpected_start)
    args = swarm_args(tmp_path) + [
        "--node", "cpu-12=fake-hot",
        "--slot-policy", "balanced",
        "--max-start-temp-c", "70",
    ]
    with pytest.raises(RuntimeError):
        RUNNER.main(args)
    assert Counter(probed) == {"fake-cpu": 1, "fake-hot": 1}


def test_resume_rehomes_only_this_manifest_unclaimed_work(monkeypatch, tmp_path):
    args = swarm_args(tmp_path) + [
        "--node", "cpu-12=cool", "--max-start-temp-c", "65",
    ]
    db = RUNNER.FleetScheduler(tmp_path / "fleet.sqlite")
    db.register("cpu-11", ["repo_index_shard"], 4)
    db.submit("running", "repo_index_shard", {})
    lease = db.claim("cpu-11")
    db.submit("other", "repo_index_shard", {})
    db.submit("test-manifest-1-slow", "repo_index_shard", {
        "manifest": str(tmp_path / "manifest.json"),
        "shard": "1-slow",
        "results_dir": str(tmp_path / "results"),
    })

    class Session:
        def __init__(self, host, deployment, root):
            assert host == "cool"

        def execute(self, claim, timeout):
            return {"id": claim["id"]}, None

        def close(self):
            pass

    monkeypatch.setattr(RUNNER, "WorkerSession", Session)
    monkeypatch.setattr(RUNNER, "read_cpu_temperature", lambda host: 61 if host == "cool" else 72)
    assert RUNNER.main(args) == 0
    assert db.get("other")["node"] == "cpu-11"
    assert db.get("running")["claim"] == lease["claim"]
    db.complete("cpu-11", "running", lease["claim"], {})
    assert db.get("test-manifest-1-slow")["node"] == "cpu-12"
    assert db.get("test-manifest-1-slow")["attempts"] == 1


@pytest.mark.parametrize("reason,temp,age", [
    ("above_limit", 86, 0), ("invalid_reading", -1, 0),
    ("probe_failed", None, 0), ("stale", 52, 8),
])
def test_thermal_guard_requires_two_consecutive_fresh_cool_samples(reason, temp, age):
    guard = RUNNER.ThermalGuard(80, 65)
    start = guard.started
    guard.observe("a", {"admitted": reason == "stale", "temperature_c": temp,
                        "reason": reason}, start, start + age)
    assert guard.blocked == {"a"} and guard.events[-1]["reason"] == reason
    for index, value in enumerate([61, 67, 65, 60]):
        stamp = start + age + (index + 1) * 3
        guard.observe("a", {"admitted": True, "temperature_c": value}, stamp, stamp)
        assert ("a" in guard.blocked) == (index < 3)
    assert guard.events[-1]["reason"] == "cooled"


def test_guard_expires_last_sample_while_probe_is_pending(monkeypatch):
    from concurrent.futures import Future

    guard = RUNNER.ThermalGuard(80, 65)
    guard.samples["a"] = guard.started
    guard.probes["a"] = (guard.started + 3, Future())
    monkeypatch.setattr(RUNNER.time, "monotonic", lambda: guard.started + 8)
    assert not guard.poll(None, {"a": "host"})
    assert guard.events[-1]["reason"] == "stale"


@pytest.mark.parametrize("args", [
    ["--max-run-temp-c", "80"],
    ["--max-run-temp-c", "nan", "--max-start-temp-c", "65"],
    ["--max-run-temp-c", "65", "--max-start-temp-c", "65"],
])
def test_runtime_limit_requires_lower_start_limit(tmp_path, args):
    with pytest.raises(ValueError, match="runtime temperature"):
        RUNNER.main(swarm_args(tmp_path) + args)
    assert not (tmp_path / "fleet.sqlite").exists()


def test_all_workers_blocked_fails_without_starting_a_job(tmp_path, monkeypatch):
    values = iter([61, 84])
    monkeypatch.setattr(RUNNER, "read_cpu_temperature", lambda host: next(values))
    monkeypatch.setattr(RUNNER.ThermalGuard, "cooldown_timeout", 0.3)
    class Session:
        def __init__(self, *args):
            pass

        def close(self):
            pass

    monkeypatch.setattr(RUNNER, "WorkerSession", Session)
    with pytest.raises(RuntimeError, match="thermal cooldown"):
        RUNNER.main(swarm_args(tmp_path) + ["--max-start-temp-c", "65", "--max-run-temp-c", "80"])
    db = RUNNER.FleetScheduler(tmp_path / "fleet.sqlite")
    assert db.get("test-manifest-1-slow")["attempts"] == 0
    assert not (tmp_path / "receipts.json").exists()


def test_runtime_guard_drains_active_slot_then_readmits(monkeypatch, tmp_path, capsys):
    # A hot sample arrives while the first shard is running. Only the second
    # consecutive cool sample can admit the next shard.
    active = Event()
    drained = Event()
    readings = []
    starts = []
    original = RUNNER.ThermalGuard.transition

    def transition(self, node, blocked, reason, temperature, now):
        original(self, node, blocked, reason, temperature, now)
        if blocked:
            drained.set()

    def probe(host):
        if not active.is_set():
            return 55
        value = 88 if not readings else 60
        readings.append(value)
        return value

    class Session:
        def __init__(self, *args):
            pass

        def execute(self, claim, timeout):
            starts.append(len(readings))
            active.set()
            assert drained.wait(3)
            return {"shard_id": claim["payload"]["shard"]}, None

        def close(self):
            pass

    monkeypatch.setattr(RUNNER, "WorkerSession", Session)
    monkeypatch.setattr(RUNNER, "read_cpu_temperature", probe)
    monkeypatch.setattr(RUNNER.ThermalGuard, "transition", transition)
    monkeypatch.setattr(RUNNER.ThermalGuard, "interval", 0.1)
    args = swarm_args(tmp_path) + ["--slots-per-node", "1", "--max-start-temp-c", "65",
                                   "--max-run-temp-c", "80"]
    assert RUNNER.main(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["attempts"] == report["jobs"] == 3
    events = report["thermal_guard"]["transitions"]
    assert [event["reason"] for event in events] == ["above_limit", "cooled"]
    assert starts[0] == 0 and min(starts[1:]) >= 3


def prepare_surviving_lease(tmp_path, ttl):
    db = RUNNER.FleetScheduler(tmp_path / "fleet.sqlite", lease_ttl=ttl)
    db.register("other", ["repo_index_shard"], 1)
    db.submit("test-manifest-1-slow", "repo_index_shard", {
        "manifest": str(tmp_path / "manifest.json"),
        "shard": "1-slow", "results_dir": str(tmp_path / "results"),
    })
    return db, db.claim("other")


class ReceiptSession:
    def __init__(self, *args):
        pass

    def execute(self, claim, timeout):
        return {"shard_id": claim["payload"]["shard"]}, None

    def close(self):
        pass


def test_resume_waits_for_lease_expiry_then_rejects_old_result(tmp_path, monkeypatch, capsys):
    args = swarm_args(tmp_path)
    db, old = prepare_surviving_lease(tmp_path, 0.45)
    monkeypatch.setattr(RUNNER, "WorkerSession", ReceiptSession)
    assert RUNNER.main(args + ["--resume-wait-seconds", "3"]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["attempts"] == 4 and summary["resume_idle_seconds"] > 0
    assert db.get(old["id"])["node"] == "cpu-11"
    with pytest.raises(RUNNER.FleetError, match="late or foreign"):
        db.complete("other", old["id"], old["claim"], {})


def test_resume_timeout_keeps_previous_claim_valid(tmp_path, monkeypatch):
    args = swarm_args(tmp_path)
    db, old = prepare_surviving_lease(tmp_path, 60)
    monkeypatch.setattr(RUNNER, "WorkerSession", ReceiptSession)
    with pytest.raises(RuntimeError, match="resume wait exceeded"):
        RUNNER.main(args + ["--resume-wait-seconds", "0.1"])
    db.complete("other", old["id"], old["claim"], {})
    assert not (tmp_path / "receipts.json").exists()


def test_runner_never_claims_foreign_jobs_on_reused_db(tmp_path, monkeypatch):
    args = swarm_args(tmp_path)
    db = RUNNER.FleetScheduler(tmp_path / "fleet.sqlite")
    db.register("cpu-11", ["repo_index_shard"], 2)
    db.submit("foreign", "repo_index_shard", {})
    monkeypatch.setattr(RUNNER, "WorkerSession", ReceiptSession)
    assert RUNNER.main(args) == 0
    assert db.get("foreign")["attempts"] == 0


def test_cancellation_while_processing_keeps_remaining_session_healthy(tmp_path, monkeypatch):
    args = swarm_args(tmp_path) + ["--slots-per-node", "1"]
    db = RUNNER.FleetScheduler(tmp_path / "fleet.sqlite")

    class CancelFirst(ReceiptSession):
        def execute(self, claim, timeout):
            if claim["id"].endswith("1-slow"):
                db.cancel(claim["id"])
            return super().execute(claim, timeout)

    monkeypatch.setattr(RUNNER, "WorkerSession", CancelFirst)
    assert RUNNER.main(args) == 1
    assert db.get("test-manifest-1-slow")["state"] == "cancelled"
    assert db.get("test-manifest-3-next")["state"] == "completed"
    assert not (tmp_path / "receipts.json").exists()


@pytest.mark.parametrize("value", ["nan", "-1", "inf"])
def test_bad_resume_budget_is_rejected(tmp_path, value):
    with pytest.raises(ValueError, match="resume wait"):
        RUNNER.main(swarm_args(tmp_path) + ["--resume-wait-seconds", value])


@pytest.mark.parametrize("text", ["", "-1\n", "48000\n-1\n", "NaN\n", "48.1\n", "48000\n\n"])
def test_sensor_output_fails_closed(monkeypatch, text):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess([], 0, text, ""))
    assert RUNNER.temperature_check("board", 65)["admitted"] is False


def test_sensor_uses_hottest_named_zone(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k:
                        subprocess.CompletedProcess([], 0, "48000\n65123\n51000\n", ""))
    assert RUNNER.read_cpu_temperature("board") == 65.123


@pytest.mark.parametrize("discovery", [False, True])
def test_required_cohort_aborts_before_assignment(monkeypatch, tmp_path, discovery):
    args = swarm_args(tmp_path) + ["--node", "cpu-12=hot", "--require-all-nodes"]
    if discovery:
        def discover(host, *args):
            if host == "hot":
                raise RuntimeError("unavailable")
            return {"recommended_slots": 1}
        monkeypatch.setattr(RUNNER, "discover_worker", discover)
        args.extend(["--slot-policy", "balanced"])
    else:
        args.extend(["--max-start-temp-c", "65"])
        monkeypatch.setattr(RUNNER, "read_cpu_temperature", lambda host: 68 if host == "hot" else 52)
    with pytest.raises(RuntimeError, match="required worker"):
        RUNNER.main(args)
    assert not (tmp_path / "receipts.json").exists()
    if not discovery:
        assert not (tmp_path / "fleet.sqlite").exists()


@pytest.mark.skipif(RUNNER.sys.platform != "linux", reason="Pi advisory locks")
def test_reservation_rolls_back_partial_acquisition_and_survives_reuse(tmp_path, monkeypatch):
    monkeypatch.setattr(RUNNER, "verify_worker_identity", lambda node, host: None)
    a = {"worker-11": "host1"}
    b = {"worker-12": "host2"}
    with RUNNER.reserve_workers(tmp_path, b):
        with pytest.raises(RuntimeError, match="already reserved"):
            with RUNNER.reserve_workers(tmp_path, {**a, **b}):
                pytest.fail("overlapping pod was admitted")
        with RUNNER.reserve_workers(tmp_path, a):
            pass
    with RUNNER.reserve_workers(tmp_path, {**a, **b}):
        pass


@pytest.mark.skipif(RUNNER.sys.platform != "linux", reason="Pi advisory locks")
def test_reservation_refuses_wrong_board_before_work(tmp_path, monkeypatch):
    args = swarm_args(tmp_path) + ["--reserve-workers"]
    def ssh(*a, **k):
        return subprocess.CompletedProcess([], 0, "different-host\n", "")
    monkeypatch.setattr(subprocess, "run", ssh)
    with pytest.raises(RuntimeError, match="identity check"):
        RUNNER.main(args)
    assert not (tmp_path / "fleet.sqlite").exists()
    monkeypatch.setattr(subprocess, "run", lambda *a, **k:
                        subprocess.CompletedProcess([], 0, "cpu-11\n", ""))
    monkeypatch.setattr(RUNNER, "WorkerSession", ReceiptSession)
    assert RUNNER.main(args) == 0


@pytest.mark.skipif(RUNNER.sys.platform != "linux", reason="Pi advisory locks")
def test_reservation_rejects_alias_for_the_same_worker(tmp_path):
    with pytest.raises(ValueError, match="duplicate worker host"):
        RUNNER.main(swarm_args(tmp_path) + ["--node", "another=fake-cpu", "--reserve-workers"])


@pytest.mark.parametrize("interval", ["0", "0.49", "3.1", "nan", "inf"])
def test_temperature_poll_interval_is_bounded(tmp_path, interval):
    with pytest.raises(ValueError, match="polling requires"):
        RUNNER.main(swarm_args(tmp_path) + ["--max-start-temp-c", "65", "--max-run-temp-c", "80",
                                           "--temp-poll-seconds", interval, "--reuse-ssh"])


@pytest.mark.skipif(RUNNER.sys.platform != "linux", reason="Linux SSH control sockets")
def test_faster_polling_requires_pool_and_reports_fresh_peak(tmp_path, monkeypatch, capsys):
    args = swarm_args(tmp_path) + ["--max-start-temp-c", "65", "--max-run-temp-c", "80",
                                   "--temp-poll-seconds", "0.5"]
    with pytest.raises(ValueError, match="requires pooled SSH"):
        RUNNER.main(args)
    tmp_path.chmod(0o700)
    monkeypatch.setattr(RUNNER, "read_cpu_temperature", lambda host: 60.0)
    monkeypatch.setattr(RUNNER, "WorkerSession", ReceiptSession)
    assert RUNNER.main(args + ["--ssh-control-dir", str(tmp_path)]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["thermal_guard"]["interval_seconds"] == 0.5
    assert summary["thermal_guard"]["peak_c"] == {"cpu-11": 60.0}
