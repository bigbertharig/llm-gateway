import asyncio

from llm_gateway.dashboard.fleet_discovery import CPU, RIG, FleetDiscovery
from llm_gateway.lan_dashboard import _allowed
from llm_gateway.mobile_dashboard import operation


def test_discovery_uses_txt_only_without_a_controller_address(monkeypatch):
    import zeroconf.asyncio

    class TxtOnlyInfo:
        def __init__(self, service_type, name):
            self.properties = {}

        def load_from_cache(self, zeroconf):
            self.properties = {
                b"node": b"desktop-rig",
                b"report": b'{"state":"online","mode":"hardware monitor","gpus":1}',
                b"gpu0": b'{"name":"NVIDIA GeForce GTX 1060 6GB","total_mib":6144,"used_mib":221,"temp_c":38,"util_pct":4}',
            }
            return False

        async def async_request(self, *args):
            raise AssertionError("TXT is available and no address should be required")

    monkeypatch.setattr(zeroconf.asyncio, "AsyncServiceInfo", TxtOnlyInfo)

    async def verify():
        for title in ("First Gateway", "Second Gateway"):
            discovery = FleetDiscovery(title)
            discovery.client = type("Client", (), {"zeroconf": object()})()
            token = object()
            discovery.versions["desktop"] = token
            await discovery.read(RIG, "desktop", token)
            [rig] = discovery.inventory(RIG)
            assert rig["id"] == "desktop-rig"
            assert rig["gpus"] == 1
            assert rig["role"] == "monitor"
            assert rig["devices"][0]["total_mib"] == 6144
            assert discovery.inventory(CPU) == []

    asyncio.run(verify())


def test_worker_discovery_reports_measured_stats():
    node = FleetDiscovery.decode(CPU, {
        b"node": b"worker-10",
        b"report": b'{"cpu_count":4,"ram_mib":1992,"ram_available_mib":1572,"load_1m":0.1,"cpu_package_c":40}',
    })
    assert node["cpu_count"] == 4
    assert node["ram_available_mib"] == 1572
    assert node["load_1m"] == 0.1
    assert node["observed_at"]


def test_installer_repairs_a_current_marker_with_an_old_package(tmp_path, monkeypatch):
    from llm_gateway.dashboard import orchestration_install as module

    monkeypatch.setenv("CHAT_DATA_ROOT", str(tmp_path / "chat"))
    installer = module.OrchestrationInstall()
    installer.python.parent.mkdir(parents=True)
    installer.python.touch()
    installer.marker.write_text(module.ORCHESTRATION)
    revisions = iter(("old-revision", module.ORCHESTRATION_REVISION))
    monkeypatch.setattr(installer, "installed_revision", lambda *_: next(revisions))
    commands = []
    monkeypatch.setattr(module.subprocess, "run", lambda args, **_: commands.append(args))
    monkeypatch.setattr(module.subprocess, "Popen", lambda *_, **__: object())

    installer.install()

    assert installer.state == "ready"
    assert commands[0][-1] == module.ORCHESTRATION
    assert commands[1][-1] == "--once"


def test_installer_recovers_from_unwritable_directory(monkeypatch, tmp_path):
    from llm_gateway.dashboard.orchestration_install import OrchestrationInstall

    installer = OrchestrationInstall()
    installer.root = tmp_path / "blocked"
    installer.root.touch()

    async def check():
        installer.start()
        await installer.job
        assert installer.status()["state"] == "error"
        installer.root.unlink()
        monkeypatch.setattr(installer, "install", lambda: setattr(installer, "state", "scanning"))
        installer.start()
        await installer.job
        assert installer.status()["state"] == "scanning"

    asyncio.run(check())


def test_only_local_proxy_forwards_orchestration_installer():
    path = "/dashboard/api/fleet/install-orchestration"
    assert _allowed("GET", path)
    assert _allowed("POST", path)
    assert operation("POST", path.replace("/dashboard", "/mobile", 1)) is None

def _managed_reporter(tmp_path, monkeypatch, revision):
    import json
    import os
    from llm_gateway.dashboard import orchestration_install as module

    monkeypatch.setenv("CHAT_DATA_ROOT", str(tmp_path / "chat"))
    installer = module.OrchestrationInstall()
    installer.python.parent.mkdir(parents=True)
    installer.python.touch()
    installer.marker.write_text(module.ORCHESTRATION)
    lib = "Lib" if os.name == "nt" else "lib/python3.12"
    metadata = installer.venv / lib / "site-packages/llm_orchestration_control-1.dist-info/direct_url.json"
    metadata.parent.mkdir(parents=True)
    metadata.write_text(json.dumps({"vcs_info": {"commit_id": revision}}))
    return installer


