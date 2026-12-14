import subprocess
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "deploy" / "rollout_runtime_nodes.sh"


def test_rollout_script_is_valid_and_stops_both_sides_before_starting_new_contract():
    subprocess.run(["bash", "-n", str(SCRIPT)], check=True)
    text = SCRIPT.read_text()
    stop = text.index('systemctl stop "$GATEWAY_UNIT" "$ORCHESTRATION_UNIT"')
    owner = text.index('systemctl start "$ORCHESTRATION_UNIT"', stop)
    contract = text.index("control_check", owner)
    gateway = text.index('systemctl start "$GATEWAY_UNIT"', contract)
    end_to_end = text.index("gateway_check", gateway)
    assert stop < owner < contract < gateway < end_to_end
    assert "ORCHESTRATION_CONTROL_TOKEN" in text
    assert 'echo "$ORCHESTRATION_CONTROL_TOKEN"' not in text


def test_rollout_requires_explicit_node_and_origin():
    result = subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True)
    assert result.returncode == 64
    assert "--node-id" in result.stderr
