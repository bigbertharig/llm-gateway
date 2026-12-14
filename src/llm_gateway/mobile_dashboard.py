"""Private Tailscale Serve front door for the mobile dashboard.

This is a separate process from the LAN certificate front door. It forwards only
named operations to the loopback gateway, and each operation has its own mobile
permission. Tailscale Serve must be the only caller of this loopback listener.
"""

from __future__ import annotations

import os
import re
import json
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse

from .dashboard.routes import (DASHBOARD_ASSETS, STATIC as DASHBOARD_STATIC,
                               VALID_VIEWS, _asset_version, dashboard_html)


def _upstream() -> str:
    """Only the port is configurable. Never forward the mobile token off loopback."""
    port = os.getenv("MOBILE_GATEWAY_PORT", "8080")
    if not re.fullmatch(r"[1-9][0-9]{0,4}", port) or int(port) > 65535:
        raise ValueError("Invalid MOBILE_GATEWAY_PORT")
    return f"http://127.0.0.1:{port}"


MAX_BODY = 1_048_576
MAX_TURN_BODY = 15 * 1024 * 1024
MAX_TRANSFER_BODY = 12 * 1024 * 1024
HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
        "connect-src 'self'; img-src 'self' data:; form-action 'self'; frame-ancestors 'none'"
    ),
}


def mobile_permissions() -> set[str]:
    return {item.strip() for item in os.getenv(
        "MOBILE_PERMISSIONS",
        "observe,create,continue,interrupt,approve,workspace-read,transfer-read,transfer-write",
    ).split(",") if item.strip()}


def operation(method: str, path: str) -> tuple[str, str] | None:
    """Return (permission, upstream path) for an exact mobile operation."""
    if method == "POST" and path == "/mobile/api/conversations":
        return "create", "/dashboard/api/chat/conversations"
    if method == "POST" and path == "/mobile/api/transfers":
        return "transfer-write", "/dashboard/api/transfers"
    if method in ("GET", "HEAD") and re.fullmatch(r"/mobile/api/transfers(?:/[0-9a-f]{32})?", path):
        return "transfer-read", path.replace("/mobile/api", "/dashboard/api", 1)
    if method in ("GET", "HEAD"):
        static = {
            "/mobile/api/rig": ("observe", "/dashboard/api/rig"),
            "/mobile/api/models": ("observe", "/dashboard/api/models"),
            "/mobile/api/benchmarks": ("observe", "/dashboard/api/benchmarks"),
            "/mobile/api/conversations": ("observe", "/dashboard/api/chat/conversations"),
            "/mobile/api/options": ("observe", "/dashboard/api/chat/options"),
            "/mobile/api/workspaces": ("workspace-read", "/dashboard/api/chat/codex/account"),
            "/mobile/api/chat/conversations": ("observe", "/dashboard/api/chat/conversations"),
            "/mobile/api/chat/options": ("observe", "/dashboard/api/chat/options"),
            "/mobile/api/chat/codex/account": ("workspace-read", "/dashboard/api/chat/codex/account"),
            "/mobile/api/chat/codex/models": ("observe", "/dashboard/api/chat/codex/models"),
        }
        if path in static:
            return static[path]
    match = re.fullmatch(r"/mobile/api/(?:chat/)?conversations/([0-9a-f]{32})(?:/(.*))?", path)
    if match:
        cid, suffix = match.groups()
        base = f"/dashboard/api/chat/conversations/{cid}"
        if method in ("GET", "HEAD") and suffix in (None, "delta", "agent", "agent/events"):
            return "observe", base + ("/" + suffix if suffix else "")
        if method in ("GET", "HEAD") and suffix in (
                "workspace/tree", "workspace/file", "workspace/image", "workspace/search"):
            return "workspace-read", base + "/" + suffix
        if method == "POST" and suffix in ("turn", "agent/steer"):
            return "continue", base + "/" + suffix
        if method == "POST" and suffix in ("prepare", "park", "model"):
            return "model-control", base + "/" + suffix
        if method == "POST" and suffix == "agent/interrupt":
            return "interrupt", base + "/" + suffix
        if method == "POST" and suffix == "agent/command":
            return "agent-command", base + "/" + suffix
        if method == "POST" and suffix == "agent/approval":
            return "approve", base + "/" + suffix
        if method == "POST" and suffix == "workspace/file":
            return "workspace-write", base + "/" + suffix
    if method == "POST" and path == "/mobile/api/chat/conversations":
        return "create", "/dashboard/api/chat/conversations"
    if method == "POST" and path in ("/mobile/api/chat/loaded-model/reset",
                                      "/mobile/api/chat/loaded-model/unload"):
        return "model-control", path.replace("/mobile/api", "/dashboard/api", 1)
    if method == "POST":
        controls = {f"/mobile/api/rig/{name}": ("rig-control", f"/dashboard/api/rig/{name}")
                    for name in ("kill", "unload", "unclaim", "cancel", "load")}
        controls.update({f"/mobile/api/rig/run/{name}":
                         ("rig-control", f"/dashboard/api/rig/run/{name}")
                         for name in ("recover", "dismiss", "stop")})
        return controls.get(path)
    return None


