"""Local browser entry point for an independent Windows Gateway profile."""
import argparse
import asyncio
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser

import uvicorn
import win32api
import win32event
from fastapi import Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

from . import lan_dashboard, profile
from .windows_acl import create_private_directory, require_private_acl

HOST = "127.0.0.1:18444"
ORIGIN = "http://" + HOST
PAGE = "/dashboard/cloud"
COOKIE = "gateway_browser"
BOOTSTRAP = """<!doctype html><meta charset="utf-8"><title>Opening Gateway</title>
<p id="status">Opening Gateway…</p>
<script nonce="NONCE">
const ticket = location.hash.slice(1);
history.replaceState(null, "", "/");
fetch("/session", {method:"POST", headers:{"Content-Type":"application/json"},
  body:JSON.stringify({ticket})}).then(response => {
  if (response.ok) location.replace("/dashboard/cloud");
  else document.getElementById("status").textContent = "Open Gateway again from the desktop shortcut.";
});
</script>"""


def http_check(address, status):
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(40):
        try:
            with client.open(address, timeout=3) as response:
                actual = response.status
        except urllib.error.HTTPError as exc:
            actual = exc.code
        except urllib.error.URLError:
            time.sleep(0.25)
            continue
        if actual != status:
            raise RuntimeError(f"{address} returned HTTP {actual}, expected {status}")
        return
    raise RuntimeError(f"Timed out waiting for {address}")


def shutdown_event(config):
    identity = os.path.normcase(str(config.resolve())).encode()
    return "Local\\LLMGateway-" + hashlib.sha256(identity).hexdigest()


def stop_existing(config):
    """Signal this profile's server and wait for its listeners to close."""
    with win32event.OpenEvent(win32event.EVENT_MODIFY_STATE, False, shutdown_event(config)) as event:
        win32event.SetEvent(event)
    ports = profile.load_profile(config)
    for _ in range(100):
        try:
            for port in (int(HOST.split(":")[1]), ports["gateway_port"], ports["mobile"]["port"]):
                with socket.socket() as listener:
                    listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                    listener.bind(("127.0.0.1", port))
            return
        except OSError:
            time.sleep(0.2)
    raise RuntimeError("The previous Gateway is still shutting down. Try again shortly.")


class Listener:
    def __init__(self, app, port):
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, proxy_headers=False,
                                                   access_log=False, log_config=None))
        self.socket = socket.socket()
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        self.socket.bind(("127.0.0.1", port))
        self.socket.listen()

    async def start(self):
        self.task = asyncio.create_task(self.server.serve(sockets=[self.socket]))
        while not self.server.started:
            if self.task.done():
                await self.task
                raise RuntimeError("The Gateway listener did not start.")
            await asyncio.sleep(0.05)

    async def stop(self):
        self.server.should_exit = True
        await self.task
        self.socket.close()


class Gateway:
    """Manage the local listeners for this profile."""
    def __init__(self, config):
        self.config = config
        self.cfg = profile.load_profile(config)
        self.settings = profile.configure(self.cfg)
        self.core = self.mobile = None
        self.target = f"http://127.0.0.1:{self.cfg['mobile']['port']}"
        self.upstream = f"http://127.0.0.1:{self.cfg['gateway_port']}"

    async def start_mobile(self):
        from .mobile_dashboard import create_app
        self.mobile = Listener(create_app(gateway_key=self.settings.api_keys[0]), self.cfg["mobile"]["port"])
        await self.mobile.start()
        await asyncio.to_thread(http_check, self.target + "/mobile/", 403)

    async def start_core(self):
        from .app import create_app
        self.core = Listener(create_app(self.settings), self.settings.port)
        await self.core.start()
        await asyncio.to_thread(http_check, self.upstream + "/health", 200)
        await asyncio.to_thread(http_check, self.upstream + "/dashboard/", 401)
        if self.cfg["mobile"]["enabled"]:
            await self.start_mobile()

    async def stop(self):
        for listener in (self.mobile, self.core):
            if listener:
                await listener.stop()