def test_component_uses_actual_revision_and_waits_for_update(tmp_path, monkeypatch):
    from llm_gateway.dashboard import orchestration_install as module

    installer = _managed_reporter(tmp_path, monkeypatch, "a" * 40)
    monkeypatch.setattr(module.subprocess, "run", lambda *_args, **_kwargs: 1 / 0)
    installer.restore()
    assert installer.job is None
    component = installer.component()
    assert component["installed"] == "a" * 40
    assert component["available"] == module.ORCHESTRATION_REVISION
    assert component["state"] == "outdated"
    assert component["actions"] == ["update", "repair", "remove"]


def test_repair_reinstalls_and_serializes_with_start(tmp_path, monkeypatch):
    import pytest
    from unittest.mock import Mock
    from llm_gateway.dashboard import orchestration_install as module

    installer = _managed_reporter(tmp_path, monkeypatch, module.ORCHESTRATION_REVISION)
    commands = []
    def run(args, **kwargs):
        commands.append(args)
        if "venv" in args:
            installer.python.parent.mkdir(parents=True)
            installer.python.touch()
        if "pip" in args:
            monkeypatch.setattr(installer, "installed_revision", lambda: module.ORCHESTRATION_REVISION)

    monkeypatch.setattr(module.subprocess, "run", run)
    monkeypatch.setattr(module.subprocess, "Popen", lambda *_, **__: Mock(**{"poll.return_value": None}))

    async def check():
        with pytest.raises(ValueError):
            await installer.manage("update")
        with pytest.raises(ValueError):
            await installer.manage("unknown")
        assert (await installer.manage("repair"))["state"] == "installing"
        job = installer.job
        installer.start()
        assert installer.job is job
        with pytest.raises(RuntimeError):
            await installer.manage("remove")
        await job
        assert installer.component()["state"] == "ready"
        assert "--force-reinstall" in commands[1]
        assert commands[2][-1] == "--once"
        assert not list(installer.root.glob("fleet-rollback-*"))

    asyncio.run(check())


def test_remove_stops_reporter_and_preserves_other_files(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock
    from llm_gateway.dashboard import orchestration_install as module

    installer = _managed_reporter(tmp_path, monkeypatch, module.ORCHESTRATION_REVISION)
    for name in ("install.log", "config.json"):
        (installer.root / name).write_text("keep")
    stop = AsyncMock()
    monkeypatch.setattr(installer, "_stop_reporter", stop)

    async def check():
        assert (await installer.manage("remove"))["actions"] == []
        await installer.job
        stop.assert_awaited_once()
        assert not installer.venv.exists()
        assert not installer.marker.exists()
        assert installer.component()["actions"] == ["install"]
        for name in ("install.log", "config.json"):
            assert (installer.root / name).read_text() == "keep"

    asyncio.run(check())


def test_unmanaged_environment_is_untouched_by_settings_and_start(tmp_path, monkeypatch):
    import pytest
    from llm_gateway.dashboard import orchestration_install as module

    installer = _managed_reporter(tmp_path, monkeypatch, module.ORCHESTRATION_REVISION)
    installer.marker.write_text("foreign")

    async def check():
        assert installer.component()["state"] == "unmanaged"
        for action in ("remove", "repair", "install", "update"):
            with pytest.raises(ValueError):
                await installer.manage(action)
        installer.start()
        await installer.job
        assert installer.status()["state"] == "error"
        assert installer.python.exists()
        assert not installer.owner.exists()
        assert installer.marker.read_text() == "foreign"

    asyncio.run(check())


def test_replacement_failure_restores_previous_environment(tmp_path, monkeypatch):
    from llm_gateway.dashboard import orchestration_install as module

    for action, revision in (("repair", module.ORCHESTRATION_REVISION), ("update", "b" * 40)):
        installer = _managed_reporter(tmp_path / action, monkeypatch, revision)
        marker = module.ORCHESTRATION.replace(module.ORCHESTRATION_REVISION, revision)
        installer.marker.write_text(marker)
        original = installer.venv / "original"
        original.write_text("keep")
        unrelated = installer.root / "fleet-rollback-other"
        unrelated.mkdir()

        def fail(args, **kwargs):
            assert not original.exists()
            assert len(list(installer.root.glob("fleet-rollback-*/venv/original"))) == 1
            raise module.subprocess.CalledProcessError(1, args)

        monkeypatch.setattr(module.subprocess, "run", fail)

        async def check():
            await installer.manage(action)
            await installer.job
            assert installer.component()["state"] == "error"
            assert installer.component()["installed"] == revision
            assert installer.marker.read_text() == marker
            assert original.read_text() == "keep"
            assert list(installer.root.glob("fleet-rollback-*")) == [unrelated]

        asyncio.run(check())
