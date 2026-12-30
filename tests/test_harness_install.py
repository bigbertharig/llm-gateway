import asyncio
import json
import os
from types import SimpleNamespace

import pytest

from llm_gateway import harness_install as harness


@pytest.fixture
def manager(tmp_path, monkeypatch):
    monkeypatch.delenv("HARNESS_CONNECTION_FILE", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setenv("DISPLAY", ":0")
    if harness.sys.platform not in ("linux", "win32"):
        pytest.skip("Harness requires Linux or Windows")
    return harness.HarnessInstall(tmp_path, lambda root: root.mkdir(exist_ok=True))


def runtime(manager, revision):
    manager.python.parent.mkdir(parents=True, exist_ok=True)
    manager.python.touch()
    lib = "Lib" if os.name == "nt" else "lib/python3.12"
    dist = manager.env / lib / "site-packages" / "llm_harness-1.dist-info"
    dist.mkdir(parents=True)
    (dist / "direct_url.json").write_text(json.dumps({"vcs_info": {"commit_id": revision}}))


def test_lifecycle(manager, monkeypatch):
    async def run(*args, serve=False):
        if "venv" in args:
            assert not manager.env.exists()
            runtime(manager, harness.REVISION)
        elif "init" in args:
            assert not manager.config.exists()
            manager.config.write_text("private")
        elif serve:
            manager.service = SimpleNamespace(returncode=None)

    async def stop():
        if manager.service:
            manager.service.returncode = 0

    monkeypatch.setattr(manager, "run", run)
    monkeypatch.setattr(manager, "stop_service", stop)
    monkeypatch.setattr(harness, "tool_status", lambda: {"status": "Connected", "tools": ["window"]})

    async def exercise():
        assert manager.component()["actions"] == ["install"]
        with pytest.raises(ValueError):
            await manager.manage("remove")
        for action in ("install", "repair", "remove", "install"):
            snapshot = await manager.manage(action)
            assert snapshot["state"] == ("removing" if action == "remove" else "installing")
            assert snapshot["actions"] == []
            job = manager.job
            manager.start()
            assert manager.job is job
            with pytest.raises(RuntimeError):
                await manager.manage("install")
            await job
            assert manager.config.read_text() == "private"
            snapshot = manager.component()
            if action == "remove":
                assert not manager.env.exists()
                assert snapshot["installed"] == ""
                assert snapshot["actions"] == ["install"]
            else:
                assert snapshot["state"] == "ready"
                assert snapshot["installed"] == snapshot["available"] == harness.REVISION
                assert snapshot["actions"] == ["repair", "remove"]

    asyncio.run(exercise())


def test_legacy_update_and_failed_install(manager, monkeypatch):
    runtime(manager, "1" * 40)
    manager.marker.touch()
    assert manager.component()["installed"] == "1" * 40
    assert "update" in manager.component()["actions"]

    async def fail(*args):
        assert "venv" in args
        manager.python.parent.mkdir(parents=True)
        manager.python.touch()
        raise OSError("failed to build venv")

    monkeypatch.setattr(manager, "run", fail)

    async def exercise():
        await manager.manage("update")
        await manager.job
        assert manager.component()["state"] == "error"
        assert manager.component()["installed"] == "1" * 40
        assert manager.component()["actions"] == ["update", "repair", "remove"]
        assert manager.marker.read_bytes() == b""
        assert not list(manager.root.glob("desktop-rollback-*"))

    asyncio.run(exercise())


def test_cancelled_repair_restores_runtime(manager, monkeypatch):
    runtime(manager, harness.REVISION)
    manager.marker.touch()
    started = asyncio.Event()

    async def wait(*args):
        started.set()
        await asyncio.Future()

    monkeypatch.setattr(manager, "run", wait)

    async def exercise():
        await manager.manage("repair")
        await asyncio.wait_for(started.wait(), 2)
        await manager.stop()
        assert manager.component()["installed"] == harness.REVISION
        assert manager.python.exists()
        assert manager.marker.read_bytes() == b""

    asyncio.run(exercise())


@pytest.mark.parametrize("external", ["config", "env", "override"])
def test_unmanaged_runtime_preserved(manager, monkeypatch, external):
    manager.root.mkdir()
    if external == "override":
        manager.marker.touch()
        monkeypatch.setenv("HARNESS_CONNECTION_FILE", "external.json")
    if external == "config":
        manager.config.touch()
    else:
        manager.env.mkdir()
    assert manager.start()["state"] == "external"
    assert manager.component()["actions"] == []
    for action in ("install", "update", "repair", "remove", "unknown"):
        with pytest.raises(ValueError):
            asyncio.run(manager.manage(action))
    assert manager.job is None
    assert manager.config.exists() or manager.env.exists()
