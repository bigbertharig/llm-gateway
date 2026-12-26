"""Opt-in per-installation launcher. Existing service entry points are unchanged."""
import argparse
import os
import re
import secrets
import tomllib
from pathlib import Path

from .settings import DEVICE_CAPABILITIES, DEVICE_ROLES, Settings

TEMPLATE = """# Relative paths start in this file's directory. Store secrets separately.
mode = "cloud"
gateway_port = 18080
data_dir = "desktop-data"
api_keys_file = "desktop.keys"
mobile_proxy_token_file = "mobile-proxy.key"

[device]
role = "manager"
offered_capabilities = []

[mobile]
enabled = false
port = 18844
tailscale_host = ""
tailscale_user = ""
permissions = ["observe", "create", "continue", "interrupt", "approve", "workspace-read", "workspace-write", "transfer-read", "transfer-write", "transfer-delete", "conversation-delete", "settings", "agent-command", "model-control", "rig-control"]
"""
GRANTS = {"observe", "create", "continue", "interrupt", "approve",
          "workspace-read", "workspace-write", "transfer-read", "transfer-write",
          "transfer-delete", "conversation-delete", "settings", "agent-command",
          "model-control", "rig-control"}


def default_path():
    if os.getenv("GATEWAY_PROFILE"):
        return Path(os.environ["GATEWAY_PROFILE"]).expanduser()
    base = "LOCALAPPDATA" if os.name == "nt" else "XDG_CONFIG_HOME"
    return Path(os.getenv(base) or Path.home() / ".config") / "llm-gateway" / "desktop.toml"


def load_profile(path):
    with path.open("rb") as stream:
        cfg = tomllib.load(stream)
    # Profiles created before the private token file was added remain readable.
    cfg.setdefault("mobile_proxy_token_file", "mobile-proxy.key")
    defaults = tomllib.loads(TEMPLATE)
    # Existing independent Gateways retain their manager-only behavior.
    cfg.setdefault("device", defaults["device"].copy())
    mobile = cfg.get("mobile")
    device = cfg.get("device")
    if (cfg.keys() != defaults.keys() or not isinstance(mobile, dict)
            or mobile.keys() != defaults["mobile"].keys()
            or not isinstance(device, dict) or device.keys() != defaults["device"].keys()):
        raise ValueError("Missing or unknown profile fields. Compare with init template.")
    ports = cfg["gateway_port"], mobile["port"]
    if any(type(p) is not int or not 1 <= p <= 65535 for p in ports) or ports[0] == ports[1]:
        raise ValueError("Choose distinct ports from 1 through 65535")
    if cfg["mode"] not in ("cloud", "integrated") or type(mobile["enabled"]) is not bool:
        raise ValueError("Expected cloud or integrated mode and boolean mobile.enabled")
    capabilities = device["offered_capabilities"]
    if not isinstance(device["role"], str) or device["role"] not in DEVICE_ROLES:
        raise ValueError("Device role must be manager, recipient, or hybrid")
    if (not isinstance(capabilities, list)
            or any(not isinstance(value, str) or value not in DEVICE_CAPABILITIES
                   for value in capabilities)
            or len(set(capabilities)) != len(capabilities)):
        raise ValueError("Invalid offered device capabilities")
    if capabilities and device["role"] == "manager":
        raise ValueError("A manager cannot offer device capabilities; use hybrid or recipient")
    for field in ("data_dir", "api_keys_file", "mobile_proxy_token_file"):
        value = cfg[field]
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Expected a path for " + field)
        cfg[field] = (path.parent / Path(value).expanduser()).resolve()
    grants = mobile["permissions"]
    if not isinstance(grants, list) or not grants or any(
            not isinstance(g, str) or g not in GRANTS for g in grants):
        raise ValueError("Invalid mobile permissions")
    host, user = mobile["tailscale_host"], mobile["tailscale_user"]
    if not isinstance(host, str) or not isinstance(user, str):
        raise ValueError("Expected strings for mobile host and login")
    if mobile["enabled"] or host or user:
        if (len(host) > 253 or "." not in host or any(
                not re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", part)
                for part in host.split(".")) or not re.fullmatch(r"[!-~]+", user)):
            raise ValueError("Set the exact mobile DNS name and Tailscale login")
    return cfg


