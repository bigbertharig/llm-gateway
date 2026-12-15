"""Gateway's local starter library and its single CPU inference process."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import platform
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import tarfile
import tempfile
from urllib.parse import quote
import zipfile

import httpx

from ..orchestration_client import ManagerError
from .local_chat_endpoint import LocalChatEndpoint

log = logging.getLogger(__name__)
CATALOG = Path(__file__).with_name("starter-local-models.json")
RUNTIME_RELEASE = "b13304"
# Official llama.cpp release asset suffix, size, and SHA-256.
RUNTIME_ASSETS = {
    ("Linux", "arm64"): ("ubuntu-arm64.tar.gz", 19809353, "4b7fc8c3cc08d5d9afbdc7036ad7e79e1dce1c2cfd4e0717d083b8bc7ca5a882"),
    ("Linux", "x64"): ("ubuntu-x64.tar.gz", 24341592, "d7de277f65d7238fd8751d9e784e20a87e6db1b2c89204f0d042378ad310c805"),
    ("Darwin", "arm64"): ("macos-arm64.tar.gz", 17586324, "6c4d5ed3789979c6fc1849fea865f81e1bb3cc076eda7c2dfeb5b8a00e27f769"),
    ("Windows", "arm64"): ("win-cpu-arm64.zip", 15245992, "9894bfa902cc1a5b773735b380eb80f76643c98ef4760b6200a26233ef5cc12d"),
    ("Windows", "x64"): ("win-cpu-x64.zip", 27307322, "8faafd3b3c02daf102bfcfba21714a6299b1d71511fea34f28cf6c262e90dead"),
}


def starter_models() -> list[dict]:
    document = json.loads(CATALOG.read_text(encoding="utf-8"))
    if document.get("schema") != "gateway-starter-models/1":
        raise ValueError("Unsupported starter model catalog")
    return document["profiles"]


class StarterLibrary:
    def __init__(self):
        chat_root = Path(os.getenv("CHAT_DATA_ROOT") or Path.home() / ".local/share/llm-gateway/chat")
        self.root = Path(os.getenv("GATEWAY_MODEL_LIBRARY_ROOT") or chat_root.parent / "model-library")
        self.catalog = {row["id"]: row for row in starter_models()}
        configured_runtime = os.getenv("GATEWAY_LLAMA_SERVER")
        self.runtime = shutil.which(configured_runtime or "llama-server")
        machine = platform.machine().lower()
        architecture = {"aarch64": "arm64", "amd64": "x64", "x86_64": "x64"}.get(machine, machine)
        self.runtime_asset = None if configured_runtime else RUNTIME_ASSETS.get((platform.system(), architecture))
        self.runtime_dir = self.root / ("llama.cpp-" + RUNTIME_RELEASE)
        self.executable = "llama-server.exe" if os.name == "nt" else "llama-server"
        if not self.runtime:
            self.runtime = next(self.runtime_dir.rglob(self.executable), None)
        self.endpoint: LocalChatEndpoint | None = None
        self.process: subprocess.Popen | None = None
        self.credentials: tempfile.TemporaryDirectory | None = None
        self.task: asyncio.Task | None = None
        self.lock = asyncio.Lock()
        self.job: dict | None = None

    def path(self, row):
        return self.root / row["gguf_file"]

    def status(self):
        return {
            "runtime_available": bool(self.runtime or self.runtime_asset),
            "installable_ids": list(self.catalog),
            "installed": [key for key, row in self.catalog.items() if self.path(row).is_file()],
            "active": self.endpoint.backend_model if self.process and self.process.poll() is None else None,
            "job": self.job,
        }

    def activate(self, key: str):
        if key not in self.catalog:
            raise ManagerError(404, "Choose a model from the starter catalog")
        if self.task and not self.task.done():
            if self.job and self.job["id"] == key:
                return self.status()
            raise ManagerError(409, "Wait for the current model setup to finish")
        if not self.runtime and not self.runtime_asset:
            raise ManagerError(503, "Install llama-server and restart Gateway to enable starter models")
        self.job = {"id": key, "state": "starting"}
        self.task = asyncio.create_task(self._activate(self.catalog[key]))
        return self.status()

    def restore(self):
        if not self.runtime and not self.runtime_asset:
            return
        try:
            key = (self.root / "active").read_text(encoding="ascii").strip()
        except FileNotFoundError:
            return
        except OSError:
            log.exception("Could not read the active starter model")
            return
        if key in self.catalog and self.path(self.catalog[key]).is_file():
            self.activate(key)

    async def _download(self, url, size, sha256, target, state):
        if target.is_file() and target.stat().st_size == size:
            def existing_digest():
                with target.open("rb") as file:
                    return hashlib.file_digest(file, "sha256").hexdigest()
            if await asyncio.to_thread(existing_digest) == sha256:
                return
        if shutil.disk_usage(target.parent).free < size + 128 * 1024**2:
            raise ManagerError(507, "Free space in the Gateway model library before downloading")
        digest = hashlib.sha256()
        received = 0
        fd, temporary = tempfile.mkstemp(dir=target.parent, suffix=".part")
        try:
            with os.fdopen(fd, "wb") as file:
                async with httpx.AsyncClient(timeout=60, follow_redirects=True, trust_env=False) as client:
                    async with client.stream("GET", url) as response:
                        response.raise_for_status()
                        async for chunk in response.aiter_bytes(1024**2):
                            received += len(chunk)
                            if received > size:
                                raise ValueError("Download exceeded the published size")
                            digest.update(chunk)
                            file.write(chunk)
                            self.job.update(state=state, received=received, size=size)
            if received != size or digest.hexdigest() != sha256:
                raise ValueError("Download did not match the published size and checksum")
            os.replace(temporary, target)
        finally:
            Path(temporary).unlink(missing_ok=True)

    async def _install_runtime(self):
        if self.runtime:
            return
        suffix, size, sha256 = self.runtime_asset
        name = f"llama-{RUNTIME_RELEASE}-bin-{suffix}"
        url = f"https://github.com/ggml-org/llama.cpp/releases/download/{RUNTIME_RELEASE}/{name}"
        with tempfile.TemporaryDirectory(dir=self.root) as temp:
            staging = Path(temp)
            archive = staging / name
            await self._download(url, size, sha256, archive, "runtime-download")
            unpacked = staging / "runtime"
            unpacked.mkdir()
            if suffix.endswith(".zip"):
                with zipfile.ZipFile(archive) as package:
                    package.extractall(unpacked)
            else:
                with tarfile.open(archive, "r:gz") as package:
                    package.extractall(unpacked, filter="data")
            executable = next(unpacked.rglob(self.executable), None)
            if executable is None:
                raise RuntimeError("The llama.cpp release did not contain llama-server")
            relative = executable.relative_to(unpacked)
            unpacked.rename(self.runtime_dir)
            self.runtime = self.runtime_dir / relative

    async def _activate(self, row):
        process = credentials = None
        try:
            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
            await self._install_runtime()
            target = self.path(row)
            url = f'https://huggingface.co/{row["repository"]}/resolve/{row["revision"]}/{quote(row["gguf_file"])}'
            await self._download(url, row["approx_download_bytes"], row["sha256"], target, "downloading")
            self.job["state"] = "loading"
            async with self.lock:
                if self.endpoint and self.endpoint.backend_model == row["id"] and await self.endpoint.ready():
                    self.job["state"] = "ready"
                    return
                with socket.socket() as listener:
                    listener.bind(("127.0.0.1", 0))
                    port = listener.getsockname()[1]
                credentials = tempfile.TemporaryDirectory(prefix="gateway-llama-")
                key_file = Path(credentials.name) / "key"
                key_file.write_text(secrets.token_hex(32), encoding="ascii")
                endpoint = LocalChatEndpoint()
                endpoint.url = f"http://127.0.0.1:{port}"
                endpoint.backend_model = row["id"]
                endpoint.label = row["model"]
                endpoint.key_file = str(key_file)
                endpoint.model_id = f'local-endpoint/starter/{row["id"]}'
                with (self.root / "runtime.log").open("ab") as runtime_log:
                    process = subprocess.Popen(
                        [self.runtime, "--host", "127.0.0.1", "--port", str(port),
                         "--api-key-file", str(key_file), "--no-webui", "--alias", row["id"],
                         "--device", "none", "--reasoning", "off",
                         "--model", str(target), "--n-gpu-layers", "0", "--parallel", "1",
                         "--ctx-size", str(row["initial_context_tokens"])],
                        stdin=subprocess.DEVNULL, stdout=runtime_log, stderr=subprocess.STDOUT,
                    )
                for _ in range(120):
                    if process.poll() is not None:
                        raise RuntimeError("llama-server exited. Check runtime.log in the model library")
                    if await endpoint.ready():
                        break
                    await asyncio.sleep(1)
                else:
                    raise RuntimeError("llama-server did not become ready. Check runtime.log in the model library")
                marker = self.root / "active"
                with tempfile.NamedTemporaryFile(dir=self.root, delete=False) as file:
                    temporary = Path(file.name)
                    file.write((row["id"] + "\n").encode("ascii"))
                try:
                    temporary.replace(marker)
                finally:
                    temporary.unlink(missing_ok=True)
                previous_process, previous_credentials = self.process, self.credentials
                self.process, self.credentials, self.endpoint = process, credentials, endpoint
                process = credentials = None
                await self._stop(previous_process, previous_credentials)
                self.job["state"] = "ready"
        except (ManagerError, OSError, httpx.HTTPError, RuntimeError, ValueError, tarfile.TarError, zipfile.BadZipFile) as exc:
            log.warning("Could not activate starter %s: %s", row["id"], exc)
            self.job.update(state="error", message=(
                str(exc) if isinstance(exc, (ManagerError, RuntimeError, ValueError)) else
                "Model setup failed. Check Gateway logs and try again."
            ))
        finally:
            await self._stop(process, credentials)

    @staticmethod
    async def _stop(process, credentials):
        if process and process.poll() is None:
            process.terminate()
            try:
                await asyncio.to_thread(process.wait, 5)
            except subprocess.TimeoutExpired:
                process.kill()
                await asyncio.to_thread(process.wait)
        if credentials:
            credentials.cleanup()

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        await self._stop(self.process, self.credentials)

    def endpoint_for(self, model):
        endpoint = self.endpoint
        return endpoint if endpoint and endpoint.matches(model) else None

    async def turn(self, model, messages):
        async with self.lock:
            endpoint = self.endpoint_for(model)
            if not endpoint:
                raise ManagerError(409, "Activate this starter model in Models before continuing")
            return await endpoint.turn(messages)
