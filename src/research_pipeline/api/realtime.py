"""In-process WebSocket connection manager for real-time DMs, group chat, shares & notifications."""

from __future__ import annotations

import asyncio
from collections import defaultdict
import logging
from typing import Any

from fastapi import WebSocket

logger = logging.getLogger(__name__)


class RealtimeConnectionManager:
    """Manages per-user authenticated WebSocket connections across active browser tabs."""

    def __init__(self) -> None:
        self._connections: dict[str, set[WebSocket]] = defaultdict(set)
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    async def connect(self, user_id: str, websocket: WebSocket) -> None:
        await websocket.accept()
        self._loop = asyncio.get_running_loop()
        self._connections[user_id].add(websocket)

    def disconnect(self, user_id: str, websocket: WebSocket) -> None:
        sockets = self._connections.get(user_id)
        if not sockets:
            return
        sockets.discard(websocket)
        if not sockets:
            self._connections.pop(user_id, None)

    async def send_to_user(self, user_id: str, event: dict[str, Any]) -> None:
        sockets = list(self._connections.get(user_id) or ())
        if not sockets:
            return
        stale: list[WebSocket] = []
        for ws in sockets:
            try:
                await ws.send_json(event)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self.disconnect(user_id, ws)

    async def broadcast_to_users(self, user_ids: list[str] | set[str], event: dict[str, Any]) -> None:
        for uid in set(user_ids):
            if uid in self._connections:
                await self.send_to_user(uid, event)

    def dispatch_from_sync(self, user_ids: list[str] | set[str], event: dict[str, Any]) -> None:
        """Schedule real-time push safely when invoked from a synchronous FastAPI threadpool route."""
        loop = self._loop
        targets = [uid for uid in set(user_ids) if uid in self._connections]
        if not targets or loop is None or not loop.is_running():
            return
        try:
            asyncio.run_coroutine_threadsafe(self.broadcast_to_users(targets, event), loop)
        except Exception as exc:
            logger.debug("Realtime sync dispatch skipped: %s", exc)
