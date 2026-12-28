"""Cloud settings keep secrets private and expose curated provider models."""

from __future__ import annotations

import asyncio
import json
import os

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from llm_gateway.dashboard import chat, cloud, openrouter_api
from llm_gateway.dashboard.cloud_settings import CloudSettings
from llm_gateway.orchestration_client import ManagerError


def app_for(settings: CloudSettings) -> FastAPI:
    app = FastAPI()
    app.add_exception_handler(
        ManagerError, lambda _request, exc: JSONResponse(
            {"error": {"message": str(exc)}}, status_code=exc.status))
    app.include_router(cloud.router(settings))
    return app


def test_cloud_api_stores_keys_without_returning_them(tmp_path):
    settings = CloudSettings(tmp_path / "cloud")
    with TestClient(app_for(settings)) as client:
        saved = client.post("/dashboard/api/cloud/openrouter", json={
            "api_key": "or-secret", "models": ["qwen/qwen4-max", "google/gemini-4-neon"]})
        assert saved.status_code == 200
        body = client.get("/dashboard/api/cloud/settings").json()
    assert body["openrouter"] == {"api_key_configured": True,
                                  "models": ["qwen/qwen4-max", "google/gemini-4-neon"]}
    assert "or-secret" not in json.dumps(body)
    key_path = tmp_path / "cloud/openrouter.key"
    if os.name == "nt":
        from llm_gateway.windows_acl import require_private_acl
        require_private_acl(key_path)
    else:
        assert key_path.stat().st_mode & 0o077 == 0


def test_claude_cloud_settings_override_environment(tmp_path, monkeypatch):
    settings = CloudSettings(tmp_path / "cloud")
    settings.set_secret("claude", "stored-key")
    settings.set_claude_model("claude-stored")
    monkeypatch.setenv("CLAUDE_API_MODEL", "claude-env")
    assert settings.claude_configuration() == ("stored-key", "claude-stored")


def test_openrouter_catalog_includes_prices_and_release_year(tmp_path, monkeypatch):
    settings = CloudSettings(tmp_path / "cloud")
    settings.set_secret("openrouter", "or-secret")

    class CatalogClient:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return None
        async def get(self, url, *, headers):
            assert headers["Authorization"] == "Bearer or-secret"
            return FakeResponse({"data": [{"id": "example/model", "name": "Example",
                "context_length": 131072, "created": 1735689600,
                "pricing": {"prompt": "0.0000015", "completion": "0.000006"}}]})

    monkeypatch.setattr(cloud.httpx, "AsyncClient", lambda **kwargs: CatalogClient())
    with TestClient(app_for(settings)) as client:
        response = client.get("/dashboard/api/cloud/openrouter/models")
    assert response.status_code == 200
    assert response.json()["models"][0] == {
        "id": "example/model", "name": "Example", "context_length": 131072,
        "prompt_price_per_million": 1.5, "completion_price_per_million": 6.0,
        "release_year": 2025, "description": ""}


def test_codex_subscription_and_api_auth_are_independent(tmp_path):
    class Codex:
        def __init__(self, method=None): self.method = method
        async def account(self):
            return {"connected": self.method is not None, "auth_method": self.method}
        async def login_api_key(self, key):
            assert key == "sk-api-only"
            self.method = "apiKey"
            return await self.account()

    subscription, api = Codex("chatgpt"), Codex()
    app = FastAPI()
    app.add_exception_handler(
        ManagerError, lambda _request, exc: JSONResponse(
            {"error": {"message": str(exc)}}, status_code=exc.status))
    app.include_router(cloud.router(CloudSettings(tmp_path / "cloud"), subscription,
                                    codex_api=api))
    with TestClient(app) as client:
        saved = client.post("/dashboard/api/cloud/codex/api-key",
                            json={"api_key": "sk-api-only"})
        status = client.get("/dashboard/api/cloud/settings").json()
    assert saved.status_code == 200
    assert status["codex_subscription"]["auth_method"] == "chatgpt"
    assert status["codex_api"]["auth_method"] == "apiKey"
    assert "sk-api-only" not in json.dumps(status)


class FakeResponse:
    status_code = 200
    def __init__(self, body): self._body = body
    def json(self): return self._body


class FakeClient:
    def __init__(self, responses): self.responses = iter(responses); self.requests = []
    async def __aenter__(self): return self
    async def __aexit__(self, *args): return None
    async def post(self, url, *, json, headers):
        self.requests.append((url, json, headers))
        return FakeResponse(next(self.responses))


