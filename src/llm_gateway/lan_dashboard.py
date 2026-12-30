"""TLS client-certificate front door for the local dashboard only.

The main gateway remains on Pi loopback. Nginx enforces client TLS
certificates and advertises the trusted CA; this app limits HTTP routes.
"""

from __future__ import annotations

import os
import re
from contextlib import asynccontextmanager

import httpx
from .dashboard.chat_artifacts import relay_artifact
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

UPSTREAM = "http://127.0.0.1:8080"
GET_PATHS = frozenset({
    "/gpurig", "/gpurig/", "/dashboard", "/dashboard/",
    "/dashboard/assets/dashboard.css", "/dashboard/assets/dashboard-core.js",
    "/dashboard/assets/dashboard-rig.js", "/dashboard/assets/dashboard-models.js",
    "/dashboard/assets/dashboard-benchmarks.js", "/dashboard/assets/dashboard-chat.js",
    "/dashboard/assets/dashboard-app.js", "/dashboard/api/rig", "/dashboard/api/models",
    "/dashboard/api/benchmarks", "/dashboard/api/fleet", "/dashboard/api/fleet/install-orchestration",
    "/dashboard/api/chat/options", "/dashboard/api/chat/providers", "/dashboard/api/chat/conversations",
    "/dashboard/api/chat/codex/account",
    "/dashboard/api/chat/codex/models", "/dashboard/api/chat/claude/models", "/dashboard/api/chat/codex/status", "/dashboard/api/chat/claude/status",
    "/dashboard/api/cloud/settings", "/dashboard/api/cloud/openrouter/models",
    "/v1/manager/local-agent-capabilities",
})
RIG_ACTIONS = frozenset({"kill", "unload", "unclaim", "cancel", "load"})
RUN_ACTIONS = frozenset({"recover", "dismiss", "stop"})
MAX_BODY = 1_048_576
MAX_CHAT_TURN_BODY = 15 * 1024 * 1024
MAX_TRANSFER_BODY = 12 * 1024 * 1024
SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src https://fonts.gstatic.com; connect-src 'self'; "
        "img-src 'self' data: blob:; media-src 'self' blob:; form-action 'self'; frame-ancestors 'none'"
    ),
}


def _allowed(method: str, path: str) -> bool:
    if path in ("/dashboard/api/connections", "/dashboard/api/components"):
        return method in ("GET", "POST")
    if path == "/dashboard/api/chat/workspaces/reveal":
        return method == "POST"
    transfer = re.fullmatch(r'/dashboard/api/transfers(?:/[0-9a-f]{32})?', path)
    if transfer:
        collection = path == '/dashboard/api/transfers'
        return (method in ('GET', 'HEAD') or
                (method == 'POST' and collection) or
                (method == 'DELETE' and not collection))
    workspace = re.fullmatch(r'/dashboard/api/chat/conversations/[0-9a-f]{32}/workspace/(tree|file|image|search)', path)
    if workspace:
        return method in ('GET', 'HEAD') or (method == 'POST' and path.endswith('/file'))
    if method in ("GET", "HEAD"):
        if re.fullmatch(r"/dashboard/api/chat/workspaces(?:/(?:tree|file|image|search|artifact))?", path):
            return True
        if re.fullmatch(r"/gpurig/(?:rig|models|benchmarks|upload|cloud|chat|coding)", path):
            return True
        if re.fullmatch(r"/dashboard/api/chat/conversations/[0-9a-f]{32}/delta", path):
            return True
        return path in GET_PATHS or (path.startswith("/dashboard/api/chat/conversations/")
                                     and (len(path.rsplit("/", 1)[-1]) == 32 or
                                          (path.endswith("/agent") and len(path.split("/")[-2]) == 32)))
    if method == "DELETE":
        return path.startswith("/dashboard/api/chat/conversations/") and len(path.rsplit("/", 1)[-1]) == 32
    if method != "POST":
        return False
    if path == "/dashboard/api/chat/conversations":
        return True
    if path in ("/dashboard/api/chat/loaded-model/reset", "/dashboard/api/chat/loaded-model/unload"):
        return True
    if path in ("/dashboard/api/fleet/swarms", "/dashboard/api/fleet/swarms/dissolve",
                "/dashboard/api/fleet/install-orchestration", "/dashboard/api/benchmarks/install"):
        return True
    if path == "/v1/manager/agent-routes/release":
        return True
    if path in ("/dashboard/api/chat/codex/login", "/dashboard/api/chat/codex/logout"):
        return True
    if path in ("/dashboard/api/cloud/openrouter", "/dashboard/api/cloud/claude",
                "/dashboard/api/cloud/codex/api-key", "/dashboard/api/cloud/codex/login",
                "/dashboard/api/cloud/codex/logout", "/dashboard/api/cloud/codex/api-logout",
                "/dashboard/api/cloud/claude-code/logout", "/dashboard/api/cloud/claude-code/login",
                "/dashboard/api/cloud/claude-code/login/complete"):
        return True
    if path.startswith("/dashboard/api/chat/conversations/") and path.endswith((
            "/agent/approval", "/agent/command", "/agent/steer", "/agent/interrupt",
            "/codex/settings", "/claude/settings", "/local/access")):
        return len(path.split("/")[-3]) == 32
    if re.fullmatch(r"/dashboard/api/chat/conversations/[0-9a-f]{32}/(?:display-name|unlink|anchor-refresh)", path):
        return True
    if path.startswith("/dashboard/api/chat/conversations/") and path.endswith(("/turn", "/model", "/prepare", "/park")):
        return len(path.split("/")[-2]) == 32
    if path.startswith("/dashboard/api/rig/run/"):
        return path.rsplit("/", 1)[-1] in RUN_ACTIONS
    if path.startswith("/dashboard/api/rig/"):
        return path.rsplit("/", 1)[-1] in RIG_ACTIONS
    return False


