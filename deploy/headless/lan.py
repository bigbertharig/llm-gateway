"""Passwordless HTTP for a trusted Wi-Fi subnet only. Never publish this listener."""

import asyncio
import ipaddress
import json
import socket
import struct
from contextlib import asynccontextmanager

import httpx
from starlette.applications import Starlette
from starlette.background import BackgroundTask
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route


def interface():
    import fcntl

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:

        def read(op):
            return socket.inet_ntoa(
                fcntl.ioctl(sock, op, struct.pack("256s", b"wlan0"))[20:24]
            )

        return ipaddress.IPv4Interface(f"{read(0x8915)}/{read(0x891B)}")


@asynccontextmanager
async def lifespan(app):
    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:18080",
        trust_env=False,
        timeout=httpx.Timeout(900, connect=4),
    ) as client:
        app.state.client = client
        yield


async def login_request(action):
    reader, writer = await asyncio.open_unix_connection("/app/login.sock")
    try:
        writer.write(action.encode("ascii") + b"\n")
        await writer.drain()
        return json.loads(await reader.readline())
    finally:
        writer.close()


async def tailscale(request, host):
    action = "status"
    if request.method == "POST":
        if (request.headers.get("origin") != "http://" + host
                or request.headers.get("content-type") != "application/json"
                or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"):
            return Response(status_code=403)
        try:
            if int(request.headers.get("content-length", "0")) not in range(1, 129):
                return Response(status_code=400)
            body = await request.json()
        except ValueError:
            return Response(status_code=400)
        if body != {"action": "login"}:
            return Response(status_code=400)
        action = "login"
    elif request.method != "GET":
        return Response(status_code=405)
    try:
        data = await asyncio.wait_for(login_request(action), timeout=26)
    except (OSError, ValueError, asyncio.TimeoutError):
        data = {"error": "Pi sign-in service unavailable. Refresh to try again."}
    return JSONResponse(data, status_code=503 if "error" in data else 200,
                        headers={"Cache-Control": "no-store"})


async def forward(request: Request):
    try:
        wifi = interface()
    except OSError:
        return Response(status_code=503)
    host = request.headers.get("host", "")
    if (
        not request.client
        or ipaddress.ip_address(request.client.host) not in wifi.network
        or host
        not in (f"{wifi.ip}:18444", f"{socket.gethostname().lower()}.local:18444")
        or request.headers.get("origin", "http://" + host) != "http://" + host
        or request.headers.get("sec-fetch-site") == "cross-site"
        and request.method != "GET"
    ):
        return Response(status_code=403)
    path = request.scope["raw_path"]
    if path == b"/dashboard/api/tailscale":
        return await tailscale(request, host)
    if path != b"/health" and not path.startswith(b"/dashboard/"):
        return Response(status_code=404)
    headers = {
        k: v
        for k, v in request.headers.items()
        if k in ("accept", "content-type", "last-event-id", "range", "if-none-match")
    }
    headers["accept-encoding"] = "identity"
    client = request.app.state.client
    url = httpx.URL("http://127.0.0.1:18080").copy_with(
        raw_path=path
        + (
            b"?" + request.scope["query_string"]
            if request.scope["query_string"]
            else b""
        )
    )
    if not (
        url.path.startswith("/dashboard/") or url.path == "/health"
    ) or ".." in url.path.split("/"):
        return Response(status_code=404)
    try:
        req = client.build_request(
            request.method, url, headers=headers, content=request.stream()
        )
        res = await client.send(req, stream=True)
    except httpx.HTTPError:
        return Response("Gateway starting", status_code=503)
    out = {
        k: v
        for k, v in res.headers.items()
        if k not in ("connection", "transfer-encoding", "keep-alive", "server", "date")
    }
    return StreamingResponse(
        res.aiter_raw(),
        res.status_code,
        headers=out,
        background=BackgroundTask(res.aclose),
    )


app = Starlette(
    lifespan=lifespan,
    routes=[
        Route(
            "/{path:path}",
            forward,
            methods=["GET", "HEAD", "POST", "DELETE", "PATCH", "PUT"],
        )
    ],
)