def configure(cfg, *, surface="manager"):
    if surface not in ("manager", "recipient"):
        raise ValueError("Unknown Gateway process surface")
    m = cfg["mobile"]
    device = cfg["device"]
    root = cfg["data_dir"]
    mode = "cloud" if surface == "recipient" else cfg["mode"]
    if mode == "cloud":
        for key in ("ORCHESTRATION_URL", "ORCHESTRATION_CONTROL_TOKEN",
                    "ORCHESTRATION_NODE_ID", "GATEWAY_RUNTIME_NODES"):
            os.environ.pop(key, None)
    os.environ.update(
        GATEWAY_MODE=mode, GATEWAY_BIND="127.0.0.1",
        GATEWAY_PORT=str(cfg["gateway_port"]), GATEWAY_API_KEYS_FILE=str(cfg["api_keys_file"]),
        CHAT_DATA_ROOT=str(root / "chat"), CLOUD_SETTINGS_ROOT=str(root / "cloud"),
        DASHBOARD_TRANSFER_ROOT=str(root / ("transfers/inbox" if os.name == "nt" else "transfers")), GATEWAY_FLEET_DB="",
        GATEWAY_RESTART_ENABLED="0", MOBILE_GATEWAY_PORT=str(cfg["gateway_port"]),
        GATEWAY_DEVICE_ROLE=device["role"],
        GATEWAY_OFFERED_DEVICE_CAPABILITIES=",".join(device["offered_capabilities"]),
        MOBILE_TAILSCALE_HOST=m["tailscale_host"], MOBILE_TAILSCALE_USER=m["tailscale_user"],
        MOBILE_PERMISSIONS=",".join(m["permissions"]),
        REMOTE_GATEWAY_PORT=str(cfg["gateway_port"]),
        REMOTE_ALLOWED_HOST=m["tailscale_host"], REMOTE_ALLOWED_USER=m["tailscale_user"],
        REMOTE_IDENTITY_HEADER="Tailscale-User-Login",
        REMOTE_PERMISSIONS=",".join(m["permissions"]),
        MOBILE_TOOL_SERVERS=("github_public,google_workspace,local_agents,local_control,"
                             "private_control,rig_info,rig_search,workspace_git,workspace_read"),
        REMOTE_TOOL_SERVERS=("github_public,google_workspace,local_agents,local_control,"
                             "private_control,rig_info,rig_search,workspace_git,workspace_read"),
    )
    mobile_active = surface == "manager" and m["enabled"]
    if not mobile_active:
        os.environ.pop("MOBILE_PROXY_TOKEN", None)
        os.environ.pop("REMOTE_PROXY_TOKEN", None)
    else:
        try:
            token = cfg["mobile_proxy_token_file"].read_text(encoding="ascii").strip()
            os.environ["MOBILE_PROXY_TOKEN"] = token
            os.environ["REMOTE_PROXY_TOKEN"] = token
        except OSError as exc:
            raise ValueError("Cannot read mobile_proxy_token_file") from exc
    if mobile_active and not re.fullmatch(r"[!-~]{32,}", os.getenv("REMOTE_PROXY_TOKEN", "")):
        raise ValueError("Provide a random mobile proxy token of at least 32 ASCII characters")
    settings = Settings.from_env()
    settings.validate()
    if surface == "manager" and (not settings.api_keys or any(
            not re.fullmatch(r"[!-~]{32,}", k) for k in settings.api_keys)):
        raise ValueError("Provide a private API key file with random keys of at least 32 ASCII characters")
    if surface == "manager" and os.getenv("REMOTE_PROXY_TOKEN") in settings.api_keys:
        raise ValueError("Use distinct API and mobile credentials")
    return settings


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["init", "check", "dashboard", "mobile", "recipient"])
    parser.add_argument("--config", type=Path, default=default_path())
    args = parser.parse_args(argv)
    path = args.config.expanduser().absolute()
    try:
        if args.action == "init":
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            key_path = path.parent / "desktop.keys"
            mobile_key_path = path.parent / "mobile-proxy.key"
            created = []
            try:
                for target, value in (
                        (path, TEMPLATE),
                        (key_path, secrets.token_urlsafe(36) + "\n"),
                        (mobile_key_path, secrets.token_urlsafe(36) + "\n")):
                    with target.open("x", encoding="utf-8") as stream:
                        stream.write(value)
                    created.append(target)
                    target.chmod(0o600)
            except Exception:
                for target in created:
                    target.unlink(missing_ok=True)
                raise
            print(f"profile: {path}\nbackend key: {key_path}\nmobile proxy key: {mobile_key_path}")
            return
        cfg = load_profile(path)
        m = cfg["mobile"]
        role = cfg["device"]["role"]
        if args.action in ("dashboard", "mobile") and role not in ("manager", "hybrid"):
            raise ValueError(f"The {role} role does not provide the manager dashboard")
        if args.action == "recipient" and role not in ("recipient", "hybrid"):
            raise ValueError(f"The {role} role does not provide the recipient service")
        if args.action == "mobile" and not m["enabled"]:
            raise ValueError("Mobile is disabled in this profile")
        surface = "recipient" if args.action == "recipient" or (
            args.action == "check" and role == "recipient") else "manager"
        settings = configure(cfg, surface=surface)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    if args.action == "check":
        mobile = m["port"] if m["enabled"] else "disabled"
        offers = ",".join(settings.offered_device_capabilities) or "none"
        print(f"{path} | {cfg['mode']} | {settings.device_role} offers {offers} | "
              f"loopback {settings.port} | mobile {mobile}")
        return
    if args.action == "recipient":
        from .recipient_service import run
        import asyncio
        asyncio.run(run(settings))
        return
    import uvicorn
    if args.action == "mobile":
        from .mobile_dashboard import create_app
        app, port = create_app(gateway_key=settings.api_keys[0]), m["port"]
    else:
        from .app import create_app
        app, port = create_app(settings), settings.port
    uvicorn.run(app, host="127.0.0.1", port=port, proxy_headers=False, timeout_graceful_shutdown=10)


if __name__ == "__main__":
    main()
