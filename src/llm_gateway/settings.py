from __future__ import annotations

import ipaddress
import json
import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_API_KEYS_FILE = Path("/etc/llm-gateway/api_keys")
DEVICE_ROLES = frozenset({"manager", "recipient", "hybrid"})
DEVICE_CAPABILITIES = frozenset({"status"})
DEVICE_DIRECTIONS = {
    "manager": frozenset({"manage"}),
    "recipient": frozenset({"receive"}),
    "hybrid": frozenset({"manage", "receive"}),
}


def device_role_directions(role: str) -> frozenset[str]:
    """Return enabled relationship directions for a validated deployment role."""
    try:
        return DEVICE_DIRECTIONS[role]
    except KeyError as exc:
        raise RuntimeError("device role must be manager, recipient, or hybrid") from exc


def lost_device_directions(previous: str, current: str) -> frozenset[str]:
    """Directions whose grants and leases must be reconciled after a role change."""
    return device_role_directions(previous) - device_role_directions(current)


def read_api_keys(path: Path) -> tuple[str, ...]:
    """One key per line; blank lines and # comments ignored. A missing file means no keys."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return ()
    return tuple(k for k in (line.strip() for line in lines) if k and not k.startswith("#"))


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def runtime_node_urls() -> tuple[tuple[str, str], ...]:
    raw = os.getenv("GATEWAY_RUNTIME_NODES", "")
    if not raw:
        return ()
    try:
        value = json.loads(raw)
    except ValueError as exc:
        raise RuntimeError("GATEWAY_RUNTIME_NODES must be a JSON object") from exc
    if not isinstance(value, dict) or not value or any(
            not isinstance(key, str) or not isinstance(origin, str)
            for key, origin in value.items()):
        raise RuntimeError("GATEWAY_RUNTIME_NODES must map node IDs to HTTP(S) origins")
    return tuple(sorted(value.items()))


@dataclass(frozen=True)
class Settings:
    """All gateway configuration. Every value comes from the environment with an explicit default."""

    # Model ids are published as "<prefix>/<profile id>".
    model_prefix: str
    bind: str
    port: int
    # Upper bound for one `rig start remote <id>` (cold 27B load is ~2m20s).
    start_timeout_seconds: float
    # Upper bound for one upstream inference request.
    request_timeout_seconds: float
    # Bearer keys clients must send. Empty means no auth, which is only allowed on a loopback bind.
    api_keys: tuple[str, ...] = ()
    model_library_path: str = ""
    runtime_enabled: bool = False
    orchestration_url: str = ''
    orchestration_token: str = ''
    orchestration_node_id: str = ''
    runtime_node_urls: tuple[tuple[str, str], ...] = ()
    # Device roles enable relationship directions. They do not authorize a peer.
    device_role: str = "manager"
    offered_device_capabilities: tuple[str, ...] = ()

    @classmethod
    def from_env(cls) -> "Settings":
        node_id = os.getenv("ORCHESTRATION_NODE_ID", "")
        return cls(
            model_prefix=os.getenv("MODEL_PREFIX", "gpu-rig"),
            bind=os.getenv("GATEWAY_BIND", "127.0.0.1"),
            port=int(os.getenv("GATEWAY_PORT", "8080")),
            start_timeout_seconds=float(os.getenv("START_TIMEOUT_SECONDS", "900")),
            request_timeout_seconds=float(os.getenv("REQUEST_TIMEOUT_SECONDS", "900")),
            api_keys=read_api_keys(Path(os.getenv("GATEWAY_API_KEYS_FILE", str(DEFAULT_API_KEYS_FILE)))),
            model_library_path=os.getenv("GATEWAY_MODEL_LIBRARY", ""),
            runtime_enabled=os.getenv('GATEWAY_MODE', 'cloud' if not os.getenv('ORCHESTRATION_URL') else 'integrated') != 'cloud',
            orchestration_url=os.getenv('ORCHESTRATION_URL', ''),
            orchestration_token=os.getenv('ORCHESTRATION_CONTROL_TOKEN', ''),
            orchestration_node_id=node_id,
            runtime_node_urls=runtime_node_urls(),
            device_role=os.getenv("GATEWAY_DEVICE_ROLE", "manager"),
            offered_device_capabilities=tuple(filter(None, (
                item.strip() for item in
                os.getenv("GATEWAY_OFFERED_DEVICE_CAPABILITIES", "").split(",")
            ))),
        )

    def validate(self) -> None:
        if self.device_role not in DEVICE_ROLES:
            raise RuntimeError("GATEWAY_DEVICE_ROLE must be manager, recipient, or hybrid")
        capabilities = self.offered_device_capabilities
        if len(set(capabilities)) != len(capabilities) or any(
                capability not in DEVICE_CAPABILITIES for capability in capabilities):
            raise RuntimeError("GATEWAY_OFFERED_DEVICE_CAPABILITIES contains an invalid capability")
        if capabilities and self.device_role == "manager":
            raise RuntimeError("A manager cannot offer device capabilities; use hybrid or recipient")
        if self.runtime_enabled and (not self.orchestration_url or not self.orchestration_token):
            raise RuntimeError('Local models require ORCHESTRATION_URL and ORCHESTRATION_CONTROL_TOKEN')
        if self.runtime_enabled and (not self.orchestration_node_id or not self.runtime_node_urls):
            raise RuntimeError('Local models require ORCHESTRATION_NODE_ID and GATEWAY_RUNTIME_NODES')
        if self.start_timeout_seconds <= 0 or self.request_timeout_seconds <= 0:
            raise RuntimeError("timeouts must be positive")
        from .runtime_nodes import RuntimeNodeRegistry
        if self.runtime_node_urls:
            nodes = RuntimeNodeRegistry(dict(self.runtime_node_urls))
            if self.runtime_enabled and self.orchestration_node_id not in nodes.origins:
                raise RuntimeError('ORCHESTRATION_NODE_ID is absent from GATEWAY_RUNTIME_NODES')
        if not self.api_keys and not is_loopback(self.bind):
            raise RuntimeError(f"GATEWAY_BIND {self.bind} is not loopback: add keys to GATEWAY_API_KEYS_FILE first")
