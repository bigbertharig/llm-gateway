"""The terminal belongs only to the Windows desktop browser."""
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from llm_gateway.dashboard.terminal import register_terminal


def test_terminal_excluded_from_network_adapters():
    from llm_gateway.lan_dashboard import _allowed
    from llm_gateway.mobile_dashboard import operation

    for path in ("/terminal", "/terminal/status", "/terminal/xterm.js", "/api/terminal"):
        for method in ("GET", "POST"):
            assert not _allowed(method, "/dashboard" + path)
            assert operation(method, "/mobile" + path) is None


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_CHAT_WORKSPACES", str(tmp_path))
    app = FastAPI()
    register_terminal(app, "valid", "testsession", "127.0.0.1:18444", "http://127.0.0.1:18444")
    with TestClient(app, client=("127.0.0.1", 5000)) as client:
        client.headers.update({"origin": "http://127.0.0.1:18444", "host": "127.0.0.1:18444",
                               "cookie": "testsession=valid"})
        yield client


@pytest.mark.parametrize("headers", [{"cookie": ""}, {"origin": "https://example.org"}, {"host": "example.org"}])
def test_reject_untrusted_browser(desktop, headers):
    with pytest.raises(WebSocketDisconnect) as exc:
        with desktop.websocket_connect("/dashboard/terminal", headers=headers):
            pytest.fail("unexpected shell access")
    assert exc.value.code == 1008


def test_reject_unknown_workspace(desktop, tmp_path):
    with desktop.websocket_connect("/dashboard/terminal") as ws:
        ws.send_json({"root": str(tmp_path.parent), "rows": 30, "cols": 80})
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_text()
        assert exc.value.code == 1008


@pytest.mark.skipif(sys.platform != "win32", reason="Windows ConPTY")
def test_desktop_shell(desktop, tmp_path):
    with desktop.websocket_connect("/dashboard/terminal") as ws:
        ws.send_json({"root": str(tmp_path), "rows": 30, "cols": 120})
        ws.send_json({"rows": 35, "cols": 132})
        ws.send_json({"input": "Set-Content -Path ./example.txt -Value (7*6); Write-Output (12345*67); exit\r"})
        output = ""
        with pytest.raises(WebSocketDisconnect) as exc:
            while True:
                output += ws.receive_text()
        assert exc.value.code == 1000
        assert "827115" in output
        assert (tmp_path / "example.txt").read_text().strip() == "42"
