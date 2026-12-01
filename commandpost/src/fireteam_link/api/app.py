"""FastAPI service for the civilian IoT demonstration (decisions 0013 to 0020)."""

import asyncio
import contextlib
import functools
import json
import logging
import secrets
from collections.abc import AsyncIterator, Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from typing import Annotated, Any, ParamSpec, TypeVar

from fastapi import FastAPI, Header, Query, Request, Response, WebSocket
from fastapi import Path as ApiPath
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException
from starlette.websockets import WebSocketDisconnect

from fireteam_link.api import auth
from fireteam_link.api.auth import Credential, LoginThrottle
from fireteam_link.api.core import ApiStore, NotFound
from fireteam_link.api.models import GeofenceIn, LoginIn, MessageIn
from fireteam_link.bus import Bus, Message
from fireteam_link.bus.mqtt import MqttBus, MqttSettings
from fireteam_link.bus.topics import (
    NOTIFY_COMMIT,
    NOTIFY_GEOFENCES,
    RPC_OUTBOX_SUBMIT,
    RPC_REPLY_API,
    SVC_ONLINE,
)
from fireteam_link.protocol.constants import (
    PI_API_CHANGE_POLL_MS,
    PI_RPC_TIMEOUT_MS,
    PI_WS_HEARTBEAT_MS,
)
from fireteam_link.storage import connect, now_ms

log = logging.getLogger(__name__)
P = ParamSpec("P")
T = TypeVar("T")
CSP = (
    "default-src 'self'; connect-src 'self'; img-src 'self' data: blob:; "
    "worker-src 'self' blob:; style-src 'self'; script-src 'self'; frame-ancestors 'none'"
)


@dataclass(frozen=True)
class ApiConfig:
    db: Path
    credential: Credential
    origins: tuple[str, ...] = ("http://fireteam.lan",)
    mqtt: MqttSettings = field(default_factory=MqttSettings)
    tiles: Path = Path("/var/lib/fireteam-link/tiles")
    poll_s: float = PI_API_CHANGE_POLL_MS / 1000
    heartbeat_s: float = PI_WS_HEARTBEAT_MS / 1000
    rpc_timeout_s: float = PI_RPC_TIMEOUT_MS / 1000
    dashboard: Path | None = None

    def __post_init__(self) -> None:
        from urllib.parse import urlsplit

        if min(self.poll_s, self.heartbeat_s, self.rpc_timeout_s) <= 0:
            raise ValueError("service intervals must be positive")
        if not self.origins:
            raise ValueError("at least one explicit operator origin is required")
        for origin in self.origins:
            parsed = urlsplit(origin)
            if (
                parsed.scheme not in ("http", "https")
                or not parsed.hostname
                or parsed.path
                or parsed.query
                or parsed.fragment
                or parsed.username
                or parsed.password
                or origin.endswith("/")
            ):
                raise ValueError(
                    "origins must be complete HTTP origins without paths or credentials"
                )


def problem(status: int, detail: str, *, headers: Mapping[str, str] | None = None) -> JSONResponse:
    from http import HTTPStatus

    return JSONResponse(
        {
            "type": "about:blank",
            "title": HTTPStatus(status).phrase,
            "status": status,
            "detail": detail,
        },
        status_code=status,
        media_type="application/problem+json",
        headers=headers,
    )


