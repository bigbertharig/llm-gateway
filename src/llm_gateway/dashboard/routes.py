"""Gateway dashboard routes: manager status/actions and imported evidence."""

from __future__ import annotations

import asyncio
import html
import hashlib
from functools import lru_cache
import json
import os
import shlex
import httpx
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from ..orchestration_client import OrchestrationClient as Manager
from ..model_library import display_summary, install_export
from ..orchestration_client import ManagerError
from ..fleet import FleetError
from . import sources
from .chat import MAX_MESSAGE

from .transfers import REMOTE_DOCUMENTS
from .fleet import FleetInventory, lightweight_mode
from .orchestration_install import OrchestrationInstall

STATIC = Path(__file__).parent / "static"
DASHBOARD_ASSETS = frozenset({
    "dashboard.css", "dashboard-core.js", "dashboard-rig.js", "dashboard-models.js",
    "dashboard-benchmarks.js", "dashboard-chat.js", "dashboard-app.js",
})
VALID_VIEWS = frozenset({"rig", "models", "benchmarks", "upload", "cloud", "chat", "coding"})


def _asset_version() -> str:
    signature = []
    for name in sorted(DASHBOARD_ASSETS):
        stat = (STATIC / name).stat()
        signature.append((name, stat.st_mtime_ns, stat.st_size))
    return _hash_assets(tuple(signature))


@lru_cache(maxsize=1)
def _hash_assets(signature) -> str:
    digest = hashlib.sha256()
    for name, _, _ in signature:
        digest.update(name.encode())
        digest.update((STATIC / name).read_bytes())
    return digest.hexdigest()[:16]


def dashboard_html(*, asset_base: str = "/dashboard/assets",
                   api_base: str = "/dashboard/api",
                   page_base: str = "/dashboard",
                   runtime_enabled: bool = True,
                   surface: str = "local",
                   permissions: set[str] | frozenset[str] = frozenset()) -> str:
    """Render the shared dashboard shell behind an authenticated operator ingress."""
    attrs = {"message-limit": str(MAX_MESSAGE), "runtime-enabled": str(runtime_enabled).lower(), "surface": surface,
             "api-base": api_base, "page-base": page_base, "lightweight": str(lightweight_mode()).lower(),
             "permissions": ",".join(sorted(permissions))}
    if surface == "remote":
        attrs["remote-documents"] = ",".join(sorted(REMOTE_DOCUMENTS))
    body = (
        "<body " + " ".join(
            f'data-{name}="{html.escape(value, quote=True)}"' for name, value in attrs.items()) + ">"
    )
    theme = os.getenv("GATEWAY_DASHBOARD_THEME", "blue").strip().lower()
    if theme not in {"blue", "purple", "green", "pink", "black"}:
        theme = "blue"
    title = os.getenv("GATEWAY_DASHBOARD_TITLE", "").strip() or "Rig dashboard"
    return (STATIC / "index.html").read_text(encoding="utf-8").replace(
        "/dashboard/assets/", asset_base.rstrip("/") + "/").replace(
        "__ASSET_VERSION__", _asset_version()).replace(
        '<html lang="en">', f'<html lang="en" data-dashboard-theme="{theme}">').replace(
        "<body>", body).replace(
        "__DASHBOARD_TITLE__", html.escape(title))



async def _body(request: Request) -> dict[str, Any]:
    try:
        body = json.loads(await request.body() or b"{}")
    except ValueError as exc:
        raise ManagerError(400, f"invalid JSON body: {exc}") from exc
    if not isinstance(body, dict):
        raise ManagerError(400, "body must be a JSON object")
    return body


def _gpus(value: Any) -> list[int]:
    if isinstance(value, str):
        value = [v for v in value.replace(" ", "").split(",") if v]
    try:
        gpus = sorted({int(g) for g in value or []})
    except (TypeError, ValueError) as exc:
        raise ManagerError(400, f"gpu ids must be numbers: {value!r}") from exc
    if not gpus:
        raise ManagerError(400, "give at least one GPU id")
    return gpus


def _unavailable(exc: Exception) -> JSONResponse:
    return JSONResponse({"error": {"message": f"{type(exc).__name__}: {exc}", "type": "dashboard_source"}},
                        status_code=503)


def require_manager(manager):
    if manager is None:
        raise ManagerError(503, 'Local runtime integration is unavailable')
    return manager


