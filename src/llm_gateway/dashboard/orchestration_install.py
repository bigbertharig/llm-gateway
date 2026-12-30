"""Install the reviewed local Orchestration package and run its Fleet reporter."""
from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
import subprocess
import sys

log = logging.getLogger(__name__)
ORCHESTRATION_REVISION = "2ef5bfc6f02be0519db424f6b77d28613febca42"
ORCHESTRATION = f"git+https://github.com/bigbertharig/llm_orchestration.git@{ORCHESTRATION_REVISION}"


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
            self.message = "Checking the local package and installing the reviewed revision if needed."
            self.state = "installing"
            self.job = asyncio.create_task(self.run_install())
        return self.status()

    async def run_install(self):
        try:
            await asyncio.to_thread(self.install)
        except OSError:
            log.exception("Could not prepare the Orchestration installation directory")
            self.state = "error"
            self.message = "Check write access to the profile data directory and retry."

    def restore(self):
        if self.marker.is_file() and self.python.is_file():
            self.start()

    def installed_revision(self, env, flags):
        if not self.python.is_file():
            return None
        try:
            result = subprocess.run(
                [str(self.python), "-c",
                 "from importlib.metadata import distribution; "
                 "print(distribution('llm-orchestration-control').read_text('direct_url.json'))"],
                capture_output=True, text=True, check=True, timeout=15, creationflags=flags, env=env,
            )
            return json.loads(result.stdout)["vcs_info"]["commit_id"]
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
            return None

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
                if self.installed_revision(env, flags) != ORCHESTRATION_REVISION:
                    if not self.python.is_file():
                        subprocess.run([sys.executable, "-m", "venv", str(self.root / "venv")],
                                       stdout=output, stderr=output, check=True, timeout=120, creationflags=flags)
                    subprocess.run([str(self.python), "-m", "pip", "--disable-pip-version-check", "install",
                                    "--no-input", "--force-reinstall", ORCHESTRATION], stdout=output, stderr=output,
                                   check=True, timeout=420, creationflags=flags, env=env)
                    if self.installed_revision(env, flags) != ORCHESTRATION_REVISION:
                        raise RuntimeError("The installed Orchestration revision did not match the requested source.")
                self.state = "scanning"
                self.message = "Checking the Fleet reporter on this machine…"
                subprocess.run([*reporter, "--once"], stdout=output, stderr=output, check=True,
                               timeout=20, creationflags=flags, env=env)
                self.marker.write_text(ORCHESTRATION)
                self.process = subprocess.Popen(reporter, stdout=output, stderr=output, stdin=subprocess.DEVNULL,
                                                creationflags=flags, env=env)
                self.state = "ready"
                self.message = "Orchestration is installed. It is advertising this machine to Gateways on your network."
            except (OSError, RuntimeError, subprocess.SubprocessError):
                log.exception("Orchestration installation failed")
                self.state = "error"
                self.message = "Installation failed. Check the local orchestration-install/install.log and retry."

    async def close(self):
        if self.job and not self.job.done():
            await self.job
        if self.process and self.process.poll() is None:
            if os.name == "nt":
                # The Windows venv launcher starts a separate Python process.
                await asyncio.to_thread(
                    subprocess.run, ["taskkill", "/PID", str(self.process.pid), "/T", "/F"],
                    capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
                )
            else:
                self.process.terminate()
            await asyncio.to_thread(self.process.wait, 10)
