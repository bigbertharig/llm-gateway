"""Trusted Gateway routing for machine-local runtime receipts."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

NODE_SCHEMA = "orchestration-node/1"
ROUTE_SCHEMA = "orchestration-runtime-route/1"
_NODE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")


class RuntimeNodeError(ValueError):
    pass


def validate_node_descriptor(value: object) -> dict:
    if not isinstance(value, dict) or value.get("schema") != NODE_SCHEMA:
        raise RuntimeNodeError("Orchestration node descriptor version mismatch")
    node_id = value.get("node_id")
    if not isinstance(node_id, str) or not _NODE_ID.fullmatch(node_id):
        raise RuntimeNodeError("Orchestration node identity is invalid")
    if value.get("scope") != "one-machine" or value.get("runtime_route_schema") != ROUTE_SCHEMA:
        raise RuntimeNodeError("Orchestration node capabilities are invalid")
    return dict(value)


def validate_runtime_route(value: object, expected_node_id: str | None = None) -> dict:
    if not isinstance(value, dict) or value.get("schema") != ROUTE_SCHEMA:
        raise RuntimeNodeError("Runtime route version mismatch")
    node_id, port = value.get("node_id"), value.get("port")
    if not isinstance(node_id, str) or not _NODE_ID.fullmatch(node_id):
        raise RuntimeNodeError("Runtime route node identity is invalid")
    if expected_node_id is not None and node_id != expected_node_id:
        raise RuntimeNodeError("Runtime route node differs from its Orchestration authority")
    if type(port) is not int or not 1 <= port <= 65535:
        raise RuntimeNodeError("Runtime route port is invalid")
    return {"schema": ROUTE_SCHEMA, "node_id": node_id, "port": port}


class RuntimeNodeRegistry:
    """Map owner-issued logical routes onto operator-configured network origins."""

    def __init__(self, origins: dict[str, str]):
        if not isinstance(origins, dict) or not origins:
            raise RuntimeNodeError("At least one runtime node origin is required")
        self.origins = {}
        for node_id, origin in origins.items():
            if not isinstance(node_id, str) or not _NODE_ID.fullmatch(node_id):
                raise RuntimeNodeError(f"Invalid runtime node identity: {node_id!r}")
            parsed = urlsplit(origin)
            if (parsed.scheme not in ("http", "https") or not parsed.netloc or
                    parsed.username or parsed.password or parsed.query or parsed.fragment or
                    parsed.port is not None or parsed.path not in ("", "/")):
                raise RuntimeNodeError(f"Runtime node {node_id} needs an explicit HTTP(S) origin")
            self.origins[node_id] = origin.rstrip("/")

    def route(self, node_id: str, port: int) -> dict:
        route = {"schema": ROUTE_SCHEMA, "node_id": node_id, "port": port}
        self.endpoint(route, "/")
        return route

    def endpoint(self, route: object, path: str) -> str:
        route = validate_runtime_route(route)
        node_id, port = route["node_id"], route["port"]
        if node_id not in self.origins:
            raise RuntimeNodeError(f"Runtime node is not configured: {node_id!r}")
        if not isinstance(path, str) or not path.startswith("/") or path.startswith("//"):
            raise RuntimeNodeError("Runtime path is invalid")
        parsed = urlsplit(self.origins[node_id])
        host = f"[{parsed.hostname}]" if ":" in (parsed.hostname or "") else parsed.hostname
        return f"{parsed.scheme}://{host}:{port}{path}"
