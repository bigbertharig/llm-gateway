"""Short-lived SSH control sockets for consecutive CPU swarm batches on Linux."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import time
from typing import NamedTuple


class PooledHost(NamedTuple):
    host: str
    control_path: str


def private_control_path(directory: Path) -> str:
    info = directory.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077 or "%" in str(directory)):
        raise ValueError("SSH control directory must be private and owned by the current user")
    return str(directory.resolve() / "conn-%C")


def ssh_command(target: str | PooledHost, command: str, *, stream=False) -> list[str]:
    argv = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5"]
    if not stream:
        argv.append("-n")
    if isinstance(target, PooledHost):
        # Fail closed when the requested socket disappears. Do not reconnect
        # through a fresh transport and silently change a benchmark condition.
        argv.extend(["-S", target.control_path, "-o", "ProxyCommand=false"])
        target = target.host
    return [*argv, "--", target, command]


def _close(proc):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def _ready(host, proc, path):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline and proc.poll() is None:
        check = subprocess.run(["ssh", "-S", path, "-O", "check", "--", host],
                               capture_output=True, timeout=3, stdin=subprocess.DEVNULL)
        if check.returncode == 0:
            return
        time.sleep(0.1)
    raise RuntimeError(f"SSH connection unavailable for {host}")


@contextmanager
def worker_connections(hosts):
    """Reserve private SSH transports, never worker capacity. Close on context exit."""
    with tempfile.TemporaryDirectory(prefix="fleet-ssh-") as root, ExitStack() as stack:
        directory = Path(root)
        path = private_control_path(directory)
        with ThreadPoolExecutor() as pool:
            checks = []
            for host in sorted(set(hosts)):
                proc = subprocess.Popen(
                    ["ssh", "-M", "-N", "-S", path, "-o", "BatchMode=yes",
                     "-o", "ConnectTimeout=5", "-o", "ControlPersist=no",
                     "-o", "ClearAllForwardings=yes", "--", host],
                    stdin=subprocess.DEVNULL,
                )
                stack.callback(_close, proc)
                checks.append(pool.submit(_ready, host, proc, path))
            for check in checks:
                check.result()
        yield directory
