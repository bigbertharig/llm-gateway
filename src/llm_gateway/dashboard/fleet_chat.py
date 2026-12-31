"""Chat-only access through a Fleet peer with a direct authority.

Discovery carries no credentials, requests or usable inference addresses.
The publishing Gateway performs admission and inference on the original route.
"""
import asyncio
import hashlib
import json
import os
import re
import time
from urllib.parse import urlsplit

from .harness_context import local_messages

import httpx
from fastapi import APIRouter, Request

from ..orchestration_client import ManagerError
from .fleet_discovery import GATEWAY, RIG
from .fleet_links import tailscale_nodes

ID = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,126}')
DNS = re.compile(r'[a-z0-9-]+(?:\.[a-z0-9-]+)+\.ts\.net')
PREFIX = 'fleet/'


def origins(fleet):
    """Only probe locally recognized HTTPS peers. Never use TXT addresses."""
    nodes = tailscale_nodes()
    configured = {urlsplit(url).hostname for url in fleet.peers.values()}
    labels = {row.get("tailnode") or row.get("node")
              for row in fleet.discovery.inventory(GATEWAY)}
    own = os.environ.get("REMOTE_ALLOWED_HOST", "").lower()
    # A same-owner match comes from local tailscale status, not the LAN.
    owned = tailscale_nodes(same_owner=True) if labels else {}
    return sorted(host for host in nodes if host != own and DNS.fullmatch(host)
                  and (host in configured or
                       (host in owned and host.split('.')[0] in labels)))[:12]


def destination(host, node, profile, model):
    key = hashlib.sha256(json.dumps([host, node, profile, model]).encode()).hexdigest()[:24]
    return PREFIX + key + '/' + profile


class FleetChat:
    def __init__(self, fleet, transport=None):
        self.fleet = fleet
        self.transport = transport
        self.lock = asyncio.Lock()
        self.rows = {}
        self.expires = 0

    async def request(self, host, action, body=None):
        origin = 'https://' + host
        url = origin + '/mobile/api/fleet/chat/' + action
        try:
            async with httpx.AsyncClient(transport=self.transport, trust_env=False,
                                         timeout=httpx.Timeout(950 if body else 65, connect=4),
                                         follow_redirects=False) as client:
                response = (await client.get(url) if body is None else
                            await client.post(url, json=body, headers={'Origin': origin}))
                response.raise_for_status()
                data = response.json()
                if isinstance(data, dict):
                    return data
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 409:
                raise ManagerError(409, 'Rig busy or offer changed. Refresh Fleet before retrying.') from exc
        except (ValueError, httpx.HTTPError):
            pass
        raise ManagerError(503, 'Fleet chat unavailable. Check the connected Gateway and rig.')

    async def probe(self, host, rigs):
        try:
            doc = await self.request(host, 'offers')
        except ManagerError:
            return {}
        node = doc.get('node')
        if (doc.get('schema') != 'fleet-chat/1' or not isinstance(node, str)
                or node not in rigs or not ID.fullmatch(node) or not isinstance(doc.get('models'), list)):
            return {}
        rows = {}
        for item in doc['models'][:128]:
            if not isinstance(item, dict):
                continue
            pid, model = item.get('id'), item.get('model')
            if (not isinstance(pid, str) or not ID.fullmatch(pid) or
                    not isinstance(model, str) or not re.fullmatch(r'[\w.:/-]{1,160}', model)):
                continue
            key = destination(host, node, pid, model)
            rows[key] = dict(id=key, model=model, profile=pid, rig=node, host=host,
                             ready=item.get('ready') is True, streaming=False)
        return rows

    async def offers(self):
        async with self.lock:
            if self.expires <= time.monotonic():
                rigs = {r['id'] for r in self.fleet.discovery.inventory(RIG)
                        if r.get('state') == 'online' and r.get('mode') == 'controller'}
                hosts = await asyncio.to_thread(origins, self.fleet) if rigs else []
                replies = await asyncio.gather(*(self.probe(host, rigs) for host in hosts))
                self.rows = {k: v for result in replies for k, v in result.items()}
                self.expires = time.monotonic() + (20 if self.rows else 5)
            return list(self.rows.values())

    async def resolve(self, key):
        await self.offers()
        row = self.rows.get(key)
        if not row:
            raise ManagerError(409, 'This Fleet model is no longer offered. Refresh Chat.')
        return row

    async def invoke(self, key, cid, messages=None):
        row = await self.resolve(key)
        body = dict(node=row['rig'], profile=row['profile'], model=row['model'], owner=cid)
        if messages is not None:
            body['messages'] = messages
        return await self.request(row['host'], 'turn' if messages else 'prepare', body)


