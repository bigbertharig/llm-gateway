"""Local browser entry point for an independent Gateway profile."""
import argparse
import asyncio
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser

import uvicorn
from fastapi import Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

from . import lan_dashboard, profile
from .harness_install import HarnessInstall
if os.name == "nt":
    import win32api
    import win32event
    from .windows_acl import create_private_directory, require_private_acl
    launch_errors = (OSError, ValueError, RuntimeError, win32event.error)
else:
    launch_errors = (OSError, ValueError, RuntimeError)

    def require_private_acl(path):
        info = path.lstat()
        if info.st_uid != os.getuid() or info.st_mode & 0o077 or path.is_symlink():
            raise PermissionError(f"Expected owner-only access to {path}")

    def create_private_directory(path):
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        require_private_acl(path)

HOST = "127.0.0.1:18444"
ORIGIN = "http://" + HOST
PAGE = "/dashboard/cloud"
LOCAL_API = "/dashboard/api/tailscale"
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
    event = win32event.OpenEvent(win32event.EVENT_MODIFY_STATE, False, shutdown_event(config))
    try:
        win32event.SetEvent(event)
    finally:
        event.Close()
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
                                                   # Live dashboard event streams otherwise keep shutdown open forever.
                                                   timeout_graceful_shutdown=4,
                                                   access_log=False, log_config=None))
        self.socket = socket.socket()
        option = socket.SO_EXCLUSIVEADDRUSE if os.name == "nt" else socket.SO_REUSEADDR
        self.socket.setsockopt(socket.SOL_SOCKET, option, 1)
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
        self.core = self.mobile = self.login = None
        self.harness = HarnessInstall(self.cfg["data_dir"], create_private_directory)
        self.target = f"http://127.0.0.1:{self.cfg['mobile']['port']}"
        self.upstream = f"http://127.0.0.1:{self.cfg['gateway_port']}"
        self.identity = None
        self.remote_url = None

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
        if self.harness.marker.exists() and self.harness.config.exists() and self.harness.python.is_file():
            self.harness.start()

    async def stop(self):
        await self.harness.stop()
        for listener in (self.mobile, self.core):
            if listener:
                await listener.stop()

    def network(self):
        if not shutil.which("tailscale"):
            return {"message": "Install Tailscale for remote access.", "action": "install",
                    "label": "Install Tailscale"}
        if self.login and self.login.poll() is None:
            return {"message": "Complete sign-in in your browser, then choose Refresh."}
        result = subprocess.run(["tailscale", "status", "--json"], capture_output=True, timeout=8)
        if b"access is denied" in result.stderr.lower():
            return {"message": "Windows denied access to Tailscale. Open Gateway from your usual Windows account."}
        if not result.stdout:
            return {"message": "Open the Tailscale app and check its connection, then choose Refresh."}
        status = json.loads(result.stdout)
        if status["BackendState"] in ("NeedsLogin", "Stopped"):
            return {"message": "Remote access is off.", "action": "login", "label": "Log in to Tailscale"}
        if status["BackendState"] == "NeedsMachineAuth":
            return {"message": "This device needs approval from your Tailscale administrator."}
        if status["BackendState"] != "Running":
            return {"message": "Waiting for Tailscale. Choose Refresh after it connects."}
        me = status["Self"]
        dns = me["DNSName"].rstrip(".").lower()
        login = status["User"][str(me["UserID"])]["LoginName"]
        if not dns.endswith(".ts.net") or not login or not login.isascii() or any(c.isspace() for c in login):
            raise RuntimeError("Tailscale did not provide a device name and operator login.")
        if socket.gethostbyname(dns) not in me["TailscaleIPs"]:
            raise RuntimeError("This device's Tailscale address could not be verified.")
        self.identity = (dns, login)
        if self.cfg["mobile"]["enabled"] and self.mobile:
            mobile = self.cfg["mobile"]
            if (mobile["tailscale_host"], mobile["tailscale_user"]) != self.identity:
                return {"message": "The active Tailscale account differs from the approved account."}
            url = "https://" + dns + "/mobile/"
            http_check(url, 200)
            self.remote_url = url
        if self.remote_url:
            return {"message": f"Remote access enabled for {login}.", "url": self.remote_url}
        return {"message": f"Connected as {login}. Allow this account to open Gateway at {dns}?",
                "action": "enable", "label": "Enable remote access"}

    async def action(self, action):
        if action == "install" and not shutil.which("tailscale"):
            webbrowser.open("https://tailscale.com/download/windows")
            return {"message": "Install Tailscale, then choose Refresh."}
        approved = self.identity
        state = await asyncio.to_thread(self.network)
        if action == "login" and state.get("action") == "login":
            self.login = subprocess.Popen(["tailscale", "up"], stdin=subprocess.DEVNULL,
                                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return {"message": "Complete sign-in in your browser, then choose Refresh."}
        if action == "enable" and state.get("action") == "enable":
            if approved != self.identity:
                return state
            await self.enable()
            return {"message": f"Remote access enabled for {self.identity[1]}.", "url": self.remote_url}
        return state

    async def enable(self):
        dns, login = self.identity
        serve = json.loads(await asyncio.to_thread(
            subprocess.check_output, ["tailscale", "serve", "status", "--json"], timeout=10))
        if serve and (serve.get("Web") or serve.get("AllowFunnel") or "443" in serve.get("TCP", {})):
            raise RuntimeError("Tailscale already has a web service. Review it before enabling Gateway.")
        old = self.config.read_text(encoding="utf-8")
        before, separator, mobile = old.partition("[mobile]")
        mobile = mobile.replace("enabled = false", "enabled = true")
        mobile = mobile.replace('tailscale_host = ""', "tailscale_host = " + json.dumps(dns))
        mobile = mobile.replace('tailscale_user = ""', "tailscale_user = " + json.dumps(login))
        new = before + separator + mobile
        published = False
        try:
            self.config.write_text(new, encoding="utf-8")
            updated = profile.load_profile(self.config)
            settings = updated["mobile"]
            if not settings["enabled"] or (settings["tailscale_host"], settings["tailscale_user"]) != self.identity:
                raise RuntimeError("The existing mobile settings differ from this Tailscale account.")
            profile.configure(updated)
            await self.start_mobile()
            await asyncio.to_thread(subprocess.run, ["tailscale", "serve", "--bg", self.target], check=True, timeout=30)
            published = True
            url = "https://" + dns + "/mobile/"
            await asyncio.to_thread(http_check, url, 200)
            self.cfg = updated
            self.remote_url = url
        except Exception:
            if published:
                await asyncio.to_thread(subprocess.run, ["tailscale", "serve", "--https=443", "off"], timeout=15)
            if self.mobile:
                await self.mobile.stop()
                self.mobile = None
            self.config.write_text(old, encoding="utf-8")
            profile.configure(self.cfg)
            raise


def create_app(gateway, ticket):
    app = lan_dashboard.create_app(upstream_url=gateway.upstream, gateway_key=gateway.settings.api_keys[0],
                                   browser_origin=ORIGIN)
    session = secrets.token_urlsafe(32)
    expires = time.monotonic() + 120
    from .dashboard.terminal import register_terminal, terminal_assets
    terminal_enabled = os.name == "nt" and gateway.cfg["desktop_terminal"]
    if terminal_enabled:
        register_terminal(app, session, COOKIE, HOST, ORIGIN)

    lock = asyncio.Lock()
    network_requested = gateway.cfg["mobile"]["enabled"]

    @app.middleware("http")
    async def browser(request: Request, call_next):
        nonlocal ticket, network_requested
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
        if request.method == "GET" and path == "/dashboard/terminal/status":
            return JSONResponse({"enabled": terminal_enabled}, headers=headers)
        if terminal_enabled and request.method == "GET" and path in terminal_assets:
            asset = terminal_assets[path]
            return Response(asset.read_bytes(), media_type="text/css" if path.endswith(".css") else "text/javascript",
                            headers=headers)
        if path == "/dashboard/api/components/harness":
            if request.method == "GET":
                return JSONResponse(await asyncio.to_thread(gateway.harness.component), headers=headers)
            if request.method != "POST":
                return Response(status_code=405, headers=headers)
            try:
                body = await request.json()
                if not isinstance(body, dict) or set(body) != {"action"} or not isinstance(body["action"], str):
                    return Response(status_code=400, headers=headers)
                return JSONResponse(await gateway.harness.manage(body["action"]), headers=headers)
            except (ValueError, RuntimeError, OSError):
                return JSONResponse({"error": "Refresh Harness status and retry."}, status_code=409, headers=headers)
        if path == "/dashboard/api/harness-install":
            if request.method == "GET":
                return JSONResponse(gateway.harness.status(), headers=headers)
            if request.method != "POST":
                return Response(status_code=405, headers=headers)
            try:
                if await request.json() != {"action": "install"}:
                    return Response(status_code=400, headers=headers)
            except ValueError:
                return Response(status_code=400, headers=headers)
            return JSONResponse(gateway.harness.start(), headers=headers)
        if path == LOCAL_API and request.method in ("GET", "POST"):
            async with lock:
                try:
                    if request.method == "POST":
                        body = await request.json()
                        action = body.get("action") if isinstance(body, dict) else None
                        if action not in ("login", "enable", "install"):
                            return Response(status_code=400, headers=headers)
                        network_requested = True
                        data = await gateway.action(action)
                    elif network_requested:
                        data = await asyncio.to_thread(gateway.network)
                    else:
                        data = {"message": "Local access is ready. Remote access is optional.",
                                "action": "login", "label": "Log in to Tailscale"}
                    return JSONResponse(data, headers=headers)
                except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError) as exc:
                    return JSONResponse({"error": str(exc)}, status_code=409, headers=headers)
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
    # Migrated installations may already have a dedicated, ACL-protected home.
    codex_home = Path(os.getenv("GATEWAY_CODEX_HOME") or root / "codex")
    if not codex_home.is_absolute():
        raise ValueError("GATEWAY_CODEX_HOME must be an absolute private directory")
    create_private_directory(codex_home)
    os.environ["CODEX_HOME"] = str(codex_home)
    topology = config.parent / "fleet-topology.json"
    if topology.is_file():
        os.environ.setdefault("GATEWAY_FLEET_TOPOLOGY", str(topology))
    # Desktop profiles must opt in to LAN queries. Never advertise from a topology file.
    path = os.getenv("GATEWAY_FLEET_TOPOLOGY")
    if "GATEWAY_FLEET_DISCOVERY" not in os.environ:
        browse = path and json.loads(Path(path).read_text(encoding="utf-8")).get("discovery") == "browse"
        os.environ["GATEWAY_FLEET_DISCOVERY"] = "browse" if browse else "0"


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
        if os.name == "posix":
            # Stop the browser first so its upstream stays available while requests drain.
            loop = asyncio.get_running_loop()
            for sig in (signal.SIGINT, signal.SIGTERM):
                loop.add_signal_handler(sig, setattr, browser.server, "should_exit", True)
        print(f"Gateway is ready at {ORIGIN}{PAGE}", flush=True)
        if not await asyncio.to_thread(webbrowser.open, ORIGIN + "/#" + ticket):
            browser.server.should_exit = True
            await browser.task
            raise RuntimeError("Could not open Settings. Start from a graphical desktop with a default browser.")
        while event is not None and not browser.task.done():
            if win32event.WaitForSingleObject(event, 0) == win32event.WAIT_OBJECT_0:
                browser.server.should_exit = True
                break
            await asyncio.sleep(0.25)
        await browser.task
    finally:
        await gateway.stop()


