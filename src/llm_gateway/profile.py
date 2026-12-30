"""Opt-in per-installation launcher. Existing service entry points are unchanged."""
import argparse
import getpass
import os
import re
import secrets
import socket
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

from .device_identity import DeviceIdentityDirectory
from .settings import DEVICE_CAPABILITIES, DEVICE_ROLES, Settings

TEMPLATE = """# Relative paths start in this file's directory. Store secrets separately.
mode = "cloud"
desktop_terminal = true
gateway_port = 18080
data_dir = "desktop-data"
api_keys_file = "desktop.keys"
mobile_proxy_token_file = "mobile-proxy.key"

[device]
role = "manager"
offered_capabilities = []
identity_file = "device-identity.json"
gateway_instance_id = ""
manager_url = ""
credential_file = "recipient.credential"

[mobile]
enabled = false
port = 18844
tailscale_host = ""
tailscale_user = ""
permissions = ["observe", "create", "continue", "interrupt", "approve", "workspace-read", "workspace-write", "transfer-read", "transfer-write", "transfer-delete", "conversation-delete", "settings", "agent-command", "model-control", "rig-control", "device-connect"]
"""
GRANTS = {"observe", "create", "continue", "interrupt", "approve",
          "workspace-read", "workspace-write", "transfer-read", "transfer-write",
          "transfer-delete", "conversation-delete", "settings", "agent-command",
          "model-control", "rig-control", "device-connect"}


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
    cfg.setdefault("desktop_terminal", defaults["desktop_terminal"])
    if type(cfg["desktop_terminal"]) is not bool:
        raise ValueError("Expected a boolean desktop_terminal")
    # Existing independent Gateways retain their manager-only behavior.
    cfg.setdefault("device", defaults["device"].copy())
    mobile = cfg.get("mobile")
    device = cfg.get("device")
    if isinstance(device, dict):
        for key, value in defaults["device"].items():
            device.setdefault(key, value)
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
    for field in ("identity_file", "credential_file"):
        value = device[field]
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Expected a path for device." + field)
        device[field] = (path.parent / Path(value).expanduser()).resolve()
    instance_id = device["gateway_instance_id"]
    if not isinstance(instance_id, str) or (instance_id and not re.fullmatch(
            r"gateway_[0-9a-f]{32}", instance_id)):
        raise ValueError("Invalid device.gateway_instance_id")
    manager_url = device["manager_url"]
    if not isinstance(manager_url, str):
        raise ValueError("Expected a string for device.manager_url")
    if manager_url:
        parsed = urlsplit(manager_url)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                or parsed.password is not None or parsed.query or parsed.fragment
                or parsed.path.rstrip("/") not in ("/mobile/api", "/v1")):
            raise ValueError("Device manager URL must be an HTTPS /mobile/api or /v1 endpoint")
        device["manager_url"] = manager_url.rstrip("/")
    if device["role"] in ("recipient", "hybrid"):
        if not instance_id or not manager_url:
            raise ValueError("Recipient and hybrid roles require a device identity and manager URL")
        try:
            DeviceIdentityDirectory(device["identity_file"]).claim(instance_id)
        except (OSError, ValueError) as exc:
            raise ValueError("Cannot load the configured recipient identity") from exc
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
        GATEWAY_RECIPIENT_DB=(str(root / "device" / "recipients.sqlite3")
                              if surface == "manager" and device["role"] in ("manager", "hybrid")
                              else ""),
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
    parser.add_argument("--pairing-id")
    args = parser.parse_args(argv)
    path = args.config.expanduser().absolute()
    try:
        if args.action == "init":
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            key_path = path.parent / "desktop.keys"
            mobile_key_path = path.parent / "mobile-proxy.key"
            identity_path = path.parent / "device-identity.json"
            created = []
            try:
                for target in (path, key_path, mobile_key_path, identity_path):
                    if target.exists():
                        raise FileExistsError(target)
                identity, gateway_id = DeviceIdentityDirectory.create(
                    identity_path, machine_label=socket.gethostname(), gateway_label="Gateway")
                created.extend((identity_path, identity_path.with_name(identity_path.name + ".lock")))
                rendered = TEMPLATE.replace(
                    'gateway_instance_id = ""', f'gateway_instance_id = "{gateway_id}"', 1)
                for target, value in (
                        (path, rendered),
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
        if args.pairing_id and args.action != "recipient":
            raise ValueError("--pairing-id is valid only for the recipient action")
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
        from .recipient_service import RecipientConfig, run
        import asyncio
        device = cfg["device"]
        secret = None
        if not device["credential_file"].exists():
            if not args.pairing_id:
                parser.error("The first recipient start requires --pairing-id")
            secret = getpass.getpass("One-time pairing secret: ")
        asyncio.run(run(settings, RecipientConfig(
            identity_file=device["identity_file"],
            gateway_instance_id=device["gateway_instance_id"],
            manager_url=device["manager_url"],
            credential_file=device["credential_file"]),
            pairing_id=args.pairing_id, pairing_secret=secret))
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