def publisher(manager, profiles, forward):
    router = APIRouter(prefix='/dashboard/api/fleet/chat')

    async def choices(request):
        if getattr(request.state, 'surface', None) != 'mobile' or manager is None:
            raise ManagerError(404, 'A direct authenticated rig connection is required')
        await manager.refresh()
        return {pid: spec['model'] for pid, spec in profiles.chat_offers.items()
                if pid not in profiles.shared}

    @router.get('/offers')
    async def offers(request: Request):
        offered = await choices(request)
        status = await manager.chat_availability()
        return {'schema': 'fleet-chat/1', 'node': manager.node_id,
                'models': [dict(id=k, model=v, ready=k in status['ready_profiles'])
                           for k, v in offered.items()]}

    async def execute(request, body, generate):
        from .chat import chat_context_demand, context_history
        pid, cid = body.get('profile'), body.get('owner')
        fields = {'profile', 'model', 'owner', 'node'} | ({'messages'} if generate else set())
        if (set(body) != fields or not isinstance(pid, str) or not ID.fullmatch(pid)
                or not isinstance(cid, str) or not re.fullmatch('[a-f0-9]{32}', cid)):
            raise ManagerError(400, 'Invalid Fleet chat request')
        offered = await choices(request)
        if body['node'] != manager.node_id or pid not in offered or body['model'] != offered[pid]:
            raise ManagerError(409, 'Offer changed')
        demand = None
        if generate:
            messages = body['messages']
            if (not isinstance(messages, list) or not messages or any(
                    not isinstance(m, dict) or set(m) != {'role', 'content'} or
                    m['role'] not in ('assistant', 'user') or not isinstance(m['content'], str)
                    for m in messages) or messages[-1]['role'] != 'user'):
                raise ManagerError(400, 'Expected text chat messages')
            demand = chat_context_demand({}, messages[-1]['content'], shared=False)
        prepared = await manager.prepare_chat_profile(pid, owner=cid, context_tokens=demand)
        if prepared.get('state') != 'ready':
            raise ManagerError(409, 'Rig has not admitted this model')
        cap = prepared.get('context_length')
        result = dict(state='ready', context_length=cap, gpu_ids=prepared.get('gpu_ids', []))
        if not generate:
            return result
        history = context_history(messages[:-1], cap)
        raw = json.dumps(dict(model='gpu-rig/' + pid, messages=local_messages(history + messages[-1:], model=body["model"]),
                              stream=False, max_tokens=768)).encode()
        response = await forward(request, '/v1/chat/completions', raw,
                                 prepared['runtime_route'], False, pid)
        if response.status_code != 200:
            raise ManagerError(502, 'Rig inference failed')
        try:
            message = json.loads(response.body)['choices'][0]['message']['content']
            if not isinstance(message, str) or not message.strip():
                raise ValueError
        except (KeyError, ValueError, TypeError, IndexError) as exc:
            raise ManagerError(502, 'No text answer from rig') from exc
        return dict(result, answer=message, history_sent=len(history))

    @router.post('/prepare')
    async def prepare(request: Request, body: dict):
        return await execute(request, body, False)

    @router.post('/turn')
    async def turn(request: Request, body: dict):
        return await execute(request, body, True)

    return router