def main():
    parser = argparse.ArgumentParser(description="Start the local Gateway and open Settings.")
    parser.add_argument("--config", type=Path, default=profile.default_path())
    parser.add_argument("--desktop-shortcut", action="store_true", help="Create an optional desktop shortcut.")
    parser.add_argument("--restart", action="store_true", help="Stop the previous instance of this profile first.")
    args = parser.parse_args()
    if os.name != "nt" and (args.desktop_shortcut or args.restart):
        parser.error("--desktop-shortcut and --restart are Windows-only")
    if os.name != "nt":
        os.umask(0o077)
    config = args.config.expanduser().absolute()
    prepare(config)
    if os.name != "nt":
        asyncio.run(serve(Gateway(config), None))
        return
    if args.desktop_shortcut:
        create_shortcut(config)
    if args.restart:
        try:
            stop_existing(config)
        except win32event.error as exc:
            if exc.winerror != 2:
                raise
    event = win32event.CreateEvent(None, True, False, shutdown_event(config))
    try:
        if win32api.GetLastError() == 183:
            raise RuntimeError("This profile is already running. Use --restart to reopen it.")
        asyncio.run(serve(Gateway(config), event))
    finally:
        event.Close()


if __name__ == "__main__":
    try:
        main()
    except launch_errors as exc:
        if os.name == "nt" and sys.stderr is None:
            win32api.MessageBox(0, str(exc), "LLM Gateway", 0x10)
        else:
            print(str(exc), file=sys.stderr)
        sys.exit(1)