def create_app(transport: httpx.AsyncBaseTransport | None = None, *,
               upstream_url: str = UPSTREAM, gateway_key: str | None = None,
               browser_origin: str | None = None) -> FastAPI:
    upstream_headers = {"Authorization": f"Bearer {gateway_key}"} if gateway_key else None

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with httpx.AsyncClient(base_url=upstream_url, timeout=35, transport=transport,
                                     headers=upstream_headers, trust_env=False, follow_redirects=False) as client:
            app.state.client = client
            yield

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    @app.api_route("/{path:path}", methods=["GET", "HEAD", "POST", "DELETE"])
    async def proxy(path: str, request: Request):
        route = request.url.path
        raw = request.scope.get("raw_path", b"")
        browser_page = browser_origin and request.method in ("GET", "HEAD") and re.fullmatch(
            r"/dashboard/(?:rig|models|benchmarks|upload|cloud|chat|coding)", route)
        if b"%" in raw or not (browser_page or _allowed(request.method, route)):
            return JSONResponse({"error": "not found"}, status_code=404, headers=SECURITY_HEADERS)
        allowed_hosts = (browser_origin.removeprefix("http://") if browser_origin
                         else os.getenv("LAN_DASHBOARD_ALLOWED_HOSTS", ""))
        host = request.headers.get("host", "").lower()
        if host not in {h.strip().lower() for h in allowed_hosts.split(",")}:
            return JSONResponse({"error": "invalid host"}, status_code=400, headers=SECURITY_HEADERS)
        if request.method in ("POST", "DELETE"):
            if request.headers.get("origin") != (browser_origin or f"https://{host}"):
                return JSONResponse({"error": "invalid origin"}, status_code=403, headers=SECURITY_HEADERS)
            if request.headers.get("sec-fetch-site", "same-origin") != "same-origin":
                return JSONResponse({"error": "cross-site request"}, status_code=403, headers=SECURITY_HEADERS)
            if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
                return JSONResponse({"error": "JSON required"}, status_code=415, headers=SECURITY_HEADERS)
            try:
                declared_length = int(request.headers.get("content-length", "0"))
            except ValueError:
                return JSONResponse({"error": "invalid length"}, status_code=400, headers=SECURITY_HEADERS)
            body_limit = (MAX_CHAT_TURN_BODY if route.endswith("/turn") else
                          MAX_TRANSFER_BODY if route == "/dashboard/api/transfers" else MAX_BODY)
            if declared_length < 0 or declared_length > body_limit:
                return JSONResponse({"error": "request too large"}, status_code=413, headers=SECURITY_HEADERS)
            chunks = bytearray()
            async for chunk in request.stream():
                chunks.extend(chunk)
                if len(chunks) > body_limit:
                    return JSONResponse({"error": "request too large"}, status_code=413,
                                        headers=SECURITY_HEADERS)
            body = bytes(chunks)
        else:
            body = b""
        try:
            upstream_route = ("/dashboard/" if route in ("/gpurig", "/gpurig/") else
                              "/dashboard/" + route.removeprefix("/gpurig/") if route.startswith("/gpurig/") else route)
            if route == "/dashboard/api/chat/workspaces/artifact":
                return await relay_artifact(request, upstream_route, SECURITY_HEADERS)
            if route.endswith("/turn") and request.headers.get("accept", "").startswith("text/event-stream"):
                client = request.app.state.client
                upstream_request = client.build_request(request.method, upstream_route,
                    params=request.url.query, content=body,
                    headers={"content-type": "application/json", "accept": "text/event-stream"},
                    timeout=3600)
                upstream = await client.send(upstream_request, stream=True)
                if upstream.status_code >= 400:
                    content = await upstream.aread()
                    await upstream.aclose()
                    return Response(content, status_code=upstream.status_code, headers=SECURITY_HEADERS)
                async def relay():
                    try:
                        async for chunk in upstream.aiter_raw():
                            yield chunk
                    finally:
                        await upstream.aclose()
                return StreamingResponse(relay(), media_type="text/event-stream",
                    headers={**SECURITY_HEADERS, "Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
            result = await request.app.state.client.request(
                request.method, upstream_route, params=request.url.query,
                content=body, headers={"content-type": "application/json"} if body else {},
                timeout=3600 if route.endswith("/turn") else 900 if route.endswith("/prepare") else 35,
            )
        except httpx.RequestError:
            return JSONResponse({"error": "dashboard unavailable"}, status_code=503, headers=SECURITY_HEADERS)
        headers = dict(SECURITY_HEADERS)
        if "location" in result.headers:
            headers["Location"] = result.headers["location"]
        if "content-type" in result.headers:
            headers["Content-Type"] = result.headers["content-type"]
        if route.startswith("/dashboard/assets/") and "cache-control" in result.headers:
            headers["Cache-Control"] = result.headers["cache-control"]
        return Response(result.content if request.method != "HEAD" else b"", status_code=result.status_code,
                        headers=headers)

    return app


app = create_app()
