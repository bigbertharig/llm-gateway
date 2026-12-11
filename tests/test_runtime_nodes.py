import pytest

from llm_gateway.runtime_nodes import RuntimeNodeError, RuntimeNodeRegistry


def test_logical_route_uses_gateway_owned_network_origin():
    nodes = RuntimeNodeRegistry({
        "big-bertha": "http://127.0.0.1",
        "apple-lab": "https://apple.lan",
    })
    route = nodes.route("apple-lab", 11434)
    assert nodes.endpoint(route, "/v1/chat/completions") == \
        "https://apple.lan:11434/v1/chat/completions"


def test_owner_cannot_supply_an_unconfigured_node_or_url():
    nodes = RuntimeNodeRegistry({"big-bertha": "http://127.0.0.1"})
    with pytest.raises(RuntimeNodeError, match="not configured"):
        nodes.endpoint({"schema": "orchestration-runtime-route/1",
                        "node_id": "attacker", "port": 11434}, "/health")
    supplied = {"schema": "orchestration-runtime-route/1",
                "node_id": "big-bertha", "port": 11434,
                "url": "http://elsewhere"}
    assert nodes.endpoint(supplied, "/health") == "http://127.0.0.1:11434/health"


@pytest.mark.parametrize("origin", ["ssh://host", "http://user:pass@host", "http://host/path",
                                    "http://host:8080"])
def test_invalid_operator_origin_fails(origin):
    with pytest.raises(RuntimeNodeError):
        RuntimeNodeRegistry({"node": origin})