def _model_catalog(manager, evidence=None) -> dict[str, Any]:
    owner = manager.profiles.summary if manager is not None else {}
    summary = evidence if evidence is not None else owner
    if not isinstance(summary, dict):
        summary = {}
    if manager is None:
        connection = {"state": "not_configured", "message": "Connect an Orchestration controller to install and run local models."}
    elif getattr(manager, "node", None) is None:
        connection = {"state": "configured", "message": "Orchestration is configured; waiting for a validated snapshot."}
    else:
        connection = {"state": "connected", "message": "Model inventory and runtime policy are supplied by Orchestration.",
                      "node_id": manager.node.get("node_id")}
    return {"schema": "gateway-model-catalog/1", "connection": connection,
            "source": "benchmarking_export" if evidence is not None else "orchestration_model_catalog",
            "source_sha256": summary.get("source_sha256"),
            "runtime_source_sha256": owner.get("source_sha256") if isinstance(owner, dict) else None,
            "models": summary.get("models") or [],
            "key_tests": summary.get("key_tests") or [], "evidence_error": summary.get("error")}


def router(manager: Manager, fleet: FleetInventory,
           installer: OrchestrationInstall, library_path: str = "") -> APIRouter:
    evidence = None
    managed = installer.root.parent / "benchmarking" / "model_library_export.json"
    can_install = not library_path and manager is None
    install_lock = asyncio.Lock()

    async def catalog():
        nonlocal evidence
        if evidence is not None or not (library_path or (can_install and managed.is_file())):
            return evidence
        async with install_lock:
            if evidence is None and (library_path or managed.is_file()):
                evidence = await asyncio.to_thread(read_evidence)
        return evidence

    def read_evidence():
        try:
            return display_summary(Path(library_path) if library_path else managed)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {"error": "Cannot read the configured Benchmarking export. Check GATEWAY_MODEL_LIBRARY and its version and hash."}

    def benchmark_component():
        from ..model_library import EXPORT_SHA256
        if not can_install or managed.is_symlink() or managed.parent.is_symlink():
            return dict(state="external", installed="", available="", actions=[],
                        message="The catalog comes from a configured library or controller.")
        if not managed.is_file():
            return dict(state="available", installed="", available=EXPORT_SHA256, actions=["install"],
                        message="Download published model scores and speed measurements (1.3 MB).")
        try:
            with managed.open("rb") as stream:
                installed = hashlib.file_digest(stream, "sha256").hexdigest()
        except OSError:
            return dict(state="unavailable", installed="", available=EXPORT_SHA256, actions=[],
                        message="Cannot read the catalog. Check file permissions and refresh.")
        current = installed == EXPORT_SHA256
        return dict(state="ready" if current else "outdated", installed=installed, available=EXPORT_SHA256,
                    actions=["repair", "remove"] if current else ["update", "repair", "remove"],
                    message="Catalog versions use the file checksum. No model weights are included.")

    async def change_catalog(action, *, from_settings=False):
        nonlocal evidence
        async with install_lock:
            if not can_install or managed.is_symlink() or managed.parent.is_symlink():
                raise HTTPException(403)
            if from_settings and action not in (await asyncio.to_thread(benchmark_component))["actions"]:
                raise HTTPException(409)
            if action == "remove":
                managed.unlink(missing_ok=True)
                evidence = None
                return
            if action == "install" and managed.is_file():
                evidence = await asyncio.to_thread(read_evidence)
                if "error" not in evidence:
                    return
            try:
                evidence = await asyncio.to_thread(install_export, managed)
            except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                raise ManagerError(502, "Could not download and verify the benchmark catalog. Check connectivity and retry.") from exc
    r = APIRouter(prefix="/dashboard")

    @r.api_route("/api/execution", methods=["GET", "POST"])
    async def execution_settings(request: Request):
        from .. import execution
        try:
            if request.method == "POST":
                body = await _body(request)
                if set(body) != {"mode"}:
                    raise HTTPException(400, "Expected only an execution mode")
                execution.save(body["mode"])
            return {"mode": execution.preference(), "default": execution.default_mode(),
                    "rig_configured": manager is not None, "fleet_configured": fleet.scheduler is not None}
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(400, "Invalid execution preference") from exc
        except OSError as exc:
            raise HTTPException(503, "Cannot access execution preference") from exc

    @r.api_route("/api/components", methods=["GET", "POST"])
    async def components(request: Request):
        if getattr(request.state, "surface", "local") != "local":
            raise HTTPException(403)
        if request.method == "POST":
            if request.headers.get("content-type", "").split(";")[0] != "application/json":
                raise HTTPException(415)
            body = await _body(request)
            if set(body) != {"id", "action"} or body["action"] not in ("install", "repair", "update", "remove"):
                raise HTTPException(400)
            try:
                if body["id"] == "orchestration":
                    await installer.manage(body["action"])
                elif body["id"] == "benchmarking":
                    await change_catalog(body["action"], from_settings=True)
                else:
                    raise HTTPException(400)
            except (ValueError, RuntimeError, OSError) as exc:
                raise ManagerError(409, "Could not apply this change. Refresh component status and retry.") from exc
        reporter = await asyncio.to_thread(installer.component)
        benchmark = await asyncio.to_thread(benchmark_component)
        return JSONResponse({"orchestration": reporter, "benchmarking": benchmark},
                            headers={"Cache-Control": "no-store"})

    @r.api_route("/api/connections", methods=["GET", "POST"])
    async def manage_connections(request: Request):
        from . import connections, dashboard_mcp_servers as servers
        if request.method == "POST":
            if (request.headers.get("content-type", "").split(";")[0] != "application/json"
                    or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"):
                raise HTTPException(403)
            body = await _body(request)
            if set(body) != {"id", "enabled", "version"} or not isinstance(body["id"], str):
                raise HTTPException(400)
            try:
                connections.toggle(body["id"], body["enabled"], body["version"])
            except ValueError as exc:
                raise HTTPException(409, "Refresh and check connection setup") from exc
        rows = connections.inventory(servers.catalog_servers(), servers.remote_tool_servers(), True)
        from ..harness_client import tool_status
        status = await asyncio.to_thread(tool_status)
        for row in rows:
            if row["id"] == "harness_tools":
                row["label"] = "Harness tools"
                row["source"] = "Harness"
                row["tools"] = [name for name in row["tools"] if name in status["tools"]]
                row["status"] = status["status"] if row["enabled"] else "Off"
                if row["status"] == "Connected" and not status.get("window_granted"):
                    row["status"] += " (no active window grant)"
        return JSONResponse({"connections":rows}, headers={"Cache-Control":"no-store"})

    @r.get("", include_in_schema=False)
    async def bare():
        return RedirectResponse("/dashboard/")

    @r.get("/", response_class=HTMLResponse)
    @r.get("/{view}", response_class=HTMLResponse)
    async def page(view: str | None = None):
        if view is not None and view not in VALID_VIEWS:
            raise HTTPException(status_code=404)
        return HTMLResponse(dashboard_html(runtime_enabled=manager is not None),
                            headers={"Cache-Control": "no-store"})

    @r.get("/assets/{name}", include_in_schema=False)
    async def dashboard_asset(name: str):
        if name not in DASHBOARD_ASSETS:
            raise HTTPException(status_code=404)
        media_type = "text/css" if name.endswith(".css") else "text/javascript"
        return Response((STATIC / name).read_bytes(), media_type=media_type,
                        headers={"Cache-Control": "private, max-age=31536000, immutable"})

    # ---------------------------------------------------------------- rig (the manager)

    async def rig_status():
        status = await require_manager(manager).status()
        # Shared-weight runtimes are owned by orchestration and do not appear in
        # the manager's ordinary profile list. Include their read-only status.
        try:
            service = (await require_manager(manager).rig.status()).get("shared_kv_service")
        except Exception:
            service = None
        return {**status, "shared_model_service": service}

    @r.post("/api/rig/kill")
    async def kill(request: Request):
        b = await _body(request)
        return await require_manager(manager).kill(_gpus(b.get("gpu_ids")), str(b.get("reason") or "dashboard"))

    @r.post("/api/rig/unload")
    async def unload(request: Request):
        b = await _body(request)
        if not b.get("profile"):
            raise ManagerError(400, "give a profile")
        return await require_manager(manager).unload_profile(str(b["profile"]))

    @r.post("/api/rig/unclaim")
    async def unclaim(request: Request):
        b = await _body(request)
        if not b.get("name"):
            raise ManagerError(400, "give a claim name")
        return {"released": await require_manager(manager).remove_claim(str(b["name"]))}

    @r.post("/api/rig/run/{action}")
    async def run_action(action: str, request: Request):
        """Recover (resume from its checkpoint), dismiss or stop a run from the rig's report."""
        b = await _body(request)
        if not b.get("run"):
            raise ManagerError(400, "give a run id")
        run = str(b["run"])
        if action == "recover":
            return await require_manager(manager).recover_run(run)
        if action == "dismiss":
            return await require_manager(manager).dismiss_run(run, "dashboard")
        if action == "stop":
            return await require_manager(manager).stop_run(run, "dashboard")
        raise ManagerError(404, f"no run action {action}")

    @r.post("/api/rig/cancel")
    async def cancel(request: Request):
        b = await _body(request)
        if not b.get("item"):
            raise ManagerError(400, "give a plan item id")
        return {"item": await require_manager(manager).cancel_item(str(b["item"]))}

    @r.post("/api/rig/load")
    async def load(request: Request):
        b = await _body(request)
        if not b.get("model"):
            raise ManagerError(400, "give a model")
        gpu_ids = _gpus(b["gpu_ids"]) if b.get("gpu_ids") else None
        return await require_manager(manager).load_model(
            str(b["model"]), gpu_ids=gpu_ids, cards=int(b["cards"]) if b.get("cards") and not gpu_ids else None,
            use=str(b.get("use") or "chat"), extra_args=shlex.split(str(b.get("args") or "")),
            wait_s=float(b.get("wait_s") or 0), force=bool(b.get("force")))

    # ---------------------------------------------------------------- models and benchmarks

    @r.get("/api/rig")
    async def rig():
        return await rig_status()

    @r.get("/api/fleet/install-orchestration")
    @r.post("/api/fleet/install-orchestration")
    async def install_orchestration(request: Request):
        if getattr(request.state, "surface", "local") != "local":
            raise HTTPException(status_code=403, detail="Open local Fleet to install Orchestration")
        if request.method == "POST":
            if not request.headers.get("content-type", "").startswith("application/json"):
                raise HTTPException(status_code=415, detail="Use the local Fleet install button")
            return installer.start()
        return installer.status()

    @r.get("/api/fleet")
    async def fleet_status():
        try:
            primary = await asyncio.wait_for(rig_status(), timeout=15) if manager else None
        except (ManagerError, TimeoutError):
            primary = None
        return {**await fleet.snapshot(primary), "primary_rig": primary,
                "local_orchestration_installed": installer.status()["state"] == "ready"}

    @r.post("/api/fleet/swarms")
    @r.post("/api/fleet/swarms/dissolve")
    async def update_swarm(request: Request):
        if fleet.scheduler is None:
            raise ManagerError(503, "Enable the Gateway worker registry first")
        body = await _body(request)
        if not isinstance(body, dict):
            raise ManagerError(400, "Provide swarm details")
        try:
            if request.url.path.endswith("/dissolve"):
                return await asyncio.to_thread(fleet.scheduler.dissolve_swarm, body.get("name"))
            return await asyncio.to_thread(fleet.scheduler.create_swarm, body.get("name"), body.get("members"),
                                           fleet.discovered_worker_ids())
        except FleetError as exc:
            raise ManagerError(exc.status, str(exc)) from exc

    @r.get("/api/models")
    async def models():
        try:
            return _model_catalog(manager, await catalog())
        except (OSError, ValueError) as exc:
            return _unavailable(exc)

    @r.get("/api/benchmarks")
    async def benchmarks():
        try:
            summary = sources.benchmark_evidence_summary(_model_catalog(manager, await catalog()))
            summary["can_install"] = can_install and (evidence is None or "error" in evidence)
            return summary
        except (OSError, ValueError) as exc:
            return _unavailable(exc)

    @r.post("/api/benchmarks/install")
    async def install_benchmarks(request: Request):
        if getattr(request.state, "surface", "local") != "local" or not can_install:
            raise HTTPException(403, "This catalog is managed separately.")
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            raise HTTPException(415, "Expected JSON")
        if await _body(request) != {}:
            raise HTTPException(400, "Unexpected install options")
        await change_catalog("install")
        return await benchmarks()

    return r
