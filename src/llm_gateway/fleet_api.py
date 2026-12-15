"""Opt-in Gateway fleet task API. Existing Gateway bearer authentication applies."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from .fleet import FleetError, FleetScheduler


def router(scheduler: FleetScheduler) -> APIRouter:
    api = APIRouter(prefix="/v1/fleet")

    def invoke(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except FleetError as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    @api.post("/nodes/{node_id}/heartbeat")
    def heartbeat(node_id: str, body: dict):
        return invoke(
            scheduler.register,
            node_id,
            body.get("kinds"),
            body.get("slots"),
            body.get("telemetry"),
        )

    @api.post("/rigs/{node_id}/heartbeat")
    def rig_heartbeat(node_id: str, body: dict):
        return invoke(scheduler.announce_rig, node_id, body)

    @api.get("/nodes")
    def nodes():
        return invoke(scheduler.nodes)

    @api.delete("/nodes/{node_id}")
    def unregister(node_id: str):
        return invoke(scheduler.unregister, node_id)

    @api.post("/jobs")
    def submit(body: dict):
        return invoke(scheduler.submit, body.get("id"), body.get("kind"), body.get("payload"))

    @api.get("/jobs/{job_id}")
    def get(job_id: str):
        return invoke(scheduler.get, job_id)

    @api.post("/nodes/{node_id}/claim")
    def claim(node_id: str):
        return invoke(scheduler.claim, node_id)

    @api.post("/nodes/{node_id}/renew")
    def renew(node_id: str, body: dict):
        return invoke(scheduler.renew, node_id, body.get("id"), body.get("claim"))

    @api.post("/nodes/{node_id}/complete")
    def complete(node_id: str, body: dict):
        return invoke(
            scheduler.complete,
            node_id,
            body.get("id"),
            body.get("claim"),
            body.get("result"),
            body.get("telemetry"),
        )

    @api.post("/nodes/{node_id}/fail")
    def fail(node_id: str, body: dict):
        return invoke(
            scheduler.fail,
            node_id,
            body.get("id"),
            body.get("claim"),
            body.get("error"),
            retryable=body.get("retryable", True),
        )

    @api.post("/jobs/{job_id}/cancel")
    def cancel(job_id: str):
        return invoke(scheduler.cancel, job_id)

    return api
