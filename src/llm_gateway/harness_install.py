"""Optional tools service owned by the authenticated desktop launcher."""
import asyncio
import json
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile

from .harness_client import tool_status


HARNESS = "llm-harness[window] @ git+https://github.com/bigbertharig/llm-harness.git@a7f5c9eb1930e9abe44def297eb52c7d4211050e"
FREEFALL = "freefall @ git+https://github.com/walidboulanouar/freefall.git@a85dec96ac00fbbd59b36a1f308a3b57c9a1c16a"
REVISION = HARNESS.rsplit("@", 1)[1]


def _redirected(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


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
        if (os.getenv("HARNESS_CONNECTION_FILE")
                or any(_redirected(path) for path in (self.root, self.marker, self.env, self.config))
                or (self.marker.exists() and not self.marker.is_file())
                or (self.env.exists() and not self.env.is_dir())
                or ((self.config.exists() or self.env.exists()) and not self.marker.is_file())):
            return {"state": "external", "message": "This profile uses a separately managed Harness connection."}
        if sys.platform != "win32" and not (
            sys.platform == "linux" and os.getenv("DISPLAY") and not os.getenv("WAYLAND_DISPLAY")
        ):
            return {"state": "unsupported", "message": "Harness window tools require Windows or Linux with X11."}
        if self.state == "ready" and self.service.returncode is not None:
            self.state, self.message = "error", "Harness stopped. Retry to start it again."
        return {"state": self.state, "message": self.message}

    def _revision(self):
        # pip records the actual checkout even in profiles with an empty legacy marker.
        pattern = "Lib/site-packages" if os.name == "nt" else "lib/python*/site-packages"
        try:
            for metadata in self.env.glob(pattern + "/llm_harness-*.dist-info/direct_url.json"):
                revision = json.loads(metadata.read_text(encoding="utf8"))["vcs_info"]["commit_id"]
                if isinstance(revision, str) and re.fullmatch("[0-9a-f]{40}", revision):
                    return revision
        except (KeyError, TypeError, ValueError, OSError):
            pass
        return ""

    def component(self):
        status = self.status()
        actions = []
        installed = ""
        if self.job and not self.job.done() and status["state"] in ("ready", "error"):
            status.update(state="installing", message="Finishing Harness setup…")
        if status["state"] not in ("external", "unsupported", "installing", "removing"):
            if self.env.is_dir():
                installed = self._revision()
                actions = ["repair", "remove"]
                if installed and installed != REVISION:
                    actions.insert(0, "update")
                if status["state"] == "available":
                    if installed and self.python.is_file():
                        status.update(state="installed", message="Harness is installed.")
                    else:
                        status.update(state="error", message="The Harness environment needs repair.")
            else:
                actions = ["install"]
        return dict(status, installed=installed, available=REVISION, actions=actions)

    async def manage(self, action):
        if self.job and not self.job.done():
            raise RuntimeError("Harness is busy.")
        if action not in self.component()["actions"]:
            raise ValueError("This Harness action is unavailable.")
        if action == "install":
            self.start()
        else:
            self.state = "removing" if action == "remove" else "installing"
            self.message = "Removing the Harness runtime…" if action == "remove" else "Reinstalling Harness…"
            self.job = asyncio.create_task(self._replace(action))
        return self.component()

    async def _replace(self, action):
        try:
            await self.stop_service()
            if not self.marker.is_file() or self.status()["state"] in ("external", "unsupported"):
                raise RuntimeError("Unmanaged Harness environment")
            # The marker also identifies the retained private connection as ours.
            if action == "remove":
                await asyncio.to_thread(shutil.rmtree, self.env)
                self.state, self.message = "available", "Harness removed. Private configuration retained."
            else:
                await self._reinstall()
        except (OSError, RuntimeError):
            if self.state == "error":
                return
            self.state, self.message = "error", "Could not replace or remove the Harness runtime. Close Harness and retry."

    async def _reinstall(self):
        # Venv launchers embed absolute paths. Build at the final location and
        # keep the previous runtime on the same volume until the service responds.
        marker = self.marker.read_bytes()
        staging = Path(tempfile.mkdtemp(prefix="desktop-rollback-", dir=self.root))
        previous = staging / "desktop-venv"
        try:
            self.env.rename(previous)
        except OSError:
            staging.rmdir()
            raise
        try:
            await self.install()
        finally:
            if self.state != "ready":
                try:
                    await self.stop_service()
                    if self.env.exists():
                        self.env.rename(staging / "failed")
                    previous.rename(self.env)
                    self.marker.write_bytes(marker)
                except OSError:
                    self.state = "error"
                    self.message = f"Automatic rollback failed. Keep harness/{staging.name} for recovery."
                    raise RuntimeError(self.message)
                self.state = "error"
                self.message = "Harness setup failed. Previous runtime restored. Review harness/install.log and retry."
            try:
                await asyncio.to_thread(shutil.rmtree, staging)
            except OSError:
                self.message += f" Could not clear harness/{staging.name}."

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
            if self.status()["state"] in ("external", "unsupported"):
                raise RuntimeError("Unmanaged Harness environment")
            self.private_directory(self.root)
            command = [self.python, "-I", "-m", "llm_harness.desktop"]
            if (not self.marker.exists() or not self.python.is_file()
                    or self.marker.read_bytes() == b"installing"):
                # Claim the new environment before venv creation so interrupted
                # installations can be repaired without adopting an unknown venv.
                had_config = self.config.exists()
                self.marker.write_bytes(b"installing")
                await self.run(sys.executable, "-I", "-m", "venv", self.env)
                self.message = "Downloading Harness and Freefall and checking dependencies…"
                await self.run(self.python, "-I", "-m", "pip", "install", HARNESS, FREEFALL)
                await self.run(self.python, "-I", "-m", "pip", "check")
                await self.run(self.python, "-I", "-c", "from llm_harness.upstream import verify_source; verify_source()")
                if not had_config and self.config.exists():
                    self.marker.unlink(missing_ok=True)
                    raise RuntimeError("external configuration")
                if not self.marker.is_file() or self.status()["state"] == "external":
                    raise RuntimeError("external configuration")
                self.marker.write_bytes(b"")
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
            self.state = "error"
            self.message = "Harness setup failed. Check Git and network access, then review harness/install.log in the profile data folder."
            try:
                await self.stop_service()
            except OSError:
                self.message = "Harness setup failed and the service could not be stopped. Close Harness and retry."

    async def stop_service(self):
        if self.service and self.service.returncode is None:
            try:
                self.service.terminate()
                try:
                    await asyncio.wait_for(self.service.wait(), 5)
                except asyncio.TimeoutError:
                    self.service.kill()
                    await self.service.wait()
            except ProcessLookupError:
                # The service exited between the returncode check and the signal.
                pass

    async def stop(self):
        if self.job and not self.job.done():
            self.job.cancel()
            await asyncio.gather(self.job, return_exceptions=True)
        await self.stop_service()
