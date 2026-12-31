"""Private authenticated-proxy front door for the remote operator dashboard.

This is a separate process from the LAN certificate front door. It forwards only
named operations to the loopback gateway, and each operation has its own remote
permission. A trusted authenticating proxy must be the only caller of this listener.
Tailscale Serve is the supported adapter; generic settings prepare other adapters.
"""

from __future__ import annotations

import os
import re
import json
from contextlib import asynccontextmanager

import httpx
from .dashboard.chat_artifacts import relay_artifact
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse

from .dashboard.routes import (DASHBOARD_ASSETS, STATIC as DASHBOARD_STATIC,
                               VALID_VIEWS, _asset_version, dashboard_html)


def _upstream() -> str:
    """Only the port is configurable. Never forward the proxy token off loopback."""
    port = remote_env("REMOTE_GATEWAY_PORT", "MOBILE_GATEWAY_PORT", "8080")
    if not re.fullmatch(r"[1-9][0-9]{0,4}", port) or int(port) > 65535:
        raise ValueError("Invalid remote Gateway port")
    return f"http://127.0.0.1:{port}"


def remote_env(name: str, legacy: str, default: str = "") -> str:
    """Prefer transport-neutral settings while retaining deployed mobile names."""
    return os.getenv(name, os.getenv(legacy, default))


def remote_identity() -> tuple[str, str, str, str]:
    host = remote_env("REMOTE_ALLOWED_HOST", "MOBILE_TAILSCALE_HOST").strip().lower()
    user = remote_env("REMOTE_ALLOWED_USER", "MOBILE_TAILSCALE_USER").strip().lower()
    header = remote_env(
        "REMOTE_IDENTITY_HEADER", "MOBILE_IDENTITY_HEADER", "Tailscale-User-Login"
    ).strip().lower()
    token = remote_env("REMOTE_PROXY_TOKEN", "MOBILE_PROXY_TOKEN")
    forbidden = {
        "authorization", "cookie", "host", "origin", "content-length", "content-type",
        "x-mobile-proxy-token", "x-remote-proxy-token",
    }
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", header) or header in forbidden:
        header = ""
    return host, user, header, token


MAX_BODY = 1_048_576
MAX_TURN_BODY = 15 * 1024 * 1024
MAX_TRANSFER_BODY = 12 * 1024 * 1024
DEFAULT_PERMISSIONS = (
    "observe,create,continue,interrupt,approve,workspace-read,workspace-write,"
    "transfer-read,transfer-write,transfer-delete,conversation-delete,settings,"
    "agent-command,model-control,rig-control,device-connect"
)
HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "connect-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; form-action 'self'; frame-ancestors 'none'"
    ),
}


def mobile_permissions() -> set[str]:
    return {item.strip() for item in remote_env(
        "REMOTE_PERMISSIONS", "MOBILE_PERMISSIONS", DEFAULT_PERMISSIONS,
    ).split(",") if item.strip()}