def create_app(gateway, ticket):
    app = lan_dashboard.create_app(upstream_url=gateway.upstream, gateway_key=gateway.settings.api_keys[0],
                                   browser_origin=ORIGIN)
    session = secrets.token_urlsafe(32)
    expires = time.monotonic() + 120

    @app.middleware("http")
    async def browser(request: Request, call_next):
        nonlocal ticket
        headers = lan_dashboard.SECURITY_HEADERS
        if request.headers.get("host") != HOST or request.client.host != "127.0.0.1":
            return Response(status_code=403, headers=headers)
        path = request.url.path
        if request.method in ("POST", "DELETE") and (
                request.headers.get("origin") != ORIGIN or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"
                or request.headers.get("content-type", "").split(";")[0] != "application/json"):
            return Response(status_code=403, headers=headers)
        if path == "/" and request.method == "GET":
            nonce = secrets.token_urlsafe(18)
            policy = f"default-src 'none'; script-src 'nonce-{nonce}'; connect-src 'self'; frame-ancestors 'none'"
            return HTMLResponse(BOOTSTRAP.replace("NONCE", nonce), headers={**headers, "Content-Security-Policy": policy})
        if path == "/session" and request.method == "POST":
            body = await request.body()
            if len(body) > 256:
                return Response(status_code=403, headers=headers)
            try:
                supplied = json.loads(body)["ticket"]
            except (ValueError, KeyError, TypeError):
                return Response(status_code=403, headers=headers)
            if not ticket or time.monotonic() > expires or not isinstance(supplied, str) or not hmac.compare_digest(
                    supplied.encode(), ticket.encode()):
                return Response(status_code=403, headers=headers)
            ticket = None
            response = Response(status_code=204, headers=headers)
            response.set_cookie(COOKIE, session, path="/dashboard", httponly=True, samesite="strict")
            return response
        if not hmac.compare_digest(request.cookies.get(COOKIE, "").encode(), session.encode()):
            return Response(status_code=401, headers=headers)
        return await call_next(request)

    return app


def prepare(config):
    create_private_directory(config.parent)
    if not config.exists():
        profile.main(["init", "--config", str(config)])
    cfg = profile.load_profile(config)
    if cfg["device"]["role"] not in ("manager", "hybrid"):
        raise ValueError("A browser dashboard requires a manager or hybrid profile.")
    for path in (config, cfg["api_keys_file"], cfg["mobile_proxy_token_file"], cfg["device"]["identity_file"]):
        require_private_acl(path)
    root = cfg["data_dir"]
    if not os.getenv("CODEX_CHAT_WORKSPACES"):
        workspace = root / "workspace"
        workspace.mkdir(parents=True, exist_ok=True)
        os.environ["CODEX_CHAT_WORKSPACES"] = str(workspace)
    codex_home = root / "codex"
    create_private_directory(codex_home)
    os.environ["CODEX_HOME"] = str(codex_home)
    os.environ.setdefault("GATEWAY_FLEET_DISCOVERY", "0")
    topology = config.parent / "fleet-topology.json"
    if topology.is_file():
        os.environ.setdefault("GATEWAY_FLEET_TOPOLOGY", str(topology))


def create_shortcut(config):
    from win32com.client import Dispatch

    shell = Dispatch("WScript.Shell")
    path = Path(shell.SpecialFolders("Desktop")) / "LLM Gateway.lnk"
    if path.exists():
        raise FileExistsError(f"Shortcut already exists at {path}")
    shortcut = shell.CreateShortcut(str(path))
    shortcut.TargetPath = str(Path(sys.executable).with_name("pythonw.exe"))
    shortcut.Arguments = subprocess.list2cmdline(["-m", "llm_gateway.desktop_browser", "--config", str(config), "--restart"])
    shortcut.WorkingDirectory = str(config.parent)
    shortcut.Description = "Open the local Gateway dashboard"
    shortcut.Save()
    print(f"Desktop shortcut: {path}")


async def serve(gateway, event):
    ticket = secrets.token_urlsafe(32)
    browser = Listener(create_app(gateway, ticket), int(HOST.split(":")[1]))
    try:
        await gateway.start_core()
        await browser.start()
        print(f"Gateway is ready at {ORIGIN}{PAGE}", flush=True)
        webbrowser.open(ORIGIN + "/#" + ticket)
        while not browser.task.done():
            if win32event.WaitForSingleObject(event, 0) == win32event.WAIT_OBJECT_0:
                browser.server.should_exit = True
                break
            await asyncio.sleep(0.25)
        await browser.task
    finally:
        await gateway.stop()


def main():
    parser = argparse.ArgumentParser(description="Start the local Windows Gateway and open Settings.")
    parser.add_argument("--config", type=Path, default=profile.default_path())
    parser.add_argument("--desktop-shortcut", action="store_true", help="Create an optional desktop shortcut.")
    parser.add_argument("--restart", action="store_true", help="Stop the previous instance of this profile first.")
    args = parser.parse_args()
    config = args.config.expanduser().absolute()
    prepare(config)
    if args.desktop_shortcut:
        create_shortcut(config)
    if args.restart:
        try:
            stop_existing(config)
        except win32event.error as exc:
            if exc.winerror != 2:
                raise
    with win32event.CreateEvent(None, True, False, shutdown_event(config)) as event:
        if win32api.GetLastError() == 183:
            raise RuntimeError("This profile is already running. Use --restart to reopen it.")
        asyncio.run(serve(Gateway(config), event))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, win32event.error) as exc:
        if sys.stderr is None:
            win32api.MessageBox(0, str(exc), "LLM Gateway", 0x10)
        else:
            print(str(exc), file=sys.stderr)
        sys.exit(1)
