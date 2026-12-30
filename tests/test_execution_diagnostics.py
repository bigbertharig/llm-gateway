import asyncio
import json
from pathlib import Path
import shutil
import subprocess
from unittest.mock import AsyncMock

import pytest

from llm_gateway.dashboard.codex_bridge import CodexBridge


def completed(**fields):
    return {"method": "item/completed", "params": {"item": {
        "type": "commandExecution", "id": "op", **fields}}}


@pytest.mark.parametrize(("fields", "expected"), [
    ({"error": {"message": "CreateProcess rejected: blocked by policy"}}, "Execution policy"),
    ({"status": None, "error": "Automatic approval review rejected the command"}, "Automatic approval"),
    ({"aggregatedOutput": "[WinError 5] Access is denied"}, "Permission error"),
    ({"aggregatedOutput": "Permission denied (publickey,password)."}, "SSH authentication"),
    ({"status": "declined"}, "Codex reported"),
    ({"status": "rejected"}, "Request rejected"),
])
def test_diagnostics_expose_only_fixed_categories(fields, expected):
    bridge = CodexBridge()
    item = {"status": "failed", "command": "test api_key=fake-secret", **fields}
    bridge.recent["thread"] = [completed(**item)]
    public = bridge.status("thread")["events"][0]["item"]
    assert public["diagnostic"].startswith(expected)
    assert not {"error", "aggregatedOutput"} & public.keys()
    assert "fake-secret" not in json.dumps(public)


def test_decline_uses_only_the_matching_gateway_decision():
    bridge = CodexBridge()
    bridge._write = AsyncMock()
    bridge.approvals["5"] = {"thread_id": "a", "params": {"itemId": "op"}}
    asyncio.run(bridge.decide("a", "5", "decline"))
    for thread in ("a", "b"):
        bridge.recent[thread] = [completed(type="fileChange", status="declined")]
    assert bridge.status("a")["events"][0]["item"]["diagnostic"] == "Approval declined in Gateway"
    assert "Gateway" not in bridge.status("b")["events"][0]["item"]["diagnostic"]


def test_command_output_does_not_override_success_or_disclose_raw_errors():
    bridge = CodexBridge()
    bridge.recent["t"] = [completed(exitCode=0, aggregatedOutput="blocked by policy"),
                          completed(exitCode=7, aggregatedOutput="private text")]
    good, bad = [e["item"] for e in bridge.status("t")["events"]]
    assert "diagnostic" not in good and good.get("status") != "failed"
    assert bad == {"type": "commandExecution", "id": "op", "status": "failed", "exitCode": 7}


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node")
def test_timeline_and_saved_activity_labels():
    js = (Path(__file__).parents[1] / "src/llm_gateway/dashboard/static/dashboard-chat.js").read_text("utf-8")
    functions = js[js.index("function activityOutcome("):js.index("function renderCodexTurnTimeline(")]
    subprocess.run(["node", "-e", functions + """
const assert = require('node:assert/strict');
const event = {method:'item/completed',item:{type:'commandExecution',command:'check',exitCode:9}};
assert.equal(activityOutcome(event), 'Failed (exit 9)');
assert.match(codexActivityLine(event), /^Failed .*check/);
event.item.diagnostic = 'Permission error reported by the tool';
assert.match(codexActivityLine(event), /^Permission error/);
assert.equal(activityOutcome({method:'item/started'}), 'Working');
assert.equal(activityOutcome({method:'item/completed',item:{exitCode:0}}), 'Done');
"""], check=True)
