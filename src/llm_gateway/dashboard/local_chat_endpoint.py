"""Site-local text inference through an explicitly configured loopback backend."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from ..orchestration_client import ManagerError


class LocalChatEndpoint:
    provider = "local_endpoint"

    def __init__(self):
        self.url = os.getenv("GATEWAY_LOCAL_CHAT_URL", "").strip().rstrip("/")
        self.backend_model = os.getenv("GATEWAY_LOCAL_CHAT_MODEL", "").strip()
        self.label = os.getenv("GATEWAY_LOCAL_CHAT_LABEL", self.backend_model).strip()
        self.key_file = os.getenv("GATEWAY_LOCAL_CHAT_KEY_FILE", "").strip()
        self.model_id = f"local-endpoint/{self.backend_model}"
        self.lock = asyncio.Lock()
        if self.url:
            parsed = urlsplit(self.url)
            if (parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "::1")
                    or parsed.username is not None or parsed.password is not None
                    or parsed.query or parsed.fragment or not parsed.port
                    or not self.backend_model or not self.key_file):
                raise ValueError("Local Chat requires a loopback HTTP URL, a model ID, and a private key file")

    def matches(self, model):
        return bool(self.url and model == self.model_id)

    def headers(self):
        try:
            key = Path(self.key_file).read_text(encoding="ascii").strip()
        except (OSError, UnicodeError) as exc:
            raise ManagerError(503, "Local chat authentication is unavailable") from exc
        if not key:
            raise ManagerError(503, "Local chat authentication is unavailable")
        return {"Authorization": "Bearer " + key}

    async def ready(self):
        if not self.url:
            return False
        try:
            async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
                response = await client.get(self.url + "/v1/models", headers=self.headers())
                response.raise_for_status()
                return any(row.get("id") == self.backend_model for row in response.json().get("data", []))
        except (httpx.HTTPError, ManagerError, ValueError, AttributeError, TypeError):
            return False

    async def turn(self, messages):
        payload = {"model": self.backend_model, "messages": messages, "max_tokens": 128,
                   "temperature": 0.2, "stream": False}
        async with self.lock:
            try:
                async with httpx.AsyncClient(timeout=60, trust_env=False) as client:
                    response = await client.post(self.url + "/v1/chat/completions",
                                                 headers=self.headers(), json=payload)
                    response.raise_for_status()
                record = response.json()
                answer = record["choices"][0]["message"]["content"]
                if not isinstance(answer, str) or not answer.strip():
                    raise ValueError("missing answer")
                usage = record.get("usage")
                if not isinstance(usage, dict):
                    usage = {}
                return answer, usage
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 400:
                    raise ManagerError(400, "The local model rejected this turn. Try a shorter message or start a fresh chat.") from exc
                raise ManagerError(503, "The local model is unavailable") from exc
            except httpx.HTTPError as exc:
                raise ManagerError(503, "The local model is unavailable") from exc
            except (ValueError, KeyError, IndexError, TypeError) as exc:
                raise ManagerError(502, "The local model returned an invalid reply") from exc
