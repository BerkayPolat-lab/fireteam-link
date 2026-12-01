"""One authenticated WebSocket, replayed from SQLite in committed sequence order."""

import asyncio
import contextlib
import json
from collections.abc import MutableMapping
from typing import TYPE_CHECKING, Any

from fastapi import WebSocket
from starlette.websockets import WebSocketDisconnect

from fireteam_link.api import auth
from fireteam_link.protocol.constants import PI_WS_CLOSE_REPLACED, PI_WS_CLOSE_UNAUTHORIZED

if TYPE_CHECKING:
    from fireteam_link.api.app import Runtime


async def serve_live(ws: WebSocket, runtime: "Runtime") -> None:
    config = runtime.config
    if ws.headers.get("origin") not in config.origins:
        await ws.close(code=1008)
        return
    await ws.accept()
    token = ws.cookies.get("fl_session")
    if await runtime.call(auth.session, runtime.store.db, token, runtime.clock()) is None:
        await ws.close(code=PI_WS_CLOSE_UNAUTHORIZED)
        return
    receiver: asyncio.Task[MutableMapping[str, Any]] | None = None
    try:
        subscribe = await asyncio.wait_for(ws.receive_json(), 5)
        if (
            not isinstance(subscribe, dict)
            or set(subscribe) != {"type", "after_seq"}
            or subscribe["type"] != "subscribe"
            or type(subscribe["after_seq"]) is not int
            or not 0 <= subscribe["after_seq"] <= 2**53 - 1
        ):
            await ws.close(code=1008)
            return
        previous, runtime.active = runtime.active, ws
        if previous is not None:
            with contextlib.suppress(RuntimeError, WebSocketDisconnect):
                await previous.close(code=PI_WS_CLOSE_REPLACED)
        receiver = asyncio.create_task(ws.receive())
        after = subscribe["after_seq"]
        heartbeat_at = runtime.loop.time() + config.heartbeat_s
        last_health: dict[str, Any] | None = None

        async def send(payload: dict[str, Any]) -> None:
            await asyncio.wait_for(ws.send_json(payload), 5)

        while not runtime.closing and runtime.active is ws:
            runtime.wake.clear()
            if receiver.done():
                event = receiver.result()
                if event["type"] != "websocket.disconnect":
                    await ws.close(code=1008)
                return
            if (
                await runtime.call(auth.session, runtime.store.db, token, runtime.clock(), False)
                is None
            ):
                await ws.close(code=PI_WS_CLOSE_UNAUTHORIZED)
                return
            reason, changes, newest = await runtime.call(runtime.store.changes, after)
            if reason is not None:
                await send({"type": "resync", "reason": reason})
                await ws.close(code=1000)
                return
            for change in changes:
                await send(change)
                after = change["seq"]
            health = await runtime.call(runtime.store.health, runtime.services())
            health.pop("server_time_ms")
            if health != last_health:
                await send({"type": "health", **health})
                last_health = health
            if runtime.loop.time() >= heartbeat_at:
                await runtime.call(auth.session, runtime.store.db, token, runtime.clock())
                await send({"type": "heartbeat", "seq": newest, "server_time_ms": runtime.clock()})
                heartbeat_at = runtime.loop.time() + config.heartbeat_s
            wake = asyncio.create_task(runtime.wake.wait())
            try:
                await asyncio.wait(
                    {receiver, wake},
                    timeout=min(config.poll_s, max(0, heartbeat_at - runtime.loop.time())),
                    return_when=asyncio.FIRST_COMPLETED,
                )
            finally:
                wake.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await wake
    except (WebSocketDisconnect, RuntimeError):
        pass
    except (TimeoutError, ValueError, json.JSONDecodeError):
        with contextlib.suppress(RuntimeError, WebSocketDisconnect):
            await ws.close(code=1008)
    finally:
        if runtime.active is ws:
            runtime.active = None
        if receiver is not None:
            receiver.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await receiver
