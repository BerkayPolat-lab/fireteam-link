"""Reference model of the snapshot plus WebSocket synchronization rules (decision 0016, plan P3).

`LiveClient` follows the dashboard's rules and `LiveServerSession` the api's per-connection rules.
Both are pure state machines driven by events, so `protocol/api/sync-cases.json` can be executed
against them, and the dashboard's own client tests (Phase 9) can reuse the same cases.
The values mirror the "pi" section of `protocol/constants.json`;
`tests/protocol/test_live_sync.py` fails if they differ.
"""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final, Literal

WS_HEARTBEAT_MS: Final = 10_000
WS_DEAD_AFTER_MS: Final = 25_000
WS_RECONNECT_MIN_MS: Final = 500
WS_RECONNECT_MAX_MS: Final = 5_000
WS_MAX_LAG_CHANGES: Final = 500
WS_STALLED_HEARTBEATS: Final = 2
WS_CLOSE_UNAUTHORIZED: Final = 4401
WS_CLOSE_REPLACED: Final = 4409

type EntityData = dict[str, object]
type Entities = dict[str, dict[str, EntityData]]
type Op = Literal["upsert", "delete"]


class ApplyResult(StrEnum):
    APPLIED = "applied"
    IGNORED = "ignored"
    RESYNC = "resync"


@dataclass
class Store:
    """The client's copy of server state: the last applied seq and a plain map per entity type."""

    seq: int = 0
    entities: Entities = field(default_factory=dict)


@dataclass(frozen=True)
class ChangeMessage:
    seq: int
    entity: str
    key: str
    op: Op
    data: EntityData


def apply_change(store: Store, msg: ChangeMessage) -> ApplyResult:
    """Rule 3: apply only the next seq; ignore older or equal ones; a jump means a missed change."""
    if msg.seq <= store.seq:
        return ApplyResult.IGNORED
    if msg.seq != store.seq + 1:
        return ApplyResult.RESYNC
    table = store.entities.setdefault(msg.entity, {})
    if msg.op == "delete":
        table.pop(msg.key, None)
    else:
        table[msg.key] = dict(msg.data)
    store.seq = msg.seq
    return ApplyResult.APPLIED


def reconnect_delay_ms(attempt: int) -> int:
    """Rule 5: 0.5 s for the first retry, doubling up to 5 s."""
    if attempt < 0:
        raise ValueError("attempt must not be negative")
    return min(WS_RECONNECT_MIN_MS << min(attempt, 16), WS_RECONNECT_MAX_MS)


class Action(StrEnum):
    LOADED = "loaded"  # snapshot loaded; the client subscribes with after_seq = snapshot seq
    APPLIED = "applied"
    IGNORED = "ignored"
    OK = "ok"
    RESYNC = "resync"  # load a new snapshot now
    RECONNECT = "reconnect"  # wait delay_ms, then load a new snapshot and reconnect
    LOGIN = "login"  # 4401: the operator must log in again; no automatic reconnect
    REPLACED = "replaced"  # 4409: the dashboard is open elsewhere; no automatic reconnect


@dataclass(frozen=True)
class Outcome:
    action: Action
    delay_ms: int | None = None
    after_seq: int | None = None