def test_openrouter_turn_uses_selected_model_and_tools(tmp_path, monkeypatch):
    settings = CloudSettings(tmp_path / "cloud")
    settings.set_secret("openrouter", "or-secret")
    settings.set_openrouter_models(["qwen/qwen4-max"])
    schema = {"type": "function", "function": {"name": "get_rig_status",
              "description": "Read status", "parameters": {"type": "object", "properties": {}}}}
    dispatch = {"get_rig_status": ([], {})}
    monkeypatch.setattr(openrouter_api.tool_runtime, "available", lambda *args: ([schema], dispatch))
    monkeypatch.setattr(openrouter_api.tool_runtime, "call",
                        lambda *args: {"structuredContent": {"ready": True}})
    client = FakeClient([
        {"choices": [{"message": {"content": None, "tool_calls": [{"id": "call-1",
          "type": "function", "function": {"name": "get_rig_status", "arguments": "{}"}}]}}]},
        {"choices": [{"message": {"content": "Rig is ready."}}],
         "usage": {"prompt_tokens": 10, "completion_tokens": 4}},
    ])
    monkeypatch.setattr(openrouter_api.httpx, "AsyncClient", lambda **kwargs: client)
    result = asyncio.run(openrouter_api.OpenRouterApi(settings).turn(
        "qwen/qwen4-max", [], "Status?", mode="chat", workspace=None))
    assert result["answer"] == "Rig is ready."
    assert client.requests[0][1]["model"] == "qwen/qwen4-max"
    assert client.requests[1][1]["messages"][-1]["role"] == "tool"
    assert "or-secret" not in json.dumps(result)


def test_openrouter_dashboard_conversation_uses_curated_model(tmp_path, monkeypatch):
    monkeypatch.setenv("CHAT_DATA_ROOT", str(tmp_path / "chat"))
    settings = CloudSettings(tmp_path / "cloud")
    settings.set_secret("openrouter", "or-secret")
    settings.set_openrouter_models(["qwen/qwen4-max"])

    async def answer(self, model, messages, prompt, **kwargs):
        assert model == "qwen/qwen4-max"
        return {"answer": "Hello from Qwen4", "activity": [],
                "usage": {"prompt_tokens": 8, "completion_tokens": 4}, "model": model}
    monkeypatch.setattr(chat.OpenRouterApi, "turn", answer)

    class Profiles:
        shared = {}
        @property
        def chat_offers(self):
            return self.all()
        def all(self): return {}
    class Manager: pass
    app = FastAPI()
    app.add_exception_handler(
        ManagerError, lambda _request, exc: JSONResponse(
            {"error": {"message": str(exc)}}, status_code=exc.status))
    app.include_router(chat.router(Manager(), Profiles(), None, cloud_settings=settings))
    with TestClient(app) as client:
        created = client.post("/dashboard/api/chat/conversations", json={
            "model": "openrouter/qwen/qwen4-max", "mode": "chat"})
        assert created.status_code == 201
        conversation = created.json()
        response = client.post(f"/dashboard/api/chat/conversations/{conversation['id']}/turn", json={
            "model": "openrouter/qwen/qwen4-max", "message": "Hi"})
        saved = client.get(f"/dashboard/api/chat/conversations/{conversation['id']}").json()
    assert conversation["provider"] == "openrouter"
    assert response.status_code == 200
    assert saved["messages"][-1]["content"] == "Hello from Qwen4"


