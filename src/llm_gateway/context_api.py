"""HTTP surface for model-job context admission and cutoff recovery."""

from fastapi import APIRouter

from .context_policy import (
    ContextPolicyError,
    choose_loaded_retry_route,
    resolve_context,
    retry_after_cutoff,
)


router = APIRouter(prefix="/v1/jobs/context", tags=["job-context"])


def _invoke(function, body: dict):
    try:
        return function(**body)
    except TypeError as exc:
        raise ContextPolicyError(f"invalid context operation arguments: {exc}", status=400) from exc


@router.post("/resolve")
def resolve(body: dict):
    return _invoke(resolve_context, body)


@router.post("/retry")
def retry(body: dict):
    return _invoke(retry_after_cutoff, body)


@router.post("/route")
def route(body: dict):
    return _invoke(choose_loaded_retry_route, body)