class Runtime:
    def __init__(self, config: ApiConfig, bus: Bus | None, clock: Callable[[], int]) -> None:
        self.config, self.clock = config, clock
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="api-db")
        self.loop = asyncio.get_running_loop()
        self.bus: Bus = bus or MqttBus("api", config.mqtt, self.loop)
        self.wake = asyncio.Event()
        self.pending: dict[bytes, tuple[str, asyncio.Future[dict[str, Any]]]] = {}
        self.presence = {s: s == "api" for s in ("ingest", "state", "outbox", "api")}
        self.throttle = LoginThrottle()
        self.login_lock = asyncio.Lock()
        self.active: WebSocket | None = None
        self.store: ApiStore
        self.closing = False

    async def call(self, fn: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
        return await self.loop.run_in_executor(self.worker, functools.partial(fn, *args, **kwargs))

    async def start(self) -> None:
        try:
            self.store = await self.call(
                lambda: ApiStore(connect(self.config.db, "api"), self.clock)
            )
            self.bus.subscribe(NOTIFY_COMMIT, self.dispatch(lambda _m: self.wake.set()))
            self.bus.subscribe(RPC_REPLY_API, self.dispatch(self.reply))
            self.bus.subscribe(SVC_ONLINE, self.dispatch(self.online))
            if isinstance(self.bus, MqttBus):
                self.bus.start()
        except BaseException:
            if hasattr(self, "store"):
                await self.call(self.store.db.close)
            self.worker.shutdown()
            raise

    def dispatch(self, fn: Callable[[Message], None]) -> Callable[[Message], None]:
        def handler(message: Message) -> None:
            if not self.closing:
                self.loop.call_soon_threadsafe(fn, message)

        return handler

    async def close(self) -> None:
        self.closing = True
        if self.active is not None:
            with contextlib.suppress(RuntimeError, WebSocketDisconnect):
                await self.active.close(code=1001)
        if isinstance(self.bus, MqttBus):
            await asyncio.to_thread(self.bus.stop)
        for _, future in self.pending.values():
            future.cancel()
        await self.call(self.store.db.close)
        self.worker.shutdown()

    def online(self, message: Message) -> None:
        p = message.payload
        service = p.get("service")
        if (
            isinstance(service, str)
            and service in self.presence
            and p.get("schema") == SVC_ONLINE.schema
            and type(p.get("online")) is bool
            and message.topic == SVC_ONLINE.topic(service=service)
        ):
            self.presence[service] = p["online"]
            self.wake.set()

    def services(self) -> dict[str, bool]:
        if (
            isinstance(self.bus, MqttBus)
            and self.bus.connected is not None
            and not self.bus.connected.is_set()
        ):
            return {s: s == "api" for s in self.presence}
        return dict(self.presence)

    def reply(self, message: Message) -> None:
        if self.closing or message.correlation not in self.pending:
            return
        ref, future = self.pending[message.correlation]
        p = message.payload
        if (
            not future.done()
            and p.get("schema") == RPC_REPLY_API.schema
            and p.get("outcome") in ("created", "replayed", "conflict", "rejected")
        ):
            if p["outcome"] in ("created", "replayed") and (
                not isinstance(p.get("message"), dict)
                or p["message"].get("client_ref") != ref
                or not isinstance(p.get("deliveries"), list)
                or type(p.get("seq")) is not int
            ):
                return
            future.set_result(p)

    async def submit(self, body: MessageIn) -> Response:
        correlation = secrets.token_bytes(16)
        future: asyncio.Future[dict[str, Any]] = self.loop.create_future()
        self.pending[correlation] = (body.client_ref, future)
        try:
            self.bus.publish(
                RPC_OUTBOX_SUBMIT,
                {"schema": RPC_OUTBOX_SUBMIT.schema, **body.model_dump()},
                response_topic=RPC_REPLY_API.topic(),
                correlation=correlation,
            )
            reply = await asyncio.wait_for(future, self.config.rpc_timeout_s)
        except (TimeoutError, OSError):
            return problem(
                503,
                "Outbox outcome unknown; retry with the same client_ref",
                headers={"Retry-After": "1"},
            )
        finally:
            self.pending.pop(correlation, None)
        match reply["outcome"]:
            case "created" | "replayed":
                committed = await self.call(self.store.submitted, body.client_ref)
                if committed is None:
                    return problem(
                        503,
                        "No committed submission found; retry with the same client_ref",
                        headers={"Retry-After": "1"},
                    )
                return JSONResponse(committed, status_code=201)
            case "conflict":
                return problem(409, "client_ref already has a different body")
            case _:
                return problem(422, str(reply.get("detail", "Submission rejected")))

    async def fence(self, body: GeofenceIn | None, ident: int | None = None) -> Response:
        value, seq = await self.call(self.store.fence, body, ident)
        self.wake.set()
        try:
            self.bus.publish(
                NOTIFY_GEOFENCES,
                {
                    "schema": NOTIFY_GEOFENCES.schema,
                    "geofence_id": value["geofence_id"],
                    "version": value["version"],
                    "op": "delete" if body is None else "upsert",
                },
            )
        except Exception:
            log.exception("geofence notification failed after commit")
        return JSONResponse(
            {"seq": seq} if body is None else {"geofence": value, "seq": seq},
            status_code=201 if ident is None else 200,
        )


def create_app(
    config: ApiConfig, bus: Bus | None = None, clock: Callable[[], int] = now_ms
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        runtime = Runtime(config, bus, clock)
        await runtime.start()
        app.state.runtime = runtime

        async def maintenance() -> None:
            while True:
                try:
                    await runtime.call(runtime.store.purge_sessions)
                    while await runtime.call(runtime.store.purge_changes):
                        pass
                except Exception:
                    log.exception("change retention failed; will retry")
                await asyncio.sleep(3600)

        task = asyncio.create_task(maintenance())
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            await runtime.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    contract = json.loads(files("fireteam_link.api").joinpath("openapi.json").read_text())
    app.openapi = lambda: contract  # type: ignore[method-assign]

    def runtime() -> Runtime:
        value: Runtime = app.state.runtime
        return value

    @app.middleware("http")
    async def guard(request: Request, call_next: Callable[[Request], Any]) -> Response:
        rt = runtime()
        writing = request.method in ("POST", "PUT", "PATCH", "DELETE")
        public = (request.method == "GET" and request.url.path == "/api/v1/health") or (
            request.method == "POST" and request.url.path == "/api/v1/session"
        )
        if config.dashboard is not None and not request.url.path.startswith("/api/"):
            response: Response = await call_next(request)
        elif writing and (
            request.headers.get("origin") not in config.origins
            or request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            != "application/json"
        ):
            response = problem(403, "Writes require JSON and an allowed Origin")
        elif (
            not public
            and await rt.call(auth.session, rt.store.db, request.cookies.get("fl_session"), clock())
            is None
        ):
            response = problem(401, "A valid operator session is required")
        else:
            try:
                response = await call_next(request)
            except Exception:
                log.exception("API request failed")
                response = problem(500, "The request could not be completed")
        response.headers["Content-Security-Policy"] = CSP
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, exc: RequestValidationError) -> Response:
        response = problem(422, "Request validation failed")
        value = json.loads(bytes(response.body))
        value["errors"] = [
            {
                "pointer": "/"
                + "/".join(str(x).replace("~", "~0").replace("/", "~1") for x in e["loc"]),
                "detail": e["msg"],
            }
            for e in exc.errors()
        ]
        return JSONResponse(value, status_code=422, media_type="application/problem+json")

    @app.exception_handler(NotFound)
    async def missing(_request: Request, exc: NotFound) -> Response:
        return problem(404, str(exc))

    @app.exception_handler(HTTPException)
    async def http_error(_request: Request, exc: HTTPException) -> Response:
        return problem(exc.status_code, str(exc.detail), headers=exc.headers)

    @app.post("/api/v1/session", status_code=204)
    async def login(body: LoginIn, request: Request) -> Response:
        async with runtime().login_lock:
            return await authenticate(body, request)

    async def authenticate(body: LoginIn, request: Request) -> Response:
        rt, now = runtime(), clock()
        address = request.client.host if request.client else "unknown"
        delay = rt.throttle.remaining(address, now)
        if not delay and not await rt.call(config.credential.verify, body.passphrase):
            delay = rt.throttle.fail(address, now)
            if not delay:
                return problem(401, "Incorrect passphrase")
        if delay:
            return problem(429, "Too many failed logins", headers={"Retry-After": str(delay)})
        rt.throttle.success(address)
        token = await rt.call(auth.new_session, rt.store.db, now, address)
        rt.wake.set()
        response = Response(status_code=204)
        response.set_cookie(
            "fl_session",
            token,
            httponly=True,
            samesite="strict",
            path="/",
            max_age=auth.MAX_MS // 1000,
        )
        return response

    @app.get("/api/v1/session")
    async def get_session(request: Request) -> Any:
        rt = runtime()
        return await rt.call(auth.session, rt.store.db, request.cookies.get("fl_session"), clock())

    @app.delete("/api/v1/session", status_code=204)
    async def logout() -> Response:
        rt = runtime()
        await rt.call(rt.store.db.execute, "DELETE FROM sessions")
        rt.wake.set()
        response = Response(status_code=204)
        response.delete_cookie("fl_session", path="/", httponly=True, samesite="strict")
        return response

    @app.get("/api/v1/health")
    async def health() -> Any:
        rt = runtime()
        return await rt.call(rt.store.health, rt.services())

    @app.get("/api/v1/snapshot")
    async def snapshot() -> Any:
        rt = runtime()
        return await rt.call(rt.store.snapshot, rt.services())

    @app.get("/api/v1/trackers/{dev_id}/trail")
    async def trail(
        dev_id: Annotated[int, ApiPath(ge=1, le=253)],
        from_ms: Annotated[int, Query(ge=0, le=2**53 - 1)],
        to_ms: Annotated[int, Query(ge=0, le=2**53 - 1)],
    ) -> Any:
        if not 0 < to_ms - from_ms <= 30 * 86_400_000:
            return problem(422, "Trail range must be positive and at most 30 days")
        rt = runtime()
        return await rt.call(rt.store.trail, dev_id, from_ms, to_ms)

    @app.get("/api/v1/alerts")
    async def alerts(
        before_id: Annotated[int | None, Query(ge=1)] = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
    ) -> Any:
        rt = runtime()
        return await rt.call(rt.store.page, "alerts", before_id, limit)

    @app.get("/api/v1/messages")
    async def messages(
        before_id: Annotated[int | None, Query(ge=1)] = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
    ) -> Any:
        rt = runtime()
        return await rt.call(rt.store.page, "messages", before_id, limit)

    @app.post("/api/v1/messages", status_code=201)
    async def send_message(body: MessageIn) -> Response:
        return await runtime().submit(body)

    @app.post("/api/v1/geofences", status_code=201)
    async def create_fence(body: GeofenceIn) -> Response:
        return await runtime().fence(body)

    @app.put("/api/v1/geofences/{id}")
    async def replace_fence(id: Annotated[int, ApiPath(ge=1)], body: GeofenceIn) -> Response:
        return await runtime().fence(body, id)

    @app.delete("/api/v1/geofences/{id}")
    async def delete_fence(id: Annotated[int, ApiPath(ge=1)]) -> Response:
        return await runtime().fence(None, id)

    @app.get("/api/v1/tiles/{name}.pmtiles")
    async def tiles(
        name: Annotated[str, ApiPath(pattern=r"^[a-z0-9_-]{1,64}$")],
        range_header: Annotated[
            str | None, Header(alias="Range", pattern=r"^bytes=[0-9]*-[0-9]*$")
        ] = None,
    ) -> Response:
        target = config.tiles / f"{name}.pmtiles"
        if not target.is_file() or target.resolve().parent != config.tiles.resolve():
            raise NotFound("Unknown basemap")
        if range_header == "bytes=-":
            return problem(
                416,
                "An empty byte range is unsatisfiable",
                headers={"Content-Range": f"bytes */{target.stat().st_size}"},
            )
        return FileResponse(target, media_type="application/octet-stream")

    @app.websocket("/api/v1/live")
    async def live(ws: WebSocket) -> None:
        from fireteam_link.api.live import serve_live

        await serve_live(ws, runtime())

    if config.dashboard is not None:
        app.mount("/", StaticFiles(directory=config.dashboard, html=True), name="dashboard")

    return app
