import subprocess
import sys
from pathlib import Path

import pytest

from llm_gateway import fleet_ssh as ssh


pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux SSH control sockets")


def test_commands_require_existing_connection_and_keep_stream_input(tmp_path):
    tmp_path.chmod(0o700)
    endpoint = ssh.PooledHost("board", ssh.private_control_path(tmp_path))
    stream = ssh.ssh_command(endpoint, "worker", stream=True)
    assert "-n" not in stream
    assert stream[-3:] == ["--", "board", "worker"]
    assert "ProxyCommand=false" in stream
    assert stream[stream.index("-S")+1] == str(tmp_path / "conn-%C")
    assert "-n" in ssh.ssh_command(endpoint, "probe")
    assert "-S" not in ssh.ssh_command("board", "probe")


def test_control_directory_rejects_shared_permissions_and_links(tmp_path):
    directory = tmp_path / "private"
    directory.mkdir()
    directory.chmod(0o755)
    with pytest.raises(ValueError):
        ssh.private_control_path(directory)
    directory.chmod(0o700)
    link = tmp_path / "alias"
    link.symlink_to(directory)
    with pytest.raises(ValueError):
        ssh.private_control_path(link)


@pytest.mark.parametrize("failure", [None, "startup", "dispatch"])
def test_masters_close_after_success_failure_or_interruption(monkeypatch, failure):
    opened, closed = [], []

    class Child:
        def __init__(self, command, **kwargs):
            self.host = command[-1]
            opened.append(self.host)
            assert kwargs["stdin"] == subprocess.DEVNULL
            assert "ControlPersist=no" in command

        def poll(self):
            return None

        def terminate(self):
            closed.append(self.host)

        def wait(self, timeout):
            return 0

    def ready(host, proc, path):
        if failure == "startup" and host == "b":
            raise RuntimeError("startup")

    monkeypatch.setattr(ssh, "_ready", ready)
    monkeypatch.setattr(subprocess, "Popen", Child)
    directory = None
    try:
        with ssh.worker_connections(["a", "b", "a"]) as directory:
            assert directory.is_dir()
            if failure == "dispatch":
                raise KeyboardInterrupt
    except RuntimeError as error:
        assert failure == str(error) == "startup"
    except KeyboardInterrupt:
        assert failure == "dispatch"
    else:
        assert failure is None
    assert opened == ["a", "b"] and closed == ["b", "a"]
    if directory:
        assert not Path(directory).exists()
