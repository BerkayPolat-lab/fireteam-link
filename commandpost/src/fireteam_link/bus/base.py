"""The bus interface every service uses, with the delivery settings of the topic table."""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from fireteam_link.bus.topics import TopicSpec, spec_for

Payload = dict[str, Any]


@dataclass(frozen=True)
class Message:
    """One received or published message, with the MQTT properties services care about."""

    topic: str
    payload: Payload
    qos: int
    retain: bool
    expiry_s: int | None = None
    response_topic: str | None = None
    correlation: bytes | None = None
    raw: bytes = field(default=b"", compare=False)


Handler = Callable[[Message], None]


def encode_payload(payload: Payload) -> bytes:
    """Compact UTF-8 JSON (decision 0014)."""
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()


def decode_payload(raw: bytes) -> Payload:
    value = json.loads(raw.decode())
    if not isinstance(value, dict):
        raise ValueError("payload is not a JSON object")
    return value


class Bus(Protocol):
    """Publish with the table's QoS, retain flag, and expiry; subscribe with a filter.

    Handlers run on the service's event loop thread (or the caller's thread for test doubles)
    and must not raise; a handler that raises is logged and the message is dropped.
    """

    service: str

    def publish(
        self,
        spec: TopicSpec,
        payload: Payload,
        *,
        response_topic: str | None = None,
        correlation: bytes | None = None,
        **parts: object,
    ) -> None: ...

    def subscribe(self, spec: TopicSpec, handler: Handler) -> None: ...


def check_publisher(service: str, spec: TopicSpec) -> None:
    if service not in spec.publishers:
        raise PermissionError(f"{service} may not publish {spec.pattern} (decision 0014)")


def check_subscriber(service: str, spec: TopicSpec) -> None:
    if service not in spec.subscribers:
        raise PermissionError(f"{service} may not subscribe to {spec.pattern} (decision 0014)")


def message_for(
    spec: TopicSpec,
    payload: Payload,
    response_topic: str | None,
    correlation: bytes | None,
    **parts: object,
) -> Message:
    if payload.get("schema") != spec.schema:
        raise ValueError(f"payload schema {payload.get('schema')!r} is not {spec.schema}")
    topic = spec.topic(**parts)
    if spec_for(topic) is not spec:
        raise ValueError(f"{topic} does not belong to {spec.pattern}")
    return Message(
        topic,
        payload,
        spec.qos,
        spec.retained,
        spec.expiry_s,
        response_topic,
        correlation,
        encode_payload(payload),
    )