def create_app(transport: httpx.AsyncBaseTransport | None = None, *, gateway_key: str = "") -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with httpx.AsyncClient(base_url=_upstream(), transport=transport, trust_env=False,
                                     headers={"Authorization": f"Bearer {gateway_key}"} if gateway_key else {},
                                     follow_redirects=False, timeout=35) as client:
            app.state.client = client
            yield

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    @app.api_route("/mobile/{path:path}", methods=["GET", "HEAD", "POST"])
    async def mobile(path: str, request: Request):
        if b"%" in request.scope.get("raw_path", b""):
            return JSONResponse({"error": "not found"}, status_code=404, headers=HEADERS)
        user = os.getenv("MOBILE_TAILSCALE_USER", "").strip().lower()
        host = os.getenv("MOBILE_TAILSCALE_HOST", "").strip().lower()
        proxy_token = os.getenv("MOBILE_PROXY_TOKEN", "")
        if not user or not host or len(proxy_token) < 32:
            return JSONResponse({"error": "mobile access is not configured"}, status_code=503, headers=HEADERS)
        if request.headers.get("tailscale-user-login", "").strip().lower() != user:
            return JSONResponse({"error": "forbidden"}, status_code=403, headers=HEADERS)
        if request.headers.get("host", "").lower() != host:
            return JSONResponse({"error": "invalid host"}, status_code=400, headers=HEADERS)
        route = request.url.path
        page_match = re.fullmatch(r"/mobile(?:/([a-z]+))?/?", route)
        if page_match and request.method in ("GET", "HEAD"):
            view = page_match.group(1)
            if view is not None and view not in VALID_VIEWS:
                return JSONResponse({"error": "not found"}, status_code=404, headers=HEADERS)
            page = dashboard_html(
                asset_base="/mobile/assets", api_base="/mobile/api", page_base="/mobile",
                runtime_enabled=os.getenv("GATEWAY_MODE", "integrated") != "cloud",
                surface="remote", permissions=mobile_permissions())
            return HTMLResponse(page, headers=HEADERS)
        asset_match = re.fullmatch(r"/mobile/assets/([a-z0-9.-]+)", route)
        if asset_match and request.method in ("GET", "HEAD"):
            name = asset_match.group(1)
            if name not in DASHBOARD_ASSETS:
                return JSONResponse({"error": "not found"}, status_code=404, headers=HEADERS)
            media_type = "text/css" if name.endswith(".css") else "text/javascript"
            headers = dict(HEADERS)
            headers["Cache-Control"] = "private, max-age=31536000, immutable"
            return Response((DASHBOARD_STATIC / name).read_bytes() if request.method == "GET" else b"",
                            media_type=media_type, headers=headers)
        if route == "/mobile/api/capabilities" and request.method == "GET":
            return JSONResponse({"permissions": sorted(mobile_permissions()),
                                 "surface": "remote", "asset_version": _asset_version()}, headers=HEADERS)
        selected = operation(request.method, route)
        if selected is None:
            return JSONResponse({"error": "not found"}, status_code=404, headers=HEADERS)
        permission, upstream = selected
        enabled = mobile_permissions()
        if permission not in enabled:
            return JSONResponse({"error": "mobile permission denied", "permission": permission},
                                status_code=403, headers=HEADERS)
        body = b""
        if request.method == "POST":
            if request.headers.get("origin", "").lower() != f"https://{host}":
                return JSONResponse({"error": "invalid origin"}, status_code=403, headers=HEADERS)
            if request.headers.get("sec-fetch-site", "same-origin") != "same-origin":
                return JSONResponse({"error": "cross-site request"}, status_code=403, headers=HEADERS)
            if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
                return JSONResponse({"error": "JSON required"}, status_code=415, headers=HEADERS)
            limit = (MAX_TURN_BODY if upstream.endswith("/turn") else
                     MAX_TRANSFER_BODY if upstream == "/dashboard/api/transfers" else MAX_BODY)
            try:
                length = int(request.headers.get("content-length", "0"))
            except ValueError:
                return JSONResponse({"error": "invalid length"}, status_code=400, headers=HEADERS)
            if length < 0 or length > limit:
                return JSONResponse({"error": "request too large"}, status_code=413, headers=HEADERS)
            chunks = bytearray()
            async for chunk in request.stream():
                chunks.extend(chunk)
                if len(chunks) > limit:
                    return JSONResponse({"error": "request too large"}, status_code=413, headers=HEADERS)
            body = bytes(chunks)
        try:
            streaming = (upstream.endswith("/agent/events") or
                         (upstream.endswith("/turn") and body and
                          json.loads(body).get("stream") is True))
        except (ValueError, AttributeError):
            streaming = False
        try:
            if streaming:
                outgoing = request.app.state.client.build_request(
                    request.method, upstream, params=request.url.query, content=body,
                    headers={"X-Mobile-Proxy-Token": proxy_token,
                             "content-type": "application/json"}, timeout=3600)
                response = await request.app.state.client.send(outgoing, stream=True)
                async def relay():
                    try:
                        async for chunk in response.aiter_bytes():
                            yield chunk
                    finally:
                        await response.aclose()
                headers = dict(HEADERS)
                headers["Cache-Control"] = "no-cache"
                headers["X-Accel-Buffering"] = "no"
                return StreamingResponse(relay(), status_code=response.status_code,
                                         media_type=response.headers.get("content-type", "text/event-stream"),
                                         headers=headers)
            response = await request.app.state.client.request(
                request.method, upstream, params=request.url.query, content=body,
                headers={"X-Mobile-Proxy-Token": proxy_token,
                         **({"content-type": "application/json"} if body else {})},
                timeout=3600 if upstream.endswith("/turn") else 35)
        except httpx.RequestError:
            return JSONResponse({"error": "gateway unavailable"}, status_code=503, headers=HEADERS)
        headers = dict(HEADERS)
        if response.headers.get("content-type"):
            headers["Content-Type"] = response.headers["content-type"]
        return Response(response.content if request.method != "HEAD" else b"",
                        status_code=response.status_code, headers=headers)

    return app


app = create_app()
