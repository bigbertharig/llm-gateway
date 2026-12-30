"""Install the reviewed local Orchestration package and run its Fleet reporter."""
from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile

log = logging.getLogger(__name__)
ORCHESTRATION_REVISION = "a72092e0f66e8df59b0120f67d25984d25745480"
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

    @property
    def venv(self):
        return self.root / "venv"

    @property
    def owner(self):
        return self.venv / ".gateway-fleet"

    def ownership(self):
        # Never follow a replacement junction, including on Python 3.11.
        for path in (self.root, self.venv, self.owner, self.marker, self.root / "install.log"):
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                return "unmanaged"
        if not self.venv.exists() and not self.marker.exists():
            return "absent"
        if self.owner.is_file() and self.owner.read_bytes() == b"llm-gateway":
            return "managed"
        # Older Gateway installations only wrote the reviewed Git URL.
        if self.marker.is_file() and not self.owner.exists() and (self.python.is_file() or not self.venv.exists()):
            prefix = ORCHESTRATION.rsplit("@", 1)[0] + "@"
            if re.fullmatch(re.escape(prefix.encode()) + b"[0-9a-f]{40}", self.marker.read_bytes()):
                return "managed"
        return "unmanaged"

    def component(self):
        status = self.status()
        result = {**status, "installed": "", "available": ORCHESTRATION_REVISION, "actions": []}
        try:
            ownership = self.ownership()
            if ownership == "managed":
                result["installed"] = self.installed_revision() or ""
        except OSError:
            return {**result, "state": "error", "message": "Cannot read the local Fleet installation."}
        if self.job and not self.job.done():
            return result
        if ownership == "unmanaged":
            return {**result, "state": "unmanaged", "message": "Gateway cannot verify ownership of this environment."}
        if ownership == "absent":
            if status["state"] != "error":
                result.update(state="absent", message="The local Fleet reporter is not installed.")
            result["actions"] = ["install"]
        else:
            result["actions"] = ["repair", "remove"]
            if result["installed"] and result["installed"] != ORCHESTRATION_REVISION:
                result["actions"].insert(0, "update")
                if status["state"] != "error":
                    result.update(state="outdated", message="A reviewed Fleet reporter update is available.")
            elif status["state"] != "error":
                if not result["installed"]:
                    result.update(state="error", message="Repair the incomplete Fleet installation.")
                elif status["state"] == "idle":
                    result.update(state="installed", message="The Fleet reporter is installed.")
        return result

    def _schedule(self, action):
        self.state = "removing" if action == "remove" else "installing"
        self.message = ("Removing the local Fleet reporter." if action == "remove" else
                        "Checking the local package and installing the reviewed revision if needed.")
        self.job = asyncio.create_task(self.run_install(action))

    async def manage(self, action):
        if self.job and not self.job.done():
            raise RuntimeError("A Fleet operation is already running.")
        if action not in self.component()["actions"]:
            raise ValueError("This action is unavailable for the local Fleet reporter.")
        self._schedule(action)
        return self.component()

    def start(self):
        if self.state == "ready" and self.process.poll() is None:
            return self.status()
        if not self.job or self.job.done():
            self._schedule("install")
        return self.status()

    async def run_install(self, action):
        try:
            await self._stop_reporter()
            if action == "remove":
                await asyncio.to_thread(self.remove)
                self.state = "idle"
                self.message = "The local Fleet reporter was removed."
            elif action in {"repair", "update"}:
                await asyncio.to_thread(self.replace_install)
            else:
                await asyncio.to_thread(self.install)
        except (OSError, RuntimeError, subprocess.SubprocessError):
            log.exception("Could not %s the local Fleet reporter", action)
            self.state = "error"
            self.message = f"Could not {action} the Fleet reporter. Check directory ownership and install.log."

    def replace_install(self):
        if self.ownership() != "managed":
            raise RuntimeError("Cannot replace an unmanaged environment.")
        # A venv must be built at its final location because scripts embed paths.
        # A unique sibling keeps any earlier recovery directory untouched.
        backup = Path(tempfile.mkdtemp(prefix="fleet-rollback-", dir=self.root))
        previous = backup / "venv"
        marker = backup / "installed"
        failed = backup / "failed"
        try:
            if self.venv.exists():
                self.venv.rename(previous)
            if self.marker.exists():
                self.marker.rename(marker)
            self.install(force=True)
            if self.state != "ready":
                raise RuntimeError("The replacement Fleet reporter failed its checks.")
        except Exception:
            try:
                if previous.exists() or marker.exists():
                    if self.venv.exists():
                        if self.ownership() != "managed" or not self.owner.is_file():
                            raise RuntimeError("Refusing to move an unrecognized replacement.")
                        self.venv.rename(failed)
                    if previous.exists():
                        previous.rename(self.venv)
                    if marker.exists():
                        marker.replace(self.marker)
                    elif self.state == "error":
                        self.marker.unlink(missing_ok=True)
                if failed.exists():
                    shutil.rmtree(failed)
                backup.rmdir()
            except Exception:
                log.exception("Fleet rollback needs manual recovery in %s", backup)
                raise
            raise
        try:
            if previous.exists():
                shutil.rmtree(previous)
            marker.unlink(missing_ok=True)
            backup.rmdir()
        except OSError:
            log.warning("Could not clean up the previous Fleet environment in %s", backup, exc_info=True)

    def remove(self):
        if self.ownership() != "managed":
            raise RuntimeError("Cannot remove an unmanaged environment.")
        if self.venv.exists():
            shutil.rmtree(self.venv)
        self.marker.unlink(missing_ok=True)

    def restore(self):
        if self.component()["state"] == "installed" and self.marker.is_file():
            self.start()

    def installed_revision(self):
        # Read pip's local PEP 610 metadata without launching Python on Settings reads.
        if not self.python.is_file():
            return None
        pattern = "Lib/site-packages" if os.name == "nt" else "lib/python*/site-packages"
        try:
            [metadata] = self.venv.glob(f"{pattern}/llm_orchestration_control-*.dist-info/direct_url.json")
            revision = json.loads(metadata.read_bytes())["vcs_info"]["commit_id"]
            return revision if isinstance(revision, str) and re.fullmatch("[0-9a-f]{40}", revision) else None
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def install(self, force=False):
        self.root.mkdir(parents=True, exist_ok=True)
        ownership = self.ownership()
        if ownership == "unmanaged":
            raise RuntimeError("Cannot modify an unmanaged environment.")
        if not self.venv.exists():
            self.venv.mkdir()
        if not self.owner.exists():
            self.owner.write_bytes(b"llm-gateway")
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        reporter = [str(self.python), "-m", "rig_control.fleet_report"]
        # A monitoring install always uses LAN discovery, independent of a
        # controller's separately configured explicit Gateway connection.
        env = {key: value for key, value in os.environ.items()
               if key not in {"ORCHESTRATION_FLEET_GATEWAY", "PYTHONPATH"}}
        with (self.root / "install.log").open("ab") as output:
            try:
                if force or self.installed_revision() != ORCHESTRATION_REVISION:
                    if not self.python.is_file():
                        subprocess.run([sys.executable, "-m", "venv", str(self.root / "venv")],
                                       stdout=output, stderr=output, check=True, timeout=120, creationflags=flags)
                    subprocess.run([str(self.python), "-m", "pip", "--disable-pip-version-check", "install",
                                    "--no-input", "--force-reinstall", ORCHESTRATION], stdout=output, stderr=output,
                                   check=True, timeout=420, creationflags=flags, env=env)
                    if self.installed_revision() != ORCHESTRATION_REVISION:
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
        await self._stop_reporter()

    async def _stop_reporter(self):
        if self.process and self.process.poll() is None:
            if os.name == "nt":
                # The Windows venv launcher starts a separate Python process.
                await asyncio.to_thread(
                    subprocess.run, ["taskkill", "/PID", str(self.process.pid), "/T", "/F"],
                    capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=15,
                )
            else:
                self.process.terminate()
            await asyncio.to_thread(self.process.wait, 10)
