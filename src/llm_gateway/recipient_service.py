"""Lightweight recipient process with no inbound listener.

The connection loop is added by the recipient protocol milestone. Keeping this
process separate proves that recipient-only installations do not start the
operator dashboard, model routes, or an HTTP server.
"""
from __future__ import annotations

import asyncio
import signal

from .settings import Settings, device_role_directions


async def run(settings: Settings, *, stop_event: asyncio.Event | None = None) -> None:
    if "receive" not in device_role_directions(settings.device_role):
        raise RuntimeError("recipient service requires the recipient or hybrid role")
    stop = stop_event or asyncio.Event()
    if stop_event is None:
        loop = asyncio.get_running_loop()
        for name in ("SIGINT", "SIGTERM"):
            signum = getattr(signal, name, None)
            if signum is None:
                continue
            try:
                loop.add_signal_handler(signum, stop.set)
            except (NotImplementedError, RuntimeError):
                pass
    await stop.wait()
