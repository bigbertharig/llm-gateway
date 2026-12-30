"""Interactive PowerShell for the local Windows desktop browser session."""
import asyncio
import hmac
import os
from pathlib import Path

from fastapi import WebSocket, WebSocketDisconnect

terminal_assets = {
    "/dashboard/terminal/" + name: Path(__file__).parent / "static" / name
    for name in ("xterm.js", "addon-fit.js", "xterm.css")
}


def dimensions(data):
    return max(2, min(150, int(data["rows"]))), max(10, min(400, int(data["cols"])))


def launch(root, size):
    from winpty import PtyProcess

    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    # A fresh user shell should not inherit Gateway service credentials.
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "APPDATA", "COMSPEC", "COMPUTERNAME", "HOMEDRIVE", "HOMEPATH", "LOCALAPPDATA",
        "NUMBER_OF_PROCESSORS", "OS", "PATH", "PATHEXT", "PROCESSOR_ARCHITECTURE",
        "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "PSMODULEPATH",
        "PUBLIC", "SYSTEMDRIVE", "SYSTEMROOT", "TEMP", "TMP", "USERDOMAIN", "USERNAME",
        "USERPROFILE", "WINDIR",
    }}
    return PtyProcess.spawn([str(shell), "-NoLogo", "-NoProfile"], cwd=str(root), env=env, dimensions=size)


async def relay(ws, shell):
    async def output():
        while True:
            chunk = await asyncio.to_thread(shell.read, 8192)
            if chunk:
                await ws.send_text(chunk)

    async def input_stream():
        while True:
            data = await ws.receive_json()
            if not isinstance(data, dict):
                raise ValueError
            if "input" in data:
                if not isinstance(data["input"], str) or len(data["input"]) > 65536:
                    raise ValueError
                await asyncio.to_thread(shell.write, data["input"])
            else:
                await asyncio.to_thread(shell.setwinsize, *dimensions(data))

    tasks = [asyncio.create_task(output()), asyncio.create_task(input_stream())]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await asyncio.to_thread(shell.close, True)


def register_terminal(app, session, cookie, host, origin):
    @app.websocket("/dashboard/terminal")
    async def terminal(ws: WebSocket):
        # WebSockets do not pass through the desktop HTTP middleware.
        if (not ws.client or ws.client.host != "127.0.0.1" or ws.headers.get("host") != host
                or ws.headers.get("origin") != origin
                or not hmac.compare_digest(ws.cookies.get(cookie, "").encode(), session.encode())):
            await ws.close(code=1008)
            return
        await ws.accept()
        try:
            data = await asyncio.wait_for(ws.receive_json(), timeout=10)
            roots = {str(Path(p).resolve()): Path(p).resolve()
                     for p in os.getenv("CODEX_CHAT_WORKSPACES", "").split(os.pathsep) if p}
            root = roots.get(data["root"])
            if root is None or not root.is_dir():
                await ws.close(code=1008)
                return
            shell = await asyncio.to_thread(launch, root, dimensions(data))
            await relay(ws, shell)
        except WebSocketDisconnect:
            return
        except EOFError:
            pass
        except (OSError, ImportError, RuntimeError, TimeoutError, ValueError, KeyError, TypeError):
            await ws.close(code=1011)
            return
        await ws.close()