class LiveClient:
    """The dashboard's synchronization rules as a state machine.

    `synced` is False from creation, and after any resync or connection loss, until a snapshot
    is loaded; live messages received meanwhile are ignored.
    """

    def __init__(self, store: Store | None = None) -> None:
        self.store = store if store is not None else Store()
        self.synced = store is not None
        self.stalled_heartbeats = 0
        self.idle_ms = 0
        self.reconnect_attempt = 0
        self.stopped = False

    def on_snapshot(self, seq: int, entities: Entities) -> Outcome:
        """Rule 1: replace the store with the snapshot, then subscribe after its seq."""
        self.store = Store(seq=seq, entities={k: dict(v) for k, v in entities.items()})
        self.synced = True
        self.stalled_heartbeats = 0
        self.idle_ms = 0
        return Outcome(Action.LOADED, after_seq=seq)

    def on_change(self, msg: ChangeMessage) -> Outcome:
        if not self.synced:
            return Outcome(Action.IGNORED)
        self._received()
        result = apply_change(self.store, msg)
        if result is ApplyResult.RESYNC:
            return self._resync()
        return Outcome(Action(result.value))

    def on_heartbeat(self, seq: int) -> Outcome:
        """Rule 4: a heartbeat ahead of the store for two heartbeats in a row means a stall."""
        if not self.synced:
            return Outcome(Action.IGNORED)
        self._received()
        if seq <= self.store.seq:
            self.stalled_heartbeats = 0
            return Outcome(Action.OK)
        self.stalled_heartbeats += 1
        if self.stalled_heartbeats >= WS_STALLED_HEARTBEATS:
            return self._resync()
        return Outcome(Action.OK)

    def on_resync_message(self) -> Outcome:
        """Rules 6 and 7: the server asked for a new snapshot and will close the connection."""
        if not self.synced:
            return Outcome(Action.IGNORED)
        return self._resync()

    def on_silence(self, ms: int) -> Outcome:
        """Rule 5: no message for 25 s means the connection is dead."""
        if not self.synced:
            return Outcome(Action.OK)
        self.idle_ms += ms
        if self.idle_ms >= WS_DEAD_AFTER_MS:
            return self._reconnect()
        return Outcome(Action.OK)

    def on_close(self, code: int) -> Outcome:
        if code == WS_CLOSE_UNAUTHORIZED:
            self._stop()
            return Outcome(Action.LOGIN)
        if code == WS_CLOSE_REPLACED:
            self._stop()
            return Outcome(Action.REPLACED)
        if not self.synced:
            return Outcome(Action.IGNORED)  # already reloading after a resync or a dead timer
        return self._reconnect()

    def on_connect_failed(self) -> Outcome:
        """The snapshot request or the WebSocket open failed; retry with the next delay."""
        self.synced = False
        return self._next_delay()

    def _received(self) -> None:
        self.idle_ms = 0
        self.reconnect_attempt = 0  # a live message proves the connection works

    def _resync(self) -> Outcome:
        self.synced = False
        self.stalled_heartbeats = 0
        return Outcome(Action.RESYNC)

    def _reconnect(self) -> Outcome:
        self.synced = False
        self.stalled_heartbeats = 0
        return self._next_delay()

    def _next_delay(self) -> Outcome:
        delay = reconnect_delay_ms(self.reconnect_attempt)
        self.reconnect_attempt += 1
        return Outcome(Action.RECONNECT, delay_ms=delay)

    def _stop(self) -> None:
        self.synced = False
        self.stopped = True


class ServerAction(StrEnum):
    REPLAY = "replay"  # subscription accepted; queued changes are sent in seq order
    QUEUED = "queued"
    SENT = "sent"
    RESYNC = "resync"  # send {"type": "resync", "reason"} and close


ResyncReason = Literal["lagging", "after_seq_expired", "after_seq_ahead"]


@dataclass(frozen=True)
class ServerOutcome:
    action: ServerAction
    queued: int
    reason: ResyncReason | None = None


class LiveServerSession:
    """The api's rules for one `/live` connection.

    `oldest_retained_seq` is the seq of the oldest row still in `changes`, or `newest_seq + 1`
    when the table is empty. `queued` counts committed changes not yet sent to this client.
    """

    def __init__(self, oldest_retained_seq: int, newest_seq: int) -> None:
        if oldest_retained_seq < 1 or oldest_retained_seq > newest_seq + 1:
            raise ValueError("oldest_retained_seq must be in 1..newest_seq + 1")
        self.oldest_retained_seq = oldest_retained_seq
        self.newest_seq = newest_seq
        self.queued = 0
        self.closed = False

    def subscribe(self, after_seq: int) -> ServerOutcome:
        """Rules 2, 6, and 7, for a new connection."""
        self.closed = False
        self.queued = 0
        if after_seq > self.newest_seq:
            return self._resync("after_seq_ahead")
        if after_seq + 1 < self.oldest_retained_seq:
            return self._resync("after_seq_expired")
        self.queued = self.newest_seq - after_seq
        if self.queued > WS_MAX_LAG_CHANGES:
            return self._resync("lagging")
        return ServerOutcome(ServerAction.REPLAY, self.queued)

    def commit(self, count: int) -> ServerOutcome:
        """`count` new changes were committed; rule 6 bounds what is queued for this client."""
        self.newest_seq += count
        if self.closed:
            return ServerOutcome(ServerAction.QUEUED, 0)
        self.queued += count
        if self.queued > WS_MAX_LAG_CHANGES:
            return self._resync("lagging")
        return ServerOutcome(ServerAction.QUEUED, self.queued)

    def send(self, count: int) -> ServerOutcome:
        """`count` queued changes were written to the socket."""
        self.queued -= min(count, self.queued)
        return ServerOutcome(ServerAction.SENT, self.queued)

    def purge(self, oldest_retained_seq: int) -> None:
        """Retention (P7) removed change rows below `oldest_retained_seq`."""
        self.oldest_retained_seq = oldest_retained_seq

    def _resync(self, reason: ResyncReason) -> ServerOutcome:
        self.closed = True
        self.queued = 0
        return ServerOutcome(ServerAction.RESYNC, 0, reason)
