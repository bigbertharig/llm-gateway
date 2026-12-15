"""Install the reviewed local Orchestration package and run its Fleet reporter."""
from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
import subprocess
import sys

log = logging.getLogger(__name__)
ORCHESTRATION = "git+https://github.com/bigbertharig/llm_orchestration.git@2ef5bfc6f02be0519db424f6b77d28613febca42"


class OrchestrationInstall:
    def __init__(self):
        chat = Path(os.getenv("CHAT_DATA_ROOT") or Path.home() / ".local/share/llm-gateway/chat")
        self.root = chat.parent / "orchestration-install"
        self.python = self.root / ("venv/Scripts/python.exe" if os.name == "nt" else "venv/bin/python")
        self.marker = self.root / "installed"
        self.state = "idle"
        self.process = self.job = None

    def status(self):
        if self.state == "ready" and self.process.poll() is not None:
            return {"state": "error", "message": "Fleet reporting stopped. Retry to start it again."}
        return {"state": self.state, "message": getattr(self, "message", "")}

    def start(self):
        if self.state == "ready" and self.process.poll() is None:
            return self.status()
        if not self.job or self.job.done():
            self.message = ""
            self.state = "installing"
            self.job = asyncio.create_task(asyncio.to_thread(self.install))
        return self.status()

    def restore(self):
        if self.marker.is_file() and self.python.is_file():
            self.start()

    def install(self):
        self.root.mkdir(parents=True, exist_ok=True)
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        reporter = [str(self.python), "-m", "rig_control.fleet_report"]
        # A monitoring install always uses LAN discovery, independent of a
        # controller's separately configured explicit Gateway connection.
        env = {key: value for key, value in os.environ.items()
               if key not in {"ORCHESTRATION_FLEET_GATEWAY", "PYTHONPATH"}}
        with (self.root / "install.log").open("ab") as output:
            try:
                if not self.marker.is_file() or self.marker.read_text() != ORCHESTRATION or not self.python.is_file():
                    if not self.python.is_file():
                        subprocess.run([sys.executable, "-m", "venv", str(self.root / "venv")],
                                       stdout=output, stderr=output, check=True, timeout=120, creationflags=flags)
                    subprocess.run([str(self.python), "-m", "pip", "--disable-pip-version-check", "install",
                                    "--no-input", "--force-reinstall", ORCHESTRATION], stdout=output, stderr=output,
                                   check=True, timeout=420, creationflags=flags, env=env)
                self.state = "scanning"
                subprocess.run([*reporter, "--once"], stdout=output, stderr=output, check=True,
                               timeout=20, creationflags=flags, env=env)
                self.process = subprocess.Popen(reporter, stdout=output, stderr=output, stdin=subprocess.DEVNULL,
                                                creationflags=flags, env=env)
                self.marker.write_text(ORCHESTRATION)
                self.state = "ready"
                self.message = "Orchestration is installed. It is advertising this machine to Gateways on your network."
            except (OSError, subprocess.SubprocessError):
                log.exception("Orchestration installation failed")
                self.state = "error"
                self.message = "Installation failed. Check the local orchestration-install/install.log and retry."

    async def close(self):
        if self.job and not self.job.done():
            await self.job
        if self.process and self.process.poll() is None:
            self.process.terminate()
            await asyncio.to_thread(self.process.wait)