def operation(method: str, path: str) -> tuple[str, str] | None:
    """Return (permission, upstream path) for an exact mobile operation."""
    if method == "GET" and path == "/mobile/api/fleet/chat/offers":
        return "observe", "/dashboard/api/fleet/chat/offers"
    if method == "POST" and path in ("/mobile/api/fleet/chat/prepare", "/mobile/api/fleet/chat/turn"):
        return "model-control", path.replace("/mobile/api", "/dashboard/api", 1)
    if path == "/mobile/api/manager/recipients" and method == "GET":
        return "settings", "/v1/manager/recipients"
    if path == "/mobile/api/manager/recipients/invitations" and method == "POST":
        return "settings", "/v1/manager/recipients/invitations"
    revoke = re.fullmatch(
        r"/mobile/api/manager/recipients/(gateway_[a-f0-9]{32})", path)
    if method == "DELETE" and revoke:
        return "settings", f"/v1/manager/recipients/{revoke.group(1)}"
    if method == "POST" and path == "/mobile/api/recipients/enroll":
        return "device-connect", "/v1/recipients/enroll"
    heartbeat = re.fullmatch(
        r"/mobile/api/recipients/(gateway_[a-f0-9]{32})/heartbeat", path)
    if method == "POST" and heartbeat:
        return "device-connect", f"/v1/recipients/{heartbeat.group(1)}/heartbeat"
    if path == "/mobile/api/execution" and method in ("GET", "POST"):
        return "settings", "/dashboard/api/execution"
    if path == "/mobile/api/connections" and method in ("GET", "POST"):
        return ("observe" if method == "GET" else "mcp-manage"), "/dashboard/api/connections"
    if method == "POST" and path in ("/mobile/api/fleet/swarms", "/mobile/api/fleet/swarms/dissolve"):
        return "rig-control", path.replace("/mobile/api", "/dashboard/api", 1)
    if method == "POST" and path == "/mobile/api/conversations":
        return "create", "/dashboard/api/chat/conversations"
    if method == "POST" and path == "/mobile/api/transfers":
        # A proxy updated before Core must never fall back to legacy file admission.
        return "transfer-write", "/dashboard/api/transfers/remote"
    if method == "DELETE" and re.fullmatch(r"/mobile/api/transfers/[0-9a-f]{32}", path):
        return "transfer-delete", path.replace("/mobile/api", "/dashboard/api", 1)
    if method in ("GET", "HEAD") and re.fullmatch(r"/mobile/api/transfers(?:/[0-9a-f]{32})?", path):
        return "transfer-read", path.replace("/mobile/api", "/dashboard/api", 1)
    if method in ("GET", "HEAD"):
        if re.fullmatch(r"/mobile/api/chat/workspaces(?:/(?:tree|file|image|search|artifact))?", path):
            return "workspace-read", path.replace("/mobile/api", "/dashboard/api", 1)
        static = {
            "/mobile/api/fleet": ("observe", "/dashboard/api/fleet"),
            "/mobile/api/rig": ("observe", "/dashboard/api/rig"),
            "/mobile/api/models": ("observe", "/dashboard/api/models"),
            "/mobile/api/benchmarks": ("observe", "/dashboard/api/benchmarks"),
            "/mobile/api/conversations": ("observe", "/dashboard/api/chat/conversations"),
            "/mobile/api/options": ("observe", "/dashboard/api/chat/options"),
            "/mobile/api/workspaces": ("workspace-read", "/dashboard/api/chat/codex/account"),
            "/mobile/api/chat/conversations": ("observe", "/dashboard/api/chat/conversations"),
            "/mobile/api/chat/load-status": ("observe", "/dashboard/api/chat/load-status"),
            "/mobile/api/chat/options": ("observe", "/dashboard/api/chat/options"),
            "/mobile/api/chat/providers": ("observe", "/dashboard/api/chat/providers"),
            "/mobile/api/chat/codex/account": ("workspace-read", "/dashboard/api/chat/codex/account"),
            "/mobile/api/chat/claude/status": ("observe", "/dashboard/api/chat/claude/status"),
            "/mobile/api/chat/codex/status": ("observe", "/dashboard/api/chat/codex/status"),
            "/mobile/api/chat/codex/models": ("observe", "/dashboard/api/chat/codex/models"),
            "/mobile/api/chat/claude/models": ("observe", "/dashboard/api/chat/claude/models"),
        }
        if path in static:
            return static[path]
    if method == "POST" and path == "/mobile/api/chat/workspaces/reveal":
        return "workspace-write", "/dashboard/api/chat/workspaces/reveal"
    match = re.fullmatch(r"/mobile/api/(?:chat/)?conversations/([0-9a-f]{32})(?:/(.*))?", path)
    if match:
        cid, suffix = match.groups()
        base = f"/dashboard/api/chat/conversations/{cid}"
        if method in ("GET", "HEAD") and suffix in (None, "delta", "agent", "agent/events"):
            return "observe", base + ("/" + suffix if suffix else "")
        if method in ("GET", "HEAD") and suffix in (
                "workspace/tree", "workspace/file", "workspace/image", "workspace/search"):
            return "workspace-read", base + "/" + suffix
        if method == "POST" and suffix in ("turn", "agent/steer", "display-name", "anchor-refresh", "claude/settings"):
            return "continue", base + "/" + suffix
        if method == "POST" and suffix in ("prepare", "park", "model", "codex/model-effort"):
            return "model-control", base + "/" + suffix
        if method == "POST" and suffix in ("local/access", "codex/settings"):
            return "settings", base + "/" + suffix
        if method == "POST" and suffix == "agent/interrupt":
            return "interrupt", base + "/" + suffix
        if method == "POST" and suffix == "agent/command":
            return "agent-command", base + "/" + suffix
        if method == "POST" and suffix == "agent/approval":
            return "approve", base + "/" + suffix
        if method == "POST" and suffix == "workspace/file":
            return "workspace-write", base + "/" + suffix
        if method == "DELETE" and suffix is None:
            return "conversation-delete", base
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
        if path in controls:
            return controls[path]
    if method in ("GET", "HEAD") and path == "/mobile/api/manager/local-agent-capabilities":
        return "observe", "/v1/manager/local-agent-capabilities"
    if method == "POST" and path == "/mobile/api/manager/agent-routes/release":
        return "model-control", "/v1/manager/agent-routes/release"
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

    @app.api_route("/mobile/{path:path}", methods=["GET", "HEAD", "POST", "DELETE"])
    async def mobile(path: str, request: Request):
        if b"%" in request.scope.get("raw_path", b""):
            return JSONResponse({"error": "not found"}, status_code=404, headers=HEADERS)
        host, user, identity_header, proxy_token = remote_identity()
        if not user or not host or not identity_header or len(proxy_token) < 32:
            return JSONResponse({"error": "remote access is not configured"}, status_code=503, headers=HEADERS)
        if request.headers.get(identity_header, "").strip().lower() != user:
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
        if upstream.endswith("/claude/settings") and "settings" in enabled:
            permission = "settings"
        if route.startswith("/mobile/api/fleet/chat/") and not {"observe", "model-control", "continue", "create"} <= enabled:
            return JSONResponse({"error": "Fleet chat unavailable"}, status_code=403, headers=HEADERS)
        if permission not in enabled:
            return JSONResponse({"error": "remote permission denied", "permission": permission},
                                status_code=403, headers=HEADERS)
        body = b""
        if request.method in ("POST", "DELETE"):
            if request.headers.get("origin", "").lower() != f"https://{host}":
                return JSONResponse({"error": "invalid origin"}, status_code=403, headers=HEADERS)
            if request.headers.get("sec-fetch-site", "same-origin") != "same-origin":
                return JSONResponse({"error": "cross-site request"}, status_code=403, headers=HEADERS)
            if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
                return JSONResponse({"error": "JSON required"}, status_code=415, headers=HEADERS)
            limit = (MAX_TURN_BODY if upstream.endswith("/turn") else
                     MAX_TRANSFER_BODY if permission == "transfer-write" else MAX_BODY)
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
            if upstream == "/dashboard/api/chat/workspaces/artifact":
                return await relay_artifact(request, upstream, HEADERS, {
                    "X-Remote-Proxy-Token": proxy_token, "X-Mobile-Proxy-Token": proxy_token})
            if streaming:
                outgoing = request.app.state.client.build_request(
                    request.method, upstream, params=request.url.query, content=body,
                    headers={"X-Remote-Proxy-Token": proxy_token,
                             "X-Mobile-Proxy-Token": proxy_token,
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
            device_credential = request.headers.get("x-gateway-recipient-credential", "")
            response = await request.app.state.client.request(
                request.method, upstream, params=request.url.query, content=body,
                headers={"X-Remote-Proxy-Token": proxy_token,
                         "X-Mobile-Proxy-Token": proxy_token,
                         **({"X-Gateway-Recipient-Credential": device_credential}
                            if permission == "device-connect" and device_credential else {}),
                         **({"content-type": "application/json"} if body else {})},
                timeout=3600 if upstream.endswith(("/turn", "/prepare")) else (90 if upstream.endswith(("/offers", "/options", "/models")) else 35))
        except httpx.RequestError:
            return JSONResponse({"error": "gateway unavailable"}, status_code=503, headers=HEADERS)
        headers = dict(HEADERS)
        if response.headers.get("content-type"):
            headers["Content-Type"] = response.headers["content-type"]
        if permission == "transfer-read" and response.headers.get("content-disposition"):
            headers["Content-Disposition"] = response.headers["content-disposition"]
        return Response(response.content if request.method != "HEAD" else b"",
                        status_code=response.status_code, headers=headers)

    return app


app = create_app()
