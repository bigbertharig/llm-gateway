"""Optional tools service owned by the authenticated desktop launcher."""
import asyncio
import os
from pathlib import Path
import socket
import subprocess
import sys

from .harness_client import tool_status


HARNESS = "llm-harness[window] @ git+https://github.com/bigbertharig/llm-harness.git@a7f5c9eb1930e9abe44def297eb52c7d4211050e"
FREEFALL = "freefall @ git+https://github.com/walidboulanouar/freefall.git@a85dec96ac00fbbd59b36a1f308a3b57c9a1c16a"


class HarnessInstall:
    def __init__(self, data, private_directory):
        self.root = Path(data) / "harness"
        self.config = self.root / "connection.json"
        self.env = self.root / "desktop-venv"
        self.python = self.env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        self.marker = self.root / "desktop-managed"
        self.private_directory = private_directory
        self.job = self.service = None
        self.state = "available"
        self.message = "Install the local Harness window tools in a separate Python environment."

    def status(self):
        if os.getenv("HARNESS_CONNECTION_FILE") or (self.config.exists() and not self.marker.exists()):
            return {"state": "external", "message": "This profile uses a separately managed Harness connection."}
        if sys.platform != "win32" and not (
            sys.platform == "linux" and os.getenv("DISPLAY") and not os.getenv("WAYLAND_DISPLAY")
        ):
            return {"state": "unsupported", "message": "Harness window tools require Windows or Linux with X11."}
        if self.state == "ready" and self.service.returncode is not None:
            self.state, self.message = "error", "Harness stopped. Retry to start it again."
        return {"state": self.state, "message": self.message}

    def start(self):
        if self.status()["state"] in ("available", "error") and (not self.job or self.job.done()):
            self.state = "installing"
            self.message = "Preparing the private Harness environment…"
            self.job = asyncio.create_task(self.install())
        return self.status()

    async def run(self, *command, serve=False):
        # Keep provider keys and Gateway credentials out of installers and the tool service.
        env = {key: value for key, value in os.environ.items() if key.upper() in {
            "PATH", "HOME", "USER", "LANG", "LC_ALL", "DISPLAY", "XAUTHORITY", "XDG_RUNTIME_DIR",
            "TMPDIR", "TEMP", "TMP", "SYSTEMROOT", "WINDIR", "PATHEXT", "COMSPEC", "USERNAME",
            "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)",
            "PROGRAMDATA", "SYSTEMDRIVE", "HOMEDRIVE", "HOMEPATH", "SSL_CERT_FILE",
        }}
        env.update(GIT_TERMINAL_PROMPT="0", PIP_NO_INPUT="1")
        with (self.root / "install.log").open("ab") as log:
            process = await asyncio.create_subprocess_exec(
                *command, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                env=env,
            )
        if serve:
            self.service = process
            return
        try:
            if await asyncio.wait_for(process.wait(), 600):
                raise RuntimeError("command failed")
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()

    async def install(self):
        try:
            self.private_directory(self.root)
            command = [self.python, "-I", "-m", "llm_harness.desktop"]
            if not self.marker.exists() or not self.python.is_file():
                await self.run(sys.executable, "-I", "-m", "venv", self.env)
                self.message = "Downloading Harness and Freefall and checking dependencies…"
                await self.run(self.python, "-I", "-m", "pip", "install", HARNESS, FREEFALL)
                await self.run(self.python, "-I", "-m", "pip", "check")
                await self.run(self.python, "-I", "-c", "from llm_harness.upstream import verify_source; verify_source()")
                if self.config.exists() and not self.marker.exists():
                    raise RuntimeError("external configuration")
                self.marker.touch()
            if not self.config.exists():
                with socket.socket() as listener:
                    listener.bind(("127.0.0.1", 0))
                    port = listener.getsockname()[1]
                await self.run(*command, "init", "--config", self.config, "--port", str(port))
            self.message = "Starting Harness and checking its authenticated tools endpoint…"
            await self.run(*command, "serve", "--config", self.config, serve=True)
            for _ in range(40):
                await asyncio.sleep(0.25)
                if self.service.returncode is not None:
                    break
                status = await asyncio.to_thread(tool_status)
                if status["status"] == "Connected" and status["tools"]:
                    self.state, self.message = "ready", "Harness is connected. Window access needs a separate grant."
                    return
            raise RuntimeError("service unavailable")
        except (OSError, RuntimeError, ValueError, asyncio.TimeoutError):
            await self.stop_service()
            self.state = "error"
            self.message = "Harness setup failed. Check Git and network access, then review harness/install.log in the profile data folder."

    async def stop_service(self):
        if self.service and self.service.returncode is None:
            self.service.terminate()
            try:
                await asyncio.wait_for(self.service.wait(), 5)
            except asyncio.TimeoutError:
                self.service.kill()
                await self.service.wait()

    async def stop(self):
        if self.job and not self.job.done():
            self.job.cancel()
            await asyncio.gather(self.job, return_exceptions=True)
        await self.stop_service()
