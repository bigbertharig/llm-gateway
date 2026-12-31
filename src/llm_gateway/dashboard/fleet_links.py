"""Verify configured and LAN-discovered Gateway dashboard routes."""
import asyncio
from ipaddress import IPv4Address, IPv4Network
import json
import os
import re
import socket
import subprocess
from urllib.parse import urlsplit

import httpx
import ifaddr


def local_networks():
    return [IPv4Network((ip.ip, ip.network_prefix), strict=False)
            for adapter in ifaddr.get_adapters() for ip in adapter.ips if ip.is_IPv4]


def lan_address(value, networks):
    try:
        ip = IPv4Address(value)
    except ValueError:
        return None
    if not any(ip in IPv4Network(block) for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        return None
    if any(ip in net and ip not in (net.network_address, net.broadcast_address) for net in networks):
        return str(ip)


def tailscale_nodes(*, same_owner=False):
    try:
        result = subprocess.run(
            ["tailscale", "status", "--json"], capture_output=True, timeout=1.5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=True)
        status = json.loads(result.stdout)
        if status.get("BackendState") != "Running":
            return {}
        nodes = [status.get("Self") or {}, *(status.get("Peer") or {}).values()]
        if same_owner:
            uid = (status.get("Self") or {}).get("UserID")
            nodes = [n for n in nodes if uid and n.get("UserID") == uid and not n.get("Tags")]
        return {node["DNSName"].rstrip(".").lower(): ip for node in nodes
                if node.get("Online") and node.get("DNSName")
                for ip in node.get("TailscaleIPs") or [] if ":" not in ip}
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}


async def responding(client, url):
    try:
        timeout = httpx.Timeout(3, connect=1 if url.startswith("http://") else 3)
        async with client.stream("GET", url, timeout=timeout, headers={"Accept-Encoding": "identity"}) as response:
            if response.status_code != 200:
                return False
            data = bytearray()
            async for chunk in response.aiter_bytes():
                data.extend(chunk)
                if b"fleet-gateways" in data:
                    return True
                if len(data) >= 65536:
                    break
    except httpx.HTTPError:
        pass
    return False


HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


async def discovered_lan(node):
    if not HOST_LABEL.fullmatch(node):
        return None
    try:
        return await asyncio.wait_for(asyncio.to_thread(socket.gethostbyname, node + ".local"), 2)
    except (OSError, asyncio.TimeoutError):
        return None


async def live_links(peers, lan, discovered=None):
    discovered = discovered or {}
    urls = dict(peers)
    host = os.getenv("MOBILE_TAILSCALE_HOST", "").strip().lower().rstrip(".")
    if host.endswith(".ts.net") and all(c.isalnum() or c in ".-" for c in host):
        urls[None] = f"https://{host}/mobile/"
    tails = {name: url for name, url in urls.items()
             if urlsplit(url).hostname.rstrip(".").endswith(".ts.net")}
    if not tails and not lan and not discovered:
        return {}
    try:
        networks = await asyncio.to_thread(local_networks) if lan or discovered else []
    except OSError:
        networks = []
    nodes = await asyncio.to_thread(tailscale_nodes) if tails or discovered else {}
    links = {name: [] for name in set(tails) | set(lan) | set(discovered)}
    async with httpx.AsyncClient(trust_env=False, timeout=3, follow_redirects=False) as client:
        async def check(name, kind, ip, url):
            try:
                if await asyncio.wait_for(responding(client, url), 3):
                    links[name].append(dict(kind=kind, ip=ip, url=url))
            except asyncio.TimeoutError:
                pass

        checks = []
        async def check_lan(name, node):
            value = await discovered_lan(node)
            if value and lan_address(value, networks):
                await check(name, "LAN", value, f"http://{value}:18444/dashboard/rig")

        # TXT records are hints. Use only the local Tailscale client's online
        # inventory and fixed dashboard paths, never a URL supplied over mDNS.
        for name, peer in list(discovered.items())[:32]:
            checks.append(check_lan(name, peer["node"]))
            label = peer.get("tailnode") or peer["node"]
            matches = [dns for dns in nodes if dns.endswith(".ts.net") and dns != host
                       and dns.split(".", 1)[0] == label]
            if HOST_LABEL.fullmatch(label) and len(matches) == 1:
                tails[name] = f"https://{matches[0]}/mobile/"
        for name, value in lan.items():
            ip = lan_address(value, networks)
            if ip:
                checks.append(check(name, "LAN", ip, f"http://{ip}:18444/dashboard/rig"))
        for name, url in tails.items():
            ip = nodes.get(urlsplit(url).hostname.rstrip("."))
            if ip:
                checks.append(check(name, "Tailscale", ip, url))
        await asyncio.gather(*checks)
    for group in links.values():
        group.sort(key=lambda item: item["kind"])
    return links