@pytest.mark.parametrize("ack_only", [False, True])
def test_claude_code_subscription_conversation_persists_cli_session(tmp_path, monkeypatch, ack_only):
    import threading
    import time
    release = threading.Event()
    monkeypatch.setenv("CHAT_DATA_ROOT", str(tmp_path / "chat"))
    monkeypatch.setenv("CODEX_CHAT_RESEARCH_ROOT", str(tmp_path / "research"))

    class ClaudeCode:
        calls = []
        async def account(self): return {"connected": True, "auth_method": "claude.ai"}
        async def turn(self, session_id, prompt, *, workspace, **kwargs):
            self.calls.append((session_id, prompt, workspace, kwargs))
            if ack_only and prompt == "Hi":
                await kwargs["on_progress"]({"type": "tool", "item": {"id": "step"}})
                assert await asyncio.to_thread(release.wait, 5)
            return {"answer": "Subscription answer", "session_id": session_id or "session-1",
                    "usage": {"input_tokens": 6, "output_tokens": 2}, "model": "Claude Code"}

    class Codex:
        workspaces = [tmp_path / "registered-repo"]
        def research_workspace(self):
            return tmp_path / "research"

    class Profiles:
        shared = {}
        @property
        def chat_offers(self):
            return self.all()
        def all(self): return {}
    class Manager: pass
    bridge = ClaudeCode()
    app = FastAPI()
    app.add_exception_handler(
        ManagerError, lambda _request, exc: JSONResponse(
            {"error": {"message": str(exc)}}, status_code=exc.status))
    app.include_router(chat.router(Manager(), Profiles(), None, Codex(), claude_code=bridge))
    with TestClient(app) as client:
        created = client.post("/dashboard/api/chat/conversations", json={
            "model": "Claude Code", "mode": "chat"}).json()
        first = client.post(f"/dashboard/api/chat/conversations/{created['id']}/turn", json={
            "model": "Claude Code", "message": "Hi", "stream": ack_only, "ack_only": ack_only})
        if ack_only:
            path = f"/dashboard/api/chat/conversations/{created['id']}"
            try:
                ack = json.loads(first.text.removeprefix("data: "))
                assert ack["type"] == "accepted"
                deadline = time.monotonic() + 3
                while True:
                    live = client.get(path).json()["last_turn"]
                    assert live["id"] == ack["turn_id"] and live["state"] == "running"
                    if live["activity"]:
                        break
                    assert time.monotonic() < deadline
                    time.sleep(.02)
                assert client.post(path + "/turn", json={"model": "Claude Code", "message": "Hi"}).status_code == 409
                steer = path + "/agent/steer"
                assert client.post(steer, json={"turn_id": "stale", "message": "Ignore"}).status_code == 409
                payload = {"turn_id": ack["turn_id"], "message": "Use the revised draft"}
                assert client.post(steer, json=payload).json()["accepted"]
                assert client.get(path).json()["last_turn"]["steers"][0]["content"] == payload["message"]
                channel = bridge.calls[0][3]["turn_input"]
                assert [json.loads(line)["message"]["content"] for line in channel.waiting] == [payload["message"]]
            finally:
                release.set()
            deadline = time.monotonic() + 3
            while client.get(path).json()["last_turn"]["state"] == "running":
                assert time.monotonic() < deadline
                time.sleep(.02)
            assert [m["content"] for m in client.get(path).json()["messages"]] == [
                "Hi", payload["message"], "Subscription answer"]
            assert len(bridge.calls) == 1 and channel.closed
            assert client.post(steer, json=payload).status_code == 409
        changed = client.post(f"/dashboard/api/chat/conversations/{created['id']}/local/access",
                              json={"access": "full"})
        second = client.post(f"/dashboard/api/chat/conversations/{created['id']}/turn", json={
            "model": "Claude Code", "message": "Continue"})
        saved = client.get(f"/dashboard/api/chat/conversations/{created['id']}").json()
    assert created["provider"] == "claude_code"
    assert first.status_code == changed.status_code == second.status_code == 200
    assert bridge.calls[0][0] is None and bridge.calls[1][0] == "session-1"
    assert bridge.calls[0][3]["access"] == "local"
    assert bridge.calls[0][3]["additional_workspaces"] == Codex.workspaces
    assert bridge.calls[1][3]["access"] == "full"
    assert saved["thread_id"] == "session-1"


def test_claude_code_settings_and_images_reach_the_bridge(tmp_path, monkeypatch):
    monkeypatch.setenv("CHAT_DATA_ROOT", str(tmp_path / "chat"))
    monkeypatch.setenv("CODEX_CHAT_RESEARCH_ROOT", str(tmp_path / "research"))

    class ClaudeCode:
        async def model_catalog(self):
            from llm_gateway.dashboard.claude_code import MODELS
            return MODELS

        calls = []
        async def account(self): return {"connected": True, "auth_method": "claude.ai"}
        async def turn(self, session_id, prompt, *, workspace, **kwargs):
            self.calls.append((prompt, kwargs))
            return {"answer": "Red", "session_id": "session-1", "usage": {}, "model": "Claude Code"}

    class Codex:
        workspaces = []
        def research_workspace(self):
            return tmp_path / "research"

    class Profiles:
        shared = {}
        @property
        def chat_offers(self):
            return self.all()
        def all(self): return {}
    class Manager: pass
    bridge = ClaudeCode()
    app = FastAPI()
    app.add_exception_handler(
        ManagerError, lambda _request, exc: JSONResponse(
            {"error": {"message": str(exc)}}, status_code=exc.status))
    app.include_router(chat.router(Manager(), Profiles(), None, Codex(), claude_code=bridge))
    image = {"name": "red.png", "data_url": "data:image/png;base64,iVBORw0KGgo="}
    with TestClient(app) as client:
        models = client.get("/dashboard/api/chat/claude/models").json()["models"]
        created = client.post("/dashboard/api/chat/conversations", json={
            "model": "Claude Code", "mode": "chat"}).json()
        path = f"/dashboard/api/chat/conversations/{created['id']}"
        rejected = client.post(path + "/claude/settings", json={"model": "gpt-5", "effort": None})
        saved = client.post(path + "/claude/settings", json={"model": "sonnet", "effort": "low"})
        turn = client.post(path + "/turn", json={"model": "Claude Code", "message": "", "images": [image]})
        reset = client.post(path + "/claude/settings", json={"model": None, "effort": None})
        transcript = client.get(path).json()
    assert {item["model"] for item in models} >= {"opus", "sonnet"}
    assert rejected.status_code == 400
    assert saved.status_code == reset.status_code == 200, turn.json()
    assert turn.status_code == 200, turn.json()
    prompt, kwargs = bridge.calls[0]
    assert prompt == "Please analyze the attached file."
    assert (kwargs["model"], kwargs["effort"]) == ("sonnet", "low")
    assert kwargs["images"] == [{"name": "red.png", "type": "image/png", "data_url": image["data_url"]}]
    assert reset.json()["codex_model"] is None and reset.json()["codex_effort"] is None
    assert transcript["messages"][0]["attachments"][0]["name"] == "red.png"
