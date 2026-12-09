"""Gateway admission and retry policy for plan-owned model context."""

from __future__ import annotations

from typing import Any


REQUEST_SCHEMA = "analysis-context-request/1"
ADMISSION_SCHEMA = "gateway-context-admission/1"
OUTCOME_SCHEMA = "gateway-context-outcome/1"
CONTEXT_TIERS = (16_384, 32_768, 65_536, 131_072, 196_608, 262_144)


class ContextPolicyError(ValueError):
    def __init__(self, message: str, *, status: int = 422, kind: str = "invalid_context_request"):
        super().__init__(message)
        self.status = status
        self.kind = kind


def validate_context_request(value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ContextPolicyError("context_request must be an object")
    request = dict(value)
    if request.get("schema") != REQUEST_SCHEMA:
        raise ContextPolicyError("unsupported context request schema")
    if request.get("owner") != "analysis_plan":
        raise ContextPolicyError("the analysis plan must own context decisions")
    if not isinstance(request.get("task_class"), str) or not request["task_class"].strip():
        raise ContextPolicyError("context request requires a task_class")
    values = [request.get(key) for key in ("minimum_tokens", "preferred_tokens", "maximum_tokens")]
    if any(type(item) is not int for item in values):
        raise ContextPolicyError("context bounds must be integers")
    minimum, preferred, maximum = values
    if not 4_096 <= minimum <= preferred <= maximum <= CONTEXT_TIERS[-1]:
        raise ContextPolicyError("context bounds must satisfy 4096 <= minimum <= preferred <= maximum <= 262144")
    for key in ("completion_reserve_tokens", "growth_reserve_tokens"):
        if type(request.get(key)) is not int or request[key] < 0:
            raise ContextPolicyError(f"{key} must be a nonnegative integer")
    if type(request.get("retry_on_context_exhaustion")) is not bool:
        raise ContextPolicyError("retry_on_context_exhaustion must be boolean")
    route_policy = request.get(
        "retry_route_policy", "fresh_chat_same_model_then_loaded_alternate"
    )
    if route_policy != "fresh_chat_same_model_then_loaded_alternate":
        raise ContextPolicyError("unsupported retry_route_policy")
    request["retry_route_policy"] = route_policy
    if not isinstance(request.get("basis"), dict):
        raise ContextPolicyError("context request basis must be an object")
    return request


def _smallest_tier(required: int, ceiling: int) -> int | None:
    candidates = [tier for tier in CONTEXT_TIERS if required <= tier <= ceiling]
    if candidates:
        return candidates[0]
    return ceiling if required <= ceiling else None


def resolve_context(
    context_request: object,
    *,
    prompt_tokens: int | None = None,
    model_max_tokens: int = CONTEXT_TIERS[-1],
    policy: str = "preferred",
) -> dict[str, Any]:
    request = validate_context_request(context_request)
    if policy not in {"minimum", "preferred", "maximum"}:
        raise ContextPolicyError("policy must be minimum, preferred, or maximum")
    if type(model_max_tokens) is not int or model_max_tokens < 4_096:
        raise ContextPolicyError("model_max_tokens must be an integer of at least 4096")
    if prompt_tokens is not None and (type(prompt_tokens) is not int or prompt_tokens < 0):
        raise ContextPolicyError("prompt_tokens must be a nonnegative integer")
    ceiling = min(request["maximum_tokens"], model_max_tokens)
    measured_floor = (
        prompt_tokens + request["completion_reserve_tokens"]
        if prompt_tokens is not None else 0
    )
    required_floor = max(request["minimum_tokens"], measured_floor)
    if required_floor > ceiling:
        raise ContextPolicyError(
            f"job requires {required_floor} context tokens but its admitted ceiling is {ceiling}",
            kind="context_capacity_exhausted",
        )
    desired = max(required_floor, request[f"{policy}_tokens"])
    admitted = _smallest_tier(desired, ceiling)
    if admitted is None:
        admitted = _smallest_tier(required_floor, ceiling)
    assert admitted is not None
    return {
        "schema": ADMISSION_SCHEMA,
        "owner": request["owner"],
        "task_class": request["task_class"],
        "policy": policy,
        "prompt_tokens": prompt_tokens,
        "model_max_tokens": model_max_tokens,
        "required_floor_tokens": required_floor,
        "admitted_context_tokens": admitted,
        "completion_tokens": request["completion_reserve_tokens"],
        "satisfies_preferred": admitted >= request["preferred_tokens"],
        "plan_ceiling_tokens": request["maximum_tokens"],
    }


def retry_after_cutoff(
    context_request: object,
    *,
    admitted_context_tokens: int,
    prompt_tokens: int,
    completion_limit_tokens: int,
    reason: str,
    model_max_tokens: int = CONTEXT_TIERS[-1],
) -> dict[str, Any]:
    """Turn a cutoff into a deterministic retry or terminal outcome.

    `input_window_exceeded` is a true context failure. `finish_reason_length` may only
    mean the output cap was reached; in that case grow the completion allowance and
    grow context only when the larger answer cannot fit the current window.
    """
    request = validate_context_request(context_request)
    if reason not in {"input_window_exceeded", "finish_reason_length"}:
        raise ContextPolicyError("unsupported cutoff reason")
    for name, value in (
        ("admitted_context_tokens", admitted_context_tokens),
        ("prompt_tokens", prompt_tokens),
        ("completion_limit_tokens", completion_limit_tokens),
    ):
        if type(value) is not int or value < 0:
            raise ContextPolicyError(f"{name} must be a nonnegative integer")
    completion = max(completion_limit_tokens * 2, request["completion_reserve_tokens"])
    ceiling = min(request["maximum_tokens"], model_max_tokens)
    required = prompt_tokens + completion
    target = admitted_context_tokens
    retry_reason = "completion_budget_exhausted"
    if reason == "input_window_exceeded" or required > admitted_context_tokens:
        target = _smallest_tier(max(required, admitted_context_tokens + 1), ceiling) or 0
        retry_reason = "context_exhausted"
    retryable = bool(
        request["retry_on_context_exhaustion"]
        and target
        and required <= target
        and target <= ceiling
    )
    return {
        "schema": OUTCOME_SCHEMA,
        "outcome": "context_exhausted" if retry_reason == "context_exhausted" else "response_truncated",
        "reason": retry_reason,
        "retryable": retryable,
        "admitted_context_tokens": target if retryable else admitted_context_tokens,
        "completion_tokens": completion if retryable else completion_limit_tokens,
        "plan_ceiling_tokens": request["maximum_tokens"],
        "model_ceiling_tokens": model_max_tokens,
        "terminal_reason": None if retryable else "plan_or_model_context_ceiling_reached",
        "session_action": "new_chat" if retryable else "stop",
        "route_policy": request["retry_route_policy"],
        "minimum_route_context_tokens": target if retryable else None,
        "cold_load_authorized": False,
    }


def choose_loaded_retry_route(
    routes: object,
    *,
    minimum_context_tokens: int,
    current_route: str | None = None,
) -> dict[str, Any]:
    """Prefer a fresh chat on the same loaded route, then another loaded model."""
    if not isinstance(routes, list):
        raise ContextPolicyError("routes must be a list")
    if type(minimum_context_tokens) is not int or minimum_context_tokens < 4096:
        raise ContextPolicyError("minimum_context_tokens must be an integer of at least 4096")
    eligible = []
    for row in routes:
        if not isinstance(row, dict) or row.get("state") != "ready":
            continue
        route = row.get("route")
        capacity = row.get("context_tokens")
        if isinstance(route, str) and type(capacity) is int and capacity >= minimum_context_tokens:
            eligible.append(row)
    eligible.sort(key=lambda row: (
        row.get("route") != current_route,
        int(row["context_tokens"]),
        str(row["route"]),
    ))
    if not eligible:
        return {
            "available": False,
            "route": None,
            "requires_cold_load_decision": True,
            "minimum_context_tokens": minimum_context_tokens,
        }
    selected = eligible[0]
    return {
        "available": True,
        "route": selected["route"],
        "model": selected.get("model"),
        "context_tokens": selected["context_tokens"],
        "new_chat": True,
        "model_handoff": bool(current_route and selected["route"] != current_route),
        "requires_cold_load_decision": False,
    }
