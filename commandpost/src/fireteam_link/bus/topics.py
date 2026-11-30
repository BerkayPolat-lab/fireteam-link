"""MQTT topics and their delivery settings (decision 0014, spec section 10).

`tests/bus/test_topics.py` checks `TOPICS` against `protocol/mqtt/topics.json`.
"""

from dataclasses import dataclass
from typing import Final

from fireteam_link.protocol.constants import (
    PI_MQTT_DOWNLINK_EXPIRY_S,
    PI_MQTT_QOS,
    PI_MQTT_RPC_EXPIRY_S,
    PI_MQTT_TOPIC_PREFIX,
)

PREFIX: Final = PI_MQTT_TOPIC_PREFIX


@dataclass(frozen=True)
class TopicSpec:
    pattern: str  # with {dev} or {service}
    schema: str
    publishers: frozenset[str]
    subscribers: frozenset[str]
    qos: int
    retained: bool
    expiry_s: int | None

    def topic(self, **parts: object) -> str:
        return self.pattern.format(**parts)

    @property
    def filter(self) -> str:
        """The subscription filter: `{dev}` and `{service}` become `+`."""
        return self.pattern.replace("{dev}", "+").replace("{service}", "+")


def _spec(
    path: str,
    schema: str,
    pub: set[str],
    sub: set[str],
    qos: int = PI_MQTT_QOS,
    retained: bool = False,
    expiry_s: int | None = None,
) -> TopicSpec:
    return TopicSpec(
        f"{PREFIX}/{path}", schema, frozenset(pub), frozenset(sub), qos, retained, expiry_s
    )


UP_STATUS: Final = _spec("up/status/{dev}", "fl.up.status/1", {"ingest"}, {"state"})
UP_URGENT: Final = _spec("up/urgent/{dev}", "fl.up.urgent/1", {"ingest"}, {"state"})
UP_COMMAND_ACK: Final = _spec("up/command-ack/{dev}", "fl.up.command-ack/1", {"ingest"}, {"outbox"})
DOWN_EVENT_ACK: Final = _spec(
    "down/event-ack/{dev}",
    "fl.down.event-ack/1",
    {"state"},
    {"ingest"},
    expiry_s=PI_MQTT_DOWNLINK_EXPIRY_S,
)
DOWN_COMMAND: Final = _spec(
    "down/command/{dev}",
    "fl.down.command/1",
    {"outbox"},
    {"ingest"},
    expiry_s=PI_MQTT_DOWNLINK_EXPIRY_S,
)
DOWN_RESULT: Final = _spec("down/result/{dev}", "fl.down.result/1", {"ingest"}, {"outbox"})
RPC_OUTBOX_SUBMIT: Final = _spec(
    "rpc/outbox/submit",
    "fl.rpc.outbox.submit/1",
    {"api"},
    {"outbox"},
    expiry_s=PI_MQTT_RPC_EXPIRY_S,
)
RPC_REPLY_API: Final = _spec(
    "rpc/reply/api", "fl.rpc.reply.api/1", {"outbox"}, {"api"}, expiry_s=PI_MQTT_RPC_EXPIRY_S
)
NOTIFY_GEOFENCES: Final = _spec("notify/geofences", "fl.notify.geofences/1", {"api"}, {"state"})
NOTIFY_COMMIT: Final = _spec(
    "notify/commit", "fl.notify.commit/1", {"ingest", "state", "outbox"}, {"api"}, qos=0
)
SVC_ONLINE: Final = _spec(
    "svc/{service}/online",
    "fl.svc.online/1",
    {"ingest", "state", "outbox", "api"},
    {"api"},
    retained=True,
)

TOPICS: Final = (
    UP_STATUS,
    UP_URGENT,
    UP_COMMAND_ACK,
    DOWN_EVENT_ACK,
    DOWN_COMMAND,
    DOWN_RESULT,
    RPC_OUTBOX_SUBMIT,
    RPC_REPLY_API,
    NOTIFY_GEOFENCES,
    NOTIFY_COMMIT,
    SVC_ONLINE,
)


def matches(topic_filter: str, topic: str) -> bool:
    """MQTT topic filter matching with `+` and `#`."""
    f_parts, t_parts = topic_filter.split("/"), topic.split("/")
    for i, part in enumerate(f_parts):
        if part == "#":
            return True
        if i >= len(t_parts):
            return False
        if part != "+" and part != t_parts[i]:
            return False
    return len(f_parts) == len(t_parts)


def spec_for(topic: str) -> TopicSpec:
    for spec in TOPICS:
        if matches(spec.filter, topic):
            return spec
    raise KeyError(f"no topic in the table matches {topic!r}")


def dev_of(topic: str) -> int:
    """The decimal device ID that ends a `{dev}` topic."""
    return int(topic.rsplit("/", 1)[1])
