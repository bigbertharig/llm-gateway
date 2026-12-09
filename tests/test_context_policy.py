from fastapi.testclient import TestClient

from llm_gateway.app import create_app
from llm_gateway.context_policy import choose_loaded_retry_route, resolve_context, retry_after_cutoff
from llm_gateway.settings import Settings


REQUEST = {
    "schema": "analysis-context-request/1",
    "owner": "analysis_plan",
    "task_class": "claim_assessment.level2",
    "minimum_tokens": 32768,
    "preferred_tokens": 65536,
    "maximum_tokens": 131072,
    "completion_reserve_tokens": 2048,
    "growth_reserve_tokens": 8192,
    "retry_on_context_exhaustion": True,
    "retry_route_policy": "fresh_chat_same_model_then_loaded_alternate",
    "basis": {"method": "fixture"},
}


def test_plan_owned_context_is_resolved_at_preferred_tier():
    result = resolve_context(REQUEST, prompt_tokens=23000, model_max_tokens=188416)
    assert result["owner"] == "analysis_plan"
    assert result["admitted_context_tokens"] == 65536
    assert result["satisfies_preferred"] is True


def test_measured_prompt_can_raise_admission_but_not_plan_ceiling():
    result = resolve_context(REQUEST, prompt_tokens=69000, policy="minimum")
    assert result["admitted_context_tokens"] == 131072
    try:
        resolve_context(REQUEST, prompt_tokens=130000)
    except ValueError as exc:
        assert "requires" in str(exc)
    else:
        raise AssertionError("plan ceiling must be enforced")


def test_cutoff_retries_completion_first_then_context_and_stops_at_ceiling():
    output_cutoff = retry_after_cutoff(
        REQUEST,
        admitted_context_tokens=65536,
        prompt_tokens=23000,
        completion_limit_tokens=2048,
        reason="finish_reason_length",
    )
    assert output_cutoff["reason"] == "completion_budget_exhausted"
    assert output_cutoff["admitted_context_tokens"] == 65536
    assert output_cutoff["completion_tokens"] == 4096

    input_cutoff = retry_after_cutoff(
        REQUEST,
        admitted_context_tokens=65536,
        prompt_tokens=64000,
        completion_limit_tokens=2048,
        reason="input_window_exceeded",
    )
    assert input_cutoff["outcome"] == "context_exhausted"
    assert input_cutoff["admitted_context_tokens"] == 131072

    terminal = retry_after_cutoff(
        REQUEST,
        admitted_context_tokens=131072,
        prompt_tokens=130000,
        completion_limit_tokens=2048,
        reason="input_window_exceeded",
    )
    assert terminal["retryable"] is False
    assert terminal["terminal_reason"] == "plan_or_model_context_ceiling_reached"


def test_retry_uses_new_chat_then_another_loaded_model_without_authorizing_load():
    routes = [
        {"route": "qwen4", "model": "qwen4", "state": "ready", "context_tokens": 65536},
        {"route": "qwen27", "model": "qwen27", "state": "ready", "context_tokens": 131072},
    ]
    same = choose_loaded_retry_route(routes, minimum_context_tokens=32768, current_route="qwen4")
    assert same["route"] == "qwen4" and same["new_chat"] is True
    handoff = choose_loaded_retry_route(routes, minimum_context_tokens=131072, current_route="qwen4")
    assert handoff["route"] == "qwen27" and handoff["model_handoff"] is True
    missing = choose_loaded_retry_route(routes, minimum_context_tokens=196608, current_route="qwen4")
    assert missing["available"] is False
    assert missing["requires_cold_load_decision"] is True


def test_context_policy_http_surface_and_owner_validation():
    with TestClient(create_app(Settings.from_env())) as client:
        response = client.post("/v1/jobs/context/resolve", json={"context_request": REQUEST})
        assert response.status_code == 200
        assert response.json()["admitted_context_tokens"] == 65536
        invalid = {**REQUEST, "owner": "generic_tool"}
        response = client.post("/v1/jobs/context/resolve", json={"context_request": invalid})
        assert response.status_code == 422
        assert response.json()["error"]["type"] == "invalid_context_request"
